# -*- coding: utf-8 -*-
"""
Busca produtos duplicados ou com nomes muito parecidos já cadastrados na Nuvemshop.

SOMENTE LEITURA: não altera nem remove nenhum produto na loja.

Identifica:
  - Nomes idênticos (mesmo nome exato ou após remover acentos/maiúsculas)
  - Mesmas palavras (ex: "Vestido Farm Floral" vs "Vestido Floral Farm")
  - Nomes muito parecidos (fuzzy matching / similaridade difusa acima de um percentual)

Gera:
  - Relatório formatado no terminal
  - Arquivo CSV detalhado (produtos_duplicados.csv) com links diretos para o painel admin

Requisitos:
    pip install requests

Credenciais (variáveis de ambiente ou arquivo .env):
    export NUVEMSHOP_STORE_ID="seu_store_id"      # padrão: 7993893
    export NUVEMSHOP_ACCESS_TOKEN="seu_token"

Uso:
    python buscar_duplicados_loja.py
    python buscar_duplicados_loja.py --min-similaridade 85
    python buscar_duplicados_loja.py --apenas-identicos
    python buscar_duplicados_loja.py --apenas-ativos
    python buscar_duplicados_loja.py --salvar-cache produtos_cache.json
    python buscar_duplicados_loja.py --usar-cache produtos_cache.json
"""

import argparse
import csv
import difflib
import json
import os
import re
import sys
import time
import unicodedata
from pathlib import Path

try:
    import requests
except ImportError:
    requests = None


DEFAULT_STORE_ID = "7993893"
API_VERSION = "2025-03"
DEFAULT_SIMILARIDADE = 80.0  # 80%
OUTPUT_CSV = "produtos_duplicados.csv"
SLEEP_BETWEEN_CALLS = 0.5
MAX_TENTATIVAS = 5

STOPWORDS = {
    "de", "da", "do", "das", "dos", "e", "em", "com", "para", "por",
    "a", "o", "as", "os", "um", "uma", "uns", "umas", "no", "na", "nos", "nas",
}


def carregar_env():
    """Lê variáveis de um arquivo .env local, se existir."""
    env_path = Path(".env")
    if not env_path.is_file():
        return
    try:
        with open(env_path, "r", encoding="utf-8") as f:
            for linha in f:
                linha = linha.strip()
                if not linha or linha.startswith("#") or "=" not in linha:
                    continue
                chave, valor = linha.split("=", 1)
                chave = chave.strip()
                valor = valor.strip().strip("\"'")
                if chave not in os.environ:
                    os.environ[chave] = valor
    except Exception:
        pass


def normalizar_texto(texto: str) -> str:
    """Remove acentuação, pontuações e converte para minúsculas."""
    if not texto:
        return ""
    texto = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii")
    texto = texto.lower()
    texto = re.sub(r"[^a-z0-9\s]", " ", texto)
    return re.sub(r"\s+", " ", texto).strip()


def extrair_tokens(texto_norm: str, remover_stopwords: bool = True) -> list[str]:
    """Retorna lista de tokens/palavras relevantes."""
    palavras = texto_norm.split()
    if remover_stopwords:
        palavras = [p for p in palavras if p not in STOPWORDS]
    return palavras


def pick_lang(value, priority=("pt", "es", "en")) -> str:
    """Extrai texto de campos multi-idioma da Nuvemshop."""
    if isinstance(value, dict):
        for lang in priority:
            if value.get(lang):
                return str(value[lang]).strip()
        return str(next(iter(value.values()), "")).strip()
    return (str(value) if value is not None else "").strip()


def request_com_retry(method: str, url: str, headers: dict, **kwargs) -> requests.Response:
    """Executa chamada HTTP com retentativas automáticas em caso de 429 (rate limit)."""
    for tentativa in range(1, MAX_TENTATIVAS + 1):
        resp = requests.request(method, url, headers=headers, **kwargs)
        if resp.status_code != 429:
            return resp
        espera = int(resp.headers.get("Retry-After", 2 * tentativa))
        print(f"    (rate limit da Nuvemshop — aguardando {espera}s, tentativa {tentativa}/{MAX_TENTATIVAS})")
        time.sleep(espera)
    return resp


def obter_url_loja(base_url: str, headers: dict) -> str:
    """Obtém o domínio base da loja para montar links públicos."""
    try:
        resp = request_com_retry("GET", f"{base_url}/store", headers=headers, timeout=30)
        if resp.status_code == 200:
            data = resp.json()
            url = data.get("url_with_protocol")
            if not url:
                domain = data.get("original_domain") or ""
                url = f"https://{domain}" if domain else ""
            return url.rstrip("/")
    except Exception:
        pass
    return ""


def listar_todos_produtos(base_url: str, headers: dict) -> list[dict]:
    """Busca todos os produtos da loja via paginação da API."""
    produtos = []
    pagina = 1
    per_page = 200

    print("Conectando à API da Nuvemshop e baixando produtos...")
    while True:
        url = f"{base_url}/products"
        params = {"page": pagina, "per_page": per_page}
        resp = request_com_retry("GET", url, headers=headers, params=params, timeout=45)

        if resp.status_code == 404:
            break
        if resp.status_code != 200:
            sys.exit(f"Erro ao buscar produtos da loja (HTTP {resp.status_code}): {resp.text}")

        lote = resp.json()
        if not lote:
            break

        produtos.extend(lote)
        print(f"  Página {pagina}: {len(lote)} produtos carregados (Total: {len(produtos)})")

        if len(lote) < per_page:
            break

        pagina += 1
        time.sleep(SLEEP_BETWEEN_CALLS)

    return produtos


def processar_produto(p: dict, store_url: str) -> dict:
    """Extrai os campos essenciais de um produto para a comparação."""
    p_id = p.get("id")
    nome = pick_lang(p.get("name"))
    handle = pick_lang(p.get("handle"))
    brand = pick_lang(p.get("brand"))
    publicado = bool(p.get("published", False))

    # Analisa variantes para pegar preço e estoque total
    variants = p.get("variants", []) or []
    estoque_total = 0
    precos = []
    tamanhos = []

    for v in variants:
        stock = v.get("stock")
        if stock is not None:
            try:
                estoque_total += int(stock)
            except (ValueError, TypeError):
                pass

        preco = v.get("price")
        if preco:
            try:
                precos.append(float(preco))
            except (ValueError, TypeError):
                pass

        values = v.get("values", [])
        for val in values:
            val_pt = pick_lang(val)
            if val_pt and val_pt not in tamanhos:
                tamanhos.append(val_pt)

    preco_str = f"R$ {precos[0]:.2f}" if precos else "-"
    tamanho_str = ", ".join(tamanhos) if tamanhos else "-"

    # URLs
    canonical = p.get("canonical_url")
    if canonical:
        url_publica = canonical
    elif store_url and handle:
        url_publica = f"{store_url}/produtos/{handle}/"
    else:
        url_publica = ""

    url_admin = f"{store_url}/admin/v2/products/{p_id}" if store_url else ""

    nome_norm = normalizar_texto(nome)
    tokens = extrair_tokens(nome_norm, remover_stopwords=True)
    tokens_ordenados = " ".join(sorted(tokens))

    return {
        "id": p_id,
        "nome": nome,
        "nome_norm": nome_norm,
        "tokens": tokens,
        "tokens_ordenados": tokens_ordenados,
        "marca": brand,
        "publicado": publicado,
        "estoque": estoque_total,
        "preco": preco_str,
        "tamanhos": tamanho_str,
        "criado_em": str(p.get("created_at") or "")[:10],
        "url_publica": url_publica,
        "url_admin": url_admin,
    }


def calcular_similaridade(p1: dict, p2: dict) -> tuple[float, str]:
    """
    Calcula a similaridade entre dois produtos e retorna (percentual, tipo_match).
    Tipos:
      - 'IDÊNTICO_EXATO': Nome idêntico caractere por caractere
      - 'IDÊNTICO_NORMALIZADO': Idêntico após remover acentos e caixa alta
      - 'MESMAS_PALAVRAS': Todas as palavras principais são as mesmas, em qualquer ordem
      - 'SIMILAR': Similaridade difusa ponderada (SequenceMatcher + Jaccard)
    """
    # 1. Checagem exata bruta
    if p1["nome"] == p2["nome"]:
        return 100.0, "IDÊNTICO_EXATO"

    # 2. Checagem normalizada
    if p1["nome_norm"] and p1["nome_norm"] == p2["nome_norm"]:
        return 100.0, "IDÊNTICO_NORMALIZADO"

    # 3. Mesmas palavras em ordem diferente (ex: "Vestido Farm Floral" vs "Vestido Floral Farm")
    if p1["tokens_ordenados"] and p1["tokens_ordenados"] == p2["tokens_ordenados"]:
        return 99.0, "MESMAS_PALAVRAS"

    # 4. Similaridade de sequência de texto (SequenceMatcher)
    seq_ratio = difflib.SequenceMatcher(None, p1["nome_norm"], p2["nome_norm"]).ratio()

    # 5. Similaridade por palavras (Jaccard tokens)
    set1, set2 = set(p1["tokens"]), set(p2["tokens"])
    if set1 and set2:
        jaccard = len(set1 & set2) / len(set1 | set2)
    else:
        jaccard = 0.0

    # Ponderação: 60% sequência, 40% palavras em comum
    score = (seq_ratio * 0.6) + (jaccard * 0.4)
    pct = round(score * 100, 1)

    return pct, "SIMILAR"


def buscar_duplicados(
    produtos: list[dict],
    min_similaridade: float,
    apenas_identicos: bool,
    apenas_ativos: bool,
) -> list[dict]:
    """Compara todos os pares de produtos e retorna os candidatos a duplicados."""
    if apenas_ativos:
        produtos = [p for p in produtos if p["publicado"] and p["estoque"] > 0]

    n = len(produtos)
    duplicados = []

    print(f"\nComparando {n} produtos entre si...")
    total_comparacoes = n * (n - 1) // 2
    comparacoes = 0
    ultimo_aviso = 0

    for i in range(n):
        p1 = produtos[i]
        for j in range(i + 1, n):
            p2 = produtos[j]
            comparacoes += 1

            pct, tipo = calcular_similaridade(p1, p2)

            if apenas_identicos and not tipo.startswith("IDÊNTICO"):
                continue

            if pct >= min_similaridade:
                duplicados.append({
                    "tipo_match": tipo,
                    "similaridade_pct": pct,
                    "id_1": p1["id"],
                    "nome_1": p1["nome"],
                    "preco_1": p1["preco"],
                    "estoque_1": p1["estoque"],
                    "status_1": "Publicado" if p1["publicado"] else "Oculto",
                    "tamanho_1": p1["tamanhos"],
                    "criado_1": p1["criado_em"],
                    "admin_1": p1["url_admin"],
                    "id_2": p2["id"],
                    "nome_2": p2["nome"],
                    "preco_2": p2["preco"],
                    "estoque_2": p2["estoque"],
                    "status_2": "Publicado" if p2["publicado"] else "Oculto",
                    "tamanho_2": p2["tamanhos"],
                    "criado_2": p2["criado_em"],
                    "admin_2": p2["url_admin"],
                })

        # Progresso a cada 20%
        progresso = int((comparacoes / max(total_comparacoes, 1)) * 100)
        if progresso >= ultimo_aviso + 20:
            print(f"  Progresso da análise: {progresso}% concluído...")
            ultimo_aviso = progresso

    # Ordena pelo maior percentual de similaridade
    duplicados.sort(key=lambda x: x["similaridade_pct"], reverse=True)
    return duplicados


def salvar_csv(duplicados: list[dict], caminho_arquivo: str):
    """Salva a lista de duplicados encontrados em CSV."""
    if not duplicados:
        return

    colunas = [
        "tipo_match",
        "similaridade_pct",
        "id_1",
        "nome_1",
        "preco_1",
        "estoque_1",
        "tamanho_1",
        "status_1",
        "criado_1",
        "admin_1",
        "id_2",
        "nome_2",
        "preco_2",
        "estoque_2",
        "tamanho_2",
        "status_2",
        "criado_2",
        "admin_2",
    ]

    with open(caminho_arquivo, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=colunas)
        writer.writeheader()
        writer.writerows(duplicados)

    print(f"\n[OK] Relatório completo exportado para: {caminho_arquivo}")


def exibir_resumo_terminal(duplicados: list[dict], limite_exibicao: int = 20):
    """Exibe os casos encontrados de forma legível no terminal."""
    if not duplicados:
        print("\nNenhum produto duplicado ou similar encontrado com os critérios informados!")
        return

    print(f"\n{'='*80}")
    print(f"ENCONTRADOS {len(duplicados)} POSSÍVEIS CASOS DE DUPLICIDADE")
    print(f"{'='*80}\n")

    exibidos = duplicados[:limite_exibicao]
    for idx, d in enumerate(exibidos, 1):
        print(f"[{idx}] Similaridade: {d['similaridade_pct']}% | Tipo: {d['tipo_match']}")
        print(f"    Item A (ID {d['id_1']}): {d['nome_1']}")
        print(f"           Tam: {d['tamanho_1']} | {d['preco_1']} | Estoque: {d['estoque_1']} | {d['status_1']} | Criado: {d['criado_1']}")
        if d['admin_1']:
            print(f"           Admin: {d['admin_1']}")
        print(f"    Item B (ID {d['id_2']}): {d['nome_2']}")
        print(f"           Tam: {d['tamanho_2']} | {d['preco_2']} | Estoque: {d['estoque_2']} | {d['status_2']} | Criado: {d['criado_2']}")
        if d['admin_2']:
            print(f"           Admin: {d['admin_2']}")
        print("-" * 80)

    if len(duplicados) > limite_exibicao:
        restantes = len(duplicados) - limite_exibicao
        print(f"... e mais {restantes} casos detalhados no arquivo CSV.")


def main():
    carregar_env()

    parser = argparse.ArgumentParser(
        description="Rastreia produtos duplicados ou com nomes muito parecidos na Nuvemshop."
    )
    parser.add_argument(
        "--min-similaridade",
        type=float,
        default=DEFAULT_SIMILARIDADE,
        help=f"Percentual mínimo de similaridade para considerar similar (padrão: {DEFAULT_SIMILARIDADE}%%).",
    )
    parser.add_argument(
        "--apenas-identicos",
        action="store_true",
        help="Filtra apenas produtos com nomes 100%% idênticos (mesmo texto bruto ou normalizado).",
    )
    parser.add_argument(
        "--apenas-ativos",
        action="store_true",
        help="Compara somente produtos que estão publicados e com estoque > 0.",
    )
    parser.add_argument(
        "--saida",
        default=OUTPUT_CSV,
        help=f"Nome do arquivo CSV de saída (padrão: {OUTPUT_CSV}).",
    )
    parser.add_argument(
        "--salvar-cache",
        metavar="ARQUIVO_JSON",
        help="Salva a lista bruta de produtos baixados em um arquivo JSON para reutilizar depois.",
    )
    parser.add_argument(
        "--usar-cache",
        metavar="ARQUIVO_JSON",
        help="Lê produtos de um arquivo JSON salvo anteriormente, sem precisar consultar a API da Nuvemshop.",
    )

    args = parser.parse_args()

    # Validação de dependência
    if requests is None and not args.usar_cache:
        sys.exit("Biblioteca 'requests' não encontrada. Instale com: pip install requests")

    store_id = os.environ.get("NUVEMSHOP_STORE_ID", DEFAULT_STORE_ID)
    access_token = os.environ.get("NUVEMSHOP_ACCESS_TOKEN", "")

    raw_products = []
    store_url = ""

    if args.usar_cache:
        caminho_cache = Path(args.usar_cache)
        if not caminho_cache.is_file():
            sys.exit(f"Arquivo de cache '{args.usar_cache}' não encontrado.")
        print(f"Carregando produtos do cache local: {args.usar_cache}...")
        with open(caminho_cache, "r", encoding="utf-8") as f:
            cache_data = json.load(f)
            if isinstance(cache_data, dict):
                raw_products = cache_data.get("products", [])
                store_url = cache_data.get("store_url", "")
            else:
                raw_products = cache_data
    else:
        if not access_token:
            sys.exit(
                "Token da Nuvemshop não encontrado!\n"
                "Defina a variável NUVEMSHOP_ACCESS_TOKEN antes de rodar:\n"
                "  export NUVEMSHOP_ACCESS_TOKEN='seu_token'\n"
                "Ou insira no arquivo .env"
            )

        base_url = f"https://api.tiendanube.com/{API_VERSION}/{store_id}"
        headers = {
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
            "User-Agent": "ManaBrecho (contato@manabrecho.com.br)",
        }

        store_url = obter_url_loja(base_url, headers)
        raw_products = listar_todos_produtos(base_url, headers)

        if args.salvar_cache:
            with open(args.salvar_cache, "w", encoding="utf-8") as f:
                json.dump({"store_url": store_url, "products": raw_products}, f, ensure_ascii=False, indent=2)
            print(f"[Cache] Produtos salvos em: {args.salvar_cache}")

    print(f"\nTotal de produtos carregados: {len(raw_products)}")
    if not raw_products:
        print("Nenhum produto encontrado para analisar.")
        return

    # Processamento e normalização
    produtos_processados = [processar_produto(p, store_url) for p in raw_products]

    # Busca por duplicados
    duplicados = buscar_duplicados(
        produtos=produtos_processados,
        min_similaridade=args.min_similaridade,
        apenas_identicos=args.apenas_identicos,
        apenas_ativos=args.apenas_ativos,
    )

    # Exibição e exportação
    exibir_resumo_terminal(duplicados)
    salvar_csv(duplicados, args.saida)


if __name__ == "__main__":
    main()

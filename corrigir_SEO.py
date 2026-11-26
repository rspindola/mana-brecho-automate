# -*- coding: utf-8 -*-
"""
Corrige os campos de SEO (Título SEO e Descrição SEO) e títulos em TODOS OS PRODUTOS
cadastrados na Nuvemshop:
  1. Remove "R$" e pontuações/separadores órfãos (ex: "•• R$", "• R$", ".. R$").
  2. Substitui "Maná Brechó" / "Mana Brechó" por "DiDue Brechó".
  3. Opcionalmente (padrão: sim), limpa também o título principal do produto (name) se contiver "R$".

Requisitos:
    pip install requests
    export NUVEMSHOP_STORE_ID="seu_id"
    export NUVEMSHOP_ACCESS_TOKEN="seu_token"

Uso:
    python corrigir_SEO.py --dry-run     # Apenas simula e mostra o que seria alterado
    python corrigir_SEO.py               # Executa as alterações após confirmação
    python corrigir_SEO.py --apenas-seo  # Atualiza somente seo_title e seo_description
"""

import argparse
import os
import re
import sys
import time

import requests

API_BASE_TEMPLATE = "https://api.tiendanube.com/2025-03/{store_id}"
DELAY_ENTRE_REQUESTS = 0.5
MAX_TENTATIVAS = 5


# ── helpers de rede ────────────────────────────────────────────────────────────

def request_com_retry(method: str, url: str, **kwargs) -> requests.Response:
    for tentativa in range(1, MAX_TENTATIVAS + 1):
        resp = requests.request(method, url, **kwargs)
        if resp.status_code != 429:
            return resp
        espera = int(resp.headers.get("Retry-After", 5 * tentativa))
        print(f"    (rate limit — aguardando {espera}s, tentativa {tentativa}/{MAX_TENTATIVAS})")
        time.sleep(espera)
    return resp


def get_headers(access_token: str) -> dict:
    return {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
        "User-Agent": "DiDueBrecho (contato@diduebrecho.com.br)",
    }


def extrair_texto(campo) -> str:
    """Nuvemshop retorna campos de texto como string ou dicionário multilíngue."""
    if isinstance(campo, str):
        return campo
    if isinstance(campo, dict):
        return campo.get("pt") or next((v for v in campo.values() if v), "") or ""
    return ""


# ── regras de limpeza e correção ──────────────────────────────────────────────

def limpar_seo_title(texto: str, loja_nova: str = "DiDue Brechó") -> str:
    if not texto:
        return ""
    # 1. Troca nome da loja
    t = re.sub(r"Man[aá]\s*Brech[oó]", loja_nova, texto, flags=re.IGNORECASE)
    # 2. Remove R$ isolado e pontuações/bullets coladas imediatamente antes ou depois
    t = re.sub(r"[\s•·.]*\bR\$(?!\d)[\s•·.]*", " ", t, flags=re.IGNORECASE)
    t = re.sub(r"\bR\$(?!\d)", "", t, flags=re.IGNORECASE)
    # 3. Limpa bullets repetidos ou órfãos antes/depois de separadores (- ou |)
    t = re.sub(r"[•·]{2,}", "•", t)
    t = re.sub(r"\s*[•·.]+\s*([\-–|])", r" \1", t)
    t = re.sub(r"([\-–|])\s*[•·.]+\s*", r"\1 ", t)
    t = re.sub(r"\s+([•·\-|])", r" \1", t)
    t = re.sub(r"([•·\-|])\s+", r"\1 ", t)
    t = re.sub(r"\s+", " ", t).strip(" •·.-–|")
    return t


def limpar_seo_description(texto: str, loja_nova: str = "DiDue Brechó") -> str:
    if not texto:
        return ""
    # Troca nome da loja
    t = re.sub(r"Man[aá]\s*Brech[oó]", loja_nova, texto, flags=re.IGNORECASE)
    # Remove eventuais R$ soltos sem valor
    t = re.sub(r"\s*\bR\$(?!\d)\s*", " ", t, flags=re.IGNORECASE)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def limpar_titulo_produto(texto: str) -> str:
    if not texto:
        return ""
    # Remove R$ isolado e pontuações coladas
    t = re.sub(r"[\s•·.]*\bR\$(?!\d)[\s•·.]*", " ", texto, flags=re.IGNORECASE)
    t = re.sub(r"\bR\$(?!\d)", "", t, flags=re.IGNORECASE)
    t = re.sub(r"[•·]{2,}", "•", t)
    t = re.sub(r"\s+([•·\-|])", r" \1", t)
    t = re.sub(r"([•·\-|])\s+", r"\1 ", t)
    t = re.sub(r"\s+", " ", t).strip(" •·.-–|")
    return t


# ── busca de produtos ─────────────────────────────────────────────────────────

def buscar_todos_produtos(base_url: str, headers: dict) -> list[dict]:
    produtos = []
    pagina = 1
    while True:
        resp = request_com_retry(
            "GET",
            f"{base_url}/products",
            headers=headers,
            params={
                "page": pagina,
                "per_page": 200,
                "fields": "id,name,seo_title,seo_description,handle",
            },
            timeout=30,
        )
        resp.raise_for_status()
        lote = resp.json()
        if not lote:
            break
        produtos.extend(lote)
        print(f"  página {pagina}: {len(lote)} produtos carregados (total: {len(produtos)})")
        if len(lote) < 200:
            break
        pagina += 1
        time.sleep(DELAY_ENTRE_REQUESTS)
    return produtos


# ── execução principal ────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Corrige Título SEO, Descrição SEO e Título dos produtos (remove R$ e troca Maná por DiDue Brechó)."
    )
    parser.add_argument("--loja-nova", default="DiDue Brechó", help="Novo nome da loja (padrão: DiDue Brechó)")
    parser.add_argument("--dry-run", action="store_true", help="Apenas simula e mostra o que seria alterado, sem salvar")
    parser.add_argument("--apenas-seo", action="store_true", help="Atualiza somente seo_title e seo_description (ignora o nome do produto)")
    parser.add_argument("--limite", type=int, default=0, help="Limita o processamento a N produtos (útil para testes)")
    args = parser.parse_args()

    store_id = os.environ.get("NUVEMSHOP_STORE_ID")
    access_token = os.environ.get("NUVEMSHOP_ACCESS_TOKEN")
    if not store_id or not access_token:
        print("ERRO: defina NUVEMSHOP_STORE_ID e NUVEMSHOP_ACCESS_TOKEN no ambiente.")
        sys.exit(1)

    base_url = API_BASE_TEMPLATE.format(store_id=store_id)
    headers = get_headers(access_token)

    print("Buscando produtos da loja Nuvemshop...\n")
    todos = buscar_todos_produtos(base_url, headers)
    if args.limite:
        todos = todos[: args.limite]
    print(f"\nTotal analisado: {len(todos)} produtos.\n")

    para_atualizar = []

    for p in todos:
        pid = p["id"]
        nome_orig = extrair_texto(p.get("name", ""))
        seo_title_orig = extrair_texto(p.get("seo_title", ""))
        seo_desc_orig = extrair_texto(p.get("seo_description", ""))

        payload = {}

        # 1. Título SEO
        novo_seo_title = limpar_seo_title(seo_title_orig, args.loja_nova)
        if novo_seo_title and novo_seo_title != seo_title_orig:
            payload["seo_title"] = novo_seo_title

        # 2. Descrição SEO
        novo_seo_desc = limpar_seo_description(seo_desc_orig, args.loja_nova)
        if novo_seo_desc and novo_seo_desc != seo_desc_orig:
            payload["seo_description"] = novo_seo_desc

        # 3. Título do Produto (name) - caso não esteja restrito apenas a SEO
        if not args.apenas_seo:
            novo_nome = limpar_titulo_produto(nome_orig)
            if novo_nome and novo_nome != nome_orig:
                payload["name"] = {"pt": novo_nome}

        if payload:
            para_atualizar.append({
                "id": pid,
                "payload": payload,
                "nome_orig": nome_orig,
                "seo_title_orig": seo_title_orig,
                "seo_desc_orig": seo_desc_orig,
            })

    if not para_atualizar:
        print("Nenhum produto precisou de correção nos campos de SEO / título. Tudo em ordem!")
        return

    print(f"Encontrados {len(para_atualizar)} produto(s) para corrigir:\n")
    for item in para_atualizar:
        pid = item["id"]
        pl = item["payload"]
        print(f"  • Produto ID {pid} ({item['nome_orig']}):")
        if "seo_title" in pl:
            print(f"      [seo_title] antes : {item['seo_title_orig']!r}")
            print(f"                  depois: {pl['seo_title']!r}")
        if "seo_description" in pl:
            print(f"      [seo_desc]  antes : {item['seo_desc_orig']!r}")
            print(f"                  depois: {pl['seo_description']!r}")
        if "name" in pl:
            print(f"      [título]    antes : {item['nome_orig']!r}")
            print(f"                  depois: {pl['name']['pt']!r}")
        print()

    if args.dry_run:
        print(f"Total: {len(para_atualizar)} produto(s) seriam atualizados.")
        print("--dry-run ativo: nenhuma alteração foi realizada na loja.")
        return

    confirm = input(
        f"\nConfirma atualizar esses {len(para_atualizar)} produto(s) na Nuvemshop? (digite 'sim'): "
    )
    if confirm.strip().lower() != "sim":
        print("Operação cancelada pelo usuário.")
        return

    print("\nAplicando correções na Nuvemshop...")
    ok = 0
    for i, item in enumerate(para_atualizar, start=1):
        pid = item["id"]
        payload = item["payload"]
        payload["id"] = pid

        resp = request_com_retry(
            "PUT",
            f"{base_url}/products/{pid}",
            headers=headers,
            json=payload,
            timeout=30,
        )

        if resp.ok:
            campos_atualizados = [k for k in payload.keys() if k != "id"]
            print(f"  [{i}/{len(para_atualizar)}] ✅ ID {pid}: {', '.join(campos_atualizados)} atualizado(s)")
            ok += 1
        else:
            # Fallback caso a API prefira formato específico para seo_title
            erro_msg = resp.text[:140]
            print(f"  [{i}/{len(para_atualizar)}] ⚠️ ID {pid} aviso ({resp.status_code}): {erro_msg}")
            # Tenta campos individualmente
            sucesso_parcial = True
            for campo, valor in list(payload.items()):
                if campo == "id":
                    continue
                resp_indiv = request_com_retry(
                    "PUT",
                    f"{base_url}/products/{pid}",
                    headers=headers,
                    json={campo: valor},
                    timeout=30,
                )
                if not resp_indiv.ok and isinstance(valor, str):
                    # Tenta formato dict multilíngue se falhou como string simples
                    resp_indiv = request_com_retry(
                        "PUT",
                        f"{base_url}/products/{pid}",
                        headers=headers,
                        json={campo: {"pt": valor}},
                        timeout=30,
                    )
                if not resp_indiv.ok:
                    sucesso_parcial = False
                    print(f"      ❌ falha no campo '{campo}': {resp_indiv.status_code}")
            if sucesso_parcial:
                ok += 1
                print(f"      ✅ ID {pid} corrigido via tentativa campo a campo")

        time.sleep(DELAY_ENTRE_REQUESTS)

    print(f"\nConcluído! {ok} de {len(para_atualizar)} produto(s) atualizados com sucesso.")


if __name__ == "__main__":
    main()

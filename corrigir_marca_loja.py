# -*- coding: utf-8 -*-
"""
Corrige o nome de uma marca em TODOS OS PRODUTOS JÁ CADASTRADOS na Nuvemshop,
substituindo ocorrências nos campos: título, descrição e marca (brand).

A busca é case-insensitive (encontra "Lorena", "lorena", "LORENA" etc.).

Requisitos:
    pip install requests
    export NUVEMSHOP_STORE_ID="seu_id"
    export NUVEMSHOP_ACCESS_TOKEN="seu_token"

Uso padrão (Lorena → Lorane):
    python corrigir_marca_loja.py

Outros exemplos:
    python corrigir_marca_loja.py --de "Le lis blanc" --para "Le Lis Blanc"
    python corrigir_marca_loja.py --dry-run        # só mostra, não altera nada
    python corrigir_marca_loja.py --apenas-marca   # atualiza só o campo brand, ignora título/descrição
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


# ── helpers ────────────────────────────────────────────────────────────────────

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
        "User-Agent": "ManaBrecho (contato@manabrecho.com.br)",
    }


def extrair_texto(campo) -> str:
    """Nuvemshop retorna name/description como dict multilíngue ou string."""
    if isinstance(campo, str):
        return campo
    if isinstance(campo, dict):
        return campo.get("pt") or next((v for v in campo.values() if v), "") or ""
    return ""


def substituir(texto: str, de: str, para: str) -> str:
    return re.sub(re.escape(de), para, texto, flags=re.IGNORECASE)


def tem_ocorrencia(texto: str, de: str) -> bool:
    return bool(re.search(re.escape(de), texto, flags=re.IGNORECASE))


# ── busca ──────────────────────────────────────────────────────────────────────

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
                "fields": "id,name,description,brand,seo_title,seo_description",
            },
            timeout=30,
        )
        resp.raise_for_status()
        lote = resp.json()
        if not lote:
            break
        produtos.extend(lote)
        print(f"  página {pagina}: {len(lote)} produtos (total: {len(produtos)})")
        if len(lote) < 200:
            break
        pagina += 1
        time.sleep(DELAY_ENTRE_REQUESTS)
    return produtos


# ── main ───────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Corrige nome de marca em título, descrição, brand e SEO (título SEO e descrição SEO) de todos os produtos da loja."
    )
    parser.add_argument("--de",           default="Lorena", help="Texto incorreto a substituir (padrão: Lorena)")
    parser.add_argument("--para",         default="Iorane", help="Texto correto (padrão: Iorane)")
    parser.add_argument("--dry-run",      action="store_true", help="Apenas mostra o que seria alterado, sem salvar")
    parser.add_argument("--apenas-marca", action="store_true", help="Atualiza só o campo brand (ignora título, descrição e SEO)")
    args = parser.parse_args()

    store_id     = os.environ.get("NUVEMSHOP_STORE_ID")
    access_token = os.environ.get("NUVEMSHOP_ACCESS_TOKEN")
    if not store_id or not access_token:
        print("ERRO: defina NUVEMSHOP_STORE_ID e NUVEMSHOP_ACCESS_TOKEN.")
        sys.exit(1)

    base_url = API_BASE_TEMPLATE.format(store_id=store_id)
    headers  = get_headers(access_token)

    print(f"Buscando todos os produtos da loja (procurando '{args.de}')...\n")
    todos = buscar_todos_produtos(base_url, headers)
    print(f"\nTotal na loja: {len(todos)} produtos.\n")

    # ── detecta quais precisam ser atualizados ─────────────────────────────────
    para_atualizar = []  # lista de (produto, payload_patch, detalhes)

    for p in todos:
        titulo_orig    = extrair_texto(p.get("name", ""))
        desc_orig      = extrair_texto(p.get("description", ""))
        brand_orig     = (p.get("brand") or "")
        seo_title_orig = extrair_texto(p.get("seo_title", ""))
        seo_desc_orig  = extrair_texto(p.get("seo_description", ""))

        payload = {}
        mudancas = {}

        if not args.apenas_marca:
            # 1. Título do produto
            titulo_novo = substituir(titulo_orig, args.de, args.para)
            if titulo_novo != titulo_orig:
                payload["name"] = {"pt": titulo_novo}
                mudancas["título"] = (titulo_orig, titulo_novo)

            # 2. Descrição do produto
            desc_nova = substituir(desc_orig, args.de, args.para)
            if desc_nova != desc_orig:
                payload["description"] = {"pt": desc_nova}
                mudancas["descrição"] = (desc_orig[:60] + "...", desc_nova[:60] + "...")

            # 3. Título SEO
            seo_title_novo = substituir(seo_title_orig, args.de, args.para)
            if seo_title_novo != seo_title_orig:
                payload["seo_title"] = seo_title_novo
                mudancas["título SEO"] = (seo_title_orig, seo_title_novo)

            # 4. Descrição SEO
            seo_desc_nova = substituir(seo_desc_orig, args.de, args.para)
            if seo_desc_nova != seo_desc_orig:
                payload["seo_description"] = seo_desc_nova
                mudancas["descrição SEO"] = (seo_desc_orig[:60] + "...", seo_desc_nova[:60] + "...")

        # 5. Marca (brand)
        brand_novo = substituir(brand_orig, args.de, args.para)
        if brand_novo != brand_orig:
            payload["brand"] = brand_novo
            mudancas["marca"] = (brand_orig, brand_novo)

        if payload:
            para_atualizar.append((p, payload, titulo_orig, mudancas))

    # ── relatório ──────────────────────────────────────────────────────────────
    if not para_atualizar:
        print(f"Nenhum produto com '{args.de}' encontrado. Nada a fazer.")
        return

    print(f"{len(para_atualizar)} produto(s) com '{args.de}':\n")
    for p, payload, titulo, mudancas in para_atualizar:
        print(f"  • ID {p['id']} ({titulo[:50]}):")
        for campo, (ant, dep) in mudancas.items():
            print(f"      [{campo}] antes : {ant!r}")
            print(f"              depois: {dep!r}")
        print()

    if args.dry_run:
        print(f"\nTotal: {len(para_atualizar)} produto(s) seriam atualizados.")
        print("--dry-run ativo: nenhuma alteração foi realizada na loja.")
        return

    # ── confirmação ────────────────────────────────────────────────────────────
    confirm = input(f"\nConfirma: corrigir '{args.de}' → '{args.para}' nesses {len(para_atualizar)} produto(s)? (digite 'sim'): ")
    if confirm.strip().lower() != "sim":
        print("Cancelado.")
        return

    # ── atualiza ───────────────────────────────────────────────────────────────
    ok = 0
    for p, payload, titulo, mudancas in para_atualizar:
        pid = p["id"]
        payload["id"] = pid
        resp = request_com_retry(
            "PUT",
            f"{base_url}/products/{pid}",
            headers=headers,
            json=payload,
            timeout=30,
        )
        if resp.ok:
            campos = [k for k in payload.keys() if k != "id"]
            print(f"  ✅ {pid}  {titulo[:50]}  → {campos}")
            ok += 1
        else:
            # Fallback campo a campo se envio em lote for recusado
            sucesso_parcial = True
            for campo, valor in list(payload.items()):
                if campo == "id":
                    continue
                r_field = request_com_retry(
                    "PUT",
                    f"{base_url}/products/{pid}",
                    headers=headers,
                    json={campo: valor},
                    timeout=30,
                )
                if not r_field.ok and isinstance(valor, str):
                    r_field = request_com_retry(
                        "PUT",
                        f"{base_url}/products/{pid}",
                        headers=headers,
                        json={campo: {"pt": valor}},
                        timeout=30,
                    )
                if not r_field.ok:
                    sucesso_parcial = False
                    print(f"      ❌ {pid} falha no campo '{campo}': {r_field.status_code}")
            if sucesso_parcial:
                print(f"  ✅ {pid}  {titulo[:50]}  → corrigido campo a campo")
                ok += 1
            else:
                print(f"  ❌ {pid}  ERRO {resp.status_code}: {resp.text[:120]}")
        time.sleep(DELAY_ENTRE_REQUESTS)

    print(f"\n{ok} de {len(para_atualizar)} produto(s) corrigido(s) com sucesso.")


if __name__ == "__main__":
    main()

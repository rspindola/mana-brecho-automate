"""
Baixador de posts do Instagram POR URL (fotos + legenda), organizado por pasta.

Usa o endpoint público de embed do Instagram (/p/{shortcode}/embed/captioned/)
que retorna HTML com as imagens reais, sem depender do GraphQL bloqueado.

Cada post vira uma pasta:
    downloads/
        2024-06-01_18-30-00_ABC123/
            foto_1.jpg
            foto_2.jpg   (se for carrossel)
            legenda.txt

Requisitos:
    pip install requests

Uso:
    1) Exporte os cookies do instagram.com no browser (extensão "Get cookies.txt LOCALLY"
       no Chrome ou "cookies.txt" no Firefox) e salve como instagram_cookies.txt

    2) Crie um arquivo urls.txt com uma URL de post por linha

    3) Rode:
        python baixar_por_url.py urls.txt --cookies instagram_cookies.txt

Observações:
- Se der erro, exporte os cookies novamente do browser e tente de novo.
- Cookies expiram; reexporte se ficarem mais de alguns dias sem uso.
"""

import argparse
import http.cookiejar
import json
import os
import random
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import requests


# ---------------------------------------------------------------------------
# Headers
# ---------------------------------------------------------------------------
HEADERS_PAGINA = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/130.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
    # Accept-Encoding NÃO setado explicitamente: o requests anuncia só gzip/deflate
    # que ele sabe descomprimir. Se mandarmos "br" (brotli) sem o pacote brotli
    # instalado, o Instagram responde com brotli e o requests não decomprime → HTML corrompido.
    "Upgrade-Insecure-Requests": "1",
}

HEADERS_EMBED = {
    **HEADERS_PAGINA,
    "Accept": "text/html,*/*",
    "Sec-Fetch-Dest": "iframe",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "same-origin",
    "Referer": "https://www.instagram.com/",
}

HEADERS_IMAGEM = {
    "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
    "Referer": "https://www.instagram.com/",
    "Sec-Fetch-Dest": "image",
    "Sec-Fetch-Mode": "no-cors",
    "Sec-Fetch-Site": "cross-site",
}


# ---------------------------------------------------------------------------
# Sessão HTTP
# ---------------------------------------------------------------------------
def criar_sessao(cookie_file: str) -> requests.Session:
    path = Path(cookie_file)
    if not path.exists():
        print(f"ERRO: arquivo de cookies '{cookie_file}' não encontrado.")
        sys.exit(1)

    jar = http.cookiejar.MozillaCookieJar()
    jar.load(str(path), ignore_discard=True, ignore_expires=True)

    session = requests.Session()
    session.headers.update(HEADERS_PAGINA)
    session.cookies.update(jar)

    csrf = next((c.value for c in jar if c.name == "csrftoken"), None)
    if csrf:
        session.headers["X-CSRFToken"] = csrf

    n = len(list(jar))
    print(f"Cookies carregados de '{cookie_file}'. ({n} cookies)")
    return session


# ---------------------------------------------------------------------------
# Utilitários
# ---------------------------------------------------------------------------
def extrair_shortcode(url: str) -> str | None:
    match = re.search(r"instagram\.com/(?:p|reel)/([A-Za-z0-9_-]+)", url)
    return match.group(1) if match else None


def _dedup(lst: list) -> list:
    seen = set()
    result = []
    for item in lst:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


# ---------------------------------------------------------------------------
# Busca de dados via endpoint embed
# ---------------------------------------------------------------------------
def buscar_dados_post(session: requests.Session, shortcode: str) -> dict:
    """
    Busca metadados e URLs de imagem via /p/{shortcode}/embed/captioned/.

    Estratégia:
    1. Faz warm-up na página do post antes do embed (Instagram serve resposta diferente sem isso)
    2. Filtra <img> com path t51.82787-15 (fotos do post; -19 = avatar do perfil)
    3. Tenta extrair caption de JSON embutido nos scripts do embed
    4. Tenta extrair data de timestamp embutido nos scripts
    """
    post_url = f"https://www.instagram.com/p/{shortcode}/"

    # Warm-up: visita a página do post antes do embed.
    # O Instagram retorna HTML diferente no embed se a sessão não passou pela página principal primeiro.
    session.get(post_url, headers=HEADERS_PAGINA, timeout=15, allow_redirects=True)

    embed_url = f"https://www.instagram.com/p/{shortcode}/embed/captioned/"
    resp = session.get(embed_url, headers=HEADERS_EMBED, timeout=20, allow_redirects=True)

    if resp.status_code == 404:
        raise Exception("Post não encontrado (404) — pode ter sido apagado.")
    if "login" in resp.url:
        raise Exception("Redirecionou para login — cookies expirados ou inválidos.")
    if resp.status_code != 200:
        raise Exception(f"HTTP {resp.status_code}")

    html = resp.text

    # --- 1. Imagens do post (t51.82787-15 = fotos; t51.82787-19 = avatar) ---

    # Regex idêntico ao do debug_post.py (comprovado que funciona no embed):
    # busca src= de qualquer <img> que aponte para scontent.
    # NÃO capturamos srcset: contém múltiplas URLs + descritores de largura ("1254w,...")
    # que quebram o download. O src já traz a imagem principal em boa resolução.
    all_srcs = re.findall(r'<img[^>]+src="(https://[^"]+scontent[^"]+)"', html)
    all_srcs = [u.replace("&amp;", "&") for u in all_srcs]

    # Fotos do post: path /t51.82787-15/  (avatar = /t51.82787-19/)
    img_urls = _dedup([u for u in all_srcs if "t51.82787-15" in u])

    if not img_urls:
        # Fallback: qualquer scontent que não seja avatar
        img_urls = _dedup([u for u in all_srcs if "t51.82787-19" not in u])

    if not img_urls:
        raise Exception(
            "Nenhuma imagem encontrada no embed. "
            "Pode ser vídeo/reel, post privado, ou o embed está bloqueado."
        )

    # --- 2. Caption ---
    caption = _extrair_caption(html)

    # --- 3. Data ---
    taken_at = _extrair_timestamp(html)

    typename = "GraphSidecar" if len(img_urls) > 1 else "GraphImage"

    return {
        "shortcode": shortcode,
        "display_url": img_urls[0],
        "caption": caption,
        "date_utc": taken_at,
        "typename": typename,
        "sidecar_images": img_urls,
    }


def _extrair_caption(html: str) -> str:
    """Tenta extrair a legenda do post do HTML do embed."""
    # Tentativa 1: JSON embutido nos scripts — procura campo "text" próximo a "edge_media_to_caption"
    m = re.search(r'"edge_media_to_caption".*?"text":"((?:[^"\\]|\\.)*?)"', html, re.DOTALL)
    if m:
        try:
            return json.loads(f'"{m.group(1)}"')
        except Exception:
            return m.group(1)

    # Tentativa 2: tag <div class="Caption"> do embed
    m = re.search(r'class="[^"]*Caption[^"]*"[^>]*>(.*?)</div>', html, re.DOTALL)
    if m:
        return re.sub(r"<[^>]+>", "", m.group(1)).strip()

    # Tentativa 3: og:description (às vezes presente no embed)
    m = re.search(r'<meta[^>]+property="og:description"[^>]+content="([^"]+)"', html)
    if m:
        return m.group(1)

    return ""


def _extrair_timestamp(html: str) -> int:
    """Tenta extrair o timestamp de criação do post."""
    m = re.search(r'"taken_at_timestamp"\s*:\s*(\d+)', html)
    if m:
        return int(m.group(1))
    m = re.search(r'"taken_at"\s*:\s*(\d+)', html)
    if m:
        return int(m.group(1))
    return int(time.time())


# ---------------------------------------------------------------------------
# Download de imagem
# ---------------------------------------------------------------------------
def baixar_imagem(session: requests.Session, img_url: str, dest_stem: Path, mtime: int) -> Path:
    resp = session.get(img_url, headers=HEADERS_IMAGEM, timeout=30, stream=True)
    resp.raise_for_status()

    content_type = resp.headers.get("Content-Type", "image/jpeg")
    ext = ".jpg" if ("jpeg" in content_type or "jpg" in content_type) else ".png"
    dest = dest_stem.with_suffix(ext)

    with open(dest, "wb") as f:
        for chunk in resp.iter_content(chunk_size=8192):
            f.write(chunk)

    os.utime(dest, (mtime, mtime))
    return dest


# ---------------------------------------------------------------------------
# Loop principal
# ---------------------------------------------------------------------------
def baixar_por_urls(
    urls_file: str,
    destino: str,
    cookie_file: str,
    delay_min: float,
    delay_max: float,
):
    session = criar_sessao(cookie_file)

    base_path = Path(destino)
    base_path.mkdir(parents=True, exist_ok=True)
    ja_baixados = {p.name.split("_")[-1] for p in base_path.iterdir() if p.is_dir()}

    urls_path = Path(urls_file)
    if not urls_path.exists():
        print(f"ERRO: arquivo '{urls_file}' não encontrado em ({Path.cwd()}).")
        sys.exit(1)

    raw_text = urls_path.read_text(encoding="utf-8-sig", errors="ignore")
    urls = [l.strip() for l in raw_text.splitlines() if "instagram.com" in l]

    if not urls:
        print(f"ATENÇÃO: nenhuma URL válida encontrada em '{urls_file}'.")
        sys.exit(1)

    print(f"{len(urls)} URLs encontradas em {urls_file}.\n")

    count = 0
    erros = 0
    for i, url in enumerate(urls, start=1):
        shortcode = extrair_shortcode(url)
        if not shortcode:
            print(f"[{i}] URL inválida, pulando: {url}")
            continue

        if shortcode in ja_baixados:
            print(f"[{i}] Post {shortcode} já baixado, pulando.")
            continue

        # Buscar metadados
        try:
            post = buscar_dados_post(session, shortcode)
        except Exception as e:
            print(f"[{i}] Erro ao buscar post {shortcode}: {e}")
            erros += 1
            continue

        # Criar pasta do post
        date_str = datetime.fromtimestamp(post["date_utc"]).strftime("%Y-%m-%d_%H-%M-%S")
        post_folder = base_path / f"{date_str}_{shortcode}"
        post_folder.mkdir(parents=True, exist_ok=True)

        # Baixar imagens
        imagens_baixadas = 0
        try:
            for j, img_url in enumerate(post["sidecar_images"], start=1):
                dest_stem = post_folder / f"foto_{j}"
                baixar_imagem(session, img_url, dest_stem, post["date_utc"])
                imagens_baixadas += 1
        except Exception as e:
            print(f"[{i}] Erro ao baixar mídia do post {shortcode}: {e}")

        # Salvar legenda
        (post_folder / "legenda.txt").write_text(post["caption"], encoding="utf-8")

        count += 1
        print(f"[{i}] ✓ {shortcode} → {post_folder.name}  ({imagens_baixadas} foto(s))")

        if i < len(urls):
            pausa = random.uniform(delay_min, delay_max)
            print(f"    aguardando {pausa:.1f}s...")
            time.sleep(pausa)

    print(f"\nConcluído. {count} posts baixados, {erros} erros — pasta '{destino}'.")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Baixa posts do Instagram por URL, usando cookies do browser."
    )
    parser.add_argument("urls_file", help="Arquivo .txt com uma URL de post por linha")
    parser.add_argument("--destino", default="downloads", help="Pasta de destino (padrão: downloads)")
    parser.add_argument(
        "--cookies",
        required=True,
        metavar="ARQUIVO",
        help="Arquivo de cookies Netscape exportado do browser (obrigatório)",
    )
    parser.add_argument("--delay-min", type=float, default=8.0, help="Pausa mínima em segundos entre posts (padrão: 8)")
    parser.add_argument("--delay-max", type=float, default=15.0, help="Pausa máxima em segundos entre posts (padrão: 15)")
    args = parser.parse_args()

    baixar_por_urls(args.urls_file, args.destino, args.cookies, args.delay_min, args.delay_max)

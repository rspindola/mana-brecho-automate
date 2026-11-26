"""Script de diagnóstico: mostra o que o Instagram retorna para um post."""
import http.cookiejar
import re
import sys
import requests

SHORTCODE = "DfnpY2_lDs8"
COOKIE_FILE = "instagram_cookies.txt"

jar = http.cookiejar.MozillaCookieJar()
jar.load(COOKIE_FILE, ignore_discard=True, ignore_expires=True)

session = requests.Session()
session.headers.update({
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/130.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
})
session.cookies.update(jar)

# ---- Página principal do post ----
url = f"https://www.instagram.com/p/{SHORTCODE}/"
resp = session.get(url, timeout=20, allow_redirects=True)
html = resp.text

print("=== PÁGINA PRINCIPAL ===")
print(f"Status: {resp.status_code} | URL final: {resp.url}")

# og:image
og_image = re.search(r'<meta[^>]+property="og:image"[^>]+content="([^"]+)"', html)
print(f'\nog:image  → {og_image.group(1) if og_image else "NÃO ENCONTRADO"}')

# og:description (legenda)
og_desc = re.search(r'<meta[^>]+property="og:description"[^>]+content="([^"]+)"', html)
print(f'og:desc   → {og_desc.group(1)[:120] if og_desc else "NÃO ENCONTRADO"}')

# og:video (para detectar reels)
og_video = re.search(r'<meta[^>]+property="og:video"[^>]+content="([^"]+)"', html)
print(f'og:video  → {og_video.group(1)[:80] if og_video else "NÃO ENCONTRADO"}')

# Todas URLs scontent (CDN de imagens)
scontent_urls = re.findall(r'https://scontent[^\s"\'<>\\]+', html)
print(f'\nURLs scontent encontradas: {len(scontent_urls)}')
for u in scontent_urls[:5]:
    print(f'  {u[:120]}')

# ---- Endpoint embed ----
print("\n=== ENDPOINT EMBED ===")
embed_url = f"https://www.instagram.com/p/{SHORTCODE}/embed/captioned/"
embed_headers = {**session.headers, "Accept": "text/html,*/*", "Sec-Fetch-Dest": "iframe", "Sec-Fetch-Mode": "navigate", "Referer": "https://www.instagram.com/"}
resp_embed = session.get(embed_url, headers=embed_headers, timeout=20)
embed_html = resp_embed.text
print(f"Status: {resp_embed.status_code} | Tamanho: {len(embed_html)} chars")

# Imagens no embed
embed_imgs = re.findall(r'<img[^>]+src="(https://[^"]+scontent[^"]+)"', embed_html)
print(f"Imagens <img src=scontent> no embed: {len(embed_imgs)}")
for u in embed_imgs[:3]:
    print(f"  {u[:120]}")

# display_url no embed
embed_display = re.findall(r'"display_url":"([^"]+)"', embed_html)
print(f'display_url no embed: {len(embed_display)}')
if embed_display:
    print(f'  {embed_display[0][:100]}')

# Shortcode media no embed
embed_sc = re.findall(r'"shortcode_media"', embed_html)
print(f'"shortcode_media" no embed: {len(embed_sc)}')

print("\nHTML do embed salvo em debug_embed.html")
with open("debug_embed.html", "w", encoding="utf-8") as f:
    f.write(embed_html)

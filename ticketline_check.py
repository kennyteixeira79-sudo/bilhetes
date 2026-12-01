#!/usr/bin/env python3
"""Relatório diário de disponibilidade de bilhetes (Ticketline).

Uso:
  python3 ticketline_check.py                 # lê os URLs de eventos.txt (ao lado do script)
  python3 ticketline_check.py URL [URL ...]   # verifica só estes URLs

Aceita páginas de sessão (.../sessao/...) e de evento da Ticketline; numa
página de evento verifica todas as sessões listadas.
Preços = valor facial (sem a taxa da Ticketline).
Exit code: 0 = alguma zona disponível; 1 = tudo esgotado; 2 = algum erro/URL não suportado.
"""
import html
import json
import re
import sys
import urllib.request
from pathlib import Path
from urllib.parse import urljoin, urlparse

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/130 Safari/537.36"
ZONE_INFO_RE = re.compile(r"data-zone-info='([^']*)'")
SESSION_LINK_RE = re.compile(r'href="(/evento/[^"]+/sessao/[^"]+)"')
DEFAULT_LIST = Path(__file__).with_name("eventos.txt")


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")


def text(fragment):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


def title_of(page, fallback):
    m = re.search(r"<title>(.*?)</title>", page, re.S)
    return text(m.group(1)).replace("Bilhetes ", "").replace(" - Ticketline", "") if m else fallback


def report_session(url):
    """Imprime as zonas de uma sessão. Devolve (tem_disponivel, ok)."""
    page = fetch(url)
    zones = [json.loads(html.unescape(z)) for z in ZONE_INFO_RE.findall(page)]
    print(f"\n{title_of(page, url)}\n  {url}")
    if not zones:
        print("  ! nenhuma zona encontrada (layout mudou ou sessão sem venda online)")
        return False, False
    total = 0
    for z in zones:
        n = z.get("seats_available") or 0
        total += n
        price = (z.get("seats_price") or {}).get("total_amount")
        price = f"{price:.2f}€".replace(".", ",") if isinstance(price, (int, float)) else "?"
        status = f"{n} lugares" if n else "ESGOTADO"
        print(f"  {z.get('name', '?'):<25} {price:>9}  {status}")
    return total > 0, True


def check(url):
    host = urlparse(url).netloc
    if host != "www.ticketline.pt":
        print(f"\n{url}\n  ! site não suportado ({host})")
        return False, False
    if "/sessao/" in url:
        return report_session(url)
    page = fetch(url)
    sessions = sorted({urljoin(url, s) for s in SESSION_LINK_RE.findall(page)})
    if not sessions:
        print(f"\n{title_of(page, url)}\n  {url}\n  ! nenhuma sessão à venda encontrada")
        return False, False
    any_av, all_ok = False, True
    for s in sessions:
        av, ok = report_session(s)
        any_av, all_ok = any_av or av, all_ok and ok
    return any_av, all_ok


def load_urls(argv):
    if argv:
        return argv
    lines = DEFAULT_LIST.read_text(encoding="utf-8").splitlines()
    return [l.strip() for l in lines if l.strip() and not l.lstrip().startswith("#")]


def main(argv):
    any_av, all_ok = False, True
    for url in load_urls(argv):
        try:
            av, ok = check(url)
        except Exception as e:  # noqa: BLE001 - reportar e continuar com os restantes
            print(f"\n{url}\n  ! erro: {e}")
            av, ok = False, False
        any_av, all_ok = any_av or av, all_ok and ok
    if not all_ok:
        return 2
    return 0 if any_av else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

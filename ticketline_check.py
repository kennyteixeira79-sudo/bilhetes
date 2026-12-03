#!/usr/bin/env python3
"""Relatório de disponibilidade de bilhetes (Ticketline), com variação face ao relatório anterior.

Uso:
  python3 ticketline_check.py              # lê eventos.txt, compara com historico.json e atualiza-o
  python3 ticketline_check.py --no-save    # compara mas não grava o histórico

Se existir anterior.json (um relatório no formato de ultimo.json), a variação é
calculada face a ele em vez de historico.json. Cada execução grava ultimo.json.

eventos.txt: um URL por linha (página de evento ou de sessão da Ticketline).
Opcionalmente "URL | Nome curto" para dar nome ao espetáculo.

Saída: um bloco legível por espetáculo e, no fim, uma linha "RESUMO: ..." pronta
para notificação/email. Preços = valor facial (sem a taxa da Ticketline).
Exit code: 0 = alguma zona disponível; 1 = tudo esgotado; 2 = algum erro/URL não suportado.
"""
import html
import json
import re
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse
from zoneinfo import ZoneInfo

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/130 Safari/537.36"
ZONE_INFO_RE = re.compile(r"data-zone-info='([^']*)'")
SESSION_LINK_RE = re.compile(r'href="(/evento/[^"]+/sessao/[^"]+)"')
DATE_RE = re.compile(r"(\d{1,2}) (\w{3}) (\d{4})")
MONTHS = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]
SMALL_WORDS = {"em", "de", "do", "da", "dos", "das", "e"}
HERE = Path(__file__).parent
EVENTS_FILE = HERE / "eventos.txt"
HISTORY_FILE = HERE / "historico.json"
PREVIOUS_FILE = HERE / "anterior.json"
LATEST_FILE = HERE / "ultimo.json"
HISTORY_KEEP = 60
LISBON = ZoneInfo("Europe/Lisbon")


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")


def text(fragment):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


def zone_name(raw):
    words = raw.strip().split()
    out = []
    for i, w in enumerate(words):
        lw = w.lower()
        out.append(lw if i and lw in SMALL_WORDS else lw[:1].upper() + lw[1:])
    return " ".join(out)


def parse_title(page, alias):
    m = re.search(r"<title>(.*?)</title>", page, re.S)
    title = text(m.group(1)).replace("Bilhetes ", "").replace(" - Ticketline", "") if m else ""
    name = alias or title.split(" | ")[0].strip() or "?"
    d = DATE_RE.search(title)
    sort_key, label = (9999, 99, 99), ""
    if d and d.group(2).lower() in MONTHS:
        day, mon, year = int(d.group(1)), MONTHS.index(d.group(2).lower()) + 1, int(d.group(3))
        sort_key, label = (year, mon, day), f"{day} {MONTHS[mon - 1]}"
    return name, label, sort_key


def read_session(url, alias):
    page = fetch(url)
    name, label, sort_key = parse_title(page, alias)
    zones = []
    for raw in ZONE_INFO_RE.findall(page):
        z = json.loads(html.unescape(raw))
        price = (z.get("seats_price") or {}).get("total_amount")
        zones.append({"zona": zone_name(z.get("name", "?")),
                      "lugares": int(z.get("seats_available") or 0),
                      "preco": price})
    return {"url": url, "nome": name, "data": label, "ordem": sort_key, "zonas": zones}


def expand(url, alias):
    if urlparse(url).netloc != "www.ticketline.pt":
        raise ValueError(f"site não suportado ({urlparse(url).netloc})")
    if "/sessao/" in url:
        return [read_session(url, alias)]
    page = fetch(url)
    sessions = sorted({urljoin(url, s) for s in SESSION_LINK_RE.findall(page)})
    if not sessions:
        raise ValueError("nenhuma sessão à venda encontrada")
    return [read_session(s, alias) for s in sessions]


def load_events():
    out = []
    for line in EVENTS_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        url, _, alias = line.partition("|")
        out.append((url.strip(), alias.strip() or None))
    return out


def session_key(url):
    return url.rstrip("/").rsplit("/", 1)[-1]


def load_previous():
    try:
        hist = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        hist = []
    prev = hist[-1] if hist else None
    try:
        prev = json.loads(PREVIOUS_FILE.read_text(encoding="utf-8")) or prev
    except FileNotFoundError:
        pass
    if prev:  # aceita registos antigos indexados pelo URL
        prev["sessoes"] = {session_key(k): v for k, v in prev.get("sessoes", {}).items()}
    return hist, prev


def delta_str(now, before):
    if before is None:
        return ""
    d = now - before
    return " (=)" if d == 0 else f" ({'+' if d > 0 else '−'}{abs(d)})"


def main(argv):
    save = "--no-save" not in argv
    hist, prev = load_previous()
    prev_map = (prev or {}).get("sessoes", {})
    shows, errors = [], []
    for url, alias in load_events():
        try:
            shows.extend(expand(url, alias))
        except Exception as e:  # noqa: BLE001 - reportar e continuar
            errors.append(f"{alias or url}: {e}")

    shows.sort(key=lambda s: tuple(s["ordem"]))
    now = datetime.now(timezone.utc)
    blocks, any_av = [], False
    if prev:
        since = datetime.fromisoformat(prev["quando"]).astimezone(LISBON)
        print(f"Variação face ao relatório de {since:%d/%m %H:%M} (Lisboa)")
    else:
        print("Sem relatório anterior: variação a partir do próximo.")

    for s in shows:
        before = prev_map.get(session_key(s["url"]), {})
        print(f"\n{s['nome']} | {s['data']}\n  {s['url']}")
        if not s["zonas"]:
            errors.append(f"{s['nome']}: nenhuma zona encontrada")
            print("  ! nenhuma zona encontrada")
            continue
        available, sold_out = [], False
        for z in s["zonas"]:
            n, b = z["lugares"], before.get(z["zona"])
            price = f"{z['preco']:.2f}€".replace(".", ",") if isinstance(z["preco"], (int, float)) else "?"
            status = f"{n} lugares" if n else "ESGOTADO"
            print(f"  {z['zona']:<25} {price:>9}  {status}{delta_str(n, b)}")
            if n:
                available.append((z["zona"], n, b))
            else:
                sold_out = True
        any_av = any_av or bool(available)
        if not available:
            body = "esgotado"
        elif len(s["zonas"]) == 1:
            zn, n, b = available[0]
            body = f"{n} lugares{delta_str(n, b)}"
        else:
            body = ", ".join(f"{zn} {n}{delta_str(n, b)}" for zn, n, b in available)
            if sold_out:
                body += " (resto esgotado)"
        blocks.append(f"🎸 {s['nome'].upper()} {s['data']} → {body}")

    resumo = " ".join(blocks)
    if errors:
        resumo = "⚠ Erro: " + "; ".join(errors) + (" " + resumo if resumo else "")
    print(f"\nRESUMO: {resumo}")

    if save and shows:
        snap = {"quando": now.isoformat(timespec="seconds"),
                "sessoes": {session_key(s["url"]): {z["zona"]: z["lugares"] for z in s["zonas"]} for s in shows},
                "nomes": {session_key(s["url"]): f"{s['nome']} · {s['data']}" for s in shows}}
        hist = (hist + [snap])[-HISTORY_KEEP:]
        HISTORY_FILE.write_text(json.dumps(hist, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        LATEST_FILE.write_text(json.dumps(snap, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"DOC_ID: {now:%Y-%m-%dT%H-%M-%SZ}")

    if errors:
        return 2
    return 0 if any_av else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

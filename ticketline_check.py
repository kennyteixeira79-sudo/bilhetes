#!/usr/bin/env python3
"""Relatório de disponibilidade de bilhetes (Ticketline), com variação face ao relatório anterior.

Uso:
  python3 ticketline_check.py              # lê eventos.txt, compara com anterior.json e grava ultimo.json
  python3 ticketline_check.py --no-save    # compara mas não grava ultimo.json

A variação é calculada face a anterior.json (um relatório no formato de ultimo.json;
historico.json fica só como base antiga). O histórico vive na base de dados da página
"Histórico de bilhetes" (ver README).

eventos.txt: um URL por linha (página de evento ou de sessão da Ticketline, ou
página "Escolha do Sector" da BOL).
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
EXCLUDE_ZONES_RE = re.compile(r"^(camarote|mobilidade condicionada)", re.I)  # zonas que não interessam
LISBON = ZoneInfo("Europe/Lisbon")


def fetch(url, want_url=False):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        body = r.read().decode("utf-8", "replace")
        return (body, r.geturl()) if want_url else body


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
    page, final = fetch(url, want_url=True)
    if urlparse(final).path.rstrip("/") == "/vip":  # pré-venda: pede código de acesso
        label, sort_key = "", (9999, 99, 99)
        ts = re.search(r"_(\d{10})$", url.rstrip("/"))
        if ts:
            d = datetime.fromtimestamp(int(ts.group(1)), LISBON)
            label, sort_key = f"{d.day} {MONTHS[d.month - 1]}", (d.year, d.month, d.day)
        name = alias or url.split("/evento/")[1].split("/")[0].rsplit("-", 1)[0].replace("-", " ").title()
        return {"url": url, "nome": name, "data": label, "ordem": sort_key, "zonas": [],
                "sem_venda": "só em pré-venda com código, ainda sem venda ao público"}
    name, label, sort_key = parse_title(page, alias)
    zones = []
    for raw in ZONE_INFO_RE.findall(page):
        z = json.loads(html.unescape(raw))
        if EXCLUDE_ZONES_RE.search(z.get("name", "").strip()):
            continue
        price = (z.get("seats_price") or {}).get("total_amount")
        zones.append({"zona": zone_name(z.get("name", "?")),
                      "lugares": int(z.get("seats_available") or 0),
                      "preco": price})
    return {"url": url, "nome": name, "data": label, "ordem": sort_key, "zonas": zones}


BOL_URL_RE = re.compile(r"/Comprar/Bilhetes/(\d+)/(\d+)")
BOL_ROW_RE = re.compile(r'<tr class="([^"]*)" title="([^"]*)" data-sector="(\d+)"[^>]*>(.*?)</tr>', re.S)


def read_bol(url, alias):
    """BOL: tabela de sectores + contagem de lugares livres no mapa de cada sector.
    Sectores sem mapa (plateia em pé) só dizem livre/esgotado: lugares = None."""
    m = BOL_URL_RE.search(url)
    if not m:
        raise ValueError("link BOL não suportado (usa o link da página 'Escolha do Sector')")
    base = f"https://www.bol.pt/Comprar/Bilhetes/{m.group(1)}/{m.group(2)}"
    page = fetch(base + "/Sectores")
    og = re.search(r'og:title" content="([^"]*)"', page)
    name = alias or (zone_name(html.unescape(og.group(1)).split(" - ")[0]) if og else "?")
    d = DATE_RE.search(text(page))
    sort_key, label = (9999, 99, 99), ""
    if d and d.group(2).lower() in MONTHS:
        day, mon, year = int(d.group(1)), MONTHS.index(d.group(2).lower()) + 1, int(d.group(3))
        sort_key, label = (year, mon, day), f"{day} {MONTHS[mon - 1]}"
    zones, seen = [], set()
    for cls, title, sector, body in BOL_ROW_RE.findall(page):
        if sector in seen or EXCLUDE_ZONES_RE.search(html.unescape(title).strip()):
            continue
        seen.add(sector)
        cells = [text(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", body, re.S)]
        pm = re.search(r"(\d+),(\d{2})", " ".join(cells))
        price = float(f"{pm.group(1)}.{pm.group(2)}") if pm else None
        n = 0
        if "disponivel" in cls:
            seats, final = fetch(f"{base}/{sector}/Lugares", want_url=True)
            n = None if final.rstrip("/").endswith("Sectores") else len(re.findall(r'class=" lugar livre[ "]', seats))
        zones.append({"zona": zone_name(html.unescape(title)), "lugares": n, "preco": price})
    if not zones:
        raise ValueError("nenhum sector encontrado na BOL")
    return {"url": base, "chave": f"bol_{m.group(1)}_{m.group(2)}", "nome": name,
            "data": label, "ordem": sort_key, "zonas": zones}


SLB_LIST = "https://www.slbenfica.pt/pt-pt/bilhetes"
SLB_STATUS_RE = re.compile(r"<p>\s*((?:Temporariamente\s+)?esgotado|Exclusivo\s+a\s[^<]{3,60}|Por\s+iniciar|"
                           r"Lugares\s+Reservados|Mercado\s+Secundário)\s*</p>", re.I)
SLB_NOTES = {"mercado secundário": "mercado secundário: só há bilhetes se sócios libertarem lugares (ver à mão)",
             "por iniciar": "venda ainda não começou"}


def read_slb(url, alias):
    """SL Benfica: a compra está atrás de uma fila Queue-it (não contornamos). Lê só o estado
    do jogo na lista pública de bilhetes: à venda / esgotado / exclusivo a sócios."""
    m = re.search(r"/(?:evento|event)/([A-Za-z0-9]+)", url)
    if not m:
        raise ValueError("link do Benfica não suportado")
    ev = m.group(1).upper()
    page = re.sub(r"<!--.*?-->", "", fetch(SLB_LIST), flags=re.S)
    i = page.upper().find(f"/EVENT/{ev}\"")
    name, label, sort_key = alias or "Benfica", "", (9999, 99, 99)
    if i < 0:  # jogos esgotados aparecem sem o botão de compra (e sem o código do evento)
        note = "sem botão de compra (provavelmente esgotado)"
    else:
        g = page.rfind('class="game-board', 0, i)
        card = page[g:i + 400] if g >= 0 else page[i - 6000:i + 400]
        d = re.findall(r"<h5><b>\w+ (\d{1,2}) (\w{3})", card)
        if d and d[-1][1].lower() in MONTHS:
            day, mon = int(d[-1][0]), MONTHS.index(d[-1][1].lower()) + 1
            now = datetime.now(LISBON)
            year = now.year + (1 if mon < now.month else 0)
            sort_key, label = (year, mon, day), f"{day} {MONTHS[mon - 1]}"
        pre = page[max(0, g - 3000):g] if g >= 0 else ""  # o estado vem logo antes do cartão do jogo
        cut = max(pre.rfind('class="game-board'), pre.rfind('class="buttons-tickets"'))
        st = SLB_STATUS_RE.findall((pre[cut:] if cut >= 0 else pre) + card)
        status = re.sub(r"\s+", " ", st[-1]).lower() if st else ""
        note = SLB_NOTES.get(status, status) if st else "bilhetes à venda"
    return {"url": url, "nome": name, "data": label, "ordem": sort_key, "zonas": [],
            "sem_venda": note, "emoji": "⚽"}


def expand(url, alias):
    if urlparse(url).netloc == "www.slbenfica.pt":
        return [read_slb(url, alias)]
    if urlparse(url).netloc == "www.bol.pt":
        return [read_bol(url, alias)]
    if urlparse(url).netloc != "www.ticketline.pt":
        raise ValueError(f"site não suportado ({urlparse(url).netloc})")
    if "/sessao/" in url:
        return [read_session(url, alias)]
    page = fetch(url)
    sessions = sorted({urljoin(url, s) for s in SESSION_LINK_RE.findall(page)})
    if not sessions:  # evento anunciado mas ainda sem venda: não é erro
        name, label, sort_key = parse_title(page, alias)
        m = re.search(r"VENDA\s*(\d{2}/\d{2})/\d{4}", text(page))
        note = f"ainda não está à venda (abre a {m.group(1)})" if m else "ainda sem sessões à venda"
        return [{"url": url, "nome": name, "data": label, "ordem": sort_key, "zonas": [], "sem_venda": note}]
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


def show_key(s):
    return s.get("chave") or session_key(s["url"])


def read_previous_file(raw):
    """Aceita o relatório anterior como documento simples, embrulhado em {"data": ...},
    ou como exportação de uma consulta à base de dados (um JSON por linha): usa o mais recente."""
    docs = []
    for chunk in ([raw] if raw.lstrip().startswith("{") and "\n{" not in raw.strip() else raw.splitlines()):
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            d = json.loads(chunk)
        except json.JSONDecodeError:
            continue
        d = d.get("data", d) if isinstance(d, dict) else None
        if isinstance(d, dict) and d.get("quando") and isinstance(d.get("sessoes"), dict):
            docs.append(d)
    return max(docs, key=lambda d: d["quando"]) if docs else None


def load_previous():
    try:
        hist = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        hist = []
    prev = hist[-1] if hist else None
    try:
        prev = read_previous_file(PREVIOUS_FILE.read_text(encoding="utf-8")) or prev
    except FileNotFoundError:
        pass
    if prev:  # aceita registos antigos indexados pelo URL
        prev["sessoes"] = {session_key(k): v for k, v in prev.get("sessoes", {}).items()}
    return hist, prev


def delta_str(now, before):
    if before is None or now is None:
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
        before = prev_map.get(show_key(s), {})
        print(f"\n{s['nome']} | {s['data']}\n  {s['url']}")
        if s.get("sem_venda"):
            print(f"  {s['sem_venda']}")
            blocks.append(f"{s.get('emoji', '🎸')} {' '.join(filter(None, [s['nome'].upper(), s['data']]))} → {s['sem_venda']}")
            continue
        if not s["zonas"]:
            errors.append(f"{s['nome']}: nenhuma zona encontrada")
            print("  ! nenhuma zona encontrada")
            continue
        available, sold_out = [], False
        for z in s["zonas"]:
            n, b = z["lugares"], before.get(z["zona"])
            price = f"{z['preco']:.2f}€".replace(".", ",") if isinstance(z["preco"], (int, float)) else "?"
            status = "disponível (sem nº)" if n is None else f"{n} lugares" if n else "ESGOTADO"
            print(f"  {z['zona']:<30} {price:>9}  {status}{delta_str(n, b)}")
            if n or n is None:
                available.append((z["zona"], n, b))
            else:
                sold_out = True
        any_av = any_av or bool(available)
        if not available:
            body = "esgotado"
        elif len(s["zonas"]) == 1 and available[0][1] is not None:
            zn, n, b = available[0]
            body = f"{n} lugares{delta_str(n, b)}"
        elif len(available) > 4:  # muitas zonas: total dos lugares contados
            counted = [(n, b) for _, n, b in available if n is not None]
            tot = sum(n for n, _ in counted)
            tot_b = sum(b for _, b in counted) if counted and all(b is not None for _, b in counted) else None
            body = f"{tot} lugares{delta_str(tot, tot_b)}"
            extra = sum(1 for _, n, _ in available if n is None)
            if extra:
                body += f" + {extra} zona{'s' if extra > 1 else ''} sem contagem"
        else:
            body = ", ".join(f"{zn} disponível" if n is None else f"{zn} {n}{delta_str(n, b)}" for zn, n, b in available)
            if sold_out:
                body += " (resto esgotado)"
        blocks.append(f"🎸 {s['nome'].upper()} {s['data']} → {body}")

    resumo = " ".join(blocks)
    if errors:
        resumo = "⚠ Erro: " + "; ".join(errors) + (" " + resumo if resumo else "")
    print(f"\nRESUMO: {resumo}")

    if save and shows:
        snap = {"quando": now.isoformat(timespec="seconds"),
                "sessoes": {show_key(s): {z["zona"]: z["lugares"] for z in s["zonas"]} for s in shows},
                "nomes": {show_key(s): f"{s['nome']} · {s['data']}" for s in shows}}
        LATEST_FILE.write_text(json.dumps(snap, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"DOC_ID: {now:%Y-%m-%dT%H-%M-%SZ}")

    if errors:
        return 2
    return 0 if any_av else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

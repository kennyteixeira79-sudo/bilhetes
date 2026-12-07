// ==UserScript==
// @name         Vinted: só vendedores de Portugal
// @description  Mostra o país de cada vendedor na Vinted e esconde (ou esbate) os artigos de vendedores de outros países. Consulta o país uma vez por vendedor e guarda-o em cache.
// @version      1.0.0
// @match        https://www.vinted.pt/*
// @run-at       document-start
// @inject-into  page
// @grant        none
// @noframes
// ==/UserScript==

(() => {
  "use strict";
  if (window.__vptLoaded) return;
  window.__vptLoaded = true;

  // ---------------------------------------------------------------- definições
  const DEFAULT_COUNTRY = "PT";
  const USER_TTL = 90 * 24 * 3600e3;  // o país de um vendedor quase nunca muda
  const MAX_USERS = 20000;            // limite da cache (~600 KB)
  // A Vinted limita /api/v2/users a ~30 pedidos por 30 s e ~5 por 3 s.
  // Ficamos abaixo disso para quase nunca levar um 429.
  const WIN_MS = 30000, WIN_MAX = 24;
  const BURST_MS = 3000, BURST_MAX = 5;
  const CONCURRENCY = 3;
  const FALLBACK_AFTER_MS = 2500;     // espera pelos dados da página antes de pedir o artigo

  const LS_USERS = "vpt:users", LS_SETTINGS = "vpt:settings";
  const MODES = ["esconder", "esbater", "desligado"];

  const ls = {
    get(k, d) { try { const v = localStorage.getItem(k); return v ? JSON.parse(v) : d; } catch (_) { return d; } },
    set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (_) {} },
  };

  const settings = Object.assign({ country: DEFAULT_COUNTRY, mode: "esconder", min: false }, ls.get(LS_SETTINGS, {}));
  const saveSettings = () => ls.set(LS_SETTINGS, settings);

  // userId -> [país ISO ou "", timestamp]
  const users = ls.get(LS_USERS, {});
  {
    const now = Date.now();
    for (const k in users) if (!Array.isArray(users[k]) || now - users[k][1] > USER_TTL) delete users[k];
  }
  let saveTimer = 0;
  function saveUsers() {
    clearTimeout(saveTimer);
    saveTimer = setTimeout(() => {
      const keys = Object.keys(users);
      if (keys.length > MAX_USERS) {
        keys.sort((a, b) => users[a][1] - users[b][1]);
        for (const k of keys.slice(0, keys.length - MAX_USERS)) delete users[k];
      }
      ls.set(LS_USERS, users);
    }, 1000);
  }

  const itemOwner = new Map();   // itemId -> userId
  const itemCountry = new Map(); // itemId -> país, quando o pedido do artigo já o trouxe
  const itemSeen = new Map();    // itemId -> quando o cartão apareceu

  // ------------------------------------------------- dono de cada artigo (JSON)
  // Procura objetos de artigo: { id, user: { id } } ou { id, user_id } com foto/URL.
  function ownerOf(n) {
    if (n.user && typeof n.user === "object" && n.user.id) return n.user.id;
    if (n.user_id && (n.photo || n.photos || (typeof n.url === "string" && n.url.includes("/items/")))) return n.user_id;
    return null;
  }
  function collect(node, depth = 0) {
    if (!node || typeof node !== "object" || depth > 8) return;
    if (Array.isArray(node)) { for (const n of node) collect(n, depth + 1); return; }
    const owner = node.id && ownerOf(node);
    if (owner) {
      itemOwner.set(String(node.id), String(owner));
      const u = node.user;
      const cc = u && typeof u === "object" && (u.country_iso_code || u.country_code);
      if (cc) remember(String(owner), cc);
    }
    for (const k in node) { const v = node[k]; if (v && typeof v === "object") collect(v, depth + 1); }
  }

  // Primeira página renderizada no servidor (Next.js): JSON escapado em <script>.
  function scanFlight(t) {
    if (!t || !(t.includes("ownerId") || t.includes("entity") || t.includes('"user'))) return;
    const s = t.replace(/\\"/g, '"');
    let m;
    const re1 = /"productItem":\{"id":(\d+)/g;
    while ((m = re1.exec(s))) {
      const tail = s.slice(m.index, m.index + 20000);
      const nx = tail.indexOf('"productItem"', 15);
      const seg = nx > 0 ? tail.slice(0, nx) : tail;
      const o = seg.match(/"ownerId":(\d+)/) || seg.match(/"user":\{"id":(\d+)/);
      if (o) itemOwner.set(m[1], o[1]);
    }
    const re2 = /"type":"item","entity":\{"id":"?(\d+)/g;
    while ((m = re2.exec(s))) {
      const tail = s.slice(m.index, m.index + 5000);
      const nx = tail.indexOf('"type":"', 15);
      const seg = nx > 0 ? tail.slice(0, nx) : tail;
      const o = seg.match(/"user":\{"id":"?(\d+)/) || seg.match(/"user_id":"?(\d+)/);
      if (o) itemOwner.set(m[1], o[1]);
    }
  }
  function scanScripts() { for (const s of document.scripts) if (!s.src) scanFlight(s.textContent); schedule(); }

  const interesting = (u) => /svc-catalogue|\/catalog|\/items|\/feed|\/wardrobe|homepage|item-details|promoted_closets/i.test(u || "");
  function handleText(t) {
    if (!t || t.length < 20 || !/"user(_id)?"\s*:/.test(t)) return;
    try { collect(JSON.parse(t)); schedule(); } catch (_) {}
  }

  // Interceta as respostas da própria página (sem as alterar).
  const origFetch = window.fetch;
  window.fetch = async function (...args) {
    const res = await origFetch.apply(this, args);
    try {
      if (args[1] && args[1].__vpt) return res; // pedidos nossos
      const url = typeof args[0] === "string" ? args[0] : (args[0] && args[0].url) || "";
      const ct = res.headers.get("content-type") || "";
      if (interesting(url) && ct.includes("json")) res.clone().text().then(handleText, () => {});
      else if (ct.includes("x-component")) res.clone().text().then((t) => { scanFlight(t); schedule(); }, () => {});
    } catch (_) {}
    return res;
  };
  const xOpen = XMLHttpRequest.prototype.open, xSend = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function (method, url) { this.__vptUrl = String(url); return xOpen.apply(this, arguments); };
  XMLHttpRequest.prototype.send = function () {
    if (interesting(this.__vptUrl)) {
      this.addEventListener("load", () => {
        try {
          if (this.responseType === "json") { collect(this.response); schedule(); }
          else if (this.responseType === "" || this.responseType === "text") handleText(this.responseText);
        } catch (_) {}
      });
    }
    return xSend.apply(this, arguments);
  };

  // ------------------------------------------------------- pedidos limitados
  // Uma fila para tudo: "u:<userId>" (país do vendedor) e "i:<itemId>" (artigo
  // cujo dono não apareceu nos dados da página).
  const queue = new Set();
  const inFlight = new Set();
  const starts = [];
  let pausedUntil = 0, backoff = 10000, pumpTimer = 0;

  function remember(userId, cc) {
    users[userId] = [String(cc || "").toUpperCase(), Date.now()];
    saveUsers();
  }

  function priorityOf(key, distByKey) { const d = distByKey.get(key); return d === undefined ? 1e9 : d; }

  function pump() {
    clearTimeout(pumpTimer);
    if (settings.mode === "desligado") return;
    const now = Date.now();
    while (starts.length && now - starts[0] > WIN_MS) starts.shift();
    const inBurst = starts.filter((t) => now - t < BURST_MS).length;
    let wait = Math.max(0, pausedUntil - now);
    if (starts.length >= WIN_MAX) wait = Math.max(wait, starts[starts.length - WIN_MAX] + WIN_MS - now);
    if (inBurst >= BURST_MAX) wait = Math.max(wait, starts[starts.length - BURST_MAX] + BURST_MS - now);
    if (!queue.size || inFlight.size >= CONCURRENCY) { updatePanel(); return; }
    if (wait > 0) { pumpTimer = setTimeout(pump, wait + 50); updatePanel(); return; }

    // O que está no ecrã primeiro.
    const dist = lastDistances;
    let best = null, bestP = Infinity;
    for (const k of queue) { const p = priorityOf(k, dist); if (p < bestP) { bestP = p; best = k; } }
    queue.delete(best);
    inFlight.add(best);
    starts.push(now);
    run(best).finally(() => { inFlight.delete(best); schedule(); pump(); });
    pump();
  }

  async function run(key) {
    const [kind, id] = [key[0], key.slice(2)];
    const url = kind === "u" ? `/api/v2/users/${id}` : `/api/v2/items/${id}/details`;
    try {
      const r = await window.fetch(url, { headers: { accept: "application/json" }, credentials: "include", __vpt: true });
      if (r.status === 429 || r.status === 403) {
        const ra = Number(r.headers.get("retry-after")) * 1000 || 0;
        pausedUntil = Date.now() + Math.max(backoff, ra);
        backoff = Math.min(backoff * 2, 120000);
        queue.add(key); // tenta outra vez depois da pausa
        return;
      }
      backoff = 10000;
      if (r.status === 404) { if (kind === "u") remember(id, ""); else itemCountry.set(id, ""); return; }
      if (!r.ok) return;
      const j = await r.json();
      if (kind === "u") {
        const u = j.user || j;
        remember(id, u.country_iso_code || u.country_code || "");
      } else {
        collect(j);
        // Alguns formatos trazem o país do vendedor diretamente no artigo.
        const cc = findCountry(j);
        if (cc) itemCountry.set(id, cc);
      }
    } catch (_) { /* rede: volta a tentar no próximo varrimento */ }
  }

  function findCountry(node, depth = 0) {
    if (!node || typeof node !== "object" || depth > 6) return null;
    if (typeof node.country_iso_code === "string" && node.country_iso_code) return node.country_iso_code.toUpperCase();
    for (const k in node) { const v = node[k]; if (v && typeof v === "object") { const r = findCountry(v, depth + 1); if (r) return r; } }
    return null;
  }

  // ------------------------------------------------------------- cartões
  const CARD_LINK = 'a[data-testid$="--overlay-link"][href*="/items/"]';
  function cards() {
    const out = [], seen = new Set();
    for (const a of document.querySelectorAll(CARD_LINK)) {
      const m = (a.getAttribute("href") || "").match(/\/items\/(\d+)/);
      if (!m) continue;
      const tid = a.dataset.testid.slice(0, -"--overlay-link".length);
      const box = a.closest(`[data-testid="${CSS.escape(tid)}"]`);
      if (!box || seen.has(box)) continue;
      seen.add(box);
      const closet = box.closest('[data-testid^="closet-promotion-"]');
      const cm = closet && closet.dataset.testid.match(/^closet-promotion-(\d+)$/);
      const wrap = box.parentElement && box.parentElement.childElementCount === 1 ? box.parentElement : box;
      out.push({ id: m[1], box, link: a, cell: closet || box.closest('[data-testid="grid-item"]') || wrap, seller: cm ? cm[1] : null });
    }
    return out;
  }

  let lastDistances = new Map();
  let laterTimer = 0;
  let stats = { mine: 0, other: 0, pending: 0 };

  function apply() {
    const list = cards();
    const vh = window.innerHeight || 800;
    const dist = new Map();
    const now = Date.now();
    stats = { mine: 0, other: 0, pending: 0 };
    const target = settings.country;
    let needLater = false;

    for (const c of list) {
      if (!itemSeen.has(c.id)) itemSeen.set(c.id, now);
      const owner = c.seller || itemOwner.get(c.id);
      let cc = null;
      if (owner && users[owner]) cc = users[owner][0];
      else if (itemCountry.has(c.id)) cc = itemCountry.get(c.id);

      if (settings.mode !== "desligado" && cc === null) {
        const r = c.box.getBoundingClientRect();
        const d = r.bottom < 0 ? -r.bottom + vh : r.top > vh ? r.top - vh : 0;
        let key = null;
        if (owner) key = "u:" + owner;
        else if (now - itemSeen.get(c.id) > FALLBACK_AFTER_MS) key = "i:" + c.id;
        if (key) {
          if (!inFlight.has(key)) queue.add(key);
          dist.set(key, Math.min(d, dist.has(key) ? dist.get(key) : Infinity));
        } else needLater = true;
      }
      decorate(c, cc, target);
    }
    lastDistances = dist;
    if (needLater && !laterTimer) laterTimer = setTimeout(() => { laterTimer = 0; schedule(); }, FALLBACK_AFTER_MS);
    // Não gastar pedidos com artigos que já saíram da página.
    for (const k of queue) if (!dist.has(k)) queue.delete(k);
    pump();
    updatePanel();
  }

  function decorate(c, cc, target) {
    const cell = c.cell;
    let badge = c.box.querySelector(":scope .vpt-badge");
    if (settings.mode === "desligado") {
      if (badge) badge.remove();
      cell.classList.remove("vpt-hide", "vpt-dim", "vpt-wait");
      return;
    }
    if (!badge) {
      badge = document.createElement("span");
      badge.className = "vpt-badge";
      const host = c.link.parentElement || c.box;
      if (getComputedStyle(host).position === "static") host.style.position = "relative";
      host.appendChild(badge);
    }
    const mine = cc === target;
    const pending = cc === null;
    badge.textContent = pending ? "…" : cc ? flag(cc) + " " + cc : "?";
    badge.dataset.k = pending ? "wait" : mine ? "mine" : "other";
    if (pending) stats.pending++; else if (mine) stats.mine++; else stats.other++;
    cell.classList.toggle("vpt-wait", pending);
    cell.classList.toggle("vpt-hide", !pending && !mine && settings.mode === "esconder");
    cell.classList.toggle("vpt-dim", !pending && !mine && settings.mode === "esbater");
  }

  const flag = (cc) => /^[A-Z]{2}$/.test(cc) ? String.fromCodePoint(...[...cc].map((ch) => 0x1f1e6 + ch.charCodeAt(0) - 65)) : "";

  // ------------------------------------------------------------- painel
  let panel = null;
  function buildPanel() {
    if (panel && panel.isConnected) return;
    const style = document.createElement("style");
    style.textContent = `
      .vpt-hide{display:none!important}
      .vpt-dim{opacity:.25!important}
      .vpt-wait{opacity:.6}
      .vpt-badge{position:absolute;top:6px;left:6px;z-index:5;font:600 11px/1 -apple-system,system-ui,sans-serif;
        padding:4px 6px;border-radius:6px;color:#fff;background:rgba(0,0,0,.55);pointer-events:none}
      .vpt-badge[data-k=mine]{background:#0a7d4f}
      .vpt-badge[data-k=other]{background:#9a5b00}
      #vpt-panel{position:fixed;left:10px;bottom:calc(10px + env(safe-area-inset-bottom));z-index:2147483647;
        font:13px/1.3 -apple-system,system-ui,sans-serif;color:#111;background:#fff;border:1px solid #ccc;
        border-radius:12px;box-shadow:0 2px 10px rgba(0,0,0,.2);padding:8px 10px;max-width:calc(100vw - 20px)}
      #vpt-panel button,#vpt-panel input{font:inherit;border:1px solid #bbb;border-radius:8px;background:#f4f4f4;
        padding:6px 8px;margin:0;color:#111}
      #vpt-panel input{width:3.2em;text-transform:uppercase;text-align:center}
      #vpt-panel .row{display:flex;gap:6px;align-items:center;flex-wrap:wrap}
      #vpt-panel .st{margin-top:6px;color:#444}
      #vpt-panel .warn{color:#b00020;margin-top:4px}
      #vpt-panel.min .full{display:none}
    `;
    (document.head || document.documentElement).appendChild(style);

    panel = document.createElement("div");
    panel.id = "vpt-panel";
    panel.innerHTML = `
      <div class="row">
        <button class="tog" aria-label="Minimizar"></button>
        <span class="full">País <input class="cc" maxlength="2" autocapitalize="characters" autocorrect="off"></span>
        <button class="mode full"></button>
      </div>
      <div class="st full"></div>
      <div class="warn full" hidden></div>`;
    document.body.appendChild(panel);
    const q = (s) => panel.querySelector(s);
    q(".cc").value = settings.country;
    q(".cc").addEventListener("change", (e) => {
      const v = e.target.value.trim().toUpperCase();
      if (/^[A-Z]{2}$/.test(v)) { settings.country = v; saveSettings(); schedule(); }
      else e.target.value = settings.country;
    });
    q(".mode").addEventListener("click", () => {
      settings.mode = MODES[(MODES.indexOf(settings.mode) + 1) % MODES.length];
      saveSettings(); schedule();
    });
    q(".tog").addEventListener("click", () => { settings.min = !settings.min; saveSettings(); updatePanel(); });
    updatePanel();
  }

  function updatePanel() {
    if (!panel) return;
    const q = (s) => panel.querySelector(s);
    panel.classList.toggle("min", settings.min);
    q(".tog").textContent = settings.min ? flag(settings.country) + " ▸" : "▾";
    q(".mode").textContent = "Outros: " + settings.mode;
    const waiting = queue.size + inFlight.size;
    q(".st").textContent = settings.mode === "desligado" ? "Filtro desligado"
      : `${flag(settings.country)} ${stats.mine} · outros ${stats.other} · a verificar ${stats.pending}` + (waiting ? ` (${waiting} na fila)` : "");
    const left = Math.ceil((pausedUntil - Date.now()) / 1000);
    const w = q(".warn");
    w.hidden = !(left > 0 && waiting);
    if (!w.hidden) { w.textContent = `A Vinted está a limitar pedidos. Retoma em ${left}s.`; setTimeout(updatePanel, 1000); }
  }

  // ------------------------------------------------------------- arranque
  let raf = 0;
  function schedule() {
    if (raf) return;
    raf = setTimeout(() => { raf = 0; if (document.body) { buildPanel(); apply(); } }, 150);
  }

  function start() {
    scanScripts();
    new MutationObserver((muts) => {
      for (const m of muts) {
        for (const n of m.addedNodes) {
          if (n.nodeType !== 1) continue;
          if (n.tagName === "SCRIPT" && !n.src) scanFlight(n.textContent);
          if (n.id === "vpt-panel" || (n.classList && n.classList.contains("vpt-badge"))) continue;
          schedule();
          break;
        }
      }
    }).observe(document.documentElement, { childList: true, subtree: true });
    window.addEventListener("scroll", schedule, { passive: true });
    schedule();
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();

'use strict';

/* ============================================================================
   StockLens Mission Control — vanilla JS SPA
   - Hash routing: #/market #/chart #/analyze #/portfolio #/intel #/dividends #/screen
                  #/options #/fundamentals #/sec #/alerts #/ai
   - All numbers come from the /api JSON payloads; failures render an
     explicit "Unavailable" state with the backend error text (never fake data).
   ============================================================================ */

/* ============================== DOM helpers ============================== */

const $ = (sel, root) => (root || document).querySelector(sel);

function el(tag, attrs, ...children) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') n.className = v;
    else if (k === 'text') n.textContent = v;
    else if (k === 'dataset') { for (const [dk, dv] of Object.entries(v || {})) n.dataset[dk] = dv; }
    else if (k.startsWith('on') && typeof v === 'function') n.addEventListener(k.slice(2), v);
    else n.setAttribute(k, v === true ? '' : v);
  }
  for (const child of children.flat(Infinity)) {
    if (child == null || child === false) continue;
    n.appendChild(child.nodeType ? child : document.createTextNode(String(child)));
  }
  return n;
}

/* ============================== Formatting =============================== */

function fmtNum(v, d = 2) {
  if (v == null || v === '') return '—';
  const n = Number(v);
  if (!isFinite(n)) return String(v);
  return n.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
}
const fmtInt = (v) => fmtNum(v, 0);
function fmtSigned(v, d = 2) {
  if (v == null || v === '') return '—';
  const n = Number(v);
  if (!isFinite(n)) return String(v);
  return (n > 0 ? '+' : '') + fmtNum(n, d);
}
function fmtPct(v, d = 2) {
  if (v == null || v === '') return '—';
  const n = Number(v);
  if (!isFinite(n)) return String(v);
  return (n > 0 ? '+' : '') + fmtNum(n, d) + '%';
}
function fmtCompact(v) {
  if (v == null || v === '') return '—';
  const n = Number(v);
  if (!isFinite(n)) return String(v);
  const a = Math.abs(n);
  if (a >= 1e12) return (n / 1e12).toFixed(2) + 'T';
  if (a >= 1e9) return (n / 1e9).toFixed(2) + 'B';
  if (a >= 1e6) return (n / 1e6).toFixed(2) + 'M';
  if (a >= 1e3) return (n / 1e3).toFixed(1) + 'K';
  return fmtNum(n, 0);
}
/* Dollar amount with the sign ahead of the "$": -0.05 -> "−$0.05". */
function fmtUsd(v, d = 2) {
  if (v == null || !isFinite(Number(v))) return '—';
  const n = Number(v);
  return (n < 0 ? '−$' : '$') + fmtNum(Math.abs(n), d);
}
/* Signed dollar amount for P&L: 2240.05 -> "+$2,240.05", -5 -> "−$5.00". */
function fmtUsdSigned(v, d = 2) {
  if (v == null || !isFinite(Number(v))) return '—';
  return (Number(v) > 0 ? '+' : '') + fmtUsd(v, d);
}
/* Compact dollar amount: 90665024 -> "$90.7M", -135352000 -> "−$135.4M". */
function fmtUsdCompact(v) {
  if (v == null || !isFinite(Number(v))) return '—';
  const n = Number(v);
  const a = Math.abs(n);
  const body = a >= 1e12 ? (a / 1e12).toFixed(2) + 'T'
    : a >= 1e9 ? (a / 1e9).toFixed(2) + 'B'
    : a >= 1e6 ? (a / 1e6).toFixed(1) + 'M'
      : a >= 1e3 ? (a / 1e3).toFixed(1) + 'K' : fmtNum(a, 2);
  return (n < 0 ? '−$' : '$') + body;
}
function clsPnl(v) {
  const n = Number(v);
  if (!isFinite(n) || v == null) return '';
  return n > 0 ? 'pos' : n < 0 ? 'neg' : '';
}
/* Probabilities may arrive as fractions (0.62) or percents (62) — normalize. */
function fmtProb(v) {
  if (v == null || v === '') return '—';
  const n = Number(v);
  if (!isFinite(n)) return String(v);
  const p = Math.abs(n) <= 1 ? n * 100 : n;
  return fmtNum(p, 1) + '%';
}
function fmtUtc(s) {
  if (!s) return '—';
  const d = new Date(s);
  if (isNaN(d)) return String(s);
  const p = (x) => String(x).padStart(2, '0');
  return `${d.getUTCFullYear()}-${p(d.getUTCMonth() + 1)}-${p(d.getUTCDate())} ` +
         `${p(d.getUTCHours())}:${p(d.getUTCMinutes())} UTC`;
}
function fmtDate(s) {
  if (!s) return '—';
  const d = new Date(s);
  if (isNaN(d)) return String(s);
  const p = (x) => String(x).padStart(2, '0');
  return `${d.getUTCFullYear()}-${p(d.getUTCMonth() + 1)}-${p(d.getUTCDate())}`;
}
function todayISO() { return new Date().toISOString().slice(0, 10); }

/* ============================== Components =============================== */

function toast(msg, kind = 'info', ms = 4200) {
  const t = el('div', { class: 'toast ' + kind }, String(msg));
  $('#toasts').appendChild(t);
  setTimeout(() => t.remove(), ms);
}

/* Toast with one action button (e.g. Undo); stays 10 s. */
function toastAction(msg, kind, label, fn) {
  const btn = el('button', { class: 'btn btn-sm toast-action', type: 'button' }, label);
  const t = el('div', { class: 'toast ' + kind }, el('span', {}, String(msg)), btn);
  btn.addEventListener('click', () => { t.remove(); fn(); });
  $('#toasts').appendChild(t);
  setTimeout(() => t.remove(), 10000);
}

function spinner(label = 'Loading…') {
  return el('div', { class: 'loading-box' }, el('div', { class: 'spinner' }), el('div', {}, label));
}

function unavailable(msg, retryFn) {
  const box = el('div', { class: 'unavailable' },
    el('div', { class: 'u-title' }, '⚠ Unavailable'),
    el('div', { class: 'u-msg' }, msg || 'Unknown error'),
  );
  if (retryFn) box.appendChild(el('button', { class: 'btn btn-sm', onclick: retryFn }, 'Retry'));
  return box;
}

function stalenessBadge(s) {
  const v = String(s || '').toLowerCase();
  const cls = v === 'realtime' ? 'badge-realtime' : v === 'delayed' ? 'badge-delayed' : v === 'stale' ? 'badge-stale' : 'badge-neutral';
  return el('span', { class: 'badge ' + cls }, v || 'unknown');
}

/* SCHWAB TEXT START (pure; tests/test_schwab_page.py runs these in node) */
const DELAY_LABELS = { realtime: 'real-time', delayed: 'delayed', unknown: 'delay unknown' };
/* Why Schwab, although set up, did not serve a value (fixed codes from the API). */
const FALLBACK_REASONS = {
  config_error: 'settings not usable', scope_blocked: 'switched off: access too wide', login_needed: 'login needed',
  expired: 'login expired', paused: 'paused after errors', rate_limited: 'rate limit reached', timeout: 'no answer',
  connection: 'not reachable', server_error: 'server error', unauthorized: 'access refused', refused: 'request refused',
  bad_reply: 'unusable reply', unknown_symbol: 'symbol unknown', no_data: 'no data', busy: 'login in use',
  state_error: 'state file problem',
};
function fallbackText(o) {
  const f = o && o.fallback;
  return f && f.from === 'schwab' ? 'Schwab: ' + (FALLBACK_REASONS[f.reason] || 'not available') : '';
}
/* "price Dec 23, 3:59 PM · real-time" — the price's own time, else the fetch time. */
function priceWhen(o, fmt) {
  if (!o) return '';
  const at = o.quote_time_utc ? 'price ' + fmt(o.quote_time_utc)
    : o.fetched_at_utc ? 'fetched ' + fmt(o.fetched_at_utc) : 'time unknown';
  return at + ' · ' + (DELAY_LABELS[o.delay] || 'delay unknown');
}
function schwabLeft(s) {
  if (s.hours_left == null) return '';
  return s.days_left >= 1 ? s.days_left + (s.days_left === 1 ? ' day' : ' days') + ' left'
    : s.hours_left >= 1 ? s.hours_left + (s.hours_left === 1 ? ' hour' : ' hours') + ' left' : 'less than 1 hour left';
}
/* {line, warning, level} for GET /api/schwab/status; warning is shown on every page. */
function schwabText(s) {
  const left = schwabLeft(s);
  const why = s.reason ? ' (' + s.reason + ')' : '';
  const pause = s.paused_until_utc ? ' Schwab is also paused after errors.' : '';
  const login = ' Run "stocklens schwab login" in a terminal.';
  const others = ' Until then, other sources are used.';
  switch (s.state) {
    case 'connected': return { line: 'connected · ' + left, level: 'ok' };
    case 'unavailable': return { line: 'unavailable · other sources are used', level: 'warn' };
    case 'login_needed': return { line: 'login needed' + why, level: 'warn' };
    case 'config_error': return { line: 'settings not usable' + why, level: 'bad' };
    case 'expiring': return { line: 'login expires soon · ' + left, level: 'warn',
      warning: 'The Schwab login expires soon: ' + left + '.' + login + pause };
    case 'expired': return { line: 'login expired', level: 'bad', warning: 'The Schwab login has expired.' + login + others };
    case 'scope_blocked': return { line: 'switched off: access too wide' + why, level: 'bad',
      warning: 'Schwab is switched off: the login allows more than market data' + why +
        '. Check the app on the Schwab developer portal, then log in again.' + others };
    default: return { line: 'not set up', level: 'none' };
  }
}
/* SCHWAB TEXT END */

/* Data-source + as-of label built from payload fields (source, fetched_at_utc,
   as_of_utc, staleness). Renders nothing-but-dashes if fields are missing. */
function sourceLabel(obj, extraStaleness) {
  if (!obj) return el('div');
  const bits = [];
  if (obj.source) bits.push(el('span', {}, el('span', { class: 'src-name' }, 'source: '), String(obj.source)));
  const ts = obj.fetched_at_utc || obj.as_of_utc;
  if (obj.delay) bits.push(el('span', {}, priceWhen(obj, fmtUtc)));
  if (ts) bits.push(el('span', {}, el('span', { class: 'src-name' }, obj.delay ? 'fetched: ' : 'as of: '), fmtUtc(ts)));
  if (obj.fallback) bits.push(el('span', {}, fallbackText(obj)));
  const st = extraStaleness || obj.staleness;
  if (st) bits.push(stalenessBadge(st));
  return el('div', { class: 'source-label' }, ...bits);
}

/* One cell saying where a price came from, when, and whether it was delayed. */
function priceOrigin(o) {
  if (!o || !o.source) return '—';
  return el('span', { class: 'dim', style: 'font-size:12px;white-space:normal' },
    [o.source, priceWhen(o, fmtUtc), fallbackText(o)].filter(Boolean).join(' · '));
}

/* Phones: the "Price source" column is hidden (style.css) and this list below
   the table shows the same texts, so no sideways scrolling is needed. */
function priceOriginList(symbols, sources) {
  return el('div', { class: 'price-origin-list' }, el('b', {}, 'Price sources'),
    symbols.map((sym) => el('div', {}, el('span', { class: 'sym' }, sym), ' ', priceOrigin((sources || {})[sym]))));
}

/* Generic table: headers = [{label,num,cls}|string]; rows = arrays of cells.
   Cells may be raw values (wrapped in <td>) or pre-built nodes. */
function table(headers, rows) {
  const hs = headers.map((h) => (typeof h === 'string' ? { label: h } : h));
  const thead = el('thead', {}, el('tr', {}, hs.map((h) => el('th', { class: [h.num ? 'num' : '', h.cls || ''].filter(Boolean).join(' ') }, h.label))));
  const tbody = el('tbody', {}, rows.map((r) => el('tr', {}, r.map((c, i) => {
    const cls = [hs[i] && hs[i].num ? 'num' : '', hs[i] && hs[i].cls ? hs[i].cls : ''].filter(Boolean).join(' ');
    if (c && c.nodeType) return el('td', { class: cls }, c);
    return el('td', cls ? { class: cls } : {}, c == null || c === '' ? '—' : String(c));
  }))));
  return el('div', { class: 'table-wrap' }, el('table', { class: 'data' }, thead, tbody));
}

function emptyTable(msg) {
  return el('div', { class: 'table-wrap' }, el('div', { class: 'table-empty' }, msg || 'No data'));
}

function stat(label, value, sub, valueCls) {
  return el('div', { class: 'stat' },
    el('div', { class: 'label' }, label),
    el('div', { class: 'value' + (valueCls ? ' ' + valueCls : '') }, value == null || value === '' ? '—' : value),
    sub ? el('div', { class: 'sub' }, sub) : null);
}

function pnlSpan(v, d = 2, fmt = fmtSigned) {
  return el('span', { class: clsPnl(v) }, v == null ? '—' : fmt(v, d));
}

function selectEl(options, value, attrs = {}) {
  return el('select', Object.assign({ class: 'input' }, attrs),
    ...options.map((o) => {
      const val = typeof o === 'string' ? o : o.value;
      const lab = typeof o === 'string' ? o : o.label;
      return el('option', { value: val, selected: String(val) === String(value) }, lab);
    }));
}

function chip(label, active, onclick) {
  return el('span', { class: 'chip' + (active ? ' active' : ''), onclick }, label);
}

/* Renders unknown-shaped lists (divergences, fired alerts, errors) safely. */
function genericItem(x) {
  if (x == null) return el('div', { class: 'news-item faint' }, '—');
  if (typeof x === 'string' || typeof x === 'number') return el('div', { class: 'news-item' }, String(x));
  if (Array.isArray(x)) return el('div', { class: 'news-item' }, x.map(genericItem));
  const prefer = ['symbol', 'condition', 'threshold', 'price', 'value', 'message', 'detail', 'date', 'type'];
  const keys = prefer.filter((k) => x[k] != null);
  const rest = Object.keys(x).filter((k) => !keys.includes(k) && x[k] != null && typeof x[k] !== 'object');
  const use = keys.length ? keys : rest;
  if (!use.length) return el('div', { class: 'news-item mono' }, JSON.stringify(x));
  return el('div', { class: 'news-item' },
    use.map((k) => el('span', { style: 'margin-right:10px' },
      el('b', { class: 'dim' }, k + ': '), String(x[k]))));
}

/* Renders an arbitrary quote object (yahoo/finnhub shapes vary per feed)
   as a generic key/value table. Numbers formatted; nested values JSON'd. */
function quoteTable(obj) {
  const rows = Object.entries(obj).map(([k, v]) => {
    let cell;
    if (v == null) cell = '—';
    else if (typeof v === 'number') cell = el('span', { class: 'mono' }, Number.isInteger(v) ? fmtInt(v) : fmtNum(v, 4));
    else if (typeof v === 'object') cell = el('span', { class: 'mono', style: 'font-size:12px;word-break:break-all' }, JSON.stringify(v));
    else cell = String(v);
    return [el('span', { class: 'dim' }, k), cell];
  });
  return table(['Field', 'Value'], rows);
}

/* ============================== API client =============================== */

async function api(path, { method = 'GET', body } = {}) {
  const opts = { method, credentials: 'same-origin', headers: {} };
  if (body !== undefined) {
    if (body instanceof FormData) opts.body = body;
    else {
      opts.body = JSON.stringify(body);
      opts.headers['Content-Type'] = 'application/json';
    }
  }
  let res;
  try {
    res = await fetch('/api' + path, opts);
  } catch (e) {
    const err = new Error('Network error — is the backend running? (' + e.message + ')');
    err.network = true;
    throw err;
  }
  if (res.status === 401) {
    showLogin();
    const err = new Error('Authentication required — sign in.');
    err.auth = true;
    throw err;
  }
  if (!res.ok) {
    let msg = 'HTTP ' + res.status + ' ' + res.statusText;
    try {
      const j = await res.json();
      msg = j.error || j.detail || j.message || msg;
      if (typeof msg === 'object') msg = JSON.stringify(msg);
    } catch (_) { /* keep default */ }
    const err = new Error(String(msg));
    err.status = res.status;
    throw err;
  }
  const ct = res.headers.get('content-type') || '';
  if (ct.includes('json')) return res.json();
  return res.text();
}

/* Promise.allSettled wrapper so one failing endpoint doesn't kill a whole view. */
async function settled(p) {
  try { return { ok: true, data: await p }; }
  catch (e) { return { ok: false, err: e }; }
}

/* ============================== Login / auth ============================= */

let loginVisible = false;

function showLogin() {
  loginVisible = true;
  $('#login-overlay').classList.remove('hidden');
  $('#login-error').classList.add('hidden');
  setTimeout(() => $('#login-password').focus(), 50);
}
function hideLogin() {
  loginVisible = false;
  $('#login-overlay').classList.add('hidden');
  $('#login-password').value = '';
}

function initLogin() {
  $('#login-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const pw = $('#login-password').value;
    if (!pw) return;
    const btn = $('#login-btn');
    btn.disabled = true;
    btn.textContent = 'Checking…';
    try {
      const r = await fetch('/api/login', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ password: pw }),
      });
      let j = {};
      try { j = await r.json(); } catch (_) { /* noop */ }
      if (r.ok && j.ok) {
        hideLogin();
        toast('Signed in', 'success');
        checkHealth();
        checkSchwab();
        renderRoute();
      } else {
        const errBox = $('#login-error');
        errBox.textContent = j.error || ('Login failed (HTTP ' + r.status + ')');
        errBox.classList.remove('hidden');
      }
    } catch (err) {
      const errBox = $('#login-error');
      errBox.textContent = 'Network error: ' + err.message;
      errBox.classList.remove('hidden');
    } finally {
      btn.disabled = false;
      btn.textContent = 'Unlock';
    }
  });
}

/* ============================== Health =================================== */

/* Server status, shown in the sidebar (desktop) and as a labelled chip in
   the header (mobile): green "Online" = the StockLens server answered;
   red "Offline" = it did not (data on screen may be stale); grey
   "Sign in" = the server is up but the session expired. */
const HEALTH_STATES = {
  ok: { cls: 'ok', short: 'Online', help: 'Server online: the StockLens server is answering.' },
  bad: { cls: 'bad', short: 'Offline', help: 'Server offline: the StockLens server is not answering; figures on screen may be stale.' },
  auth: { cls: '', short: 'Sign in', help: 'Server online, but you need to sign in again.' },
};

function setHealth(state, detail) {
  const st = HEALTH_STATES[state];
  const dot = $('#health-dot');
  const txt = $('#health-text');
  if (dot) dot.className = 'health-dot ' + st.cls;
  if (txt) txt.textContent = state === 'ok' ? detail : st.short.toLowerCase();
  const chip = $('#health-chip-m');
  if (chip) {
    chip.className = 'health-chip ' + st.cls;
    chip.title = st.help + (detail ? ' (' + detail + ')' : '');
    chip.setAttribute('aria-label', st.help);
    const t = chip.querySelector('.health-chip-text');
    if (t) t.textContent = st.short;
  }
}

async function checkHealth() {
  try {
    const h = await api('/health');
    setHealth('ok', 'v' + (h.version || '?') + (h.time_utc ? ' · ' + fmtUtc(h.time_utc) : ''));
  } catch (e) {
    setHealth(e.auth ? 'auth' : 'bad', '');
  }
}

/* ============================== Schwab status ============================ */

/* Local status only (the server reads its own files). Asked on each page
   change and every 5 minutes. A warning can be closed for the current day. */
let schwabState = null;

function paintSchwab() {
  const t = schwabState ? schwabText(schwabState) : null;
  const line = $('#schwab-line');
  if (line && t) {
    line.className = 'schwab-line schwab-' + t.level;
    line.textContent = 'Schwab: ' + t.line;
  }
  let box = $('#schwab-warning');
  const key = t && t.warning ? schwabState.state + ' ' + new Date().toDateString() : null; // local day
  if (box) box.remove();
  if (!key || localStorage.getItem('stocklens.schwabWarningClosed') === key) return;
  box = el('div', { id: 'schwab-warning', role: 'status', class: (t.level === 'bad' ? 'error-banner' : 'warn-banner') + ' schwab-warning' },
    el('span', {}, t.warning),
    el('button', { class: 'btn btn-sm', type: 'button', 'aria-label': 'Close this warning for today',
      onclick: () => { localStorage.setItem('stocklens.schwabWarningClosed', key); paintSchwab(); } }, 'Close'));
  const view = $('#view');
  view.parentNode.insertBefore(box, view);
}

async function checkSchwab() {
  if (loginVisible) return;
  try { schwabState = await api('/schwab/status'); } catch (_) { return; /* the health light shows server problems */ }
  paintSchwab();
}

/* ============================== Navigation =============================== */

let marketMode = 'cards'; // persisted across re-renders of the Market view

const NAV = [
  ['market', '📊', 'Market'],
  ['chart', '📈', 'Chart'],
  ['analyze', '🔬', 'Analyze'],
  ['ta', '📐', 'TA Dashboard'],
  ['portfolio', '💼', 'Portfolio'],
  ['intel', '🧭', 'Intelligence'],
  ['dividends', '💰', 'Dividends'],
  ['screen', '🔎', 'Screener'],
  ['options', '🎛️', 'Options'],
  ['fundamentals', '📑', 'Fundamentals'],
  ['sec', '📰', 'SEC & News'],
  ['company', '🏢', 'Company'],
  ['alerts', '🔔', 'Alerts'],
  ['ai', '🤖', 'AI Analyst'],
];

/* Mobile bottom bar: these four + "More" (a sheet with everything else).
   The desktop sidebar keeps the full list. */
const NAV_PRIMARY = ['market', 'chart', 'company', 'portfolio'];

function navLink(id, ico, label, extraCls) {
  return el('a', {
    class: 'nav-item' + (extraCls ? ' ' + extraCls : ''), href: '#/' + id, dataset: { nav: id }, title: label,
  }, el('span', { class: 'nav-ico' }, ico), el('span', { class: 'nav-label' }, label));
}

function closeMoreSheet() {
  const sh = $('#more-sheet');
  if (sh) sh.remove();
  const btn = $('#nav-more');
  if (btn) btn.setAttribute('aria-expanded', 'false');
}

function openMoreSheet() {
  if ($('#more-sheet')) { closeMoreSheet(); return; }
  const current = parseRoute().name;
  const items = NAV.filter(([id]) => !NAV_PRIMARY.includes(id)).map(([id, ico, label]) => {
    const a = navLink(id, ico, label, 'sheet-item' + (id === current ? ' active' : ''));
    a.addEventListener('click', closeMoreSheet);
    return a;
  });
  const sheet = el('div', { id: 'more-sheet', class: 'sheet-backdrop', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'More sections' },
    el('div', { class: 'sheet' },
      el('div', { class: 'sheet-head' }, el('span', {}, 'More'),
        el('button', { class: 'btn btn-sm', type: 'button', onclick: closeMoreSheet, 'aria-label': 'Close' }, '✕')),
      el('nav', { class: 'sheet-grid' }, ...items)));
  sheet.addEventListener('click', (e) => { if (e.target === sheet) closeMoreSheet(); });
  document.body.appendChild(sheet);
  const btn = $('#nav-more');
  if (btn) btn.setAttribute('aria-expanded', 'true');
}

function buildNav() {
  for (const [id, ico, label] of NAV) {
    $('#nav-desktop').appendChild(navLink(id, ico, label));
    if (NAV_PRIMARY.includes(id)) $('#nav-mobile').appendChild(navLink(id, ico, label));
  }
  $('#nav-mobile').appendChild(el('button', {
    id: 'nav-more', class: 'nav-item', type: 'button', 'aria-haspopup': 'dialog', 'aria-expanded': 'false',
    title: 'More sections', onclick: openMoreSheet,
  }, el('span', { class: 'nav-ico' }, '☰'), el('span', { class: 'nav-label' }, 'More')));
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeMoreSheet(); });
  // mobile: labelled server-status chip in the header (desktop: sidebar box)
  $('#topbar-meta').appendChild(el('span', { id: 'health-chip-m', class: 'health-chip', role: 'status', title: 'Checking server…' },
    el('span', { class: 'health-dot' }), el('span', { class: 'health-chip-text' }, '…')));
}

function setActiveNav(name) {
  document.querySelectorAll('#nav-desktop .nav-item, #nav-mobile .nav-item').forEach((a) => {
    a.classList.toggle('active', a.dataset.nav === name);
  });
  // "More" is highlighted while a section from its sheet is open
  const more = $('#nav-more');
  if (more) more.classList.toggle('active', !NAV_PRIMARY.includes(name) && NAV.some(([id]) => id === name));
  closeMoreSheet();
}

function parseRoute() {
  const hraw = (location.hash || '').replace(/^#\/?/, '');
  const qpos = hraw.indexOf('?');
  const pathPart = qpos < 0 ? hraw : hraw.slice(0, qpos);
  const queryPart = qpos < 0 ? '' : hraw.slice(qpos + 1);
  const parts = pathPart.split('/').filter(Boolean);
  const name = (parts[0] || 'market').toLowerCase();
  const query = {};
  if (queryPart) {
    for (const kv of queryPart.split('&')) {
      if (!kv) continue;
      const eq = kv.indexOf('=');
      const k = decodeURIComponent(eq < 0 ? kv : kv.slice(0, eq));
      if (k) query[k] = eq < 0 ? '' : decodeURIComponent(kv.slice(eq + 1));
    }
  }
  return { name: VIEWS[name] ? name : 'market', param: parts[1] ? decodeURIComponent(parts[1]) : null, query };
}

let currentRoute = { name: 'market', param: null, query: {} };

async function renderRoute() {
  const { name, param, query } = parseRoute();
  currentRoute = { name, param, query };
  const view = VIEWS[name];
  $('#view-title').textContent = view.title;
  document.title = view.title + ' · StockLens';
  setActiveNav(name);
  const c = $('#view');
  c.innerHTML = '';
  c.appendChild(spinner('Loading ' + view.title + '…'));
  try {
    await view.render(c, param, query);
  } catch (e) {
    if (e.auth) {
      c.innerHTML = '';
      c.appendChild(el('div', { class: 'loading-box dim' }, 'Sign in to load this view.'));
      return;
    }
    c.innerHTML = '';
    c.appendChild(unavailable(e.message || String(e), () => renderRoute()));
  }
}

/* ============================== Symbol bar =============================== */

function getStoredSym() {
  try { return localStorage.getItem('sl.symbol') || ''; } catch (_) { return ''; }
}
function setStoredSym(s) {
  try { localStorage.setItem('sl.symbol', s); } catch (_) { /* noop */ }
}

function symbolBar(initial, onGo, extraFields) {
  const input = el('input', {
    class: 'input', type: 'text', value: initial || getStoredSym(),
    placeholder: 'SYMBOL', spellcheck: 'false', autocapitalize: 'characters',
    style: 'text-transform:uppercase;min-width:110px',
  });
  const go = () => {
    const s = input.value.trim().toUpperCase();
    if (!s) { toast('Enter a symbol first', 'warn'); return; }
    setStoredSym(s);
    onGo(s);
  };
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); go(); } });
  const btn = el('button', { class: 'btn btn-primary', type: 'button', onclick: go }, 'Load');
  return el('div', { class: 'form-row' },
    el('div', { class: 'form-field' }, el('label', {}, 'Symbol'), input),
    ...(extraFields || []), btn);
}

/* ============================================================================
   VIEW: Market Overview
   ============================================================================ */

const VIEWS = {};

VIEWS.market = {
  title: 'Market Overview',
  async render(c, _param) {
    const host = el('div');
    const qState = { sym: getStoredSym(), data: null, err: null }; // quick-quote state, persists across in-view reloads
    c.innerHTML = '';
    c.appendChild(host);

    async function load() {
      host.innerHTML = '';
      host.appendChild(spinner('Fetching market data…'));
      const [mkt, mon] = await Promise.allSettled([api('/market'), api('/monitor')]);
      host.innerHTML = '';

      /* --- monitor status header --- */
      if (mon.status === 'fulfilled') {
        const m = mon.value || {};
        const cfg = m.config || {};
        const st = m.status || {};
        const cache = st.cache || {};
        const nCached = Object.keys(cache).length;
        host.appendChild(el('div', { class: 'card' },
          el('div', { class: 'flex-between' },
            el('div', { class: 'btn-group' },
              el('span', { class: 'badge ' + (st.market_open ? 'badge-realtime' : 'badge-neutral') },
                st.market_open ? '● MARKET OPEN' : '○ MARKET CLOSED'),
              st.last_refresh_utc ? el('span', { class: 'dim', style: 'font-size:12px' }, 'last refresh: ' + fmtUtc(st.last_refresh_utc)) : null,
              cfg.refresh_minutes != null ? el('span', { class: 'badge badge-info' }, 'every ' + cfg.refresh_minutes + ' min') : null,
              cfg.market_hours_only ? el('span', { class: 'badge badge-neutral' }, 'market hours only') : null,
              nCached ? el('span', { class: 'badge badge-neutral' }, nCached + ' symbols cached') : null,
            ),
            el('details', { class: 'collapse' },
              el('summary', {}, 'Monitor settings'),
              monitorSettingsForm(cfg, load)),
          )));
        host.appendChild(el('div', { id: 'schwab-line', class: 'schwab-line' }));
        paintSchwab();
      } else {
        host.appendChild(el('div', { class: 'warn-banner' },
          'Monitor status unavailable: ' + (mon.reason && mon.reason.message ? mon.reason.message : mon.reason)));
      }

      /* --- watchlist --- */
      if (mkt.status !== 'fulfilled') {
        const msg = mkt.reason && mkt.reason.message ? mkt.reason.message : String(mkt.reason);
        if (mkt.reason && mkt.reason.auth) return; // login overlay already shown
        host.appendChild(unavailable(msg, load));
        return;
      }
      const data = mkt.value || {};
      const wl = Array.isArray(data.watchlist) ? data.watchlist : [];

      const head = el('div', { class: 'flex-between', style: 'margin-bottom:10px' },
        el('div', { class: 'section-title', style: 'margin:0' }, 'Watchlist (' + wl.length + ')'),
        el('div', { class: 'btn-group' },
          el('button', { class: 'btn btn-sm' + (marketMode === 'cards' ? ' btn-primary' : ''), onclick: () => { marketMode = 'cards'; load(); } }, 'Cards'),
          el('button', { class: 'btn btn-sm' + (marketMode === 'table' ? ' btn-primary' : ''), onclick: () => { marketMode = 'table'; load(); } }, 'Table'),
          el('button', { class: 'btn btn-sm', onclick: load }, '↻ Refresh')));
      host.appendChild(head);

      if (data.as_of_utc) {
        host.appendChild(el('div', { class: 'source-label', style: 'margin-top:-4px;margin-bottom:10px' },
          el('span', {}, el('span', { class: 'src-name' }, 'as of: '), fmtUtc(data.as_of_utc))));
      }

      if (!wl.length) {
        host.appendChild(emptyTable('Watchlist is empty'));
      } else if (marketMode === 'cards') {
        const grid = el('div', { class: 'watch-grid' }, ...wl.map(watchCard));
        host.appendChild(grid);
      } else {
        host.appendChild(table(
          [{ label: 'Symbol' }, { label: 'Price', num: true }, { label: 'Chg', num: true }, { label: 'Chg %', num: true },
           { label: 'Low', num: true }, { label: 'High', num: true }, { label: 'Volume', num: true },
           { label: 'Feed' }, { label: 'Source' }, { label: 'Price time' }],
          wl.map((w) => [
            el('span', { class: 'sym', style: 'cursor:pointer', onclick: () => { location.hash = '#/chart/' + encodeURIComponent(w.symbol); } }, w.symbol || '—'),
            el('span', { class: clsPnl(w.change) }, fmtNum(w.price)),
            el('span', { class: clsPnl(w.change) }, fmtSigned(w.change)),
            el('span', { class: clsPnl(w.change_pct) }, fmtPct(w.change_pct)),
            fmtNum(w.day_low), fmtNum(w.day_high), fmtCompact(w.volume),
            stalenessBadge(w.staleness),
            sourceText(w),
            w.source ? priceWhen(w, fmtUtc) : '—',
          ])));
      }

      /* --- quick quote (GET /api/quote/{sym}) --- */
      const qSymIn = el('input', {
        class: 'input', type: 'text', value: qState.sym || '', placeholder: 'SYMBOL',
        style: 'text-transform:uppercase;min-width:120px', spellcheck: 'false', autocapitalize: 'characters',
      });
      const qOut = el('div', { style: 'margin-top:10px' });
      const qFetch = async () => {
        const s = qSymIn.value.trim().toUpperCase();
        if (!s) { toast('Enter a symbol first', 'warn'); return; }
        qState.sym = s;
        setStoredSym(s);
        qOut.innerHTML = '';
        qOut.appendChild(spinner('Fetching quote…'));
        try {
          const q = await api('/quote/' + encodeURIComponent(s));
          qState.data = q; qState.err = null;
          qOut.innerHTML = '';
          const errs = Array.isArray(q && q.errors) ? q.errors : [];
          if (errs.length) {
            qOut.appendChild(el('div', { class: 'warn-banner' },
              'Feed errors: ' + errs.map((x) => (x && x.message) || String(x)).join('; ')));
          }
          const feeds = [...(q && 'schwab' in q ? [['Schwab', q.schwab]] : []), ['Yahoo', q && q.yahoo], ['Finnhub', q && q.finnhub]];
          const hasAny = feeds.some(([, v]) => v && typeof v === 'object');
          if (!hasAny) {
            qOut.appendChild(unavailable(errs.length ? errs.map((x) => (x && x.message) || String(x)).join('; ') : 'No quote data returned for ' + s, qFetch));
            return;
          }
          for (const [name, obj] of feeds) {
            if (!obj || typeof obj !== 'object') {
              qOut.appendChild(el('div', { class: 'card' }, el('div', { class: 'section-title' }, name),
                el('div', { class: 'dim' }, 'unavailable — no data from this feed')));
              continue;
            }
            qOut.appendChild(el('div', { class: 'card' },
              el('div', { class: 'section-title' }, name),
              quoteTable(obj),
              sourceLabel(obj)));
          }
        } catch (e) {
          if (e.auth) { qOut.innerHTML = ''; return; }
          qState.err = e.message;
          qOut.innerHTML = '';
          qOut.appendChild(unavailable(e.message, qFetch));
        }
      };
      qSymIn.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); qFetch(); } });
      host.appendChild(el('div', { class: 'card', style: 'margin-top:14px' },
        el('div', { class: 'section-title' }, 'Quick quote'),
        el('div', { class: 'form-row' },
          el('div', { class: 'form-field' }, el('label', {}, 'Symbol'), qSymIn),
          el('button', { class: 'btn btn-primary', type: 'button', onclick: qFetch }, 'Fetch')),
        qOut));
      if (qState.sym) qFetch();
    }

    /* "finnhub (volume: yahoo) · Schwab: login expired" */
    function sourceText(w) {
      if (!w.source) return '—';
      return w.source + (w.volume_source && w.volume_source !== w.source ? ' (volume: ' + w.volume_source + ')' : '') +
        (w.fallback ? ' · ' + fallbackText(w) : '');
    }

    function watchCard(w) {
      return el('div', {
        class: 'watch-card',
        title: 'Open chart',
        onclick: () => { location.hash = '#/chart/' + encodeURIComponent(w.symbol || ''); },
      },
        el('div', { class: 'wc-top' },
          el('span', { class: 'wc-sym' }, w.symbol || '—'),
          stalenessBadge(w.staleness)),
        el('div', { class: 'wc-top' },
          el('span', { class: 'wc-price' + (w.error ? ' faint' : '') }, w.error ? '—' : fmtNum(w.price)),
          el('span', { class: 'wc-chg ' + clsPnl(w.change) },
            w.error ? '' : fmtSigned(w.change) + ' (' + fmtPct(w.change_pct) + ')')),
        el('div', { class: 'wc-meta' },
          el('span', {}, 'L ' + fmtNum(w.day_low)),
          el('span', {}, 'H ' + fmtNum(w.day_high)),
          el('span', {}, 'Vol ' + fmtCompact(w.volume))),
        w.source ? el('div', { class: 'wc-meta' }, el('span', {}, 'src: ' + sourceText(w))) : null,
        w.source ? el('div', { class: 'wc-meta' }, el('span', {}, priceWhen(w, fmtUtc))) : null,
        w.error ? el('div', { class: 'wc-err' }, '⚠ ' + w.error) : null);
    }

    function monitorSettingsForm(cfg, onSaved) {
      const symIn = el('input', { class: 'input', type: 'text', value: (cfg.symbols || []).join(','), placeholder: 'AAPL,MSFT', style: 'min-width:180px' });
      const minIn = el('input', { class: 'input', type: 'number', value: cfg.refresh_minutes != null ? cfg.refresh_minutes : '', placeholder: 'minutes', style: 'width:100px', min: '1' });
      const mhOnly = el('input', { type: 'checkbox' });
      mhOnly.checked = !!cfg.market_hours_only;
      return el('div', { class: 'card', style: 'margin-top:8px' },
        el('div', { class: 'form-row' },
          el('div', { class: 'form-field' }, el('label', {}, 'Symbols (comma-sep)'), symIn),
          el('div', { class: 'form-field' }, el('label', {}, 'Refresh (min)'), minIn),
          el('label', { class: 'inline-check' }, mhOnly, 'Market hours only'),
          el('button', {
            class: 'btn btn-sm btn-primary', type: 'button',
            onclick: async (e) => {
              const btn = e.currentTarget;
              btn.disabled = true;
              const body = {
                symbols: symIn.value.split(',').map((s) => s.trim().toUpperCase()).filter(Boolean),
                refresh_minutes: minIn.value ? Number(minIn.value) : undefined,
                market_hours_only: mhOnly.checked,
              };
              try {
                await api('/monitor/config', { method: 'POST', body });
                toast('Monitor settings saved', 'success');
                onSaved();
              } catch (err) {
                if (!err.auth) toast('Save failed: ' + err.message, 'error');
              } finally { btn.disabled = false; }
            },
          }, 'Save')));
    }

    await load();
  },
};

/* ============================================================================
   VIEW: Chart
   ============================================================================ */

const CHART_TIMEFRAMES = ['1d', '1wk', '1h', '30m', '15m', '5m', '1m'];
const CHART_PERIODS = ['1mo', '3mo', '6mo', '1y', '2y', '5y'];
// Intraday timeframes: 1d (one session) and 5d first, then only periods
// within the provider's lookback (config.TIMEFRAMES: 1m <= 7d, 5m/15m <= 60d,
// 1h <= 730d); a longer period is refused upstream and never offered here.
const CHART_INTRADAY_PERIODS = {
  '1m': ['1d', '5d'],
  '5m': ['1d', '5d', '1mo'],
  '15m': ['1d', '5d', '1mo'],
  '30m': ['1d', '5d', '1mo'],
  '1h': ['1d', '5d', '1mo', '3mo', '6mo', '1y'],
};
// CHART PERIOD RULES START (pure; tests/test_chart_timeframes.py runs them in node)
function chartPeriodsFor(tf) {
  return CHART_INTRADAY_PERIODS[tf] || CHART_PERIODS;
}
// a timeframe change keeps the period when allowed, else 1d (intraday) / 6mo
function chartPeriodAfterTf(tf, period) {
  if (chartPeriodsFor(tf).includes(period)) return period;
  return CHART_INTRADAY_PERIODS[tf] ? '1d' : '6mo';
}
// period 1d (one session) turns VWAP on; leaving 1d turns it off again only
// when it was turned on here (state.vwapAuto). A VWAP chip click clears vwapAuto.
function chartSetPeriod(state, period) {
  const was = state.period;
  state.period = period;
  if (period === '1d' && was !== '1d' && !state.overlays.has('vwap')) {
    state.overlays.add('vwap');
    state.vwapAuto = true;
  } else if (period !== '1d' && was === '1d' && state.vwapAuto) {
    state.overlays.delete('vwap');
    state.vwapAuto = false;
  }
  return state;
}
// CHART PERIOD RULES END
const CHART_OVERLAYS = ['sma20', 'sma50', 'sma200', 'ema12', 'ema26', 'bb', 'vwap'];
const CHART_PANES = ['volume', 'rsi', 'macd', 'stoch'];

VIEWS.chart = {
  title: 'Chart',
  async render(c, param) {
    const state = {
      symbol: (param || getStoredSym() || '').toUpperCase(),
      timeframe: '1d',
      period: '6mo',
      overlays: new Set(['sma20', 'bb']),
      panes: new Set(['volume', 'rsi']),
      vwapAuto: false,
    };

    const chartBox = el('div', { id: 'chart-container' });
    const controls = el('div', { class: 'card chart-controls' });
    c.innerHTML = '';
    c.appendChild(controls);
    c.appendChild(chartBox);

    function buildControls() {
      controls.innerHTML = '';
      const symIn = el('input', {
        class: 'input', type: 'text', value: state.symbol, placeholder: 'SYMBOL',
        spellcheck: 'false', autocapitalize: 'characters', style: 'text-transform:uppercase;width:120px',
      });
      const tfSel = selectEl(CHART_TIMEFRAMES, state.timeframe, { onchange: (e) => {
        state.timeframe = e.target.value;
        chartSetPeriod(state, chartPeriodAfterTf(state.timeframe, state.period));
        buildControls(); load();
      } });
      const perSel = selectEl(chartPeriodsFor(state.timeframe), state.period, { onchange: (e) => {
        chartSetPeriod(state, e.target.value);
        buildControls(); load();
      } });
      const go = () => {
        const s = symIn.value.trim().toUpperCase();
        if (!s) { toast('Enter a symbol first', 'warn'); return; }
        state.symbol = s;
        setStoredSym(s);
        load();
      };
      symIn.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); go(); } });

      controls.appendChild(el('div', { class: 'form-row' },
        el('div', { class: 'form-field' }, el('label', {}, 'Symbol'), symIn),
        el('div', { class: 'form-field' }, el('label', {}, 'Timeframe'), tfSel),
        el('div', { class: 'form-field' }, el('label', {}, 'Period'), perSel),
        el('button', { class: 'btn btn-primary', type: 'button', onclick: go }, 'Load')));

      const ovRow = el('div', { class: 'btn-group', style: 'margin-bottom:6px' },
        el('span', { class: 'dim', style: 'font-size:12px' }, 'Overlays:'),
        ...CHART_OVERLAYS.map((o) => chip(o, state.overlays.has(o), () => {
          if (state.overlays.has(o)) state.overlays.delete(o); else state.overlays.add(o);
          if (o === 'vwap') state.vwapAuto = false;      // the owner's choice now
          buildControls(); load();
        })));
      const pnRow = el('div', { class: 'btn-group' },
        el('span', { class: 'dim', style: 'font-size:12px' }, 'Panes:'),
        ...CHART_PANES.map((p) => chip(p, state.panes.has(p), () => {
          if (state.panes.has(p)) state.panes.delete(p); else state.panes.add(p);
          buildControls(); load();
        })));
      controls.appendChild(ovRow);
      controls.appendChild(pnRow);
    }

    async function load() {
      if (!state.symbol) {
        chartBox.innerHTML = '';
        chartBox.appendChild(el('div', { class: 'loading-box dim' }, 'Enter a symbol and press Load.'));
        return;
      }
      if (!window.Plotly) {
        chartBox.innerHTML = '';
        chartBox.appendChild(unavailable('Plotly library not found at /static/vendor/plotly.min.js'));
        return;
      }
      chartBox.innerHTML = '';
      chartBox.appendChild(spinner('Loading chart for ' + state.symbol + '…'));
      const qs = new URLSearchParams({
        timeframe: state.timeframe,
        period: state.period,
        overlays: [...state.overlays].join(','),
        panes: [...state.panes].join(','),
      });
      try {
        const fig = await api('/chart/' + encodeURIComponent(state.symbol) + '?' + qs.toString());
        chartBox.innerHTML = '';
        if (!fig || !Array.isArray(fig.data)) throw new Error('Chart payload missing data[]');
        const m = fig.meta || {};
        const where = sourceLabel(m);
        if (m.session) where.appendChild(el('span', {}, m.session === 'regular' ? 'regular hours' : 'INCLUDES EXTENDED HOURS'));
        if (m.adjustment) where.appendChild(el('span', {}, 'adjusted for ' + m.adjustment));
        chartBox.appendChild(where);
        chartMount(chartBox, fig);
      } catch (e) {
        if (e.auth) { chartBox.innerHTML = ''; return; }
        chartBox.innerHTML = '';
        chartBox.appendChild(unavailable(e.message, () => load()));
      }
    }

    buildControls();
    await load();
  },
};

/* Plotly layout/config for the chart view.
   - Narrow screens (< 640px): tighter margins and title (legend is already
     horizontal below the plot, S/R labels in the right margin).
   - Touch screens: the chart starts STATIC so a swipe always scrolls the
     page; "Pan / zoom chart" turns on pan + pinch-zoom until "Done". */
function chartPlotArgs(fig, width, touch, interactive) {
  const layout = Object.assign({}, fig.layout || {});
  if (width < 640) {
    layout.margin = Object.assign({}, layout.margin || {}, { l: 34, r: 86, t: 32 });
    layout.title = Object.assign({}, layout.title || {}, { font: { size: 13 } });
  }
  layout.dragmode = touch ? (interactive ? 'pan' : false) : (layout.dragmode || 'zoom');
  const config = { responsive: true, displaylogo: false,
    staticPlot: touch && !interactive, scrollZoom: touch && interactive };
  if (touch) config.displayModeBar = false;
  return { layout, config };
}

function chartMount(box, fig) {
  const touch = !!(window.matchMedia && window.matchMedia('(pointer: coarse)').matches);
  const plot = el('div', { class: 'chart-plot' });
  let interactive = false;
  const toggle = el('button', { class: 'btn btn-sm chart-touch-toggle', type: 'button' });
  const draw = () => {
    const { layout, config } = chartPlotArgs(fig, box.clientWidth || window.innerWidth, touch, interactive);
    if (window.Plotly.purge) window.Plotly.purge(plot);
    window.Plotly.newPlot(plot, fig.data, layout, config);
    plot.classList.toggle('chart-live', !touch || interactive);
    toggle.textContent = interactive ? 'Done (scroll page)' : 'Pan / zoom chart';
  };
  toggle.addEventListener('click', () => { interactive = !interactive; draw(); });
  if (touch) box.appendChild(el('div', { class: 'chart-touch-bar' }, toggle));
  box.appendChild(plot);
  draw();
}

/* ============================================================================
   VIEW: Technical Analysis (+ scenarios)
   ============================================================================ */

const ANALYZE_TIMEFRAMES = ['1d', '1wk', '1h', '15m', '5m', '1m'];
const ANALYZE_PERIODS = ['1mo', '3mo', '6mo', '1y', '2y', '5y'];

VIEWS.analyze = {
  title: 'Technical Analysis',
  async render(c, param) {
    const state = { symbol: (param || getStoredSym() || '').toUpperCase(), timeframe: '1d', period: '1y' };
    const results = el('div');
    c.innerHTML = '';

    const tfSel = selectEl(ANALYZE_TIMEFRAMES, state.timeframe, { onchange: (e) => { state.timeframe = e.target.value; } });
    const perSel = selectEl(ANALYZE_PERIODS, state.period, { onchange: (e) => { state.period = e.target.value; } });
    const bar = symbolBar(state.symbol, (s) => { state.symbol = s; load(); },
      [el('div', { class: 'form-field' }, el('label', {}, 'Timeframe'), tfSel),
       el('div', { class: 'form-field' }, el('label', {}, 'Period'), perSel)]);
    c.appendChild(bar);
    c.appendChild(results);

    async function load() {
      results.innerHTML = '';
      results.appendChild(spinner('Analyzing ' + state.symbol + '…'));
      const [an, sc] = await Promise.allSettled([
        api('/analyze/' + encodeURIComponent(state.symbol) + '?timeframe=' + state.timeframe + '&period=' + state.period),
        api('/scenarios/' + encodeURIComponent(state.symbol) + '?timeframe=' + state.timeframe + '&period=' + state.period),
      ]);
      results.innerHTML = '';

      if (an.status === 'fulfilled') renderAnalysis(results, an.value);
      else if (an.reason && an.reason.auth) return;
      else results.appendChild(unavailable(an.reason.message, load));

      if (sc.status === 'fulfilled') renderScenarios(results, sc.value);
      else if (!(sc.reason && sc.reason.auth)) {
        results.appendChild(el('div', { class: 'section-title' }, 'Scenario Outlook'));
        results.appendChild(unavailable('Scenarios unavailable: ' + (sc.reason.message || sc.reason), load));
      }
    }

    function renderAnalysis(host, a) {
      const meta = a.meta || {};
      const s = a.summary || {};

      host.appendChild(el('div', { class: 'card' },
        el('div', { class: 'flex-between' },
          el('h2', { class: 'mb-0' }, (meta.symbol || state.symbol) + ' — indicators'),
          el('div', { class: 'pill-row' },
            meta.timeframe ? el('span', { class: 'badge badge-info' }, 'tf ' + meta.timeframe) : null,
            meta.period ? el('span', { class: 'badge badge-info' }, meta.period) : null,
            meta.bars != null ? el('span', { class: 'badge badge-neutral' }, fmtInt(meta.bars) + ' bars') : null)),
        sourceLabel(meta),
        meta.last_bar ? el('div', { class: 'source-label' }, el('span', {}, el('span', { class: 'src-name' }, 'last bar: '), String(meta.last_bar))) : null));

      host.appendChild(el('div', { class: 'section-title' }, 'Indicator summary'));
      host.appendChild(el('div', { class: 'grid grid-4' },
        stat('Close', fmtNum(s.close)),
        stat('SMA 20', fmtNum(s.sma_20)),
        stat('SMA 50', fmtNum(s.sma_50)),
        stat('SMA 200', fmtNum(s.sma_200)),
        stat('RSI 14', fmtNum(s.rsi_14, 1), s.rsi_state ? el('span', { class: 'badge ' + rsiCls(s.rsi_state) }, String(s.rsi_state)) : null),
        stat('MACD', fmtNum(s.macd, 3), s.macd_state ? el('span', { class: 'badge ' + rsiCls(s.macd_state) }, String(s.macd_state)) : null,
          s.macd_signal != null ? 'signal ' + fmtNum(s.macd_signal, 3) : null),
        stat('MACD hist', fmtNum(s.macd_histogram, 3), null, clsPnl(s.macd_histogram)),
        stat('BB %B', fmtNum(s.bb_percent_b, 3), s.bb_position ? String(s.bb_position) : null),
        stat('ATR 14', fmtNum(s.atr_14)),
        stat('Rel volume (20d)', fmtNum(s.relative_volume_20)),
        stat('Trend', s.trend == null ? '—' : el('span', { class: 'badge ' + trendCls(s.trend) }, String(s.trend)))));

      // Support / resistance
      const sup = Array.isArray(a.support) ? a.support : [];
      const res = Array.isArray(a.resistance) ? a.resistance : [];
      host.appendChild(el('div', { class: 'section-title' }, 'Support & Resistance'));
      host.appendChild(el('div', { class: 'grid grid-2' },
        el('div', { class: 'card' }, el('h3', {}, 'Support'),
          sup.length ? table([{ label: 'Price', num: true }, { label: 'Strength' }],
            sup.map((x) => [fmtNum(x.price), x.strength != null ? String(x.strength) : '—']))
            : emptyTable('No support levels returned')),
        el('div', { class: 'card' }, el('h3', {}, 'Resistance'),
          res.length ? table([{ label: 'Price', num: true }, { label: 'Strength' }],
            res.map((x) => [fmtNum(x.price), x.strength != null ? String(x.strength) : '—']))
            : emptyTable('No resistance levels returned'))));

      // Divergences
      const dv = a.divergences || {};
      const dvRsi = Array.isArray(dv.rsi) ? dv.rsi : [];
      const dvMacd = Array.isArray(dv.macd_histogram) ? dv.macd_histogram : [];
      host.appendChild(el('div', { class: 'section-title' }, 'Divergences'));
      host.appendChild(el('div', { class: 'grid grid-2' },
        el('div', { class: 'card' }, el('h3', {}, 'RSI divergences'),
          dvRsi.length ? el('div', {}, ...dvRsi.map(genericItem)) : el('div', { class: 'dim' }, 'None detected')),
        el('div', { class: 'card' }, el('h3', {}, 'MACD histogram divergences'),
          dvMacd.length ? el('div', {}, ...dvMacd.map(genericItem)) : el('div', { class: 'dim' }, 'None detected'))));

      // Patterns
      const pats = Array.isArray(a.patterns) ? a.patterns : [];
      host.appendChild(el('div', { class: 'section-title' }, 'Recent patterns'));
      host.appendChild(pats.length
        ? table([{ label: 'Date' }, { label: 'Patterns' }],
            pats.map((p) => [fmtDate(p.date), Array.isArray(p.patterns) ? p.patterns.join(', ') : (p.patterns != null ? String(p.patterns) : '—')]))
        : emptyTable('No recent patterns'));
    }

    function rsiCls(v) {
      const s = String(v).toLowerCase();
      if (/overbought|high|bull/.test(s)) return 'badge-bearish';
      if (/oversold|low|bear/.test(s)) return 'badge-bullish';
      return 'badge-neutral';
    }
    function trendCls(v) {
      const s = String(v).toLowerCase();
      if (/bull|up/.test(s)) return 'badge-bullish';
      if (/bear|down/.test(s)) return 'badge-bearish';
      return 'badge-neutral';
    }

    function renderScenarios(host, sc) {
      const list = Array.isArray(sc.scenarios) ? sc.scenarios : [];
      host.appendChild(el('div', { class: 'section-title' }, 'Scenario Outlook'));
      host.appendChild(el('div', { class: 'info-banner' },
        'Scenario cards are speculative model outputs — interpretations, not facts or predictions. ' +
        'All underlying numbers are computed deterministically by the engine.'));
      if (sc.disclaimer) host.appendChild(el('div', { class: 'disclaimer' }, String(sc.disclaimer)));

      if (!list.length) {
        host.appendChild(emptyTable('No scenarios returned'));
        if (sc.as_of_utc) host.appendChild(sourceLabel({ as_of_utc: sc.as_of_utc }));
        return;
      }
      const order = { bullish: 0, bearish: 1, neutral: 2 };
      const sorted = [...list].sort((x, y) => (order[String(x.name).toLowerCase()] ?? 9) - (order[String(y.name).toLowerCase()] ?? 9));
      host.appendChild(el('div', { class: 'grid grid-3' }, ...sorted.map((x) => {
        const name = String(x.name || 'scenario').toLowerCase();
        const cls = ['bullish', 'bearish', 'neutral'].includes(name) ? name : 'neutral';
        return el('div', { class: 'card scenario-card ' + cls },
          el('div', { class: 'sc-head' },
            el('span', { class: 'sc-name' }, x.name || '—'),
            el('span', { class: 'btn-group' },
              x.weight != null ? el('span', { class: 'badge badge-purple' }, 'weight: ' + x.weight) : null,
              x.uncertainty != null ? el('span', { class: 'badge badge-delayed' }, 'uncertainty: ' + x.uncertainty) : null)),
          x.summary ? el('div', { class: 'sc-summary' }, String(x.summary)) : null,
          Array.isArray(x.evidence) && x.evidence.length
            ? el('div', {}, el('b', { class: 'dim', style: 'font-size:12px' }, 'Evidence'),
                el('ul', {}, ...x.evidence.map((ev) => el('li', {}, String(ev)))))
            : null,
          x.invalidation ? el('div', { class: 'sc-line' }, el('b', {}, 'Invalidation: '), String(x.invalidation)) : null,
          x.uncertainty ? el('div', { class: 'sc-line faint' }, String(x.uncertainty)) : null);
      })));
      if (sc.as_of_utc) host.appendChild(sourceLabel({ as_of_utc: sc.as_of_utc }));
    }

    await load();
  },
};

/* ============================================================================
   VIEW: TA Dashboard — v0.3 #/ta/{symbol} (frozen contract §E)

   Renders the /api/ta/{symbol} technical_package payload block by block:
   score gauge + components, multi-TF agreement, strength levels, breakout
   timeline, volume profile (Plotly), VWAP, Fibonacci, relative strength,
   regime, divergences, scenarios, historical validation.

   Degradation contract: the engine may drop any block (the key is simply
   absent) and report the reason in payload.errors / block.note. Every panel
   then shows an explicit unavailable state carrying that reason — never
   invented numbers, never a whole-view crash (each panel is isolated).
   Every panel shows its classification label; the meanings come from the
   payload's own classification_legend.
   ============================================================================ */

const TA_TF_CHOICES = ['15m', '30m', '1h', '1d', '1wk', '1mo'];
const TA_DEFAULT_TFS = ['15m', '1h', '1d', '1wk'];

function taIsObj(x) { return x != null && typeof x === 'object' && !Array.isArray(x); }

/* First payload error entry for a block prefix, e.g. "score: ...". */
function taErrFor(errors, prefix) {
  if (!Array.isArray(errors)) return null;
  for (const e of errors) {
    if (typeof e === 'string' && e.startsWith(prefix + ':')) return e;
  }
  return null;
}

/* Classification badge (measured/interpreted/hypothetical) with legend tooltip. */
function taClsBadge(cls, legend) {
  if (!cls || typeof cls !== 'string') return null;
  const color = cls === 'measured' ? 'badge-realtime'
    : cls === 'hypothetical' ? 'badge-purple' : 'badge-info';
  const desc = taIsObj(legend) && legend[cls] ? String(legend[cls]) : '';
  return el('span', { class: 'badge ' + color, title: desc ? cls + ' — ' + desc : cls }, cls);
}

/* Panel header row: title + classification badge + extra badges. */
function taHead(title, cls, legend, ...extras) {
  return el('div', { class: 'ta-panel-head' },
    el('h3', {}, title),
    taClsBadge(cls, legend),
    ...extras.filter(Boolean));
}

function taBandBadge(band) {
  const s = String(band == null ? '' : band).toLowerCase();
  const cls = /bull/.test(s) ? 'badge-bullish' : /bear/.test(s) ? 'badge-bearish' : 'badge-neutral';
  return el('span', { class: 'badge ' + cls }, s || '—');
}

function taTrendBadge(v) {
  const s = String(v == null ? '' : v).toLowerCase();
  if (!s) return el('span', { class: 'dim' }, '—');
  const cls = /up|bull/.test(s) ? 'badge-bullish' : /down|bear/.test(s) ? 'badge-bearish' : 'badge-neutral';
  return el('span', { class: 'badge ' + cls }, s);
}

function taRsiBadge(state, value) {
  const s = String(state == null ? '' : state).toLowerCase();
  if (!s && value == null) return el('span', { class: 'dim' }, '—');
  const cls = /overbought/.test(s) ? 'badge-bearish' : /oversold/.test(s) ? 'badge-bullish' : 'badge-neutral';
  const label = value != null ? fmtNum(value, 1) + (s ? ' · ' + s : '') : (s || '—');
  return el('span', { class: 'badge ' + cls }, label);
}

/* Horizontal 0-100 bar used for level strength and component scores. */
function taMiniBar(value) {
  const n = Math.max(0, Math.min(100, Number(value)));
  return el('div', { class: 'ta-mini-bar' },
    el('div', { class: 'ta-mini-track' }, el('div', { class: 'ta-mini-fill', style: 'width:' + n + '%' })),
    el('span', { class: 'mono' }, fmtNum(value, 0)));
}

/* Unavailable state for a block the engine dropped; carries the backend reason. */
function taBlockMissing(prefix, errors, extraMsg) {
  const e = taErrFor(errors, prefix);
  return unavailable(e || extraMsg || ('payload block "' + prefix + '" not present'), null);
}

function taNote(x) {
  return x && typeof x.note === 'string' && x.note
    ? el('div', { class: 'ta-note faint' }, String(x.note)) : null;
}

/* ---- panels -------------------------------------------------------------- */

function taRenderHeader(host, p) {
  const badges = el('div', { class: 'pill-row' });
  if (taIsObj(p.primary) && p.primary.timeframe) {
    badges.appendChild(el('span', { class: 'badge badge-info' }, 'primary ' + p.primary.timeframe));
  }
  if (p.as_of_utc) badges.appendChild(el('span', { class: 'badge badge-neutral' }, 'as of ' + fmtDate(p.as_of_utc)));
  badges.appendChild(taClsBadge(p.classification, p.classification_legend));
  const errList = Array.isArray(p.errors) && p.errors.length
    ? el('div', { class: 'error-banner' },
        el('b', {}, 'Engine errors (' + p.errors.length + ') — affected blocks are marked unavailable below:'),
        el('ul', { class: 'ta-err-list' }, ...p.errors.map((e) => el('li', {}, String(e)))))
    : null;
  host.appendChild(el('div', { class: 'card' },
    el('div', { class: 'flex-between' },
      el('h2', { class: 'ta-head-h2 mb-0' }, (p.symbol || '?') + ' — technical package'),
      badges),
    sourceLabel(p),
    p.note ? el('div', { class: 'warn-banner' }, 'Degraded: ' + String(p.note)) : null,
    errList));
}

function taRenderScore(host, p) {
  const legend = p.classification_legend;
  host.appendChild(el('div', { class: 'section-title' }, 'Technical Score'));
  const score = taIsObj(p.primary) ? p.primary.score : null;
  if (!taIsObj(score)) {
    host.appendChild(taBlockMissing('score', p.errors, 'score block unavailable'));
    return;
  }
  const card = el('div', { class: 'card' });
  card.appendChild(taHead('Composite score (weighted mean over available components)',
    score.classification, legend,
    score.band ? taBandBadge(score.band) : null,
    score.regime ? el('span', { class: 'badge badge-neutral' }, 'regime echo: ' + score.regime) : null));
  if (score.score == null) {
    card.appendChild(el('div', { class: 'dim' },
      'Score not computed — ' + (score.note || 'no component was computable from the current frame')));
  } else {
    const n = Math.max(0, Math.min(100, Number(score.score)));
    const cls = score.band === 'bullish' ? 'pos' : score.band === 'bearish' ? 'neg' : '';
    card.appendChild(el('div', { class: 'ta-score-row' },
      el('div', { class: 'ta-score-num ' + cls }, fmtNum(score.score, 1)),
      el('div', { class: 'dim' }, '/ 100' + (score.band ? ' · ' + score.band : ''))));
    card.appendChild(el('div', { class: 'ta-gauge' },
      el('div', { class: 'ta-gauge-fill ' + cls, style: 'width:' + n + '%' })));
    card.appendChild(el('div', { class: 'ta-gauge-zones' },
      el('span', {}, '0'), el('span', {}, 'bearish ≤ 35 · bullish ≥ 65'), el('span', {}, '100')));
  }
  if (score.note) card.appendChild(el('div', { class: 'ta-note warn-text' }, String(score.note)));
  if (score.disclaimer) card.appendChild(el('div', { class: 'disclaimer' }, String(score.disclaimer)));
  const comps = Array.isArray(score.components) ? score.components : [];
  if (comps.length) {
    card.appendChild(el('div', { class: 'section-title' }, 'Components'));
    card.appendChild(table(
      ['Component', { label: 'Weight', num: true }, { label: 'Score', num: true }, 'Evidence'],
      comps.map((cc) => [
        String((taIsObj(cc) ? cc.name : null) || '?'),
        taIsObj(cc) && cc.weight_used === false
          ? el('span', { class: 'dim', title: 'inputs unavailable — weight redistributed' }, String(cc.weight) + ' (unused)')
          : String(taIsObj(cc) ? cc.weight : '—'),
        taIsObj(cc) && cc.score != null ? taMiniBar(cc.score) : el('span', { class: 'dim' }, '—'),
        taIsObj(cc) && Array.isArray(cc.evidence) && cc.evidence.length
          ? el('span', { class: 'dim', style: 'font-size:12px' }, cc.evidence.join(' · ')) : '—',
      ])));
  }
  host.appendChild(card);
}

function taRenderMultiTF(host, p) {
  const legend = p.classification_legend;
  host.appendChild(el('div', { class: 'section-title' }, 'Multi-Timeframe Agreement'));
  const mtf = taIsObj(p.timeframes) ? p.timeframes : null;
  if (!taIsObj(mtf)) {
    host.appendChild(taBlockMissing('multi_timeframe', p.errors, 'multi-timeframe block unavailable'));
    return;
  }
  const card = el('div', { class: 'card' });
  card.appendChild(taHead('Trend agreement across timeframes', mtf.classification, legend,
    mtf.dominant_trend != null ? taTrendBadge(mtf.dominant_trend) : null,
    mtf.agreement != null ? el('span', { class: 'badge badge-neutral' }, 'agreement ' + fmtProb(mtf.agreement)) : null,
    el('span', { class: 'badge ' + (mtf.aligned ? 'badge-bullish' : 'badge-neutral') },
      mtf.aligned ? 'aligned' : 'not aligned')));
  const snaps = taIsObj(mtf.timeframes) ? mtf.timeframes : {};
  const tfErrs = taIsObj(mtf.errors) ? mtf.errors : {};
  const tfs = Object.keys(snaps);
  if (!tfs.length) {
    const errKeys = Object.keys(tfErrs);
    card.appendChild(el('div', { class: 'dim' },
      errKeys.length
        ? 'No timeframe snapshots — ' + errKeys.map((k) => k + ': ' + tfErrs[k]).join('; ')
        : 'No timeframe snapshots returned.'));
  } else {
    card.appendChild(table(['Timeframe', 'Trend', 'RSI', 'VWAP dist', 'Bars', 'Note / error'],
      tfs.map((tf) => {
        const s = snaps[tf];
        if (!taIsObj(s)) {
          return [el('span', { class: 'mono' }, tf),
            el('span', { class: 'badge badge-bearish' }, 'error'),
            el('span', { class: 'dim' }, '—'), el('span', { class: 'dim' }, '—'), el('span', { class: 'dim' }, '—'),
            el('span', { class: 'dim', style: 'font-size:12px' }, String(tfErrs[tf] || 'snapshot unavailable'))];
        }
        return [
          el('span', {}, el('span', { class: 'mono' }, tf),
            s.delayed ? el('span', {}, ' ', stalenessBadge('delayed')) : null),
          taTrendBadge(s.trend),
          taRsiBadge(taIsObj(s.rsi) ? s.rsi.state : null, taIsObj(s.rsi) ? s.rsi.value : null),
          s.vwap_distance_pct != null ? pnlSpan(s.vwap_distance_pct, 2, fmtPct) : el('span', { class: 'dim' }, '—'),
          s.bars != null ? fmtInt(s.bars) : '—',
          s.note ? el('span', { class: 'dim', style: 'font-size:12px' }, String(s.note)) : '—',
        ];
      })));
  }
  const n = taNote(mtf); if (n) card.appendChild(n);
  host.appendChild(card);
}

function taRenderLevels(host, p) {
  const legend = p.classification_legend;
  host.appendChild(el('div', { class: 'section-title' }, 'Strength Levels'));
  const card = el('div', { class: 'card' });
  card.appendChild(taHead('Pivot-cluster levels (strength = touches + recency + volume-at-level + roundness)',
    'interpreted', legend));
  const levels = taIsObj(p.primary) ? p.primary.levels : null;
  if (!Array.isArray(levels)) {
    card.appendChild(taBlockMissing('levels', p.errors, 'levels block unavailable'));
    host.appendChild(card);
    return;
  }
  if (!levels.length) {
    card.appendChild(emptyTable('No strength levels computed from the current frame'));
  } else {
    card.appendChild(table(
      ['Kind', { label: 'Price', num: true }, { label: 'Touches', num: true },
       { label: 'Strength', num: true }, { label: 'Dist %', num: true }, 'Last touch'],
      levels.map((lv) => {
        if (!taIsObj(lv)) return [el('span', { class: 'dim' }, '—'), '—', '—', '—', '—', '—'];
        return [
          el('span', { class: 'badge ' + (String(lv.kind).toLowerCase() === 'support' ? 'badge-bullish' : 'badge-bearish') },
            String(lv.kind || '?')),
          lv.price != null ? el('span', { class: 'mono' }, fmtNum(lv.price)) : '—',
          lv.touches != null ? String(lv.touches) : '—',
          lv.strength != null ? taMiniBar(lv.strength) : el('span', { class: 'dim' }, '—'),
          lv.distance_pct != null ? pnlSpan(lv.distance_pct, 2, fmtPct) : el('span', { class: 'dim' }, '—'),
          taIsObj(lv.components) && lv.components.bars_since_last_touch != null
            ? el('span', { class: 'dim' }, fmtInt(lv.components.bars_since_last_touch) + ' bars ago')
            : el('span', { class: 'dim' }, '—'),
        ];
      })));
    card.appendChild(el('div', { class: 'faint', style: 'font-size:12px;margin-top:6px' },
      'distance_pct is positive when the level sits above the last close.'));
  }
  host.appendChild(card);
}

function taRenderBreakouts(host, p) {
  const legend = p.classification_legend;
  host.appendChild(el('div', { class: 'section-title' }, 'Breakout Timeline'));
  const card = el('div', { class: 'card' });
  const events = taIsObj(p.primary) ? p.primary.breakouts : null;
  const firstCls = Array.isArray(events) && events.length && taIsObj(events[0])
    ? events[0].classification : 'interpreted';
  card.appendChild(taHead('Breakout / breakdown events (scan window)', firstCls, legend));
  if (!Array.isArray(events)) {
    card.appendChild(taBlockMissing('breakouts', p.errors, 'breakouts block unavailable'));
    host.appendChild(card);
    return;
  }
  if (!events.length) {
    card.appendChild(emptyTable('No breakout/breakdown events in the scan window'));
  } else {
    card.appendChild(el('div', { class: 'ta-timeline' },
      ...events.map((ev) => {
        if (!taIsObj(ev)) return null;
        const t = String(ev.type || 'event');
        const dotCls = t === 'breakout' ? 'up' : t === 'breakdown' ? 'down' : 'false';
        const cls = t === 'breakout' ? 'pos' : t === 'breakdown' ? 'neg' : 'warn-text';
        return el('div', { class: 'ta-timeline-item' },
          el('span', { class: 'ta-timeline-dot ' + dotCls }),
          el('div', {},
            el('div', {},
              el('b', { class: cls }, t),
              ' @ ', el('span', { class: 'mono' }, fmtNum(ev.level_price)),
              ' on ', el('span', { class: 'mono' }, fmtDate(ev.ts)),
              ev.volume_confirmed
                ? el('span', { class: 'badge badge-bullish', style: 'margin-left:6px' }, 'volume confirmed')
                : el('span', { class: 'badge badge-neutral', style: 'margin-left:6px' }, 'unconfirmed volume')),
            el('div', { class: 'dim', style: 'font-size:12px' },
              'close ' + fmtNum(ev.close) +
              (ev.rvol != null ? ' · rvol ' + fmtNum(ev.rvol, 2) + '×' : ' · rvol unavailable'))));
      }).filter(Boolean)));
  }
  host.appendChild(card);
}

function taRenderVolumeProfile(host, p) {
  const legend = p.classification_legend;
  host.appendChild(el('div', { class: 'section-title' }, 'Volume Profile'));
  const vp = taIsObj(p.primary) ? p.primary.volume_profile : null;
  if (!taIsObj(vp)) {
    host.appendChild(taBlockMissing('volume_profile', p.errors, 'volume profile unavailable'));
    return;
  }
  const card = el('div', { class: 'card' });
  card.appendChild(taHead('Volume by price (equal-width bins)', vp.classification, legend));
  card.appendChild(el('div', { class: 'grid grid-4' },
    stat('POC', vp.poc_price != null ? fmtNum(vp.poc_price) : '—'),
    stat('VAH', vp.vah != null ? fmtNum(vp.vah) : '—'),
    stat('VAL', vp.val != null ? fmtNum(vp.val) : '—'),
    stat('Total volume', vp.total_volume != null ? fmtCompact(vp.total_volume) : '—')));
  const bins = Array.isArray(vp.bins) ? vp.bins : [];
  if (!bins.length) {
    card.appendChild(el('div', { class: 'dim' }, 'No profile bins returned.'));
  } else if (!window.Plotly) {
    card.appendChild(unavailable('Plotly library not found at /static/vendor/plotly.min.js', null));
  } else {
    const box = el('div', { class: 'ta-plot' });
    card.appendChild(box);
    const hline = (y, color, dash, width) => ({
      type: 'line', xref: 'paper', x0: 0, x1: 1, yref: 'y', y0: y, y1: y,
      line: { color, dash, width },
    });
    const shapes = [];
    if (vp.poc_price != null) shapes.push(hline(vp.poc_price, '#fbbf24', 'solid', 1.5));
    if (vp.vah != null) shapes.push(hline(vp.vah, '#22d3ee', 'dot', 1));
    if (vp.val != null) shapes.push(hline(vp.val, '#22d3ee', 'dot', 1));
    const data = [{
      type: 'bar', orientation: 'h',
      x: bins.map((b) => (taIsObj(b) ? Number(b.volume) || 0 : 0)),
      y: bins.map((b) => ((taIsObj(b) ? Number(b.price_low) || 0 : 0) + (taIsObj(b) ? Number(b.price_high) || 0 : 0)) / 2),
      marker: { color: 'rgba(77, 163, 255, 0.55)', line: { color: 'rgba(77, 163, 255, 0.9)', width: 1 } },
      hovertemplate: 'price %{y:.2f}<br>volume %{x:,.0f}<extra></extra>',
    }];
    const layout = {
      height: 380, margin: { l: 72, r: 16, t: 8, b: 44 },
      paper_bgcolor: 'rgba(0,0,0,0)', plot_bgcolor: 'rgba(0,0,0,0)',
      font: { color: '#8b96a8', size: 11 },
      xaxis: { title: { text: 'volume' }, gridcolor: '#232c3d', zeroline: false },
      yaxis: { title: { text: 'price' }, gridcolor: '#1b2331', zeroline: false },
      shapes, bargap: 0.15, showlegend: false,
    };
    window.Plotly.newPlot(box, data, layout, { responsive: true, displaylogo: false });
  }
  const rv = taIsObj(p.primary) ? p.primary.rvol : null;
  if (taIsObj(rv)) {
    card.appendChild(el('div', { class: 'ta-panel-head' },
      el('h3', {}, 'RVOL (relative volume)'), taClsBadge(rv.classification, legend)));
    card.appendChild(el('div', { class: 'grid grid-3' },
      stat('Current RVOL', rv.current != null ? fmtNum(rv.current, 2) + '×' : '—'),
      stat('20-bar average', rv.average_20 != null ? fmtNum(rv.average_20, 2) + '×' : '—'),
      stat('Surges / dry-ups',
        (rv.surges != null ? fmtInt(rv.surges) : '—') + ' / ' + (rv.dry_ups != null ? fmtInt(rv.dry_ups) : '—'),
        rv.surge_threshold != null && rv.dry_threshold != null
          ? 'thresholds ' + fmtNum(rv.surge_threshold, 1) + '× / ' + fmtNum(rv.dry_threshold, 1) + '×'
          : '')));
    const rn = taNote(rv); if (rn) card.appendChild(rn);
  }
  const n = taNote(vp); if (n) card.appendChild(n);
  host.appendChild(card);
}

function taRenderVwap(host, p) {
  const legend = p.classification_legend;
  host.appendChild(el('div', { class: 'section-title' }, 'VWAP'));
  const vw = taIsObj(p.primary) ? p.primary.vwap : null;
  if (!taIsObj(vw)) {
    host.appendChild(taBlockMissing('vwap', p.errors, 'vwap block unavailable'));
    return;
  }
  const card = el('div', { class: 'card' });
  card.appendChild(taHead('Session + anchored VWAP', vw.classification, legend));
  const s = taIsObj(vw.session) ? vw.session : {};
  card.appendChild(el('div', { class: 'grid grid-4' },
    stat('Session VWAP', s.vwap != null ? fmtNum(s.vwap) : '—'),
    stat('Close', s.close != null ? fmtNum(s.close) : '—'),
    stat('Distance from VWAP', s.distance_pct != null ? pnlSpan(s.distance_pct, 2, fmtPct) : el('span', { class: 'dim' }, '—')),
    stat('Bars above / below',
      (s.bars_above != null ? fmtInt(s.bars_above) : '—') + ' / ' + (s.bars_below != null ? fmtInt(s.bars_below) : '—'),
      s.window != null ? 'window ' + fmtInt(s.window) + ' bars' : '')));
  const anchored = Array.isArray(vw.anchored) ? vw.anchored : [];
  if (anchored.length) {
    card.appendChild(el('div', { class: 'section-title' }, 'Anchored VWAP'));
    card.appendChild(table(['Anchor (UTC)', { label: 'VWAP', num: true }, { label: 'Dist %', num: true }],
      anchored.map((a) => [
        taIsObj(a) ? fmtUtc(a.anchor_ts) : '—',
        taIsObj(a) && a.vwap != null ? el('span', { class: 'mono' }, fmtNum(a.vwap)) : el('span', { class: 'dim' }, '—'),
        taIsObj(a) && a.distance_pct != null ? pnlSpan(a.distance_pct, 2, fmtPct) : el('span', { class: 'dim' }, '—'),
      ])));
  }
  const n = taNote(vw); if (n) card.appendChild(n);
  host.appendChild(card);
}

function taRenderFib(host, p) {
  const legend = p.classification_legend;
  host.appendChild(el('div', { class: 'section-title' }, 'Fibonacci'));
  const fb = taIsObj(p.primary) ? p.primary.fibonacci : null;
  if (!taIsObj(fb)) {
    host.appendChild(taBlockMissing('fibonacci', p.errors, 'fibonacci block unavailable'));
    return;
  }
  const card = el('div', { class: 'card' });
  card.appendChild(taHead('Retracements & extensions from the dominant swing', fb.classification, legend));
  const swing = taIsObj(fb.swing) ? fb.swing : null;
  if (!swing) {
    card.appendChild(el('div', { class: 'dim' },
      'No swing available — ' + (fb.note || 'no confirmed pivot high/low pair in the scan window')));
  } else {
    card.appendChild(el('div', { class: 'grid grid-4' },
      stat('Swing', String(swing.kind || '—') + (swing.kind === 'up' ? ' ↑' : swing.kind === 'down' ? ' ↓' : '')),
      stat('Swing high', swing.high_price != null ? fmtNum(swing.high_price) : '—', swing.high_ts ? fmtDate(swing.high_ts) : ''),
      stat('Swing low', swing.low_price != null ? fmtNum(swing.low_price) : '—', swing.low_ts ? fmtDate(swing.low_ts) : ''),
      stat('Range', swing.range != null ? fmtNum(swing.range) : '—')));
    const retrace = taIsObj(fb.retracements) ? fb.retracements : null;
    if (taIsObj(retrace) && Array.isArray(retrace.levels) && retrace.levels.length) {
      card.appendChild(el('div', { class: 'section-title' },
        'Retracement levels' + (retrace.direction ? ' (direction ' + retrace.direction + ')' : '')));
      card.appendChild(table(['Level', { label: 'Price', num: true }],
        retrace.levels.map((lv) => [
          taIsObj(lv) && lv.level != null ? el('span', { class: 'mono' }, fmtNum(lv.level, 3)) : '—',
          taIsObj(lv) && lv.price != null ? el('span', { class: 'mono' }, fmtNum(lv.price)) : el('span', { class: 'dim' }, '—'),
        ])));
    }
    const ext = taIsObj(fb.extensions) ? fb.extensions : null;
    if (taIsObj(ext) && Array.isArray(ext.levels) && ext.levels.length) {
      card.appendChild(el('div', { class: 'section-title' }, 'Extension targets'));
      card.appendChild(table(['Level', { label: 'Price', num: true }],
        ext.levels.map((lv) => [
          taIsObj(lv) && lv.level != null ? el('span', { class: 'mono' }, fmtNum(lv.level, 3)) : '—',
          taIsObj(lv) && lv.price != null ? el('span', { class: 'mono' }, fmtNum(lv.price)) : el('span', { class: 'dim' }, '—'),
        ])));
    }
    if (taIsObj(fb.nearest_retracement)) {
      const nr = fb.nearest_retracement;
      card.appendChild(el('div', { class: 'ta-note' },
        'Nearest retracement to the last close: ' +
        (nr.level != null ? fmtNum(nr.level, 3) : '—') + ' @ ' +
        (nr.price != null ? fmtNum(nr.price) : '—') +
        (nr.distance_pct != null ? ' (' + fmtPct(nr.distance_pct) + ')' : '')));
    }
  }
  const n = taNote(fb); if (n) card.appendChild(n);
  host.appendChild(card);
}

function taRenderRS(host, p) {
  const legend = p.classification_legend;
  host.appendChild(el('div', { class: 'section-title' }, 'Relative Strength vs Benchmarks'));
  const rs = taIsObj(p.relative_strength) ? p.relative_strength : null;
  const card = el('div', { class: 'card' });
  card.appendChild(taHead('RS ratios (symbol frame vs benchmark frames)',
    rs ? rs.classification : 'measured', legend,
    rs && rs.overall != null ? el('span', { class: 'badge badge-neutral' }, 'overall ' + fmtNum(rs.overall, 3)) : null));
  if (!rs) {
    card.appendChild(taBlockMissing('relative_strength', p.errors,
      'relative strength omitted — no benchmark frames resolved or the benchmark fetch failed'));
  } else {
    const entries = taIsObj(rs.benchmarks) ? Object.entries(rs.benchmarks) : [];
    if (!entries.length) {
      card.appendChild(el('span', { class: 'dim' }, 'No benchmark comparisons returned.'));
    } else {
      card.appendChild(table(
        ['Benchmark', { label: 'RS 21', num: true }, { label: 'RS 63', num: true }, { label: 'RS 126', num: true }, 'vs SMA50'],
        entries.map(([label, e]) => {
          e = taIsObj(e) ? e : {};
          const cell = (k, ok) => e[k] != null
            ? el('span', {}, el('span', { class: 'mono' }, fmtNum(e[k], 3)),
                e[ok] != null ? el('span', {}, ' ', e[ok] ? '↑' : '↓') : null)
            : el('span', { class: 'dim' }, '—');
          return [
            String(label),
            cell('rs_21', 'outperformed_21'),
            cell('rs_63', 'outperformed_63'),
            cell('rs_126', 'outperformed_126'),
            e.vs_sma50 != null
              ? el('span', { class: 'badge ' + (e.vs_sma50 === 'above' ? 'badge-bullish' : 'badge-bearish') }, String(e.vs_sma50))
              : el('span', { class: 'dim' }, '—'),
          ];
        })));
    }
    const n = taNote(rs); if (n) card.appendChild(n);
  }
  host.appendChild(card);

  /* Benchmark snapshots (spy / qqq / sector) — each entry degrades on its own. */
  const benches = taIsObj(p.benchmarks) ? p.benchmarks : null;
  if (!taIsObj(benches)) return;
  const rows = Object.entries(benches).filter(([, v]) => taIsObj(v)).map(([key, b]) => {
    const s = taIsObj(b.snapshot) ? b.snapshot : null;
    return [
      el('span', {}, String(b.symbol || key) + (key === 'sector' ? ' (sector ETF)' : '')),
      b.error ? el('span', { class: 'badge badge-bearish', title: String(b.error) }, 'error')
        : s ? taTrendBadge(s.trend) : el('span', { class: 'dim' }, '—'),
      s && taIsObj(s.rsi) ? taRsiBadge(s.rsi.state, s.rsi.value) : el('span', { class: 'dim' }, '—'),
      s && taIsObj(s.regime_inputs) && s.regime_inputs.close != null
        ? el('span', { class: 'mono' }, fmtNum(s.regime_inputs.close))
        : el('span', { class: 'dim' }, '—'),
      b.error ? el('span', { class: 'dim', style: 'font-size:12px' }, String(b.error))
        : s && s.note ? el('span', { class: 'dim', style: 'font-size:12px' }, String(s.note)) : '—',
    ];
  });
  if (!rows.length) return;
  const bcard = el('div', { class: 'card' });
  bcard.appendChild(taHead('Benchmark snapshots (1d)', 'interpreted', legend));
  bcard.appendChild(table(['Benchmark', 'Trend', 'RSI', 'Close', 'Note / error'], rows));
  host.appendChild(bcard);
}

function taRenderRegime(host, p) {
  const legend = p.classification_legend;
  host.appendChild(el('div', { class: 'section-title' }, 'Market Regime'));
  const rg = taIsObj(p.regime) ? p.regime : null;
  const card = el('div', { class: 'card' });
  card.appendChild(taHead('Benchmark regime (SPY · QQQ · sector consensus)',
    rg ? rg.classification : 'interpreted', legend));
  if (!rg) {
    card.appendChild(taBlockMissing('regime', p.errors, 'regime block unavailable'));
    host.appendChild(card);
    return;
  }
  const r = String(rg.regime || 'unknown').toLowerCase();
  const rCls = r === 'bullish' ? 'badge-bullish' : r === 'bearish' ? 'badge-bearish'
    : r === 'high_vol' ? 'badge-delayed' : 'badge-neutral';
  card.appendChild(el('div', { class: 'ta-regime-row' },
    el('span', { class: 'badge ' + rCls, style: 'font-size:15px;padding:6px 14px' }, r),
    taIsObj(rg.symbol_trend)
      ? el('span', {}, el('span', { class: 'dim' }, 'symbol trend '), taTrendBadge(rg.symbol_trend.trend))
      : null));
  const inputs = taIsObj(rg.inputs) ? rg.inputs : {};
  card.appendChild(el('div', { class: 'grid grid-4' },
    stat('Close', inputs.close != null ? fmtNum(inputs.close) : '—'),
    stat('SMA 50', inputs.sma50 != null ? fmtNum(inputs.sma50) : '—'),
    stat('SMA 200', inputs.sma200 != null ? fmtNum(inputs.sma200) : '—'),
    stat('ATR %', inputs.atr_pct != null ? fmtNum(inputs.atr_pct, 2) : '—',
      inputs.atr_pct_pctile != null ? 'pctile ' + fmtNum(inputs.atr_pct_pctile, 1) : ''),
    stat('Realized vol 20d', inputs.realized_vol_20 != null ? fmtNum(inputs.realized_vol_20, 3) : '—',
      inputs.realized_vol_pctile != null ? 'pctile ' + fmtNum(inputs.realized_vol_pctile, 1) : ''),
    stat('Return 21d', inputs.ret_21_pct != null ? pnlSpan(inputs.ret_21_pct, 2, fmtPct) : el('span', { class: 'dim' }, '—')),
    stat('Bars', inputs.bars != null ? fmtInt(inputs.bars) : '—',
      inputs.lookback != null ? 'lookback ' + fmtInt(inputs.lookback) : ''),
    stat('Rules fired', Array.isArray(rg.rules_fired) ? String(rg.rules_fired.length) : '0')));
  if (Array.isArray(rg.rules_fired) && rg.rules_fired.length) {
    card.appendChild(el('ul', { class: 'ta-err-list' }, ...rg.rules_fired.map((x) => el('li', {}, String(x)))));
  }
  const n = taNote(rg); if (n) card.appendChild(n);
  host.appendChild(card);
}

function taRenderDivergences(host, p) {
  const legend = p.classification_legend;
  host.appendChild(el('div', { class: 'section-title' }, 'Divergences'));
  const dv = taIsObj(p.primary) ? p.primary.divergences : null;
  if (!taIsObj(dv)) {
    host.appendChild(taBlockMissing('divergences', p.errors, 'divergences block unavailable'));
    return;
  }
  const card = el('div', { class: 'card' });
  card.appendChild(taHead('RSI / MACD histogram divergences (scan window)', dv.classification, legend,
    dv.active_bullish ? el('span', { class: 'badge badge-bullish' }, 'active bullish') : null,
    dv.active_bearish ? el('span', { class: 'badge badge-bearish' }, 'active bearish') : null));
  const events = [];
  for (const ind of ['rsi', 'macd_histogram']) {
    if (Array.isArray(dv[ind])) for (const ev of dv[ind]) if (taIsObj(ev)) events.push({ ind, ev });
  }
  if (!events.length) {
    card.appendChild(emptyTable('No divergences detected in the scan window'));
  } else {
    card.appendChild(table(['Type', 'Indicator', 'Pivot 1', 'Pivot 2', 'Prices'],
      events.map(({ ind, ev }) => {
        const t = String(ev.type || 'divergence');
        const cls = /bullish/.test(t) ? 'badge-bullish' : /bearish/.test(t) ? 'badge-bearish' : 'badge-neutral';
        const ts = Array.isArray(ev.ts) ? ev.ts : [];
        const prices = Array.isArray(ev.prices) ? ev.prices : [];
        return [
          el('span', { class: 'badge ' + cls }, t),
          String(ev.indicator || ind),
          ts.length ? el('span', { class: 'mono', style: 'font-size:12px' }, fmtDate(ts[0])) : '—',
          ts.length > 1 ? el('span', { class: 'mono', style: 'font-size:12px' }, fmtDate(ts[1])) : '—',
          prices.length
            ? el('span', { class: 'mono' }, fmtNum(prices[0]) + ' / ' + (prices.length > 1 ? fmtNum(prices[1]) : '—'))
            : '—',
        ];
      })));
    if (taIsObj(dv.most_recent)) {
      const mr = dv.most_recent;
      card.appendChild(el('div', { class: 'ta-note' },
        'Most recent: ' + String(mr.type || '?') + ' (' + String(mr.indicator || '?') + ')' +
        (Array.isArray(mr.ts) && mr.ts.length > 1 ? ' · ' + fmtDate(mr.ts[1]) : '')));
    }
  }
  const n = taNote(dv); if (n) card.appendChild(n);
  host.appendChild(card);
}

function taRenderScenarios(host, p) {
  host.appendChild(el('div', { class: 'section-title' }, 'Scenarios & Invalidation'));
  host.appendChild(el('div', { class: 'info-banner' },
    'Scenario cards are hypothetical model framings — not predictions. All underlying numbers are engine-computed.'));
  const sc = taIsObj(p.scenarios) ? p.scenarios : null;
  if (!taIsObj(sc)) {
    host.appendChild(taBlockMissing('scenarios', p.errors, 'scenarios block unavailable'));
    return;
  }
  const card = el('div', { class: 'card' });
  const bias = taIsObj(sc.bias) ? sc.bias : null;
  card.appendChild(taHead('Scenario framing', 'hypothetical', p.classification_legend,
    bias && bias.label != null ? taBandBadge(bias.label) : null));
  if (bias && bias.score != null) {
    const comps = taIsObj(bias.components)
      ? Object.entries(bias.components)
          .map(([k, v]) => k + ' ' + (typeof v === 'number' ? (v >= 0 ? '+' : '') + fmtNum(v, 0) : String(v)))
          .join(' · ')
      : '';
    card.appendChild(el('div', { class: 'ta-scen-bias' },
      el('span', { class: 'ta-scen-score' }, fmtNum(bias.score, 1)),
      el('span', { class: 'dim' }, '/ 100 bias' + (comps ? ' — ' + comps : ''))));
  }
  if (taIsObj(sc.data)) {
    card.appendChild(el('div', { class: 'dim', style: 'font-size:12px;margin-bottom:8px' },
      [sc.data.timeframe, sc.data.period,
       sc.data.bars != null ? fmtInt(sc.data.bars) + ' bars' : null,
       sc.data.last_bar ? 'last ' + fmtDate(sc.data.last_bar) : null].filter(Boolean).join(' · ')));
  }
  const cards = Array.isArray(sc.scenarios) ? sc.scenarios : [];
  if (cards.length) {
    card.appendChild(el('div', { class: 'grid grid-3' }, ...cards.map((x) => {
      if (!taIsObj(x)) return null;
      const cls = String(x.name || '').toLowerCase();
      return el('div', { class: 'scenario-card ' + (cls || 'neutral') },
        el('div', { class: 'sc-head' },
          el('span', { class: 'sc-name' }, String(x.name || '?')),
          x.weight != null ? el('span', { class: 'badge badge-purple', title: 'role of this scenario given the bias score' },
            'weight: ' + String(x.weight)) : null,
          x.uncertainty ? el('span', { class: 'badge badge-delayed' }, 'uncertainty ' + String(x.uncertainty)) : null),
        x.summary ? el('div', { class: 'sc-summary' }, String(x.summary)) : null,
        Array.isArray(x.evidence) && x.evidence.length
          ? el('ul', {}, ...x.evidence.map((e) => el('li', {}, String(e)))) : null,
        x.invalidation ? el('div', { class: 'sc-line warn-text' }, 'Invalidation: ' + String(x.invalidation)) : null,
        x.uncertainty ? el('div', { class: 'sc-line faint' }, String(x.uncertainty)) : null);
    }).filter(Boolean)));
  } else {
    card.appendChild(el('div', { class: 'dim' }, 'No scenario cards returned.'));
  }
  if (sc.disclaimer) card.appendChild(el('div', { class: 'disclaimer' }, String(sc.disclaimer)));
  if (sc.as_of_utc) card.appendChild(sourceLabel({ as_of_utc: sc.as_of_utc }));
  host.appendChild(card);
}

function taRenderValidation(host, p) {
  const legend = p.classification_legend;
  host.appendChild(el('div', { class: 'section-title' }, 'Signal Validation (historical)'));
  const v = p.validation;
  if (v == null) {
    const extra = taErrFor(p.errors, 'validation');
    host.appendChild(el('div', { class: 'card' }, el('div', { class: 'dim' },
      'Validation not included in this payload' +
      (extra ? ' — ' + extra : ' — tick "Validate" above and reload to request it.') +
      ' Historical hit-rates of the scoring rules on past data, never a prediction.')));
    return;
  }
  if (!taIsObj(v)) {
    host.appendChild(unavailable('validation payload is malformed'));
    return;
  }
  const card = el('div', { class: 'card' });
  card.appendChild(taHead('Historical validation of the scoring rules', v.classification, legend));
  card.appendChild(el('div', { class: 'grid grid-4' },
    stat('Evaluations', v.evaluations != null ? fmtInt(v.evaluations) : '—'),
    stat('Horizons (bars)', Array.isArray(v.horizons) && v.horizons.length ? v.horizons.join(', ') : '—'),
    stat('Step', v.step != null ? fmtInt(v.step) : '—'),
    stat('Max evaluations', v.max_evals != null ? fmtInt(v.max_evals) : '—')));
  const hs = Array.isArray(v.horizons) && v.horizons.length ? v.horizons : [5, 20];
  const bands = taIsObj(v.by_band) ? Object.entries(v.by_band) : [];
  if (bands.length) {
    card.appendChild(table(['Band', { label: 'n', num: true },
      ...hs.flatMap((h) => [
        { label: 'fwd ' + h + 'd mean %', num: true },
        { label: 'positive ' + h + 'd %', num: true },
      ])],
      bands.map(([band, e]) => {
        e = taIsObj(e) ? e : {};
        return [
          taBandBadge(band),
          e.n != null ? String(e.n) : '—',
          ...hs.flatMap((h) => [
            e['fwd_' + h + 'd_mean_pct'] != null
              ? pnlSpan(e['fwd_' + h + 'd_mean_pct'], 2, fmtPct) : el('span', { class: 'dim' }, '—'),
            e['positive_' + h + 'd_pct'] != null
              ? fmtNum(e['positive_' + h + 'd_pct'], 1) + '%' : el('span', { class: 'dim' }, '—'),
          ]),
        ];
      })));
  } else {
    card.appendChild(el('div', { class: 'dim' }, 'No band statistics returned.'));
  }
  if (v.note) card.appendChild(el('div', { class: 'ta-note warn-text' }, String(v.note)));
  if (v.disclaimer) card.appendChild(el('div', { class: 'disclaimer' }, String(v.disclaimer)));
  host.appendChild(card);
}

function taRenderLegend(host, p) {
  const legend = taIsObj(p.classification_legend) ? p.classification_legend : {};
  host.appendChild(el('div', { class: 'section-title' }, 'Classification Legend'));
  const rows = Object.entries(legend).map(([k, v]) => [taClsBadge(k, legend), String(v)]);
  host.appendChild(el('div', { class: 'card' },
    rows.length ? table(['Class', 'Meaning'], rows)
      : el('div', { class: 'dim' }, 'Legend not present in payload.')));
}

/* Render the whole TA package; each panel is isolated so one failing block
   can never take the view down (contract: degrade, never crash/fabricate). */
function renderTaPackage(host, p) {
  if (!taIsObj(p)) {
    host.appendChild(unavailable('TA payload is not a JSON object'));
    return;
  }
  const panels = [
    taRenderHeader, taRenderScore, taRenderMultiTF, taRenderLevels, taRenderBreakouts,
    taRenderVolumeProfile, taRenderVwap, taRenderFib, taRenderRS, taRenderRegime,
    taRenderDivergences, taRenderScenarios, taRenderValidation, taRenderLegend,
  ];
  for (const fn of panels) {
    try {
      fn(host, p);
    } catch (e) {
      host.appendChild(unavailable('Panel "' + (fn.name || 'ta') + '" failed to render: ' + (e.message || e), null));
    }
  }
}

VIEWS.ta = {
  title: 'TA Dashboard',
  async render(c, param) {
    const state = {
      symbol: (param || getStoredSym() || '').toUpperCase(),
      timeframes: new Set(TA_DEFAULT_TFS),
      validate: false,
      benchmarks: true,
    };
    const controls = el('div', { class: 'card' });
    const results = el('div');
    c.innerHTML = '';
    c.appendChild(controls);
    c.appendChild(results);

    function buildControls() {
      controls.innerHTML = '';
      controls.appendChild(symbolBar(state.symbol, (s) => { state.symbol = s; load(); }, [
        el('div', { class: 'form-field' }, el('label', {}, 'Validation'),
          el('label', { class: 'ta-check' },
            el('input', { type: 'checkbox', checked: state.validate ? true : undefined,
              onchange: (e) => { state.validate = !!e.target.checked; } }),
            el('span', {}, 'run historical validation'))),
        el('div', { class: 'form-field' }, el('label', {}, 'Benchmarks'),
          el('label', { class: 'ta-check' },
            el('input', { type: 'checkbox', checked: state.benchmarks ? true : undefined,
              onchange: (e) => { state.benchmarks = !!e.target.checked; } }),
            el('span', {}, 'SPY / QQQ / sector'))),
      ]));
      controls.appendChild(el('div', { class: 'btn-group' },
        el('span', { class: 'dim', style: 'font-size:12px;align-self:center' }, 'Timeframes:'),
        ...TA_TF_CHOICES.map((tf) => chip(tf, state.timeframes.has(tf), () => {
          if (state.timeframes.has(tf)) {
            if (state.timeframes.size <= 1) { toast('Keep at least one timeframe', 'warn'); return; }
            state.timeframes.delete(tf);
          } else {
            state.timeframes.add(tf);
          }
          buildControls();
          load();
        }))));
    }

    async function load() {
      if (!state.symbol) {
        results.innerHTML = '';
        results.appendChild(el('div', { class: 'loading-box dim' }, 'Enter a symbol and press Load.'));
        return;
      }
      results.innerHTML = '';
      results.appendChild(spinner('Loading TA package for ' + state.symbol + '…'));
      const qs = 'timeframes=' + encodeURIComponent([...state.timeframes].join(',')) +
        '&validate=' + (state.validate ? 'true' : 'false') +
        '&benchmarks=' + (state.benchmarks ? 'true' : 'false');
      let p;
      try {
        p = await api('/ta/' + encodeURIComponent(state.symbol) + '?' + qs);
      } catch (e) {
        results.innerHTML = '';
        if (e.auth) return;
        results.appendChild(unavailable(e.message, () => load()));
        return;
      }
      results.innerHTML = '';
      renderTaPackage(results, p);
    }

    buildControls();
    await load();
  },
};

/* ============================================================================
   VIEW: Portfolio
   ============================================================================ */

VIEWS.portfolio = {
  title: 'Portfolio',
  async render(c, _param) {
    const host = el('div');
    c.innerHTML = '';
    c.appendChild(host);

    async function load() {
      host.innerHTML = '';
      host.appendChild(spinner('Loading portfolio…'));
      let p, txs = [], audit = [], batches = [];
      try {
        [p, txs, audit, batches] = await Promise.all([
          api('/portfolio'),
          api('/portfolio/transactions').then((r) => r.transactions || []),
          api('/portfolio/audit?limit=10').then((r) => r.audit || []),
          api('/portfolio/import/batches').then((r) => (r.batches || []).slice(0, 5)),
        ]);
      }
      catch (e) {
        host.innerHTML = '';
        if (e.auth) { host.appendChild(el('div', { class: 'loading-box dim' }, 'Sign in to load portfolio.')); return; }
        host.appendChild(unavailable(e.message, load));
        return;
      }
      host.innerHTML = '';

      const t = p.totals || {};
      host.appendChild(el('div', { class: 'section-title' }, 'Totals'));
      host.appendChild(el('div', { class: 'grid grid-4' },
        stat('Invested', fmtUsd(t.invested)),
        stat('Market value', fmtUsd(t.market_value)),
        stat('Unrealized P&L', fmtUsdSigned(t.unrealized_pnl), null, clsPnl(t.unrealized_pnl)),
        stat('Realized P&L', fmtUsdSigned(t.realized_pnl), null, clsPnl(t.realized_pnl)),
        stat('Dividends', fmtUsd(t.dividends_total)),
        stat('ROC returned', fmtUsd(t.roc_total)),
        /* total_pnl is dollars; total_return is the fraction (was shown here) */
        stat('Total return', fmtUsdSigned(t.total_pnl), null, clsPnl(t.total_pnl)),
        stat('Total return %', t.total_return_pct == null ? '—' : fmtPct(t.total_return_pct), t.first_date ? 'since ' + fmtDate(t.first_date) : null, clsPnl(t.total_return_pct))));
      if (p.as_of_utc) host.appendChild(sourceLabel({ as_of_utc: p.as_of_utc }));

      /* positions */
      const pos = p.positions || {};
      const syms = Object.keys(pos);
      host.appendChild(el('div', { class: 'section-title' }, 'Positions (' + syms.length + ')'));
      if (!syms.length) host.appendChild(emptyTable('No positions yet — add a transaction below.'));
      else {
        host.appendChild(table(
          [{ label: 'Symbol' }, { label: 'Shares', num: true }, { label: 'Avg cost', num: true },
           { label: 'Mkt value', num: true }, { label: 'Unreal P&L', num: true }, { label: 'Total P&L', num: true },
           { label: 'Return %', num: true }, { label: 'Dividends', num: true }, { label: 'Yield %', num: true }, { label: 'Realized', num: true },
           { label: 'Price source', cls: 'col-price-source' }],
          syms.map((sym) => {
            const x = pos[sym] || {};
            return [
              el('span', { class: 'sym', style: 'cursor:pointer', onclick: () => { location.hash = '#/analyze/' + encodeURIComponent(sym); } }, sym),
              fmtNum(x.shares, 2), fmtUsd(x.avg_cost), fmtUsd(x.market_value),
              el('span', { class: clsPnl(x.unrealized_pnl) }, fmtUsdSigned(x.unrealized_pnl)),
              el('span', { class: clsPnl(x.total_pnl) }, fmtUsdSigned(x.total_pnl)),
              el('span', { class: clsPnl(x.total_return_pct) }, x.total_return_pct == null ? '—' : fmtNum(x.total_return_pct) + '%'),
              fmtUsd(x.dividends_received),
              x.income_yield_pct == null ? '—' : fmtNum(x.income_yield_pct) + '%',
              el('span', { class: clsPnl(x.realized_pnl) }, fmtUsdSigned(x.realized_pnl)),
              priceOrigin((p.price_sources || {})[sym]),
            ];
          })));
        host.appendChild(priceOriginList(syms, p.price_sources));
      }

      /* transactions: newest first, inline edit, delete with confirm */
      host.appendChild(el('div', { class: 'section-title' }, 'Transactions (' + txs.length + ')'));
      host.appendChild(txTable(txs, load));
      if (audit.length || batches.length) host.appendChild(auditList(audit, batches, load));

      /* add transaction */
      host.appendChild(el('div', { class: 'section-title' }, 'Add transaction'));
      host.appendChild(txForm(load));

      /* CSV import */
      host.appendChild(el('div', { class: 'section-title' }, 'CSV import'));
      host.appendChild(importCard(load));
    }

    function txForm(onDone) {
      const symIn = el('input', { class: 'input', type: 'text', value: getStoredSym(), placeholder: 'SYMBOL', style: 'text-transform:uppercase;width:110px' });
      const typeSel = selectEl(['BUY', 'SELL', 'SPLIT'], 'BUY');
      const qtyIn = el('input', { class: 'input', type: 'number', step: 'any', min: '0', placeholder: 'Qty', style: 'width:100px' });
      const pxIn = el('input', { class: 'input', type: 'number', step: 'any', min: '0', placeholder: 'Price', style: 'width:110px' });
      const dateIn = el('input', { class: 'input', type: 'date', value: todayISO() });
      const feesIn = el('input', { class: 'input', type: 'number', step: 'any', min: '0', placeholder: 'Fees (opt)', style: 'width:100px' });
      const noteIn = el('input', { class: 'input', type: 'text', placeholder: 'Note (opt)', style: 'min-width:140px' });
      const out = el('div');
      return el('div', { class: 'card' },
        el('form', {
          onsubmit: async (e) => {
            e.preventDefault();
            out.innerHTML = '';
            const sym = symIn.value.trim().toUpperCase();
            const qty = Number(qtyIn.value);
            const px = Number(pxIn.value);
            if (!sym) { toast('Symbol is required', 'warn'); return; }
            if (!(qty > 0)) { toast('Quantity must be > 0', 'warn'); return; }
            if (typeSel.value !== 'SPLIT' && !(px >= 0)) { toast('Price is required', 'warn'); return; }
            const body = { symbol: sym, tx_type: typeSel.value, quantity: qty, price: px, date: dateIn.value || todayISO() };
            if (feesIn.value) body.fees = Number(feesIn.value);
            if (noteIn.value.trim()) body.note = noteIn.value.trim();
            try {
              const r = await api('/portfolio/transaction', { method: 'POST', body });
              toast('Transaction saved' + (r && r.transaction_id != null ? ' (#' + r.transaction_id + ')' : ''), 'success');
              qtyIn.value = ''; pxIn.value = ''; feesIn.value = ''; noteIn.value = '';
              setStoredSym(sym);
              onDone();
            } catch (err) {
              if (err.auth) return;
              out.innerHTML = '';
              out.appendChild(el('div', { class: 'error-banner' }, 'Save failed: ' + err.message));
              toast('Save failed: ' + err.message, 'error');
            }
          },
        },
          el('div', { class: 'form-row' },
            el('div', { class: 'form-field' }, el('label', {}, 'Symbol'), symIn),
            el('div', { class: 'form-field' }, el('label', {}, 'Type'), typeSel),
            el('div', { class: 'form-field' }, el('label', {}, 'Quantity'), qtyIn),
            el('div', { class: 'form-field' }, el('label', {}, 'Price'), pxIn),
            el('div', { class: 'form-field' }, el('label', {}, 'Date'), dateIn),
            el('div', { class: 'form-field' }, el('label', {}, 'Fees'), feesIn),
            el('div', { class: 'form-field' }, el('label', {}, 'Note'), noteIn),
            el('button', { class: 'btn btn-primary', type: 'submit' }, 'Add')),
          out));
    }

    /* Undo one audited change, then reload positions/totals. */
    async function undoChange(auditId, onDone) {
      try {
        await api('/portfolio/audit/' + auditId + '/undo', { method: 'POST' });
        toast('Change undone', 'success');
        onDone();
      } catch (err) {
        if (!err.auth) toast('Undo failed: ' + err.message, 'error');
      }
    }

    function txSummary(t) {
      const q = t.quantity != null ? fmtNum(t.quantity, 4).replace(/\.?0+$/, '') : '';
      if (t.tx_type === 'DIVIDEND') return 'DIVIDEND ' + t.symbol + ' ' + fmtUsd(t.amount) + ' on ' + t.date;
      if (t.tx_type === 'SPLIT') return 'SPLIT ' + t.symbol + ' ' + q + ':1 on ' + t.date;
      return t.tx_type + ' ' + q + ' ' + t.symbol + ' @ ' + fmtUsd(t.price) + ' on ' + t.date;
    }

    function txTable(txs, onDone) {
      if (!txs.length) return emptyTable('No transactions yet.');
      const wrap = el('div');
      let editing = null;
      const headers = [{ label: 'Date' }, { label: 'Symbol' }, { label: 'Type' }, { label: 'Qty', num: true },
        { label: 'Price', num: true }, { label: 'Fees', num: true }, { label: 'Note' }, { label: '' }];

      function viewRow(t) {
        const isDiv = t.tx_type === 'DIVIDEND';
        return [
          String(t.date), el('span', { class: 'sym' }, t.symbol), t.tx_type,
          isDiv ? null : t.tx_type === 'SPLIT' ? fmtNum(t.quantity, 4).replace(/\.?0+$/, '') + ':1' : fmtNum(t.quantity, 4).replace(/\.?0+$/, ''),
          isDiv ? fmtUsd(t.amount) + ' cash' : t.tx_type === 'SPLIT' ? null : fmtUsd(t.price),
          t.fees ? fmtUsd(t.fees) : null,
          t.note || null,
          el('span', { class: 'tx-actions' },
            el('button', { class: 'btn btn-sm', type: 'button', onclick: () => { editing = t.id; paint(); } }, 'Edit'),
            el('button', { class: 'btn btn-sm btn-danger', type: 'button', onclick: () => del(t) }, 'Delete')),
        ];
      }

      function editRow(t) {
        const isDiv = t.tx_type === 'DIVIDEND';
        const inp = (type, value, w, extra) => el('input', Object.assign(
          { class: 'input input-sm', type, value: value == null ? '' : String(value), style: 'width:' + w }, extra || {}));
        const dateIn = inp('date', t.date, '140px');
        const noteIn = inp('text', t.note || '', '140px');
        const symIn = isDiv ? null : inp('text', t.symbol, '80px', { style: 'width:80px;text-transform:uppercase' });
        const typeSel = isDiv ? null : selectEl(['BUY', 'SELL', 'SPLIT'], t.tx_type);
        const qtyIn = isDiv ? null : inp('number', t.quantity, '90px', { step: 'any', min: '0' });
        const pxIn = isDiv ? null : inp('number', t.price, '100px', { step: 'any', min: '0' });
        const feesIn = isDiv ? null : inp('number', t.fees || 0, '80px', { step: 'any', min: '0' });
        const save = async () => {
          const body = { date: dateIn.value, note: noteIn.value };
          if (!isDiv) {
            Object.assign(body, { symbol: symIn.value.trim().toUpperCase(), tx_type: typeSel.value,
              quantity: Number(qtyIn.value), fees: Number(feesIn.value || 0) });
            if (typeSel.value !== 'SPLIT') body.price = Number(pxIn.value);
          }
          try {
            const r = await api('/portfolio/transactions/' + t.id, { method: 'PUT', body });
            toastAction('Transaction #' + t.id + ' updated', 'success', 'Undo', () => undoChange(r.audit_id, onDone));
            onDone();
          } catch (err) {
            if (!err.auth) toast('Edit failed: ' + err.message, 'error');
          }
        };
        return [
          dateIn, isDiv ? el('span', { class: 'sym' }, t.symbol) : symIn, isDiv ? 'DIVIDEND' : typeSel,
          qtyIn, isDiv ? fmtUsd(t.amount) + ' cash' : pxIn, feesIn, noteIn,
          el('span', { class: 'tx-actions' },
            el('button', { class: 'btn btn-sm btn-primary', type: 'button', onclick: save }, 'Save'),
            el('button', { class: 'btn btn-sm', type: 'button', onclick: () => { editing = null; paint(); } }, 'Cancel')),
        ];
      }

      async function del(t) {
        const extra = t.tx_type === 'DIVIDEND' ? '\nIts dividend record is removed with it.' : '';
        if (!confirm('Delete transaction #' + t.id + '?\n' + txSummary(t) + extra + '\n\nYou can undo this afterwards.')) return;
        try {
          const r = await api('/portfolio/transactions/' + t.id, { method: 'DELETE' });
          toastAction('Transaction #' + t.id + ' deleted', 'success', 'Undo', () => undoChange(r.audit_id, onDone));
          onDone();
        } catch (err) {
          if (!err.auth) toast('Delete failed: ' + err.message, 'error');
        }
      }

      function paint() {
        wrap.innerHTML = '';
        wrap.appendChild(table(headers, txs.map((t) => (t.id === editing ? editRow(t) : viewRow(t)))));
        if (editing != null && (txs.find((t) => t.id === editing) || {}).tx_type === 'DIVIDEND') {
          wrap.appendChild(el('div', { class: 'co-note faint' },
            'A dividend allows date and note only; to change the amount, delete it and record it again.'));
        }
      }
      paint();
      return wrap;
    }

    /* Recent audited changes with Undo (each change can be undone once). */
    function auditList(audit, importBatches, onDone) {
      // imports show as one row each (from importBatches); their per-row
      // INSERT entries and the UNDO entries of an import undo are folded in
      const items = audit.filter((a) => !a.batch_id).concat((importBatches || []).map((b) => (
        { batch: b, changed_at: b.created_at })));
      items.sort((x, y) => String(y.changed_at).localeCompare(String(x.changed_at)));
      const box = el('details', { class: 'co-disclosure' }, el('summary', {}, 'Recent changes (' + items.length + ')'));
      const rows = items.map((a) => {
        if (a.batch) {
          const b = a.batch;
          return [
            String(b.created_at || '').replace('T', ' ').replace(/\+00:00$/, ' UTC'),
            'import ' + b.batch_id,
            'imported ' + b.rows_added + ' transaction' + (b.rows_added === 1 ? '' : 's') + ' (' + String(b.format || '').replace(/_/g, ' ') + ')',
            b.source || null,
            b.undone_at ? el('span', { class: 'dim' }, 'undone')
              : el('button', { class: 'btn btn-sm', type: 'button', onclick: () => undoImport(b.batch_id, onDone) }, 'Undo import'),
          ];
        }
        const row = a.after || a.before || {};
        const what = a.action === 'DELETE' ? 'deleted ' + txSummary(a.before)
          : a.action === 'UPDATE' ? 'edited → ' + txSummary(a.after)
            : 'undo → ' + (a.after ? txSummary(a.after) : '#' + a.tx_id);
        const canUndo = a.action !== 'UNDO' && a.undone_by == null;
        return [
          String(a.changed_at || '').replace('T', ' ').replace(/\+00:00$/, ' UTC'),
          '#' + a.tx_id + ' ' + (row.symbol || ''), what, a.source || null,
          canUndo ? el('button', { class: 'btn btn-sm', type: 'button', onclick: () => undoChange(a.audit_id, onDone) }, 'Undo')
            : (a.undone_by != null ? el('span', { class: 'dim' }, 'undone') : null),
        ];
      });
      box.appendChild(el('div', { class: 'co-disclosure-body' },
        table(['When', 'Transaction', 'Change', 'By', ''], rows)));
      return box;
    }

    /* Import: Preview (dry run) -> Confirm (one audited batch) -> Undo. */
    async function undoImport(batchId, onDone) {
      try {
        const r = await api('/portfolio/import/batches/' + encodeURIComponent(batchId) + '/undo', { method: 'POST' });
        toast('Import undone (' + r.removed + ' transaction' + (r.removed === 1 ? '' : 's') + ' removed)', 'success');
        onDone();
      } catch (err) {
        if (!err.auth) toast('Undo import failed: ' + err.message, 'error');
      }
    }

    function importPreviewTable(rows) {
      const stCls = { add: 'pos', skip: 'dim', error: 'neg' };
      const stLabel = { add: 'Add', skip: 'Skip', error: 'Error' };
      return table(
        [{ label: 'Line', num: true }, { label: 'Source' }, { label: 'Symbol' }, { label: 'Type' },
          { label: 'Qty', num: true }, { label: 'Price', num: true }, { label: 'Cash', num: true },
          { label: 'Date' }, { label: 'Status' }, { label: 'Reason' }],
        rows.map((r) => [
          r.line != null ? String(r.line) : null, r.source_action || null,
          r.symbol ? el('span', { class: 'sym' }, r.symbol) : null, r.tx_type || null,
          r.quantity != null ? fmtNum(r.quantity, 4).replace(/\.?0+$/, '') : null,
          r.price != null ? fmtUsd(r.price) : null, r.cash != null ? fmtUsd(r.cash) : null,
          r.date || null, el('span', { class: stCls[r.status] || '' }, stLabel[r.status] || r.status),
          r.reason || null,
        ]));
    }

    function importCard(onDone) {
      const fileIn = el('input', { type: 'file', accept: '.csv,text/csv', class: 'input', style: 'padding:6px' });
      const dateIn = el('input', { type: 'date', class: 'input', max: todayISO(), title: 'Date for the opening BUYs (Schwab Positions export only)' });
      const out = el('div');
      const form = () => {
        const fd = new FormData();
        fd.append('file', fileIn.files[0]);
        fd.append('opening_date', dateIn.value || '');
        return fd;
      };
      async function preview(btn) {
        const f = fileIn.files && fileIn.files[0];
        if (!f) { toast('Choose a CSV file first', 'warn'); return; }
        btn.disabled = true;
        out.innerHTML = '';
        out.appendChild(spinner('Reading file…'));
        try {
          const p = await api('/portfolio/import/preview', { method: 'POST', body: form() });
          out.innerHTML = '';
          if (p.needs_opening_date) {
            if (p.as_of && !dateIn.value) dateIn.value = p.as_of;
            out.appendChild(el('div', { class: 'warn-banner' },
              p.format_label + (p.as_of ? ' (as of ' + p.as_of + ')' : '') +
              ': choose the opening date for the opening BUYs, then Preview again.' +
              (p.as_of ? ' The export date is filled in.' : '')));
            dateIn.focus && dateIn.focus();
            return;
          }
          out.appendChild(el('div', { class: 'co-note' },
            el('b', {}, p.format_label), (p.as_of ? ' · as of ' + p.as_of : '') +
            ' · ' + p.added + ' to add · ' + p.skipped + ' skipped' + (p.errors ? ' · ' + p.errors + ' error' + (p.errors === 1 ? '' : 's') : '')));
          if (p.unmapped && p.unmapped.length) {
            out.appendChild(el('div', { class: 'warn-banner' },
              el('b', {}, 'Not imported (unmapped actions): '),
              p.unmapped.map((u) => u.action + ' ×' + u.count + ' (line' + (u.lines.length === 1 ? ' ' : 's ') + u.lines.join(', ') + ')').join('; ')));
          }
          out.appendChild(importPreviewTable(p.rows || []));
          const confirmBtn = el('button', { class: 'btn btn-primary', type: 'button', disabled: !p.added },
            p.added ? 'Confirm import (' + p.added + ')' : 'Nothing to import');
          confirmBtn.addEventListener('click', async () => {
            confirmBtn.disabled = true;
            try {
              const fd = form();
              fd.append('digest', p.digest);
              const r = await api('/portfolio/import', { method: 'POST', body: fd });
              out.innerHTML = '';
              fileIn.value = '';
              toastAction('Imported ' + r.added + ' transaction' + (r.added === 1 ? '' : 's'), 'success',
                'Undo import', () => undoImport(r.batch_id, onDone));
              onDone();
            } catch (err) {
              confirmBtn.disabled = false;
              if (!err.auth) toast('Import failed: ' + err.message, 'error');
            }
          });
          out.appendChild(el('div', { class: 'form-row', style: 'margin-top:10px' }, confirmBtn,
            el('button', { class: 'btn', type: 'button', onclick: () => { out.innerHTML = ''; } }, 'Cancel')));
        } catch (err) {
          out.innerHTML = '';
          if (!err.auth) out.appendChild(el('div', { class: 'error-banner' }, 'Preview failed: ' + err.message));
        } finally { btn.disabled = false; }
      }
      return el('div', { class: 'card' },
        el('div', { class: 'info-banner' },
          el('div', {}, el('b', {}, 'Accepted files'), ' (detected automatically; nothing is written until you confirm the preview):'),
          el('div', {}, 'StockLens CSV: date, symbol, tx_type, quantity, price, amount, fees, note, dist_type'),
          el('div', {}, 'Schwab Positions export: Symbol, Description, Qty (Quantity), Price, Cost Basis, Asset Type. One opening BUY per holding at cost basis, on the opening date you choose.'),
          el('div', {}, 'Schwab Transactions export: Date, Action, Symbol, Description, Quantity, Price, Fees & Comm, Amount')),
        el('div', { class: 'form-row' }, fileIn,
          el('label', { class: 'dim', style: 'display:flex;gap:6px;align-items:center' }, 'Opening date', dateIn),
          el('button', { class: 'btn', type: 'button', onclick: (e) => preview(e.currentTarget) }, 'Preview')),
        out);
    }

    await load();
  },
};

/* ============================================================================
   VIEW: Dividends
   ============================================================================ */

VIEWS.dividends = {
  title: 'Dividend Calendar',
  async render(c, _param) {
    const host = el('div');
    c.innerHTML = '';
    c.appendChild(host);

    async function load() {
      host.innerHTML = '';
      host.appendChild(spinner('Loading dividends…'));
      let d;
      try { d = await api('/dividends'); }
      catch (e) {
        host.innerHTML = '';
        if (e.auth) { host.appendChild(el('div', { class: 'loading-box dim' }, 'Sign in to load dividends.')); return; }
        host.appendChild(unavailable(e.message, load));
        return;
      }
      host.innerHTML = '';

      const t = d.totals || {};
      host.appendChild(el('div', { class: 'grid grid-3' },
        stat('Dividends total', fmtNum(t.dividends_total)),
        stat('ROC total', fmtNum(t.roc_total)),
        stat('As of', d.as_of_utc ? fmtUtc(d.as_of_utc) : '—')));

      /* distributions */
      const dist = Array.isArray(d.distributions) ? [...d.distributions] : [];
      dist.sort((a, b) => String(b.ex_date || '').localeCompare(String(a.ex_date || '')));
      host.appendChild(el('div', { class: 'section-title' }, 'Distributions (' + dist.length + ')'));
      if (!dist.length) host.appendChild(emptyTable('No distributions recorded'));
      else {
        const today = todayISO();
        host.appendChild(table(
          [{ label: 'Symbol' }, { label: 'Ex-date' }, { label: 'Status' }, { label: 'Amount/share', num: true },
           { label: 'Type' }, { label: 'Pay date' }, { label: 'Source' }],
          dist.map((x) => {
            const ex = String(x.ex_date || '');
            const upcoming = ex && ex >= today;
            return [
              el('span', { class: 'sym' }, x.symbol || '—'),
              ex ? fmtDate(ex) : '—',
              el('span', { class: 'badge ' + (upcoming ? 'badge-info' : 'badge-neutral') }, upcoming ? 'upcoming' : 'past'),
              fmtNum(x.amount_per_share, 4),
              x.dist_type != null ? String(x.dist_type) : '—',
              x.pay_date ? fmtDate(x.pay_date) : '—',
              x.source || '—',
            ];
          })));
      }

      /* projected income — clearly an estimate */
      const proj = d.projected_income || {};
      const syms = Object.keys(proj);
      host.appendChild(el('div', { class: 'section-title' }, 'Projected income (estimate — not a forecast)'));
      host.appendChild(el('div', { class: 'warn-banner' },
        'Projected income annualizes the most recent distribution. It is an estimate, not a forecast or advice.'));
      if (!syms.length) host.appendChild(emptyTable('No projected income — no positions with distributions'));
      else {
        host.appendChild(table(
          [{ label: 'Symbol' }, { label: 'Shares', num: true }, { label: 'Last div/share', num: true },
           { label: 'Projected annual income', num: true }, { label: 'Yield %', num: true }, { label: 'Price source', cls: 'col-price-source' }, { label: 'Basis', cls: 'col-basis' }],
          syms.map((sym) => {
            const x = proj[sym] || {};
            return [
              el('span', { class: 'sym' }, sym),
              fmtNum(x.shares, 2),
              fmtNum(x.last_div_per_share, 4),
              el('b', {}, fmtNum(x.projected_annual_income)),
              x.yield_pct == null ? '—' : fmtNum(x.yield_pct) + '%',
              priceOrigin((d.price_sources || {})[sym]),
              el('span', { class: 'faint', style: 'font-size:11px;white-space:normal' }, x.basis || 'estimate'),
            ];
          })));
        host.appendChild(priceOriginList(syms, d.price_sources));
      }
      if (d.as_of_utc) host.appendChild(sourceLabel({ as_of_utc: d.as_of_utc }));
    }

    await load();
  },
};

/* ============================================================================
   VIEW: Screener
   ============================================================================ */

const SCREEN_RULES = [
  { group: 'Numeric', items: [
    ['rsi_above', 'RSI above'], ['rsi_below', 'RSI below'],
    ['price_above', 'Price above'], ['price_below', 'Price below'],
    ['change_pct_above', 'Change % above'], ['change_pct_below', 'Change % below'],
    ['relvol_above', 'Rel. volume above'], ['relvol_below', 'Rel. volume below'],
  ]},
  { group: 'Boolean', items: [
    ['above_sma50', 'Above SMA 50'], ['below_sma50', 'Below SMA 50'],
    ['golden_cross', 'Golden cross'], ['death_cross', 'Death cross'],
  ]},
];
const BOOLEAN_RULES = new Set(['above_sma50', 'below_sma50', 'golden_cross', 'death_cross']);

VIEWS.screen = {
  title: 'Stock Screener',
  async render(c, _param) {
    let symbols = 'LUNR,SCHD';
    const rules = []; // {type, value}
    const chipsRow = el('div', { class: 'pill-row' });
    const results = el('div');
    c.innerHTML = '';

    const ruleSel = el('select', { class: 'input' },
      ...SCREEN_RULES.map((g) => el('optgroup', { label: g.group },
        ...g.items.map(([v, l]) => el('option', { value: v }, l)))));
    const valIn = el('input', { class: 'input', type: 'number', step: 'any', placeholder: 'value', style: 'width:110px' });
    const isBool = () => BOOLEAN_RULES.has(ruleSel.value);
    const syncVal = () => { valIn.disabled = isBool(); valIn.placeholder = isBool() ? 'n/a' : 'value'; };
    ruleSel.addEventListener('change', syncVal);
    syncVal();

    function renderChips() {
      chipsRow.innerHTML = '';
      if (!rules.length) chipsRow.appendChild(el('span', { class: 'dim', style: 'font-size:12.5px' }, 'No rules — all symbols will be listed with their values.'));
      rules.forEach((r, i) => {
        chipsRow.appendChild(el('span', { class: 'chip active' },
          r.type + (BOOLEAN_RULES.has(r.type) ? '' : ' ' + r.value),
          el('span', { class: 'chip-x', title: 'Remove', onclick: () => { rules.splice(i, 1); renderChips(); } }, '✕')));
      });
    }
    renderChips();

    const symIn = el('input', { class: 'input', type: 'text', value: symbols, placeholder: 'AAPL,MSFT,…', style: 'min-width:220px' });
    symIn.addEventListener('input', () => { symbols = symIn.value; });

    c.appendChild(el('div', { class: 'card' },
      el('div', { class: 'form-row' },
        el('div', { class: 'form-field' }, el('label', {}, 'Symbols (comma-sep)'), symIn)),
      el('div', { class: 'form-row' },
        el('div', { class: 'form-field' }, el('label', {}, 'Rule'), ruleSel),
        el('div', { class: 'form-field' }, el('label', {}, 'Value'), valIn),
        el('button', {
          class: 'btn', type: 'button',
          onclick: () => {
            const type = ruleSel.value;
            if (!BOOLEAN_RULES.has(type) && valIn.value === '') { toast('Enter a value for this rule', 'warn'); return; }
            rules.push({ type, value: BOOLEAN_RULES.has(type) ? true : Number(valIn.value) });
            valIn.value = '';
            renderChips();
          },
        }, '+ Add rule'),
        el('button', {
          class: 'btn btn-primary', type: 'button',
          onclick: run,
        }, 'Run screen'))));
    c.appendChild(chipsRow);
    c.appendChild(results);

    async function run() {
      const syms = symIn.value.split(',').map((s) => s.trim().toUpperCase()).filter(Boolean).join(',');
      if (!syms) { toast('Enter at least one symbol', 'warn'); return; }
      const ruleStr = rules.map((r) => r.type + ':' + (BOOLEAN_RULES.has(r.type) ? 'true' : r.value)).join(',');
      results.innerHTML = '';
      results.appendChild(spinner('Running screen…'));
      try {
        const r = await api('/screen?symbols=' + encodeURIComponent(syms) + (ruleStr ? '&rules=' + encodeURIComponent(ruleStr) : ''));
        results.innerHTML = '';
        renderResults(r);
      } catch (e) {
        results.innerHTML = '';
        if (e.auth) return;
        results.appendChild(unavailable(e.message, run));
      }
    }

    function renderResults(r) {
      if (Array.isArray(r.rules) && r.rules.length) {
        results.appendChild(el('div', { class: 'source-label' },
          el('span', { class: 'src-name' }, 'rules applied: '), r.rules.map((x) => String(x)).join(', ')));
      }
      const list = Array.isArray(r.results) ? r.results : [];
      if (!list.length) { results.appendChild(emptyTable('No results')); return; }
      results.appendChild(table(
        [{ label: 'Symbol' }, { label: 'Passed' }, { label: 'Values' }, { label: 'As of' }, { label: 'Error' }],
        list.map((x) => [
          el('span', { class: 'sym', style: 'cursor:pointer', onclick: () => { location.hash = '#/analyze/' + encodeURIComponent(x.symbol || ''); } }, x.symbol || '—'),
          el('span', { class: 'badge ' + (x.passed ? 'badge-realtime' : 'badge-neutral') }, x.passed ? 'PASS' : 'fail'),
          el('span', { class: 'mono', style: 'font-size:11.5px;white-space:normal' },
            x.values ? Object.entries(x.values).map(([k, v]) => k + '=' + (v == null ? '—' : (typeof v === 'number' ? fmtNum(v, 2) : String(v)))).join('  ') : '—'),
          x.as_of ? fmtUtc(x.as_of) : '—',
          x.error ? el('span', { class: 'neg' }, String(x.error)) : '—',
        ])));
    }
  },
};

/* ============================================================================
   VIEW: Options — v0.4 options intelligence dashboard (#/options/{symbol})

   Renders the /api/options/{symbol} options_package payload (frozen contract
   §3.9) as isolated panels (§5): header + expiry selector, combined chain
   table, PCR gauges, expected move, max pain, liquidity, unusual activity,
   IV skew + term structure, probability bands, payoff visualizer, IV history
   sparkline, expiration calendar strip, and the classification legend.

   Contract rules honored here:
   - Every panel carries its data-class label ("delayed · yahoo",
     "calculated · computed", "historical · local-snapshots") — the block's
     own data_class/classification/source fields win, else the contract
     defaults (§0.2). classification_legend text is surfaced as tooltips and
     in the legend panel.
   - Never fabricate: a missing/None block renders an explicit unavailable
     state carrying the backend reason (payload errors[]); null values render
     "n/a" — never 0, never estimates. Unusual activity empty → "none
     detected".
   - No client-side computation of financial values: the SPA only formats
     payload numbers and maps them to display geometry (chart coordinates,
     gauge widths). All analytics are computed server-side.
   - Charts are hand-rolled inline SVG (§5.10 "Plotly-free"). The vendored
     Plotly stays exclusive to the v0.2 chart view — untouched.
   - Read-only: analysis only; no order placement or execution anywhere.
   ============================================================================ */

/* The 8 standard payoff strategies frozen in contract §3.8 — used as the
   dropdown fallback when the payload's own payoffs list is absent. */
const OP_STRATEGIES = [
  'long_call', 'long_put', 'covered_call', 'bull_call_spread',
  'bear_put_spread', 'long_straddle', 'long_strangle', 'iron_condor',
];

/* Contract-documented data-class defaults (§0.2). A block's own fields
   always take precedence over these. */
const OP_CLASS_DEFAULTS = {
  package: 'delayed', chain: 'delayed', calendar: 'delayed',
  put_call: 'calculated', expected_move: 'calculated', max_pain: 'calculated',
  liquidity: 'calculated', unusual_activity: 'calculated', iv_skew: 'calculated',
  term_structure: 'calculated', probabilities: 'calculated',
  payoffs: 'calculated', iv_history: 'historical',
};
const OP_SOURCE_DEFAULTS = {
  live: 'yahoo', delayed: 'yahoo', calculated: 'computed', historical: 'local-snapshots',
};
const OP_CLASS_COLORS = {
  live: 'badge-realtime', measured: 'badge-realtime', delayed: 'badge-delayed',
  historical: 'badge-neutral', calculated: 'badge-info',
};

/* First non-null value among candidate keys (display-only pick). */
function opPick(obj, keys) {
  if (!taIsObj(obj)) return null;
  for (const k of keys) if (obj[k] != null && obj[k] !== '') return obj[k];
  return null;
}

/* Chain-table number cell — null/NaN renders 'n/a' (§5.2: never 0). */
function opNum(v, d) {
  if (v == null || v === '') return 'n/a';
  const n = Number(v);
  return isFinite(n) ? fmtNum(n, d == null ? 2 : d) : 'n/a';
}

/* Compact counter cell (volume/OI) — 'n/a' for null; a real 0 stays '0'. */
function opCompact(v) {
  if (v == null || v === '') return 'n/a';
  const n = Number(v);
  return isFinite(n) ? fmtCompact(n) : 'n/a';
}

/* Data-class badge: "delayed · yahoo" / "calculated · computed" with the
   classification_legend description as tooltip. Block fields win over the
   contract defaults; source fallback follows the class (§0.2). */
function opDataBadge(block, classKey, legend) {
  let dc = taIsObj(block) ? (block.data_class || block.classification) : null;
  if (!dc) dc = OP_CLASS_DEFAULTS[classKey] || null;
  if (!dc) return null;
  const src = (taIsObj(block) && block.source) || OP_SOURCE_DEFAULTS[dc] || null;
  const label = src ? dc + ' · ' + src : String(dc);
  const leg = taIsObj(legend) ? (legend[dc] || legend[String(dc)]) : null;
  return el('span', {
    class: 'badge ' + (OP_CLASS_COLORS[dc] || 'badge-neutral'),
    title: leg ? dc + ' — ' + leg : label,
  }, label);
}

/* First payload error entry matching a block name. Matches both shapes the
   engine may emit: "name: reason" strings and {block|prefix|key|name,
   message} objects. Names may be dotted ("analysis.max_pain"). */
function opErrFor(errors, names) {
  if (!Array.isArray(errors)) return null;
  for (const e of errors) {
    if (typeof e === 'string') {
      for (const n of names) if (e.startsWith(n + ':')) return e;
    } else if (taIsObj(e)) {
      const key = String(e.block || e.prefix || e.key || e.name || '');
      for (const n of names) {
        if (key === n || key.startsWith(n + '.')) {
          return String(e.message || e.error || e.detail || JSON.stringify(e));
        }
      }
    }
  }
  return null;
}

/* Unavailable state for a dropped/missing block, carrying the reason. */
function opBlockMissing(names, errors, fallback) {
  const ns = [].concat(names);
  const e = opErrFor(errors, ns);
  return unavailable(e || fallback || ('payload block "' + ns[0] + '" not present in the response'), null);
}

function opGradeBadge(grade) {
  const g = String(grade == null ? '' : grade).toLowerCase();
  if (!g) return el('span', { class: 'badge badge-neutral' }, '—');
  const cls = /excellent|good/.test(g) ? 'badge-bullish'
    : /poor|illiquid/.test(g) ? 'badge-bearish' : 'badge-delayed';
  return el('span', { class: 'badge ' + cls }, g);
}

function opFlagBadge(f) {
  const s = String(f == null ? '' : f);
  const cls = s === 'new_position' ? 'badge-purple'
    : s === 'high_vol_oi' ? 'badge-bearish' : 'badge-info';
  return el('span', { class: 'badge ' + cls, title: 'unusual-activity flag' }, s.replace(/_/g, ' '));
}

/* Strategy name → display label (bull_call_spread → "Bull call spread"). */
function opStrategyLabel(name) {
  const s = String(name == null ? '' : name).replace(/_/g, ' ').trim();
  return s ? s.charAt(0).toUpperCase() + s.slice(1) : '—';
}

/* Expiry list: prefer calendar.expirations (§3.6 objects with dte/cadence);
   fall back to the bare chain.expirations strings (fetch_chain shape). */
function opExpirations(p, chain) {
  const cal = taIsObj(p.calendar) ? p.calendar : null;
  if (cal && Array.isArray(cal.expirations) && cal.expirations.length) {
    return cal.expirations
      .filter((e) => taIsObj(e) && e.expiry)
      .map((e) => ({
        expiry: String(e.expiry),
        dte: e.dte != null && isFinite(Number(e.dte)) ? Number(e.dte) : null,
        cadence: e.cadence != null ? String(e.cadence) : null,
      }));
  }
  if (Array.isArray(chain.expirations)) {
    return chain.expirations
      .filter((e) => typeof e === 'string' && e)
      .map((e) => ({ expiry: e, dte: null, cadence: null }));
  }
  return [];
}

/* ---- hand-rolled inline SVG charts (§5.10: Plotly-free) ------------------ */

const OP_NS = 'http://www.w3.org/2000/svg';

function opSvg(tag, attrs) {
  const n = document.createElementNS(OP_NS, tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    n.setAttribute(k, v === true ? '' : String(v));
  }
  return n;
}

function opSvgText(x, y, str, attrs) {
  const t = opSvg('text', Object.assign({ x: x, y: y }, attrs || {}));
  t.appendChild(document.createTextNode(String(str)));
  return t;
}

/* Generic line/scatter chart. cfg:
     w,h,padL,padB      viewBox geometry (display mapping only)
     series: [{points:[[x,y],…], cls, dotCls, dots, tips:[str]}]
     markers: [{x,label,cls}]   vertical reference lines (breakeven, ATM…)
     xTicks: [{x,label,anchor}] override auto min/mid/max ticks
     yFmt,xFmt          label formatters (payload values, never computed)
     includeZero        extend y-range to 0 (payoff / pain charts)
     area, areaCls      fill between the line and the zero/base line
   All math here is coordinate mapping — no financial value is derived. */
function opChart(cfg) {
  const W = cfg.w || 640, H = cfg.h || 240;
  const padL = cfg.padL != null ? cfg.padL : 52, padR = 14, padT = 16, padB = cfg.padB != null ? cfg.padB : 28;
  const xs = [], ys = [];
  for (const s of cfg.series || []) {
    for (const pt of s.points || []) {
      if (pt && isFinite(Number(pt[0]))) xs.push(Number(pt[0]));
      if (pt && isFinite(Number(pt[1]))) ys.push(Number(pt[1]));
    }
  }
  if (!xs.length || !ys.length) return null;
  let xMin = Math.min.apply(null, xs), xMax = Math.max.apply(null, xs);
  let yMin = Math.min.apply(null, ys), yMax = Math.max.apply(null, ys);
  if (cfg.includeZero) { yMin = Math.min(yMin, 0); yMax = Math.max(yMax, 0); }
  if (xMin === xMax) { xMin -= 0.5; xMax += 0.5; }
  if (yMin === yMax) { yMin -= 0.5; yMax += 0.5; }
  const iw = W - padL - padR, ih = H - padT - padB;
  const px = (x) => padL + ((x - xMin) / (xMax - xMin)) * iw;
  const py = (y) => padT + ih - ((y - yMin) / (yMax - yMin)) * ih;
  const svg = opSvg('svg', {
    viewBox: '0 0 ' + W + ' ' + H, 'class': 'op-svg', preserveAspectRatio: 'xMidYMid meet',
    role: 'img', 'aria-label': cfg.aria || 'chart',
  });
  const yFmt = cfg.yFmt || ((v) => fmtNum(v, 2));
  for (const v of [yMin, (yMin + yMax) / 2, yMax]) {
    svg.appendChild(opSvg('line', { x1: padL, y1: py(v), x2: W - padR, y2: py(v), 'class': 'op-grid-line' }));
    svg.appendChild(opSvgText(padL - 6, py(v) + 3, yFmt(v), { 'text-anchor': 'end' }));
  }
  if (yMin < 0 && yMax > 0) {
    svg.appendChild(opSvg('line', { x1: padL, y1: py(0), x2: W - padR, y2: py(0), 'class': 'op-zero-line' }));
  }
  const xt = Array.isArray(cfg.xTicks) && cfg.xTicks.length
    ? cfg.xTicks
    : [{ x: xMin, anchor: 'start' }, { x: (xMin + xMax) / 2, anchor: 'middle' }, { x: xMax, anchor: 'end' }];
  for (const t of xt) {
    const lab = t.label != null ? t.label : (cfg.xFmt ? cfg.xFmt(t.x) : fmtNum(t.x, 2));
    svg.appendChild(opSvgText(px(t.x), H - padB + 15, lab, { 'text-anchor': t.anchor || 'middle' }));
  }
  for (const s of cfg.series || []) {
    const pts = (s.points || [])
      .filter((pt) => pt && isFinite(Number(pt[0])) && isFinite(Number(pt[1])))
      .map((pt) => [Number(pt[0]), Number(pt[1])]);
    if (!pts.length) continue;
    if (cfg.area && pts.length > 1) {
      const baseY = py(cfg.includeZero && yMin < 0 && yMax > 0 ? 0 : yMin);
      const poly = pts.map((pt) => px(pt[0]) + ',' + py(pt[1])).join(' ') +
        ' ' + px(pts[pts.length - 1][0]) + ',' + baseY + ' ' + px(pts[0][0]) + ',' + baseY;
      svg.appendChild(opSvg('polygon', { points: poly, 'class': cfg.areaCls || 'op-area' }));
    }
    if (pts.length > 1) {
      svg.appendChild(opSvg('polyline', {
        points: pts.map((pt) => px(pt[0]) + ',' + py(pt[1])).join(' '),
        'class': s.cls || 'op-line',
      }));
    }
    if (s.dots || s.tips) {
      pts.forEach((pt, i) => {
        const dot = opSvg('circle', { cx: px(pt[0]), cy: py(pt[1]), r: 2.6, 'class': s.dotCls || 'op-dot' });
        if (s.tips && s.tips[i]) {
          const ti = document.createElementNS(OP_NS, 'title');
          ti.appendChild(document.createTextNode(String(s.tips[i])));
          dot.appendChild(ti);
        }
        svg.appendChild(dot);
      });
    }
  }
  for (const m of cfg.markers || []) {
    if (m == null || m.x == null || !isFinite(Number(m.x))) continue;
    const mx = Number(m.x);
    if (mx < xMin || mx > xMax) continue;
    svg.appendChild(opSvg('line', { x1: px(mx), y1: padT, x2: px(mx), y2: H - padB, 'class': m.cls || 'op-marker' }));
    if (m.label) {
      const lx = Math.min(Math.max(px(mx), padL + 4), W - padR - 4);
      svg.appendChild(opSvgText(lx, padT + 9, m.label, { 'text-anchor': 'middle', 'class': 'op-marker-label' }));
    }
  }
  return svg;
}

/* Vertical bar chart (IV skew by moneyness bucket; reused for company
   distributions/sector weights). items: [{label, value, n}]
   value null → 'n/a' tick, no bar (§5: unavailable values are never drawn
   as 0). opts: {w, h, aria, barFmt, yFmt} — formats default to the v0.4
   options-view conventions. */
function opBarsSvg(items, opts) {
  const vals = items
    .map((it) => (it.value != null && isFinite(Number(it.value)) ? Number(it.value) : null))
    .filter((v) => v != null);
  if (!vals.length) return null;
  const W = (opts && opts.w) || 560;
  const barFmt = (opts && opts.barFmt) || ((v) => fmtNum(v, 4));
  const yFmt = (opts && opts.yFmt) || ((v) => fmtNum(v, 3));
  const padL = 52, padR = 12, padT = 20;
  /* x labels that do not fit their slot (~6.2px per char at the chart's
     font size) are rotated -40° and the bottom padding grows to fit them. */
  const slot = (W - padL - padR) / Math.max(1, items.length);
  const longest = Math.max(0, ...items.map((it) => String(it.label == null ? '' : it.label).length));
  const rotate = longest * 6.2 > slot - 4;
  const padB = rotate ? Math.min(110, 30 + longest * 4.2) : 44;
  const H = ((opts && opts.h) || 230) + (padB - 44);
  /* Bars always start at zero: the axis spans 0 and every value. */
  let vMin = Math.min(0, ...vals), vMax = Math.max(0, ...vals);
  if (vMin === vMax) vMax = 1;
  const iw = W - padL - padR, ih = H - padT - padB;
  const py = (v) => padT + ih - ((v - vMin) / (vMax - vMin)) * ih;
  const svg = opSvg('svg', {
    viewBox: '0 0 ' + W + ' ' + H, 'class': 'op-svg', preserveAspectRatio: 'xMidYMid meet',
    role: 'img', 'aria-label': (opts && opts.aria) || 'implied volatility by moneyness bucket',
  });
  for (const v of [vMin, (vMin + vMax) / 2, vMax]) {
    svg.appendChild(opSvg('line', { x1: padL, y1: py(v), x2: W - padR, y2: py(v), 'class': 'op-grid-line' }));
    svg.appendChild(opSvgText(padL - 6, py(v) + 3, yFmt(v), { 'text-anchor': 'end' }));
  }
  const bw = Math.min(64, slot * 0.58);
  const y0 = (v) => Math.min(py(v), py(0));
  items.forEach((it, i) => {
    const cx = padL + slot * (i + 0.5);
    const v = it.value != null && isFinite(Number(it.value)) ? Number(it.value) : null;
    if (v != null) {
      svg.appendChild(opSvg('rect', {
        x: cx - bw / 2, y: y0(v), width: bw, height: Math.max(1, Math.abs(py(0) - py(v))), rx: 2, 'class': 'op-bar',
      }));
      svg.appendChild(opSvgText(cx, v >= 0 ? py(v) - 5 : py(v) + 12, barFmt(v), { 'text-anchor': 'middle', 'class': 'op-bar-label' }));
    } else {
      svg.appendChild(opSvgText(cx, padT + ih - 6, 'n/a', { 'text-anchor': 'middle', 'class': 'op-bar-na' }));
    }
    const lx = H - padB + 15;
    svg.appendChild(opSvgText(cx, lx, it.label, rotate
      ? { 'text-anchor': 'end', 'class': 'op-bar-x', transform: 'rotate(-40 ' + cx + ' ' + lx + ')' }
      : { 'text-anchor': 'middle', 'class': 'op-bar-x' }));
    if (it.n != null) svg.appendChild(opSvgText(cx, H - padB + 28, 'n=' + it.n, { 'text-anchor': 'middle' }));
  });
  return svg;
}

/* ---- panels (contract §5, rendered in order by renderOptionsPackage) ----- */

/* §5.1 header — symbol, spot, data-class badge, expiry selector (calendar
   with DTE labels), as-of stamps, payload errors/notes. */
function opRenderHeader(host, p, ctx) {
  const chain = taIsObj(p.chain) ? p.chain : {};
  const an = taIsObj(p.analysis) ? p.analysis : {};
  const em = taIsObj(an.expected_move) ? an.expected_move : {};
  const spot = p.spot != null ? p.spot : chain.spot;
  const selExpiry = p.selected_expiry != null ? p.selected_expiry : chain.selected_expiry;
  const exps = opExpirations(p, chain);
  const selEntry = exps.find((e) => e.expiry === selExpiry) || null;
  const dte = selEntry && selEntry.dte != null ? selEntry.dte : em.days_to_expiry;

  const badges = el('div', { class: 'pill-row' });
  badges.appendChild(opDataBadge(p, 'package', p.classification_legend) ||
    el('span', { class: 'badge badge-delayed' }, 'delayed · yahoo'));
  if (selExpiry) {
    badges.appendChild(el('span', { class: 'badge badge-neutral' },
      'expiry ' + selExpiry + (dte != null && isFinite(Number(dte)) ? ' · ' + fmtInt(dte) + 'd' : '')));
  }
  if (p.quote_as_of_utc) {
    badges.appendChild(el('span', { class: 'badge badge-neutral' }, 'quote as of ' + fmtUtc(p.quote_as_of_utc)));
  }

  const errList = Array.isArray(p.errors) && p.errors.length
    ? el('div', { class: 'error-banner' },
        el('b', {}, 'Engine errors (' + p.errors.length + ') — affected panels are marked unavailable below:'),
        el('ul', { class: 'ta-err-list' },
          ...p.errors.map((e) => el('li', {}, typeof e === 'string' ? e : JSON.stringify(e)))))
    : null;
  const noteList = Array.isArray(p.notes) && p.notes.length
    ? el('div', { class: 'info-banner' },
        el('b', {}, 'Notes:'),
        el('ul', { class: 'ta-err-list' },
          ...p.notes.map((n) => el('li', {}, typeof n === 'string' ? n : JSON.stringify(n)))))
    : null;

  const expSel = exps.length
    ? selectEl(exps.map((e) => ({
        value: e.expiry,
        label: e.expiry + (e.dte != null ? ' · ' + e.dte + 'd' : '') + (e.cadence ? ' · ' + e.cadence : ''),
      })), selExpiry || exps[0].expiry, {
        onchange: (ev) => { ctx.state.expiry = ev.target.value; ctx.reload(); },
      })
    : null;

  host.appendChild(el('div', { class: 'card' },
    el('div', { class: 'flex-between' },
      el('h2', { class: 'ta-head-h2 mb-0' }, (p.symbol || ctx.state.symbol || '?') + ' — options intelligence'),
      badges),
    el('div', { class: 'grid grid-4', style: 'margin-top:10px' },
      stat('Spot', spot != null && isFinite(Number(spot)) ? fmtNum(spot) : null,
        spot != null && isFinite(Number(spot)) ? null : 'quote unavailable'),
      stat('Selected expiry', selExpiry || '—',
        dte != null && isFinite(Number(dte)) ? fmtInt(dte) + ' days to expiry' : null),
      stat('Risk-free rate', chain.risk_free_rate != null && isFinite(Number(chain.risk_free_rate)) ? fmtNum(chain.risk_free_rate, 3) : null,
        chain.rf_source ? 'source: ' + chain.rf_source : null),
      stat('Package generated', p.generated_at_utc ? fmtUtc(p.generated_at_utc) : '—')),
    expSel ? el('div', { class: 'form-field', style: 'margin-top:10px;max-width:360px' },
      el('label', {}, 'Expiry — calendar · DTE · cadence'), expSel) : null,
    sourceLabel({ source: chain.source, fetched_at_utc: chain.fetched_at_utc, fallback: p.fallback || chain.fallback }),
    p.note ? el('div', { class: 'warn-banner' }, 'Degraded: ' + String(p.note)) : null,
    errList, noteList));
}

/* §5.2 chain — combined call|put table, sortable by strike, ATM highlight,
   greeks labeled calculated, n/a for nulls (never 0). */
function opRenderChain(host, p, ctx) {
  host.appendChild(el('div', { class: 'section-title' }, 'Chain — selected expiry'));
  const chain = taIsObj(p.chain) ? p.chain : null;
  if (!chain) {
    host.appendChild(opBlockMissing(['chain'], p.errors, 'chain block not present in the payload'));
    return;
  }
  const an = taIsObj(p.analysis) ? p.analysis : {};
  const em = taIsObj(an.expected_move) ? an.expected_move : {};
  let atm = opPick(em, ['atm_strike']);
  if (atm == null) atm = opPick(chain, ['atm_strike']);
  atm = atm != null && isFinite(Number(atm)) ? Number(atm) : null;
  const contracts = (Array.isArray(chain.contracts) ? chain.contracts : []).filter(taIsObj);
  const legend = p.classification_legend;

  const card = el('div', { class: 'card' });
  card.appendChild(el('div', { class: 'ta-panel-head' },
    el('h3', {}, 'Contracts · expiry ' + (chain.selected_expiry || p.selected_expiry || '—') + ' · ' + fmtInt(contracts.length) + ' rows'),
    opDataBadge(Object.assign({ data_class: p.data_class }, chain), 'chain', legend),
    el('span', {
      class: 'badge badge-info',
      title: 'Δ Γ Θ V and P(ITM) are calculated by the engine (Black-Scholes, European assumption) from provider IV — not provider-supplied data',
    }, 'greeks: calculated')));
  if (Array.isArray(chain.errors) && chain.errors.length) {
    card.appendChild(el('div', { class: 'error-banner' },
      el('b', {}, 'Chain errors: '), chain.errors.map((x) => String(x)).join(' · ')));
  }
  card.appendChild(el('div', { class: 'op-chain-legend' },
    'C = call · P = put · bid/ask/mid/IV/volume/OI are ' + (p.data_class || 'delayed') + ' · ' + (chain.source || 'yahoo') + ' quotes (open interest updates once daily after settlement — intraday OI is stale by design). ' +
    'Δ Γ Θ V: calculated (European Black-Scholes from provider IV). n/a = unavailable — never a fabricated 0. ' +
    'The Strike header toggles sort; the ATM row (engine-selected, nearest spot) is highlighted.'));
  const body = el('div');
  card.appendChild(body);
  host.appendChild(card);

  function sideCells(c) {
    if (!c) return Array.from({ length: 11 }, () => el('td', { class: 'num faint' }, 'n/a'));
    const ivBad = c.iv_valid === false;
    return [
      el('td', { class: 'num' }, opNum(c.bid)),
      el('td', { class: 'num' }, opNum(c.ask)),
      el('td', { class: 'num' }, opNum(c.mid)),
      el('td', { class: 'num' + (ivBad ? ' faint' : ''), title: ivBad ? 'provider IV outside validity range (0.01–5.0) — greeks not computed' : '' }, opNum(c.implied_volatility, 4)),
      el('td', { class: 'num' }, opNum(c.delta, 3)),
      el('td', { class: 'num' }, opNum(c.gamma, 4)),
      el('td', { class: 'num' }, opNum(c.theta, 4)),
      el('td', { class: 'num' }, opNum(c.vega, 4)),
      el('td', { class: 'num' }, c.prob_itm != null && isFinite(Number(c.prob_itm)) ? fmtProb(c.prob_itm) : 'n/a'),
      el('td', { class: 'num' }, opCompact(c.volume)),
      el('td', { class: 'num' }, opCompact(c.open_interest)),
    ];
  }

  function drawTable() {
    body.innerHTML = '';
    if (!contracts.length) {
      const e0 = opErrFor(chain.errors, ['chain']);
      body.appendChild(emptyTable('No contracts for this expiry' + (e0 ? ' — ' + e0 : '')));
      return;
    }
    /* group rows by strike; rows without a usable strike sort last */
    const byStrike = new Map();
    const loose = [];
    for (const c of contracts) {
      const k = c.strike != null && isFinite(Number(c.strike)) ? Number(c.strike) : null;
      if (k == null) { loose.push(c); continue; }
      if (!byStrike.has(k)) byStrike.set(k, { strike: k, call: null, put: null });
      const g = byStrike.get(k);
      const t = String(c.type || '').toLowerCase();
      if (t.includes('call') && !g.call) g.call = c;
      else if (t.includes('put') && !g.put) g.put = c;
    }
    const dir = ctx.state.chainSort < 0 ? -1 : 1;
    const rows = [...byStrike.values()]
      .sort((a, b) => (a.strike - b.strike) * dir)
      .map((g) => ({
        strike: fmtNum(g.strike),
        atm: atm != null && g.strike === atm,
        cells: sideCells(g.call),
        pcells: sideCells(g.put),
      }));
    for (const c of loose) {
      const t = String(c.type || '').toLowerCase();
      rows.push({
        strike: 'n/a', atm: false,
        cells: sideCells(t.includes('call') ? c : null),
        pcells: sideCells(t.includes('put') ? c : null),
      });
    }
    const headers = [
      'Strike',
      'C Bid', 'C Ask', 'C Mid', 'C IV', 'C Δ', 'C Γ', 'C Θ', 'C V', 'C P(ITM)', 'C Vol', 'C OI',
      'P Bid', 'P Ask', 'P Mid', 'P IV', 'P Δ', 'P Γ', 'P Θ', 'P V', 'P P(ITM)', 'P Vol', 'P OI',
    ];
    const thead = el('thead', {}, el('tr', {}, ...headers.map((lab, i) => {
      const th = el('th', {
        class: 'num' + (i === 0 ? ' op-th-sort' : ''),
        title: i === 0
          ? 'click to toggle strike sort (currently ' + (dir > 0 ? 'ascending' : 'descending') + ')'
          : (i <= 11 ? 'call side' : 'put side'),
      }, lab);
      if (i === 0) th.addEventListener('click', () => { ctx.state.chainSort = dir > 0 ? -1 : 1; drawTable(); });
      return th;
    })));
    const tbody = el('tbody', {}, ...rows.map((r) => el('tr',
      r.atm ? { class: 'op-chain-atm', title: 'ATM strike (nearest spot, engine-selected)' } : {},
      el('td', { class: 'num' + (r.atm ? ' op-atm-cell' : '') }, r.strike),
      ...r.cells, ...r.pcells)));
    body.appendChild(el('div', { class: 'table-wrap op-chain-wrap' },
      el('table', { class: 'data op-chain' }, thead, tbody)));
    if (atm == null) {
      body.appendChild(el('div', { class: 'op-chain-legend' },
        'ATM row not highlighted — the engine reported no ATM strike for this expiry.'));
    }
  }
  drawTable();
}

/* §5.3 PCR — volume + open-interest gauges. */
function opRenderPcr(host, p, ctx) {
  host.appendChild(el('div', { class: 'section-title' }, 'Put / call ratios'));
  const an = taIsObj(p.analysis) ? p.analysis : {};
  let pc = taIsObj(an.put_call) ? an.put_call : null;
  if (pc && taIsObj(pc.totals)) pc = pc.totals;          /* §3.9 nesting */
  if (!pc && taIsObj(an.totals)) pc = an.totals;          /* legacy v0.2 shape */
  if (!pc) {
    host.appendChild(opBlockMissing(['put_call', 'analysis.put_call', 'totals'], p.errors,
      'put/call block not present in the payload'));
    return;
  }
  const card = el('div', { class: 'card' });
  card.appendChild(el('div', { class: 'ta-panel-head' },
    el('h3', {}, 'Put/call ratio gauges'),
    opDataBadge(pc, 'put_call', p.classification_legend)));

  function gauge(label, pcr, callV, putV) {
    const wrap = el('div', {});
    wrap.appendChild(el('div', { class: 'flex-between' },
      el('b', {}, label),
      el('span', { class: 'mono', style: 'font-size:16px' },
        pcr != null && isFinite(Number(pcr)) ? fmtNum(pcr, 3) : 'n/a')));
    if (pcr != null && isFinite(Number(pcr))) {
      /* display geometry only: 0–2+ maps to a 0–100% bar width */
      const w = Math.max(0, Math.min(100, (Number(pcr) / 2) * 100));
      wrap.appendChild(el('div', { class: 'ta-gauge' },
        el('div', { class: 'ta-gauge-fill', style: 'width:' + w + '%' })));
      wrap.appendChild(el('div', { class: 'ta-gauge-zones' },
        el('span', {}, '0'), el('span', {}, '1.0 = equal'), el('span', {}, '2.0+')));
    } else {
      wrap.appendChild(el('div', { class: 'ta-note' },
        'n/a — engine returned None (typically a zero denominator); not fabricated.'));
    }
    wrap.appendChild(el('div', { class: 'faint', style: 'font-size:12px;margin-top:4px' },
      'call ' + opCompact(callV) + ' · put ' + opCompact(putV)));
    return wrap;
  }

  card.appendChild(el('div', { class: 'grid grid-2' },
    gauge('PCR — volume', pc.pcr_volume, pc.call_volume, pc.put_volume),
    gauge('PCR — open interest', pc.pcr_oi, pc.call_oi, pc.put_oi)));
  const nt = taNote(pc); if (nt) card.appendChild(nt);
  const ws = Array.isArray(pc.warnings) ? pc.warnings : [];
  if (ws.length) card.appendChild(el('div', { class: 'ta-note faint' }, '• ' + ws.join('  •  ')));
  host.appendChild(card);
}

/* §5.4 expected move — straddle + IV methods, ±range, DTE. */
function opRenderExpectedMove(host, p, ctx) {
  host.appendChild(el('div', { class: 'section-title' }, 'Expected move'));
  const an = taIsObj(p.analysis) ? p.analysis : {};
  const em = taIsObj(an.expected_move) ? an.expected_move : null;
  if (!em) {
    host.appendChild(opBlockMissing(['expected_move', 'analysis.expected_move'], p.errors,
      'expected_move block not present in the payload'));
    return;
  }
  const spot = p.spot != null ? p.spot : (taIsObj(p.chain) ? p.chain.spot : null);
  /* §3.9: the block may add the IV-method move and its spot∓move range on
     top of the straddle-method fields; key names are picked defensively. */
  const ivMove = opPick(em, ['iv_move', 'move_iv', 'iv_expected_move', 'expected_move_iv', 'move']);
  const ivPct = opPick(em, ['iv_pct', 'iv_move_pct', 'pct_of_spot_iv']);
  const rng = taIsObj(em.range) ? em.range : em;
  const low = opPick(rng, ['low', 'range_low', 'iv_low', 'lower', 'range_lower']);
  const high = opPick(rng, ['high', 'range_high', 'iv_high', 'upper', 'range_upper']);
  const atmIv = opPick(em, ['atm_iv', 'iv_atm']);

  const card = el('div', { class: 'card' });
  card.appendChild(el('div', { class: 'ta-panel-head' },
    el('h3', {}, 'Market-implied move over the option life'),
    opDataBadge(em, 'expected_move', p.classification_legend)));
  card.appendChild(el('div', { class: 'grid grid-4' },
    stat('ATM strike', em.atm_strike != null && isFinite(Number(em.atm_strike)) ? fmtNum(em.atm_strike) : null),
    stat('Straddle method — ATM straddle mid',
      em.atm_straddle_mid != null && isFinite(Number(em.atm_straddle_mid)) ? fmtNum(em.atm_straddle_mid) : null,
      em.pct_of_spot != null && isFinite(Number(em.pct_of_spot)) ? fmtProb(em.pct_of_spot) + ' of spot' : null),
    stat('IV method — 1σ move',
      ivMove != null && isFinite(Number(ivMove)) ? fmtNum(ivMove) : null,
      ivPct != null && isFinite(Number(ivPct)) ? fmtProb(ivPct) + ' of spot'
        : (atmIv != null && isFinite(Number(atmIv)) ? 'ATM IV ' + fmtNum(atmIv, 4) : null)),
    stat('Days to expiry', em.days_to_expiry != null && isFinite(Number(em.days_to_expiry)) ? fmtInt(em.days_to_expiry) : null)));
  if (low != null || high != null) {
    card.appendChild(el('div', { class: 'op-em-range' },
      el('b', {}, '± range: '),
      el('span', { class: 'mono' }, low != null && isFinite(Number(low)) ? fmtNum(low) : 'n/a'),
      el('span', { class: 'dim' }, '  —  '),
      el('span', { class: 'mono' }, high != null && isFinite(Number(high)) ? fmtNum(high) : 'n/a'),
      spot != null && isFinite(Number(spot)) ? el('span', { class: 'faint' }, ' · spot ' + fmtNum(spot)) : null));
  }
  const methods = Array.isArray(em.methods) ? em.methods.filter(taIsObj) : [];
  if (methods.length) {
    card.appendChild(el('div', { class: 'op-sub-title' }, 'Methods'));
    card.appendChild(table(
      ['Method', { label: 'Move (±)', num: true }, { label: '% of spot', num: true },
        { label: 'Range low', num: true }, { label: 'Range high', num: true }, 'Note'],
      methods.map((m) => [
        String(opPick(m, ['method', 'name', 'label']) || '—'),
        opNum(opPick(m, ['move', 'value', 'amount'])),
        opPick(m, ['pct_of_spot', 'pct']) != null && isFinite(Number(opPick(m, ['pct_of_spot', 'pct'])))
          ? fmtProb(opPick(m, ['pct_of_spot', 'pct'])) : 'n/a',
        opNum(opPick(m, ['low', 'range_low', 'lower'])),
        opNum(opPick(m, ['high', 'range_high', 'upper'])),
        typeof m.note === 'string' ? m.note : '',
      ])));
  }
  const nt = taNote(em); if (nt) card.appendChild(nt);
  host.appendChild(card);
}

/* §5.5 max pain — strike + pain curve chart. */
function opRenderMaxPain(host, p, ctx) {
  host.appendChild(el('div', { class: 'section-title' }, 'Max pain'));
  const an = taIsObj(p.analysis) ? p.analysis : {};
  const mp = taIsObj(an.max_pain) ? an.max_pain : null;
  if (!mp) {
    host.appendChild(opBlockMissing(['max_pain', 'analysis.max_pain'], p.errors,
      'max_pain block not present in the payload'));
    return;
  }
  const strike = opPick(mp, ['strike', 'max_pain_strike', 'pain_strike']);
  const totalPain = opPick(mp, ['total_pain', 'pain_at_strike']);
  const card = el('div', { class: 'card' });
  card.appendChild(el('div', { class: 'ta-panel-head' },
    el('h3', {}, 'Strike that minimizes total option-holder pain at expiry'),
    opDataBadge(mp, 'max_pain', p.classification_legend)));
  card.appendChild(el('div', { class: 'grid grid-2' },
    stat('Max-pain strike', strike != null && isFinite(Number(strike)) ? fmtNum(strike) : null,
      strike == null ? 'no usable open-interest data — engine returned None' : null),
    stat('Total pain at that strike', totalPain != null && isFinite(Number(totalPain)) ? fmtCompact(totalPain) : null)));
  const curve = (Array.isArray(mp.pain_curve) ? mp.pain_curve : (Array.isArray(mp.curve) ? mp.curve : []))
    .filter(taIsObj);
  const pts = curve
    .map((c) => [Number(opPick(c, ['strike', 'x'])), Number(opPick(c, ['pain', 'y']))])
    .filter((pt) => isFinite(pt[0]) && isFinite(pt[1]));
  if (pts.length >= 2) {
    const markers = [];
    if (strike != null && isFinite(Number(strike))) {
      markers.push({ x: Number(strike), label: 'max pain ' + fmtNum(Number(strike)) });
    }
    const svg = opChart({
      w: 640, h: 220, includeZero: true, area: true, areaCls: 'op-area-pain',
      series: [{ points: pts, cls: 'op-line' }],
      markers: markers,
      yFmt: (v) => fmtCompact(v), xFmt: (v) => fmtNum(v, 1),
      aria: 'option pain by strike',
    });
    if (svg) card.appendChild(el('div', { class: 'op-chart-wrap' }, svg));
    else card.appendChild(el('div', { class: 'faint' }, 'Pain curve present but not plottable (non-numeric values).'));
  } else {
    card.appendChild(el('div', { class: 'faint' },
      'Pain curve unavailable' + (mp.note ? '' : ' — needs at least two strikes with open interest.')));
  }
  const nt = taNote(mp); if (nt) card.appendChild(nt);
  host.appendChild(card);
}

/* §5.6 liquidity — score gauge + components. */
function opRenderLiquidity(host, p, ctx) {
  host.appendChild(el('div', { class: 'section-title' }, 'Liquidity'));
  const an = taIsObj(p.analysis) ? p.analysis : {};
  const lq = taIsObj(an.liquidity) ? an.liquidity : null;
  if (!lq) {
    host.appendChild(opBlockMissing(['liquidity', 'analysis.liquidity'], p.errors,
      'liquidity block not present in the payload'));
    return;
  }
  const score = opPick(lq, ['score', 'liquidity_score', 'composite']);
  const grade = opPick(lq, ['grade', 'rating']);
  const card = el('div', { class: 'card' });
  card.appendChild(el('div', { class: 'ta-panel-head' },
    el('h3', {}, 'Chain liquidity composite (0–100)'),
    opDataBadge(lq, 'liquidity', p.classification_legend),
    grade != null ? opGradeBadge(grade) : null));
  if (score == null || !isFinite(Number(score))) {
    card.appendChild(el('div', { class: 'faint' }, 'Score not computed' + (lq.note ? ' — ' + lq.note : '') + '.'));
  } else {
    const n = Math.max(0, Math.min(100, Number(score))); /* display geometry only */
    const g = String(grade || '').toLowerCase();
    const cls = /excellent|good/.test(g) ? 'pos' : /poor|illiquid/.test(g) ? 'neg' : '';
    card.appendChild(el('div', { class: 'ta-score-row' },
      el('div', { class: 'ta-score-num ' + cls }, fmtNum(score, 1)),
      el('div', { class: 'dim' }, '/ 100' + (grade ? ' · ' + grade : ''))));
    card.appendChild(el('div', { class: 'ta-gauge' },
      el('div', { class: 'ta-gauge-fill ' + cls, style: 'width:' + n + '%' })));
    card.appendChild(el('div', { class: 'ta-gauge-zones' },
      el('span', {}, '0 · illiquid'), el('span', {}, '50'), el('span', {}, '100 · excellent')));
  }
  const comps = taIsObj(lq.components) ? lq.components : null;
  if (comps && Object.keys(comps).length) {
    const rows = Object.entries(comps).map(([k, v]) => {
      const name = String(k).replace(/_/g, ' ');
      if (v == null) return [name, '—', '—', 'unavailable'];
      if (typeof v === 'number' || (typeof v === 'string' && v.trim() !== '' && isFinite(Number(v)))) {
        return [name, '—', fmtNum(v, 1), ''];
      }
      if (taIsObj(v)) {
        const val = opPick(v, ['score', 'value', 'points', 'component_score']);
        const wt = v.weight != null && isFinite(Number(v.weight)) ? fmtNum(v.weight, 0) : '—';
        const note = typeof v.note === 'string' ? v.note
          : v.weight_used === false ? 'inputs unavailable — weight redistributed' : '';
        return [name, wt, val != null && isFinite(Number(val)) ? fmtNum(val, 1) : '—', note];
      }
      return [name, '—', String(v), ''];
    });
    card.appendChild(el('div', { class: 'op-sub-title' }, 'Components'));
    card.appendChild(table(
      ['Component', { label: 'Weight', num: true }, { label: 'Value', num: true }, 'Note'], rows));
  }
  const nt = taNote(lq); if (nt) card.appendChild(nt);
  host.appendChild(card);
}

/* §5.7 unusual activity — flag badges; empty → explicit "none detected". */
function opRenderUoa(host, p, ctx) {
  host.appendChild(el('div', { class: 'section-title' }, 'Unusual activity (ratio-based)'));
  const an = taIsObj(p.analysis) ? p.analysis : {};
  const uoa = taIsObj(an.unusual_activity) ? an.unusual_activity : null;
  if (!uoa) {
    host.appendChild(opBlockMissing(['unusual_activity', 'analysis.unusual_activity'], p.errors,
      'unusual_activity block not present in the payload'));
    return;
  }
  const card = el('div', { class: 'card' });
  card.appendChild(el('div', { class: 'ta-panel-head' },
    el('h3', {}, 'Volume-vs-OI / volume-vs-median events'),
    opDataBadge(uoa, 'unusual_activity', p.classification_legend)));
  const th = [];
  for (const [k, lab] of [['vol_oi_min', 'vol/OI ≥'], ['vol_zscore_min', 'vol/median ≥'], ['min_volume', 'min volume']]) {
    if (uoa[k] != null && isFinite(Number(uoa[k]))) {
      th.push(el('span', { class: 'badge badge-neutral' }, lab + ' ' + fmtNum(uoa[k], 2)));
    }
  }
  if (th.length) card.appendChild(el('div', { class: 'pill-row' }, ...th));
  const events = (Array.isArray(uoa.events) ? uoa.events
    : (Array.isArray(uoa.rows) ? uoa.rows : (Array.isArray(uoa.hits) ? uoa.hits : null)));
  if (events == null) {
    card.appendChild(el('div', { class: 'faint' }, 'Event list not present in the payload.'));
  } else if (!events.filter(taIsObj).length) {
    card.appendChild(el('div', { class: 'op-none-detected' },
      '✓ None detected — no events reported for the selected expiry.'));
  } else {
    card.appendChild(table(
      ['Contract', 'Type', { label: 'Strike', num: true }, 'Expiry', { label: 'Volume', num: true },
        { label: 'OI', num: true }, { label: 'Vol/OI', num: true }, { label: 'vs median', num: true },
        'Flags', 'As of'],
      events.filter(taIsObj).map((e) => [
        el('span', { class: 'mono', style: 'font-size:11.5px' },
          e.contract_symbol != null ? String(e.contract_symbol) : '—'),
        e.type != null ? String(e.type) : '—',
        e.strike != null && isFinite(Number(e.strike)) ? fmtNum(e.strike) : '—',
        e.expiry != null ? String(e.expiry) : '—',
        opCompact(e.volume),
        opCompact(e.open_interest),
        e.vol_oi_ratio != null && isFinite(Number(e.vol_oi_ratio)) ? fmtNum(e.vol_oi_ratio, 2) : '—',
        e.vs_median != null && isFinite(Number(e.vs_median)) ? fmtNum(e.vs_median, 2) + '×' : '—',
        el('span', { class: 'pill-row', style: 'margin:0' },
          ...(Array.isArray(e.flags) && e.flags.length
            ? e.flags.map(opFlagBadge)
            : [el('span', { class: 'faint' }, '—')])),
        e.ts_utc != null ? fmtUtc(e.ts_utc) : '—',
      ])));
  }
  const nt = taNote(uoa); if (nt) card.appendChild(nt);
  host.appendChild(card);
}

/* §5.8a IV skew — bars by moneyness bucket + bucket table. */
function opRenderIvSkew(host, p, ctx) {
  host.appendChild(el('div', { class: 'section-title' }, 'IV skew & term structure'));
  const an = taIsObj(p.analysis) ? p.analysis : {};
  const sk = taIsObj(an.iv_skew) ? an.iv_skew : null;
  const card = el('div', { class: 'card' });
  card.appendChild(el('div', { class: 'ta-panel-head' },
    el('h3', {}, 'IV by moneyness bucket'),
    opDataBadge(sk, 'iv_skew', p.classification_legend),
    sk && sk.slope != null && isFinite(Number(sk.slope))
      ? el('span', {
          class: 'badge badge-info',
          title: 'engine-reported skew slope (OTM put IV − OTM call IV, volatility points)',
        }, 'slope ' + fmtNum(sk.slope, 4))
      : null));
  /* buckets: object keyed by bucket name, or array of {bucket|name|label,…} */
  let items = [];
  if (sk) {
    const b = sk.buckets != null ? sk.buckets : sk;
    if (Array.isArray(b)) {
      items = b.filter(taIsObj).map((v) => ({
        label: String(opPick(v, ['bucket', 'name', 'label', 'moneyness']) != null
          ? opPick(v, ['bucket', 'name', 'label', 'moneyness']) : '—'),
        value: opPick(v, ['iv', 'mean_iv', 'avg_iv', 'value', 'mean']),
        n: opPick(v, ['n', 'count']),
      }));
    } else if (taIsObj(b)) {
      items = Object.entries(b).map(([k, v]) => ({
        label: String(k),
        value: taIsObj(v)
          ? opPick(v, ['iv', 'mean_iv', 'avg_iv', 'value', 'mean'])
          : (v != null && isFinite(Number(v)) ? Number(v) : null),
        n: taIsObj(v) ? opPick(v, ['n', 'count']) : null,
      }));
    }
  }
  const numeric = items.filter((it) => it.value != null && isFinite(Number(it.value)));
  if (!numeric.length) {
    card.appendChild(opBlockMissing(['iv_skew', 'analysis.iv_skew'], p.errors,
      sk ? 'no bucket IVs available (insufficient valid IV data)'
         : 'iv_skew block not present in the payload'));
    host.appendChild(card);
    return;
  }
  const svg = opBarsSvg(items);
  if (svg) card.appendChild(el('div', { class: 'op-chart-wrap' }, svg));
  card.appendChild(el('details', { class: 'collapse' },
    el('summary', {}, 'Bucket table (mean valid IV, contract count)'),
    table(
      ['Bucket', { label: 'Mean IV', num: true }, { label: 'n', num: true }],
      items.map((it) => [
        it.label,
        it.value != null && isFinite(Number(it.value)) ? fmtNum(it.value, 4) : 'n/a',
        it.n != null ? fmtInt(it.n) : 'n/a',
      ]))));
  const nt = taNote(sk); if (nt) card.appendChild(nt);
  host.appendChild(card);
}

/* §5.8b term structure — ATM IV vs DTE line + contango/backwardation flag.
   Shares the §5.8 section title with the skew panel. */
function opRenderTermStructure(host, p, ctx) {
  const an = taIsObj(p.analysis) ? p.analysis : {};
  const ts = taIsObj(an.term_structure) ? an.term_structure : null;
  const card = el('div', { class: 'card' });
  card.appendChild(el('div', { class: 'ta-panel-head' },
    el('h3', {}, 'Term structure — ATM IV vs days to expiry'),
    opDataBadge(ts, 'term_structure', p.classification_legend)));
  /* points: term_structure.points, else the legacy expiry_analysis rows
     ({expiry, dte, atm_iv}) which carry the same information. */
  let pts = ts && Array.isArray(ts.points) ? ts.points.filter(taIsObj) : null;
  if (!pts && Array.isArray(an.expiry_analysis)) pts = an.expiry_analysis.filter(taIsObj);
  pts = pts || [];
  const series = pts
    .map((pt) => [Number(pt.dte), Number(pt.atm_iv)])
    .filter((pt) => isFinite(pt[0]) && isFinite(pt[1]));
  const tips = pts.map((pt) =>
    (pt.expiry != null ? String(pt.expiry) : '?') +
    (pt.dte != null ? ' · ' + pt.dte + 'd' : '') +
    (pt.atm_iv != null && isFinite(Number(pt.atm_iv)) ? ' · ATM IV ' + fmtNum(pt.atm_iv, 4) : ' · ATM IV n/a'));
  if (series.length) {
    const svg = opChart({
      w: 640, h: 220,
      series: [{ points: series, cls: 'op-line-2', dotCls: 'op-dot-2', dots: true, tips: tips }],
      yFmt: (v) => fmtNum(v, 3), xFmt: (v) => fmtInt(v) + 'd',
      aria: 'ATM implied volatility versus days to expiry',
    });
    if (svg) card.appendChild(el('div', { class: 'op-chart-wrap' }, svg));
  }
  /* contango / backwardation flag — the contract names this key
     "contango|backwardation"; accept the common variants too. */
  let flagText = null;
  if (ts) {
    if (ts['contango|backwardation'] != null) {
      const v = ts['contango|backwardation'];
      flagText = typeof v === 'boolean' ? (v ? 'contango' : 'backwardation') : String(v).toLowerCase();
    } else if (ts.contango != null) {
      flagText = typeof ts.contango === 'boolean'
        ? (ts.contango ? 'contango' : 'not contango') : String(ts.contango).toLowerCase();
    } else if (ts.backwardation != null) {
      flagText = typeof ts.backwardation === 'boolean'
        ? (ts.backwardation ? 'backwardation' : 'not backwardation') : String(ts.backwardation).toLowerCase();
    } else if (ts.structure != null) {
      flagText = String(ts.structure).toLowerCase();
    }
  }
  if (flagText) {
    const backward = /backward|invert|downward/.test(flagText);
    const contango = !backward && /contango|upward/.test(flagText);
    card.appendChild(el('div', { class: 'pill-row' },
      el('span', { class: 'badge badge-neutral' },
        backward ? 'backwardation — inverted slope'
          : contango ? 'contango — upward slope' : flagText)));
  } else if (!series.length) {
    card.appendChild(el('div', { class: 'faint' },
      'No term-structure points' + (ts ? '' : ' — block not present') +
      (ts && ts.note ? ' — ' + ts.note : '') + '.'));
  }
  if (series.length) {
    card.appendChild(el('details', { class: 'collapse' },
      el('summary', {}, 'Points (expiry · DTE · ATM IV)'),
      table(
        ['Expiry', { label: 'DTE', num: true }, { label: 'ATM IV', num: true }],
        pts.map((pt) => [
          pt.expiry != null ? String(pt.expiry) : '—',
          pt.dte != null && isFinite(Number(pt.dte)) ? fmtInt(pt.dte) : 'n/a',
          pt.atm_iv != null && isFinite(Number(pt.atm_iv)) ? fmtNum(pt.atm_iv, 4) : 'n/a',
        ]))));
  }
  const nt = taNote(ts); if (nt) card.appendChild(nt);
  host.appendChild(card);
}

/* §5.9 probability bands — ±1σ/±2σ with assumptions footnote. */
function opRenderProbabilities(host, p, ctx) {
  host.appendChild(el('div', { class: 'section-title' }, 'Probability bands'));
  const an = taIsObj(p.analysis) ? p.analysis : {};
  const pr = taIsObj(an.probabilities) ? an.probabilities : null;
  if (!pr) {
    host.appendChild(opBlockMissing(['probabilities', 'analysis.probabilities'], p.errors,
      'probabilities block not present in the payload'));
    return;
  }
  const card = el('div', { class: 'card' });
  card.appendChild(el('div', { class: 'ta-panel-head' },
    el('h3', {}, 'Price bands at expiry'),
    opDataBadge(pr, 'probabilities', p.classification_legend)));
  const bandStat = (lab, b) => stat(lab,
    b && b.low != null && b.high != null && isFinite(Number(b.low)) && isFinite(Number(b.high))
      ? fmtNum(b.low) + ' – ' + fmtNum(b.high)
      : null,
    b && b.low != null && b.high != null ? null : 'needs a valid ATM IV');
  const s1 = taIsObj(pr.sigma_1) ? pr.sigma_1 : null;
  const s2 = taIsObj(pr.sigma_2) ? pr.sigma_2 : null;
  if (s1 || s2) {
    card.appendChild(el('div', { class: 'grid grid-2' },
      bandStat('±1σ band', s1), bandStat('±2σ band', s2)));
  }
  const bands = Array.isArray(pr.bands) ? pr.bands.filter(taIsObj) : [];
  if (bands.length) {
    card.appendChild(el('div', { class: 'op-sub-title' }, 'Bands'));
    card.appendChild(table(
      ['Band', { label: 'Low', num: true }, { label: 'High', num: true }, { label: 'Prob', num: true }],
      bands.map((b) => [
        String(opPick(b, ['label', 'sigma', 'name', 'band']) || '—'),
        opNum(opPick(b, ['low', 'lower'])),
        opNum(opPick(b, ['high', 'upper'])),
        opPick(b, ['prob', 'probability']) != null && isFinite(Number(opPick(b, ['prob', 'probability'])))
          ? fmtProb(opPick(b, ['prob', 'probability'])) : 'n/a',
      ])));
  }
  if (pr.method) card.appendChild(el('div', { class: 'faint', style: 'font-size:12px' }, 'Method: ' + String(pr.method)));
  /* legacy v0.2 ATM above/below fields, when present */
  if (pr.prob_above_atm_strike != null || pr.prob_below_atm_strike != null) {
    card.appendChild(el('div', { class: 'pill-row' },
      pr.prob_above_atm_strike != null
        ? el('span', { class: 'badge badge-bullish' }, 'P(above ATM) ' + fmtProb(pr.prob_above_atm_strike)) : null,
      pr.prob_below_atm_strike != null
        ? el('span', { class: 'badge badge-bearish' }, 'P(below ATM) ' + fmtProb(pr.prob_below_atm_strike)) : null));
  }
  const perStrike = opPick(pr, ['by_strike', 'strikes', 'per_strike', 'rows']);
  if (Array.isArray(perStrike) && perStrike.length) {
    card.appendChild(el('details', { class: 'collapse' },
      el('summary', {}, 'Per-strike ITM probabilities (' + perStrike.length + ')'),
      table(
        [{ label: 'Strike', num: true }, 'Type', { label: 'P(ITM)', num: true }],
        perStrike.filter(taIsObj).map((r) => [
          r.strike != null && isFinite(Number(r.strike)) ? fmtNum(r.strike) : '—',
          r.type != null ? String(r.type) : '—',
          r.prob_itm != null && isFinite(Number(r.prob_itm)) ? fmtProb(r.prob_itm) : 'n/a',
        ]))));
  }
  if (typeof pr.assumptions === 'string' && pr.assumptions) {
    card.appendChild(el('div', { class: 'disclaimer' }, 'Assumptions: ' + pr.assumptions));
  }
  const nt = taNote(pr); if (nt) card.appendChild(nt);
  host.appendChild(card);
}

/* §5.10 payoff visualizer — strategy dropdown (8 standard strategies),
   Plotly-free inline SVG payoff line with breakevens marked,
   premium_missing warning. Data comes from GET /api/options/{symbol}/payoff;
   nothing is computed client-side. Analysis only — no execution. */
function opRenderPayoffs(host, p, ctx) {
  host.appendChild(el('div', { class: 'section-title' }, 'Payoff visualizer'));
  const legend = p.classification_legend;
  /* payload-supplied strategy definitions (§3.8): array, {standard:[…]} or
     {strategy_name: def} map — all accepted defensively. */
  let entries = [];
  if (Array.isArray(p.payoffs)) entries = p.payoffs.filter(taIsObj);
  else if (taIsObj(p.payoffs)) {
    const inner = opPick(p.payoffs, ['standard', 'strategies', 'items']);
    if (Array.isArray(inner)) entries = inner.filter(taIsObj);
    else {
      entries = Object.entries(p.payoffs)
        .filter(([k]) => k !== 'note' && k !== 'errors')
        .map(([k, v]) => (taIsObj(v) ? Object.assign({ strategy: k }, v) : { strategy: k, note: String(v) }));
    }
  }
  let opts = entries.map((e) => {
    const name = String(opPick(e, ['strategy', 'name', 'id']) || '');
    const lab = opPick(e, ['label', 'title']);
    return { value: name, label: lab != null ? String(lab) : opStrategyLabel(name) };
  }).filter((o) => o.value);
  if (!opts.length) opts = OP_STRATEGIES.map((s) => ({ value: s, label: opStrategyLabel(s) }));
  const current = opts.some((o) => o.value === ctx.state.strategy) ? ctx.state.strategy : opts[0].value;

  const card = el('div', { class: 'card' });
  card.appendChild(el('div', { class: 'ta-panel-head' },
    el('h3', {}, 'Strategy payoff at expiry — analysis only, no execution'),
    opDataBadge(null, 'payoffs', legend)));
  const sel = selectEl(opts, current, {
    onchange: (ev) => { ctx.state.strategy = ev.target.value; fill(); },
  });
  card.appendChild(el('div', { class: 'form-field', style: 'max-width:360px' },
    el('label', {}, 'Strategy (8 standard)'), sel));
  const body = el('div', { style: 'margin-top:10px' });
  card.appendChild(body);
  host.appendChild(card);

  if (entries.length) {
    card.appendChild(el('details', { class: 'collapse' },
      el('summary', {}, 'Standard payoff definitions in this payload (' + entries.length + ')'),
      table(
        ['Strategy', 'Legs', 'Note'],
        entries.map((e) => {
          const name = opPick(e, ['strategy', 'name', 'id']);
          const legs = Array.isArray(e.legs) ? e.legs.filter(taIsObj).map((l) => {
            const side = l.side != null ? String(l.side) : '?';
            const type = l.type != null ? String(l.type) : '?';
            const qty = l.qty != null ? String(l.qty) : '?';
            const strike = l.strike != null && isFinite(Number(l.strike)) ? ' @ ' + fmtNum(l.strike) : '';
            const prem = l.premium != null && isFinite(Number(l.premium))
              ? ' · prem ' + fmtNum(l.premium)
              : (l.type !== 'stock' ? ' · prem n/a' : '');
            return side + ' ' + qty + '× ' + type + strike + prem;
          }).join(', ') : '—';
          return [
            name != null ? opStrategyLabel(name) : '—',
            legs,
            typeof e.note === 'string' ? e.note : '',
          ];
        }))));
  } else {
    card.appendChild(el('div', { class: 'ta-note faint' },
      'Payload carried no payoffs list (payoffs block None/absent) — dropdown falls back to the 8 standard strategy names from the contract.'));
  }

  async function fill() {
    const st = ctx.state.strategy || current;
    if (!st) { body.innerHTML = ''; return; }
    const req = (ctx._payoffReq = (ctx._payoffReq || 0) + 1);
    body.innerHTML = '';
    body.appendChild(spinner('Loading payoff for ' + opStrategyLabel(st) + '…'));
    const qs = ['strategy=' + encodeURIComponent(st)];
    const exp = ctx.state.expiry || p.selected_expiry || (taIsObj(p.chain) ? p.chain.selected_expiry : null);
    if (exp) qs.push('expiry=' + encodeURIComponent(exp));
    let r;
    try {
      r = await api('/options/' + encodeURIComponent(p.symbol || ctx.state.symbol) + '/payoff?' + qs.join('&'));
    } catch (e) {
      if (ctx._payoffReq !== req) return; /* superseded by a newer selection */
      body.innerHTML = '';
      if (e && e.auth) return;
      body.appendChild(unavailable(e && e.message ? e.message : String(e), fill));
      return;
    }
    if (ctx._payoffReq !== req) return; /* superseded by a newer selection */
    body.innerHTML = '';
    const po = taIsObj(r.payoff) ? r.payoff : null;
    if (!po) {
      body.appendChild(unavailable('payoff block not present in the response', fill));
      return;
    }
    if (r.source) {
      body.appendChild(sourceLabel({ source: r.source + ' (' + (r.data_class || 'delayed') + ')', fetched_at_utc: r.chain_as_of_utc, fallback: r.fallback }));
    }
    if (po.premium_missing) {
      body.appendChild(el('div', { class: 'warn-banner' },
        el('b', {}, 'premium_missing — '),
        'the engine could not use a market premium for one or more legs; the line reflects intrinsic value only (flagged by the engine).'));
    }
    body.appendChild(el('div', { class: 'grid grid-4', style: 'margin-bottom:10px' },
      stat('Net premium',
        po.net_premium != null && isFinite(Number(po.net_premium)) ? fmtSigned(po.net_premium) : null),
      stat('Max profit',
        po.max_profit != null && isFinite(Number(po.max_profit)) ? fmtNum(po.max_profit) : null,
        po.max_profit == null ? 'None from engine — see note' : null),
      stat('Max loss',
        po.max_loss != null && isFinite(Number(po.max_loss)) ? fmtNum(po.max_loss) : null,
        po.max_loss == null ? 'None from engine — see note' : null),
      stat('Breakevens',
        Array.isArray(po.breakevens) && po.breakevens.length
          ? po.breakevens.filter((b) => b != null && isFinite(Number(b))).map((b) => fmtNum(b)).join(', ') || '—'
          : '—')));
    const pts = Array.isArray(po.points) ? po.points.filter(taIsObj) : [];
    const series = pts
      .map((pt) => [Number(pt.spot), Number(pt.pnl)])
      .filter((pt) => isFinite(pt[0]) && isFinite(pt[1]));
    if (series.length >= 2) {
      const markers = (Array.isArray(po.breakevens) ? po.breakevens : [])
        .filter((b) => b != null && isFinite(Number(b)))
        .map((b) => ({ x: Number(b), label: 'BE ' + fmtNum(Number(b)) }));
      const svg = opChart({
        w: 680, h: 260, includeZero: true, area: true, areaCls: 'op-area-payoff',
        series: [{ points: series, cls: 'op-line' }],
        markers: markers,
        yFmt: (v) => fmtCompact(v), xFmt: (v) => fmtNum(v, 1),
        aria: 'strategy payoff line versus spot at expiry',
      });
      if (svg) body.appendChild(el('div', { class: 'op-chart-wrap' }, svg));
      else body.appendChild(el('div', { class: 'faint' }, 'Payoff points present but not plottable (non-numeric values).'));
    } else {
      body.appendChild(el('div', { class: 'faint' },
        'Payoff line not plottable — the response carried fewer than two numeric points.'));
    }
    if (typeof po.note === 'string' && po.note) {
      body.appendChild(el('div', { class: 'ta-note faint' }, po.note));
    }
    body.appendChild(sourceLabel({ source: 'computed', fetched_at_utc: r.generated_at_utc }));
  }
  fill();
}

/* §5.11 IV history — sparkline of ATM IV snapshots; empty → note. */
function opRenderIvHistory(host, p, ctx) {
  host.appendChild(el('div', { class: 'section-title' }, 'IV history'));
  const h = taIsObj(p.iv_history) ? p.iv_history : null;
  const card = el('div', { class: 'card' });
  card.appendChild(el('div', { class: 'ta-panel-head' },
    el('h3', {}, 'ATM implied volatility snapshots'),
    opDataBadge(h, 'iv_history', p.classification_legend)));
  const snaps = h && Array.isArray(h.snapshots) ? h.snapshots.filter(taIsObj) : null;
  if (!snaps) {
    card.appendChild(opBlockMissing(['iv_history'], p.errors, 'iv_history block not present in the payload'));
    host.appendChild(card);
    return;
  }
  if (!snaps.length) {
    card.appendChild(el('div', { class: 'faint' },
      'No snapshots collected yet' + (h.note ? ' — ' + h.note : '') +
      '. The sparkline appears once the daily IV snapshot job has run.'));
    host.appendChild(card);
    return;
  }
  if (h.count != null) card.appendChild(el('div', { class: 'ta-note faint' }, 'Snapshots: ' + fmtInt(h.count) + ' logged' +
    (h.other_source ? '; ' + fmtInt(h.other_source) + ' from another source not shown' : '') + '.'));
  const callPts = [], putPts = [], callTips = [], putTips = [];
  snaps.forEach((s, i) => {
    const tip = (s.ts_utc != null ? fmtUtc(s.ts_utc) : 'snapshot ' + (i + 1)) +
      (s.expiry != null ? ' · ' + s.expiry : '') +
      (s.atm_strike != null && isFinite(Number(s.atm_strike)) ? ' · ATM ' + fmtNum(s.atm_strike) : '');
    if (s.atm_iv_call != null && isFinite(Number(s.atm_iv_call))) {
      callPts.push([i, Number(s.atm_iv_call)]);
      callTips.push(tip + ' · call IV ' + fmtNum(s.atm_iv_call, 4));
    }
    if (s.atm_iv_put != null && isFinite(Number(s.atm_iv_put))) {
      putPts.push([i, Number(s.atm_iv_put)]);
      putTips.push(tip + ' · put IV ' + fmtNum(s.atm_iv_put, 4));
    }
  });
  const series = [];
  if (callPts.length) series.push({ points: callPts, cls: 'op-line', dotCls: 'op-dot', tips: callPts.length > 1 ? undefined : callTips, dots: callPts.length <= 1 || undefined });
  if (putPts.length) series.push({ points: putPts, cls: 'op-line-3', dotCls: 'op-dot-3', tips: putPts.length <= 1 ? putTips : undefined, dots: putPts.length <= 1 || undefined });
  /* x positions are snapshot indices (display geometry); labels are the
     first/last snapshot dates from the payload. */
  const xTicks = [{
    x: 0, label: snaps[0].ts_utc != null ? fmtDate(snaps[0].ts_utc) : '#1', anchor: 'start',
  }];
  if (snaps.length > 1) {
    const last = snaps[snaps.length - 1];
    xTicks.push({ x: snaps.length - 1, label: last.ts_utc != null ? fmtDate(last.ts_utc) : '#' + snaps.length, anchor: 'end' });
  }
  const svg = opChart({ w: 640, h: 200, series, xTicks, yFmt: (v) => fmtNum(v, 3), aria: 'ATM implied volatility history' });
  if (svg) card.appendChild(el('div', { class: 'op-chart-wrap' }, svg));
  if (callPts.length && putPts.length) {
    card.appendChild(el('div', { class: 'op-chart-legend' },
      el('span', {}, el('i', { class: 'op-swatch op-swatch-call' }), ' call IV'),
      el('span', {}, el('i', { class: 'op-swatch op-swatch-put' }), ' put IV')));
  }
  const nt = taNote(h); if (nt) card.appendChild(nt);
  host.appendChild(card);
}

/* §5.12 expiration calendar — clickable strip; selecting reloads the view. */
function opRenderCalendar(host, p, ctx) {
  host.appendChild(el('div', { class: 'section-title' }, 'Expiration calendar'));
  const chain = taIsObj(p.chain) ? p.chain : {};
  const cal = taIsObj(p.calendar) ? p.calendar : null;
  const exps = opExpirations(p, chain);
  const card = el('div', { class: 'card' });
  card.appendChild(el('div', { class: 'ta-panel-head' },
    el('h3', {}, 'Listed expirations — click to load'),
    opDataBadge(cal || chain, 'calendar', p.classification_legend)));
  if (!exps.length) {
    card.appendChild(opBlockMissing(['calendar'], p.errors,
      cal || Array.isArray(chain.expirations)
        ? 'no usable expirations in the payload'
        : 'calendar block not present in the payload'));
    host.appendChild(card);
    return;
  }
  const selExpiry = p.selected_expiry != null ? p.selected_expiry : chain.selected_expiry;
  const strip = el('div', { class: 'op-exp-strip' });
  for (const e of exps) {
    const active = e.expiry === selExpiry;
    strip.appendChild(el('button', {
      type: 'button',
      class: 'op-exp-chip' + (active ? ' active' : ''),
      title: e.expiry +
        (e.dte != null ? ' · ' + e.dte + ' days to expiry' : '') +
        (e.cadence ? ' · ' + e.cadence : '') +
        (active ? ' — currently selected' : ' — click to load this expiry'),
      onclick: () => { if (!active) { ctx.state.expiry = e.expiry; ctx.reload(); } },
    },
      el('b', {}, e.expiry),
      e.dte != null ? el('span', { class: 'op-exp-dte' }, fmtInt(e.dte) + 'd') : null,
      e.cadence ? el('span', { class: 'badge ' + (String(e.cadence).toLowerCase() === 'monthly' ? 'badge-info' : 'badge-neutral') }, String(e.cadence)) : null));
  }
  card.appendChild(strip);
  const nearest = cal ? opPick(cal, ['nearest', 'nearest_expiry']) : null;
  if (nearest != null) {
    card.appendChild(el('div', { class: 'ta-note faint' }, 'Nearest expiry: ' + String(nearest)));
  }
  const nt = taNote(cal); if (nt) card.appendChild(nt);
  host.appendChild(card);
}

/* Classification legend + engine assumptions (contract §3.9
   classification_legend / assumptions) — the "every panel classified"
   reference block. */
function opRenderLegend(host, p, ctx) {
  host.appendChild(el('div', { class: 'section-title' }, 'Legend & assumptions'));
  const card = el('div', { class: 'card' });
  card.appendChild(el('div', { class: 'ta-panel-head' },
    el('h3', {}, 'Data classifications & engine assumptions')));
  const legend = taIsObj(p.classification_legend) ? p.classification_legend : null;
  if (legend && Object.keys(legend).length) {
    card.appendChild(el('div', { class: 'op-sub-title' }, 'classification_legend'));
    card.appendChild(table(
      ['Class', 'Meaning'],
      Object.entries(legend).map(([k, v]) => [
        el('span', { class: 'badge ' + (OP_CLASS_COLORS[k] || 'badge-neutral') }, String(k)),
        typeof v === 'string' ? v : JSON.stringify(v),
      ])));
  } else {
    card.appendChild(el('div', { class: 'faint' }, 'classification_legend not present in the payload.'));
  }
  const asm = taIsObj(p.assumptions) ? p.assumptions : null;
  if (asm && Object.keys(asm).length) {
    card.appendChild(el('div', { class: 'op-sub-title' }, 'assumptions (engine)'));
    card.appendChild(el('details', { class: 'collapse', open: true },
      el('summary', {}, Object.keys(asm).length + ' assumption entries — click to collapse'),
      el('table', { class: 'kv-table' },
        el('tbody', {}, ...Object.entries(asm).map(([k, v]) =>
          el('tr', {},
            el('td', {}, String(k).replace(/_/g, ' ')),
            el('td', { style: 'white-space:normal' }, typeof v === 'string' ? v : JSON.stringify(v))))))));
  }
  host.appendChild(card);
}

/* Panel-by-panel renderer with per-panel isolation (mirrors the v0.3 TA
   package renderer): one failing panel never blanks the dashboard. */
function renderOptionsPackage(host, p, ctx) {
  const panels = [
    opRenderHeader, opRenderChain, opRenderPcr, opRenderExpectedMove,
    opRenderMaxPain, opRenderLiquidity, opRenderUoa, opRenderIvSkew,
    opRenderTermStructure, opRenderProbabilities, opRenderPayoffs,
    opRenderIvHistory, opRenderCalendar, opRenderLegend,
  ];
  for (const fn of panels) {
    try {
      fn(host, p, ctx);
    } catch (e) {
      host.appendChild(el('div', { class: 'card' },
        el('div', { class: 'ta-panel-head' },
          el('h3', {}, (fn.name || 'panel') + ' — render failed')),
        unavailable(String(e && e.message ? e.message : e), null)));
    }
  }
}

/* v0.4: the view object is a thin loader — all rendering lives in the
   opRender* panel functions + renderOptionsPackage() above, so each panel
   degrades independently and the payload shape stays the single source of
   truth. Route name 'options' is unchanged (NAV entry keeps working). */
VIEWS.options = {
  title: 'Options Intelligence',
  async render(c, param) {
    const state = {
      symbol: (param || getStoredSym() || '').toUpperCase(),
      expiry: null,        /* null → engine default (nearest expiry) */
      chainSort: 1,        /* 1 = strike ascending, -1 = descending */
      strategy: null,      /* payoff visualizer selection, kept across reloads */
    };
    const results = el('div');
    c.innerHTML = '';
    c.appendChild(symbolBar(state.symbol, (s) => {
      state.symbol = s; state.expiry = null; state.chainSort = 1; state.strategy = null;
      load();
    }));
    c.appendChild(results);
    const ctx = { state, reload: () => load() };

    async function load() {
      if (!state.symbol) {
        results.innerHTML = '';
        results.appendChild(el('div', { class: 'loading-box dim' }, 'Enter a symbol to load its options package.'));
        return;
      }
      results.innerHTML = '';
      results.appendChild(spinner('Loading options package for ' + state.symbol + '…'));
      const qs = ['payoffs=true'];
      if (state.expiry) qs.push('expiry=' + encodeURIComponent(state.expiry));
      let p;
      try {
        p = await api('/options/' + encodeURIComponent(state.symbol) + '?' + qs.join('&'));
      } catch (e) {
        results.innerHTML = '';
        if (e && e.auth) return; /* login overlay already up */
        results.appendChild(unavailable(e && e.message ? e.message : String(e), load));
        return;
      }
      results.innerHTML = '';
      if (!p || typeof p !== 'object' || Array.isArray(p)) {
        results.appendChild(unavailable('Unexpected /api/options response — expected a JSON object.', load));
        return;
      }
      renderOptionsPackage(results, p, ctx);
    }
    await load();
  },
};

/* ============================================================================
   VIEW: Fundamentals
   ============================================================================ */

VIEWS.fundamentals = {
  title: 'Fundamentals',
  async render(c, param) {
    const state = { symbol: (param || getStoredSym() || '').toUpperCase(), quarterly: true };
    const results = el('div');
    c.innerHTML = '';

    const qCheck = el('input', { type: 'checkbox' });
    qCheck.checked = true;
    qCheck.addEventListener('change', () => { state.quarterly = qCheck.checked; });
    const bar = symbolBar(state.symbol, (s) => { state.symbol = s; load(); },
      [el('label', { class: 'inline-check', style: 'padding-bottom:8px' }, qCheck, 'Quarterly')]);
    c.appendChild(bar);
    c.appendChild(results);

    async function load() {
      results.innerHTML = '';
      results.appendChild(spinner('Loading fundamentals for ' + state.symbol + '…'));
      let d;
      try { d = await api('/fundamentals/' + encodeURIComponent(state.symbol) + (state.quarterly ? '?quarterly=1' : '')); }
      catch (e) {
        results.innerHTML = '';
        if (e.auth) return;
        results.appendChild(unavailable(e.message, load));
        return;
      }
      results.innerHTML = '';

      if (Array.isArray(d.errors) && d.errors.length) {
        results.appendChild(el('div', { class: 'error-banner' },
          el('b', {}, 'Errors: '), d.errors.map((x) => String(x)).join(' · ')));
      }

      results.appendChild(el('div', { class: 'card' },
        el('h2', { class: 'mb-0' }, (d.symbol || state.symbol) + ' — fundamentals'),
        sourceLabel(d)));

      /* key metrics */
      const km = d.key_metrics;
      results.appendChild(el('div', { class: 'section-title' }, 'Key metrics'));
      if (km && typeof km === 'object' && Object.keys(km).length) {
        results.appendChild(el('div', { class: 'card' }, kvBlock(km)));
      } else {
        results.appendChild(el('div', { class: 'card dim' }, 'Key metrics unavailable'));
      }

      /* financial statements */
      const fin = d.financials;
      const statements = [
        ['income_stmt', 'Income statement'],
        ['balance_sheet', 'Balance sheet'],
        ['cash_flow', 'Cash flow'],
      ];
      if (!fin) {
        results.appendChild(el('div', { class: 'warn-banner' }, 'Financial statements unavailable for this symbol.'));
      } else {
        for (const [key, label] of statements) {
          results.appendChild(el('div', { class: 'section-title' }, label));
          results.appendChild(el('div', { class: 'card' }, statementBlock(fin[key], label)));
        }
      }
    }

    /* key/value or nested rendering for flat objects */
    function kvBlock(obj) {
      const rows = Object.entries(obj);
      const allScalar = rows.every(([, v]) => v == null || typeof v !== 'object');
      if (allScalar) {
        return el('table', { class: 'kv-table' }, ...rows.map(([k, v]) =>
          el('tr', {}, el('td', {}, k), el('td', {}, v == null || typeof v !== 'number' ? String(v ?? '—') : fmtNum(v, 2)))));
      }
      // nested: render each sub-object as its own kv table
      return el('div', {}, ...rows.map(([k, v]) => el('div', { style: 'margin-bottom:10px' },
        el('b', { class: 'dim' }, k),
        (v && typeof v === 'object') ? kvBlock(v) : el('div', {}, String(v ?? '—')))));
    }

    /* financial statements: shape-agnostic table renderer */
    function statementBlock(obj, label) {
      if (obj == null) return el('div', { class: 'dim' }, label + ' unavailable');
      if (Array.isArray(obj)) {
        if (!obj.length) return el('div', { class: 'dim' }, 'No rows returned');
        const cols = [...new Set(obj.flatMap((r) => Object.keys(r || {})))].slice(0, 14);
        return table(cols, obj.slice(0, 60).map((r) => cols.map((k) => {
          const v = r ? r[k] : null;
          return v == null || typeof v !== 'number' ? (v == null ? '—' : String(v)) : fmtNum(v, 2);
        })));
      }
      if (typeof obj === 'object') {
        const keys = Object.keys(obj);
        if (!keys.length) return el('div', { class: 'dim' }, 'No data returned');
        const first = obj[keys[0]];
        const isDictOfDicts = first && typeof first === 'object' && !Array.isArray(first);
        if (isDictOfDicts) {
          // periods as columns, fields as rows
          const periods = keys;
          const fields = [...new Set(periods.flatMap((p) => Object.keys(obj[p] || {})))].slice(0, 40);
          return table([{ label: 'Field' }, ...periods.map((p) => ({ label: String(p), num: true }))],
            fields.map((f) => [el('b', {}, f), ...periods.map((p) => {
              const v = (obj[p] || {})[f];
              return v == null ? '—' : (typeof v === 'number' ? fmtNum(v, 2) : String(v));
            })]));
        }
        return kvBlock(obj);
      }
      return el('div', { class: 'dim' }, String(obj));
    }

    await load();
  },
};

/* ============================================================================
   VIEW: SEC & News
   ============================================================================ */

VIEWS.sec = {
  title: 'SEC & News',
  async render(c, param) {
    const state = { symbol: (param || getStoredSym() || '').toUpperCase(), limit: 10 };
    const results = el('div');
    c.innerHTML = '';

    const limIn = el('input', { class: 'input', type: 'number', min: '1', max: '100', value: '10', style: 'width:90px' });
    limIn.addEventListener('change', () => { state.limit = Math.max(1, Number(limIn.value) || 10); });
    const bar = symbolBar(state.symbol, (s) => { state.symbol = s; load(); },
      [el('div', { class: 'form-field' }, el('label', {}, 'Max filings'), limIn)]);
    c.appendChild(bar);
    c.appendChild(results);

    async function load() {
      results.innerHTML = '';
      results.appendChild(spinner('Loading SEC filings & news for ' + state.symbol + '…'));
      let d;
      try { d = await api('/sec/' + encodeURIComponent(state.symbol) + '?limit=' + state.limit); }
      catch (e) {
        results.innerHTML = '';
        if (e.auth) return;
        results.appendChild(unavailable(e.message, load));
        return;
      }
      results.innerHTML = '';

      if (Array.isArray(d.errors) && d.errors.length) {
        results.appendChild(el('div', { class: 'error-banner' },
          el('b', {}, 'Errors: '), d.errors.map((x) => String(x)).join(' · ')));
      }

      /* filings */
      const filings = Array.isArray(d.filings) ? d.filings : [];
      results.appendChild(el('div', { class: 'section-title' }, 'Filings (' + filings.length + ')'));
      if (!filings.length) results.appendChild(emptyTable('No filings returned'));
      else {
        results.appendChild(table(
          [{ label: 'Form' }, { label: 'Date' }, { label: 'Title' }, { label: 'Accession' }, { label: 'Doc' }],
          filings.map((f) => {
            const doc = f.url;  // backend /api/sec payload emits 'url'
            let docCell = '—';
            if (doc) {
              docCell = (typeof doc === 'string' && /^https?:\/\//i.test(doc))
                ? el('a', { href: doc, target: '_blank', rel: 'noopener noreferrer' }, 'open ↗')
                : el('span', { class: 'mono', style: 'font-size:11px' }, String(doc));
            }
            return [
              el('span', { class: 'badge badge-info filing-form' }, f.form || '—'),
              f.date ? fmtDate(f.date) : '—',
              el('span', { style: 'white-space:normal' }, f.title || '—'),
              el('span', { class: 'mono', style: 'font-size:11px' }, f.accession || '—'),
              docCell,
            ];
          })));
      }

      /* news */
      const news = Array.isArray(d.news) ? d.news : [];
      results.appendChild(el('div', { class: 'section-title' }, 'News (' + news.length + ')'));
      if (!news.length) results.appendChild(emptyTable('No news returned'));
      else {
        results.appendChild(el('div', { class: 'card' }, ...news.map((n) => {
          const title = n.title || '(untitled)';
          const titleNode = (n.url && /^https?:\/\//i.test(String(n.url)))
            ? el('a', { href: n.url, target: '_blank', rel: 'noopener noreferrer' }, title)
            : title;
          return el('div', { class: 'news-item' },
            titleNode,
            el('div', { class: 'news-meta' },
              [n.datetime ? fmtUtc(n.datetime) : null, n.source ? String(n.source) : null].filter(Boolean).join(' · ') || '—'));
        })));
      }
    }

    await load();
  },
};

/* ============================================================================
   VIEW: Alerts
   ============================================================================ */

const ALERT_CONDITIONS = ['price_above', 'price_below', 'change_pct_above', 'change_pct_below', 'rsi_above', 'rsi_below', 'volume_above'];

VIEWS.alerts = {
  title: 'Alerts',
  async render(c, _param) {
    const host = el('div');
    c.innerHTML = '';
    c.appendChild(host);

    async function load() {
      host.innerHTML = '';
      host.appendChild(spinner('Loading alerts…'));
      let d;
      try { d = await api('/alerts'); }
      catch (e) {
        host.innerHTML = '';
        if (e.auth) { host.appendChild(el('div', { class: 'loading-box dim' }, 'Sign in to load alerts.')); return; }
        host.appendChild(unavailable(e.message, load));
        return;
      }
      host.innerHTML = '';

      const alerts = Array.isArray(d.alerts) ? d.alerts : [];
      host.appendChild(el('div', { class: 'section-title flex-between' }, 'Active & inactive alerts (' + alerts.length + ')',
        el('button', { class: 'btn btn-sm', onclick: checkNow }, '⚡ Check now')));
      const checkOut = el('div');
      host.appendChild(checkOut);

      if (!alerts.length) host.appendChild(emptyTable('No alerts configured — add one below.'));
      else {
        host.appendChild(table(
          [{ label: 'ID', num: true }, { label: 'Symbol' }, { label: 'Condition' }, { label: 'Threshold', num: true },
           { label: 'Active' }, { label: 'Note' }, { label: 'Created' }, { label: 'Last triggered' }, { label: '' }],
          alerts.map((a) => [
            a.id != null ? String(a.id) : '—',
            el('span', { class: 'sym' }, a.symbol || '—'),
            el('span', { class: 'badge badge-info' }, a.condition || '—'),
            fmtNum(a.threshold),
            el('span', { class: 'badge ' + (a.active ? 'badge-realtime' : 'badge-neutral') }, a.active ? 'active' : 'off'),
            el('span', { style: 'white-space:normal' }, a.note || '—'),
            a.created_at ? fmtUtc(a.created_at) : '—',
            a.last_triggered ? fmtUtc(a.last_triggered) : '—',
            el('button', {
              class: 'btn btn-sm btn-danger', type: 'button',
              onclick: async () => {
                if (!confirm('Delete alert #' + a.id + ' (' + (a.symbol || '?') + ' ' + (a.condition || '') + ')?')) return;
                try {
                  await api('/alerts/' + encodeURIComponent(a.id), { method: 'DELETE' });
                  toast('Alert deleted', 'success');
                  load();
                } catch (err) { if (!err.auth) toast('Delete failed: ' + err.message, 'error'); }
              },
            }, 'Delete'),
          ])));
      }

      /* add form */
      host.appendChild(el('div', { class: 'section-title' }, 'Add alert'));
      const symIn = el('input', { class: 'input', type: 'text', value: getStoredSym(), placeholder: 'SYMBOL', style: 'text-transform:uppercase;width:110px' });
      const condSel = selectEl(ALERT_CONDITIONS, 'price_above');
      const thrIn = el('input', { class: 'input', type: 'number', step: 'any', placeholder: 'Threshold', style: 'width:120px' });
      const noteIn = el('input', { class: 'input', type: 'text', placeholder: 'Note (opt)', style: 'min-width:140px' });
      const out = el('div');
      host.appendChild(el('div', { class: 'card' },
        el('form', {
          onsubmit: async (e) => {
            e.preventDefault();
            out.innerHTML = '';
            const sym = symIn.value.trim().toUpperCase();
            if (!sym) { toast('Symbol is required', 'warn'); return; }
            if (thrIn.value === '' || !isFinite(Number(thrIn.value))) { toast('Threshold must be a number', 'warn'); return; }
            const body = { symbol: sym, condition: condSel.value, threshold: Number(thrIn.value) };
            if (noteIn.value.trim()) body.note = noteIn.value.trim();
            try {
              await api('/alerts', { method: 'POST', body });
              toast('Alert created', 'success');
              thrIn.value = ''; noteIn.value = '';
              setStoredSym(sym);
              load();
            } catch (err) {
              if (err.auth) return;
              out.innerHTML = '';
              out.appendChild(el('div', { class: 'error-banner' }, 'Create failed: ' + err.message));
            }
          },
        },
          el('div', { class: 'form-row' },
            el('div', { class: 'form-field' }, el('label', {}, 'Symbol'), symIn),
            el('div', { class: 'form-field' }, el('label', {}, 'Condition'), condSel),
            el('div', { class: 'form-field' }, el('label', {}, 'Threshold'), thrIn),
            el('div', { class: 'form-field' }, el('label', {}, 'Note'), noteIn),
            el('button', { class: 'btn btn-primary', type: 'submit' }, 'Create')),
          out)));

      async function checkNow() {
        checkOut.innerHTML = '';
        checkOut.appendChild(spinner('Checking alerts…'));
        try {
          const r = await api('/alerts/check', { method: 'POST' });
          checkOut.innerHTML = '';
          const fired = Array.isArray(r.fired) ? r.fired : [];
          const n = r.checked != null ? r.checked : '?';
          if (!fired.length) {
            checkOut.appendChild(el('div', { class: 'info-banner' }, 'Checked ' + n + ' alert(s) — none fired.'));
          } else {
            checkOut.appendChild(el('div', { class: 'warn-banner' },
              el('b', {}, '🔔 ' + fired.length + ' alert(s) fired') + ' (of ' + n + ' checked)',
              el('div', { style: 'margin-top:6px' }, ...fired.map(genericItem))));
            toast(fired.length + ' alert(s) fired', 'warn');
          }
          load();
        } catch (e) {
          checkOut.innerHTML = '';
          if (!e.auth) {
            checkOut.appendChild(el('div', { class: 'error-banner' }, 'Check failed: ' + e.message));
            toast('Check failed: ' + e.message, 'error');
          }
        }
      }
    }

    await load();
  },
};

/* ============================================================================
   VIEW: AI Analyst (chat)
   ============================================================================ */

const aiState = { messages: [] }; // survives navigation within the session

VIEWS.ai = {
  title: 'AI Analyst',
  async render(c, _param) {
    const log = el('div', { class: 'chat-log' });
    const input = el('input', { class: 'input', type: 'text', placeholder: 'Ask about the market, a symbol, or a metric…', autocomplete: 'off' });
    const symIn = el('input', {
      class: 'input', type: 'text', placeholder: 'Symbol ctx (opt)',
      value: getStoredSym(), style: 'width:130px;text-transform:uppercase', spellcheck: 'false', autocapitalize: 'characters',
    });
    const sendBtn = el('button', { class: 'btn btn-primary', type: 'button' }, 'Send');
    const disclaimerText = 'Deterministic engine computes all numbers; the local LLM only interprets them.';

    c.innerHTML = '';
    c.appendChild(el('div', { class: 'info-banner' }, '🤖 ' + disclaimerText));
    c.appendChild(el('div', { class: 'card' }, log));
    c.appendChild(el('div', { class: 'chat-input-row' }, symIn, input, sendBtn));

    function renderLog() {
      log.innerHTML = '';
      if (!aiState.messages.length) {
        log.appendChild(el('div', { class: 'dim', style: 'text-align:center;padding:20px' },
          'No messages yet. Ask a question — e.g. "Why is LUNR down today?"'));
        return;
      }
      for (const m of aiState.messages) {
        if (m.role === 'user') {
          log.appendChild(el('div', { class: 'chat-msg user' }, m.text));
        } else if (m.role === 'error') {
          log.appendChild(el('div', { class: 'chat-msg assistant', style: 'border-color:rgba(248,113,113,.5)' },
            el('span', { class: 'neg' }, '⚠ AI unavailable: '), m.text));
        } else {
          log.appendChild(el('div', { class: 'chat-msg assistant' },
            m.text,
            el('div', { class: 'chat-meta' },
              [m.model ? 'model: ' + m.model : null, m.context ? 'context: ' + m.context : null].filter(Boolean).join(' · ') || disclaimerText),
            m.disclaimer ? el('div', { class: 'chat-meta', style: 'font-style:italic' }, String(m.disclaimer)) : null));
        }
      }
      log.scrollTop = log.scrollHeight;
    }
    renderLog();

    async function send() {
      const msg = input.value.trim();
      if (!msg) return;
      const sym = symIn.value.trim().toUpperCase();
      if (sym) setStoredSym(sym);
      aiState.messages.push({ role: 'user', text: msg });
      input.value = '';
      sendBtn.disabled = true;
      renderLog();
      // thinking placeholder
      const thinking = el('div', { class: 'chat-msg assistant faint' }, 'Thinking…');
      log.appendChild(thinking);
      log.scrollTop = log.scrollHeight;
      try {
        const body = { message: msg };
        if (sym) body.symbol = sym;
        const r = await api('/ai/chat', { method: 'POST', body });
        thinking.remove();
        if (r && r.error) throw new Error(String(r.error));
        let ctx = '';
        if (r && r.context_used && typeof r.context_used === 'object') {
          ctx = Object.entries(r.context_used).map(([k, v]) => k + ': ' + (typeof v === 'object' ? JSON.stringify(v) : String(v))).join('; ');
          if (ctx.length > 220) ctx = ctx.slice(0, 220) + '…';
        }
        aiState.messages.push({ role: 'assistant', text: (r && r.reply) || '(empty reply)', model: r && r.model, context: ctx, disclaimer: r && r.disclaimer });
      } catch (e) {
        thinking.remove();
        if (e.auth) { renderLog(); sendBtn.disabled = false; return; }
        aiState.messages.push({ role: 'error', text: e.message });
        toast('AI request failed: ' + e.message, 'error');
      } finally {
        sendBtn.disabled = false;
        renderLog();
        input.focus();
      }
    }

    sendBtn.addEventListener('click', send);
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); send(); } });
    input.focus();
  },
};

/* ============================================================================
   VIEW: Company Research (v0.5 §5)
   #/company/{symbol} — one package from /api/company/{symbol}: overview,
   statements + growth charts, health, valuation + interactive DCF, SEC
   filings, earnings, dividends, fundamental score. Missing data renders as
   "—" with the payload note; it is never drawn as zero (contract §1).
   ========================================================================== */

/* Mirror of the backend symbol policy (stocklens/company.py _SYMBOL_RE). */
const CO_SYMBOL_RE = /^[A-Za-z0-9][A-Za-z0-9.\-]{0,11}$/;

function coCard(title, ...body) {
  return el('section', { class: 'co-card' },
    el('h3', { class: 'co-card-title' }, title), ...body);
}

function coStats(items) {
  return el('div', { class: 'co-stats' }, ...items.filter(Boolean));
}

/* errors + notes disclosure; entries are plain strings from the payload. */
function coDisclosure(title, errors, notes) {
  const errs = Array.isArray(errors) ? errors : [];
  const nts = Array.isArray(notes) ? notes : [];
  if (!errs.length && !nts.length) return null;
  const box = el('details', { class: 'co-disclosure' },
    el('summary', {}, title + ' (' + (errs.length + nts.length) + ')'));
  const list = el('div', { class: 'co-disclosure-body' });
  for (const e of errs) list.appendChild(el('div', { class: 'co-err' }, '⚠ ' + e));
  for (const n of nts) list.appendChild(el('div', { class: 'co-note' }, String(n)));
  box.appendChild(list);
  return box;
}

/* Package-level errors (a section failed or degraded) kept apart from
   informational notes (data gaps, n/m values, methodology). Notes are grouped
   by the section prefix the server puts on each ("valuation: …"). */
function coPackageIssues(pkg) {
  const errs = Array.isArray(pkg.errors) ? pkg.errors.map(String) : [];
  const nts = Array.isArray(pkg.notes) ? pkg.notes.map(String) : [];
  const wrap = el('div', { class: 'co-package-issues' });
  if (errs.length) {
    const box = el('details', { class: 'co-disclosure', open: true },
      el('summary', {}, 'Errors (' + errs.length + ')'));
    const list = el('div', { class: 'co-disclosure-body' });
    for (const e of errs) list.appendChild(el('div', { class: 'co-err' }, '⚠ ' + e));
    box.appendChild(list);
    wrap.appendChild(box);
  } else {
    wrap.appendChild(el('div', { class: 'co-note faint' }, 'Errors: none — every section loaded.'));
  }
  if (nts.length) {
    const groups = new Map();
    for (const n of nts) {
      const m = n.match(/^([a-z_.]+): (.*)$/s);
      const sec = m ? m[1] : 'other';
      if (!groups.has(sec)) groups.set(sec, []);
      groups.get(sec).push(m ? m[2] : n);
    }
    const box = el('details', { class: 'co-disclosure' },
      el('summary', {}, 'Data notes (' + nts.length + ') — informational: data gaps, n/m values, methods'));
    const list = el('div', { class: 'co-disclosure-body' });
    for (const [sec, items] of groups) {
      list.appendChild(el('div', { class: 'co-sub' }, sec + ' (' + items.length + ')'));
      for (const n of items) list.appendChild(el('div', { class: 'co-note' }, n));
    }
    box.appendChild(list);
    wrap.appendChild(box);
  }
  return wrap;
}

function coShort(s, n) {
  const t = String(s == null ? '' : s);
  return t.length > n ? t.slice(0, n) + '…' : t;
}

/* {row: {period: value}} frame → points for opChart over the period list. */
function coFramePoints(frame, rowLabel, periods) {
  const row = (frame || {})[rowLabel];
  if (!row) return null;
  const pts = [];
  (periods || []).forEach((p, i) => {
    const v = row[p];
    if (v != null && isFinite(Number(v))) pts.push([i, Number(v)]);
  });
  return pts.length ? pts : null;
}

function coPeriodTicks(periods) {
  return (periods || []).map((p, i) => ({ x: i, label: String(p).slice(0, 4), anchor: 'middle' }));
}

/* Pick the first frame row whose lowercased label contains any alias. */
/* Provider row for the first matching alias: an exact (case-insensitive)
   label wins; substring matching is only a fallback. Substring-first picked
   "Normalized EBITDA" for "ebit" and "Net Income From Continuing Operation
   Net Minority Interest" for "net income" (LUNR). */
function coFindRow(frame, aliases) {
  if (!frame) return null;
  const keys = Object.keys(frame);
  for (const a of aliases) {
    const exact = keys.find((k) => k.toLowerCase() === a);
    if (exact) return exact;
  }
  for (const a of aliases) {
    const sub = keys.find((k) => k.toLowerCase().includes(a));
    if (sub) return sub;
  }
  return null;
}

const CO_INCOME_ALIASES = ['operating revenue', 'total revenue', 'gross profit',
  'operating income', 'ebit', 'net income'];
const CO_BS_ALIASES = ['total assets', 'total debt', 'cash and cash equivalents',
  'stockholders equity', 'working capital'];
const CO_CF_ALIASES = ['operating cash flow', 'free cash flow', 'capital expenditure'];

/* Table columns for a statements block: periods that carry at least one
   value in any frame, newest first, capped (annual 4 / quarterly 5). The
   provider's oldest annual column is often empty (e.g. LUNR 2021); oldest-
   first ordering pushed the latest years off-screen in the narrow card. */
function coDisplayPeriods(block, max) {
  const frames = [block.income, block.balance_sheet, block.cash_flow];
  const hasData = (p) => frames.some((f) => f && Object.values(f).some((row) => row && row[p] != null));
  return (block.periods || []).filter(hasData).slice().sort().reverse().slice(0, max);
}

function coPeriodLabel(p, freq) {
  return freq === 'annual' ? 'FY' + String(p).slice(0, 4) : String(p).slice(0, 7);
}

/* "n/m" (not meaningful) — a deliberate None, distinct from missing "—". */
function coIsNm(nmMap, key, period) {
  return !!(nmMap && Array.isArray(nmMap[key]) && nmMap[key].includes(period));
}
function coNm() {
  return el('span', { class: 'dim', title: 'not meaningful: negative or zero base, or sign change' }, 'n/m');
}

/* First (label) column stays visible while the period columns scroll. */
function coStickyTable(wrap) {
  wrap.classList.add('co-sticky-first');
  return wrap;
}

function coFrameTable(frame, aliases, periods, freq) {
  if (!frame || !Object.keys(frame).length) return emptyTable('not available');
  const rows = [];
  const seen = [];
  for (const a of aliases) {
    const label = coFindRow(frame, [a]);
    if (label && !seen.includes(label)) {
      seen.push(label);
      rows.push([el('span', { class: 'co-row-label', title: label }, label), ...(periods || []).map((p) => {
        const v = frame[label][p];
        return v == null ? null : fmtUsdCompact(Number(v));
      })]);
    }
  }
  if (!rows.length) return emptyTable('no known rows in frame');
  return coStickyTable(table(['Row', ...(periods || []).map((p) => ({ label: coPeriodLabel(p, freq), num: true }))], rows));
}

/* Financial statements card with frequency chips + growth charts. */
function coStatementsCard(pkg) {
  const st = pkg.statements;
  let freq = 'annual';
  const body = el('div');
  const chips = el('div', { class: 'co-chiprow' });

  function drawFreq(f) {
    freq = f;
    chips.innerHTML = '';
    for (const opt of ['annual', 'quarterly', 'ttm']) {
      chips.appendChild(chip(opt, opt === f, () => drawFreq(opt)));
    }
    body.innerHTML = '';
    const block = st && st[freq];
    if (!block) {
      body.appendChild(el('div', { class: 'table-empty' },
        freq === 'ttm' ? 'TTM statements not available for this symbol'
          : 'Statements not available for this symbol (ETFs carry no corporate statements)'));
      return;
    }
    const periods = block.periods || [];          /* charts: all, chronological */
    const cols = coDisplayPeriods(block, freq === 'annual' ? 4 : 5);  /* tables */
    /* Income / balance sheet / cash flow tables (newest first). */
    body.appendChild(el('div', { class: 'co-sub' }, 'Income statement'));
    body.appendChild(coFrameTable(block.income, CO_INCOME_ALIASES, cols, freq));
    body.appendChild(el('div', { class: 'co-sub' }, 'Balance sheet'));
    body.appendChild(coFrameTable(block.balance_sheet, CO_BS_ALIASES, cols, freq));
    body.appendChild(el('div', { class: 'co-sub' }, 'Cash flow'));
    body.appendChild(coFrameTable(block.cash_flow, CO_CF_ALIASES, cols, freq));
    /* Derived growth metrics. */
    const der = block.derived || {};
    if (der && Object.keys(der).length) {
      body.appendChild(el('div', { class: 'co-sub' }, 'Derived metrics (per period)'));
      const dRows = [];
      for (const [k, series] of Object.entries(der)) {
        if (!series || typeof series !== 'object') continue;
        /* *_growth series are percent; the rest (operating_cash_flow,
           free_cash_flow) are dollar amounts. */
        const pct = /_growth$/.test(k);
        dRows.push([k, ...cols.map((p) => {
          const v = series[p];
          if (v == null) return coIsNm(block.growth_not_meaningful, k, p) ? coNm() : null;
          return pct ? fmtNum(Number(v), 1) + '%' : fmtUsdCompact(Number(v));
        })]);
      }
      body.appendChild(dRows.length ? coStickyTable(table(['Metric', ...cols.map((p) => ({ label: coPeriodLabel(p, freq), num: true }))], dRows))
        : emptyTable('no derived metrics'));
    }
    /* Growth charts: revenue + net income levels, growth-rate series. */
    const revLabel = coFindRow(block.income, ['operating revenue', 'total revenue']);
    const niLabel = coFindRow(block.income, ['net income']);
    const revPts = coFramePoints(block.income, revLabel, periods);
    const niPts = coFramePoints(block.income, niLabel, periods);
    if (revPts || niPts) {
      const chart = opChart({
        w: 640, h: 220, includeZero: true,
        aria: 'revenue and net income by period',
        series: [
          revPts ? { points: revPts, cls: 'op-line', tips: periods } : null,
          niPts ? { points: niPts, cls: 'op-line-2', dots: true } : null,
        ].filter(Boolean),
        xTicks: coPeriodTicks(periods),
        yFmt: (v) => fmtUsdCompact(v),
      });
      if (chart) {
        body.appendChild(el('div', { class: 'co-sub' },
          'Revenue vs net income' + (revLabel ? ' (' + revLabel + ')' : '')));
        body.appendChild(el('div', { class: 'op-wrap' }, chart));
      }
    }
    /* n/m periods (negative/zero base or sign change) are None server-side:
       they are not plotted, and the caption names them. */
    const growthSeries = [];
    const growthLegend = [];
    const growthNm = [];
    for (const [key, cls, dotCls, swatch, label] of [
      ['revenue_growth', 'op-line', 'op-dot', 'op-swatch-call', 'Revenue growth'],
      ['earnings_growth', 'op-line-2', 'op-dot-2', 'op-swatch-purple', 'Earnings growth']]) {
      const pts = coFramePoints(der, key, periods);
      const nmList = ((block.growth_not_meaningful || {})[key] || []).filter((p) => periods.includes(p));
      if (nmList.length) growthNm.push(label + ' ' + nmList.map((p) => coPeriodLabel(p, freq)).join(', '));
      if (pts) {
        growthSeries.push({ points: pts, cls, dotCls, dots: true,
          tips: pts.map((pt) => label + ' ' + coPeriodLabel(periods[pt[0]], freq) + ': ' + fmtNum(pt[1], 1) + '%') });
        growthLegend.push(el('span', {}, el('i', { class: 'op-swatch ' + swatch }), ' ' + label));
      } else if (nmList.length) {
        growthLegend.push(el('span', { class: 'dim' }, label + ': n/m for every period'));
      }
    }
    if (growthSeries.length) {
      const chart = opChart({
        w: 640, h: 200, includeZero: true,
        aria: 'growth rates by period',
        series: growthSeries,
        xTicks: coPeriodTicks(periods),
        yFmt: (v) => fmtNum(v, 0) + '%',
      });
      if (chart) {
        body.appendChild(el('div', { class: 'co-sub' }, 'Growth rates (%)'));
        body.appendChild(el('div', { class: 'op-wrap' }, chart));
        body.appendChild(el('div', { class: 'op-chart-legend' }, ...growthLegend));
        if (growthNm.length) {
          body.appendChild(el('div', { class: 'co-note faint' },
            'n/m, not plotted (negative or zero base, or sign change): ' + growthNm.join('; ')));
        }
      }
    }
    body.appendChild(coDisclosure(freq + ' statements notes', block.errors, block.notes));
  }

  drawFreq('annual');
  return coCard('Financial statements', chips, body);
}

/* DCF assumptions_used -> one row per key: [label, formatted value, source].
   Known keys first in a fixed order; unknown keys follow with a plain value. */
const CO_DCF_KEYS = [
  ['base_fcf', 'Base free cash flow (TTM)', fmtUsdCompact],
  ['growth_rate', 'FCF growth / yr', (v) => fmtNum(v * 100, 1) + '%'],
  ['years', 'Projection years', (v) => fmtNum(v, 0)],
  ['discount_rate', 'Discount rate', (v) => fmtNum(v * 100, 1) + '%'],
  ['terminal_growth', 'Terminal growth', (v) => fmtNum(v * 100, 1) + '%'],
  ['net_debt', 'Net debt', fmtUsdCompact],
  ['shares', 'Shares outstanding', (v) => fmtCompact(v)],
];
function coDcfSource(src) {
  if (src == null || src === '') return null;
  const t = String(src);
  if (t === 'DCF_DEFAULTS') return 'default';
  if (t === 'caller-supplied') return 'your input';
  return t.replace(/^derived:/, '').replace(/^DCF_DEFAULTS\[[^\]]*\]\s*/, 'default ');
}
function coDcfAssumptionRows(au) {
  const deriv = (au && typeof au.derivations === 'object' && au.derivations) || {};
  const rows = [];
  const seen = new Set(['derivations']);
  for (const [k, label, fmt] of CO_DCF_KEYS) {
    if (!(k in au) && !(k in deriv)) continue;
    seen.add(k);
    const v = au[k];
    rows.push([el('span', { title: k }, label),
      v != null && isFinite(Number(v)) ? fmt(Number(v)) : null, coDcfSource(deriv[k])]);
  }
  for (const [k, v] of Object.entries(au)) {
    if (seen.has(k) || (v != null && typeof v === 'object')) continue;
    rows.push([k, v == null ? null : String(v), coDcfSource(deriv[k])]);
  }
  return rows;
}

/* Financial health card. */
function coHealthCard(pkg) {
  const h = pkg.health;
  if (!h) return coCard('Financial health', emptyTable('health block unavailable'));
  const grid = coStats([
    stat('Cash & equivalents', h.cash_and_equivalents != null ? fmtUsdCompact(Number(h.cash_and_equivalents)) : null,
      h.as_of_period ? 'as of ' + h.as_of_period : null),
    stat('Total debt', h.total_debt != null ? fmtUsdCompact(Number(h.total_debt)) : null),
    stat('Net debt', h.net_debt != null ? fmtUsdCompact(Number(h.net_debt)) : null,
      h.net_debt == null ? null
        : (Number(h.net_debt) < 0 ? 'net cash · ' : '') + (h.as_of_period ? 'balance sheet ' + h.as_of_period : '')),
    stat('Current ratio', h.current_ratio != null ? fmtNum(Number(h.current_ratio), 2) : null),
    stat('Quick ratio', h.quick_ratio != null ? fmtNum(Number(h.quick_ratio), 2) : null),
    stat('Debt / equity', h.debt_to_equity != null ? fmtNum(Number(h.debt_to_equity), 2) : null),
    stat('Interest coverage', h.interest_coverage != null ? fmtNum(Number(h.interest_coverage), 2) : null,
      h.interest_coverage == null ? 'not available (see notes)'
        : Number(h.interest_coverage) < 0 ? 'operating loss: interest not covered' : 'operating income ÷ interest'),
    stat('Cash runway', h.cash_runway_quarters != null ? fmtNum(Number(h.cash_runway_quarters), 1) + ' q' : null,
      h.cash_burn_quarterly == null ? null
        : Number(h.cash_burn_quarterly) < 0
          ? 'burn ' + fmtUsdCompact(Math.abs(Number(h.cash_burn_quarterly))) + '/q (avg OCF, 4q)'
          : 'no burn: OCF +' + fmtUsdCompact(Number(h.cash_burn_quarterly)) + '/q'),
    stat('Share dilution YoY', h.dilution_pct_yoy != null ? fmtNum(Number(h.dilution_pct_yoy), 2) + '%' : null,
      h.dilution_pct_yoy != null && Number(h.dilution_pct_yoy) > 0 ? 'share count rising' : null),
  ]);
  const body = [grid];
  const dist = h.distress;
  if (dist && typeof dist === 'object') {
    /* Warnings red with ⚠; favourable signals (debt falling) green with ✓. */
    const flags = [];
    if (dist.burning_cash === true) flags.push(['burning cash', false]);
    if (dist.debt_trend === 'rising') flags.push(['debt rising', false]);
    else if (dist.debt_trend === 'falling') flags.push(['debt falling', true]);
    if (dist.negative_fcf_streak != null && Number(dist.negative_fcf_streak) > 0) {
      flags.push(['negative FCF ×' + fmtInt(Number(dist.negative_fcf_streak)), false]);
    }
    if (flags.length) {
      body.push(el('div', { class: 'co-chiprow' },
        ...flags.map(([f, good]) => el('span', { class: 'chip ' + (good ? 'co-flag-good' : 'co-flag') },
          (good ? '✓ ' : '⚠ ') + f))));
    }
    if (Array.isArray(dist.limitations)) {
      body.push(el('div', { class: 'co-note faint' }, 'distress indicators: ' + dist.limitations.join(' · ')));
    }
  }
  /* Margin trends. */
  const pt = h.profitability_trends;
  if (pt && typeof pt === 'object') {
    const periods = [];
    for (const series of Object.values(pt)) {
      if (series && typeof series === 'object') {
        for (const p of Object.keys(series)) if (!periods.includes(p)) periods.push(p);
      }
    }
    periods.sort();
    const series = [];
    const legend = [];
    /* One colour per margin (gross and operating previously shared one). */
    const styles = {
      gross_margin: ['op-line', 'op-dot', 'op-swatch-call', 'Gross'],
      operating_margin: ['op-line-3', 'op-dot-3', 'op-swatch-put', 'Operating'],
      net_margin: ['op-line-2', 'op-dot-2', 'op-swatch-purple', 'Net'],
    };
    for (const [name, s] of Object.entries(pt)) {
      if (!s || typeof s !== 'object') continue;
      const pts = periods.map((p, i) => (s[p] != null && isFinite(Number(s[p])) ? [i, Number(s[p])] : null))
        .filter(Boolean);
      const [cls, dotCls, swatch, label] = styles[name] || ['op-line', 'op-dot', 'op-swatch-call', name];
      if (pts.length) {
        series.push({ points: pts, cls, dotCls, dots: true,
          tips: pts.map((pt) => label + ' ' + String(periods[pt[0]]).slice(0, 7) + ': ' + fmtNum(pt[1], 1) + '%') });
        legend.push(el('span', {}, el('i', { class: 'op-swatch ' + swatch }), ' ' + label + ' margin'));
      }
    }
    if (series.length) {
      const chart = opChart({
        w: 640, h: 200, includeZero: true, aria: 'profitability margins by period',
        series, xTicks: periods.map((p, i) => ({ x: i, label: String(p).slice(0, 7), anchor: 'middle' })),
        yFmt: (v) => fmtNum(v, 0) + '%',
      });
      if (chart) {
        body.push(el('div', { class: 'co-sub' }, 'Profitability margins (%)'));
        body.push(el('div', { class: 'op-wrap' }, chart));
        body.push(el('div', { class: 'op-chart-legend' }, ...legend));
      }
    }
  }
  /* Share count history. */
  const sch = h.share_count_history;
  if (Array.isArray(sch) && sch.length > 1) {
    const pts = sch.map((r, i) => (r && r.shares != null && isFinite(Number(r.shares)) ? [i, Number(r.shares)] : null))
      .filter(Boolean);
    if (pts.length > 1) {
      const chart = opChart({
        w: 640, h: 170, aria: 'share count history',
        series: [{ points: pts, cls: 'op-line', dots: true }],
        xTicks: sch.map((r, i) => ({ x: i, label: String((r || {}).period || '').slice(0, 7), anchor: 'middle' })),
        yFmt: (v) => fmtCompact(v),
      });
      if (chart) {
        body.push(el('div', { class: 'co-sub' }, 'Share count history'));
        body.push(el('div', { class: 'op-wrap' }, chart));
      }
    }
  }
  body.push(coDisclosure('health notes', h.errors, h.notes));
  return coCard('Financial health', ...body);
}

/* Historical valuation — monthly trailing P/E, P/S, P/B with coverage. */
function coHistoricalCard(pkg) {
  const h = pkg.historical;
  if (!h || !Array.isArray(h.months) || !h.months.length) {
    return coCard('Historical valuation',
      el('div', { class: 'table-empty' },
        pkg.quote_type === 'etf' ? 'Not applicable to ETFs'
          : 'Historical valuation not available for this symbol'),
      h ? coDisclosure('historical notes', h.errors, h.notes) : null);
  }
  const cov = h.coverage || {};
  const pct = (v) => (v == null ? null : fmtNum(v, 0) + '%');
  const labels = { pe: 'P/E', ps: 'P/S', pb: 'P/B' };
  const months = h.months;
  const body = [];
  body.push(coStats([
    stat('Coverage (any)', pct(cov.any)),
    stat('P/E months', pct(cov.pe)),
    stat('P/S months', pct(cov.ps)),
    stat('P/B months', pct(cov.pb)),
    stat('Months', cov.months != null ? String(cov.months) : null),
  ]));
  if (cov.any != null && cov.any < 50) {
    body.push(el('div', { class: 'co-note' },
      'Partial history: fewer than half the months have any multiple (' + pct(cov.any) + ').'));
  }
  const chips = el('div', { class: 'co-chiprow' });
  const plot = el('div');
  function draw(key) {
    chips.innerHTML = '';
    for (const k of ['pe', 'ps', 'pb']) chips.appendChild(chip(labels[k], k === key, () => draw(k)));
    plot.innerHTML = '';
    const pts = months.map((m, i) => (m && m[key] != null && isFinite(Number(m[key])) ? [i, Number(m[key])] : null))
      .filter(Boolean);
    if (pts.length < 2) {
      plot.appendChild(el('div', { class: 'table-empty' }, labels[key] + ': not enough months with a value'));
      return;
    }
    const step = Math.max(1, Math.ceil(months.length / 6));
    const chart = opChart({
      w: 640, h: 200, aria: 'monthly trailing ' + labels[key],
      series: [{ points: pts, cls: 'op-line',
        tips: pts.map((pt) => months[pt[0]].month + ': ' + fmtNum(pt[1], 1) + 'x') }],
      xTicks: months.map((m, i) => (i % step === 0 ? { x: i, label: m.month, anchor: 'middle' } : null)).filter(Boolean),
      yFmt: (v) => fmtNum(v, 1) + 'x',
    });
    if (chart) plot.appendChild(el('div', { class: 'op-wrap' }, chart));
    const vals = pts.map((p) => p[1]);
    const last = months[months.length - 1];
    plot.appendChild(coStats([
      stat('Latest ' + labels[key], last && last[key] != null ? fmtNum(last[key], 1) + 'x' : null),
      stat('Min', fmtNum(Math.min.apply(null, vals), 1) + 'x'),
      stat('Max', fmtNum(Math.max.apply(null, vals), 1) + 'x'),
    ]));
  }
  draw(cov.ps > 0 || cov.pe == null ? 'ps' : 'pe');
  body.push(chips, plot);
  if (h.source) body.push(el('div', { class: 'source-label' }, 'source: ' + h.source));
  if (h.method) body.push(el('div', { class: 'co-note' }, 'method: ' + h.method));
  body.push(coDisclosure('historical notes', h.errors, h.notes));
  return coCard('Historical valuation', ...body.filter(Boolean));
}

/* Why a DCF has no value: the backend's own reason (e.g. "DCF not
   meaningful: negative free cash flow"), else the first note/error. */
function coDcfReason(d) {
  const msgs = [...(Array.isArray(d.notes) ? d.notes : []), ...(Array.isArray(d.errors) ? d.errors : [])]
    .map(String);
  const m = msgs.find((n) => /DCF not meaningful/i.test(n)) || msgs[0];
  if (!m) return 'not calculable';
  const short = m.replace(/^.*?(DCF not meaningful: [^(—]*).*$/i, '$1').trim();
  return short.length > 90 ? short.slice(0, 87) + '…' : short;
}

/* Valuation stats + interactive DCF calculator + scenarios. */
function coValuationCard(pkg, sym) {
  const v = pkg.valuation || {};
  if (pkg.quote_type === 'etf') {
    /* Company multiples and the DCF do not apply to a fund. */
    return coCard('Valuation',
      coStats([
        stat('Price', v.spot != null ? fmtUsd(Number(v.spot), 2) : null),
        stat('Holdings P/E', v.pe != null ? fmtNum(Number(v.pe), 1) : null, 'P/E of the fund\'s holdings'),
      ]),
      el('div', { class: 'co-note faint' }, 'Forward P/E, P/S, P/B, EV multiples, FCF yield, PEG and the DCF are company measures — not applicable to ETFs.'));
  }
  const grid = coStats([
    stat('Spot', v.spot != null ? '$' + fmtNum(Number(v.spot), 2) : null),
    stat('P/E (TTM)', v.pe != null ? fmtNum(Number(v.pe), 1) : null),
    stat('Forward P/E', v.forward_pe != null ? fmtNum(Number(v.forward_pe), 1) : null),
    stat('P/S', v.ps != null ? fmtNum(Number(v.ps), 2) : null),
    (() => {
      const nm = Array.isArray(v.not_meaningful) && v.not_meaningful.includes('pb');
      const src = (v.sources || {}).pb || '';
      const asOf = /\((\d{4}-\d{2}-\d{2})\)/.exec(src);
      return stat('P/B', v.pb != null ? fmtNum(Number(v.pb), 2) : nm ? 'n/m' : null,
        nm ? 'equity ≤ 0 — not meaningful' : asOf ? 'book as of ' + asOf[1]
          : /fallback/.test(src) ? 'Yahoo fallback' : null);
    })(),
    stat('EV/EBITDA', v.ev_ebitda != null ? fmtNum(Number(v.ev_ebitda), 1) : null),
    stat('EV/Revenue', v.ev_revenue != null ? fmtNum(Number(v.ev_revenue), 2) : null),
    stat('FCF yield', v.fcf_yield != null ? fmtNum(Number(v.fcf_yield) * 100, 2) + '%' : null),
    stat('PEG', v.peg != null ? fmtNum(Number(v.peg), 2) : null),
  ]);
  const body = [grid];
  if (v.sources) {
    const src = typeof v.sources === 'object' ? Object.entries(v.sources).map(([k, val]) => k + ': ' + val).join(' · ') : String(v.sources);
    body.push(el('div', { class: 'source-label' }, 'sources: ' + src));
  } else if (v.source) {
    body.push(el('div', { class: 'source-label' }, 'source: ' + v.source));
  }

  /* DCF calculator — assumptions are user inputs; the server does the math. */
  const dcfOut = el('div', { class: 'co-dcf-out' });
  function paintDcf(data) {
    dcfOut.innerHTML = '';
    const d = (data && data.dcf) || {};
    const au = d.assumptions_used || {};
    const per = d.per_share;
    dcfOut.appendChild(coStats([
      stat('DCF per share', per != null ? el('span', { class: clsPnl(per) }, '$' + fmtNum(Number(per), 2)) : null,
        per != null ? 'vs spot ' + (v.spot != null ? '$' + fmtNum(Number(v.spot), 2) : '—') : coDcfReason(d)),
      stat('Equity value', d.equity_value != null ? fmtUsdCompact(Number(d.equity_value)) : null),
      stat('Enterprise value', d.enterprise_value != null ? fmtUsdCompact(Number(d.enterprise_value)) : null),
      stat('PV of FCFs', d.present_value_fcfs != null ? fmtUsdCompact(Number(d.present_value_fcfs)) : null),
      stat('Terminal value', d.terminal_value != null ? fmtUsdCompact(Number(d.terminal_value)) : null),
    ]));
    if (au && Object.keys(au).length) {
      const aRows = coDcfAssumptionRows(au);
      if (aRows.length) {
        dcfOut.appendChild(el('div', { class: 'co-sub' }, 'Assumptions used'));
        dcfOut.appendChild(table(['Assumption', { label: 'Value', num: true }, 'Source'], aRows));
      }
    }
    if (Array.isArray(d.errors)) for (const e of d.errors) dcfOut.appendChild(el('div', { class: 'co-err' }, '⚠ ' + e));
    /* Scenarios. */
    const sc = (data && data.scenarios) || pkg.scenarios || {};
    const sRows = [];
    for (const name of ['bullish', 'neutral', 'bearish']) {
      const s = sc[name];
      if (s == null) { sRows.push([name, '—', '—', '—']); continue; }
      if (typeof s === 'string') { sRows.push([name, '—', '—', s]); continue; }
      sRows.push([
        name,
        s.per_share != null ? '$' + fmtNum(Number(s.per_share), 2) : '—',
        s.equity_value != null ? fmtUsdCompact(Number(s.equity_value)) : '—',
        s.enterprise_value != null ? fmtUsdCompact(Number(s.enterprise_value)) : '—',
      ]);
    }
    dcfOut.appendChild(el('div', { class: 'co-sub' }, 'Scenarios'));
    dcfOut.appendChild(table(
      [{ label: 'Scenario' }, { label: 'Per share', num: true }, { label: 'Equity value', num: true }, { label: 'Enterprise value', num: true }],
      sRows));
    /* why a scenario is blank (e.g. ordering withheld, guard): route-level errors/notes */
    if (data && Array.isArray(data.errors)) for (const e of data.errors) dcfOut.appendChild(el('div', { class: 'co-err' }, '⚠ ' + e));
    const scDisc = data && Array.isArray(data.notes) && data.notes.length ? coDisclosure('Scenario notes', [], data.notes) : null;
    if (scDisc) dcfOut.appendChild(scDisc);
    const dcfDisc = coDisclosure('DCF notes', d.errors, d.notes);
    if (dcfDisc) dcfOut.appendChild(dcfDisc);
  }

  const num = (label, id, value, step) => el('div', { class: 'form-field' },
    el('label', { for: id }, label),
    el('input', { class: 'input', id, type: 'number', value: String(value), step: String(step), min: '0' }));
  const gIn = num('FCF growth %/yr', 'co-dcf-g', 10, 0.5);
  const dIn = num('Discount rate %/yr', 'co-dcf-d', 10, 0.5);
  const tIn = num('Terminal growth %/yr', 'co-dcf-t', 2.5, 0.25);
  const yIn = num('Years', 'co-dcf-y', 10, 1);
  const recalc = el('button', { class: 'btn btn-primary', type: 'button' }, 'Recompute DCF');
  recalc.addEventListener('click', async () => {
    const g = Number($('#co-dcf-g').value) / 100;
    const dr = Number($('#co-dcf-d').value) / 100;
    const tg = Number($('#co-dcf-t').value) / 100;
    const yrs = Math.round(Number($('#co-dcf-y').value));
    if (!isFinite(g) || !isFinite(dr) || !isFinite(tg) || !isFinite(yrs) || yrs < 1 || yrs > 20) {
      toast('Enter valid DCF assumptions', 'warn');
      return;
    }
    recalc.disabled = true;
    dcfOut.innerHTML = '';
    dcfOut.appendChild(spinner('Running DCF…'));
    try {
      const data = await api('/company/' + encodeURIComponent(sym) + '/dcf?growth=' + g + '&discount=' + dr
        + '&terminal=' + tg + '&years=' + yrs);
      paintDcf(data);
    } catch (e) {
      dcfOut.innerHTML = '';
      dcfOut.appendChild(unavailable(e.message || String(e), null));
    } finally {
      recalc.disabled = false;
    }
  });
  body.push(el('div', { class: 'co-sub' }, 'DCF calculator (deterministic — server-computed)'));
  body.push(el('div', { class: 'form-row co-dcf-form' }, gIn, dIn, tIn, yIn, recalc));
  body.push(dcfOut);
  if (pkg.dcf) paintDcf({ dcf: pkg.dcf, scenarios: pkg.scenarios });
  body.push(coDisclosure('valuation notes', v.errors, v.notes));
  return coCard('Valuation & DCF', ...body);
}

/* SEC filings, insiders, institutions, offerings, risk-factor diff. */
function coSecCard(pkg) {
  const s = pkg.sec;
  if (!s) return coCard('SEC filings', emptyTable('SEC block unavailable'));
  const fi = s.filing_intelligence || {};
  const body = [];
  body.push(coStats([
    stat('CIK', fi.cik != null ? String(fi.cik) : null),
    stat('Entity', fi.entity_name || null),
    stat('Filings tracked', Array.isArray(fi.periodic) ? String(fi.periodic.length) : null),
  ]));
  const periodic = Array.isArray(fi.periodic) ? fi.periodic : [];
  if (periodic.length) {
    const byForm = {};
    for (const f of periodic) {
      const form = String((f || {}).form || '?');
      byForm[form] = (byForm[form] || 0) + 1;
    }
    body.push(el('div', { class: 'co-chiprow' },
      ...Object.entries(byForm).map(([form, n]) => chip(form + ' ×' + n, false))));
    body.push(table(
      ['Form', 'Filed', 'Period', 'Document'],
      periodic.slice(0, 25).map((f) => [
        String((f || {}).form || '—'),
        String((f || {}).filing_date || '—'),
        String((f || {}).report_date || '—'),
        (f || {}).primary_document_url
          ? el('a', { href: String(f.primary_document_url), target: '_blank', rel: 'noopener noreferrer' }, 'view')
          : '—',
      ])));
  } else {
    body.push(emptyTable('no periodic filings found'));
  }
  const ins = s.insiders;
  if (ins && typeof ins === 'object') {
    body.push(el('div', { class: 'co-sub' }, 'Insider activity (Form 4)'));
    body.push(coStats([
      stat('Net insider shares (90d)', ins.net_insider_shares_90d != null
        ? el('span', { class: clsPnl(ins.net_insider_shares_90d) }, fmtCompact(Number(ins.net_insider_shares_90d)))
        : null),
      stat('Form 4 filings', Array.isArray(ins.filings) ? String(ins.filings.length) : null,
        ins.as_of ? 'as of ' + ins.as_of : null),
    ]));
  }
  const inst = s.institutional;
  if (inst && typeof inst === 'object' && Array.isArray(inst.holders) && inst.holders.length) {
    body.push(el('div', { class: 'co-sub' }, 'Institutional holders'));
    body.push(coStats([
      stat('Insiders %', inst.insiders_pct != null ? fmtNum(Number(inst.insiders_pct) * 100, 1) + '%' : null),
      stat('Institutions %', inst.institutions_pct != null ? fmtNum(Number(inst.institutions_pct) * 100, 1) + '%' : null),
      stat('Institutions (float) %', inst.institutions_float_pct != null ? fmtNum(Number(inst.institutions_float_pct) * 100, 1) + '%' : null),
    ]));
    body.push(table(
      ['Holder', '% held', 'Shares', 'Value', 'Reported'],
      inst.holders.slice(0, 8).map((h) => [
        String((h || {}).holder || '—'),
        (h || {}).pct_held != null ? fmtNum(Number(h.pct_held) * 100, 2) + '%' : '—',
        (h || {}).shares != null ? fmtCompact(Number(h.shares)) : '—',
        (h || {}).value != null ? fmtUsdCompact(Number(h.value)) : '—',
        String((h || {}).date_reported || '—'),
      ])));
  }
  const od = s.offerings;
  if (od && typeof od === 'object' && !Array.isArray(od)) {
    /* Dilution vs buybacks are reported separately (blocker #4). */
    const dil = Array.isArray(od.dilution_events) ? od.dilution_events : [];
    const buy = Array.isArray(od.buyback_events) ? od.buyback_events : [];
    body.push(el('div', { class: 'co-sub' }, 'Share count: dilution vs buybacks'));
    body.push(coStats([
      stat('Dilution steps (>2%)', String(dil.length)),
      stat('Buyback steps (>2%)', String(buy.length)),
      stat('Series points', String((od.share_count_history || []).length)),
    ]));
    if (od.share_series_source) body.push(el('div', { class: 'co-note faint' }, 'source: ' + od.share_series_source));
    /* One table, newest first across both kinds; latest 8 by default. */
    const events = dil.map((e) => ['dilution', e]).concat(buy.map((e) => ['buyback', e]))
      .sort((a, b) => String(b[1].to_period || '').localeCompare(String(a[1].to_period || '')));
    const rows = events.map(([kind, e]) => [
      kind, String(e.from_period || '—') + ' → ' + String(e.to_period || '—'),
      e.shares_to != null ? fmtCompact(Number(e.shares_to)) : '—',
      e.pct_change != null ? (Number(e.pct_change) > 0 ? '+' : '') + fmtNum(Number(e.pct_change), 1) + '%' : '—',
    ]);
    if (rows.length) body.push(coRecentTable(['Type', 'Periods', { label: 'Shares after', num: true }, { label: 'Change', num: true }], rows));
    const offs = Array.isArray(od.offerings) ? od.offerings : [];
    if (offs.length) {
      const box = el('details', { class: 'co-disclosure' },
        el('summary', {}, 'Offerings / S-1 / S-3 / 424B activity (' + offs.length + ')'));
      const list = el('div', { class: 'co-disclosure-body' });
      for (const o of offs.slice(0, 10)) list.appendChild(genericItem(o));
      box.appendChild(list);
      body.push(box);
    }
  } else if (od != null) {
    const box = el('details', { class: 'co-disclosure' }, el('summary', {}, 'Offerings / S-1 activity'));
    const list = el('div', { class: 'co-disclosure-body' });
    for (const o of (Array.isArray(od) ? od : [od]).slice(0, 10)) list.appendChild(genericItem(o));
    box.appendChild(list);
    body.push(box);
  }
  const rfd = s.risk_factor_diff;
  if (rfd && typeof rfd === 'object') {
    const numOr = (v) => (v == null ? '—' : String(v));
    const box = el('details', { class: 'co-disclosure' },
      el('summary', {}, 'Risk-factor diff — +' + numOr(rfd.added_sentences)
        + ' / −' + numOr(rfd.removed_sentences) + ' sentences'));
    const list = el('div', { class: 'co-disclosure-body' });
    list.appendChild(el('div', { class: 'co-note' },
      'paragraphs +' + numOr(rfd.added_paragraphs) + ' / −' + numOr(rfd.removed_paragraphs)));
    for (const sent of (Array.isArray(rfd.added_samples) ? rfd.added_samples : []).slice(0, 5)) {
      list.appendChild(el('div', { class: 'co-note' }, '+ ' + coShort(sent, 320)));
    }
    for (const sent of (Array.isArray(rfd.removed_samples) ? rfd.removed_samples : []).slice(0, 5)) {
      list.appendChild(el('div', { class: 'co-note' }, '− ' + coShort(sent, 320)));
    }
    if (rfd.latest && rfd.latest.url) {
      list.appendChild(el('div', { class: 'co-note faint' },
        'latest ', el('a', { href: String(rfd.latest.url), target: '_blank', rel: 'noopener noreferrer' },
          String(rfd.latest.accession || '10-K')),
        rfd.previous && rfd.previous.url ? el('span', {}, ' vs ') : null,
        rfd.previous && rfd.previous.url ? el('a', { href: String(rfd.previous.url), target: '_blank', rel: 'noopener noreferrer' },
          String(rfd.previous.accession || 'prior')) : null));
    }
    box.appendChild(list);
    body.push(box);
  }
  body.push(coDisclosure('SEC notes', s.errors, s.notes));
  return coCard('SEC filings & ownership', ...body);
}

/* Time-series table, rows already newest first: the latest `n` (default 8
   quarters) with a "Show all" toggle for the rest. */
function coRecentTable(headers, rows, n = 8) {
  if (rows.length <= n) return table(headers, rows);
  const wrap = el('div');
  let all = false;
  const btn = el('button', { class: 'btn btn-sm', type: 'button' });
  const paint = () => {
    wrap.innerHTML = '';
    wrap.appendChild(table(headers, all ? rows : rows.slice(0, n)));
    btn.textContent = all ? 'Show latest ' + n : 'Show all ' + rows.length;
    wrap.appendChild(btn);
  };
  btn.addEventListener('click', () => { all = !all; paint(); });
  paint();
  return wrap;
}

/* Yahoo recommendation periods: "0m" current month, "-1m" one month ago. */
function coRatingsPeriod(p) {
  const m = /^(-?\d+)m$/.exec(String(p));
  if (!m) return String(p);
  const k = Math.abs(Number(m[1]));
  return k === 0 ? 'current month' : k === 1 ? '1 month ago' : k + ' months ago';
}

/* Earnings card: surprises, ratings, targets, estimates, 8-K guidance. */
function coEarningsCard(pkg) {
  const e = pkg.earnings;
  if (!e) return coCard('Earnings', emptyTable('earnings block unavailable'));
  const body = [];
  body.push(coStats([
    stat('Next earnings', e.next_earnings_date || null),
    stat('Surprises tracked', Array.isArray(e.surprises) ? String(e.surprises.length) : null),
  ]));
  if (Array.isArray(e.surprises) && e.surprises.length) {
    /* Newest first. Surprise % is n/m when |estimate| < $0.05 or the
       estimate and actual differ in sign; the $ difference is shown then. */
    const rows = e.surprises.filter((s) => s && typeof s === 'object').slice()
      .sort((a, b) => String(b.reported_date || b.period || '').localeCompare(String(a.reported_date || a.period || '')));
    body.push(coRecentTable(
      ['Reported', { label: 'Estimate', num: true }, { label: 'Actual', num: true },
        { label: 'Surprise', num: true }],
      rows.map((s) => {
        const usd = s.surprise_usd != null ? Number(s.surprise_usd)
          : (s.eps_actual != null && s.eps_estimate != null ? Number(s.eps_actual) - Number(s.eps_estimate) : null);
        let surprise = null;
        if (s.surprise_pct != null) {
          surprise = el('span', { class: clsPnl(s.surprise_pct) }, fmtSigned(Number(s.surprise_pct), 1) + '%');
        } else if (s.surprise_not_meaningful) {
          surprise = el('span', { title: 'surprise % not meaningful: estimate within ±$0.05 of zero, or estimate and actual of opposite sign — $ difference shown' },
            el('span', { class: 'dim' }, 'n/m '),
            usd != null ? el('span', { class: clsPnl(usd) }, (usd >= 0 ? '+' : '') + fmtUsd(usd, 2)) : null);
        }
        return [
          String(s.reported_date || s.period || '—'),
          s.eps_estimate != null ? fmtUsd(Number(s.eps_estimate), 2) : null,
          s.eps_actual != null ? fmtUsd(Number(s.eps_actual), 2) : null,
          surprise,
        ];
      })));
  } else {
    body.push(emptyTable('no earnings surprises in window'));
  }
  const r = e.ratings;
  if (r && typeof r === 'object') {
    const chips = Object.entries(r)
      .filter(([k, v]) => k !== 'period' && v != null && Number(v) > 0)
      .map(([k, v]) => chip(k.replace(/_/g, ' ') + ' ×' + fmtNum(Number(v), 0), false));
    if (chips.length) {
      body.push(el('div', { class: 'co-sub' }, 'Analyst ratings' + (r.period ? ' (' + coRatingsPeriod(r.period) + ')' : '')));
      body.push(el('div', { class: 'co-chiprow' }, ...chips));
    }
  }
  const pt = e.price_targets;
  if (pt && typeof pt === 'object') {
    body.push(el('div', { class: 'co-sub' }, 'Analyst price targets'));
    body.push(coStats([
      stat('Current', pt.current != null ? '$' + fmtNum(Number(pt.current), 2) : null),
      stat('Mean', pt.mean != null ? '$' + fmtNum(Number(pt.mean), 2) : null),
      stat('Median', pt.median != null ? '$' + fmtNum(Number(pt.median), 2) : null),
      stat('Low', pt.low != null ? '$' + fmtNum(Number(pt.low), 2) : null),
      stat('High', pt.high != null ? '$' + fmtNum(Number(pt.high), 2) : null),
    ]));
  }
  if (e.estimates && typeof e.estimates === 'object' && Object.keys(e.estimates).length) {
    const box = el('details', { class: 'co-disclosure' }, el('summary', {}, 'Estimates'));
    const list = el('div', { class: 'co-disclosure-body' });
    const es = e.estimates;
    const range = Array.isArray(es.revenue_estimate_range) && es.revenue_estimate_range.length === 2
      ? fmtUsdCompact(es.revenue_estimate_range[0]) + ' – ' + fmtUsdCompact(es.revenue_estimate_range[1]) : null;
    list.appendChild(table(['Estimate', { label: 'Value', num: true }], [
      ['Next quarter EPS', es.next_eps_estimate != null ? fmtUsd(Number(es.next_eps_estimate), 2) : null],
      ['Next quarter revenue', es.next_revenue_estimate != null ? fmtUsdCompact(Number(es.next_revenue_estimate)) : null],
      ['Revenue range', range],
    ]));
    if (es.source) list.appendChild(el('div', { class: 'source-label' }, 'source: ' + es.source));
    box.appendChild(list);
    body.push(box);
  }
  if (e.growth_trends && typeof e.growth_trends === 'object' && Object.keys(e.growth_trends).length) {
    /* {metric: {period: pct}} → period rows × metric columns. */
    const metrics = Object.keys(e.growth_trends).filter((k) => e.growth_trends[k] && typeof e.growth_trends[k] === 'object');
    const periods = [];
    for (const m of metrics) {
      for (const p of Object.keys(e.growth_trends[m])) if (!periods.includes(p)) periods.push(p);
    }
    periods.sort();
    if (metrics.length && periods.length) {
      body.push(el('div', { class: 'co-sub' }, 'Growth trends (% YoY)'));
      body.push(table(
        ['Period', ...metrics.map((m) => ({ label: m.replace(/_yoy$/, ''), num: true }))],
        periods.map((p) => [String(p).slice(0, 7),
          ...metrics.map((m) => {
            const v = e.growth_trends[m][p];
            if (v == null) return coIsNm(e.growth_not_meaningful, m, p) ? coNm() : null;
            return el('span', { class: clsPnl(v) }, fmtSigned(Number(v), 1) + '%');
          })])));
    }
  }
  const g = e.guidance;
  if (g && typeof g === 'object') {
    const cands = Array.isArray(g.candidates) ? g.candidates : [];
    const box = el('details', { class: 'co-disclosure' },
      el('summary', {}, '8-K guidance candidates (' + cands.length + ') — links to primary documents only'));
    const list = el('div', { class: 'co-disclosure-body' });
    if (g.note) list.appendChild(el('div', { class: 'co-note faint' }, String(g.note)));
    for (const cnd of cands.slice(0, 10)) {
      const row = el('div', { class: 'news-item' });
      if (cnd && cnd.url) {
        row.appendChild(el('a', { href: String(cnd.url), target: '_blank', rel: 'noopener noreferrer' },
          String(cnd.form || '8-K') + ' ' + String(cnd.filing_date || '')));
      } else {
        row.appendChild(document.createTextNode(String((cnd || {}).form || '8-K')));
      }
      if (cnd && cnd.excerpt) row.appendChild(el('div', { class: 'faint' }, coShort(cnd.excerpt, 240)));
      list.appendChild(row);
    }
    if (!cands.length) list.appendChild(el('div', { class: 'faint' }, 'no candidates in window'));
    box.appendChild(list);
    body.push(box);
  }
  body.push(coDisclosure('earnings notes', e.errors, e.notes));
  return coCard('Earnings', ...body);
}

/* Dividends card — ETF branch shows distributions + fund extras; company
   branch shows the distribution history (empty is reported honestly). */
function coDividendsCard(pkg) {
  const d = pkg.dividends;
  if (!d) return coCard('Dividends & distributions', emptyTable('dividends block unavailable'));
  const isEtf = pkg.quote_type === 'etf' || d.etf_extras != null;
  const body = [];
  const dists = Array.isArray(d.distributions) ? d.distributions : [];
  if (dists.length) {
    body.push(table(
      ['Ex-date', 'Amount'],
      dists.slice(-14).reverse().map((r) => [
        String((r || {}).ex_date || '—'),
        (r || {}).amount != null ? fmtNum(Number(r.amount), 4) : '—',
      ])));
  } else {
    body.push(emptyTable('no distributions in the available window'));
  }
  const at = d.annual_totals;
  if (at && typeof at === 'object' && Object.keys(at).length) {
    const years = Object.keys(at).sort();
    const partialYrs = new Set((d.partial_years || []).map(String));
    const bars = years.map((y) => ({ label: partialYrs.has(String(y)) ? y + '*' : y,
      value: at[y] != null ? Number(at[y]) : null }));
    const chart = opBarsSvg(bars, {
      w: 560, h: 200, aria: 'distributions per year',
      barFmt: (v) => fmtNum(v, 2), yFmt: (v) => fmtNum(v, 2),
    });
    if (chart) {
      body.push(el('div', { class: 'co-sub' }, 'Distributions per year'));
      body.push(el('div', { class: 'op-wrap' }, chart));
      if (partialYrs.size) body.push(el('div', { class: 'co-note faint' }, '* partial year (not wholly inside the data window)'));
    }
  }
  body.push(coStats([
    stat('Frequency', d.frequency || null),
    stat('Variable', d.variable_distributions != null ? (d.variable_distributions ? 'yes' : 'no') : null),
    /* payout ratio / FCF coverage are company measures: hidden for funds */
    isEtf ? null : stat('Payout ratio', d.payout_ratio != null ? fmtNum(Number(d.payout_ratio), 3) : null,
      d.payout_ratio == null ? 'not scoreable' : null),
    isEtf ? null : stat('Coverage', d.coverage != null ? fmtNum(Number(d.coverage), 2) : null),
    stat('CAGR', d.cagr != null ? fmtNum(Number(d.cagr), 1) + '%' : null,
      d.cagr != null ? 'full calendar years only' : null),
  ]));
  body.push(coDividendYearTable(d));
  if (d.upcoming && typeof d.upcoming === 'object') {
    const u = d.upcoming;
    if (u.ex_dividend_date || u.dividend_date || u.amount != null) {
      body.push(coStats([
        stat('Next ex-date', u.ex_dividend_date || null),
        stat('Next pay date', u.dividend_date || null),
        stat('Amount', u.amount != null ? fmtNum(Number(u.amount), 4) : null),
      ]));
    }
  }
  if (d.pay_date_source_note) body.push(el('div', { class: 'co-note faint' }, d.pay_date_source_note));
  const ex = d.etf_extras;
  if (ex && typeof ex === 'object') {
    /* category / family / legal type / assets live in the Fund overview card */
    body.push(el('div', { class: 'co-sub' }, 'Fund return'));
    body.push(coStats([
      (() => {
        const w = ex.total_return_proxy_window;
        return stat('Total return (proxy)', ex.total_return_proxy != null
          ? fmtNum(Number(ex.total_return_proxy) * 100, 1) + '%' : null,
          w ? w.start + ' → ' + w.end + ': ' + fmtUsd(Number(w.start_close), 2) + ' → ' + fmtUsd(Number(w.end_close), 2)
            + ' + ' + fmtUsd(Number(w.distributions), 2) + ' distributions; price-based, not NAV' : null);
      })(),
    ]));
    if (ex.nav_note) body.push(el('div', { class: 'co-note faint' }, 'NAV: ' + ex.nav_note));
    const th = Array.isArray(ex.top_holdings) ? ex.top_holdings : [];
    if (th.length) {
      body.push(el('div', { class: 'co-sub' }, 'Top holdings'));
      body.push(table(['Holding', '% of fund'], th.slice(0, 10).map((h) => [
        String((h || {}).name || '—'),
        (h || {}).pct != null ? fmtNum(Number(h.pct) * 100, 2) + '%' : '—',
      ])));
    }
    const sw = ex.sector_weightings;
    if (sw && typeof sw === 'object') {
      const entries = Object.entries(sw)
        .map(([k, v]) => ({ label: k.replace(/_/g, ' '), value: v != null ? Number(v) * 100 : null }))
        .sort((a, b) => (b.value || 0) - (a.value || 0))
        .slice(0, 8);
      const chart = opBarsSvg(entries, {
        w: 560, h: 210, aria: 'sector weightings by percent',
        barFmt: (v) => fmtNum(v, 1) + '%', yFmt: (v) => fmtNum(v, 0) + '%',
      });
      if (chart) {
        body.push(el('div', { class: 'co-sub' }, 'Sector weightings (%)'));
        body.push(el('div', { class: 'op-wrap' }, chart));
      }
    }
  }
  if (!isEtf && d.composition && typeof d.composition === 'object') {
    body.push(el('div', { class: 'co-note faint' },
      'Distribution composition: ordinary ' + (d.composition.ordinary == null ? 'n/a' : d.composition.ordinary)
      + ', return of capital ' + (d.composition.return_of_capital == null ? 'n/a' : d.composition.return_of_capital)
      + (d.composition.note ? ' — ' + d.composition.note : '')));
  }
  body.push(coDisclosure('dividends notes', d.errors, d.notes));
  return coCard(isEtf ? 'Dividends & fund profile' : 'Dividends & distributions', ...body);
}

/* Distributions per calendar year: total and YoY growth. Years not wholly
   inside the data window (server: partial_years) show "partial year" and
   are never used for growth. */
function coDividendYearTable(d) {
  const at = d.annual_totals;
  if (!at || typeof at !== 'object' || !Object.keys(at).length) return null;
  const partial = new Set((d.partial_years || []).map(String));
  const yoy = d.yoy_growth && typeof d.yoy_growth === 'object' ? d.yoy_growth : {};
  const rows = Object.keys(at).sort().reverse().map((y) => {
    const g = yoy[y];
    let growth = null;
    if (g != null) growth = el('span', { class: clsPnl(g) }, fmtSigned(Number(g), 1) + '%');
    else if (partial.has(String(y))) growth = el('span', { class: 'dim' }, 'partial year');
    return [String(y), at[y] != null ? fmtUsd(Number(at[y]), 4) : null, growth];
  });
  return el('div', {},
    el('div', { class: 'co-sub' }, 'Distributions by year'),
    table(['Year', { label: 'Total', num: true }, { label: 'YoY growth', num: true }], rows));
}

/* Fundamental score card: total + per-component bars. */
function coScoreCard(pkg) {
  const s = pkg.score;
  if (!s || typeof s !== 'object') return coCard('Fundamental score', emptyTable('score unavailable'));
  const total = s.total != null ? Number(s.total) : null;
  const cls = total == null ? '' : total >= 70 ? 'pos' : total >= 40 ? '' : 'neg';
  const body = [];
  body.push(el('div', { class: 'co-score-head' },
    el('div', { class: 'co-score-total ' + cls }, total == null ? '—' : fmtNum(total, 1)),
    el('div', {},
      el('div', { class: 'co-chiprow' },
        chip(String(s.methodology || 'unknown'), false),
        chip('rubric ' + String(s.rubric_version || '?'), false)),
      el('div', { class: 'co-score-bar' },
        el('div', {
          class: 'co-score-fill ' + cls,
          style: 'width:' + (total == null ? 0 : Math.max(0, Math.min(100, total))) + '%',
        })))));
  const comps = s.components && typeof s.components === 'object' ? s.components : null;
  if (comps && Object.keys(comps).length) {
    const rows = Object.entries(comps).map(([name, c]) => {
      const sc = c && c.score != null ? Number(c.score) : null;
      const missing = c && Array.isArray(c.missing) ? c.missing : [];
      const used = c && Array.isArray(c.inputs_used) ? c.inputs_used : [];
      return el('div', { class: 'co-comp' },
        el('div', { class: 'co-comp-name' }, name.replace(/_/g, ' ')),
        el('div', { class: 'co-comp-bar' },
          el('div', {
            class: 'co-comp-fill ' + (sc == null ? 'co-comp-na' : sc >= 70 ? 'pos' : sc >= 40 ? '' : 'neg'),
            style: 'width:' + (sc == null ? 0 : Math.max(0, Math.min(100, sc))) + '%',
          })),
        el('div', { class: 'co-comp-score ' + (sc == null ? 'faint' : clsPnl(sc - 50)) },
          sc == null ? 'n/a' : fmtNum(sc, 0)),
        el('div', { class: 'co-comp-meta faint' },
          used.length ? 'uses: ' + used.slice(0, 3).join(', ') : '',
          missing.length ? ' · missing: ' + missing.slice(0, 3).join(', ') : ''));
    });
    body.push(...rows);
  }
  if (Array.isArray(s.missing) && s.missing.length) {
    body.push(el('div', { class: 'co-note faint' },
      'components excluded from scoring: ' + s.missing.map((m) => String(m)).join(', ')));
  }
  if (s.weights_used && typeof s.weights_used === 'object' && Object.keys(s.weights_used).length) {
    const box = el('details', { class: 'co-disclosure' }, el('summary', {}, 'Component weights (renormalised)'));
    const list = el('div', { class: 'co-disclosure-body' });
    list.appendChild(table(['Component', { label: 'Weight', num: true }],
      Object.entries(s.weights_used).map(([k, wv]) =>
        [k.replace(/_/g, ' '), wv != null ? fmtNum(Number(wv) * 100, 1) + '%' : '—'])));
    box.appendChild(list);
    body.push(box);
  }
  body.push(coDisclosure('score notes', null, s.notes));
  return coCard('Fundamental score', ...body);
}

VIEWS.company = {
  title: 'Company Research',
  async render(c, param, query) {
    const host = el('div');
    c.innerHTML = ''; /* drop the router's "Loading <view>…" placeholder */
    c.appendChild(host);
    const initial = ((param || (query && query.symbol) || getStoredSym() || '')).trim().toUpperCase();
    host.appendChild(symbolBar(initial, (s) => {
      location.hash = '#/company/' + encodeURIComponent(s);
    }));
    const content = el('div');
    host.appendChild(content);
    if (!initial) {
      content.appendChild(el('div', { class: 'loading-box dim' }, 'Enter a symbol to load company research.'));
      return;
    }
    if (!CO_SYMBOL_RE.test(initial)) {
      content.appendChild(unavailable('Invalid symbol "' + initial + '" — use 1-12 letters/digits, dots or hyphens (e.g. AAPL, BRK.B).', null));
      return;
    }
    const sym = initial;
    setStoredSym(sym);
    content.innerHTML = '';
    content.appendChild(spinner('Loading company package for ' + sym + '…'));
    let pkg;
    try {
      pkg = await api('/company/' + encodeURIComponent(sym));
    } catch (e) {
      content.innerHTML = '';
      content.appendChild(unavailable(e.message || String(e), () => renderRoute()));
      return;
    }
    content.innerHTML = '';
    /* Header strip. */
    const prof = pkg.profile || {};
    const header = el('div', { class: 'co-header' },
      el('div', { class: 'co-header-title' },
        el('h2', {}, String(prof.name || sym) + ' ', el('span', { class: 'mono dim' }, sym)),
        el('div', { class: 'co-chiprow' },
          chip(String(pkg.quote_type || 'unknown'), false),
          pkg.as_of ? chip('as of ' + pkg.as_of, false) : null,
          pkg.generated_at_utc ? chip('generated ' + fmtUtc(pkg.generated_at_utc), false) : null,
          el('button', {
            class: 'btn btn-sm', type: 'button',
            onclick: () => { location.hash = '#/compare?symbols=' + encodeURIComponent(sym); },
          }, 'Compare…'))),
      pkg.source ? el('div', { class: 'source-label' }, 'source: ' + pkg.source) : null);
    content.appendChild(header);
    content.appendChild(coHeadline(pkg));
    const grid = el('div', { class: 'co-grid' });
    /* Sections the server marks not applicable (ETFs: statements, health,
       DCF, historical, SEC, earnings) collapse into one line — never cards
       full of "—" or 0 counts. */
    const na = new Set(Array.isArray(pkg.not_applicable) ? pkg.not_applicable : []);
    grid.appendChild(coScoreCard(pkg));
    grid.appendChild(coOverviewCard(pkg));
    if (!na.has('statements')) grid.appendChild(coStatementsCard(pkg));
    if (!na.has('health')) grid.appendChild(coHealthCard(pkg));
    grid.appendChild(coValuationCard(pkg, sym));
    if (!na.has('historical')) grid.appendChild(coHistoricalCard(pkg));
    if (!na.has('sec')) grid.appendChild(coSecCard(pkg));
    if (!na.has('earnings')) grid.appendChild(coEarningsCard(pkg));
    grid.appendChild(coDividendsCard(pkg));
    content.appendChild(grid);
    if (na.size) {
      const names = { statements: 'financial statements', health: 'financial health',
        dcf: 'DCF calculator', historical: 'historical valuation',
        sec: 'SEC filings, insiders & dilution', earnings: 'earnings' };
      content.appendChild(el('div', { class: 'co-note faint co-na-line' },
        'Not applicable to ' + (pkg.quote_type === 'etf' ? 'ETFs' : 'this instrument') + ': '
        + [...na].map((k) => names[k] || k).join(', ') + '.'));
    }
    content.appendChild(coPackageIssues(pkg));
  },
};

/* Headline tiles under the page title: price and, for ETFs and dividend
   payers, trailing yield (last year of distributions / price) and forward
   yield when the provider gives a forward rate. */
function coHeadline(pkg) {
  const v = pkg.valuation || {};
  const d = pkg.dividends || {};
  const tiles = [stat('Price', v.spot != null ? fmtUsd(Number(v.spot), 2) : null)];
  const pays = Array.isArray(d.distributions) && d.distributions.length > 0;
  if (pkg.quote_type === 'etf' || pays) {
    const b = d.trailing_yield_basis;
    tiles.push(stat('Trailing yield', d.trailing_yield != null ? fmtNum(Number(d.trailing_yield), 2) + '%' : null,
      b ? 'last ' + b.payments + ' distributions ' + fmtUsd(Number(b.amount), 2) + ' (' + b.from + ' – ' + b.to + ') / price'
        : (pays ? null : 'no distributions')));
    if (d.forward_yield != null) {
      tiles.push(stat('Forward yield', fmtNum(Number(d.forward_yield), 2) + '%', 'forward annual rate / price'));
    }
  }
  if (pkg.quote_type === 'etf') {
    const ex = d.etf_extras || {};
    tiles.push(stat('Category', ex.category || (pkg.profile || {}).category || null));
    tiles.push(stat('Holdings P/E', v.pe != null ? fmtNum(Number(v.pe), 1) : null, 'P/E of the fund\'s holdings'));
  }
  return el('div', { class: 'co-headline' }, coStats(tiles));
}

/* Overview/research card — profile + business summary. */
function coOverviewCard(pkg) {
  const p = pkg.profile || {};
  const isEtf = pkg.quote_type === 'etf';
  const ex = ((pkg.dividends || {}).etf_extras) || {};
  const body = [];
  body.push(coStats(isEtf ? [
    /* Funds have no sector/industry/employees: show the fund's category. */
    stat('Category', ex.category || p.category || null),
    stat('Fund family', ex.family || p.fund_family || null),
    stat('Legal type', ex.legal_type || null),
    stat('Total assets', ex.total_assets != null ? fmtUsdCompact(Number(ex.total_assets)) : null),
  ] : [
    stat('Sector', p.sector || null),
    stat('Industry', p.industry || null),
    stat('Employees', p.employees != null || p.fullTimeEmployees != null
      ? fmtInt(Number(p.employees != null ? p.employees : p.fullTimeEmployees)) : null),
    stat('Quote type', pkg.quote_type || null),
  ]));
  if (p.business_summary) {
    const txt = String(p.business_summary);
    if (txt.length > 280) {
      const box = el('details', { class: 'co-disclosure' }, el('summary', {}, 'Business summary'));
      box.appendChild(el('div', { class: 'co-disclosure-body' }, txt));
      body.push(box);
    } else {
      body.push(el('div', { class: 'co-note' }, txt));
    }
  }
  for (const key of ['segments', 'customer_concentration', 'competitive_positioning', 'research_signals']) {
    /* skip empty containers (e.g. research_signals {backlog: [], …}) */
    const val = p[key];
    const empty = val == null || (Array.isArray(val) && !val.length)
      || (typeof val === 'object' && !Array.isArray(val)
        && Object.values(val).every((x) => x == null || (Array.isArray(x) && !x.length)));
    if (!empty) {
      const box = el('details', { class: 'co-disclosure' }, el('summary', {}, key.replace(/_/g, ' ')));
      const list = el('div', { class: 'co-disclosure-body' });
      if (Array.isArray(p[key])) {
        for (const item of p[key]) list.appendChild(genericItem(item));
      } else if (typeof p[key] === 'object') {
        list.appendChild(quoteTable(p[key]));
      } else {
        list.appendChild(document.createTextNode(String(p[key])));
      }
      box.appendChild(list);
      body.push(box);
    }
  }
  if (pkg.quote_type !== 'etf') {
    body.push(el('div', { class: 'co-note' },
      'Revenue segments, customer concentration and competitive positioning: not yet available.'));
  }
  return coCard(isEtf ? 'Fund overview' : 'Company overview', ...body);
}

/* ============================================================================
   VIEW: Compare (v0.5 §5)
   #/compare?symbols=A,B[,C,D] — side-by-side core metrics from /api/compare.
   ========================================================================== */

const CO_CMP_COLS = [
  { key: 'score_total', label: 'Score', fmt: (v) => el('span', { class: v >= 70 ? 'pos' : v >= 40 ? '' : 'neg' }, fmtNum(v, 1)) },
  { key: 'quote_type', label: 'Type', fmt: (v) => chip(String(v || '—'), false) },
  { key: 'pe', label: 'P/E', fmt: (v) => fmtNum(v, 1) },
  { key: 'ps', label: 'P/S', fmt: (v) => fmtNum(v, 2) },
  { key: 'pb', label: 'P/B', fmt: (v) => fmtNum(v, 2) },
  { key: 'fcf_yield', label: 'FCF yield', fmt: (v) => fmtNum(v * 100, 2) + '%' },
  { key: 'revenue_growth', label: 'Rev growth', period: 'revenue_growth_period', fmt: (v) => fmtNum(v, 1) + '%' },
  { key: 'net_margin', label: 'Net margin', period: 'net_margin_period', fmt: (v) => fmtNum(v, 1) + '%' },
  { key: 'dividend_yield', label: 'Div yield', fmt: (v) => fmtNum(v, 2) + '%' },
  { key: 'distribution_stability', label: 'Dist. stability', na: true, fmt: (v) => (v ? 'yes' : 'no') },
];

/* One compare cell: value (+ its fiscal period), n/m, n/a or "—". */
function cmpCell(col, r) {
  const v = r[col.key];
  if ((r.not_applicable || []).includes(col.key)) return el('span', { class: 'dim' }, 'n/a');
  if (v == null) {
    if ((r.not_meaningful || []).includes(col.key)) {
      return col.period && r[col.period] ? el('span', {}, coNm(), ' ', el('span', { class: 'dim' }, r[col.period])) : coNm();
    }
    return col.na ? el('span', { class: 'dim' }, 'n/a') : '—';
  }
  let shown;
  try { shown = col.fmt(v); } catch (_) { shown = String(v); }
  return col.period && r[col.period] ? el('span', {}, shown, ' ', el('span', { class: 'dim' }, r[col.period])) : shown;
}

/* Compare errors & notes: one line per symbol, details per symbol. */
function cmpIssues(data) {
  const issues = data.issues || {};
  const syms = Object.keys(issues);
  if (!syms.length) return null;
  const nErr = syms.reduce((a, s) => a + (issues[s].errors || []).length, 0);
  const nNote = syms.reduce((a, s) => a + (issues[s].notes || []).length, 0);
  const box = el('details', { class: 'co-disclosure', open: nErr > 0 },
    el('summary', {}, 'Errors & notes: ' + (nErr ? nErr + ' error' + (nErr === 1 ? '' : 's') : 'no errors') +
      ' · ' + nNote + ' informational note' + (nNote === 1 ? '' : 's')));
  const body = el('div', { class: 'co-disclosure-body' });
  for (const s of syms) {
    const e = (issues[s].errors || []).length;
    const n = (issues[s].notes || []).length;
    body.appendChild(el('div', { class: 'co-sub' },
      s + ': ' + (e ? e + ' error' + (e === 1 ? '' : 's') : 'no errors') + ' · ' + n + ' note' + (n === 1 ? '' : 's')));
    body.appendChild(coPackageIssues(issues[s]));
  }
  box.appendChild(body);
  return box;
}

VIEWS.compare = {
  title: 'Compare',
  async render(c, param, query) {
    const host = el('div');
    c.innerHTML = ''; /* drop the router's "Loading <view>…" placeholder */
    c.appendChild(host);
    const fromQuery = ((query && query.symbols) || '').split(',').map((s) => s.trim().toUpperCase()).filter(Boolean);
    const initial = fromQuery.length ? fromQuery.join(', ') : getStoredSym();
    const input = el('input', {
      class: 'input', type: 'text', value: initial,
      placeholder: 'AAPL, MSFT, SCHD', spellcheck: 'false',
      style: 'text-transform:uppercase;min-width:220px',
    });
    const go = () => {
      const syms = [];
      for (const raw of input.value.split(',')) {
        const s = raw.trim().toUpperCase();
        if (!s) continue;
        if (!CO_SYMBOL_RE.test(s)) { toast('Invalid symbol: ' + s, 'warn'); return; }
        if (!syms.includes(s)) syms.push(s);
      }
      if (syms.length < 2 || syms.length > 4) {
        toast('Compare needs 2-4 distinct symbols', 'warn');
        return;
      }
      location.hash = '#/compare?symbols=' + encodeURIComponent(syms.join(','));
    };
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); go(); } });
    host.appendChild(el('div', { class: 'form-row' },
      el('div', { class: 'form-field' }, el('label', {}, 'Symbols (comma-separated, 2-4)'), input),
      el('button', { class: 'btn btn-primary', type: 'button', onclick: go }, 'Compare')));
    const content = el('div');
    host.appendChild(content);
    const syms = fromQuery;
    if (syms.length < 2) {
      content.appendChild(el('div', { class: 'loading-box dim' },
        'Enter 2-4 symbols (e.g. AAPL, MSFT) and press Compare.'));
      return;
    }
    content.appendChild(spinner('Comparing ' + syms.join(', ') + '…'));
    let data;
    try {
      data = await api('/compare?symbols=' + encodeURIComponent(syms.join(',')));
    } catch (e) {
      content.innerHTML = '';
      content.appendChild(unavailable(e.message || String(e), () => renderRoute()));
      return;
    }
    content.innerHTML = '';
    const rows = Array.isArray(data.rows) ? data.rows : [];
    if (!rows.length) {
      content.appendChild(unavailable('No comparison rows returned.', null));
    } else {
      const headers = [{ label: 'Symbol' }, ...CO_CMP_COLS.map((col) => ({ label: col.label, num: col.key !== 'quote_type' }))];
      const body = rows.map((r) => {
        const sym = String((r || {}).symbol || '?');
        return [
          el('a', { href: '#/company/' + encodeURIComponent(sym), class: 'mono' }, sym),
          ...CO_CMP_COLS.map((col) => cmpCell(col, r || {})),
        ];
      });
      content.appendChild(el('div', { class: 'co-note faint' },
        'Same figures as each company page. Revenue growth and net margin are for the fiscal year shown; ' +
        'dividend yield is trailing (last 4 distributions / price); FCF yield is free cash flow / market value.'));
      content.appendChild(table(headers, body));
    }
    const notes = cmpIssues(data);
    if (notes) content.appendChild(notes);
  },
};

/* ============================================================================
   VIEW: Portfolio Intelligence (v0.8 §5.3) — INTEL VIEW START
   Descriptive only: figures, as-of dates, sources, limitations and factual
   flags. A missing value renders "—" with its note, never 0.
   ============================================================================ */

function intelSrcText(sec, key) {
  if (!sec) return '';
  const src = sec.sources || {};
  const s = key && src[key] ? src[key] : Object.values(src).filter((v, i, a) => a.indexOf(v) === i).join(', ');
  return 'as of ' + (sec.as_of || '—') + (s ? ' · source: ' + s : '');
}

/* Stat tile whose as-of / source shows on hover (title) and on tap. */
function intelTile(label, value, sub, sec, srcKey, cls) {
  const missing = value == null || value === '' || value === '—';
  const tile = stat(label, missing ? '—' : value, sub, cls);
  const srcLine = intelSrcText(sec, srcKey);
  tile.setAttribute('title', srcLine);
  tile.setAttribute('tabindex', '0');
  const tip = el('div', { class: 'intel-src' }, srcLine);
  tile.appendChild(tip);
  tile.addEventListener('click', () => tip.classList.toggle('show'));
  return tile;
}

function intelPct(v, d = 2) {
  if (v == null || !isFinite(Number(v))) return '—';
  return fmtNum(v, d) + '%';
}

function intelNotes(list, cls) {
  return (list || []).map((n) => el('div', { class: 'co-note ' + (cls || '') }, String(n)));
}

/* Split a label into lines of at most n characters, at spaces where possible. */
function intelWrapLabel(s, n) {
  const out = [];
  let cur = '';
  String(s).split(' ').forEach((word) => {
    while (word.length > n) { if (cur) { out.push(cur); cur = ''; } out.push(word.slice(0, n)); word = word.slice(n); }
    if (!word) return;
    if (cur && (cur + ' ' + word).length > n) { out.push(cur); cur = word; } else cur = cur ? cur + ' ' + word : word;
  });
  if (cur) out.push(cur);
  return out.length ? out : [''];
}

/* "low – high"; one value when low == high; a single "—" when neither bound is known. */
function intelRange(lo, hi) {
  if (lo == null && hi == null) return '—';
  if (lo != null && hi != null && fmtUsd(lo) === fmtUsd(hi)) return fmtUsd(lo);
  return fmtUsd(lo) + ' – ' + fmtUsd(hi);
}

/* Horizontal bars (inline SVG, no Plotly). rows: [[label, pct|null]].
   0% rows are hidden; labels wrap (never truncated) and carry a <title>. */
function intelBars(rows) {
  rows = rows.filter(([, v]) => !(v != null && Number(v) === 0));
  const valid = rows.filter(([, v]) => v != null && isFinite(Number(v)));
  if (!valid.length) return el('div', { class: 'co-note faint' }, '—');
  const lineH = 13, padY = 9, labelW = 118, w = 360, chars = 18;
  const wrapped = rows.map(([label]) => intelWrapLabel(label, chars));
  let h = 6;
  wrapped.forEach((ls) => { h += ls.length * lineH + padY; });
  const max = Math.max(100, ...valid.map(([, v]) => Number(v)));
  const svg = opSvg('svg', { viewBox: '0 0 ' + w + ' ' + h, class: 'op-svg intel-bars', role: 'img',
    'aria-label': 'bars: ' + rows.map(([l, v]) => l + ' ' + intelPct(v)).join(', ') });
  let y = 4;
  rows.forEach(([label, v], i) => {
    const lines = wrapped[i], rowH = lines.length * lineH + padY;
    const g = opSvg('g', { class: 'intel-bar-row' });
    const tip = opSvg('title', {});
    tip.appendChild(document.createTextNode(String(label) + ' ' + intelPct(v)));
    g.appendChild(tip);
    const txt = opSvg('text', { x: 0, y: y + 14, class: 'intel-bar-label' });
    lines.forEach((ln, k) => {
      const ts = opSvg('tspan', { x: 0, dy: k ? lineH : 0 });
      ts.appendChild(document.createTextNode(ln));
      txt.appendChild(ts);
    });
    g.appendChild(txt);
    const mid = y + (rowH - 14) / 2;
    const bw = v == null ? 0 : Math.max(1, (Number(v) / max) * (w - labelW - 58));
    if (v != null) g.appendChild(opSvg('rect', { x: labelW, y: mid + 3, width: bw.toFixed(1), height: 14, class: 'intel-bar', rx: 2 }));
    g.appendChild(opSvgText(labelW + bw + 6, mid + 14, intelPct(v), { class: 'intel-bar-value' }));
    svg.appendChild(g);
    y += rowH;
  });
  return svg;
}

/* Growth of 100: portfolio vs benchmark (inline SVG line). */
function intelLine(dates, a, b, bLabel) {
  const pts = (arr) => (arr || []).map((v, i) => [i, v]).filter(([, v]) => v != null && isFinite(Number(v)));
  const pa = pts(a), pb = pts(b);
  if (pa.length < 2) return el('div', { class: 'co-note faint' }, '—');
  const w = 380, h = 210, padL = 40, padB = 22, padT = 8;
  const all = pa.concat(pb).map(([, v]) => Number(v));
  const lo = Math.min(...all), hi = Math.max(...all);
  const span = hi - lo || 1, n = Math.max(dates.length - 1, 1);
  const X = (i) => padL + (i / n) * (w - padL - 8);
  const Y = (v) => padT + (1 - (Number(v) - lo) / span) * (h - padT - padB);
  const path = (p) => p.map(([i, v], k) => (k ? 'L' : 'M') + X(i).toFixed(1) + ' ' + Y(v).toFixed(1)).join(' ');
  const svg = opSvg('svg', { viewBox: '0 0 ' + w + ' ' + h, class: 'op-svg intel-line', role: 'img',
    'aria-label': 'growth of 100: portfolio ' + fmtNum(pa[pa.length - 1][1], 2) + ', ' + bLabel + ' ' + (pb.length ? fmtNum(pb[pb.length - 1][1], 2) : '—') });
  [lo, (lo + hi) / 2, hi].forEach((v) => {
    svg.appendChild(opSvg('line', { x1: padL, x2: w - 8, y1: Y(v), y2: Y(v), class: 'intel-grid' }));
    svg.appendChild(opSvgText(2, Y(v) + 3, fmtNum(v, 1)));
  });
  svg.appendChild(opSvgText(padL, h - 6, dates[0] || ''));
  svg.appendChild(opSvgText(w - 70, h - 6, dates[dates.length - 1] || ''));
  if (pb.length > 1) svg.appendChild(opSvg('path', { d: path(pb), class: 'intel-line-bench' }));
  svg.appendChild(opSvg('path', { d: path(pa), class: 'intel-line-port' }));
  return svg;
}

function intelPanel(title, sec, ...body) {
  return el('div', { class: 'card intel-panel', dataset: { panel: title.toLowerCase() } },
    el('h3', {}, title), el('div', { class: 'source-label' }, intelSrcText(sec)), ...body);
}

function intelMissing(title, why) {
  return el('div', { class: 'card intel-panel', dataset: { panel: title.toLowerCase() } },
    el('h3', {}, title), el('div', { class: 'co-note' }, '— ' + (why || 'not available')));
}

function intelHeader(p) {
  const a = p.allocation || {};
  const times = (a.by_holding || []).map((r) => r.price_time_utc).filter(Boolean).sort();
  const ages = Object.values(p.package_cache_age_seconds || {});
  const age = ages.length ? Math.max(...ages) : null;
  const gens = ((p.quality || {}).holdings || []).map((h) => h.package_generated_at_utc).filter(Boolean).sort();
  const meta = el('div', { class: 'source-label intel-meta' },
    el('span', {}, el('span', { class: 'src-name' }, 'as of: '), p.as_of || '—'),
    el('span', {}, el('span', { class: 'src-name' }, 'quotes: '), times.length ? fmtUtc(times[times.length - 1]) : '—'),
    el('span', {}, el('span', { class: 'src-name' }, 'packages: '),
      (gens.length ? gens[0] : '—') + (age != null ? ' (cache ' + Math.round(age / 60) + ' min)' : '')),
    el('span', {}, el('span', { class: 'src-name' }, 'generated: '), fmtUtc(p.generated_at_utc)));
  const lim = p.limitations || [];
  const banner = lim.length ? el('div', { class: 'intel-banner', role: 'note' },
    el('div', { class: 'intel-banner-title' }, 'Limitations'),
    ...lim.map((x) => el('div', { class: 'intel-banner-item' }, x))) : null;
  return el('div', { class: 'intel-head' }, meta, banner);
}

function intelAllocation(a, state) {
  if (!a) return intelMissing('Allocation', 'section not computed');
  const holding = (a.by_holding || []).map((r) => [r.symbol, r.weight_pct]);
  const types = Object.entries(a.by_asset_type || {}).map(([k, v]) => [k, v]);
  const sectorsOf = () => Object.entries((state.look ? a.by_sector_lookthrough : a.by_sector_direct) || {});
  const sectorBox = el('div');
  const paintSectors = () => { sectorBox.innerHTML = ''; sectorBox.appendChild(intelBars(sectorsOf())); };
  const toggle = el('div', { class: 'co-chiprow' },
    chip('Direct', !state.look, () => { state.look = false; paintSectors(); refreshChips(); }),
    chip('Look-through', state.look, () => { state.look = true; paintSectors(); refreshChips(); }));
  function refreshChips() {
    const cs = toggle.children;
    cs[0].className = 'chip' + (!state.look ? ' active' : '');
    cs[1].className = 'chip' + (state.look ? ' active' : '');
  }
  paintSectors();
  return intelPanel('Allocation', a,
    el('div', { class: 'grid grid-4' },
      intelTile('Total value', a.total_value == null ? null : fmtUsd(a.total_value),
        a.total_value == null ? 'partial: see note' : null, a, 'market_value'),
      intelTile('Coverage', intelPct(a.coverage_pct, 1), null, a, 'market_value')),
    el('div', { class: 'section-title' }, 'By holding'), intelBars(holding),
    el('div', { class: 'section-title' }, 'By asset type'), intelBars(types),
    el('div', { class: 'section-title' }, 'By sector'), toggle, sectorBox,
    ...intelNotes(a.notes));
}

function intelLookthrough(a) {
  const lt = (a || {}).lookthrough;
  if (!lt) return intelMissing('Look-through stocks', 'no look-through data');
  const via = (s) => (s.via || []).map((v) => v.etf + ' ' + intelPct(v.pct_of_portfolio)).join(', ') || '—';
  const all = lt.stocks || [];
  const rows = all.filter((s) => (s.kind || 'stock') === 'stock').map((s) => [
    el('b', {}, s.symbol), s.name || '—',
    el('span', { class: 'mono' }, intelPct(s.effective_pct)),
    el('span', { class: 'mono' }, intelPct(s.direct_pct)),
    via(s),
    s.overlap ? el('span', { class: 'chip co-flag', title: 'held directly and via a fund, or via two or more funds' }, '◆ overlap') : '']);
  const funds = all.filter((s) => s.kind === 'fund').map((s) => [
    el('b', {}, s.symbol), s.name || '—', 'fund',
    el('span', { class: 'mono' }, intelPct(s.effective_pct)),
    via(s), el('span', { class: 'co-note intel-wrap' }, s.note || 'nested fund, not looked through')]);
  return intelPanel('Look-through stocks', a,
    el('div', { class: 'co-note' }, lt.lower_bound_note || ''),
    rows.length ? table(['Symbol', 'Name', { label: 'Effective %', num: true }, { label: 'Direct %', num: true }, 'Via', 'Overlap'], rows)
      : el('div', { class: 'co-note' }, 'No stocks disclosed.'),
    funds.length ? el('div', { class: 'section-title', dataset: { group: 'nested-funds' } }, 'Nested funds (not looked through)') : null,
    funds.length ? table(['Symbol', 'Name', 'Type', { label: '% of portfolio', num: true }, 'Via', 'Note'], funds) : null,
    el('div', { class: 'co-note' }, 'Fund value beyond disclosed holdings: ' + intelPct(lt.undisclosed_pct) + ' of portfolio'
      + ((lt.funds_without_holdings || []).length ? ' · no holdings disclosed: ' + lt.funds_without_holdings.join(', ') : '')));
}

function intelConcentration(c) {
  if (!c) return intelMissing('Concentration', 'section not computed');
  const lg = c.largest || {}, ms = c.max_single_stock_lookthrough || {}, mx = c.max_sector_lookthrough || {};
  return intelPanel('Concentration', c,
    el('div', { class: 'grid grid-4' },
      intelTile('Largest position', c.largest ? intelPct(lg.weight_pct, 1) : null, lg.symbol || null, c, 'weights'),
      intelTile('Top 3', intelPct(c.top3_pct, 1), null, c, 'weights'),
      intelTile('HHI', c.hhi == null ? null : fmtNum(c.hhi, 3), c.hhi_points == null ? null : fmtInt(c.hhi_points) + ' points', c, 'hhi'),
      intelTile('Effective holdings', c.effective_holdings == null ? null : fmtNum(c.effective_holdings, 2), null, c, 'hhi'),
      intelTile('Look-through HHI', c.lookthrough_hhi == null ? null : fmtNum(c.lookthrough_hhi, 3), null, c, 'lookthrough'),
      intelTile('Largest stock (look-through)', c.max_single_stock_lookthrough ? intelPct(ms.effective_pct, 1) : null,
        ms.symbol ? ms.symbol + ' · lower bound' : null, c, 'lookthrough'),
      intelTile('Largest sector (look-through)', c.max_sector_lookthrough ? intelPct(mx.pct, 1) : null, mx.sector || null, c, 'lookthrough')),
    el('div', { class: 'section-title' }, 'Flags'),
    (c.flags || []).length
      ? el('div', { class: 'intel-flags' }, ...c.flags.map((f) => el('div', { class: 'chip co-flag intel-flag' }, '⚑ ' + f.text)))
      : el('div', { class: 'co-note' }, 'No metric above its threshold.'),
    ...intelNotes(c.notes));
}

function intelIncome(i) {
  if (!i) return intelMissing('Income', 'section not computed');
  const tr = i.ttm_recorded || {}, tm = i.ttm_market || {}, fw = i.forward || {}, y = i.yield_on_cost_pct || {};
  const rocRows = (i.by_holding || []).filter((r) => r.roc_status).map((r) => [
    el('b', {}, r.symbol), r.roc_status === 'recorded' ? 'recorded in the ledger' : 'unknown',
    el('span', { class: 'co-note intel-wrap' }, (r.notes || []).filter((n) => n.indexOf('Return-of-capital') === 0).join(' ') || '—')]);
  const rows = (i.by_holding || []).map((r) => [
    el('b', {}, r.symbol), r.frequency || '—', r.variable ? 'variable' : (r.frequency ? 'stable' : '—'),
    el('span', { class: 'mono' }, fmtUsd(r.forward_point)),
    el('span', { class: 'mono' }, r.variable ? intelRange(r.forward_low, r.forward_high) : '—'),
    el('span', { class: 'mono' }, fmtUsd(r.ttm_market)), el('span', { class: 'mono' }, fmtUsd(r.ttm_recorded)),
    el('span', { class: 'mono' }, intelPct(r.yoc_forward_pct)), el('span', { class: 'mono' }, intelPct(r.current_yield_pct)),
    el('span', { class: 'co-note intel-wrap' }, (r.notes || []).filter((n) => n.indexOf('Return-of-capital') !== 0).join(' · ') || '')]);
  const cal = (i.calendar || []).map((x) => [el('b', {}, x.symbol), x.ex_date || 'not announced',
    x.pay_date || '—', x.source || '—']);
  return intelPanel('Income', i,
    el('div', { class: 'grid grid-4' },
      intelTile('TTM recorded (ledger)', fmtUsd(tr.total),
        tr.window ? tr.window.from + ' → ' + tr.window.to : null, i, 'ttm_recorded'),
      intelTile('TTM from market data', fmtUsd(tm.total), 'coverage ' + intelPct(tm.coverage_pct, 1)
        + (tm.counts_from ? ' · only ex-dates on/after the opening date ' + tm.counts_from + ' count' : ''), i, 'ttm_market'),
      intelTile('Forward estimate', fmtUsd(fw.point),
        fw.point == null ? null : 'range ' + intelRange(fw.low, fw.high) + ' · coverage ' + intelPct(fw.coverage_pct, 1), i, 'forward'),
      intelTile('Yield on cost', intelPct(y.forward), 'TTM market ' + intelPct(y.ttm_market)
        + ' · coverage ' + intelPct((y.coverage_pct || {}).forward, 1) + ' of cost'
        + (((y.excluded || {}).forward || []).length
          ? ' · excluded: ' + y.excluded.forward.map((e) => e.symbol + ' (' + e.reason + ')').join(', ') : ''),
        i, 'yield_on_cost')),
    el('div', { class: 'section-title' }, 'Return of capital'),
    el('div', { class: 'grid grid-4' },
      intelTile('Ordinary (ledger)', fmtUsd(tr.ordinary), null, i, 'ttm_recorded'),
      intelTile('Return of capital (ledger)', fmtUsd(tr.return_of_capital), null, i, 'ttm_recorded'),
      intelTile('Unclassified (ledger)', fmtUsd(tr.unknown), null, i, 'ttm_recorded')),
    rocRows.length ? table(['Symbol', 'ROC status', 'Note'], rocRows) : null,
    el('div', { class: 'section-title' }, 'By holding'),
    table(['Symbol', 'Frequency', 'Pattern', { label: 'Forward', num: true }, { label: 'Range', num: true },
      { label: 'TTM market', num: true }, { label: 'TTM recorded', num: true }, { label: 'YoC', num: true },
      { label: 'Current yield', num: true }, 'Notes'], rows),
    el('div', { class: 'section-title' }, 'Ex-date calendar'),
    cal.length ? table(['Symbol', 'Ex-date', 'Pay date', 'Source'], cal) : el('div', { class: 'co-note' }, '—'),
    ...intelNotes(i.notes));
}

function intelPerformance(pf) {
  if (!pf) return intelMissing('Performance', 'section not computed');
  const w = pf.window || {}, p = pf.portfolio || {}, b = pf.benchmark || {}, s = pf.series || {};
  const lim = (pf.limitations || []).length
    ? el('div', { class: 'intel-banner', role: 'note' }, ...pf.limitations.map((x) => el('div', { class: 'intel-banner-item' }, x)))
    : null;
  return intelPanel('Performance', pf, lim,
    el('div', { class: 'co-note' }, 'Window: ' + (w.start || '—') + ' → ' + (w.end || '—')
      + (w.trading_days ? ' (' + w.trading_days + ' trading days)' : '')),
    el('div', { class: 'grid grid-4' },
      intelTile('Time-weighted return', p.twr_pct == null ? null : fmtPct(p.twr_pct),
        p.twr_annualized_pct == null ? null : 'annualized ' + fmtPct(p.twr_annualized_pct), pf, 'closes', clsPnl(p.twr_pct)),
      intelTile((b.symbol || 'SPY') + ' return', b.twr_pct == null ? null : fmtPct(b.twr_pct),
        b.twr_annualized_pct == null ? null : 'annualized ' + fmtPct(b.twr_annualized_pct), pf, 'benchmark', clsPnl(b.twr_pct)),
      intelTile('Difference', pf.difference_pct_points == null ? null : fmtSigned(pf.difference_pct_points) + ' pts', null, pf, 'benchmark'),
      intelTile('Dollar gain', p.dollar_gain == null ? null : fmtUsdSigned(p.dollar_gain), 'as on the Portfolio page', pf, 'dollar_gain', clsPnl(p.dollar_gain)),
      intelTile('Same flows in ' + (b.symbol || 'SPY'), b.same_flows_value == null ? null : fmtUsd(b.same_flows_value),
        b.same_flows_gain == null ? null : 'gain ' + fmtUsdSigned(b.same_flows_gain), pf, 'benchmark'),
      intelTile('Distributions received', fmtUsd(p.distributions_received), null, pf, 'distributions')),
    el('div', { class: 'section-title' }, 'Growth of 100'),
    intelLine(s.dates || [], s.portfolio_index, s.benchmark_index, b.symbol || 'SPY'),
    el('div', { class: 'intel-legend' }, el('span', { class: 'intel-key port' }, 'Portfolio'),
      el('span', { class: 'intel-key bench' }, b.symbol || 'SPY')),
    ...intelNotes(pf.notes));
}

function intelCorrCell(v) {
  if (v == null) return el('span', { class: 'mono faint' }, '—');
  const a = Math.min(1, Math.abs(Number(v)));
  const rgb = Number(v) >= 0 ? '72,149,239' : '230,90,90';
  return el('span', { class: 'mono intel-corr', style: 'background:rgba(' + rgb + ',' + (0.12 + 0.6 * a).toFixed(2) + ')' }, fmtNum(v, 2));
}

function intelRisk(k) {
  if (!k) return intelMissing('Risk', 'section not computed');
  const dd = k.max_drawdown || {}, wm = k.worst_month || {}, wq = k.worst_quarter || {}, w = k.window || {};
  const cr = k.correlation || {}, syms = cr.symbols || [];
  const wide = typeof window !== 'undefined' && window.matchMedia && window.matchMedia('(min-width: 900px)').matches;
  const corr = syms.length ? el('details', { class: 'collapse intel-corr-wrap', open: wide },
    el('summary', {}, 'Correlation matrix (' + syms.length + ' holdings, ≥ ' + (cr.min_overlap || 60) + ' overlapping days)'),
    table(['', ...syms], syms.map((s, i) => [el('b', {}, s), ...((cr.matrix || [])[i] || []).map(intelCorrCell)]))) : null;
  return intelPanel('Risk', k,
    el('div', { class: 'co-note', dataset: { role: 'risk-window' } }, 'Lookback ' + (k.lookback || '—') + ' · window ' + (w.start || '—') + ' → ' + (w.end || '—')
      + ((w.limited_by || []).length ? ' · window starts ' + w.start + ': limited by ' + w.limited_by.join(', ') + ' history' : '')),
    el('div', { class: 'grid grid-4' },
      intelTile('Volatility (annual)', intelPct(k.volatility_annual_pct), null, k, 'returns'),
      intelTile('Beta vs SPY', k.beta_vs_spy == null ? null : fmtNum(k.beta_vs_spy, 2), null, k, 'benchmark'),
      intelTile('Max drawdown', dd.pct == null ? null : fmtPct(dd.pct),
        dd.peak ? dd.peak + ' → ' + dd.trough + ' · recovered ' + (dd.recovery || '—') : null, k, 'returns', 'neg'),
      intelTile('Worst month', wm.return_pct == null ? null : fmtPct(wm.return_pct), wm.period || null, k, 'returns'),
      intelTile('Worst quarter', wq.return_pct == null ? null : fmtPct(wq.return_pct), wq.period || null, k, 'returns')),
    (k.excluded || []).length ? el('div', { class: 'co-note' }, 'Excluded: '
      + k.excluded.map((e) => e.symbol + ' (' + e.reason + ')').join('; ')) : null,
    corr, el('div', { class: 'co-note faint' }, k.method || ''), ...intelNotes(k.notes));
}

function intelQuality(q) {
  if (!q) return intelMissing('Quality', 'section not computed');
  const meth = Object.entries(q.by_methodology || {}).map(([m, v]) =>
    intelTile(m, v.weighted_score == null ? null : fmtNum(v.weighted_score, 1), 'coverage ' + intelPct(v.coverage_pct, 1), q, 'score'));
  const rows = (q.holdings || []).map((h) => [el('b', {}, h.symbol),
    el('span', { class: 'mono' }, h.score == null ? '—' : fmtNum(h.score, 1)), h.methodology || '—',
    el('span', { class: 'mono' }, intelPct(h.weight_pct)), h.package_generated_at_utc || '—', h.reason || '']);
  return intelPanel('Quality', q,
    el('div', { class: 'grid grid-4' },
      intelTile('Weighted score', q.weighted_score == null ? null : fmtNum(q.weighted_score, 1),
        'coverage ' + intelPct(q.coverage_pct, 1), q, 'score'), ...meth),
    table(['Symbol', { label: 'Score', num: true }, 'Method', { label: 'Weight', num: true }, 'Package', 'Note'], rows),
    el('div', { class: 'section-title' }, 'Distress flags'),
    (q.distress || []).length
      ? el('div', { class: 'intel-flags' }, ...q.distress.map((d) => el('div', { class: 'co-chiprow' }, el('b', {}, d.symbol),
        ...d.flags.map((f) => el('span', { class: 'chip co-flag' }, '⚠ ' + f)),
        el('span', { class: 'faint' }, 'period ' + (d.as_of_period || '—')))))
      : el('div', { class: 'co-note' }, 'None listed.'),
    ...intelNotes(q.notes));
}

/* Paint the whole payload (pure DOM; used by the view and the JS tests). */
function paintIntel(host, p, state) {
  host.innerHTML = '';
  state = state || { look: false };
  host.appendChild(intelHeader(p));
  if (!p.holdings_count) {
    host.appendChild(el('div', { class: 'loading-box dim' }, 'No holdings in the portfolio.'));
    return host;
  }
  host.appendChild(intelAllocation(p.allocation, state));
  host.appendChild(intelLookthrough(p.allocation));
  host.appendChild(intelConcentration(p.concentration));
  host.appendChild(intelIncome(p.income));
  host.appendChild(intelPerformance(p.performance));
  host.appendChild(intelRisk(p.risk));
  host.appendChild(intelQuality(p.quality));
  if ((p.errors || []).length) {
    host.appendChild(el('details', { class: 'collapse' }, el('summary', {}, 'Data errors (' + p.errors.length + ')'),
      ...intelNotes(p.errors, 'co-err')));
  }
  return host;
}

VIEWS.intel = {
  title: 'Intelligence',
  async render(c, _param, query) {
    const q = query || {};
    const lookback = ['1y', '3y', '5y'].includes(q.lookback) ? q.lookback : '3y';
    const start = /^\d{4}-\d{2}-\d{2}$/.test(q.start || '') ? q.start : '';
    const lb = selectEl(['1y', '3y', '5y'], lookback, { 'aria-label': 'Risk lookback' });
    const st = el('input', { class: 'input', type: 'date', value: start, 'aria-label': 'Performance start' });
    const go = () => {
      const parts = ['lookback=' + lb.value];
      if (st.value) parts.push('start=' + st.value);
      location.hash = '#/intel?' + parts.join('&');
    };
    const controls = el('div', { class: 'form-row' },
      el('div', { class: 'form-field' }, el('label', {}, 'Risk lookback'), lb),
      el('div', { class: 'form-field' }, el('label', {}, 'Performance from'), st),
      el('button', { class: 'btn btn-primary', type: 'button', onclick: go }, 'Refresh'));
    const host = el('div', { class: 'intel' });
    c.innerHTML = '';
    c.appendChild(controls);
    c.appendChild(host);
    host.appendChild(spinner('Composing portfolio intelligence…'));
    const qs = '?lookback=' + encodeURIComponent(lookback) + (start ? '&start=' + encodeURIComponent(start) : '');
    const p = await api('/portfolio/intelligence' + qs);
    paintIntel(host, p, { look: false });
  },
};
/* INTEL VIEW END */

/* ============================== Boot ===================================== */

/* Shell-only service worker (see /sw.js: never caches /api/). Browsers allow
   it only in a secure context (HTTPS or localhost); over plain HTTP this is
   a no-op and the site still works as a normal page. */
function registerShellWorker() {
  if (!('serviceWorker' in navigator) || !window.isSecureContext) return;
  navigator.serviceWorker.register('/sw.js').catch(() => {});
}

function boot() {
  registerShellWorker();
  buildNav();
  initLogin();
  window.addEventListener('hashchange', renderRoute);
  window.addEventListener('hashchange', checkSchwab);
  if (!location.hash) {
    location.replace('#/market'); // fires hashchange → renderRoute
  } else {
    renderRoute();
  }
  checkHealth();
  setInterval(checkHealth, 60000);
  checkSchwab();
  setInterval(checkSchwab, 300000);
}

if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
else boot();
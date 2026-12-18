'use strict';

/* ============================================================================
   StockLens Mission Control — vanilla JS SPA
   - Hash routing: #/market #/chart #/analyze #/portfolio #/dividends #/screen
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
  if (a >= 1e9) return (n / 1e9).toFixed(2) + 'B';
  if (a >= 1e6) return (n / 1e6).toFixed(2) + 'M';
  if (a >= 1e3) return (n / 1e3).toFixed(1) + 'K';
  return fmtNum(n, 0);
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

/* Data-source + as-of label built from payload fields (source, fetched_at_utc,
   as_of_utc, staleness). Renders nothing-but-dashes if fields are missing. */
function sourceLabel(obj, extraStaleness) {
  if (!obj) return el('div');
  const bits = [];
  if (obj.source) bits.push(el('span', {}, el('span', { class: 'src-name' }, 'source: '), String(obj.source)));
  const ts = obj.fetched_at_utc || obj.as_of_utc;
  if (ts) bits.push(el('span', {}, el('span', { class: 'src-name' }, 'as of: '), fmtUtc(ts)));
  const st = extraStaleness || obj.staleness;
  if (st) bits.push(stalenessBadge(st));
  return el('div', { class: 'source-label' }, ...bits);
}

/* Generic table: headers = [{label,num,cls}|string]; rows = arrays of cells.
   Cells may be raw values (wrapped in <td>) or pre-built nodes. */
function table(headers, rows) {
  const hs = headers.map((h) => (typeof h === 'string' ? { label: h } : h));
  const thead = el('thead', {}, el('tr', {}, hs.map((h) => el('th', { class: h.num ? 'num' : '' }, h.label))));
  const tbody = el('tbody', {}, rows.map((r) => el('tr', {}, r.map((c, i) => {
    if (c && c.nodeType) return el('td', { class: hs[i] && hs[i].num ? 'num' : '' }, c);
    const cls = [hs[i] && hs[i].num ? 'num' : '', hs[i] && hs[i].cls ? hs[i].cls : ''].filter(Boolean).join(' ');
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
    el('div', { class: 'value' + (valueCls ? ' ' + valueCls : '') }, value == null ? '—' : value),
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

async function checkHealth() {
  const dot = $('#health-dot');
  const dotM = $('#health-dot-m');
  const txt = $('#health-text');
  const txtM = $('#health-text-m');
  try {
    const h = await api('/health');
    const label = 'v' + (h.version || '?') + (h.time_utc ? ' · ' + fmtUtc(h.time_utc) : '');
    dot.className = 'health-dot ok';
    txt.textContent = label;
    if (dotM) { dotM.className = 'health-dot ok'; txtM.textContent = 'v' + (h.version || '?'); }
  } catch (e) {
    if (e.auth) { txt.textContent = 'sign in required'; return; }
    dot.className = 'health-dot bad';
    txt.textContent = 'offline';
    if (dotM) { dotM.className = 'health-dot bad'; txtM.textContent = 'offline'; }
  }
}

/* ============================== Navigation =============================== */

let marketMode = 'cards'; // persisted across re-renders of the Market view

const NAV = [
  ['market', '📊', 'Market'],
  ['chart', '📈', 'Chart'],
  ['analyze', '🔬', 'Analyze'],
  ['ta', '📐', 'TA Dashboard'],
  ['portfolio', '💼', 'Portfolio'],
  ['dividends', '💰', 'Dividends'],
  ['screen', '🔎', 'Screener'],
  ['options', '🎛️', 'Options'],
  ['fundamentals', '📑', 'Fundamentals'],
  ['sec', '📰', 'SEC & News'],
  ['alerts', '🔔', 'Alerts'],
  ['ai', '🤖', 'AI Analyst'],
];

function buildNav() {
  for (const [id, ico, label] of NAV) {
    const mk = (container, cls) => el('a', {
      class: 'nav-item ' + (cls || ''), href: '#/' + id, dataset: { nav: id },
      title: label,
    }, el('span', { class: 'nav-ico' }, ico), el('span', {}, label));
    $('#nav-desktop').appendChild(mk(null));
    $('#nav-mobile').appendChild(mk(null));
  }
  // mobile health mirror in topbar
  $('#topbar-meta').appendChild(
    el('span', { id: 'health-dot-m', class: 'health-dot', title: 'Backend health' }),
    el('span', { id: 'health-text-m' }, ''));
}

function setActiveNav(name) {
  document.querySelectorAll('.nav-item').forEach((a) => {
    const on = a.dataset.nav === name;
    a.classList.toggle('active', on);
    if (on && a.parentElement && a.parentElement.id === 'nav-mobile') {
      const nav = a.parentElement;
      nav.scrollTo({ left: a.offsetLeft - nav.clientWidth / 2 + a.offsetWidth / 2, behavior: 'smooth' });
    }
  });
}

function parseRoute() {
  const hraw = (location.hash || '').replace(/^#\/?/, '');
  const parts = hraw.split('/').filter(Boolean);
  const name = (parts[0] || 'market').toLowerCase();
  return { name: VIEWS[name] ? name : 'market', param: parts[1] ? decodeURIComponent(parts[1]) : null };
}

let currentRoute = { name: 'market', param: null };

async function renderRoute() {
  const { name, param } = parseRoute();
  currentRoute = { name, param };
  const view = VIEWS[name];
  $('#view-title').textContent = view.title;
  document.title = view.title + ' · StockLens';
  setActiveNav(name);
  const c = $('#view');
  c.innerHTML = '';
  c.appendChild(spinner('Loading ' + view.title + '…'));
  try {
    await view.render(c, param);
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
           { label: 'Feed' }, { label: 'Source' }],
          wl.map((w) => [
            el('span', { class: 'sym', style: 'cursor:pointer', onclick: () => { location.hash = '#/chart/' + encodeURIComponent(w.symbol); } }, w.symbol || '—'),
            el('span', { class: clsPnl(w.change) }, fmtNum(w.price)),
            el('span', { class: clsPnl(w.change) }, fmtSigned(w.change)),
            el('span', { class: clsPnl(w.change_pct) }, fmtPct(w.change_pct)),
            fmtNum(w.day_low), fmtNum(w.day_high), fmtCompact(w.volume),
            stalenessBadge(w.staleness),
            w.source || '—',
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
          const feeds = [['Yahoo', q && q.yahoo], ['Finnhub', q && q.finnhub]];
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
        w.source ? el('div', { class: 'wc-meta' }, el('span', {}, 'src: ' + w.source)) : null,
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

const CHART_TIMEFRAMES = ['1d', '1wk', '1h', '15m', '5m', '1m'];
const CHART_PERIODS = ['1mo', '3mo', '6mo', '1y', '2y', '5y'];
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
      const tfSel = selectEl(CHART_TIMEFRAMES, state.timeframe, { onchange: (e) => { state.timeframe = e.target.value; load(); } });
      const perSel = selectEl(CHART_PERIODS, state.period, { onchange: (e) => { state.period = e.target.value; load(); } });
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
        window.Plotly.newPlot(chartBox, fig.data, fig.layout || {}, { responsive: true, displaylogo: false });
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
      let p;
      try { p = await api('/portfolio'); }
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
        stat('Invested', fmtNum(t.invested)),
        stat('Market value', fmtNum(t.market_value)),
        stat('Unrealized P&L', fmtNum(t.unrealized_pnl), null, clsPnl(t.unrealized_pnl)),
        stat('Realized P&L', fmtNum(t.realized_pnl), null, clsPnl(t.realized_pnl)),
        stat('Dividends', fmtNum(t.dividends_total)),
        stat('ROC returned', fmtNum(t.roc_total)),
        stat('Total return', fmtNum(t.total_return), null, clsPnl(t.total_return)),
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
           { label: 'Return %', num: true }, { label: 'Dividends', num: true }, { label: 'Yield %', num: true }, { label: 'Realized', num: true }],
          syms.map((sym) => {
            const x = pos[sym] || {};
            return [
              el('span', { class: 'sym', style: 'cursor:pointer', onclick: () => { location.hash = '#/analyze/' + encodeURIComponent(sym); } }, sym),
              fmtNum(x.shares, 2), fmtNum(x.avg_cost), fmtNum(x.market_value),
              el('span', { class: clsPnl(x.unrealized_pnl) }, fmtNum(x.unrealized_pnl)),
              el('span', { class: clsPnl(x.total_pnl) }, fmtNum(x.total_pnl)),
              el('span', { class: clsPnl(x.total_return_pct) }, x.total_return_pct == null ? '—' : fmtNum(x.total_return_pct) + '%'),
              fmtNum(x.dividends_received),
              x.income_yield_pct == null ? '—' : fmtNum(x.income_yield_pct) + '%',
              el('span', { class: clsPnl(x.realized_pnl) }, fmtNum(x.realized_pnl)),
            ];
          })));
      }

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

    function importCard(onDone) {
      const fileIn = el('input', { type: 'file', accept: '.csv,text/csv', class: 'input', style: 'padding:6px' });
      const out = el('div');
      return el('div', { class: 'card' },
        el('div', { class: 'info-banner' }, 'Expected CSV columns: date,symbol,tx_type,quantity,price,fees,note'),
        el('div', { class: 'form-row' }, fileIn,
          el('button', {
            class: 'btn', type: 'button',
            onclick: async (e) => {
              const btn = e.currentTarget;
              const f = fileIn.files && fileIn.files[0];
              if (!f) { toast('Choose a CSV file first', 'warn'); return; }
              btn.disabled = true;
              out.innerHTML = '';
              out.appendChild(spinner('Importing…'));
              try {
                const fd = new FormData();
                fd.append('file', f);
                const r = await api('/portfolio/import', { method: 'POST', body: fd });
                out.innerHTML = '';
                toast('Imported ' + (r.imported != null ? r.imported : '?') + ', skipped ' + (r.skipped != null ? r.skipped : '?'), 'success');
                if (Array.isArray(r.errors) && r.errors.length) {
                  out.appendChild(el('div', { class: 'warn-banner' },
                    el('b', {}, r.errors.length + ' row error(s):'),
                    el('div', { style: 'margin-top:6px' }, ...r.errors.slice(0, 20).map((x) => el('div', {}, String(x))))));
                }
                onDone();
              } catch (err) {
                out.innerHTML = '';
                if (!err.auth) {
                  out.appendChild(el('div', { class: 'error-banner' }, 'Import failed: ' + err.message));
                  toast('Import failed: ' + err.message, 'error');
                }
              } finally { btn.disabled = false; }
            },
          }, 'Import CSV')),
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
           { label: 'Projected annual income', num: true }, { label: 'Yield %', num: true }, { label: 'Basis' }],
          syms.map((sym) => {
            const x = proj[sym] || {};
            return [
              el('span', { class: 'sym' }, sym),
              fmtNum(x.shares, 2),
              fmtNum(x.last_div_per_share, 4),
              el('b', {}, fmtNum(x.projected_annual_income)),
              x.yield_pct == null ? '—' : fmtNum(x.yield_pct) + '%',
              el('span', { class: 'faint', style: 'font-size:11px;white-space:normal' }, x.basis || 'estimate'),
            ];
          })));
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
   VIEW: Options
   ============================================================================ */

VIEWS.options = {
  title: 'Options Chain',
  async render(c, param) {
    const state = { symbol: (param || getStoredSym() || '').toUpperCase(), expiry: null, side: 'calls' };
    const bar = symbolBar(state.symbol, (s) => { state.symbol = s; state.expiry = null; load(); });
    const results = el('div');
    c.innerHTML = '';
    c.appendChild(bar);
    c.appendChild(results);

    async function load() {
      results.innerHTML = '';
      results.appendChild(spinner('Loading options chain for ' + state.symbol + '…'));
      const qs = state.expiry ? '?expiry=' + encodeURIComponent(state.expiry) : '';
      let d;
      try { d = await api('/options/' + encodeURIComponent(state.symbol) + qs); }
      catch (e) {
        results.innerHTML = '';
        if (e.auth) return;
        results.appendChild(unavailable(e.message, load));
        return;
      }
      results.innerHTML = '';
      render(d);
    }

    function render(d) {
      const chain = d.chain || {};
      const an = d.analysis || {};

      /* warning banners */
      if (Array.isArray(chain.errors) && chain.errors.length) {
        results.appendChild(el('div', { class: 'error-banner' },
          el('b', {}, 'Chain errors: '), chain.errors.map((x) => String(x)).join(' · ')));
      }
      if (Array.isArray(an.warnings) && an.warnings.length) {
        results.appendChild(el('div', { class: 'warn-banner' },
          el('b', {}, 'Warnings: '), el('div', {}, ...an.warnings.map((w) => el('div', {}, '• ' + String(w))))));
      }
      if (Array.isArray(an.liquidity_warnings) && an.liquidity_warnings.length) {
        results.appendChild(el('div', { class: 'warn-banner' },
          el('b', {}, 'Liquidity warnings: '),
          el('div', {}, ...an.liquidity_warnings.map((w) => el('div', {}, '• ' + String(w))))));
      }

      /* header + expiry selector */
      const expirations = Array.isArray(chain.expirations) ? chain.expirations : [];
      const expSel = expirations.length
        ? selectEl(expirations, chain.selected_expiry || state.expiry || expirations[0],
            { onchange: (e) => { state.expiry = e.target.value; load(); } })
        : null;
      results.appendChild(el('div', { class: 'card' },
        el('div', { class: 'flex-between' },
          el('h2', { class: 'mb-0' }, (chain.symbol || state.symbol) + ' — spot ' + fmtNum(chain.spot)),
          expSel ? el('div', { class: 'form-field', style: 'margin:0' }, el('label', {}, 'Expiry'), expSel) : null),
        el('div', { class: 'pill-row', style: 'margin-top:8px' },
          chain.risk_free_rate != null ? el('span', { class: 'badge badge-info' }, 'rf: ' + fmtNum(chain.risk_free_rate, 3) + (chain.rf_source ? ' (' + chain.rf_source + ')' : '')) : null,
          chain.selected_expiry ? el('span', { class: 'badge badge-neutral' }, 'expiry ' + chain.selected_expiry) : null),
        sourceLabel(chain)));

      /* analysis panels */
      const tt = an.totals || {};
      if (tt.call_volume != null || tt.put_volume != null) {
        results.appendChild(el('div', { class: 'section-title' }, 'Volume / OI & PCR'));
        results.appendChild(el('div', { class: 'grid grid-3' },
          stat('Call volume', fmtCompact(tt.call_volume)),
          stat('Put volume', fmtCompact(tt.put_volume)),
          stat('PCR (volume)', fmtNum(tt.pcr_volume, 2)),
          stat('Call OI', fmtCompact(tt.call_oi)),
          stat('Put OI', fmtCompact(tt.put_oi)),
          stat('PCR (OI)', fmtNum(tt.pcr_oi, 2))));
      }
      const em = an.expected_move || {};
      if (em.atm_straddle_mid != null || em.pct_of_spot != null) {
        results.appendChild(el('div', { class: 'section-title' }, 'Expected move'));
        results.appendChild(el('div', { class: 'grid grid-4' },
          stat('ATM strike', fmtNum(em.atm_strike)),
          stat('ATM straddle mid', fmtNum(em.atm_straddle_mid)),
          stat('Expected move %', em.pct_of_spot == null ? '—' : fmtNum(em.pct_of_spot) + '%'),
          stat('Days to expiry', em.days_to_expiry != null ? fmtInt(em.days_to_expiry) : '—')),
          em.note ? el('div', { class: 'disclaimer' }, String(em.note)) : null);
      }
      const pr = an.probabilities || {};
      if (pr.prob_above_atm_strike != null || pr.prob_below_atm_strike != null) {
        results.appendChild(el('div', { class: 'section-title' }, 'Probabilities'));
        results.appendChild(el('div', { class: 'card' },
          el('div', { class: 'grid grid-2' },
            stat('P(above ATM strike)', fmtProb(pr.prob_above_atm_strike)),
            stat('P(below ATM strike)', fmtProb(pr.prob_below_atm_strike))),
          el('div', { class: 'disclaimer' }, 'Method: ' + (pr.method || 'not stated') +
            ' — model-derived assumption, not a guarantee.')));
      }
      const ea = Array.isArray(an.expiry_analysis) ? an.expiry_analysis : [];
      if (ea.length) {
        results.appendChild(el('div', { class: 'section-title' }, 'Expiry analysis'));
        results.appendChild(table(
          [{ label: 'Expiry' }, { label: 'DTE', num: true }, { label: 'ATM IV', num: true },
           { label: 'Calls', num: true }, { label: 'Puts', num: true }],
          ea.map((x) => [x.expiry || '—', fmtInt(x.dte), fmtNum(x.atm_iv, 4), fmtInt(x.call_count), fmtInt(x.put_count)])));
      }
      if (an.data_quality && typeof an.data_quality === 'object' && Object.keys(an.data_quality).length) {
        results.appendChild(el('details', { class: 'collapse card' },
          el('summary', {}, 'Data quality'),
          el('table', { class: 'kv-table' }, ...Object.entries(an.data_quality).map(([k, v]) =>
            el('tr', {}, el('td', {}, k), el('td', {}, typeof v === 'object' ? JSON.stringify(v) : String(v)))))));
      }

      /* calls / puts toggle */
      const contracts = Array.isArray(chain.contracts) ? chain.contracts : [];
      const sideBtns = el('div', { class: 'btn-group', style: 'margin-bottom:10px' },
        el('button', { class: 'btn btn-sm' + (state.side === 'calls' ? ' btn-primary' : ''), onclick: () => { state.side = 'calls'; render(d); } }, 'Calls'),
        el('button', { class: 'btn btn-sm' + (state.side === 'puts' ? ' btn-primary' : ''), onclick: () => { state.side = 'puts'; render(d); } }, 'Puts'));
      results.appendChild(el('div', { class: 'section-title flex-between' }, 'Chain (' + contracts.length + ' contracts)', sideBtns));

      const want = state.side === 'calls' ? 'call' : 'put';
      const rows = contracts.filter((x) => String(x.type || '').toLowerCase().includes(want));
      if (!rows.length) { results.appendChild(emptyTable('No ' + state.side + ' contracts returned')); return; }
      rows.sort((a, b) => Number(a.strike) - Number(b.strike));
      results.appendChild(table(
        [{ label: 'Strike', num: true }, { label: 'Bid', num: true }, { label: 'Ask', num: true }, { label: 'Mid', num: true },
         { label: 'Last', num: true }, { label: 'Vol', num: true }, { label: 'OI', num: true }, { label: 'IV', num: true },
         { label: 'Δ', num: true }, { label: 'Γ', num: true }, { label: 'Θ', num: true }, { label: 'V', num: true },
         { label: 'Intrinsic', num: true }, { label: 'Time value', num: true }, { label: 'Moneyness' },
         { label: 'P(ITM)', num: true }, { label: 'Spread %', num: true }],
        rows.map((x) => {
          const liq = x.liquidity || {};
          const spreadWarn = Array.isArray(liq.warnings) && liq.warnings.length;
          return [
            el('b', {}, fmtNum(x.strike)),
            fmtNum(x.bid), fmtNum(x.ask), fmtNum(x.mid), fmtNum(x.last_price),
            fmtCompact(x.volume), fmtCompact(x.open_interest),
            el('span', { class: x.iv_valid === false ? 'faint' : '', title: x.iv_valid === false ? 'IV invalid' : '' }, fmtNum(x.implied_volatility, 4)),
            fmtNum(x.delta, 3), fmtNum(x.gamma, 4), fmtNum(x.theta, 4), fmtNum(x.vega, 4),
            fmtNum(x.intrinsic_value), fmtNum(x.time_value),
            x.moneyness != null ? String(x.moneyness) : '—',
            fmtProb(x.prob_itm),
            el('span', { title: spreadWarn ? liq.warnings.join('; ') : '' },
              liq.spread_pct_of_mid == null ? '—' : fmtNum(liq.spread_pct_of_mid, 1) + '%'),
          ];
        })));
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

/* ============================== Boot ===================================== */

function boot() {
  buildNav();
  initLogin();
  window.addEventListener('hashchange', renderRoute);
  if (!location.hash) {
    location.replace('#/market'); // fires hashchange → renderRoute
  } else {
    renderRoute();
  }
  checkHealth();
  setInterval(checkHealth, 60000);
}

if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
else boot();
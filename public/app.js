'use strict';
/* Portal de fondos: Panorama, Explorador, Episodios y grafico de rendimientos.
   Los datos vienen de /api/data (archivos .json.gz armados por etl/build.py). Todo el calculo de rangos es local: el NAV diario
   de cada fondo se baja una vez (por categoria de la hoja) y los retornos de cualquier periodo se calculan en el navegador. */

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const COLORS = ['#12233F', '#8B5A2B', '#6E97C2', '#A8785A', '#2E5C8A', '#1F3864', '#C9A27E', '#5C3A1A', '#9DB4CE', '#4F6D8F'];
const COLORS_D = ['#8CA5BF', '#B49475', '#6E97C2', '#C2A18C', '#6D7E9A', '#9DB4CE', '#C9A27E', '#7D8695', '#BEBEBE', '#4F6D8F'];
const BM_COLOR = '#888888';
const darkMode = () => { const t = document.documentElement.dataset.theme; return t === 'dark' || (t !== 'light' && window.matchMedia('(prefers-color-scheme: dark)').matches); };
const cssVar = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const ICONO_LUNA = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></svg>';
const ICONO_SOL = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="4.5"/><path d="M12 2v2.5M12 19.5V22M2 12h2.5M19.5 12H22M4.9 4.9l1.8 1.8M17.3 17.3l1.8 1.8M4.9 19.1l1.8-1.8M17.3 6.7l1.8-1.8"/></svg>';
function pintarBotonTema() { const b = $('#btn-tema'), o = darkMode(); if (b) { b.innerHTML = (o ? ICONO_SOL : ICONO_LUNA) + (o ? 'Modo claro' : 'Modo oscuro'); b.title = o ? 'Pasar a modo claro' : 'Pasar a modo oscuro'; } }
function cambiarTema() {
  document.documentElement.dataset.theme = darkMode() ? 'light' : 'dark';
  try { localStorage.setItem('tema', darkMode() ? 'oscuro' : 'claro'); } catch (e) { /* sin almacenamiento */ }
  pintarBotonTema(); if (S.idx) onSelChange();
}
const palette = () => (darkMode() ? COLORS_D : COLORS);
const MAX_SEL = 10;
const PRESETS = ['1M', '3M', '6M', 'YTD', '1A', '3A', '5A', 'MAX'];
const PERIODS = [['MTD', 'MTD'], ['1M', '1M'], ['3M', '3M'], ['6M', '6M'], ['YTD', 'YTD'], ['1A', '1A'], ['3A', '3A anual'], ['5A', '5A anual']];
const STD_KEYS = ['1M', '3M', '6M', 'YTD', '1A', '3A', '5A'];

const S = {
  me: null, idx: null, funds: [], by: {}, cal: [], asof: '', last: 0,
  navs: {}, groupLoaded: {}, benchRaw: null, benchArr: {},
  sel: [], range: { mode: 'preset', key: '1A', from: '', to: '', event: '' },
  bm: 'auto', kind: 'cum', showEvents: false, events: [], view: 'panorama', group: null,
  sort: {}, pg: {}, chart: null, bestKey: 'YTD', bestGroup: '', sub: null, open: new Set(), instOpen: new Set(),
};

/* ---------- formato ---------- */
const nf = (d) => ({ minimumFractionDigits: d, maximumFractionDigits: d });
const isNum = (x) => x !== null && x !== undefined && !Number.isNaN(x);
const fPct = (x, d = 2) => (isNum(x) ? (x * 100).toLocaleString('es-AR', nf(d)) + '%' : 'n/d');
const fNum = (x, d = 0) => (isNum(x) ? Number(x).toLocaleString('es-AR', nf(d)) : 'n/d');
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fDate = (s) => (s ? s.split('-').reverse().join('-') : '');
const heat = (x, sc) => {
  if (!isNum(x)) return '';
  const t = Math.min(1, Math.abs(x) / sc);
  return x >= 0 ? `background:rgba(46,92,138,${(0.07 + 0.42 * t).toFixed(2)})` : `background:rgba(139,90,43,${(0.07 + 0.42 * t).toFixed(2)})`;
};
function toast(msg) {
  const t = $('#toast');
  t.textContent = msg; t.hidden = false;
  clearTimeout(toast.t); toast.t = setTimeout(() => { t.hidden = true; }, 2600);
}

/* ---------- API ---------- */
/* Version para compartir (un solo .html, armado por tools/export_html.py): window.STANDALONE trae los datos embebidos y no hay servidor. */
const SA = window.STANDALONE || null;
const ALTA_MAIL = (SA && SA.altaMail) || 'nguevara@grupoieb.com.ar';   // destinatario de los pedidos de alta en la versión para compartir (python tools/export_html.py --alta-mail ...)
const jsonRes = (obj, status = 200) => new Response(JSON.stringify(obj), { status, headers: { 'Content-Type': 'application/json' } });
function saApi(path, opt = {}) { // lo que en el portal hace el servidor, simulado en el navegador (episodios propios en localStorage)
  const store = () => { try { return JSON.parse(localStorage.getItem('fondos_eventos') || '[]'); } catch (e) { return []; } };
  const save = (v) => { try { localStorage.setItem('fondos_eventos', JSON.stringify(v)); } catch (e) { /* sin almacenamiento */ } };
  const method = (opt.method || 'GET').toUpperCase(), url = new URL(path, 'http://x');
  if (url.pathname === '/api/me') return jsonRes({ email: 'invitado', name: 'Invitado', admin: false });
  if (url.pathname === '/api/guardados') { // selecciones guardadas: en la version para compartir quedan en este navegador
    const g = () => { try { return JSON.parse(localStorage.getItem('fondos_guardados') || '{}'); } catch (e) { return {}; } };
    const put = (v) => { try { localStorage.setItem('fondos_guardados', JSON.stringify(v)); } catch (e) { /* sin almacenamiento */ } };
    if (method === 'GET') return jsonRes(g());
    if (method === 'POST') {
      const b = JSON.parse(opt.body || '{}'), nombre = String(b.nombre || '').replace(/\s+/g, ' ').trim().slice(0, 60);
      if (!nombre || !(b.isins || []).length) return jsonRes({ error: 'hace falta un nombre y al menos un fondo' }, 400);
      const v = g(); v[nombre] = { isins: [...new Set(b.isins)].slice(0, 50), creado: iso(new Date()) }; put(v);
      return jsonRes(v);
    }
    if (method === 'DELETE') { const v = g(); delete v[url.searchParams.get('nombre')]; put(v); return jsonRes(v); }
  }
  if (url.pathname === '/api/eventos') {
    if (method === 'GET') return jsonRes(store());
    if (method === 'POST') {
      const b = JSON.parse(opt.body || '{}');
      if (!b.nombre || !b.desde || !b.hasta || b.hasta < b.desde) return jsonRes({ error: 'hace falta nombre y fechas desde <= hasta' }, 400);
      const e = { id: 'p' + Date.now().toString(36), nombre: String(b.nombre).slice(0, 80), desde: b.desde, hasta: b.hasta, autor: 'vos (este navegador)', creado: iso(new Date()) };
      save([...store(), e]);
      return jsonRes(e, 201);
    }
  }
  return jsonRes({ error: 'No disponible en la versión para compartir' }, 404);
}
function gunzipB64(b64) {
  const bin = atob(b64), u = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) u[i] = bin.charCodeAt(i);
  return new Response(new Blob([u]).stream().pipeThrough(new DecompressionStream('gzip'))).json();
}
async function api(path, opt) {
  if (SA) return saApi(path, opt);
  const r = await fetch(path, { credentials: 'same-origin', ...opt });
  if (r.status === 401) { location.href = '/api/auth/login'; throw new Error('login requerido'); }
  return r;
}
async function loadData(f) {
  if (SA) {
    if (!SA.data[f]) throw new Error('no se pudo leer ' + f);
    return gunzipB64(SA.data[f]);
  }
  const r = await api('/api/data?f=' + encodeURIComponent(f));
  if (!r.ok) throw new Error('no se pudo bajar ' + f);
  return r.json();
}
const post = (path, obj, method = 'POST') => api(path, { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(obj) });

/* ---------- fechas y series ---------- */
const iso = (d) => d.toISOString().slice(0, 10);
const parse = (s) => new Date(s + 'T00:00:00Z');
function addMonths(s, m) {
  const d = parse(s);
  const y = d.getUTCFullYear(), mo = d.getUTCMonth() + m, day = d.getUTCDate();
  const last = new Date(Date.UTC(y, mo + 1, 0)).getUTCDate();
  return iso(new Date(Date.UTC(y, mo, Math.min(day, last))));
}
const daysBetween = (a, b) => (parse(b) - parse(a)) / 86400000;
function buildCal(start, n) {
  const out = [], d = parse(start);
  while (out.length < n) {
    const wd = d.getUTCDay();
    if (wd !== 0 && wd !== 6) out.push(iso(d));
    d.setUTCDate(d.getUTCDate() + 1);
  }
  return out;
}
function idxLE(s) { // ultimo indice con fecha <= s (-1 si es anterior al calendario)
  let lo = 0, hi = S.cal.length - 1, r = -1;
  while (lo <= hi) { const m = (lo + hi) >> 1; if (S.cal[m] <= s) { r = m; lo = m + 1; } else hi = m - 1; }
  return r;
}
function expand(p) {
  const a = new Float64Array(S.cal.length).fill(NaN);
  let first = -1;
  for (let k = 0; k < p.v.length; k++) { if (p.v[k] !== null) { a[p.s + k] = p.v[k]; if (first < 0) first = p.s + k; } }
  a.f = first;
  return a;
}
function valAt(a, i) {
  for (let k = i; k >= Math.max(0, i - 5); k--) if (!Number.isNaN(a[k])) return a[k];
  return NaN;
}
function baseVal(a, i0, late) {
  let v = valAt(a, i0);
  if (Number.isNaN(v) && a.f >= 0 && (late || a.f <= i0 + 5)) v = a[a.f];
  return v;
}
function stats(a, i0, i1, late) {
  const v0 = baseVal(a, i0, late), v1 = valAt(a, i1);
  if (!isNum(v0) || !isNum(v1) || Number.isNaN(v0) || Number.isNaN(v1)) return null;
  const start = Math.max(i0, a.f);
  let peak = v0, mdd = 0, prev = v0;
  const rs = [];
  for (let i = start + 1; i <= i1; i++) {
    const v = a[i];
    if (Number.isNaN(v)) continue;
    rs.push(v / prev - 1); prev = v;
    if (v > peak) peak = v;
    const dd = v / peak - 1;
    if (dd < mdd) mdd = dd;
  }
  const ret = v1 / v0 - 1;
  let vol = NaN;
  if (rs.length > 20) {
    const m = rs.reduce((x, y) => x + y, 0) / rs.length;
    vol = Math.sqrt(rs.reduce((x, y) => x + (y - m) ** 2, 0) / (rs.length - 1)) * Math.sqrt(252);
  }
  const yrs = daysBetween(S.cal[start], S.cal[i1]) / 365.25;
  return { ret, ann: yrs >= 1 ? Math.pow(1 + ret, 1 / yrs) - 1 : NaN, vol, mdd };
}

/* ---------- datos ---------- */
async function ensureGroups(groups) {
  const todo = [...new Set(groups)].filter((g) => !S.groupLoaded[g]);
  await Promise.all(todo.map(async (g) => {
    S.groupLoaded[g] = (async () => {
      for (const c of S.idx.chunks[g] || []) {
        const d = await loadData(c.file);
        for (const [isin, p] of Object.entries(d)) S.navs[isin] = expand(p);
      }
    })();
    await S.groupLoaded[g];
  }));
  await Promise.all(groups.map((g) => S.groupLoaded[g]));
}
/* El NAV de las clases institucionales está en archivos aparte ("<categoría>|inst"): se bajan solo si se piden. */
const ensure = (isins) => ensureGroups(isins.map((i) => { const f = S.by[i]; return f ? (f.isInst ? f.grupo + '|inst' : f.grupo) : null; }).filter(Boolean));
function benchArr(id) {
  if (!id || !S.benchRaw[id]) return null;
  if (!S.benchArr[id]) S.benchArr[id] = expand(S.benchRaw[id]);
  return S.benchArr[id];
}
function benchChoice() {
  if (S.bm === 'none') return null;
  if (S.bm === 'auto') { // el indice del primer fondo que tenga serie en Morningstar; si ninguno, el promedio de su categoria
    for (const i of S.sel) {
      const f = S.by[i];
      if (f.bm && S.benchRaw[f.bm.id]) return { id: f.bm.id, name: 'Índice: ' + S.benchRaw[f.bm.id].name };
    }
    for (const i of S.sel) {
      const f = S.by[i];
      if (f.catbm && S.benchRaw[f.catbm.id]) return { id: f.catbm.id, name: 'Promedio categoría: ' + S.benchRaw[f.catbm.id].name };
    }
    return null;
  }
  return { id: S.bm, name: S.benchRaw[S.bm]?.name || S.bm };
}

/* ---------- periodo ---------- */
function resolveRange() {
  const R = S.range, asof = S.asof, i1 = S.cal.length - 1;
  let from, to = asof, label;
  if (R.mode === 'event') {
    const e = S.events.find((x) => x.id === R.event);
    from = e ? e.desde : asof; to = e ? e.hasta : asof; label = e ? e.nombre : '';
  } else if (R.mode === 'custom') {
    from = R.from; to = R.to; label = `${fDate(from)} → ${fDate(to)}`;
  } else {
    label = R.key;
    from = { '1M': addMonths(asof, -1), '3M': addMonths(asof, -3), '6M': addMonths(asof, -6), '1A': addMonths(asof, -12), '3A': addMonths(asof, -36),
      '5A': addMonths(asof, -60), YTD: (parse(asof).getUTCFullYear() - 1) + '-12-31', MAX: S.cal[0] }[R.key];
  }
  if (to > asof) to = asof;
  let i0 = Math.max(0, idxLE(from)), j1 = Math.min(i1, Math.max(0, idxLE(to)));
  if (i0 >= j1) i0 = Math.max(0, j1 - 1);
  return { from: S.cal[i0], to: S.cal[j1], i0, i1: j1, label, max: R.mode === 'preset' && R.key === 'MAX' };
}
function setRange(patch) {
  Object.assign(S.range, patch);
  const R = resolveRange();
  $('#r-from').value = R.from; $('#r-to').value = R.to;
  $$('#presets button').forEach((b) => b.classList.toggle('on', S.range.mode === 'preset' && b.dataset.k === S.range.key));
  $('#r-event').value = S.range.mode === 'event' ? S.range.event : '';
  $('#range-note').textContent = S.range.mode === 'event' ? (S.events.find((x) => x.id === S.range.event)?.nota || '') : '';
  saveHash(); refresh();
}

/* ---------- seleccion ---------- */
const colorOf = (isin) => palette()[S.sel.indexOf(isin) % COLORS.length];
function toggleSel(isin, on) {
  const has = S.sel.includes(isin);
  if (on === undefined) on = !has;
  if (on && !has) {
    if (S.sel.length >= MAX_SEL) { toast(`Máximo ${MAX_SEL} fondos en el gráfico`); return false; }
    S.sel.push(isin);
    if (S.sel.length === 1) toast('Agregado al gráfico, más abajo ↓');
  }
  if (!on && has) S.sel = S.sel.filter((x) => x !== isin);
  onSelChange();
  return true;
}
function onSelChange() {
  $('#tray').hidden = !S.sel.length;
  $('#chips').innerHTML = S.sel.map((i) => `<span class="chip"><i style="background:${colorOf(i)}"></i>${esc(S.by[i]?.name)}<button data-x="${i}" title="Quitar">×</button></span>`).join('');
  $$('#chips button').forEach((b) => b.onclick = () => toggleSel(b.dataset.x, false));
  $$('input.pick').forEach((c) => { c.checked = S.sel.includes(c.dataset.i); c.closest('tr')?.classList.toggle('sel', c.checked); });
  saveHash(); drawChart();
}

/* ---------- selecciones guardadas ---------- */
/* El usuario tilda fondos, los guarda bajo un nombre y despues los vuelve a cargar desde "Guardados". En el portal se guardan en el servidor por usuario
   (api/_core.py, route_guardados); en la version para compartir, en el navegador. */
S.saved = {};
function fillSaved(sel) {
  const names = Object.keys(S.saved).sort((a, b) => a.localeCompare(b, 'es'));
  $('#sv-sel').innerHTML = `<option value="">${names.length ? 'Elegí una selección…' : 'Sin selecciones guardadas'}</option>` +
    names.map((n) => `<option value="${esc(n)}">${esc(n)} (${S.saved[n].isins.length})</option>`).join('');
  $('#sv-sel').value = names.includes(sel) ? sel : '';
  $('#sv-del').disabled = !$('#sv-sel').value;
}
async function loadSaved() {
  try { const r = await api('/api/guardados'); S.saved = r.ok ? await r.json() : {}; } catch (e) { S.saved = {}; console.warn(e); }
  fillSaved();
}
function applySaved(name) {
  $('#sv-del').disabled = !name;
  const g = S.saved[name];
  if (!g) return;
  const ok = g.isins.filter((i) => S.by[i]);
  S.sel = ok.slice(0, MAX_SEL);
  onSelChange();
  const lost = g.isins.length - ok.length;
  toast(`Cargada "${name}": ${S.sel.length} fondos${lost ? ` (${lost} ya no están en el portal)` : ''}`);
}
async function saveSelection() {
  if (!S.sel.length) { toast('Tildá al menos un fondo para guardar la selección'); return; }
  const cur = $('#sv-sel').value;
  const nombre = (prompt(`Nombre para esta selección (${S.sel.length} fondos).
Si usás el nombre de una guardada, la reemplaza.`, cur) || '').replace(/\s+/g, ' ').trim().slice(0, 60);
  if (!nombre) return;
  if (S.saved[nombre] && nombre !== cur && !confirm(`Ya existe "${nombre}". ¿La reemplazo?`)) return;
  try {
    const r = await post('/api/guardados', { nombre, isins: S.sel });
    if (!r.ok) { toast('No se pudo guardar'); return; }
    S.saved = await r.json(); fillSaved(nombre); toast(`Selección guardada: "${nombre}"`);
  } catch (e) { console.warn(e); toast('No se pudo guardar'); }
}
async function deleteSaved() {
  const nombre = $('#sv-sel').value;
  if (!nombre || !confirm(`¿Borrar la selección guardada "${nombre}"?`)) return;
  try {
    const r = await api('/api/guardados?nombre=' + encodeURIComponent(nombre), { method: 'DELETE' });
    if (!r.ok) { toast('No se pudo borrar'); return; }
    S.saved = await r.json(); fillSaved(); toast('Selección borrada');
  } catch (e) { console.warn(e); toast('No se pudo borrar'); }
}

/* ---------- tabla de fondos ---------- */
function median(a) {
  const x = a.filter(isNum).sort((p, q) => p - q);
  if (!x.length) return null;
  const m = x.length >> 1;
  return x.length % 2 ? x[m] : (x[m - 1] + x[m]) / 2;
}
const stTitle = (f) => `Cartera al ${fDate(f.st_date) || 's/d'}${f.st_src === 'clase hermana' ? ' (dato de otra clase del mismo fondo)' : ''}`;
const durOf = (f) => (isNum(f.dmod) ? f.dmod : isNum(f.deff) ? f.deff : null);
function statCols(rows) { // YTM, duracion y P/E forward: solo se muestran las columnas que tienen algun dato en las filas de la tabla
  const cols = [];
  if (rows.some((f) => isNum(f.ytm))) {
    cols.push({ k: 'ytm', l: 'YTM %', get: (f) => f.ytm, fmt: (f) => fNum(f.ytm, 2), html: (f) => (isNum(f.ytm) ? `<span title="${esc(stTitle(f))}">${fNum(f.ytm, 2)}</span>` : 'n/d') });
  }
  if (rows.some((f) => durOf(f) !== null)) {
    cols.push({ k: 'dur', l: 'Dur. mod. (años)', get: durOf,
      fmt: (f) => (isNum(f.dmod) ? fNum(f.dmod, 2) : isNum(f.deff) ? fNum(f.deff, 2) + '*' : 'n/d'),
      html: (f) => (isNum(f.dmod) ? `<span title="${esc(stTitle(f))}">${fNum(f.dmod, 2)}</span>`
        : isNum(f.deff) ? `<span title="Duración efectiva: Morningstar no publica la modificada de este fondo. ${esc(stTitle(f))}">${fNum(f.deff, 2)}*</span>` : 'n/d') });
  }
  if (rows.some((f) => isNum(f.pe))) {
    cols.push({ k: 'pe', l: 'P/E fwd', get: (f) => f.pe, fmt: (f) => fNum(f.pe, 1), html: (f) => (isNum(f.pe) ? `<span title="${esc(stTitle(f))}">${fNum(f.pe, 1)}</span>` : 'n/d') });
  }
  if (rows.some((f) => isNum(f.dy))) {
    cols.push({ k: 'dy', l: 'Div. yield %', get: (f) => f.dy, fmt: (f) => fNum(f.dy, 2), html: (f) => (isNum(f.dy) ? `<span title="Dividend yield esperado de la cartera (Morningstar). ${esc(stTitle(f))}">${fNum(f.dy, 2)}</span>` : 'n/d') });
  }
  return cols;
}
function fundCols(opts, rows = []) {
  const per = (k, l) => ({ k, l, fmt: (f) => fPct(f.m[k]), get: (f) => f.m[k], heat: 0.25, num: true });
  const cols = [
    { k: 'name', l: 'Fondo', cls: 'name l', get: (f) => f.name.toLowerCase(), html: (f) => (f.isInst
      ? `<span class="muted">↳</span> ${esc(f.name.replace(/ \(inst\.\)$/, ''))}<span class="tag inst">Institucional</span>${f.stale ? '<span class="tag stale">NAV atrasado</span>' : ''}<div class="muted small">${esc(f.isin)} · ${instInfo(f)}</div>`
      : `${esc(f.name)}${f.stale ? '<span class="tag stale">NAV atrasado</span>' : ''}<div class="muted small">${esc(f.isin)}${opts.grupo ? ' · ' + esc(f.grupo) : ''}</div>`) },
    { k: 'cia', l: 'Gestora', cls: 'l', get: (f) => (f.cia || '').toLowerCase(), html: (f) => esc((f.cia || '').replace(/ (Asset Management|Management|Investment|Global|Limited|Ltd|S\.A\.|Luxembourg|Ireland).*$/i, '')) },
    { k: 'aum', l: 'AuM (USD MM)', get: (f) => f.aum, fmt: (f) => (isNum(f.aum) ? fNum(f.aum / 1e6) : 'n/d') },
    { k: 'ong', l: 'Gasto %', get: (f) => f.ongoing, fmt: (f) => fNum(f.ongoing, 2) },
    { k: 'ini', l: 'Inicio serie', get: (f) => f.first, fmt: (f) => fDate(f.first) || 'n/d',
      html: (f) => `<span title="Primer dato de NAV de esta clase. Si es reciente, mirá sus clases institucionales (columna siguiente): suelen tener más historia.">${fDate(f.first) || 'n/d'}</span>` },
    { k: 'inst', l: 'Clases inst.', get: (f) => (S.idx.inst[f.isin] || []).length, fmt: (f) => instList(f),
      html: (f) => { const n = (S.idx.inst[f.isin] || []).length; return n ? `<button class="link inst-tg" data-f="${f.isin}" title="Ver las clases institucionales de este fondo">${S.instOpen.has(f.isin) ? '▾' : '▸'} ${n}</button>` : '<span class="muted">—</span>'; } },
  ];
  if (rows.some((f) => f.sub)) { // fondos de una pestaña que se abre en subgrupos: se agrega su categoria o sesgo
    const kinds = new Set(rows.filter((f) => f.sub).map((f) => f.sub_kind));
    cols.splice(2, 0, { k: 'sub', l: kinds.size === 1 ? [...kinds][0] : 'Categoría / sesgo', cls: 'l', get: (f) => (f.sub || '').toLowerCase(), fmt: (f) => f.sub || '', html: (f) => esc(f.sub || '') });
  }
  if (rows.some((f) => f.tilt)) cols.splice(cols.findIndex((c) => c.k === 'sub') + 1, 0, { k: 'tilt', l: 'Tilt', cls: 'l', get: (f) => (f.tilt || '').toLowerCase(), fmt: (f) => f.tilt || '', html: (f) => esc(f.tilt || '') });
  if (opts.fret) cols.push({ k: 'fret', l: opts.fret, get: (f) => f._fret, fmt: (f) => (isNum(f._fret) ? fPct(f._fret) : 'n/d'), heat: 0.25, bold: true });
  if (opts.dyn) cols.push({ k: 'dyn', l: opts.dynLabel, get: (f) => f._dyn?.ret, fmt: (f) => (f._dyn ? fPct(f._dyn.ret) : 'n/d'), heat: 0.25, bold: true });
  STD_KEYS.slice(0, 7).forEach((k) => cols.push(per(k, PERIODS.find((p) => p[0] === k)[1])));
  cols.push({ k: 'vol', l: 'Vol. 1A', get: (f) => f.m.vol1A, fmt: (f) => fPct(f.m.vol1A, 1) });
  cols.push({ k: 'mdd', l: 'Máx. caída 3A', get: (f) => f.m.mdd3A, fmt: (f) => fPct(f.m.mdd3A, 1) });
  return cols.concat(statCols(rows));
}
function fundsTable(el, rows, opts = {}) {
  const key = opts.id || el.id;
  const st = S.sort[key] || (S.sort[key] = { k: opts.defSort || 'aum', dir: -1 });
  const cols = fundCols(opts, rows);
  const col = cols.find((c) => c.k === st.k) || cols[0];
  const sorted = [...rows].sort((a, b) => {
    const x = col.get(a), y = col.get(b), nx = !isNum(x) && typeof x !== 'string', ny = !isNum(y) && typeof y !== 'string';
    if (nx || ny) return nx === ny ? 0 : nx ? 1 : -1;
    return (x > y ? 1 : x < y ? -1 : 0) * st.dir;
  });
  const scale = {};
  cols.filter((c) => c.heat).forEach((c) => { scale[c.k] = Math.max(0.02, (median(rows.map((r) => Math.abs(c.get(r) ?? 0))) || 0.05) * 2.5); });
  const rowHtml = (f, cls) => `<tr class="${cls} ${S.sel.includes(f.isin) ? 'sel' : ''}"><td><input type="checkbox" class="pick" data-i="${f.isin}" ${S.sel.includes(f.isin) ? 'checked' : ''}></td>` +
    cols.map((c) => {
      const v = c.html ? c.html(f) : c.fmt(f);
      const na = v === 'n/d' ? ' na' : '';
      const style = c.heat ? heat(c.get(f), scale[c.k]) : '';
      return `<td class="${c.cls || ''}${na}" style="${style}${c.bold ? ';font-weight:600' : ''}">${v}</td>`;
    }).join('') + '</tr>';
  const pg = S.pg[key] || (S.pg[key] = { size: 20, page: 0 });   // listado colapsado: 20 por pagina por defecto
  const pages = pg.size ? Math.max(1, Math.ceil(sorted.length / pg.size)) : 1;
  if (pg.page >= pages) pg.page = pages - 1;
  const slice = pg.size ? sorted.slice(pg.page * pg.size, (pg.page + 1) * pg.size) : sorted;
  const bar = sorted.length <= 10 ? '' : `<div class="pager"><label>Mostrar <select class="pg-size">${[10, 20, 50, 100, 0].map((n) => `<option value="${n}" ${n === pg.size ? 'selected' : ''}>${n || 'Todos'}</option>`).join('')}</select> por página</label>` +
    `<span class="muted small">${pg.size ? pg.page * pg.size + 1 : 1}–${pg.size ? Math.min(sorted.length, (pg.page + 1) * pg.size) : sorted.length} de ${sorted.length}</span>` +
    `<button class="ghost pg-prev" ${pg.page <= 0 ? 'disabled' : ''}>‹ Anterior</button><span class="small">Página ${pg.page + 1} de ${pages}</span><button class="ghost pg-next" ${pg.page >= pages - 1 ? 'disabled' : ''}>Siguiente ›</button></div>`;
  el.innerHTML = bar + '<table><thead><tr><th style="width:28px"></th>' + cols.map((c) => `<th class="${c.cls || ''}" data-k="${c.k}">${esc(c.l)}${st.k === c.k ? (st.dir > 0 ? ' ▲' : ' ▼') : ''}</th>`).join('') + '</tr></thead><tbody>' +
    slice.map((f) => rowHtml(f, '') + (S.instOpen.has(f.isin) ? (S.idx.inst[f.isin] || []).map((c) => rowHtml(S.by[c.isin], 'inst')).join('') : '')).join('') + '</tbody></table>' + bar;
  $$('.inst-tg', el).forEach((b) => b.onclick = () => toggleInst(b.dataset.f, el));
  el._args = [rows, opts];
  $$('th', el).forEach((th) => th.onclick = () => {
    if (!th.dataset.k) return;
    st.dir = st.k === th.dataset.k ? -st.dir : (th.dataset.k === 'name' || th.dataset.k === 'cia' ? 1 : -1);
    st.k = th.dataset.k; pg.page = 0; fundsTable(el, rows, opts);
  });
  $$('.pg-size', el).forEach((s) => s.onchange = () => { pg.size = parseInt(s.value, 10); pg.page = 0; fundsTable(el, rows, opts); });
  $$('.pg-prev', el).forEach((b) => b.onclick = () => { pg.page--; fundsTable(el, rows, opts); });
  $$('.pg-next', el).forEach((b) => b.onclick = () => { pg.page++; fundsTable(el, rows, opts); });
  $$('input.pick', el).forEach((c) => c.onchange = () => { if (!toggleSel(c.dataset.i, c.checked)) c.checked = false; });
  el._cols = cols; el._rows = sorted;
}
async function withDyn(rows) { // agrega la columna del periodo elegido (hace falta el NAV de las categorias involucradas)
  await ensure(rows.map((f) => f.isin));
  const R = resolveRange();
  rows.forEach((f) => { const a = S.navs[f.isin]; f._dyn = a ? stats(a, R.i0, R.i1, R.max) : null; });
  await instDyn(rows, R);
  return R;
}
/* Clases institucionales de los fondos desplegados en la tabla: bajan su NAV y calculan el período elegido. */
async function instDyn(rows, R) {
  const cls = rows.filter((f) => S.instOpen.has(f.isin)).flatMap((f) => S.idx.inst[f.isin] || []).map((c) => S.by[c.isin]);
  if (!cls.length) return;
  await ensure(cls.map((c) => c.isin));
  cls.forEach((c) => { const a = S.navs[c.isin]; c._dyn = a ? stats(a, R.i0, R.i1, R.max) : null; });
}
async function toggleInst(isin, el) {
  if (S.instOpen.has(isin)) S.instOpen.delete(isin); else S.instOpen.add(isin);
  const [rows, opts] = el._args;
  if (S.instOpen.has(isin)) {
    const y = window.scrollY;
    await instDyn(rows, resolveRange());
    fundsTable(el, rows, opts); window.scrollTo(0, y);
  } else fundsTable(el, rows, opts);
}
const fMin = (v) => (isNum(v) ? (v >= 1e6 ? fNum(v / 1e6, v % 1e6 ? 1 : 0) + ' MM' : fNum(v)) : 's/d');
const instInfo = (f) => `mín. USD ${fMin(f.minimo)} · gasto ${isNum(f.ongoing) ? fNum(f.ongoing, 2) + '%' : 's/d'} · desde ${fDate(f.first) || 's/d'}${isNum(f.aum) ? ' · AuM de la clase USD ' + fNum(f.aum / 1e6) + ' MM' : ''}`;
const instList = (f) => (S.idx.inst[f.isin] || []).map((c) => `${c.isin} (${instInfo(c)})`).join(' | ');
const dynLabel = (R) => 'Período: ' + R.label;

/* ---------- Panorama ---------- */
const statsOf = (all) => {
  const fs = all.filter((f) => !f.stale);
  return { n: all.length, med: Object.fromEntries(PERIODS.map(([k]) => [k, median(fs.map((f) => f.m[k]))])),
    ytm: median(fs.map((f) => f.ytm)), dur: median(fs.map(durOf)), pe: median(fs.map((f) => f.pe)), dy: median(fs.map((f) => f.dy)) };
};
function renderHeat() {
  const groups = S.idx.grupos.filter((g) => S.funds.some((f) => f.grupo === g));
  const rows = [], top = [];
  groups.forEach((g) => {
    const all = S.funds.filter((f) => f.grupo === g), sb = S.idx.subs[g];
    const r = { g, s: null, st: statsOf(all), sb };
    rows.push(r); top.push(r);
    if (sb && S.open.has(g)) sb.items.forEach((s) => rows.push({ g, s, st: statsOf(all.filter((f) => f.sub === s)) }));
  });
  const sc = {};
  PERIODS.forEach(([k]) => { sc[k] = Math.max(0.01, (median(top.map((d) => Math.abs(d.st.med[k] ?? 0))) || 0.03) * 2.5); });
  const label = (r) => (r.s ? `<span class="muted">↳</span> ${esc(r.s)}`
    : `${r.sb ? `<span class="tg" data-t="${esc(r.g)}" title="Abrir o cerrar los subgrupos">${S.open.has(r.g) ? '▾' : '▸'}</span> ` : ''}${esc(r.g)}${r.sb ? ` <span class="muted small">por ${r.sb.kind.toLowerCase()}</span>` : ''}`);
  $('#heat').innerHTML = '<table><thead><tr><th class="l">Categoría</th><th>Fondos</th>' + PERIODS.map(([, l]) => `<th>${l}</th>`).join('') + '<th title="Mediana de la YTM de la cartera de cada fondo">YTM %</th><th title="Mediana de la duración modificada (o efectiva si falta)">Dur. mod.</th><th title="Mediana del P/E forward de Morningstar">P/E fwd</th><th title="Mediana del dividend yield esperado de la cartera (Morningstar)">Div. yield %</th></tr></thead><tbody>' +
    rows.map((r) => `<tr class="click ${r.s ? 'subrow' : ''} ${S.group === r.g && (S.sub || null) === r.s ? 'sel' : ''}" data-g="${esc(r.g)}" data-s="${esc(r.s || '')}"><td class="l name">${label(r)}</td><td>${r.st.n}</td>` +
      PERIODS.map(([k]) => `<td class="${isNum(r.st.med[k]) ? '' : 'na'}" style="${heat(r.st.med[k], sc[k])}">${fPct(r.st.med[k])}</td>`).join('') +
      [[r.st.ytm, 2], [r.st.dur, 2], [r.st.pe, 1], [r.st.dy, 2]].map(([v, dg]) => `<td class="${isNum(v) ? '' : 'na'}">${isNum(v) ? fNum(v, dg) : '—'}</td>`).join('') + '</tr>').join('') + '</tbody></table>';
  $$('#heat tr.click').forEach((tr) => tr.onclick = () => {
    S.group = tr.dataset.g; S.sub = tr.dataset.s || null; delete S.pg.group;
    renderHeat(); renderGroup(true);
  });
  $$('#heat .tg').forEach((t) => t.onclick = (e) => { e.stopPropagation(); S.open.has(t.dataset.t) ? S.open.delete(t.dataset.t) : S.open.add(t.dataset.t); renderHeat(); });
}
async function renderGroup(scroll) {
  if (!S.group) { $('#group-card').hidden = true; return; }
  const rows = S.funds.filter((f) => f.grupo === S.group && (!S.sub || f.sub === S.sub));
  $('#group-card').hidden = false;
  $('#group-title').textContent = `${S.group}${S.sub ? ' › ' + S.sub : ''} · ${rows.length} fondos`;
  $('#group-table').innerHTML = '<p class="muted">Cargando…</p>';
  if (scroll) $('#group-card').scrollIntoView({ behavior: 'smooth', block: 'start' });
  const R = await withDyn(rows);
  fundsTable($('#group-table'), rows, { dyn: true, dynLabel: dynLabel(R), id: 'group', defSort: 'dyn' });
}
function renderBest() {
  const k = S.bestKey, g = S.bestGroup;   // g vacío = cualquier categoría
  const rows = S.funds.filter((f) => !f.stale && isNum(f.m[k]) && (!g || f.grupo === g)).sort((a, b) => b.m[k] - a.m[k]);
  const lst = (arr) => (arr.length ? '<table><tbody>' + arr.map((f) => `<tr class="click" data-i="${f.isin}"><td class="l name">${esc(f.name)}<div class="muted small">${esc(f.grupo)}</div></td><td style="${heat(f.m[k], 0.3)}">${fPct(f.m[k])}</td></tr>`).join('') + '</tbody></table>' : '<p class="muted">Sin fondos con dato.</p>');
  const groups = S.idx.grupos.filter((x) => S.funds.some((f) => f.grupo === x));
  $('#best-sub').innerHTML = `<select id="best-g" title="Categoría de la hoja"><option value="">Cualquier categoría</option>${groups.map((x) => `<option ${x === g ? 'selected' : ''}>${esc(x)}</option>`).join('')}</select> ` +
    `<select id="best-k">${PERIODS.map(([p, l]) => `<option value="${p}" ${p === k ? 'selected' : ''}>${l}</option>`).join('')}</select> · clic para sumar al gráfico`;
  $('#worst-sub').textContent = `${g || 'cualquier categoría'} · ${PERIODS.find((p) => p[0] === k)[1]}`;
  $('#best').innerHTML = lst(rows.slice(0, 8));
  $('#worst').innerHTML = lst(rows.length > 8 ? rows.slice(-8).reverse() : rows.slice().reverse());   // con 8 o menos fondos, el listado es el mismo en otro orden
  $('#best-k').onchange = (e) => { S.bestKey = e.target.value; renderBest(); };
  $('#best-g').onchange = (e) => { S.bestGroup = e.target.value; renderBest(); };
  $$('#best tr.click,#worst tr.click').forEach((tr) => tr.onclick = () => toggleSel(tr.dataset.i, true));
}

/* ---------- Explorador ---------- */
function fillSelect(el, items, first) {
  el.innerHTML = `<option value="">${first}</option>` + items.map((x) => `<option>${esc(x)}</option>`).join('');
}
function fillSubSelect() { // el filtro de subgrupo depende de la categoria elegida
  const g = $('#f-grupo').value, sb = S.idx.subs[g], el = $('#f-sub');
  el.innerHTML = '<option value="">Todos</option>' + (sb ? sb.items.map((x) => `<option>${esc(x)}</option>`).join('') : '');
  el.disabled = !sb;
  el.title = sb ? `Abierto por ${sb.kind.toLowerCase()}` : 'Elegí una categoría que tenga subgrupos (Equity Sector, Alternativos, EM y Other Bond)';
}
/* Tilt: solo existe en algunas categorías (hoy Large-Cap Blend, Large-Cap Growth, Large-Cap Value y Emerging Markets Equity). El filtro se habilita al elegir una de ellas y ofrece solo los tilts que tiene. */
const TILT_ORDER = ['Calidad', 'Crecimiento', 'Valor', 'Baja volatilidad', 'Dividendos / ingreso', 'Extensión long/short (130/30)', 'Sin tilt', 'GARP (crecimiento a precio razonable)', 'Crecimiento agresivo / secular / disruptivo', 'Valor profundo / contrarian', 'Valor con calidad', 'Dividendos / rendimiento', 'Temático', 'Sin tilt adicional', 'Small / mid cap', 'Sin tilt (blend)'];
function fillTiltSelect() {
  const g = $('#f-grupo').value, el = $('#f-tilt');
  const tilts = g ? [...new Set(S.funds.filter((f) => f.grupo === g && f.tilt).map((f) => f.tilt))] : [];
  tilts.sort((a, b) => (TILT_ORDER.indexOf(a) + 1 || 99) - (TILT_ORDER.indexOf(b) + 1 || 99));
  el.innerHTML = '<option value="">Todos</option>' + tilts.map((x) => `<option>${esc(x)}</option>`).join('');
  el.disabled = !tilts.length;
  el.title = tilts.length ? `Tilt de los fondos de ${g}` : `Se habilita al elegir una categoría que tenga tilt (hoy: ${[...new Set(S.funds.filter((f) => f.tilt).map((f) => f.grupo))].join(', ')})`;
}
/* Filtro por retorno: mayor o menor a X% en un período (estándar, el del gráfico o fechas a elección). */
const RET_PER = [['MTD', 'MTD'], ['1M', '1 mes'], ['3M', '3 meses'], ['6M', '6 meses'], ['YTD', 'YTD'], ['1A', '1 año'], ['3A', '3 años (anualizado)'], ['5A', '5 años (anualizado)'],
  ['chart', 'El período elegido en el gráfico'], ['custom', 'Fechas a elección']];
const periodSel = () => ({ per: $('#f-rper').value, from: $('#f-rfrom').value, to: $('#f-rto').value });
function retFilter() {
  const op = $('#f-rop').value, val = parseFloat($('#f-rval').value);
  if (!op || !isNum(val)) return null;
  return { op, val, ...periodSel() };
}
/* Retorno de un benchmark estándar en el mismo período que usa el filtro, con la misma convención que los fondos
   (3A y 5A anualizados; el resto acumulado). null = el benchmark no tiene historia en ese período. */
function benchRetOf(id, pf) {
  const a = benchArr(id);
  if (!a) return null;
  if (pf.per === 'chart') { const R = resolveRange(); return stats(a, R.i0, R.i1, R.max)?.ret ?? null; }
  if (pf.per === 'custom') return stats(a, Math.max(0, idxLE(pf.from)), idxLE(pf.to), false)?.ret ?? null;
  const asof = S.asof, d = parse(asof);
  const from = { MTD: iso(new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), 0))), '1M': addMonths(asof, -1), '3M': addMonths(asof, -3), '6M': addMonths(asof, -6),
    YTD: (d.getUTCFullYear() - 1) + '-12-31', '1A': addMonths(asof, -12), '3A': addMonths(asof, -36), '5A': addMonths(asof, -60) }[pf.per];
  const i0 = idxLE(from);
  if (i0 < 0) return null;
  const r = stats(a, i0, idxLE(asof), false)?.ret ?? null;
  const n = { '3A': 3, '5A': 5 }[pf.per];
  return r !== null && n ? Math.pow(1 + r, 1 / n) - 1 : r;
}
function retOf(f, rf) {
  if (rf.per !== 'chart' && rf.per !== 'custom') return f.m[rf.per];
  const a = S.navs[f.isin];
  if (!a) return null;
  if (rf.per === 'chart') { const R = resolveRange(); return stats(a, R.i0, R.i1, R.max)?.ret ?? null; }
  return stats(a, Math.max(0, idxLE(rf.from)), idxLE(rf.to), false)?.ret ?? null;   // sin historia desde la fecha de inicio = queda afuera
}
const retLabel = (rf) => (rf.per === 'custom' ? `${fDate(rf.from)} → ${fDate(rf.to)}` : rf.per === 'chart' ? resolveRange().label : RET_PER.find((p) => p[0] === rf.per)[1]);
function filteredFunds() {
  const q = $('#f-q').value.trim().toLowerCase(), g = $('#f-grupo').value, c = $('#f-cat').value, cia = $('#f-cia').value;
  const gasto = parseFloat($('#f-gasto').value), aum = parseFloat($('#f-aum').value), stars = parseInt($('#f-stars').value, 10);
  const hist = parseFloat($('#f-hist').value), perf = $('#f-perf').value, stale = $('#f-stale').checked;
  const sub = $('#f-sub').value, tilt = $('#f-tilt').value;
  const ytm = parseFloat($('#f-ytm').value), dur = parseFloat($('#f-dur').value), pe = parseFloat($('#f-pe').value), dy = parseFloat($('#f-dy').value);
  return S.funds.filter((f) => {
    if (sub && f.sub !== sub) return false;
    if (tilt && f.tilt !== tilt) return false;
    if (isNum(ytm) && !(f.ytm >= ytm)) return false;                       // sin dato = queda afuera
    if (isNum(dur) && !(durOf(f) !== null && durOf(f) <= dur)) return false;
    if (isNum(pe) && !(f.pe <= pe)) return false;
    if (isNum(dy) && !(f.dy >= dy)) return false;
    if (q && !(`${f.name} ${f.legal} ${f.cia} ${f.isin}`.toLowerCase().includes(q))) return false;
    if (g && f.grupo !== g) return false;
    if (c && f.cat !== c) return false;
    if (cia && f.cia !== cia) return false;
    if (isNum(gasto) && !(f.ongoing <= gasto)) return false;
    if (isNum(aum) && !(f.aum / 1e6 >= aum)) return false;
    if (isNum(stars) && !(f.stars >= stars)) return false;
    if (isNum(hist) && daysBetween(f.first, S.asof) / 365.25 < hist) return false;
    if (perf === 'no' && f.perf) return false;
    if (perf === 'si' && !f.perf) return false;
    if (stale && f.stale) return false;
    return true;
  });
}
let expToken = 0;
async function renderExplorer() {
  let rows = filteredFunds();
  const tok = ++expToken, rf = retFilter(), bid = $('#f-rbm').value, pf = periodSel();
  $$('.rcus').forEach((l) => { l.hidden = $('#f-rper').value !== 'custom'; });
  let fretLabel = null, note = '';
  if ((rf || bid) && pf.per === 'custom' && !(pf.from && pf.to && pf.from < pf.to)) {
    note = 'Para filtrar por fechas elegí "Desde" y "Hasta" (desde < hasta).';
  } else if (rf || bid) {
    if (pf.per === 'chart' || pf.per === 'custom') { // hace falta el NAV de los fondos que pasaron los demás filtros
      $('#exp-table').innerHTML = '<p class="muted">Cargando…</p>';
      await ensure(rows.map((f) => f.isin));
      if (tok !== expToken) return;
    }
    const bret = bid ? benchRetOf(bid, pf) : null, bname = bid ? (S.benchRaw[bid]?.name || bid) : '';
    const parts = [];
    if (rf) parts.push(`retorno ${rf.op === 'ge' ? '≥' : '≤'} ${fNum(rf.val, 2)}%`);
    if (bid) parts.push(isNum(bret) ? `rindieron más que ${bname} (${fPct(bret)})` : `${bname} no tiene historia en ese período`);
    rows = rows.filter((f) => {
      f._fret = retOf(f, pf);
      if (!isNum(f._fret)) return false;
      if (rf && !(rf.op === 'ge' ? f._fret * 100 >= rf.val : f._fret * 100 <= rf.val)) return false;
      if (bid && !(isNum(bret) && f._fret > bret)) return false;   // estrictamente mayor; benchmark sin historia = no se puede comparar
      return true;
    });
    if (pf.per !== 'chart') fretLabel = 'Retorno: ' + retLabel(pf);
    note = `Filtro: ${parts.join(' y ')} en ${retLabel(pf)}. Los fondos sin historia en ese período quedan afuera.`;
  }
  $('#exp-title').textContent = `${rows.length} fondos`;
  $('#exp-note').textContent = note;
  if (rows.length > 250) { // sin acotar, calcular el periodo exigiria bajar el NAV de todo el universo (unos 8 MB)
    fundsTable($('#exp-table'), rows, { grupo: true, id: 'exp0', defSort: fretLabel ? 'fret' : 'aum', fret: fretLabel });
    $('#exp-table').insertAdjacentHTML('afterbegin', '<p class="muted small">Más de 250 fondos: se muestran los retornos estándar. Elegí una categoría o filtros para ver también el período elegido arriba.</p>');
    return;
  }
  $('#exp-table').innerHTML = '<p class="muted">Cargando…</p>';
  const R = await withDyn(rows);
  if (tok !== expToken) return;
  fundsTable($('#exp-table'), rows, { dyn: true, dynLabel: dynLabel(R), grupo: true, id: 'exp', defSort: fretLabel ? 'fret' : 'dyn', fret: fretLabel });
}
function exportCsv() {
  const el = $('#exp-table');
  if (!el._rows) return;
  const cols = el._cols.filter((c) => c.k !== 'name');
  const head = ['Fondo', 'ISIN', 'Categoría hoja', 'Categoría Morningstar', ...cols.map((c) => c.l)];
  const cell = (c, f) => (c.html && c.k === 'cia' ? f.cia : c.fmt ? c.fmt(f) : '');
  const lines = [head, ...el._rows.map((f) => [f.name, f.isin, f.grupo, f.cat, ...cols.map((c) => cell(c, f))])];
  const csv = '﻿' + lines.map((r) => r.map((x) => `"${String(x ?? '').replace(/"/g, '""')}"`).join(';')).join('\r\n');
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }));
  a.download = `fondos_${S.asof}.csv`; a.click();
}

/* ---------- Episodios ---------- */
async function renderEpisodes() {
  const e = S.events.find((x) => x.id === $('#e-event').value) || S.events[0];
  if (!e) return;
  const scope = $('#e-scope').value;
  const rows = scope === '__sel' ? S.sel.map((i) => S.by[i]).filter(Boolean) : S.funds.filter((f) => f.grupo === scope);
  $('#e-title').textContent = `${e.nombre}: ${fDate(e.desde)} → ${fDate(e.hasta)}`;
  $('#e-note').textContent = e.nota || '';
  if (!rows.length) { $('#e-table').innerHTML = '<p class="muted">No hay fondos elegidos: marcá fondos en cualquier tabla o elegí una categoría.</p>'; return; }
  $('#e-table').innerHTML = '<p class="muted">Cargando…</p>';
  await ensure(rows.map((f) => f.isin));
  const i0 = Math.max(0, idxLE(e.desde)), i1 = Math.max(0, idxLE(e.hasta));
  const out = rows.map((f) => {
    const a = S.navs[f.isin], s = a ? stats(a, i0, i1, false) : null;
    const bid = f.bm && S.benchRaw[f.bm.id] ? f.bm.id : f.catbm && S.benchRaw[f.catbm.id] ? f.catbm.id : null;
    const b = bid ? stats(benchArr(bid), i0, i1, false) : null;
    return { f, s, b, bname: bid ? S.benchRaw[bid].name : '' };
  }).sort((p, q) => (q.s?.ret ?? -9) - (p.s?.ret ?? -9));
  const sc = Math.max(0.02, (median(out.map((o) => Math.abs(o.s?.ret ?? 0))) || 0.05) * 2.5);
  $('#e-table').innerHTML = '<table><thead><tr><th style="width:28px"></th><th class="l">Fondo</th><th>Retorno</th><th>Máx. caída</th><th>Benchmark</th><th>Retorno bench.</th><th>Exceso (pp)</th></tr></thead><tbody>' +
    out.map((o) => `<tr class="${S.sel.includes(o.f.isin) ? 'sel' : ''}"><td><input type="checkbox" class="pick" data-i="${o.f.isin}" ${S.sel.includes(o.f.isin) ? 'checked' : ''}></td>` +
      `<td class="l name">${esc(o.f.name)}<div class="muted small">${esc(o.f.grupo)}</div></td>` +
      `<td class="${o.s ? '' : 'na'}" style="${heat(o.s?.ret, sc)}">${o.s ? fPct(o.s.ret) : 'n/d (sin historia)'}</td><td class="${o.s ? '' : 'na'}">${o.s ? fPct(o.s.mdd) : 'n/d'}</td>` +
      `<td class="l">${esc(o.bname) || '<span class="na">n/d</span>'}</td><td class="${o.b ? '' : 'na'}">${o.b ? fPct(o.b.ret) : 'n/d'}</td>` +
      `<td class="${o.s && o.b ? '' : 'na'}">${o.s && o.b ? fNum((o.s.ret - o.b.ret) * 100, 2) : 'n/d'}</td></tr>`).join('') + '</tbody></table>';
  $$('#e-table input.pick').forEach((c) => c.onchange = () => { if (!toggleSel(c.dataset.i, c.checked)) c.checked = false; });
}
function fillEventSelects() {
  const opts = S.events.map((e) => `<option value="${e.id}">${esc(e.nombre)} (${fDate(e.desde)} → ${fDate(e.hasta)})</option>`).join('');
  const cur = $('#r-event').value;
  $('#r-event').innerHTML = '<option value="">—</option>' + opts;
  $('#r-event').value = cur;
  const ce = $('#e-event').value;
  $('#e-event').innerHTML = opts; if (ce) $('#e-event').value = ce;
}

/* ---------- grafico ---------- */
function seriesData(a, R, kind, late) {
  const out = [];
  if (kind === 'cum' || kind === 'dd') {
    const b = baseVal(a, R.i0, late);
    if (Number.isNaN(b)) return null;
    let peak = b;
    for (let i = Math.max(R.i0, a.f); i <= R.i1; i++) {
      const v = a[i];
      if (Number.isNaN(v)) continue;
      if (v > peak) peak = v;
      out.push([S.cal[i], +(((kind === 'cum' ? v / b : v / peak) - 1) * 100).toFixed(2)]);
    }
  } else {
    for (let i = R.i0; i <= R.i1; i++) {
      const v = a[i], w = valAt(a, i - 252);
      if (!Number.isNaN(v) && !Number.isNaN(w) && i - 252 >= a.f - 5) out.push([S.cal[i], +((v / w - 1) * 100).toFixed(2)]);
    }
  }
  return out.length ? out : null;
}
function stdRet(a) { // retornos estandar de una serie (benchmark): mismas bases que el ETL
  const i1 = S.cal.length - 1, asof = S.asof, y = parse(asof).getUTCFullYear();
  const bases = { YTD: (y - 1) + '-12-31', '1A': addMonths(asof, -12), '3A': addMonths(asof, -36), '5A': addMonths(asof, -60) };
  const o = {};
  for (const [k, d] of Object.entries(bases)) {
    const s = stats(a, Math.max(0, idxLE(d)), i1, false);
    o[k] = s ? (k === '3A' ? Math.pow(1 + s.ret, 1 / 3) - 1 : k === '5A' ? Math.pow(1 + s.ret, 1 / 5) - 1 : s.ret) : null;
  }
  return o;
}
async function drawChart() {
  const has = S.sel.length > 0;
  $('#chart').hidden = !has; $('#chart-empty').hidden = has;
  if (!has) { $('#cmp').innerHTML = ''; $('#chart-sub').textContent = ''; return; }
  await ensure(S.sel);
  const bc = benchChoice(), ba = bc ? benchArr(bc.id) : null;
  let R = resolveRange();
  const sels = S.sel.filter((i) => S.navs[i]);
  if (R.max) { // "Máx": desde que todos tienen datos
    const start = Math.max(...sels.map((i) => S.navs[i].f), ba ? ba.f : 0);
    R = { ...R, i0: start, from: S.cal[start] };
  }
  const late = R.max, series = [], skipped = [];
  sels.forEach((i) => {
    const d = seriesData(S.navs[i], R, S.kind, late);
    if (!d || (S.kind !== 'roll' && !isNum(baseVal(S.navs[i], R.i0, late)))) { skipped.push(S.by[i].name); return; }
    series.push({ name: S.by[i].name, type: 'line', showSymbol: false, data: d, color: colorOf(i), lineStyle: { width: 2 } });
  });
  if (ba) {
    const d = seriesData(ba, R, S.kind, late);
    if (d) series.push({ name: bc.name, type: 'line', showSymbol: false, data: d, color: BM_COLOR, lineStyle: { width: 1.6, type: 'dashed' } });
  }
  const evs = S.events.filter((e) => (S.showEvents || (S.range.mode === 'event' && e.id === S.range.event)) && e.hasta >= R.from && e.desde <= R.to);
  let lanes = 1;
  if (series.length && evs.length) {
    // Episodios que se pisan (en fechas o porque el rótulo no entra en la franja): cada uno va en un carril propio, con el rótulo a distinta altura y color alterno.
    const days = Math.max(1, daysBetween(R.from, R.to)), pxDay = Math.max(200, $('#chart').clientWidth - 80) / days;
    const laneItems = [], placed = evs.map((e) => {
      const a = e.desde < R.from ? R.from : e.desde, b = e.hasta > R.to ? R.to : e.hasta;
      const a0 = daysBetween(R.from, a), b0 = daysBetween(R.from, b), txt = (e.nombre.length * 6 + 14) / pxDay;   // txt = días que ocupa el rótulo
      const right = days - a0 < txt;   // no entra hacia la derecha: se ancla al borde derecho de la franja
      const x0 = right ? Math.min(a0, b0 - txt) : a0, x1 = right ? b0 : Math.max(b0, a0 + txt);
      let l = laneItems.findIndex((it) => it.every(([p, q]) => x1 < p || x0 > q));
      if (l < 0) { l = laneItems.length; laneItems.push([]); }
      laneItems[l].push([x0, x1]);
      return { e, a, b, l, right };
    });
    lanes = laneItems.length;
    series[0].markArea = { silent: true, label: { color: cssVar('--ink2'), fontSize: 10, position: 'insideTopLeft' },
      data: placed.map(({ e, a, b, l, right }) => [{ name: e.nombre, xAxis: a, label: { offset: [right ? -2 : 2, l * 13], position: right ? 'insideTopRight' : 'insideTopLeft' }, itemStyle: { color: l % 2 ? 'rgba(110,151,194,0.20)' : 'rgba(168,120,90,0.20)' } }, { xAxis: b }]) };
  }
  if (!S.chart) {
    S.chart = echarts.init($('#chart'));
    window.addEventListener('resize', () => S.chart.resize());
    window.addEventListener('beforeprint', () => S.chart && S.chart.resize());
    window.addEventListener('afterprint', () => S.chart && S.chart.resize());
  }
  const unit = '%';
  S.chart.setOption({
    animation: false, color: palette(), textStyle: { color: cssVar('--ink2') }, legend: { top: 0, type: 'scroll', textStyle: { fontSize: 11, color: cssVar('--ink2') }, pageTextStyle: { color: cssVar('--ink2') } },
    grid: { left: 56, right: 24, top: 40 + (lanes > 1 ? (lanes - 1) * 13 : 0), bottom: 62 },
    tooltip: { trigger: 'axis', confine: true, backgroundColor: cssVar('--card'), borderColor: cssVar('--grid'), textStyle: { color: cssVar('--ink') }, formatter: (ps) => {
      const rows = [...ps].sort((a, b) => b.value[1] - a.value[1]);
      return `<b>${fDate(rows[0].value[0])}</b><br>` + rows.map((p) => `${p.marker}${esc(p.seriesName)}: <b>${(p.value[1]).toLocaleString('es-AR', nf(2))}${unit}</b>`).join('<br>');
    } },
    xAxis: { type: 'time', axisLabel: { color: cssVar('--muted') } },
    yAxis: { type: 'value', scale: true, axisLabel: { formatter: (v) => v.toLocaleString('es-AR') + unit, color: cssVar('--muted') }, splitLine: { lineStyle: { color: cssVar('--grid') } } },
    dataZoom: [{ type: 'inside' }, { type: 'slider', height: 18, bottom: 8 }],
    series,
  }, true);
  S.chart.resize();
  $('#bm-note').textContent = S.bm === 'auto' && !bc ? 'Ningún fondo elegido tiene un benchmark con serie en Morningstar: elegí uno de la lista.' : '';
  const kindName = { cum: 'Retorno acumulado desde', dd: 'Caída desde el máximo del período, desde', roll: 'Retorno móvil de 12 meses, entre' }[S.kind];
  $('#chart-sub').textContent = `${kindName} ${fDate(R.from)} hasta ${fDate(R.to)}${R.max ? ' (desde que todos tienen datos)' : ''}`;
  renderCompare(R, sels, bc, ba, skipped, late);
  const names = S.sel.map((i) => S.by[i]?.name).join(' · ');
  $('#print-head').textContent = `Fondos IEB — ${names}. ${fDate(R.from)} a ${fDate(R.to)}${bc ? '. Benchmark: ' + bc.name : ''}. Datos al ${fDate(S.asof)}. Generado por ${S.me.email}.`;
}
function renderCompare(R, sels, bc, ba, skipped, late) {
  const rows = sels.map((i) => ({ f: S.by[i], c: colorOf(i), s: stats(S.navs[i], R.i0, R.i1, late), m: S.by[i].m }));
  const brow = ba ? { f: { name: bc.name, isin: '' }, c: BM_COLOR, s: stats(ba, R.i0, R.i1, late), m: { ...stdRet(ba) } } : null;
  const all = brow ? [...rows, brow] : rows;
  const sc = statCols(rows.map((r) => r.f));   // YTM / duracion / P/E, solo si algun fondo elegido los tiene
  const cell = (v, d = 2) => `<td class="${isNum(v) && !Number.isNaN(v) ? '' : 'na'}">${isNum(v) && !Number.isNaN(v) ? fPct(v, d) : 'n/d'}</td>`;
  const hc = (v) => `<td class="${isNum(v) ? '' : 'na'}" style="${heat(v, 0.25)}">${fPct(v)}</td>`;
  const ex = (r) => (r.s && brow?.s ? `<td>${fNum((r.s.ret - brow.s.ret) * 100, 2)}</td>` : '<td class="na">n/d</td>');
  $('#cmp').innerHTML = '<table><thead><tr><th class="l">Fondo</th><th>Retorno del período</th><th>Anualizado</th><th>Volatilidad</th><th>Máx. caída</th>' + (brow ? '<th>Exceso vs bench. (pp)</th>' : '') +
    '<th>YTD</th><th>1A</th><th>3A anual</th><th>5A anual</th><th>Gasto %</th><th>AuM (USD MM)</th>' + sc.map((c) => `<th>${esc(c.l)}</th>`).join('') + '</tr></thead><tbody>' +
    all.map((r) => `<tr><td class="l name"><i style="display:inline-block;width:10px;height:10px;border-radius:50%;background:${r.c};margin-right:6px"></i>${esc(r.f.name)}<div class="muted small">${esc(r.f.isin)}${r.f.cat ? ' · ' + esc(r.f.cat) : ''}</div></td>` +
      (r.s ? hc(r.s.ret) : '<td class="na">n/d</td>') + cell(r.s?.ann) + cell(r.s?.vol, 1) + cell(r.s?.mdd, 1) + (brow ? (r === brow ? '<td></td>' : ex(r)) : '') +
      hc(r.m.YTD) + hc(r.m['1A']) + hc(r.m['3A']) + hc(r.m['5A']) +
      `<td>${r.f.ongoing != null ? fNum(r.f.ongoing, 2) : '<span class="na">—</span>'}</td><td>${r.f.aum != null ? fNum(r.f.aum / 1e6) : '<span class="na">—</span>'}</td>` +
      sc.map((c) => { const v = r.f.isin ? c.html(r.f) : 'n/d'; return `<td class="${v === 'n/d' ? 'na' : ''}">${v}</td>`; }).join('') + '</tr>').join('') + '</tbody></table>' +
    (skipped.length ? `<p class="small err">Sin historia suficiente en este período, no se grafican: ${esc(skipped.join(', '))}.</p>` : '');
}

/* ---------- PDF comparativo (informe del Fund Comparator) ---------- */
async function downloadReport() {
  if (!S.sel.length) { toast('Elegí al menos un fondo'); return; }
  const b = $('#btn-pdf'), txt = b.textContent;
  b.disabled = true; b.textContent = 'Generando informe… (20-60 s)';
  try {
    // el informe usa el benchmark del primer fondo elegido, salvo que se haya elegido un indice de la lista
    const bm = S.bm !== 'none' && S.bm !== 'auto' ? '&bm=' + encodeURIComponent(S.bm) : '';
    const r = await api(`/api/report?isins=${S.sel.join(',')}${bm}`);
    if (!r.ok) { const j = await r.json().catch(() => ({})); throw new Error(j.error || 'error ' + r.status); }
    const a = document.createElement('a');
    a.href = URL.createObjectURL(await r.blob());
    a.download = `Comparacion_fondos_${S.asof}.pdf`; a.click();
    toast('PDF generado');
  } catch (e) {
    if (e.message !== 'login requerido') toast('No se pudo generar el PDF: ' + e.message);
  } finally { b.disabled = false; b.textContent = txt; }
}

/* ---------- altas y episodios propios ---------- */
async function loadMine() {
  const r = await api('/api/altas'), a = await r.json();
  const mine = Array.isArray(a) ? a.filter((x) => x.usuario === S.me.email) : [];
  $('#a-mine').innerHTML = mine.length ? mine.map((x) => `<div>${esc(x.isin)} · ${esc(x.nombre)} — <b>${esc(x.estado)}</b>${x.respuesta ? ' (' + esc(x.respuesta) + ')' : ''}</div>`).join('') : '<span class="muted">Todavía no pediste ninguno.</span>';
}
async function renderAltasAdmin() {
  const a = await (await api('/api/altas')).json();
  if (!a.length) { $('#altas-admin').innerHTML = '<p class="muted">No hay pedidos.</p>'; return; }
  $('#altas-admin').innerHTML = '<p class="small muted">Al aprobar, sumá el ISIN a etl/altas_aprobadas.csv (grupo,isin): aparece en la próxima corrida nocturna.</p><table><thead><tr><th class="l">ISIN</th><th class="l">Fondo</th><th class="l">Categoría Morningstar</th><th class="l">Pidió</th><th class="l">Motivo</th><th>Estado</th><th class="l">Respuesta</th><th></th></tr></thead><tbody>' +
    a.map((x) => `<tr data-id="${x.id}"><td class="l">${esc(x.isin)}</td><td class="l name">${esc(x.nombre)}<div class="muted small">${esc(x.gestora)}</div></td><td class="l">${esc(x.categoria)}</td><td class="l">${esc(x.usuario)}<div class="muted small">${fDate(x.fecha)}</div></td><td class="l name">${esc(x.motivo)}</td>` +
      `<td><select>${['pendiente', 'agregado', 'rechazado'].map((e) => `<option ${e === x.estado ? 'selected' : ''}>${e}</option>`).join('')}</select></td><td class="l"><input value="${esc(x.respuesta)}" size="22"></td><td><button class="ghost">Guardar</button></td></tr>`).join('') + '</tbody></table>';
  $$('#altas-admin tr[data-id]').forEach((tr) => $('button', tr).onclick = async () => {
    const r = await post('/api/altas?id=' + tr.dataset.id, { estado: $('select', tr).value, respuesta: $('input', tr).value });
    toast(r.ok ? 'Guardado' : 'No se pudo guardar');
  });
}

/* ---------- estado en la URL (para compartir una comparacion) ---------- */
function saveHash() {
  const p = new URLSearchParams();
  if (S.sel.length) p.set('f', S.sel.join(','));
  p.set('p', S.range.mode === 'preset' ? S.range.key : S.range.mode === 'event' ? 'e:' + S.range.event : `c:${S.range.from}:${S.range.to}`);
  p.set('b', S.bm); p.set('k', S.kind);
  history.replaceState(null, '', '#' + p.toString());
}
function loadHash() {
  const p = new URLSearchParams(location.hash.slice(1));
  (p.get('f') || '').split(',').filter((i) => S.by[i]).slice(0, MAX_SEL).forEach((i) => S.sel.push(i));
  const r = p.get('p') || '';
  if (PRESETS.includes(r)) S.range = { mode: 'preset', key: r, from: '', to: '', event: '' };
  else if (r.startsWith('e:') && S.events.some((e) => e.id === r.slice(2))) S.range = { mode: 'event', key: '', from: '', to: '', event: r.slice(2) };
  else if (r.startsWith('c:')) { const [, a, b] = r.split(':'); S.range = { mode: 'custom', key: '', from: a, to: b, event: '' }; }
  if (p.get('b')) S.bm = p.get('b');
  if (['cum', 'dd', 'roll'].includes(p.get('k'))) S.kind = p.get('k');
}

/* ---------- vistas ---------- */
let rt = 0;
function refresh() { // se vuelve a calcular lo que depende del periodo
  clearTimeout(rt);
  rt = setTimeout(() => {
    if (S.view === 'explorador') renderExplorer();
    if (S.view === 'panorama' && S.group) renderGroup(false);
    drawChart();
  }, 60);
}
function showView(v) {
  S.view = v;
  $$('#tabs button[data-view]').forEach((b) => b.classList.toggle('on', b.dataset.view === v));
  ['panorama', 'explorador', 'episodios', 'altas'].forEach((x) => { $('#v-' + x).hidden = x !== v; });
  $('#range-bar').hidden = v === 'altas' || v === 'episodios';
  if (v === 'explorador') renderExplorer();
  if (v === 'episodios') renderEpisodes();
  if (v === 'altas') renderAltasAdmin();
}

/* Boton "Actualizar precios" (solo administradores, solo en el servidor: en el HTML compartido no existe /api/actualizar). */
async function estadoActualizar() {
  try {
    const r = await api('/api/actualizar'); if (!r.ok) return;
    const j = await r.json();
    $('#btn-actualizar').hidden = !j.admin;
    $('#btn-actualizar').disabled = !!j.corriendo;
    $('#act-estado').textContent = j.corriendo ? 'Actualizando precios… (10 a 30 min; podés seguir usando el portal)'
      : j.ok === false ? 'La última actualización falló: ' + (j.motivo || '') : '';
    if (j.corriendo) setTimeout(estadoActualizar, 20000);
    else if (S.actualizando) { S.actualizando = false; if (j.ok) location.reload(); }
  } catch (e) { /* sin servidor */ }
}
$('#btn-actualizar').onclick = async () => {
  if (!confirm('Esto baja los precios de Morningstar y tarda entre 10 y 30 minutos. ¿Actualizar ahora?')) return;
  const r = await api('/api/actualizar', { method: 'POST' });
  if (r.status === 409) alert('Ya hay una actualización en curso.');
  else if (!r.ok) alert('No se pudo iniciar: ' + ((await r.json()).error || r.status));
  S.actualizando = true; estadoActualizar();
};

async function init() {
  S.me = await (await api('/api/me')).json();
  $('#who').textContent = S.me.email;
  $('#tab-altas').hidden = !S.me.admin;
  estadoActualizar();
  S.idx = await loadData('funds.json.gz');
  S.funds = S.idx.funds; S.funds.forEach((f) => { S.by[f.isin] = f; });
  S.idx.inst = S.idx.inst || {};   // clases institucionales por fondo: se registran como fondos para poder graficarlas, pero no entran en listados ni filtros
  for (const [pid, cls] of Object.entries(S.idx.inst)) {
    const p = S.by[pid];
    if (!p) continue;
    cls.forEach((c) => { S.by[c.isin] = { ...p, ...c, name: c.name + ' (inst.)', isInst: true, tilt: null, stars: null, sub: p.sub, strategy: '', docs: [] }; });
  }
  S.asof = S.idx.asof;
  S.cal = buildCal(S.idx.cal_start, S.idx.n_days);
  if (S.cal[S.cal.length - 1] !== S.asof) console.warn('calendario y fecha de corte no coinciden', S.cal[S.cal.length - 1], S.asof);
  S.benchRaw = await loadData('bench.json.gz');
  $('#asof').textContent = `Datos al ${fDate(S.asof)}` + (S.idx.n_lag ? ` · ${S.idx.n_lag} fondos con NAV de 1 a 5 días antes` : '');
  $('#h-mes').textContent = ['Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio', 'Julio', 'Agosto', 'Septiembre', 'Octubre', 'Noviembre', 'Diciembre'][+S.asof.slice(5, 7) - 1] + ' ' + S.asof.slice(0, 4);
  pintarBotonTema(); $('#btn-tema').onclick = cambiarTema;

  if (SA) { // version para compartir: sin altas, sin PDF del servidor, sin salir
    ['#btn-pdf', 'a[href="/api/auth/logout"]'].forEach((s) => { $(s).hidden = true; });
    $('#who').textContent = 'Versión para compartir (borrador)';
  }
  const base = SA ? SA.episodios : await (await fetch('episodios.json')).json();
  let custom = [];
  try { custom = await (await api('/api/eventos')).json(); } catch (e) { console.warn(e); }
  S.events = [...base, ...custom.map((e) => ({ ...e, propio: true, nota: `Cargado por ${e.autor}` }))].sort((a, b) => a.desde.localeCompare(b.desde));
  loadHash();

  $('#presets').innerHTML = PRESETS.map((k) => `<button data-k="${k}">${k === 'MAX' ? 'Máx' : k}</button>`).join('');
  $$('#presets button').forEach((b) => b.onclick = () => setRange({ mode: 'preset', key: b.dataset.k }));
  $('#r-apply').onclick = () => {
    const a = $('#r-from').value, b = $('#r-to').value;
    if (!a || !b || a >= b) { toast('Elegí un rango válido (desde < hasta)'); return; }
    setRange({ mode: 'custom', from: a, to: b });
  };
  $('#r-event').onchange = (e) => (e.target.value ? setRange({ mode: 'event', event: e.target.value }) : setRange({ mode: 'preset', key: '1A' }));
  fillEventSelects();
  $('#r-event').value = S.range.mode === 'event' ? S.range.event : '';

  $('#c-bm').innerHTML = '<option value="none">Sin benchmark</option><option value="auto">Automático (el de los fondos elegidos)</option>' +
    Object.entries(S.idx.refs).map(([n, id]) => `<option value="${id}">${esc(n)}</option>`).join('');
  $('#c-bm').value = S.bm;
  $('#c-bm').onchange = (e) => { S.bm = e.target.value; saveHash(); drawChart(); };
  $('#c-events').onchange = (e) => { S.showEvents = e.target.checked; drawChart(); };
  $$('#kinds button').forEach((b) => { b.classList.toggle('on', b.dataset.k === S.kind); b.onclick = () => { S.kind = b.dataset.k; $$('#kinds button').forEach((x) => x.classList.toggle('on', x === b)); saveHash(); drawChart(); }; });
  $('#btn-print').onclick = () => { if (!S.sel.length) { toast('Elegí al menos un fondo'); return; } window.print(); };
  $('#btn-pdf').onclick = downloadReport;
  $('#btn-goto').onclick = () => $('#chart-panel').scrollIntoView({ behavior: 'smooth' });
  $('#btn-clear').onclick = () => { S.sel = []; onSelChange(); };
  $('#sv-sel').onchange = (e) => applySaved(e.target.value);
  $('#sv-save').onclick = saveSelection;
  $('#sv-del').onclick = deleteSaved;
  loadSaved();
  $$('#tabs button[data-view]').forEach((b) => b.onclick = () => showView(b.dataset.view));

  // Explorador
  fillSelect($('#f-grupo'), S.idx.grupos.filter((g) => S.funds.some((f) => f.grupo === g)), 'Todas');
  fillSelect($('#f-cat'), [...new Set(S.funds.map((f) => f.cat).filter(Boolean))].sort(), 'Todas');
  fillSelect($('#f-cia'), [...new Set(S.funds.map((f) => f.cia).filter(Boolean))].sort(), 'Todas');
  $('#f-rbm').innerHTML = '<option value="">Sin comparar</option>' + Object.entries(S.idx.refs).map(([n, id]) => `<option value="${id}">${esc(n)}</option>`).join('');
  $$('.filters input,.filters select').forEach((el) => { if (el.id.startsWith('f-')) el.oninput = () => { clearTimeout(S.ft); S.ft = setTimeout(renderExplorer, 250); }; });
  fillSubSelect(); fillTiltSelect();
  $('#f-rper').innerHTML = RET_PER.map(([k, l]) => `<option value="${k}">${esc(l)}</option>`).join('');
  $('#f-rper').value = '1A';
  $('#f-grupo').addEventListener('input', () => { fillSubSelect(); fillTiltSelect(); });
  $('#f-reset').onclick = () => { $$('.filters [id^=f-]').forEach((el) => { if (el.type === 'checkbox') el.checked = true; else el.value = ''; }); $('#f-rper').value = '1A'; fillSubSelect(); fillTiltSelect(); renderExplorer(); };
  $('#btn-csv').onclick = exportCsv;

  // Episodios
  $('#e-scope').innerHTML = '<option value="__sel">Mi selección del gráfico</option>' + S.idx.grupos.filter((g) => S.funds.some((f) => f.grupo === g)).map((g) => `<option>${esc(g)}</option>`).join('');
  $('#e-scope').value = S.idx.grupos[0];
  $('#e-event').onchange = renderEpisodes; $('#e-scope').onchange = renderEpisodes;

  // Altas y episodios propios
  $('#btn-alta').onclick = () => { $('#a-msg').textContent = ''; $('#dlg-alta').showModal(); if (SA) $('#a-mine').parentElement.querySelectorAll('h4,#a-mine').forEach((x) => { x.hidden = true; }); else loadMine(); };
  $('#a-close').onclick = () => $('#dlg-alta').close();
  $('#alta-form').onsubmit = async (e) => {
    e.preventDefault();
    const m = $('#a-msg'), txt = $('#a-isin').value.trim(), motivo = $('#a-motivo').value.trim();
    if (SA) { // versión para compartir: no hay servidor; se arma un mail con el pedido
      const subj = encodeURIComponent('Pedido de alta de fondo en el portal: ' + txt), body = encodeURIComponent(`Fondo (ISIN o nombre): ${txt}\nMotivo: ${motivo || '-'}\n`);
      location.href = `mailto:${ALTA_MAIL}?subject=${subj}&body=${body}`;
      m.className = 'small ok'; m.textContent = 'Se abrió tu correo con el pedido armado: enviálo para que quede registrado.';
      return;
    }
    m.className = 'small'; m.textContent = 'Verificando contra Morningstar…';
    const r = await post('/api/altas', { isin: txt, motivo }), j = await r.json();
    if (r.ok) {
      m.className = 'small ok';
      m.textContent = j.verificado ? `Pedido enviado: ${j.nombre}${j.categoria ? ' (' + j.categoria + ')' : ''}.` : `Pedido enviado por nombre (“${j.nombre}”): lo revisa el administrador, que busca el ISIN.`;
      const subj = encodeURIComponent('Pedido de alta de fondo en el portal: ' + txt), body = encodeURIComponent(`Fondo (ISIN o nombre): ${txt}
Motivo: ${motivo || '-'}
`);
      m.insertAdjacentHTML('beforeend', ` <a href="mailto:${ALTA_MAIL}?subject=${subj}&body=${body}">Avisar por mail</a>`);
      $('#a-isin').value = ''; $('#a-motivo').value = ''; loadMine();
    } else { m.className = 'small err'; m.textContent = j.error || 'No se pudo enviar'; }
  };
  $('#r-newev').onclick = () => { $('#ev-msg').textContent = ''; $('#dlg-ev').showModal(); };
  $('#ev-close').onclick = () => $('#dlg-ev').close();
  $('#ev-form').onsubmit = async (e) => {
    e.preventDefault();
    const r = await post('/api/eventos', { nombre: $('#ev-nombre').value, desde: $('#ev-desde').value, hasta: $('#ev-hasta').value }), j = await r.json();
    if (!r.ok) { $('#ev-msg').className = 'small err'; $('#ev-msg').textContent = j.error || 'No se pudo guardar'; return; }
    const pisa = S.events.filter((x) => x.desde <= j.hasta && x.hasta >= j.desde).map((x) => x.nombre);   // episodios con los que se superpone
    S.events.push({ ...j, propio: true, nota: `Cargado por ${j.autor}` }); S.events.sort((a, b) => a.desde.localeCompare(b.desde));
    fillEventSelects(); $('#dlg-ev').close(); setRange({ mode: 'event', event: j.id });
    toast(pisa.length ? `Episodio guardado. Ojo: se superpone con ${pisa.slice(0, 2).join(' y ')}${pisa.length > 2 ? '…' : ''}` : (SA ? 'Episodio guardado en este navegador' : 'Episodio guardado para todos'));
  };

  $('#heat-open').onclick = () => { Object.keys(S.idx.subs).forEach((g) => S.open.add(g)); renderHeat(); };
  $('#heat-close').onclick = () => { S.open.clear(); renderHeat(); };
  showView('panorama');
  renderHeat(); renderBest();
  setRange({});
  onSelChange();
}
init().catch((e) => { console.error(e); document.body.insertAdjacentHTML('afterbegin', `<p style="padding:20px;color:#a33">No se pudo cargar el portal: ${esc(e.message)}</p>`); });

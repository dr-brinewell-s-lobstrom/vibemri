// Playback: the event stream, the playhead, the cursors and the controls.
import { World, churn, lineCount } from './map.js';

const $ = id => document.getElementById(id);
const HUES = ['#338ced', '#e24d8b', '#d28e05', '#9887ef', '#0aac23'];   // one each, in order of appearance, then grey; never the added/removed colours
const SPEEDS = [.25, .5, 1, 2, 4, 8, 16, 32, 64];
const REACH = .35;                              // share of an event spent getting there before the change lands
const calm = matchMedia('(prefers-reduced-motion: reduce)').matches;

let world, evs, agents, T, total, done, playing, speed = 1, live, ready, wear = false, picked, hovered, project, source, wake = 0, gen = 0;
const cam = { x: 0, y: 0, z: 1, auto: true }, view = { w: 1, h: 1, dpr: 1 };
const map = $('map'), g = map.getContext('2d'), line = $('line'), lg = line.getContext('2d');

function reset() {
  world = new World(); evs = []; agents = new Map(); T = 0; total = 0; done = 0; playing = false; live = false; ready = false;
  picked = hovered = null; cam.auto = true; stir(); panel();
}
const stir = (ms = 1500) => { wake = Math.max(wake, performance.now() + ms); };

// ---- loading

async function load(path, rec = '', want = null) {
  const me = ++gen;
  source?.abort(); source = new AbortController();
  reset(); project = path;
  try {
    const info = await api('/api/project?path=' + encodeURIComponent(path));
    if (me !== gen) return;
    $('name').textContent = info.name; document.title = info.name + ' – Cartography'; $('recwrap').hidden = false;
    // Vendored projects can bring tens of thousands of commits of other people's work: those start unticked.
    want ??= info.repos.filter(r => !r.rel || r.changes <= 2000).map(r => r.rel);
    repos(info, want);
    const old = info.repos.flatMap(p => p.recordings.filter(r => r.events).map(r => ({ ...r, id: p.rel + '|' + r.id, rel: p.rel }))).sort((a, b) => b.started - a.started);
    $('rec').replaceChildren(new Option('Project history, then live', ''),
      ...old.map(r => new Option(`Recording ${r.rel && r.rel + ', '}${new Date(r.started * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })} (${r.events} change${r.events > 1 ? 's' : ''})`, r.id)));
    $('rec').value = rec;
    const [only, rid] = rec ? rec.split('|') : [];
    if (!rec && !want.length) { $('status').textContent = 'Tick at least one repository.'; return; }
    const q = new URLSearchParams({ path, repos: rec ? only : want.join('|'), rec: rid ?? '' });
    const res = await fetch('/api/events?' + q, { signal: source.signal });
    if (!res.ok) throw new Error((await res.json()).error);
    const rd = res.body.pipeThrough(new TextDecoderStream()).getReader();
    let tail = '';
    for (;;) {
      const { value, done: end } = await rd.read();
      if (end || me !== gen) break;
      const rows = (tail + value).split('\n'); tail = rows.pop();
      for (const r of rows) if (r) take(JSON.parse(r), path, rec, want);
      if (!ready) $('status').textContent = `Reading history: ${evs.length.toLocaleString()} changes`;
    }
    if (me === gen) $('status').textContent = 'Connection to the Cartography server lost. Reload to reconnect.';
  } catch (e) { if (e.name !== 'AbortError' && me === gen) $('status').textContent = e.message; }
}

function repos(info, want) {
  $('repos').hidden = info.repos.length < 2;
  $('repsum').textContent = `Repositories: ${want.length} of ${info.repos.length}`;
  const boxes = info.repos.map(r => {
    const c = el('input'); c.type = 'checkbox'; c.checked = want.includes(r.rel); c.value = r.rel;
    c.onchange = () => load(project, '', boxes.map(b => b.querySelector('input')).filter(b => b.checked).map(b => b.value));
    return el('label', null, c, r.rel || r.name, el('small', plural(r.changes, 'commit')));
  });
  $('replist').replaceChildren(...boxes);
}

function take(m, path, rec, want) {
  if (m.error) throw new Error(m.error);
  if (m.reset) return load(path, rec, want);
  if (m.ready) {
    $('status').textContent = '';
    if (!ready) {
      ready = true;
      if (m.live && !rec) goLive();
      else if (evs.length) { setSpeed(SPEEDS.find(s => total / s <= 120) ?? 64); play(true); }
      else { $('status').textContent = 'No commits yet. Changes appear here as they are recorded.'; live = true; }
    }
    return stir();
  }
  m.churn = m.ch.reduce((s, c) => s + churn(c), 0);
  m.s = total; m.d = Math.min(2.4, .55 + .1 * Math.log2(1 + m.churn) + .04 * Math.min(m.ch.length, 20));
  // Agents working at the same moment move at the same moment.
  const p = evs.at(-1);
  if (p?.live && m.live && p.who !== m.who && m.t - p.t <= 3) m.s = p.s + .2;
  m.a = Math.max(m.s + m.d * REACH, p ? p.a + .01 : 0); total = Math.max(total, m.s + m.d); evs.push(m);
  if (!agents.has(m.who)) {                    // people and live agents each draw on the full set; names tell them apart
    const nth = [...agents.values()].filter(a => a.live === m.live && a.name !== 'Before recording').length;
    agents.set(m.who, { name: m.who, live: m.live, color: (m.who !== 'Before recording' && HUES[nth]) || '#9c9c9c', cur: [], seen: -1e9 });
  }
  bars = null; stir();
}

const api = async url => { const r = await fetch(url), j = await r.json(); if (!r.ok) throw new Error(j.error); return j; };

// ---- the playhead

const upto = t => { let a = 0, b = evs.length; while (a < b) { const m = (a + b) >> 1; evs[m].a <= t ? a = m + 1 : b = m; } return a; };

function moveTo(t) {
  T = Math.max(0, Math.min(total, t));
  const want = upto(T), jump = Math.abs(want - done) > 40;
  while (done < want) world.step(evs[done], done++, false);
  while (done > want) world.step(evs[--done], done, true);
  if (jump) world.ghosts = [];
  stir();
}
function seek(t) { live = false; moveTo(t); panel(); }
function play(on) { if (on && T >= total && !live) moveTo(0); playing = on; if (!on) live = false; stir(); panel(); }
function goLive() { live = true; playing = true; moveTo(total); panel(); }
function setSpeed(s) { speed = s; $('speed').value = s; }
const jumpTo = i => { if (evs[i]) { playing = false; seek(evs[i].a + .001); } };

// ---- frames

let last = 0;
function frame(now) {
  requestAnimationFrame(frame);
  const dt = Math.min(.1, (now - last) / 1000); last = now;
  if (playing && T < total) {
    const rate = live ? Math.max(1, (total - T) / 3) : speed, before = done;
    moveTo(T + dt * rate);
    if (done !== before) panel();
    if (T >= total && !live) { playing = false; panel(); }
  }
  if (now > wake) return;
  const k = calm ? 1 : 1 - Math.exp(-dt * (speed > 8 && !live ? 14 : 7));
  if (world.settle(k)) stir(200);
  if (cam.auto) fit(k);
  paint(now, k);
}

function fit(k) {
  const m = 26, z = Math.min((view.w - m * 2) / world.w, (view.h - m * 2 - 20) / world.h, 3);
  const x = (view.w - world.w * z) / 2, y = (view.h - 20 - world.h * z) / 2;
  if (Math.abs(z - cam.z) / z + Math.abs(x - cam.x) / 500 + Math.abs(y - cam.y) / 500 > .001) stir(200);
  cam.z += (z - cam.z) * k; cam.x += (x - cam.x) * k; cam.y += (y - cam.y) * k;
}

function paint(now, k) {
  g.setTransform(1, 0, 0, 1, 0, 0); g.clearRect(0, 0, map.width, map.height);
  const span = 2.6 * (playing && !live ? Math.max(1, speed ** .6) : 1), glow = new Map(), rings = [];
  for (let i = done - 1; i >= 0 && i > done - 300; i--) {
    const e = evs[i], age = (T - e.a) / span; if (age > 1) break;
    const color = agents.get(e.who).color;
    for (const c of e.ch) {
      if (!glow.has(c.f)) glow.set(c.f, { v: (1 - age) ** 1.4, color, c });
      if (age < .4 && c.f.vis && rings.length < 80) rings.push([c.f.vis, age / .4, color, churn(c)]);
    }
  }
  world.draw(g, cam, view, { glow, wear, picked, hovered });
  g.setTransform(view.dpr, 0, 0, view.dpr, 0, 0);
  for (const [v, a, color, n] of rings) {
    g.globalAlpha = 1 - a; g.strokeStyle = color; g.lineWidth = 2;
    g.beginPath(); g.arc((v.x + v.w / 2) * cam.z + cam.x, (v.y + v.h / 2) * cam.z + cam.y, 6 + a * (12 + 7 * Math.log2(1 + n)), 0, 7); g.stroke();
  }
  g.globalAlpha = 1;
  cursors(k);
  timeline();
}

function cursors(k) {
  // Each event under the playhead sends its author's cursors out: one per file, up to 40.
  let i = Math.min(done, evs.length - 1);
  while (i >= 0 && evs[i].s > T) i--;
  const active = new Map(), crowd = new Map();
  for (let j = i; j >= 0 && j > i - 12; j--) if ((j === i || evs[j].s + evs[j].d > T) && !active.has(evs[j].who)) active.set(evs[j].who, evs[j]);
  for (const e of active.values()) {
    const who = agents.get(e.who), spots = [];
    for (const c of [...e.ch].sort((a, b) => churn(b) - churn(a)).slice(0, 40)) {
      const f = c.f ?? world.files.get(c.from ?? c.p), v = f?.vis ?? world.dirs.get(c.p.slice(0, c.p.lastIndexOf('/')))?.vis;
      if (v) spots.push([v.x + v.w * .55, v.y + Math.min(v.h * .55, 60)]);
    }
    who.seen = T; crowd.set(e.who, e.ch.length);
    const home = who.cur[0] ?? { x: spots[0]?.[0] ?? world.w / 2, y: world.h + 40 };
    spots.forEach((s, n) => { const c = who.cur[n] ??= { x: home.x, y: home.y }; c.tx = s[0]; c.ty = s[1]; c.fade = 1; });
    who.cur.forEach((c, n) => { if (n && n >= spots.length) c.fade -= k * .3; });
    who.cur = who.cur.filter((c, n) => !n || c.fade > 0);
  }
  const quick = calm ? 1 : Math.min(1, k * (live ? 1 : Math.max(1, Math.sqrt(speed))));
  for (const who of agents.values()) {
    const idle = Math.abs(T - who.seen) / (8 * Math.max(1, speed));
    if (idle > 1 && !live) { who.cur = []; continue; }
    if (T < who.seen) who.seen = T;
    who.cur.forEach((c, n) => {
      if (c.tx === undefined) return;
      const dx = c.tx - c.x, dy = c.ty - c.y; c.x += dx * quick; c.y += dy * quick;
      if (Math.abs(dx) + Math.abs(dy) > .5) stir(200);
      if (n && !active.has(who.name)) { c.fade -= k * .3; if (c.fade <= 0) return; }
      const x = c.x * cam.z + cam.x, y = c.y * cam.z + cam.y;
      g.globalAlpha = Math.max(.35, 1 - idle * .8) * (n ? Math.max(0, c.fade) * .9 : 1);
      g.fillStyle = who.color; g.strokeStyle = '#fff'; g.lineWidth = 1.5; g.lineJoin = 'round';
      g.beginPath(); g.moveTo(x, y); g.lineTo(x + 4.5, y + 15); g.lineTo(x + 8, y + 9); g.lineTo(x + 15, y + 7); g.closePath(); g.fill(); g.stroke();
      if (n && who.cur.length > 4) return;                       // a swarm carries one label with its size
      const tag = who.cur.length > 4 ? `${who.name} ×${crowd.get(who.name) ?? who.cur.length}` : who.name;
      g.font = '600 11.5px system-ui, sans-serif'; const w = g.measureText(tag).width + 12;
      g.beginPath(); g.roundRect(x + 12, y + 13, w, 18, 4); g.fill();
      g.fillStyle = '#0b0b0b'; g.textBaseline = 'middle'; g.fillText(tag, x + 18, y + 22.5);
    });
    who.cur = who.cur.filter((c, n) => !n || c.fade > 0);
  }
  g.globalAlpha = 1;
}

// ---- timeline

let bars, over = null;
function timeline() {
  const w = line.clientWidth, h = 54, d = view.dpr;
  if (line.width !== Math.round(w * d)) { line.width = Math.round(w * d); line.height = h * d; bars = null; }
  const n = Math.max(1, Math.floor(w / 4));
  if (!bars) { bars = Array.from({ length: n }, () => [0, 0]); for (const e of evs) { const b = bars[Math.min(n - 1, Math.floor(e.a / total * n))]; b[0] += e.churn; if (e.live) b[1] = 1; } }
  const top = Math.log1p(Math.max(1, ...bars.map(b => b[0]))), x = total ? T / total * w : 0;
  lg.setTransform(d, 0, 0, d, 0, 0); lg.clearRect(0, 0, w, h); lg.fillStyle = '#191919'; lg.fillRect(0, 0, w, h);
  bars.forEach(([v, l], i) => {
    if (!v) return;
    const t = Math.max(2, Math.log1p(v) / top * (h - 10));
    lg.fillStyle = i * 4 <= x ? (l ? '#efefef' : '#9c9c9c') : (l ? '#666' : '#474747'); lg.fillRect(i * 4, h - t, 3, t);
  });
  lg.fillStyle = '#efefef'; lg.fillRect(Math.max(0, Math.min(w - 2, x - 1)), 0, 2, h);
  if (over !== null) { lg.fillStyle = 'rgba(255,255,255,.35)'; lg.fillRect(over, 0, 1, h); }
}

// ---- side panel. Repository text goes in through textContent only.

const el = (tag, text, ...kids) => { const e = document.createElement(tag); if (text != null) e.textContent = text; e.append(...kids); return e; };
const plural = (n, w) => `${n.toLocaleString()} ${w}${n === 1 ? '' : 's'}`;
const stamp = t => new Date(t * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
const sides = c => c.h.reduce((s, h) => [s[0] + lineCount(h[2]), s[1] + lineCount(h[1])], [0, 0]);

function panel() {
  const e = evs[done - 1];
  $('play').textContent = playing ? '⏸' : '▶'; $('play').setAttribute('aria-label', playing ? 'Pause' : 'Play');
  $('live').classList.toggle('on', live);
  $('when').textContent = evs.length ? `${e ? stamp(e.t) : 'Before the first change'}  ·  change ${done.toLocaleString()} of ${evs.length.toLocaleString()}` : '';
  line.setAttribute('aria-valuemin', 0); line.setAttribute('aria-valuemax', evs.length); line.setAttribute('aria-valuenow', done);
  $('msg').textContent = e ? e.msg : project ? 'Start of history' : 'No project open';
  $('by').replaceChildren(); $('sums').textContent = ''; $('files').replaceChildren(); $('areas').replaceChildren();
  if (e) {
    const dot = el('i'); dot.style.background = agents.get(e.who).color; $('by').append(dot, e.who);
    const all = e.ch.map(c => [c, ...sides(c)]).sort((a, b) => b[1] + b[2] - a[1] - a[2]);
    $('sums').textContent = `${plural(e.ch.length, 'file')}, ${all.reduce((s, a) => s + a[1], 0).toLocaleString()} lines added, ${all.reduce((s, a) => s + a[2], 0).toLocaleString()} removed`;
    for (const [c, a, r] of all.slice(0, 7)) {
      const name = el('span', '\u200e' + c.p); name.title = c.from ? `${c.from} → ${c.p}` : c.p;
      $('files').append(el('li', null, name, el('b', { A: 'new ', D: 'deleted ', R: 'moved ' }[c.op] ?? ''), el('b', c.bin ? 'binary' : `+${a} −${r}`)));
    }
    if (all.length > 7) $('files').append(el('li', `and ${all.length - 7} more`));
    const by = new Map();
    for (const x of evs.slice(Math.max(0, done - 20), done)) for (const c of x.ch) { const p = (c.f?.path ?? c.p).split('/'); const k = p.length > 1 ? p.slice(0, Math.min(2, p.length - 1)).join('/') : 'top level'; by.set(k, (by.get(k) ?? 0) + churn(c)); }
    const rank = [...by].sort((a, b) => b[1] - a[1]).slice(0, 8);
    for (const [k, v] of rank) { const bar = el('i'); bar.style.width = v / rank[0][1] * 100 + '%'; $('areas').append(el('li', null, el('div', null, el('span', k), el('b', v.toLocaleString())), bar)); }
  }
  $('pick').hidden = !picked;
  if (picked) {
    $('pickname').textContent = picked.path;
    $('pickinfo').textContent = `${plural(lineCount(picked.text), 'line')}, ${plural(picked.hist.length, 'change')} so far`;
    $('hist').replaceChildren(...picked.hist.slice(-200).reverse().map(i => { const b = el('button', evs[i].msg, el('small', `${evs[i].who}, ${stamp(evs[i].t)}`)); b.setAttribute('aria-current', i === done - 1); b.onclick = () => jumpTo(i); return el('li', null, b); }));
  }
}

function legend() {
  const key = (color, text, cls = '') => { const i = el('i'); i.style.background = color; i.className = cls; return el('span', null, i, text); };
  $('legend').replaceChildren(...(wear ? [el('span', 'Fewest changes'), ...['#26222f', '#3a3158', '#544692', '#7463c4', '#9887ef', '#c5bbfa'].map(c => key(c, '')), el('span', 'Most changes')]
    : [key('#00a888', 'Lines added'), key('#e76624', 'Lines removed', 'cut'), el('span', 'Outline: who changed it')]));
}

// ---- controls

$('speed').append(...SPEEDS.map(s => new Option(s + '×', s)));
$('speed').onchange = e => { setSpeed(+e.target.value); live = false; panel(); };
$('play').onclick = () => play(!playing);
$('start').onclick = () => { playing = false; seek(0); };
$('prev').onclick = () => done > 1 ? jumpTo(done - 2) : (playing = false, seek(0));
$('next').onclick = () => jumpTo(done);
$('live').onclick = goLive;
$('fit').onclick = () => { cam.auto = true; stir(); };
$('rec').onchange = e => load(project, e.target.value);
$('unpick').onclick = () => { picked = null; panel(); stir(); };
const mode = w => { wear = w; $('modeA').setAttribute('aria-pressed', !w); $('modeW').setAttribute('aria-pressed', w); legend(); stir(); };
$('modeA').onclick = () => mode(false); $('modeW').onclick = () => mode(true);

addEventListener('keydown', e => {
  if ($('picker').open || e.ctrlKey || e.metaKey || e.altKey || /INPUT|SELECT/.test(e.target.tagName)) return;
  const act = { ' ': $('play'), ArrowLeft: $('prev'), ArrowRight: $('next'), Home: $('start'), End: $('live'), f: $('fit') }[e.key];
  if (e.key === ' ' && e.target.tagName === 'BUTTON') return;
  if (act) act.click();
  else if (e.key === 'ArrowUp' || e.key === 'ArrowDown') { setSpeed(SPEEDS[Math.max(0, Math.min(SPEEDS.length - 1, SPEEDS.indexOf(speed) + (e.key === 'ArrowUp' ? 1 : -1)))]); live = false; panel(); }
  else return;
  e.preventDefault();
});

line.onpointerdown = e => { line.setPointerCapture(e.pointerId); playing = false; seek(e.offsetX / line.clientWidth * total); };
line.onpointermove = e => {
  over = e.offsetX; stir(100);
  if (line.hasPointerCapture(e.pointerId)) seek(e.offsetX / line.clientWidth * total);
  const n = evs[Math.max(0, upto(e.offsetX / line.clientWidth * total) - 1)]; line.title = n ? `${n.msg}\n${n.who}, ${stamp(n.t)}` : '';
};
line.onpointerleave = () => { over = null; stir(100); };

let grab = null;
map.onpointerdown = e => { map.setPointerCapture(e.pointerId); grab = { x: e.offsetX, y: e.offsetY, cx: cam.x, cy: cam.y, moved: false }; };
map.onpointermove = e => {
  if (grab) {
    const dx = e.offsetX - grab.x, dy = e.offsetY - grab.y;
    if (grab.moved || Math.hypot(dx, dy) > 4) { grab.moved = true; map.classList.add('drag'); cam.auto = false; cam.x = grab.cx + dx; cam.y = grab.cy + dy; stir(); }
    return;
  }
  const f = world.at((e.offsetX - cam.x) / cam.z, (e.offsetY - cam.y) / cam.z);
  if (f !== hovered) { hovered = f; stir(200); }
  $('tip').hidden = !f;
  if (f) {
    $('tip').replaceChildren(f.path, el('small', `${f.bin ? 'Binary' : plural(lineCount(f.text), 'line')}, ${plural(f.hist.length, 'change')}, last by ${evs[f.hist.at(-1)]?.who}`));
    $('tip').style.left = Math.min(e.offsetX + 14, view.w - $('tip').offsetWidth - 6) + 'px'; $('tip').style.top = Math.min(e.offsetY + 14, view.h - $('tip').offsetHeight - 6) + 'px';
  }
};
map.onpointerup = () => { if (grab && !grab.moved) { picked = hovered; panel(); stir(); } grab = null; map.classList.remove('drag'); };
map.onpointerleave = () => { hovered = null; $('tip').hidden = true; stir(200); };
map.addEventListener('wheel', e => {
  e.preventDefault(); cam.auto = false;
  const z = Math.max(.02, Math.min(12, cam.z * Math.exp(-e.deltaY * .0015))), r = z / cam.z;
  cam.x = e.offsetX - (e.offsetX - cam.x) * r; cam.y = e.offsetY - (e.offsetY - cam.y) * r; cam.z = z; stir();
}, { passive: false });

new ResizeObserver(() => {
  view.w = $('stage').clientWidth; view.h = $('stage').clientHeight; view.dpr = devicePixelRatio || 1;
  map.width = Math.round(view.w * view.dpr); map.height = Math.round(view.h * view.dpr); stir();
}).observe($('stage'));

// ---- folder picker

async function browse(dir) {
  try {
    const b = await api('/api/browse?dir=' + encodeURIComponent(dir ?? ''));
    $('perr').textContent = ''; $('path').value = b.dir; $('openthis').disabled = false;
    $('drives').replaceChildren(...(b.drives.length > 1 ? b.drives : []).map(d => { const x = el('button', d); x.onclick = () => browse(d); return x; }));
    const row = (text, go, git) => { const x = el('button', text, ...(git ? [el('small', 'git project')] : [])); x.onclick = go; return el('li', null, x); };
    $('dirs').replaceChildren(...(b.up ? [row('↑ Parent folder', () => browse(b.up))] : []),
      ...b.dirs.map(d => row(d.name, () => d.git ? choose(d.path) : browse(d.path), d.git)));
    if (!b.dirs.length) $('dirs').append(el('li', 'No folders here.'));
  } catch (e) { $('perr').textContent = e.message; }
}
function choose(path) { $('picker').close(); location.hash = encodeURIComponent(path); }
$('open').onclick = () => { $('picker').showModal(); browse(project ? project.replace(/\/[^/]*$/, '/') : ''); };
$('cancel').onclick = () => $('picker').close();
$('openthis').onclick = () => choose($('path').value);
$('go').onsubmit = e => { e.preventDefault(); browse($('path').value); };

const fromHash = () => { const p = decodeURIComponent(location.hash.slice(1)); if (p) load(p); else $('open').click(); };
addEventListener('hashchange', fromHash);
reset(); legend(); requestAnimationFrame(frame); fromHash();
window.cartography = { get state() { return { T, total, done, n: evs.length, playing, live, ready, speed, files: world.files, w: world.w, h: world.h, agents }; }, seek, jumpTo };   // for test/

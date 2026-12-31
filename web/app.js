// Playback: the event stream, the playhead, the cursors and the controls.
import { World, churn, lineCount, isDoc, PAPER, WEAR } from './map.js';
import { FPS, setup as setupFilm } from './film.js';

const $ = id => document.getElementById(id);
const HUES = ['#338ced', '#e24d8b', '#d28e05', '#9887ef', '#0aac23'];   // one each, in order of appearance, then grey; never the added/removed colours
const SPEEDS = [.25, .5, 1, 2, 4, 8, 16, 32, 64, Infinity];   // Infinity is 'max'
const PLAIN = new Set(['Before recording', 'Outside Claude']);
const REACH = .35;                              // share of an event spent getting there before the change lands
const calm = matchMedia('(prefers-reduced-motion: reduce)').matches;

let share = localStorage.vibemri === 'share', resume = null, relive = false;
let totals, pushes, turns, cards, shownTurn, shownChange, world, evs, agents, T, total, done, playing, speed = 1, widest = 0, lastStep = 0, live, ready, wear = false, picked, hovered, project, source, wake = 0, gen = 0;
const cam = { x: 0, y: 0, z: 1, auto: true }, view = { w: 1, h: 1, dpr: 1 };
const map = $('map'), line = $('line'), lg = line.getContext('2d');
let g = map.getContext('2d'), film = null;      // while a video renders, g is its canvas and the page holds still

function reset() {
  totals = new Map(); pushes = []; turns = new Map(); cards = []; shownTurn = shownChange = null; $('prompts').replaceChildren();
  world = new World(); evs = []; agents = new Map(); T = 0; total = 0; widest = lastStep = 0; done = 0; playing = false; live = false; ready = false;
  picked = hovered = null; cam.auto = true; stir(); panel();
}
const stir = (ms = 1500) => { wake = Math.max(wake, performance.now() + ms); };

// ---- loading

function splash(on) {                          // the picture, until there is a map to show
  $('splash').hidden = !on; $('wait').hidden = !project;
}

// The server went away, most likely to be restarted. Wait for it, then reload the page itself, since
// it may have changed too, and carry on from the same place.
async function lost(want) {
  const me = gen, back = { path: project, want, live, at: live ? null : evs[done - 1]?.c ?? null };
  live = false; panel();
  $(ready ? 'status' : 'wait').textContent = 'Connection lost. Reconnecting…';
  sessionStorage.back = JSON.stringify(back);
  for (;;) {
    await new Promise(r => setTimeout(r, 700));
    if (me !== gen) return;                     // another project was opened meanwhile
    try { if ((await fetch('/style.css', { cache: 'no-store' })).ok) return location.reload(); } catch {}
  }
}

async function load(path, want = null) {
  const me = ++gen;
  source?.abort(); source = new AbortController();
  reset(); project = path; splash(true);
  try {
    const info = await api('/api/project?path=' + encodeURIComponent(path));
    if (me !== gen) return;
    $('name').textContent = info.name; document.title = info.name + ' – VibeMRI';
    // Vendored projects can bring tens of thousands of commits of other people's work: those start unticked.
    if (info.locked) { share = true; $('modeP').disabled = true; }
    audience();
    // When sharing, so do repositories never pushed, if there is a published one to show instead.
    const some = share && info.repos.some(r => r.published);
    want ??= info.repos.filter(r => (!r.rel || r.changes <= 2000) && (!some || r.published)).map(r => r.rel);
    repos(info, want);
    if (!want.length) { $('wait').textContent = 'Tick at least one repository.'; return; }
    const q = new URLSearchParams({ path, repos: want.join('|'), mode: share ? 'share' : 'private' });
    const res = await fetch('/api/events?' + q, { signal: source.signal });
    if (!res.ok) throw new Error((await res.json()).error);
    const rd = res.body.pipeThrough(new TextDecoderStream()).getReader();
    let tail = ''; $('wait').textContent = 'Reading history and saved prompts…';
    for (;;) {
      const { value, done: end } = await rd.read().catch(e => { if (e.name === 'AbortError') throw e; return { done: true }; });   // broken is as good as ended
      if (end || me !== gen) break;
      const rows = (tail + value).split('\n'); tail = rows.pop();
      for (const r of rows) if (r) take(JSON.parse(r), path, want);
      if (!ready) $('wait').textContent = evs.length ? `Reading history: ${evs.length.toLocaleString()} events` : 'Reading history and saved prompts…';
    }
    if (me === gen) lost(want);
  } catch (e) { if (e.name !== 'AbortError' && me === gen) $(ready ? 'status' : 'wait').textContent = e.message; }
}

function repos(info, want) {
  $('repos').hidden = info.repos.length < 2;
  $('repsum').textContent = `Repositories: ${want.length} of ${info.repos.length}`;
  const boxes = info.repos.map(r => {
    const c = el('input'); c.type = 'checkbox'; c.checked = want.includes(r.rel); c.value = r.rel;
    c.onchange = () => load(project, boxes.map(b => b.querySelector('input')).filter(b => b.checked).map(b => b.value));
    return el('label', null, c, r.rel || r.name, el('small', plural(r.changes, 'commit')));
  });
  $('replist').replaceChildren(...boxes);
}

function take(m, path, want) {
  if (film) { film.later.push(() => take(m, path, want)); return; }
  if (m.error) throw new Error(m.error);
  if (m.reset) return load(path, want);
  if (m.ready) {
    $('status').textContent = '';
    if (!ready) {
      ready = true; splash(false);
      if (relive) { relive = false; goLive(); }
      else if (resume !== null) { let i = evs.length - 1; while (i > 0 && evs[i].c > resume) i--; resume = null; jumpTo(i); }
      else if (m.live) goLive();
      else if (evs.length) { setSpeed(Math.min(64, SPEEDS.find(s => total / s <= 180))); play(true); }
      else { $('status').textContent = 'No commits yet. Changes appear here as they are recorded.'; live = true; }
    }
    return stir();
  }
  m.churn = m.ch.reduce((s, c) => s + churn(c), 0);
  m.s = total; m.d = m.k === 'prompt' ? (m.n === 0 ? .3 : .9) : m.k === 'push' ? 1.8 : m.k === 'read' ? .04 : m.k === 'touch' ? .25 : Math.min(2.4, .55 + .1 * Math.log2(1 + m.churn) + .04 * Math.min(m.ch.length, 20));
  // Agents working at the same moment move at the same moment.
  const p = evs.at(-1);
  m.i = evs.length; m.nc = (p?.nc ?? 0) + (m.k ? 0 : 1); m.lc = m.k ? p?.lc ?? -1 : m.i;     // changes so far, and the latest one
  if (p?.live && m.live && p.who !== m.who && m.t - p.t <= 3) m.s = p.s + .2;
  m.a = Math.max(m.s + m.d * REACH, p ? p.a + .01 : 0); total = Math.max(total, m.s + m.d); evs.push(m);
  if (m.k !== 'read') { widest = Math.max(widest, m.a - lastStep); lastStep = m.a; }
  if (m.k === 'prompt') card(m);
  if (m.k === 'push') pushes.push(m);
  turns.get(m.turn)?.evs.push(m);
  if (m.who && !agents.has(m.who)) {                    // models draw on the full set, and so do subagents and people; names tell them apart
    const nth = [...agents.values()].filter(a => a.name.startsWith('Claude') === m.who.startsWith('Claude') && !PLAIN.has(a.name)).length;
    agents.set(m.who, { name: m.who, live: m.live, color: (!PLAIN.has(m.who) && HUES[nth]) || '#9c9c9c', cur: [], seen: -1e9 });
  }
  bars = null; stir();
}

const api = async url => { const r = await fetch(url), j = await r.json(); if (!r.ok) throw new Error(j.error); return j; };

// ---- the playhead

const upto = t => { let a = 0, b = evs.length; while (a < b) { const m = (a + b) >> 1; evs[m].a <= t ? a = m + 1 : b = m; } return a; };

const areaOf = path => { const p = path.split('/'); return p.length > 1 ? p.slice(0, Math.min(2, p.length - 1)).join('/') : 'top level'; };
// Running totals go by where a file was when it changed, so moving it later takes nothing away from an area.
function tally(e, sign) { for (const c of e.ch) { const k = areaOf(c.p), n = (totals.get(k) ?? 0) + sign * churn(c); n ? totals.set(k, n) : totals.delete(k); } }

function moveTo(t) {
  T = Math.max(0, Math.min(total, t));
  const want = upto(T), jump = Math.abs(want - done) > 40;
  while (done < want) { tally(evs[done], 1); world.step(evs[done], done++, false); }
  while (done > want) { world.step(evs[--done], done, true); tally(evs[done], -1); }
  if (jump) world.ghosts = [];
  stir();
}
function seek(t) { live = false; moveTo(t); panel(); }
function play(on) { if (on && T >= total && !live) moveTo(0); playing = on; if (!on) live = false; stir(); panel(); }
function goLive() { live = true; playing = true; moveTo(total); panel(); }
function setSpeed(s) { speed = s; $('speed').value = s; }
const jumpTo = i => { if (evs[i]) { playing = false; seek(evs[i].a + .001); } };

// ---- frames

// However fast it plays, no two steps share a frame: each prompt, edit, change and push is on
// screen for at least one frame of a 60 fps video. File reads in between may arrive together.
const HOLD = 1000 / FPS - 1;                     // the 1 ms absorbs timer rounding, which would cost a second frame
let held = 0;
// 'max' is the speed that crosses the widest gap between two steps in one HOLD. Every step then takes the
// minimum, so nothing faster exists without skipping.
const pace = () => speed === Infinity ? Math.max(widest, total - lastStep) / (HOLD / 1000) : speed;
const speedName = s => s === Infinity ? 'max' : s + '×';
const nextStep = i => { while (i < evs.length && evs[i].k === 'read') i++; return evs[i]?.a ?? Infinity; };
function advance(now, t) {
  let i = done; while (i < evs.length && evs[i].k === 'read') i++;
  if ((evs[i]?.a ?? Infinity) <= t) {
    if (now < held) t = evs[i].a - 1e-4;
    else { t = Math.min(t, nextStep(i + 1) - 1e-4); held = now + HOLD; }
  }
  moveTo(Math.max(T, t));
}

let last = 0;
function frame(now) {
  requestAnimationFrame(frame);
  if (film) return;
  const dt = Math.min(.1, (now - last) / 1000); last = now;
  if (playing && T < total) {
    const rate = live ? Math.max(1, (total - T) / 3) : pace(), before = done;
    advance(now, T + dt * rate);
    if (done !== before && (evs[done - 1]?.lc !== shownChange || evs[done - 1]?.k === 'push' || turnAt() !== shownTurn)) panel();
    if (T >= total && !live) { playing = false; panel(); }
  }
  if (now > wake) return;
  const k = calm ? 1 : Math.max(playing && !live && pace() > 8 ? .5 : 0, 1 - Math.exp(-dt * 7));     // fast playback must show a change at once
  if (world.settle(k)) stir(200);
  if (cam.auto) fit(Math.min(k, 1 - Math.exp(-dt * 9)));
  paint(now, k);
}

function fit(k) {
  const m = 26, z = Math.min((view.w - m * 2) / world.w, (view.h - m * 2 - 20) / world.h, 3);
  const x = (view.w - world.w * z) / 2, y = (view.h - 20 - world.h * z) / 2;
  if (Math.abs(z - cam.z) / z + Math.abs(x - cam.x) / 500 + Math.abs(y - cam.y) / 500 > .001) stir(200);
  cam.z += (z - cam.z) * k; cam.x += (x - cam.x) * k; cam.y += (y - cam.y) * k;
}

function paint(now, k) {
  g.setTransform(1, 0, 0, 1, 0, 0); g.clearRect(0, 0, g.canvas.width, g.canvas.height);
  const span = 2.6 * (playing && !live ? Math.max(1, pace() ** .6) : 1), glow = new Map(), rings = [], beams = [];
  for (let i = done - 1; i >= 0 && i > done - 1500; i--) {
    const e = evs[i], age = (T - e.a) / span; if (age > 1) break;
    if (e.k === 'push' && age < .75) beams.push([e, age / .75]);
    if (e.k === 'prompt' || e.k === 'push') continue;
    const color = agents.get(e.who).color;
    if (e.k) {
      if (e.f && !glow.has(e.f)) glow.set(e.f, { v: (1 - age) ** 1.4 * (e.k === 'read' ? .7 : 1), color, faint: e.k === 'read' });
      continue;
    }
    for (const c of e.ch) {
      if (!glow.has(c.f)) glow.set(c.f, { v: (1 - age) ** 1.4, color, c });
      if (age < .4 && c.f.vis && rings.length < 80) rings.push([c.f.vis, age / .4, color, churn(c)]);
    }
  }
  world.draw(g, cam, view, { glow, wear, picked, hovered });
  g.setTransform(view.dpr, 0, 0, view.dpr, 0, 0);
  links();
  for (const [v, a, color, n] of rings) {
    g.globalAlpha = 1 - a; g.strokeStyle = color; g.lineWidth = 2;
    g.beginPath(); g.arc((v.x + v.w / 2) * cam.z + cam.x, (v.y + v.h / 2) * cam.z + cam.y, 6 + a * (12 + 7 * Math.log2(1 + n)), 0, 7); g.stroke();
  }
  for (const [e, a] of beams) {                 // a push: the published region flares, and says where it went
    const v = world.dirs.get(e.at)?.vis ?? { x: 0, y: 0, w: world.w, h: world.h };
    const x = v.x * cam.z + cam.x, y = v.y * cam.z + cam.y, w = v.w * cam.z, h = v.h * cam.z, out = a * 16;
    g.globalAlpha = 1 - a; g.strokeStyle = '#fff'; g.lineWidth = 3; g.strokeRect(x - out, y - out, w + out * 2, h + out * 2);
    g.globalAlpha = Math.min(1, (1 - a) * 2); g.font = '600 14px system-ui, sans-serif';
    const text = `↑ ${e.first ? 'First push' : 'Pushed'} to ${e.label}`, tw = g.measureText(text).width + 20;
    const tx = Math.max(6, Math.min(view.w - tw - 6, x + (w - tw) / 2)), ty = Math.max(6, y + h / 2 - 15);
    g.fillStyle = '#efefef'; g.beginPath(); g.roundRect(tx, ty, tw, 30, 6); g.fill();
    g.fillStyle = '#0b0b0b'; g.textBaseline = 'middle'; g.fillText(text, tx + 10, ty + 16);
  }
  g.globalAlpha = 1;
  cursors(k);
  if (!film) timeline();
}

function cursors(k) {
  // Each event under the playhead sends its author's cursors out: one per file, up to 40.
  let i = Math.min(done, evs.length - 1);
  while (i >= 0 && evs[i].s > T) i--;
  const active = new Map(), crowd = new Map();
  for (let j = i; j >= 0 && j > i - 40; j--) if (evs[j].who && (j === i || evs[j].s + evs[j].d > T) && !active.has(evs[j].who)) active.set(evs[j].who, evs[j]);
  for (const e of active.values()) {
    const who = agents.get(e.who), spots = [];
    if (e.f?.vis) spots.push([e.f.vis.x + e.f.vis.w * .55, e.f.vis.y + Math.min(e.f.vis.h * .55, 60)]);
    for (const c of [...e.ch].sort((a, b) => churn(b) - churn(a)).slice(0, 40)) {
      const f = c.f ?? world.files.get(c.from ?? c.p), v = f?.vis ?? world.dirs.get(c.p.slice(0, c.p.lastIndexOf('/')))?.vis;
      if (v) spots.push([v.x + v.w * .55, v.y + Math.min(v.h * .55, 60)]);
    }
    who.seen = T; crowd.set(e.who, e.ch.length); if (!spots.length) continue;
    const home = who.cur[0] ?? { x: spots[0]?.[0] ?? world.w / 2, y: world.h + 40 };
    spots.forEach((s, n) => { const c = who.cur[n] ??= { x: home.x, y: home.y }; c.tx = s[0]; c.ty = s[1]; c.fade = 1; });
    who.cur.forEach((c, n) => { if (n && n >= spots.length) c.fade -= k * .3; });
    who.cur = who.cur.filter((c, n) => !n || c.fade > 0);
  }
  const tags = [];
  const quick = calm ? 1 : Math.min(1, k * (live ? 1 : Math.max(1, Math.sqrt(pace()))));
  for (const who of agents.values()) {
    const idle = Math.abs(T - who.seen) / (8 * Math.max(1, pace()));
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
      const lx = Math.min(x + 12, view.w - w - 4); let ly = y + 13;
      for (let n = 0; n < 6 && tags.some(t => lx < t[0] + t[2] && lx + w > t[0] && ly < t[1] + 19 && ly + 19 > t[1]); n++) ly += 20;
      tags.push([lx, ly, w]);
      g.beginPath(); g.roundRect(lx, ly, w, 18, 4); g.fill();
      g.fillStyle = '#0b0b0b'; g.textBaseline = 'middle'; g.fillText(tag, lx + 6, ly + 9.5);
    });
    who.cur = who.cur.filter((c, n) => !n || c.fade > 0);
  }
  g.globalAlpha = 1;
}

// ---- what led to what. Within one prompt: the documents it brought in, and the code changed after them.

let web = { key: '' };
function weave(turn, upTo) {
  const key = turn.id + upTo;
  if (web.key === key) return web.edges;
  const edges = new Map(), docs = [];           // docs: most recently read or edited last
  const join = (from, f, e) => { const k = (from ? from.born : 'p') + '>' + f.born; edges.delete(k); edges.set(k, { from, to: f, e }); };
  const bring = f => { const n = docs.indexOf(f); if (n >= 0) docs.splice(n, 1); docs.push(f); };
  for (const e of turn.evs) {
    if (e.i >= upTo) break;
    const wrote = e.k === 'read' ? [] : e.k === 'touch' ? [e.f] : e.ch.filter(c => c.op !== 'D').map(c => c.f);
    if (e.k === 'read') { if (e.f && isDoc(e.p)) { join(null, e.f, e); bring(e.f); } continue; }
    const code = wrote.filter(f => f && !isDoc(f.path)), papers = wrote.filter(f => f && isDoc(f.path)), from = docs.slice(-3);
    for (const f of code) from.length ? from.forEach(d => join(d, f, e)) : join(null, f, e);
    for (const f of papers) { join(null, f, e); bring(f); }
  }
  web = { key, edges: [...edges.values()].slice(-160) };
  return web.edges;
}

function links() {
  const turn = turns.get(turnAt());
  if (!turn) return;
  const box = $('stage').getBoundingClientRect(), r = turn.card.getBoundingClientRect(), wide = r.width > 0;
  const start = film ? [0, film.y] : [wide ? 0 : view.w / 2, wide ? Math.max(12, Math.min(view.h - 12, r.top + r.height / 2 - box.top)) : 0];
  const mid = f => [(f.vis.x + f.vis.w / 2) * cam.z + cam.x, (f.vis.y + f.vis.h / 2) * cam.z + cam.y];
  const edges = weave(turn, done), thin = Math.min(1, 14 / Math.max(1, edges.length)) * .5 + .12;
  for (const { from, to, e } of edges) {
    if (!to.vis || (from && !from.vis)) continue;
    const [x0, y0] = from ? mid(from) : start, [x1, y1] = mid(to), age = Math.max(0, (T - e.a) / (1.1 * (playing && !live ? Math.max(1, pace() ** .6) : 1)));
    const bend = Math.max(40, Math.abs(x1 - x0) * .4), cx = from ? (x0 + x1) / 2 + (y0 - y1) * .18 : x0 + bend, cy = from ? (y0 + y1) / 2 + (x1 - x0) * .18 : y0;
    g.globalAlpha = age < 1 ? 1 - age * (1 - thin) : thin;
    g.strokeStyle = from ? PAPER : '#efefef'; g.lineWidth = age < 1 ? 2 : 1;
    g.beginPath(); g.moveTo(x0, y0); g.quadraticCurveTo(cx, cy, x1, y1); g.stroke();
    if (age < 1 && !calm) {                     // the signal travelling along it
      const a = 1 - (1 - age) ** 2, b = 1 - a;
      g.globalAlpha = 1; g.fillStyle = '#fff'; g.beginPath(); g.arc(b * b * x0 + 2 * a * b * cx + a * a * x1, b * b * y0 + 2 * a * b * cy + a * a * y1, 3, 0, 7); g.fill();
    }
  }
  g.globalAlpha = 1;
}

// ---- prompts

const turnAt = () => { for (let i = done - 1, n = 0; i >= 0 && n < 60; i--, n++) if (evs[i].turn || !evs[i].k) return evs[i].turn ?? null; return null; };

function card(m) {
  if (turns.has(m.id)) return;
  const b = el('button', null, el('small', stamp(m.t)), el('p', m.text ?? `Prompt ${turns.size + 1}`));
  b.onclick = () => jumpTo(m.i);
  const li = el('li', null, b);
  if (m.n === 0) li.className = 'idle';
  turns.set(m.id, { id: m.id, card: li, evs: [] }); $('prompts').append(li);
}

function prompts() {
  const id = turnAt(), turn = turns.get(id), e = evs[evs[done - 1]?.lc];
  $('nolink').textContent = !evs.length || turn ? '' : !turns.size ? 'No saved prompts were found for this project.' : e ? 'No saved prompt is linked to this change.' : '';
  if (id === shownTurn) return;
  turns.get(shownTurn)?.card.removeAttribute('aria-current');
  shownTurn = id;
  if (!turn) return;
  turn.card.setAttribute('aria-current', 'true');
  const show = () => turn.id === shownTurn && turn.card.scrollIntoView({ block: 'center' });
  show(); requestAnimationFrame(show);          // twice: cards off screen only have an estimated height until drawn
}

// ---- timeline

let bars, over = null;
function timeline(lg = line.getContext('2d'), w = line.clientWidth, h = 54, d = view.dpr) {
  if (lg.canvas === line && line.width !== Math.round(w * d)) { line.width = Math.round(w * d); line.height = h * d; bars = null; }
  const n = Math.max(1, Math.floor(w / 4));
  if (bars?.length !== n) { bars = Array.from({ length: n }, () => [0, 0, 0]); for (const e of evs) { const b = bars[Math.min(n - 1, Math.floor(e.a / total * n))]; if (e.k) { if (e.k === 'prompt') b[2] = 1; continue; } b[0] += e.churn; if (e.live) b[1] = 1; } }
  const top = Math.log1p(Math.max(1, ...bars.map(b => b[0]))), x = total ? T / total * w : 0;
  lg.setTransform(d, 0, 0, d, 0, 0); lg.clearRect(0, 0, w, h); lg.fillStyle = '#191919'; lg.fillRect(0, 0, w, h);
  bars.forEach(([v, l, p], i) => {
    if (p) { lg.fillStyle = i * 4 <= x ? '#efefef' : '#666'; lg.fillRect(i * 4, 0, 3, 3); }
    if (!v) return;
    const t = Math.max(2, Math.log1p(v) / top * (h - 14));
    lg.fillStyle = i * 4 <= x ? (l ? '#efefef' : '#9c9c9c') : (l ? '#666' : '#474747'); lg.fillRect(i * 4, h - t, 3, t);
  });
  for (const e of pushes) {                     // pushes: a flag at the foot of the line
    const px = e.a / total * w; lg.fillStyle = e.a <= T ? '#fff' : '#9c9c9c';
    lg.beginPath(); lg.moveTo(px, h - 9); lg.lineTo(px + 4.5, h); lg.lineTo(px - 4.5, h); lg.closePath(); lg.fill();
    lg.strokeStyle = '#191919'; lg.lineWidth = 1; lg.stroke();
  }
  lg.fillStyle = '#efefef'; lg.fillRect(Math.max(0, Math.min(w - 2, x - 1)), 0, 2, h);
  if (over !== null) { lg.fillStyle = 'rgba(255,255,255,.35)'; lg.fillRect(over, 0, 1, h); }
}

// ---- side panel. Repository text goes in through textContent only.

const el = (tag, text, ...kids) => { const e = document.createElement(tag); if (text != null) e.textContent = text; e.append(...kids); return e; };
const plural = (n, w) => `${n.toLocaleString()} ${w}${n === 1 ? '' : 's'}`;
const stamp = t => new Date(t * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
const sides = c => c.h.reduce((s, h) => [s[0] + lineCount(h[2]), s[1] + lineCount(h[1])], [0, 0]);

function ranked(at) {                           // the areas with most lines changed, as [name, lines]
  const by = wear ? totals : new Map(), near = [];
  for (let i = at.lc; i >= 0 && near.length < 20; i = i ? evs[i - 1].lc : -1) near.push(evs[i]);
  if (!wear) for (const x of near) for (const c of x.ch) { const k = areaOf(c.f?.path ?? c.p); by.set(k, (by.get(k) ?? 0) + churn(c)); }
  return [...by].sort((a, b) => b[1] - a[1]).slice(0, 8);
}

function panel() {
  const at = evs[done - 1], e = evs[at?.lc];
  shownChange = at?.lc; prompts();
  $('play').textContent = playing ? '⏸' : '▶'; $('play').setAttribute('aria-label', playing ? 'Pause' : 'Play');
  $('live').classList.toggle('on', live);
  $('when').textContent = evs.length ? `${at ? stamp(at.t) : 'Before the first change'}  ·  change ${(at?.nc ?? 0).toLocaleString()} of ${evs.at(-1).nc.toLocaleString()}` : '';
  line.setAttribute('aria-valuemin', 0); line.setAttribute('aria-valuemax', evs.length); line.setAttribute('aria-valuenow', done);
  $('msg').textContent = e ? e.msg : project ? 'Start of history' : 'No project open';
  $('by').replaceChildren(); $('sums').textContent = ''; $('files').replaceChildren(); $('areas').replaceChildren();
  if (e) {
    const dot = el('i'); dot.style.background = agents.get(e.who).color; $('by').append(dot, e.by && e.by !== e.who ? `${e.who}, committed as ${e.by}` : e.who);
    const all = e.ch.map(c => [c, ...sides(c)]).sort((a, b) => b[1] + b[2] - a[1] - a[2]);
    $('sums').textContent = `${plural(e.ch.length, 'file')}, ${all.reduce((s, a) => s + a[1], 0).toLocaleString()} lines added, ${all.reduce((s, a) => s + a[2], 0).toLocaleString()} removed`;
    for (const [c, a, r] of all.slice(0, 7)) {
      const name = el('span', '\u200e' + c.p); name.title = c.from ? `${c.from} → ${c.p}` : c.p;
      $('files').append(el('li', null, name, el('b', { A: 'new ', D: 'deleted ', R: 'moved ' }[c.op] ?? ''), el('b', c.bin ? 'binary' : `+${a} −${r}`)));
    }
    if (all.length > 7) $('files').append(el('li', `and ${all.length - 7} more`));
    $('scope').textContent = wear ? 'all changes so far' : 'last 20 changes';
    const rank = ranked(at);
    for (const [k, v] of rank) { const bar = el('i'); bar.style.width = v / rank[0][1] * 100 + '%'; $('areas').append(el('li', null, el('div', null, el('span', k), el('b', v.toLocaleString())), bar)); }
  }
  const past = pushes.filter(p => p.i < done), newest = past.at(-1), homes = new Map(past.map(p => [p.home ?? p.label, p]));
  $('links').replaceChildren(...[...homes.values()].map(p => { const a = el('a', p.label); if (p.home) { a.href = p.home; a.target = '_blank'; a.rel = 'noopener noreferrer'; } return a; }));
  $('pub').hidden = !newest;
  if (newest) {
    const same = pushes.filter(p => p.label === newest.label);
    $('pushed').textContent = `Push ${same.indexOf(newest) + 1} of ${same.length}${newest.commits ? `, ${plural(newest.commits, 'commit')}` : ''}, ${stamp(newest.t)}`;
    $('pushlink').textContent = newest.link === newest.home ? newest.label : 'View what was pushed'; if (newest.link) $('pushlink').href = newest.link; else $('pushlink').removeAttribute('href');
  }
  $('pick').hidden = !picked;
  $('reveal').hidden = share;                   // a folder window has no place in a recording
  if (picked) {
    if ($('pickname').textContent !== picked.path) $('revealed').textContent = '';
    $('pickname').textContent = picked.path;
    $('pickinfo').textContent = `${plural(lineCount(picked.text), 'line')}, ${plural(picked.hist.length, 'change')} so far`;
    $('hist').replaceChildren(...picked.hist.slice(-200).reverse().map(i => { const b = el('button', evs[i].msg, el('small', `${evs[i].who}, ${stamp(evs[i].t)}`)); b.setAttribute('aria-current', i === at?.lc); b.onclick = () => jumpTo(i); return el('li', null, b); }));
  }
}

function legend() {
  const key = (color, text, cls = '') => { const i = el('i'); i.style.background = color; i.className = cls; return el('span', null, i, text); };
  $('legend').replaceChildren(...(wear ? [el('span', 'Fewest changes'), ...['#26222f', '#3a3158', '#544692', '#7463c4', '#9887ef', '#c5bbfa'].map(c => key(c, '')), el('span', 'Most changes')]
    : [key('#00a888', 'Lines added'), key('#e76624', 'Lines removed', 'cut'), key(PAPER, 'Document'), el('span', 'Bright outline: changed. Thin outline: read.'), el('span', 'Curves: prompt to document, then to the code changed after it')]));
}

// ---- controls

$('speed').append(...SPEEDS.map(s => new Option(speedName(s), s)));
setSpeed(1);
$('speed').onchange = e => { setSpeed(+e.target.value); live = false; panel(); };
$('play').onclick = () => play(!playing);
$('start').onclick = () => { playing = false; seek(0); };
// Steps stop at changes and at prompts that led somewhere, not at every file read.
const stop = e => !e.k || e.k === 'push' || (e.k === 'prompt' && e.n !== 0);
$('prev').onclick = () => { let i = done - 2; while (i >= 0 && !stop(evs[i])) i--; i >= 0 ? jumpTo(i) : (playing = false, seek(0)); };
$('next').onclick = () => { let i = done; while (i < evs.length && !stop(evs[i])) i++; jumpTo(i); };
$('side').onclick = () => { const off = document.body.classList.toggle('noprompts'); $('side').setAttribute('aria-pressed', !off); };
$('live').onclick = goLive;
$('fit').onclick = () => { cam.auto = true; stir(); };
$('unpick').onclick = () => { picked = null; panel(); stir(); };
const audience = () => { $('modeP').setAttribute('aria-pressed', !share); $('modeS').setAttribute('aria-pressed', share); };
function watchedBy(others) {                    // reloads from the server, which is what does the hiding
  if (others === share) return;
  share = others; localStorage.vibemri = share ? 'share' : 'private'; audience();
  if (project) { resume = evs[done - 1]?.c ?? null; load(project); }
}
$('modeP').onclick = () => watchedBy(false); $('modeS').onclick = () => watchedBy(true);
audience();
async function reveal(f) {                       // opens the folder with the file selected; never the file
  if (!f || share) return;
  const say = t => { $('revealed').textContent = t; };
  say('');
  try {
    const r = await fetch('/api/reveal', { method: 'POST', body: JSON.stringify({ path: project, file: f.path }) });
    if (!r.ok) say((await r.json()).error);
  } catch { say('The VibeMRI server is not responding.'); }
}
$('reveal').onclick = () => reveal(picked);
map.ondblclick = () => reveal(hovered);
const mode = w => { wear = w; $('modeA').setAttribute('aria-pressed', !w); $('modeW').setAttribute('aria-pressed', w); legend(); panel(); stir(); };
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
  const n = evs[Math.max(0, upto(e.offsetX / line.clientWidth * total) - 1)]; line.title = n ? `${n.msg ?? (n.k === 'push' ? `Pushed to ${n.label}` : n.k === 'prompt' ? 'Prompt' + (n.text ? ': ' + n.text.slice(0, 200) : '') : (n.k === 'read' ? 'Read ' : 'Edited ') + n.p)}\n${stamp(n.t)}` : '';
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
map.onpointerup = () => { if (grab && !grab.moved) {
    picked = hovered; panel(); stir();
    if (picked) $('pick').scrollIntoView({ block: 'start', behavior: calm ? 'auto' : 'smooth' });
  } grab = null; map.classList.remove('drag'); };
map.onpointerleave = () => { hovered = null; $('tip').hidden = true; stir(200); };
map.addEventListener('wheel', e => {
  e.preventDefault(); cam.auto = false;
  const z = Math.max(.02, Math.min(12, cam.z * Math.exp(-e.deltaY * .0015))), r = z / cam.z;
  cam.x = e.offsetX - (e.offsetX - cam.x) * r; cam.y = e.offsetY - (e.offsetY - cam.y) * r; cam.z = z; stir();
}, { passive: false });

function measure() {
  if (film) return;
  view.w = $('stage').clientWidth; view.h = $('stage').clientHeight; view.dpr = devicePixelRatio || 1;
  map.width = Math.round(view.w * view.dpr); map.height = Math.round(view.h * view.dpr); stir();
}
new ResizeObserver(measure).observe($('stage'));

// ---- what film.js needs to drive the map one frame at a time

$('filmspeed').append(...SPEEDS.map(s => new Option(speedName(s), s)));
setupFilm({
  get evs() { return evs; }, get total() { return total; }, get done() { return done; }, get share() { return share; }, get wear() { return wear; },
  get name() { return $('name').textContent; }, get speed() { return speed; }, set speed(s) { setSpeed(s); }, get speedName() { return speedName(speed); },
  shades: WEAR, stamp, plural, sides, ranked, timeline, turn: () => turnAt(), color: who => agents.get(who).color, pause: () => play(false),
  begin(ctx, w, h) {
    film = { later: [], y: h / 2, was: T, screen: g };
    g = ctx; Object.assign(view, { w, h, dpr: 1 }); playing = true; live = false; picked = hovered = over = null; bars = null;
    moveTo(0); world.ghosts = []; world.patient = true; cam.auto = true; Object.assign(cam, { x: w / 2, y: h / 2, z: 1 });
    for (const a of agents.values()) { a.cur = []; a.seen = -1e9; }
  },
  move: t => moveTo(t),
  paint(dt, y) {                                // the same easing as frame(), on the video's clock
    film.y = y;
    const k = calm ? 1 : Math.max(pace() > 8 ? .5 : 0, 1 - Math.exp(-dt * 7));
    world.settle(k); fit(Math.min(k, 1 - Math.exp(-dt * 9))); paint(0, k);
  },
  end() {
    const f = film; film = null; g = f.screen; world.patient = false; playing = false; bars = null;
    measure(); moveTo(f.was); for (const go of f.later) go(); panel(); stir();
  },
});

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
    $('dirs').scrollTop = 0;
  } catch (e) { $('perr').textContent = e.message; }
}
function choose(path) { $('picker').close(); location.hash = encodeURIComponent(path); }
$('open').onclick = () => { $('picker').showModal(); browse(project ? project.replace(/\/[^/]*$/, '/') : ''); };
$('cancel').onclick = () => $('picker').close();
$('openthis').onclick = () => choose($('path').value);
$('go').onsubmit = e => { e.preventDefault(); browse($('path').value); };

const fromHash = () => { const p = decodeURIComponent(location.hash.slice(1)); if (!p) return splash(true);
  const back = JSON.parse(sessionStorage.back ?? 'null'); delete sessionStorage.back;
  if (back?.path !== p) return load(p);
  relive = back.live; resume = back.at;
  load(p, back.want);
};
addEventListener('hashchange', fromHash);
reset(); legend(); requestAnimationFrame(frame); fromHash();
window.vibemri = { get state() { return { T, total, done, n: evs.length, playing, live, ready, speed, files: world.files, w: world.w, h: world.h, agents }; }, get evs() { return evs; }, get turns() { return turns; }, get totals() { return totals; }, seek, jumpTo };   // for test/

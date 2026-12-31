// Renders the whole history to an MP4. It does not film the screen: it steps the playhead one video
// frame at a time and draws each one, so nothing is skipped however slow the machine is.

const W = 1920, H = 1080, TOP = 64, FOOT = 116, LEFT = 370, RIGHT = 390, MW = W - LEFT - RIGHT, MH = H - TOP - FOOT;
const INK = '#efefef', DIM = '#9c9c9c', RULE = '#303030', FACE = 'px system-ui, -apple-system, "Segoe UI", sans-serif';
const $ = id => document.getElementById(id);
export const FPS = 60;                                       // serve.py encodes at the same rate
const INTRO = FPS * 2, FADE = FPS / 2;                       // the logo comes first: its frames in all, and the last of them, which fade it out

// Where the playhead stands in every frame. Each prompt, edit, change and push gets a frame of its own.
// At infinite speed ('max') that is all they get.
export function plan(evs, total, speed) {
  const out = [0], end = Math.max(total, evs.at(-1)?.a ?? 0), next = i => { while (i < evs.length && evs[i].k === 'read') i++; return i; };
  for (let t = 0, i = 0; t < end;) {
    let to = Math.min(end, t + speed / FPS);
    const j = next(i);
    if (j < evs.length && evs[j].a <= to) to = Math.min(to, (evs[next(j + 1)]?.a ?? Infinity) - 1e-4);
    t = to; out.push(t);
    while (i < evs.length && evs[i].a <= t) i++;
  }
  for (let n = 0; n < FPS * 2; n++) out.push(end);           // hold the last picture for two seconds
  return out;
}

export const clock = s => { s = Math.round(s); const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60; return (h ? h + ':' + String(m).padStart(2, '0') : m) + ':' + String(s % 60).padStart(2, '0'); };

// ---- the picture around the map: what the page shows in HTML, drawn

function pages(rig) {
  const out = new OffscreenCanvas(W, H), c = out.getContext('2d', { alpha: false }), foot = new OffscreenCanvas(W - 40, 54), fc = foot.getContext('2d');
  const list = rig.evs.filter(e => e.k === 'prompt'), spot = new Map(list.map((e, i) => [e.id, i])), wrapped = new Map(), mark = $('mark');
  const text = (s, x, y, color, size, bold) => { c.font = (bold ? '600 ' : '') + size + FACE; c.fillStyle = color; c.fillText(s, x, y); };
  const fitText = (s, room) => { if (c.measureText(s).width <= room) return s; let a = 0, b = s.length; while (a < b) { const m = (a + b + 1) >> 1; c.measureText('…' + s.slice(-m)).width <= room ? a = m : b = m - 1; } return '…' + s.slice(-a); };
  const wrap = (s, room, size, bold, max) => {
    const key = [room, size, bold, max, s].join('|'); let rows = wrapped.get(key);
    if (rows) return rows;
    c.font = (bold ? '600 ' : '') + size + FACE; rows = []; let row = '';
    const put = r => { rows.push(r); return rows.length > max; };
    outer: for (const para of s.slice(0, 3000).split('\n')) {
      for (let word of para.split(/\s+/)) {
        while (c.measureText(word).width > room) { let n = word.length; while (n > 1 && c.measureText(word.slice(0, n)).width > room) n--; if (row && put(row)) break outer; row = ''; if (put(word.slice(0, n))) break outer; word = word.slice(n); }
        const longer = row ? row + ' ' + word : word;
        if (c.measureText(longer).width <= room) row = longer; else { if (put(row)) break outer; row = word; }
      }
      if (row && put(row)) break; row = '';
    }
    if (rows.length > max) { rows.length = max; rows[max - 1] = rows[max - 1].replace(/.{0,2}$/, '…'); }
    wrapped.set(key, rows);
    return rows;
  };
  let last = -1;                                             // the prompt the column is resting on

  function prompts(id, done) {                               // returns the height the curves start from
    text('Prompts', 20, TOP + 32, INK, 17, true);
    if (!list.length) { text('No saved prompts for this project.', 20, TOP + 60, DIM, 15); return MH / 2; }
    const here = spot.get(id);
    if (here !== undefined) last = here; else while (last + 1 < list.length && list[last + 1].i < done) last++;
    const block = (n, now) => { const rows = wrap(list[n].text ?? `Prompt ${n + 1}`, LEFT - 56, 16, false, now ? 14 : 3); return { rows, h: rows.length * 21 + 40 }; };
    const draw = (n, y, now) => {
      const { rows, h } = block(n, now);
      if (now) { c.fillStyle = '#262626'; c.strokeStyle = INK; c.lineWidth = 1; c.beginPath(); c.roundRect(12.5, y + .5, LEFT - 25, h - 6, 7); c.fill(); c.stroke(); }
      text(rig.stamp(list[n].t), 26, y + 20, DIM, 13);
      rows.forEach((r, k) => text(r, 26, y + 42 + k * 21, now ? INK : '#7a7a7a', 16));
      return h;
    };
    c.save(); c.beginPath(); c.rect(0, TOP + 46, LEFT, MH - 46); c.clip();
    const mid = TOP + 250, now = here !== undefined;
    let y = mid;
    if (last >= 0) y += draw(last, mid, now);
    for (let n = last + 1; n < list.length && y < TOP + MH; n++) y += draw(n, y, false);
    y = mid;
    for (let n = last - 1; n >= 0 && y > TOP; n--) { y -= block(n, false).h; draw(n, y, false); }
    c.restore();
    return mid - TOP + (last >= 0 ? block(last, now).h / 2 : 0);
  }

  function detail(done) {
    const x = W - RIGHT + 20, room = RIGHT - 40, at = rig.evs[done - 1], e = rig.evs[at?.lc]; let y = TOP + 34;
    for (const r of wrap(e ? e.msg || '(no message)' : 'Start of history', room, 20, true, 5)) { text(r, x, y, INK, 20, true); y += 26; }
    if (!e) return;
    y += 2; c.fillStyle = rig.color(e.who); c.beginPath(); c.arc(x + 6, y - 5, 5, 0, 7); c.fill();
    for (const r of wrap(e.by && e.by !== e.who ? `${e.who}, committed as ${e.by}` : e.who, room - 20, 15, false, 2)) { text(r, x + 20, y, DIM, 15); y += 20; }
    const all = e.ch.map(q => [q, ...rig.sides(q)]).sort((a, b) => b[1] + b[2] - a[1] - a[2]), sum = n => all.reduce((s, a) => s + a[n], 0).toLocaleString();
    text(`${rig.plural(e.ch.length, 'file')}, ${sum(1)} added, ${sum(2)} removed`, x, y + 2, DIM, 15); y += 30;
    for (const [q, a, r] of all.slice(0, 9)) {
      const n = ({ A: 'new  ', D: 'deleted  ', R: 'moved  ' }[q.op] ?? '') + (q.bin ? 'binary' : `+${a} −${r}`);
      c.font = 14 + FACE; const nw = c.measureText(n).width; text(n, x + room - nw, y, DIM, 14); text(fitText(q.p, room - nw - 12), x, y, INK, 14); y += 20;
    }
    if (all.length > 9) text(`and ${all.length - 9} more`, x, y, DIM, 14);
    y = TOP + 470; c.strokeStyle = RULE; c.beginPath(); c.moveTo(W - RIGHT, y); c.lineTo(W, y); c.stroke(); y += 32;
    text('Lines changed by area', x, y, INK, 16, true); y += 20; text(rig.wear ? 'all changes so far' : 'last 20 changes', x, y, DIM, 14); y += 28;
    const rank = rig.ranked(at);
    for (const [k, v] of rank) {
      const n = v.toLocaleString(); c.font = 15 + FACE; const nw = c.measureText(n).width; text(n, x + room - nw, y, DIM, 15); text(fitText(k, room - nw - 12), x, y, INK, 15);
      c.fillStyle = '#9887ef'; c.fillRect(x, y + 7, Math.max(2, v / rank[0][1] * room), 5); y += 38;
    }
  }

  function key() {
    let x = LEFT + 18; const y = TOP + MH - 16;
    const item = (color, s) => { c.fillStyle = color; c.fillRect(x, y - 10, 11, 11); text(s, x + 17, y, DIM, 13.5); x += c.measureText(s).width + 36; };
    if (rig.wear) { text('Fewest changes', x, y, DIM, 13.5); x += 108; for (const q of rig.shades) { c.fillStyle = q; c.fillRect(x, y - 10, 11, 11); x += 17; } text('Most changes', x + 6, y, DIM, 13.5); return; }
    item('#00a888', 'Lines added'); item('#e76624', 'Lines removed'); item('#d9d2c0', 'Document'); text('Curves: prompt to document, then to the code changed after it', x, y, DIM, 13.5);
  }

  return (layer, done, turn, paintMap) => {
    c.fillStyle = '#0b0b0b'; c.fillRect(0, 0, W, H); c.textBaseline = 'alphabetic';
    paintMap(prompts(turn, done));                           // the map's curves start from the current prompt
    c.drawImage(layer, LEFT, TOP);
    c.strokeStyle = RULE; c.lineWidth = 1; c.beginPath();
    for (const [a, b, d, e] of [[0, TOP - .5, W, TOP - .5], [0, H - FOOT + .5, W, H - FOOT + .5], [LEFT - .5, TOP, LEFT - .5, H - FOOT], [W - RIGHT + .5, TOP, W - RIGHT + .5, H - FOOT]]) { c.moveTo(a, b); c.lineTo(d, e); }
    c.stroke();
    if (mark.naturalWidth) c.drawImage(mark, 18, 14, 36, 36);
    text(rig.name, 66, 40, INK, 22, true); let x = 66 + c.measureText(rig.name).width + 24;
    for (const label of new Set(rig.evs.filter(e => e.k === 'push' && e.i < done).map(e => e.label))) { text(label, x, 40, '#6aabf1', 16); x += c.measureText(label).width + 20; }
    c.textAlign = 'right'; text(`VibeMRI, ${rig.speedName} speed`, W - 20, 40, DIM, 15); c.textAlign = 'left';
    detail(done); key();
    const at = rig.evs[done - 1];
    text(`${at ? rig.stamp(at.t) : 'Before the first change'}  ·  change ${(at?.nc ?? 0).toLocaleString()} of ${rig.evs.at(-1).nc.toLocaleString()}`, 20, H - FOOT + 30, DIM, 16);
    rig.timeline(fc, W - 40, 54, 1); c.drawImage(foot, 20, H - 70);
    return out;
  };
}

// The logo on a full page, laid over the first frames.
async function title() {
  const page = new OffscreenCanvas(W, H), c = page.getContext('2d', { alpha: false }), logo = document.querySelector('#splash img');
  c.fillStyle = '#0b0b0b'; c.fillRect(0, 0, W, H);
  try { await logo.decode(); } catch { return null; }        // no logo, no reason to lose the video
  const k = Math.min(W / logo.naturalWidth, H / logo.naturalHeight), w = logo.naturalWidth * k, h = logo.naturalHeight * k;
  c.imageSmoothingQuality = 'high'; c.drawImage(logo, (W - w) / 2, (H - h) / 2, w, h);
  return page;
}

// ---- the dialog and the run

// A request that gets no answer is sent again, for about 8 seconds: one lost connection must not cost the video.
const send = async (path, body) => {
  for (let wait = 250; ; wait *= 2) {
    try { return await fetch('/api/render/' + path, { method: 'POST', body }); }
    catch { if (wait > 4000) throw new Error('the VibeMRI server stopped answering. Is it still running?'); await new Promise(r => setTimeout(r, wait)); }
  }
};
const post = async (path, body) => { const r = await send(path, body), j = await r.json().catch(() => ({})); if (!r.ok) throw new Error(j.error ?? 'The VibeMRI server refused the video.'); return j; };

async function run(rig, frames, tell, stopped) {
  const { id } = await post('start', JSON.stringify({ name: rig.name, tag: `${rig.speedName.replace('×', 'x')}${rig.share ? '-share' : ''}`, key: crypto.randomUUID() }));
  const layer = new OffscreenCanvas(MW, MH), draw = pages(rig), logo = await title(); let blobs = [], part = 0, sending = Promise.resolve();
  try {
    rig.begin(layer.getContext('2d'), MW, MH);
    for (let n = 0; n < frames.length; n++) {
      if (stopped()) throw new Error('Cancelled.');
      rig.move(frames[n]);
      const page = draw(layer, rig.done, rig.turn(), y => rig.paint(1 / FPS, y));
      if (logo && n < INTRO) { const c = page.getContext('2d'); c.globalAlpha = Math.min(1, (INTRO - n) / FADE); c.drawImage(logo, 0, 0); c.globalAlpha = 1; }
      blobs.push(page.convertToBlob({ type: 'image/jpeg', quality: .95 }));
      if (blobs.length === 12 || n === frames.length - 1) {
        const body = new Blob(await Promise.all(blobs)); blobs = [];
        await sending; sending = post(`frames?id=${id}&n=${part++}`, body); sending.catch(() => {});
        tell(n + 1);
      }
    }
    await sending;
    return await post('finish?id=' + id);
  } catch (e) { post('cancel?id=' + id).catch(() => {}); throw e; } finally { rig.end(); }
}

export function setup(rig) {
  const box = $('film'), go = $('filmgo'), bar = $('filmbar'), say = t => { $('filmsay').textContent = t; };
  let frames = null, busy = false, stop = false;
  const measure = () => {
    frames = [...Array(INTRO).fill(0), ...plan(rig.evs, rig.total, rig.speed)];      // the playhead waits at the start behind the logo
    $('filmlen').textContent = clock(frames.length / FPS);
    $('filmwhat').textContent = `${rig.name} from start to finish at ${rig.speedName} speed, 1920×1080, ${FPS} frames per second. ${frames.length.toLocaleString()} frames; every change gets at least one.`;
    go.textContent = `Render ${clock(frames.length / FPS)} video`;
  };
  $('render').onclick = async () => {
    if (!rig.evs.length) return;
    rig.pause(); $('filmspeed').value = rig.speed; $('filmwarn').hidden = rig.share; bar.hidden = true; say(''); $('filmset').disabled = false; $('filmno').textContent = 'Cancel'; go.hidden = false; go.disabled = true;
    measure(); box.showModal();
    try {
      const r = await fetch('/api/render'); const { ffmpeg } = await r.json(); $('filmneed').hidden = ffmpeg; go.disabled = !ffmpeg;
    } catch { say('The VibeMRI server is not responding.'); }
  };
  $('filmspeed').onchange = e => { rig.speed = +e.target.value; measure(); };
  $('filmno').onclick = () => { if (busy) stop = true; else box.close(); };
  box.oncancel = e => { if (busy) { e.preventDefault(); stop = true; } };
  go.onclick = async () => {
    const began = performance.now();
    busy = true; stop = false; go.hidden = true; $('filmno').textContent = 'Cancel'; $('filmset').disabled = true; bar.hidden = false; bar.value = 0; bar.max = frames.length; say('Starting…');
    try {
      const r = await run(rig, frames, n => { bar.value = n; const left = (performance.now() - began) / 1000 / n * (frames.length - n); say(n < frames.length ? `${Math.floor(n / frames.length * 100)}%, about ${clock(left)} left` : 'Finishing the file…'); }, () => stop);
      say(`Done in ${clock((performance.now() - began) / 1000)}. Saved as renders/${r.file} (${r.mb} MB).`);
    } catch (e) { say(e.message === 'Cancelled.' ? 'Cancelled. Nothing was saved.' : `No video was made: ${e.message}`); }
    busy = false; $('filmno').textContent = 'Close'; $('filmset').disabled = false; bar.hidden = true;
    measure(); go.hidden = false;                             // ready for another, at other settings
  };
}

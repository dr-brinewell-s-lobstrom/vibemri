// The map: which files exist, where they sit, and how to draw them.
// State only ever changes through apply()/undo(), which are exact inverses, and
// layout() is a pure function of that state, so rewinding restores the same map.

const COL = 60, PITCH = 2, PAD = 4;           // one text column, one line, box padding (map units)
const GAP = 8, DPAD = 10, DHEAD = 18;         // between boxes, inside a directory, its label
const INK = '#9c9c9c', ADD = '#00a888', CUT = '#e76624';
export const WEAR = ['#26222f', '#3a3158', '#544692', '#7463c4', '#9887ef', '#c5bbfa'];

export const PAPER = '#d9d2c0', isDoc = path => /\.(md|mdx|rst)$/i.test(path);
export const lineCount = s => s.length / 2;
const FULL = 500;                             // lines drawn one to a row; past this a file's box grows with the square root
const ladder = (v, min, step) => { let q = min; while (q < v) q = Math.ceil(q * step); return q; };

export class World {
  constructor() {
    this.files = new Map(); this.dirs = new Map(); this.ghosts = [];
    this.w = 1; this.h = 1; this.stale = true; this.texels = 0;
  }

  // ---- state

  step(ev, index, back) {
    if (ev.k) { if (!back && ev.p) ev.f = this.files.get(ev.p); return; }     // a prompt, read or edit in progress changes nothing yet
    if (!ev.ch.length) return;
    const lifted = new Map();
    for (const c of ev.ch) {                   // take all sources out first: renames can chain
      if (c.op === (back ? 'D' : 'A')) continue;
      const key = back ? c.p : (c.from ?? c.p), f = this.files.get(key);
      if (f) { this.files.delete(key); lifted.set(c, f); }
    }
    ev.ch.forEach((c, n) => {
      let f = lifted.get(c) ?? c.f;
      if (!f) f = { path: c.p, born: index * 1e5 + n, text: '', hist: [], churn: 0, ver: 0, vis: null, tex: null };
      f.text = splice(f.text, c.h, back);
      f.bin = c.bin ?? f.bin;
      f.ver++;
      const n1 = churn(c);
      if (back) { f.hist.pop(); f.churn -= n1; } else { f.hist.push(index); f.churn += n1; }
      c.f = f; c.ver = f.ver;
      if (c.op === (back ? 'A' : 'D')) {
        if (f.vis) this.ghosts.push({ ...f.vis, age: 0, back });
        f.vis = null; this.dropTexture(f);
      } else {
        f.path = back ? (c.from ?? c.p) : c.p;
        this.files.set(f.path, f);
      }
    });
    this.stale = true;
  }

  // ---- layout: directories nest, everything packs in order of first appearance

  layout() {
    this.stale = false;
    const root = { path: '', name: '', kids: new Map(), born: 0 };
    for (const f of [...this.files.values()].sort((a, b) => a.born - b.born)) {
      const parts = f.path.split('/'), leaf = parts.pop();
      let d = root, path = '';
      for (const p of parts) {
        path += (path && '/') + p;
        let k = d.kids.get(p + '/');
        if (!k) d.kids.set(p + '/', k = { path, name: p, kids: new Map(), born: f.born });
        d = k;
      }
      d.kids.set(leaf, f);
    }
    const seen = new Set();
    const size = node => {
      if (!node.kids) {
        const n = Math.max(lineCount(node.text), node.bin ? 40 : 1), full = ladder(n, 24, 1.3);
        const q = full <= FULL ? full : Math.ceil(Math.sqrt(full * FULL));
        node.fold = full / q;                   // source lines per drawn row
        const cols = Math.max(1, Math.round(Math.sqrt(q * PITCH / COL)));
        node.cols = cols; node.rows = Math.ceil(q / cols);
        node.bw = cols * COL + PAD * 2; node.bh = node.rows * PITCH + PAD * 2;
        return;
      }
      while (node.path && node.kids.size === 1) {          // a/b/c with nothing beside it is one region
        const only = node.kids.values().next().value;
        if (!only.kids) break;
        node.name += '/' + only.name; node.path = only.path; node.kids = only.kids;
      }
      const kids = [...node.kids.values()];
      kids.forEach(size);
      const area = kids.reduce((s, k) => s + (k.bw + GAP) * (k.bh + GAP), 0);
      const wide = node.path ? 1.25 : 1.6, least = Math.max(...kids.map(k => k.bw + GAP), Math.sqrt(area * wide) * .85, 1);
      let box = null, width = ladder(least, 90, 1.25), cost = 1 / 0;      // widths come in steps, so small growth moves nothing
      for (let n = 0, w = width; n < 5; n++, w = Math.ceil(w * 1.25)) {
        const b = pack(kids, w), c = Math.max(b.w / wide, b.h) * (1 + n * .02);
        if (c < cost) { cost = c; width = w; }
      }
      box = pack(kids, width);
      const head = node.path ? DHEAD : 0;
      node.bw = Math.max(box.w - GAP + DPAD * 2, node.name.length * 7.2 + DPAD * 2);
      node.bh = box.h - GAP + DPAD * 2 + head;
      node.head = head;
    };
    const place = (node, x, y, depth) => {
      node.x = x; node.y = y;
      if (!node.kids) return;
      if (node.path) {
        const old = this.dirs.get(node.path);
        seen.add(node.path);
        this.dirs.set(node.path, { path: node.path, name: node.name, depth, x, y, bw: node.bw, bh: node.bh, vis: old?.vis });
      }
      for (const k of node.kids.values()) place(k, x + DPAD + k.px, y + DPAD + node.head + k.py, depth + 1);
    };
    if (root.kids.size) { size(root); place(root, 0, 0, 0); this.w = root.bw; this.h = root.bh; }
    for (const p of this.dirs.keys()) if (!seen.has(p)) this.dirs.delete(p);
  }

  settle(k) {                                   // ease everything toward its place; true while moving
    if (this.stale) this.layout();
    let moving = false;
    const ease = (o, fresh) => {
      if (!o.vis) o.vis = fresh ? { x: o.x + o.bw / 2, y: o.y + o.bh / 2, w: 0, h: 0 } : { x: o.x, y: o.y, w: o.bw, h: o.bh };
      const v = o.vis, dx = o.x - v.x, dy = o.y - v.y, dw = o.bw - v.w, dh = o.bh - v.h;
      if (Math.abs(dx) + Math.abs(dy) + Math.abs(dw) + Math.abs(dh) < .2) { v.x = o.x; v.y = o.y; v.w = o.bw; v.h = o.bh; return; }
      v.x += dx * k; v.y += dy * k; v.w += dw * k; v.h += dh * k; moving = true;
    };
    for (const d of this.dirs.values()) ease(d, true);
    for (const f of this.files.values()) ease(f, true);
    for (const g of this.ghosts) g.age += k * .35;
    this.ghosts = this.ghosts.filter(g => g.age < 1);
    return moving || this.ghosts.length > 0;
  }

  // ---- drawing

  dropTexture(f) { if (f.tex) { this.texels -= f.tex.width * f.tex.height; f.tex = null; } }

  texture(f) {
    if (f.tex && f.texVer === f.ver && f.texCols === f.cols && f.texRows === f.rows && f.texFold === f.fold) return f.tex;
    if (performance.now() > this.deadline) return f.tex;                       // later frames will catch up
    this.dropTexture(f);
    const t = new OffscreenCanvas(f.cols * COL, Math.min(8192, f.rows * PITCH)), g = t.getContext('2d');
    g.fillStyle = INK;
    this.lines(g, f, 0, lineCount(f.text), 0, 0);
    f.texFold = f.fold; this.texels += t.width * t.height;
    f.tex = t; f.texVer = f.ver; f.texCols = f.cols; f.texRows = f.rows;
    return t;
  }

  lines(g, f, from, to, ox, oy, full) {
    for (let i = Math.floor(from / f.fold), end = Math.ceil(to / f.fold); i < end; i++) {
      const n = Math.floor(i * f.fold), a = f.text.charCodeAt(n * 2) - 35, b = f.text.charCodeAt(n * 2 + 1) - 35;
      const col = Math.floor(i / f.rows), y = (i % f.rows) * PITCH;
      if (full) g.fillRect(ox + col * COL, oy + y, COL - 3, PITCH);
      else if (b > a) g.fillRect(ox + col * COL + a, oy + y, b - a, PITCH * .55);
    }
  }

  draw(g, cam, view, look) {                    // look: {glow: Map(file -> {v, color, c}), wear, picked, hovered}
    const z = cam.z, on = v => v.x * z + cam.x < view.w && (v.x + v.w) * z + cam.x > 0 && v.y * z + cam.y < view.h && (v.y + v.h) * z + cam.y > 0;
    this.deadline = this.patient ? Infinity : performance.now() + 5;       // a video waits for every texture
    g.setTransform(view.dpr * z, 0, 0, view.dpr * z, view.dpr * cam.x, view.dpr * cam.y);
    const px = 1 / z;
    for (const d of [...this.dirs.values()].sort((a, b) => a.depth - b.depth)) {
      const v = d.vis; if (!v || !on(v)) continue;
      g.fillStyle = d.depth % 2 ? '#141414' : '#191919'; g.strokeStyle = '#303030'; g.lineWidth = px;
      g.beginPath(); g.roundRect(v.x, v.y, Math.max(0, v.w), Math.max(0, v.h), 6); g.fill(); g.stroke();
    }
    const max = look.wear ? Math.log1p(Math.max(1, ...[...this.files.values()].map(f => f.hist.length))) : 1;
    for (const f of this.files.values()) {
      const v = f.vis; if (!v || !on(v)) continue;
      const glow = look.glow.get(f);
      g.fillStyle = look.wear ? WEAR[Math.min(5, Math.floor(Math.log1p(f.hist.length) / max * 5.99))] : isDoc(f.path) ? '#3a362b' : '#262626';
      g.fillRect(v.x, v.y, v.w, v.h);
      if (isDoc(f.path)) { g.strokeStyle = PAPER; g.lineWidth = px; g.globalAlpha = .55; g.strokeRect(v.x, v.y, v.w, v.h); g.globalAlpha = 1; }
      const sx = v.w / f.bw, sy = v.h / f.bh, settled = Math.abs(sx - 1) + Math.abs(sy - 1) < .01;
      if (z * v.w > 14 && !f.bin) {
        g.globalAlpha = look.wear ? .35 : .75;
        if (z > 1.6 && settled) { g.fillStyle = INK; this.lines(g, f, 0, lineCount(f.text), v.x + PAD, v.y + PAD); }
        else { const t = this.texture(f); if (t) g.drawImage(t, v.x + PAD * sx, v.y + PAD * sy, v.w - PAD * 2 * sx, v.h - PAD * 2 * sy); }
        g.globalAlpha = 1;
      }
      if (glow) {
        g.globalAlpha = glow.v * (glow.c ? .16 : .1); g.fillStyle = glow.color; g.fillRect(v.x, v.y, v.w, v.h);
        if (glow.c?.ver === f.ver && v.w > 1) {
          g.save(); g.translate(v.x, v.y); g.scale(sx, sy); this.marks(g, f, glow); g.restore();
        }
        g.globalAlpha = glow.faint ? glow.v * .6 : Math.min(1, glow.v * 1.3); g.strokeStyle = glow.color; g.lineWidth = (glow.faint ? 1 : 2.5) * px;
        g.strokeRect(v.x - px, v.y - px, v.w + 2 * px, v.h + 2 * px); g.globalAlpha = 1;
      }
      if (f === look.picked || f === look.hovered) {
        g.strokeStyle = '#efefef'; g.lineWidth = (f === look.picked ? 2 : 1) * px; g.strokeRect(v.x - 3 * px, v.y - 3 * px, v.w + 6 * px, v.h + 6 * px);
      }
    }
    for (const o of this.ghosts) {              // a removed file closes up where it stood
      const s = 1 - o.age; g.globalAlpha = s; g.strokeStyle = CUT; g.lineWidth = 2 * px;
      g.strokeRect(o.x + o.w * (1 - s) / 2, o.y + o.h * (1 - s) / 2, o.w * s, o.h * s);
    }
    g.globalAlpha = 1;
    if (this.texels > 4e7) for (const f of this.files.values()) if (!f.vis || !on(f.vis)) this.dropTexture(f);
    this.labels(g, cam, view, on);
  }

  marks(g, f, glow) {                           // the very lines this change touched
    const x = PAD, y = PAD;                     // drawn in the box's own frame, so it shows even while the box is moving
    for (const [at, gone, came] of glow.c.h) {
      if (came) { g.globalAlpha = glow.v * .85; g.fillStyle = ADD; this.lines(g, f, at, Math.min(at + lineCount(came), lineCount(f.text)), x, y, true); }
      if (gone) {                               // removed lines have no place any more: a bar at the seam, longer for bigger cuts
        g.globalAlpha = glow.v; g.fillStyle = CUT;
        const row = Math.floor(at / f.fold), col = Math.min(f.cols - 1, Math.floor(row / f.rows)), n = lineCount(gone) / f.fold;
        g.fillRect(x + col * COL - 3, y + (row % f.rows) * PITCH - 1, 3, Math.min(n * PITCH + 2, f.bh - PAD * 2 - (row % f.rows) * PITCH));
      }
    }
  }

  labels(g, cam, view, on) {
    g.setTransform(view.dpr, 0, 0, view.dpr, 0, 0); g.textBaseline = 'alphabetic';
    const z = cam.z;
    const taken = [];
    for (const d of [...this.dirs.values()].sort((a, b) => a.depth - b.depth || b.bw * b.bh - a.bw * a.bh)) {
      const v = d.vis; if (!v || !on(v) || v.w * z < 34) continue;
      if (DHEAD * z >= 11) {                    // room in the region's own header
        g.font = `600 ${Math.min(15, 13 * z)}px system-ui, sans-serif`; g.fillStyle = '#efefef';
        clip(g, d.name, v.x * z + cam.x + DPAD * z, (v.y + DPAD + 9) * z + cam.y, (v.w - DPAD * 2) * z);
        continue;
      }
      if (v.w * z < 60 || v.h * z < 32) continue;             // too far out for that: tag the bigger regions, outermost first
      g.font = `600 ${d.depth < 2 ? 12 : 11}px system-ui, sans-serif`;
      const x = v.x * z + cam.x + 3, w = Math.min(v.w * z - 6, g.measureText(d.name).width + 9);
      let y = v.y * z + cam.y + 3;
      const hit = () => taken.some(t => x < t[0] + t[2] && x + w > t[0] && y < t[1] + 17 && y + 17 > t[1]);
      if (hit()) y += 18;
      if (hit() || w < 26) continue;
      taken.push([x, y, w]);
      g.fillStyle = 'rgba(11,11,11,.82)'; g.fillRect(x, y, w, 16); g.fillStyle = '#efefef'; clip(g, d.name, x + 4, y + 12, w - 6);
    }
    if (z < 1.1) return;
    g.font = '11px system-ui, sans-serif';
    for (const f of this.files.values()) {
      const v = f.vis; if (!v || !on(v)) continue;
      const x = v.x * z + cam.x, y = (v.y + v.h) * z + cam.y, name = f.path.slice(f.path.lastIndexOf('/') + 1);
      const w = Math.min(v.w * z, g.measureText(name).width + 8);
      g.fillStyle = 'rgba(11,11,11,.82)'; g.fillRect(x, y - 16, w, 16);
      g.fillStyle = '#efefef'; clip(g, name, x + 4, y - 4, w - 6);
    }
  }

  at(x, y) {
    for (const f of this.files.values()) { const v = f.vis; if (v && x >= v.x && x <= v.x + v.w && y >= v.y && y <= v.y + v.h) return f; }
    return null;
  }
}

export const churn = c => c.h.reduce((s, h) => s + (h[1].length + h[2].length) / 2, 0) || 1;

function clip(g, text, x, y, room) {
  if (g.measureText(text).width > room) {
    while (text && g.measureText(text + '…').width > room) text = text.slice(0, -1);
    if (!text) return;
    text += '…';
  }
  g.fillText(text, x, y);
}

function splice(text, hunks, back) {
  const out = []; let pos = 0;                  // hunk starts are positions in the NEW text
  if (!back) {
    let made = 0;
    for (const [at, gone, came] of hunks) {
      const keep = at * 2 - made;
      out.push(text.substr(pos, keep), came); pos += keep + gone.length; made = at * 2 + came.length;
    }
  } else {
    for (const [at, gone, came] of hunks) { out.push(text.slice(pos, at * 2), gone); pos = at * 2 + came.length; }
  }
  out.push(text.slice(pos));
  return out.join('');
}

function pack(items, width) {                   // skyline: each item goes as high, then as far left, as it fits
  let sky = [{ x: 0, y: 0, w: width }], h = 0, right = 0;
  for (const it of items) {
    const w = Math.min(it.bw + GAP, width), tall = it.bh + GAP;
    let best = null;
    for (let i = 0; i < sky.length; i++) {
      if (sky[i].x + w > width + .01) break;
      let y = 0, room = w;
      for (let j = i; room > .01; j++) { y = Math.max(y, sky[j].y); room -= sky[j].w; if (best && y >= best.y) break; }
      if (room <= .01 && (!best || y < best.y)) best = { x: sky[i].x, y };
    }
    it.px = best.x; it.py = best.y;
    const end = best.x + w, next = [];
    for (const s of sky) {
      if (s.x + s.w <= best.x || s.x >= end) { next.push(s); continue; }
      if (s.x < best.x) next.push({ x: s.x, y: s.y, w: best.x - s.x });
      if (s.x + s.w > end) next.push({ x: end, y: s.y, w: s.x + s.w - end });
    }
    next.push({ x: best.x, y: best.y + tall, w });
    sky = next.sort((a, b) => a.x - b.x);
    h = Math.max(h, best.y + tall); right = Math.max(right, end);
  }
  return { w: right, h };
}

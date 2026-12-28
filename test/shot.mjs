// Drives the viewer in a private headless Edge and saves screenshots.
//   node test/shot.mjs <url> <outdir> <name>=<js expression> ...
// Each expression is awaited in the page, then the map settles, then a PNG is taken; its value is printed.
import { spawn } from 'node:child_process';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
const [url, out, ...steps] = process.argv.slice(2);
const dir = mkdtempSync(join(tmpdir(), 'carto-')), port = 9333 + Math.floor(Math.random() * 500);
const edge = spawn('C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe', ['--headless=new', `--remote-debugging-port=${port}`, `--user-data-dir=${dir}`, '--no-first-run', '--window-size=1500,900', 'about:blank'], { stdio: 'ignore' });
const nap = ms => new Promise(r => setTimeout(r, ms));
let tab; for (let i = 0; i < 60 && !tab; i++) { await nap(250); try { tab = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find(t => t.type === 'page'); } catch {} }
const ws = new WebSocket(tab.webSocketDebuggerUrl); await new Promise(r => ws.onopen = r);
let id = 0; const wait = new Map();
ws.onmessage = m => { const d = JSON.parse(m.data); if (d.id) { wait.get(d.id)(d.result ?? d.error); wait.delete(d.id); }
  else if (d.method === 'Runtime.exceptionThrown') console.log('PAGE ERROR', d.params.exceptionDetails.exception?.description);
  else if (d.method === 'Runtime.consoleAPICalled') console.log('console', ...d.params.args.map(a => a.value)); };
const cdp = (method, params = {}) => new Promise(r => { wait.set(++id, r); ws.send(JSON.stringify({ id, method, params })); });
await cdp('Runtime.enable'); await cdp('Page.enable');
await cdp('Emulation.setDeviceMetricsOverride', { width: 1500, height: 900, deviceScaleFactor: 1, mobile: false });
await cdp('Page.navigate', { url }); await nap(1500);
for (const s of steps) {
  const at = s.indexOf('='), name = s.slice(0, at);
  const r = await cdp('Runtime.evaluate', { expression: `(async()=>{const C=window.codemri,nap=ms=>new Promise(r=>setTimeout(r,ms));${s.slice(at + 1)}})()`, awaitPromise: true, returnByValue: true });
  console.log(name, JSON.stringify(r.result?.value ?? r.exceptionDetails?.exception?.description ?? null));
  const shot = await cdp('Page.captureScreenshot'); if (shot.data) writeFileSync(join(out, name + '.png'), Buffer.from(shot.data, 'base64'));
}
await cdp('Browser.close').catch(() => {}); ws.close(); await nap(800); edge.kill();
try { rmSync(dir, { recursive: true, force: true, maxRetries: 5 }); } catch {}
process.exit(0);

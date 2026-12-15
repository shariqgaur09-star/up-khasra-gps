/**
 * Bhu-Naksha (UP) map export.
 *
 * Bhu-Naksha serves village maps as WMS images in EPSG:32644 for an exact extent. The
 * bookmarklet below runs inside the user's own Bhu-Naksha session (after they open a
 * village), renders the whole village at 0.5 m/pixel on a white background, and
 * downloads it as a PNG whose file name records the gis code, CRS and exact extent.
 * The app reads that name to georeference the image with no manual control points.
 */

export interface BhunakshaExport {
  gisCode: string;
  crs: string;
  bbox: [number, number, number, number];
}

const NAME_RE = /bhunaksha_(\d+)_EPSG(\d{4,6})_(-?\d+(?:\.\d+)?)_(-?\d+(?:\.\d+)?)_(-?\d+(?:\.\d+)?)_(-?\d+(?:\.\d+)?)(?:\s*\(\d+\))?\.png$/i;

export function parseExportName(filename: string): BhunakshaExport | null {
  const m = NAME_RE.exec(filename);
  if (!m) return null;
  const [minX, minY, maxX, maxY] = [m[3], m[4], m[5], m[6]].map(Number) as [number, number, number, number];
  if (!(maxX > minX && maxY > minY)) return null;
  return { gisCode: m[1] ?? '', crs: `EPSG:${m[2] ?? ''}`, bbox: [minX, minY, maxX, maxY] };
}

// Plain ES2017 so it runs as a bookmarklet in any modern browser.
const SOURCE = `(() => {
  if (!location.hostname.endsWith('bhunaksha.gov.in')) { alert('Open upbhunaksha.gov.in first'); return; }
  const API = '/bhunakshaserver/';
  const post = (path, body) => fetch(API + path, { method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, body });
  const box = document.createElement('div');
  box.style.cssText = 'position:fixed;top:10px;left:50%;transform:translateX(-50%);z-index:99999;background:#14532d;color:#fff;padding:10px 16px;border-radius:6px;font:14px sans-serif;display:flex;flex-wrap:wrap;max-width:95vw;gap:8px;align-items:center';
  const msg = document.createElement('span');
  msg.textContent = 'Khasra GPS:';
  box.appendChild(msg);
  const btn = (label, fn) => { const b = document.createElement('button'); b.textContent = label; b.style.cssText = 'background:#fff;color:#14532d;border:0;border-radius:4px;padding:4px 8px;cursor:pointer'; b.onclick = fn; box.appendChild(b); return b; };
  const say = (t) => { msg.textContent = 'Khasra GPS: ' + t; };
  const done = (ok) => { [...box.querySelectorAll('button')].forEach((b) => b.remove()); if (!ok) box.style.background = '#991b1b'; setTimeout(() => box.remove(), 20000); };
  const save = (blob, name) => { const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = name; a.click(); };
  document.body.appendChild(box);

  const exportMap = async () => {
    const R = 0.5, T = 1024, PAD = 20;
    const tiles = performance.getEntriesByType('resource').map((e) => e.name).filter((n) => n.includes('/WMS/tile') && n.includes('gis_code='));
    const gis = tiles.length ? new URL(tiles[tiles.length - 1]).searchParams.get('gis_code') : '';
    if (!gis || gis.length !== 14) throw new Error('select a village so its map is shown, then click again');
    say('reading village extent…');
    const r = await post('MapInfo/getVVVVExtentGeoref', 'gisLevels=' + encodeURIComponent([gis.slice(0, 3), gis.slice(3, 8), gis.slice(8)].join(',')));
    const ex = await r.json();
    if (!r.ok || !ex.crs || !(ex.xmax > ex.xmin)) throw new Error('could not read the village extent');
    const x0 = Math.floor(ex.xmin - PAD), y0 = Math.floor(ex.ymin - PAD);
    const W = Math.ceil((ex.xmax + PAD - x0) / R), H = Math.ceil((ex.ymax + PAD - y0) / R);
    const x1 = x0 + W * R, y1 = y0 + H * R;
    const canvas = document.createElement('canvas');
    canvas.width = W; canvas.height = H;
    const ctx = canvas.getContext('2d');
    ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, W, H);
    const jobs = [];
    for (let ty = 0; ty * T < H; ty++) for (let tx = 0; tx * T < W; tx++) jobs.push([tx, ty]);
    let n = 0;
    const one = async ([tx, ty]) => {
      const minx = x0 + tx * T * R, maxy = y1 - ty * T * R;
      const bbox = [minx, maxy - T * R, minx + T * R, maxy].join(',');
      const url = API + 'WMS/tile?REQUEST=GetMap&SERVICE=WMS&VERSION=1.3.0&FORMAT=image%2Fpng&STYLES=VILLAGE_MAP&TRANSPARENT=TRUE&LAYERS=VILLAGE_MAP&state=&gis_code=' + gis + '&overlay_codes=&CRS=' + encodeURIComponent(ex.crs) + '&FORMAT_OPTIONS=dpi%3A225&WIDTH=' + T + '&HEIGHT=' + T + '&BBOX=' + encodeURIComponent(bbox);
      for (let attempt = 0; ; attempt++) {
        const res = await fetch(url);
        if (res.ok) { ctx.drawImage(await createImageBitmap(await res.blob()), tx * T, ty * T); break; }
        if (attempt >= 2) throw new Error('map tile failed (' + res.status + ')');
      }
      say('downloading map ' + (++n) + '/' + jobs.length);
    };
    const queue = jobs.slice();
    await Promise.all([0, 1, 2].map(async () => { while (queue.length) await one(queue.shift()); }));
    say('saving PNG…');
    const blob = await new Promise((ok) => canvas.toBlob(ok, 'image/png'));
    const name = 'bhunaksha_' + gis + '_' + ex.crs.replace(':', '') + '_' + [x0, y0, x1, y1].join('_') + '.png';
    save(blob, name);
    say('saved ' + name + ' — upload it in the Khasra GPS admin');
  };

  const syncWithApp = async () => {
    const raw = await new Promise((resolve) => {
      const input = document.createElement('input');
      input.placeholder = 'paste the one-time sync code';
      input.setAttribute('aria-label', 'Sync code');
      input.style.cssText = 'width:min(420px,80vw);padding:4px;border-radius:4px;border:0;color:#000';
      const go = document.createElement('button');
      go.textContent = 'Start';
      go.style.cssText = 'background:#fff;color:#14532d;border:0;border-radius:4px;padding:4px 8px;cursor:pointer';
      go.onclick = () => { const v = input.value; input.remove(); go.remove(); resolve(v); };
      say('');
      box.insertBefore(go, box.lastChild);
      box.insertBefore(input, go);
      input.focus();
    });
    const code = String(raw || '').trim().replace(/\\/+$/, '');
    const sleep = (ms) => new Promise((ok) => setTimeout(ok, ms));
    // Network errors and server hiccups are retried for up to ~15 minutes; the sync
    // state is kept by Khasra GPS, so nothing is lost while waiting.
    const get = async (path, init) => {
      for (let attempt = 0; ; attempt++) {
        let r = null;
        try { r = await fetch(code + path, init); } catch (e) { r = null; }
        if (r && r.ok) return r.json();
        if (r && r.status === 404) throw new Error('sync code expired or unknown — start a new import');
        if (r && r.status === 409) return { status: 'active', wait: true };
        if (attempt >= 60) throw new Error('Khasra GPS is not reachable');
        say('waiting for Khasra GPS… (retry ' + (attempt + 1) + ')');
        await sleep(Math.min(15000, 2000 * (attempt + 1)));
      }
    };
    const run1 = async (gis, q) => {
      try {
        if (q.kind === 'wms') {
          const url = API + 'WMS/tile?REQUEST=GetMap&SERVICE=WMS&VERSION=1.3.0&FORMAT=image%2Fpng&STYLES=VILLAGE_MAP&TRANSPARENT=TRUE&LAYERS=VILLAGE_MAP&state=&gis_code=' + gis + '&overlay_codes=&CRS=' + encodeURIComponent(q.crs) + '&FORMAT_OPTIONS=dpi%3A225&WIDTH=' + q.width + '&HEIGHT=' + q.height + '&BBOX=' + encodeURIComponent(q.bbox.join(','));
          const r = await fetch(url);
          if (!r.ok) return { id: q.id, ok: false, status: r.status };
          const buf = new Uint8Array(await r.arrayBuffer());
          let s = '';
          for (let i = 0; i < buf.length; i += 32768) s += String.fromCharCode.apply(null, buf.subarray(i, i + 32768));
          return { id: q.id, ok: true, status: r.status, png: btoa(s) };
        }
        const body = q.kind === 'extent' ? 'gisLevels=' + encodeURIComponent(q.gis_levels)
          : q.kind === 'plot_at_xy' ? 'giscode=' + gis + '&x=' + q.x + '&y=' + q.y + '&plotno='
          : 'giscode=' + gis + '&plotno=' + encodeURIComponent(q.plotno);
        const path = q.kind === 'extent' ? 'MapInfo/getVVVVExtentGeoref' : q.kind === 'plot_at_xy' ? 'MapInfo/getPlotAtXY' : 'MapInfo/getPlotByPlotNo';
        const r = await post(path, body);
        return { id: q.id, ok: r.ok, status: r.status, text: await r.text() };
      } catch (e) { return { id: q.id, ok: false, status: 0 }; }
    };
    for (;;) {
      const v = await get('/next');
      say((v.progress || 0) + '% — ' + (v.message || v.stage));
      if (v.status !== 'active') {
        if (v.status === 'failed') throw new Error(v.message || 'sync failed');
        return;
      }
      if (v.wait || !v.batch) { await new Promise((ok) => setTimeout(ok, 2000)); continue; }
      const queue = v.batch.requests.slice(), results = [];
      await Promise.all([0, 1].map(async () => { while (queue.length) results.push(await run1(v.gis_code, queue.shift())); }));
      const busy = results.filter((x) => !x.ok).length;
      if (busy > results.length / 4) {
        say('Bhu-Naksha is busy; pausing 30 s');
        await sleep(30000);
      }
      await get('/results', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ batch_id: v.batch.id, results }) });
    }
  };

  const run = (fn) => async () => { [...box.querySelectorAll('button')].forEach((b) => { b.disabled = true; }); try { await fn(); done(true); } catch (e) { say('failed: ' + e.message); done(false); } };
  btn('Export village map', run(exportMap));
  btn('Sync with Khasra GPS…', run(syncWithApp));
  btn('✕', () => box.remove());
})();`;

export const BOOKMARKLET = `javascript:${encodeURIComponent(SOURCE)}`;

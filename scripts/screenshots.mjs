// 以無頭 Chromium 開啟檢視器，依序切換視角／圖層並截圖，同時記錄載入時間與傳輸量。
// 用法：先 `npm run build && npm run preview`，再執行 `node scripts/screenshots.mjs [baseUrl] [outDir]`
// 需要 playwright（可用全域安裝，或 `npm i -D playwright && npx playwright install chromium`）。
import { createRequire } from 'node:module';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';

const { chromium } = createRequire(import.meta.url)('playwright');
const base = process.argv[2] || 'http://localhost:4173/';
const outDir = process.argv[3] || 'docs/screenshots';
const only = process.env.SHOTS?.split(',');
mkdirSync(outDir, { recursive: true });

const SHOTS = [
  { name: '01-overview', view: 'overview', layers: { mesh: true, terrain: true, buildings: false, roads: false }, imagery: 'PHOTO2' },
  { name: '02-street', view: 'street', layers: { mesh: true, terrain: true, buildings: false, roads: false }, imagery: 'PHOTO2' },
  { name: '03-compare', view: 'street', layers: { mesh: true, terrain: true, buildings: true, roads: false }, imagery: 'PHOTO2', compare: true, split: 0.5 },
  { name: '04-basin', view: 'basin', layers: { mesh: true, terrain: true, buildings: false, roads: false }, imagery: 'PHOTO2' },
  { name: '05-lod1-only', view: 'overview', layers: { mesh: false, terrain: true, buildings: true, roads: true }, imagery: 'PHOTO2' },
  { name: '06-baked-texture', view: 'overview', layers: { mesh: false, terrain: true, buildings: false, roads: false }, imagery: 'baked' },
  { name: '07-taiwan', view: 'taiwan', layers: { mesh: true, terrain: true, buildings: false, roads: false }, imagery: 'PHOTO2' },
].filter((s) => !only || only.includes(s.name));

const browser = await chromium.launch({
  args: ['--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'],
});
const page = await browser.newPage({ viewport: { width: 1280, height: 760 }, deviceScaleFactor: Number(process.env.DSF || 1) });
// 軟體渲染（SwiftShader）下 2 倍解析度會慢到瓦片載不完；有 GPU 的機器可設 DSF=2。
const errors = [];
page.on('pageerror', (e) => errors.push(e.message));
page.on('console', (m) => m.type() === 'error' && errors.push(m.text().slice(0, 200)));

let net = { requests: 0, bytes: 0, failed: 0, byHost: {} };
page.on('requestfinished', async (req) => {
  const url = new URL(req.url());
  if (url.protocol === 'blob:' || url.hostname === 'localhost') return;
  const sizes = await req.sizes().catch(() => null);
  const res = await req.response();
  net.requests += 1;
  if (res && res.status() >= 400) net.failed += 1;
  const b = sizes ? sizes.responseBodySize + sizes.responseHeadersSize : 0;
  net.bytes += b;
  net.byHost[url.hostname] = (net.byHost[url.hostname] || 0) + b;
});

await page.goto(`${base}#overview`, { waitUntil: 'load' });
await page.waitForFunction(() => window.__terrain3d, null, { timeout: 60000 });
await page.evaluate((dsf) => {
  const v = window.__terrain3d.viewer;
  v.useBrowserRecommendedResolution = dsf <= 1; // DSF>1 時 3D 畫面也用高解析度
  v.targetFrameRate = 4; // 軟體渲染時降低幀率，把 CPU 留給瓦片解碼與處理
}, Number(process.env.DSF || 1));

const report = [];
for (const shot of SHOTS) {
  net = { requests: 0, bytes: 0, failed: 0, byHost: {} };
  const t0 = Date.now();
  await page.evaluate((s) => window.__terrain3d.set({ compare: false, ...s }), shot);
  const wait = await page.evaluate((ms) => window.__terrain3d.waitForTiles(ms), Number(process.env.WAIT_MS || 420000));
  // 暫停渲染迴圈、手動畫一格，避免軟體渲染持續佔用而截不到圖
  await page.evaluate(() => {
    const v = window.__terrain3d.viewer;
    v.useDefaultRenderLoop = false;
    v.render();
  });
  await page.screenshot({ path: `${outDir}/${shot.name}.jpg`, type: 'jpeg', quality: 82, timeout: 120000 });
  await page.evaluate(() => (window.__terrain3d.viewer.useDefaultRenderLoop = true));
  const entry = {
    name: shot.name,
    loaded: wait.ok,
    seconds: Math.round((Date.now() - t0) / 100) / 10,
    requests: net.requests,
    failed: net.failed,
    megabytes: Math.round(net.bytes / 1e5) / 10,
    terrainRepair: await page.evaluate(() => ({ ...window.__terrain3d.repairStats })),
    byHostMB: Object.fromEntries(Object.entries(net.byHost).map(([h, b]) => [h, Math.round(b / 1e5) / 10])),
  };
  report.push(entry);
  console.log(JSON.stringify(entry));
}
let previous = [];
try {
  previous = JSON.parse(readFileSync(`${outDir}/report.json`, 'utf8')).report.filter((r) => !report.some((n) => n.name === r.name));
} catch {}
const merged = [...previous, ...report].sort((a, b) => a.name.localeCompare(b.name));
writeFileSync(`${outDir}/report.json`, JSON.stringify({ when: new Date().toISOString(), report: merged, errors: errors.slice(0, 20) }, null, 2));
console.log('errors:', errors.slice(0, 10));
await browser.close();

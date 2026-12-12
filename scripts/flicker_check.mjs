// 閃爍（z-fighting）檢測：同一視角把相機橫移數公分、各渲染一格，逐像素比較。
// 正常表面移動數公分時畫面幾乎不變；兩個重疊面互相搶深度時，會有大片像素在兩格之間跳動。
// 用法：node scripts/flicker_check.mjs [baseUrl] [view1,view2,...]
import { createRequire } from 'node:module';

const { chromium } = createRequire(import.meta.url)('playwright');
const base = process.argv[2] || 'http://localhost:4173/';
const views = (process.argv[3] || 'puli,puliStreet,taipei,taichung,kaohsiung,hualien,yushan').split(',');
const browser = await chromium.launch({
  args: ['--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'],
});
const page = await browser.newPage({ viewport: { width: 1280, height: 760 } });
await page.goto(`${base}#taiwan`, { waitUntil: 'load' });
await page.waitForFunction(() => window.__terrain3d);
const results = [];
for (const view of views) {
  const r = await page.evaluate(async ({ view, terrainOnly }) => {
    const t = window.__terrain3d;
    const v = t.viewer;
    v.targetFrameRate = 4;
    await t.set({ view, layers: terrainOnly ? { mesh: false, buildings: false } : { mesh: true, buildings: true } });
    const wait = await t.waitForTiles(420000);
    v.useDefaultRenderLoop = false;
    const grab = async () => {
      v.render();
      const url = v.scene.canvas.toDataURL('image/png');
      const img = new Image();
      await new Promise((res) => { img.onload = res; img.src = url; });
      const c = document.createElement('canvas');
      c.width = img.width; c.height = img.height;
      const ctx = c.getContext('2d');
      ctx.drawImage(img, 0, 0);
      return ctx.getImageData(0, 0, c.width, c.height).data;
    };
    const cam = v.camera;
    const a = await grab();
    cam.moveRight(0.05);
    const b = await grab();
    cam.moveLeft(0.05);
    const c = await grab(); // 回到原位：應與 a 完全相同（排除渲染本身的不確定性）
    v.useDefaultRenderLoop = true;
    let moved = 0, same = 0, n = 0;
    for (let i = 0; i < a.length; i += 4) {
      // 只看畫面中間 3D 區域（略過左側面板與底部狀態列）
      const px = (i / 4) % v.scene.canvas.width, py = Math.floor(i / 4 / v.scene.canvas.width);
      if (px < 330 || py > v.scene.canvas.height - 40) continue;
      n++;
      const d1 = Math.abs(a[i] - b[i]) + Math.abs(a[i + 1] - b[i + 1]) + Math.abs(a[i + 2] - b[i + 2]);
      const d2 = Math.abs(a[i] - c[i]) + Math.abs(a[i + 1] - c[i + 1]) + Math.abs(a[i + 2] - c[i + 2]);
      if (d1 > 120) moved++;
      if (d2 > 0) same++;
    }
    return { view, loaded: wait.ok, changedAfter5cm: moved / n, nondeterministic: same / n };
  }, { view, terrainOnly: !!process.env.TERRAIN_ONLY });
  results.push(r);
  console.log(JSON.stringify(r));
}
await browser.close();
const bad = results.filter((r) => r.changedAfter5cm > 0.002);
console.log(bad.length ? `可能閃爍：${bad.map((r) => r.view).join(', ')}` : '各視角移動 5 cm 後變化像素皆 < 0.2%，未偵測到閃爍');

// 修補國土測繪中心 Terrain20M（測試用）地形瓦片的缺陷，並限制細分深度。
//
// 1. 深度上限：Terrain20M 原始資料是 20 m DTM，第 16 層瓦片的網格間距約 19 m，再往下只是內插、
//    不會增加地形細節，卻會多出大量瓦片請求。因此第 MAX_LEVEL 層以下的子節點直接剪除，
//    地表清晰度改由披覆的正射影像負責（見 drapeBoost.js）。
//
// 2. 零高程修補：
// 實測（2026-12）：部分瓦片的 32×32 高程網格中，邊緣一整列頂點高程為 0（NoData 被當成海平面），
// 在瓦片邊緣形成垂直落到海平面的「牆」（埔里周邊抽查：第 14 層 62%、第 16 層 17% 的瓦片）。
// 這裡攔截 Terrain20M 的 tile.b3dm，在交給 Cesium 解析前，
// 把高程約為 0 的頂點沿橢球法向量抬高到水平距離最近的正常頂點高度。只處理內陸瓦片
// （正常頂點中位數高於 20 m），避免誤改海岸附近真正接近 0 m 的地形。
import { Cartesian3, Ellipsoid, Resource } from 'cesium';

const TERRAIN_TILE = /\/Terrain20M\/.+\/tile\.b3dm(\?|$)/;
const TERRAIN_TILESET = /\/Terrain20M\/.+\/(\d+)\/\d+\/\d+\/tileset\.json(\?|$)/;
export const MAX_LEVEL = 16;
const SKIRT_BELOW = -200; // 裙邊頂點落在 -250 m
const ZERO = 0.5;

export const repairStats = { tiles: 0, repaired: 0, vertices: 0 };

export function installTerrainRepair() {
  const original = Resource.prototype.fetchArrayBuffer;
  Resource.prototype.fetchArrayBuffer = function (...args) {
    const promise = original.apply(this, args);
    if (!promise) return promise;
    const level = TERRAIN_TILESET.exec(this.url)?.[1];
    if (level !== undefined && Number(level) >= MAX_LEVEL) return promise.then(pruneChildren);
    if (!TERRAIN_TILE.test(this.url)) return promise;
    return promise.then((buffer) => {
      try {
        return repairB3dm(buffer);
      } catch (err) {
        console.warn('Terrain tile repair skipped:', err);
        return buffer;
      }
    });
  };
}

function pruneChildren(buffer) {
  const json = JSON.parse(new TextDecoder().decode(buffer));
  if (!json.root?.children) return buffer;
  delete json.root.children;
  return new TextEncoder().encode(JSON.stringify(json)).buffer;
}

function repairB3dm(buffer) {
  const view = new DataView(buffer);
  if (view.getUint32(0, true) !== 0x6d643362) return buffer; // 'b3dm'
  repairStats.tiles += 1;
  const ftJsonLen = view.getUint32(12, true);
  const ftBinLen = view.getUint32(16, true);
  const btJsonLen = view.getUint32(20, true);
  const btBinLen = view.getUint32(24, true);
  const decoder = new TextDecoder();
  const featureTable = JSON.parse(decoder.decode(new Uint8Array(buffer, 28, ftJsonLen)));
  const glbStart = 28 + ftJsonLen + ftBinLen + btJsonLen + btBinLen;

  const jsonLen = view.getUint32(glbStart + 12, true);
  const gltf = JSON.parse(decoder.decode(new Uint8Array(buffer, glbStart + 20, jsonLen)));
  const binStart = glbStart + 20 + jsonLen + 8;
  const rtc = featureTable.RTC_CENTER ?? gltf.extensions?.CESIUM_RTC?.center ?? [0, 0, 0];
  if (gltf.nodes?.some((n) => n.matrix || n.rotation || n.scale)) return buffer; // 只處理簡單結構

  let out; // 需要修改時才複製
  for (const mesh of gltf.meshes) {
    for (const prim of mesh.primitives) {
      const acc = gltf.accessors[prim.attributes.POSITION];
      const bv = gltf.bufferViews[acc.bufferView];
      if (acc.componentType !== 5126 || (bv.byteStride && bv.byteStride !== 12)) continue;
      const offset = binStart + (bv.byteOffset ?? 0) + (acc.byteOffset ?? 0);
      const pos = new Float32Array(buffer.slice(offset, offset + acc.count * 12));
      const fixed = repairPositions(pos, rtc);
      if (fixed > 0) {
        out ??= buffer.slice(0);
        new Float32Array(out, offset, acc.count * 3).set(pos);
        repairStats.vertices += fixed;
      }
    }
  }
  if (out) repairStats.repaired += 1;
  return out ?? buffer;
}

// glTF（Y 軸朝上）→ 3D Tiles（Z 軸朝上）：(x, y, z) → (x, -z, y)，再加上 RTC_CENTER。
function repairPositions(pos, rtc) {
  const n = pos.length / 3;
  const ecef = new Array(n);
  const carto = new Array(n);
  for (let i = 0; i < n; i++) {
    const p = new Cartesian3(pos[i * 3] + rtc[0], -pos[i * 3 + 2] + rtc[1], pos[i * 3 + 1] + rtc[2]);
    ecef[i] = p;
    carto[i] = Ellipsoid.WGS84.cartesianToCartographic(p);
  }
  const good = [];
  const bad = [];
  for (let i = 0; i < n; i++) {
    const h = carto[i]?.height;
    if (h === undefined || h < SKIRT_BELOW) continue;
    (Math.abs(h) < ZERO ? bad : good).push(i);
  }
  if (!bad.length || !good.length) return 0;
  const heights = good.map((i) => carto[i].height).sort((a, b) => a - b);
  if (heights[heights.length >> 1] < 20) return 0;

  const normal = new Cartesian3();
  for (const i of bad) {
    const c = carto[i];
    const cosLat = Math.cos(c.latitude);
    let best = -1;
    let bestD = Infinity;
    for (const j of good) {
      const dx = (carto[j].longitude - c.longitude) * cosLat;
      const dy = carto[j].latitude - c.latitude;
      const d = dx * dx + dy * dy;
      if (d < bestD) {
        bestD = d;
        best = j;
      }
    }
    const dh = carto[best].height - c.height;
    Ellipsoid.WGS84.geodeticSurfaceNormal(ecef[i], normal);
    const x = ecef[i].x + normal.x * dh - rtc[0];
    const y = ecef[i].y + normal.y * dh - rtc[1];
    const z = ecef[i].z + normal.z * dh - rtc[2];
    // 反轉軸向：3D Tiles (X, Y, Z) → glTF (X, Z, -Y)
    pos[i * 3] = x;
    pos[i * 3 + 1] = z;
    pos[i * 3 + 2] = -y;
  }
  return bad.length;
}

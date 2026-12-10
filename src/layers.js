// 內政部國土測繪中心（NLSC）免申請介接的 3D Tiles 與 WMTS 服務。
// 服務清單：https://3dtiles.nlsc.gov.tw/tiles3d/Service （JSON，2026-12 實測）
// 所有端點皆回應 Access-Control-Allow-Origin: *，瀏覽器可直接串流。

const TILES = 'https://3dtiles.nlsc.gov.tw';

export const NLSC_CREDIT = '圖資來源：內政部國土測繪中心';

export const TILESETS = {
  // 三維實景影像網格模型（傾斜攝影 Integrated Mesh）。服務清單中目前唯一公開的 MESH 圖層。
  // 實測（2026-12）：tileset 列到 L22，但伺服器只提供到 L20，L21/L22 一律回 406（上游 404），
  // 因此前端先剪掉這兩層；另外此 tileset 的 geometricError 約等於貼圖像素大小（公尺），
  // 比一般 3D Tiles 小一個數量級，放大 16 倍後 Cesium 的細緻度才會正常細分。
  mesh: {
    label: '實景網格 · 埔里都市計畫',
    url: `${TILES}/MESH/tiles3d/M03/tileset.json`,
    dropContent: /(^|\/)L2[1-9]_/,
    geometricErrorScale: 16,
  },
  // 20 m 網格數值地形（服務清單標示「測試用」），另有「電子地圖」貼圖版（路徑把「正射影像」換成「電子地圖」）。
  // 「正射影像」版的貼圖已燒入路名與地標標註，因此預設改用 WMTS 正射影像披覆在地形上。
  terrain: {
    label: '20 m 數值地形',
    url: `${TILES}/Terrain20M/tiles3d/${encodeURIComponent('正射影像')}/0/0/0/tileset.json`,
  },
  // 南投縣三維建物（分棟版），以縣市為單位。
  buildings: {
    label: '3D 建物 · 南投縣分棟版',
    url: `${TILES}/building/tiles3d/41/tileset.json`,
  },
  // 南投縣一般道路（地形貼合版）。
  roads: {
    label: '3D 道路 · 南投縣地形貼合版',
    url: `${TILES}/road2nd/tiles3d/11/tileset.json`,
  },
};

// WMTS（GoogleMapsCompatible / Web Mercator）影像：同時鋪在地球橢球面與披覆在 20 m 地形上。
export const BASEMAPS = {
  PHOTO2: { label: '正射影像（無標註）', layer: 'PHOTO2', maximumLevel: 19 },
  EMAP: { label: '通用電子地圖', layer: 'EMAP', maximumLevel: 19 },
  MOI_HILLSHADE: { label: '陰影圖', layer: 'MOI_HILLSHADE', maximumLevel: 16 },
};

export function wmtsUrl(layer) {
  return `https://wmts.nlsc.gov.tw/wmts/${layer}/default/GoogleMapsCompatible/{z}/{y}/{x}`;
}

// 埔里實景網格中心（由 tileset 根節點包圍球換算）。
export const PULI = { lon: 120.9673, lat: 23.9663 };

// 相機預設視角：position 為相機位置，heading/pitch 單位為度。
export const VIEWS = {
  overview: {
    label: '埔里市區全景',
    lon: 120.9555, lat: 23.9455, height: 1500, heading: 30, pitch: -28,
  },
  street: {
    label: '市區近景',
    lon: 120.9660, lat: 23.9612, height: 620, heading: 15, pitch: -30,
  },
  basin: {
    label: '埔里盆地地形',
    lon: 120.9100, lat: 23.9000, height: 4200, heading: 40, pitch: -18,
  },
  taiwan: {
    label: '全臺灣',
    lon: 120.95, lat: 20.5, height: 430000, heading: 0, pitch: -52,
  },
};

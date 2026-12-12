// 圖資設定。所有 3D Tiles 索引由 tools/tilesets/prepare_tilesets.py 產製，地形由 tools/terrain/build_terrain.py 產製。
import tilesets from './data/tilesets.json';

export const NLSC_CREDIT = '圖資來源：內政部國土測繪中心、內政部地政司（20 m DTM）';

// 自建地形（quantized-mesh）。可用環境變數 VITE_TERRAIN_URL 改指向其他主機。
export const TERRAIN_URL = import.meta.env.VITE_TERRAIN_URL || './terrain/';

// 3D Tiles 索引所在位置（public/tilesets 產製後的路徑前綴）。
export const DATA_URL = import.meta.env.VITE_DATA_URL || './';

export const MESHES = tilesets.meshes ?? [];
export const BUILDINGS = tilesets.buildings ?? [];

// 建物模型的載入策略：鏡頭離地低於 maxHeight 才顯示；縣市範圍邊緣距鏡頭小於 activate 公尺就載入，
// 大於 deactivate 公尺就釋放（兩者差距避免來回切換）。
// zOffset：建物整體下移（公尺）。實測（2026-12-12，埔里 26 棟）建物底部比官方 DTM 高 +0.30 m（最大 +0.48 m），
// 下移 0.5 m 讓底部埋入地形，近看不會在建物下方露出細縫。
export const BUILDING_POLICY = { maxHeight: 25000, activate: 8000, deactivate: 20000, zOffset: -0.5 };

// WMTS（GoogleMapsCompatible / Web Mercator），直接鋪在自建地形上。
export const BASEMAPS = {
  PHOTO2: { label: '正射影像', layer: 'PHOTO2', maximumLevel: 19 },
  EMAP: { label: '通用電子地圖', layer: 'EMAP', maximumLevel: 19 },
  MOI_HILLSHADE: { label: '陰影圖', layer: 'MOI_HILLSHADE', maximumLevel: 16 },
};

export function wmtsUrl(layer) {
  return `https://wmts.nlsc.gov.tw/wmts/${layer}/default/GoogleMapsCompatible/{z}/{y}/{x}`;
}

// 預設視角：相機位置（經緯度、離橢球高度）與 heading / pitch（度）。
export const VIEWS = {
  taiwan: { label: '全臺灣', lon: 120.95, lat: 20.5, height: 430000, heading: 0, pitch: -52 },
  puli: { label: '埔里（實景網格）', lon: 120.9555, lat: 23.9455, height: 1500, heading: 30, pitch: -28 },
  puliStreet: { label: '埔里市區近景', lon: 120.966, lat: 23.9612, height: 620, heading: 15, pitch: -30 },
  taipei: { label: '臺北 101', lon: 121.5545, lat: 25.0215, height: 900, heading: 25, pitch: -22 },
  taichung: { label: '臺中七期', lon: 120.6395, lat: 24.1495, height: 900, heading: 30, pitch: -24 },
  kaohsiung: { label: '高雄港區', lon: 120.2905, lat: 22.5975, height: 900, heading: 35, pitch: -22 },
  hualien: { label: '花蓮與中央山脈', lon: 121.67, lat: 23.93, height: 2500, heading: 290, pitch: -14 },
  yushan: { label: '玉山山區', lon: 120.80, lat: 23.40, height: 4500, heading: 65, pitch: -12 },
};

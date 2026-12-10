import {
  Cartesian3,
  Cartographic,
  Cesium3DTileset,
  ClippingPolygon,
  ClippingPolygonCollection,
  Color,
  Credit,
  EllipsoidTerrainProvider,
  ImageryLayer,
  RequestScheduler,
  Math as CesiumMath,
  ScreenSpaceEventHandler,
  ScreenSpaceEventType,
  SplitDirection,
  UrlTemplateImageryProvider,
  Viewer,
} from 'cesium';
import 'cesium/Build/Cesium/Widgets/widgets.css';
import './style.css';
import footprint from './data/puli-mesh-footprint.json';
import { BASEMAPS, NLSC_CREDIT, TILESETS, VIEWS, wmtsUrl } from './layers.js';
import { installTerrainRepair, repairStats } from './terrainRepair.js';
import { installDrapeBoost } from './drapeBoost.js';

installTerrainRepair();
installDrapeBoost();
// 兩台 NLSC 主機都支援 HTTP/2，提高每台主機的並行請求上限（Cesium 預設 18），披覆影像才不會排隊太久。
RequestScheduler.requestsByServer['3dtiles.nlsc.gov.tw:443'] = 36;
RequestScheduler.requestsByServer['wmts.nlsc.gov.tw:443'] = 36;

const $ = (id) => document.getElementById(id);
const credit = new Credit(NLSC_CREDIT, true);

function imageryLayer(key) {
  const b = BASEMAPS[key];
  return new ImageryLayer(
    new UrlTemplateImageryProvider({ url: wmtsUrl(b.layer), maximumLevel: b.maximumLevel, credit }),
  );
}

const viewer = new Viewer('viewer', {
  baseLayer: imageryLayer('PHOTO2'),
  terrainProvider: new EllipsoidTerrainProvider(),
  baseLayerPicker: false,
  geocoder: false,
  homeButton: false,
  sceneModePicker: false,
  navigationHelpButton: false,
  animation: false,
  timeline: false,
  fullscreenButton: false,
  infoBox: false,
  selectionIndicator: false,
  contextOptions: { webgl: { preserveDrawingBuffer: true } }, // 讓截圖腳本可讀取畫面
});
const { scene } = viewer;
scene.globe.baseColor = Color.fromCssColorString('#1d3b4f');
scene.globe.maximumScreenSpaceError = 3; // 地球底圖大多被地形瓦片蓋住，降低其影像請求量
scene.highDynamicRange = false;
viewer.cesiumWidget.creditContainer.classList.add('credits');

// ---------------------------------------------------------------------------
// 3D Tiles 載入
// ---------------------------------------------------------------------------

// 先讀 tileset.json、修正內容後再交給 Cesium：
// 1. 移除伺服器實際未提供的層級（dropContent），避免近看時出現破洞；
// 2. 依 geometricErrorScale 放大幾何誤差，讓細緻度門檻符合一般 3D Tiles 慣例；
// 3. 把相對路徑改成絕對網址，才能用 Blob URL 載入修正後的 JSON。
async function preparedTilesetUrl({ url, dropContent, geometricErrorScale = 1 }) {
  if (!dropContent && geometricErrorScale === 1) return url;
  const json = await (await fetch(url)).json();
  const fix = (tile) => {
    tile.geometricError *= geometricErrorScale;
    if (tile.content?.uri) tile.content.uri = new URL(tile.content.uri, url).href;
    if (tile.children) {
      tile.children = tile.children.filter((c) => !(dropContent && dropContent.test(c.content?.uri ?? '')));
      tile.children.forEach(fix);
      tile.children = tile.children.filter((c) => c.content || c.children);
      if (!tile.children.length) delete tile.children;
    }
  };
  json.geometricError *= geometricErrorScale;
  fix(json.root);
  return URL.createObjectURL(new Blob([JSON.stringify(json)], { type: 'application/json' }));
}

const footprintClip = Cartesian3.fromDegreesArray(footprint.clip.flat());
const makeClip = () =>
  new ClippingPolygonCollection({ polygons: [new ClippingPolygon({ positions: footprintClip })] });

const state = { sse: 16, imagery: 'PHOTO2', compare: false, drapeBoost: 2 };
const visible = { mesh: true, terrain: true, buildings: false, roads: false };
const loading = {}; // slot -> Promise<Cesium3DTileset>
const loaded = {}; // slot -> Cesium3DTileset

function loadSlot(slot, key) {
  loading[slot] ??= preparedTilesetUrl(TILESETS[key])
    .then((u) => Cesium3DTileset.fromUrl(u, { maximumScreenSpaceError: state.sse, credit }))
    .then((ts) => {
      ts.__pending = 0;
      ts.loadProgress.addEventListener((p, q) => {
        ts.__pending = p + q;
        updateStatus();
      });
      if (key === 'terrain') drapeImagery(ts);
      scene.primitives.add(ts);
      loaded[slot] = ts;
      return ts;
    });
  return loading[slot];
}

// 地形 tileset 上披覆 WMTS 影像；選「內建貼圖」時不披覆，直接顯示瓦片自帶貼圖（含標註）。
function drapeImagery(ts) {
  ts.imageryLayers.removeAll();
  if (state.imagery === 'baked') return;
  const layer = imageryLayer(state.imagery);
  layer.drapeLevelBoost = state.drapeBoost;
  ts.imageryLayers.add(layer);
}

async function applyState() {
  const jobs = [];
  if (visible.mesh) jobs.push(loadSlot('mesh', 'mesh'));
  if (visible.terrain) jobs.push(loadSlot('terrain', 'terrain'));
  if (visible.terrain && state.compare) jobs.push(loadSlot('terrainFull', 'terrain'));
  if (visible.buildings) jobs.push(loadSlot('buildings', 'buildings'));
  if (visible.roads) jobs.push(loadSlot('roads', 'roads'));
  await Promise.all(jobs);

  const left = state.compare ? SplitDirection.LEFT : SplitDirection.NONE;
  const right = state.compare ? SplitDirection.RIGHT : SplitDirection.NONE;
  // 每個圖層：[是否顯示, 分割方向, 是否以網格範圍裁切]
  const rules = {
    mesh: [visible.mesh, left, false],
    terrain: [visible.terrain, left, visible.mesh],
    terrainFull: [visible.terrain && state.compare, SplitDirection.RIGHT, false],
    buildings: [visible.buildings, right, visible.mesh && !state.compare],
    roads: [visible.roads, right, visible.mesh && !state.compare],
  };
  for (const [slot, ts] of Object.entries(loaded)) {
    const [show, split, clip] = rules[slot];
    ts.show = show;
    ts.splitDirection = split;
    ts.maximumScreenSpaceError = state.sse;
    if (clip && !ts.clippingPolygons) ts.clippingPolygons = makeClip();
    if (ts.clippingPolygons) ts.clippingPolygons.enabled = clip;
  }
  scene.splitPosition = state.compare ? splitPos : 0;
  $('slider').hidden = !state.compare;
  updateStatus();
}

// ---------------------------------------------------------------------------
// 相機
// ---------------------------------------------------------------------------

function setView(name, duration = 1.6) {
  const v = VIEWS[name];
  const options = {
    destination: Cartesian3.fromDegrees(v.lon, v.lat, v.height),
    orientation: { heading: CesiumMath.toRadians(v.heading), pitch: CesiumMath.toRadians(v.pitch), roll: 0 },
  };
  if (duration === 0) viewer.camera.setView(options);
  else viewer.camera.flyTo({ ...options, duration });
}

// ---------------------------------------------------------------------------
// 介面
// ---------------------------------------------------------------------------

for (const key of Object.keys(visible)) {
  const box = $(`layer-${key}`);
  box.checked = visible[key];
  box.addEventListener('change', () => {
    visible[key] = box.checked;
    applyState();
  });
}

$('imagery').addEventListener('change', (e) => {
  state.imagery = e.target.value;
  viewer.imageryLayers.removeAll();
  viewer.imageryLayers.add(imageryLayer(state.imagery === 'baked' ? 'PHOTO2' : state.imagery));
  for (const slot of ['terrain', 'terrainFull']) if (loaded[slot]) drapeImagery(loaded[slot]);
});

const qualityLabel = (sse) => (sse <= 6 ? '最高' : sse <= 12 ? '高' : sse <= 20 ? '標準' : '省流量');
$('quality').addEventListener('input', (e) => {
  state.sse = Number(e.target.value);
  $('quality-out').textContent = qualityLabel(state.sse);
  applyState();
});
$('quality-out').textContent = qualityLabel(state.sse);

$('compare').addEventListener('change', (e) => {
  state.compare = e.target.checked;
  if (state.compare && !visible.buildings) {
    visible.buildings = true; // 右半邊至少要有建物模型才看得出差異
    $('layer-buildings').checked = true;
  }
  applyState();
});

$('views').innerHTML = Object.entries(VIEWS)
  .map(([k, v]) => `<button type="button" data-view="${k}">${v.label}</button>`)
  .join('');
$('views').addEventListener('click', (e) => {
  const k = e.target.closest('button')?.dataset.view;
  if (k) setView(k);
});

// 比較模式分割線
let splitPos = 0.5;
const slider = $('slider');
function moveSlider(pos) {
  splitPos = Math.min(0.95, Math.max(0.05, pos));
  slider.style.left = `${splitPos * 100}%`;
  if (state.compare) scene.splitPosition = splitPos;
}
let dragging = false;
slider.addEventListener('pointerdown', (e) => {
  dragging = true;
  slider.setPointerCapture(e.pointerId);
});
slider.addEventListener('pointerup', () => (dragging = false));
slider.addEventListener('pointermove', (e) => {
  if (!dragging) return;
  const rect = viewer.container.getBoundingClientRect();
  moveSlider((e.clientX - rect.left) / rect.width);
});

// 滑鼠所指位置的座標與高度
const handler = new ScreenSpaceEventHandler(scene.canvas);
let lastPick = 0;
handler.setInputAction((movement) => {
  const now = performance.now();
  if (now - lastPick < 120 || !scene.pickPositionSupported) return;
  lastPick = now;
  const pos = scene.pickPosition(movement.endPosition);
  if (!pos) return;
  const c = Cartographic.fromCartesian(pos);
  $('cursor').textContent =
    `${CesiumMath.toDegrees(c.longitude).toFixed(5)}°E, ${CesiumMath.toDegrees(c.latitude).toFixed(5)}°N · 高程 ${c.height.toFixed(1)} m`;
}, ScreenSpaceEventType.MOUSE_MOVE);

function updateStatus() {
  const pending = Object.values(loaded).reduce((n, t) => n + (t.show ? t.__pending : 0), 0);
  $('loading').textContent = pending > 0 ? `載入中 ${pending} 個瓦片…` : '瓦片已載入';
  $('loading').classList.toggle('busy', pending > 0);
}

// ---------------------------------------------------------------------------
// 自動化介面（scripts/screenshots.mjs 使用）
// ---------------------------------------------------------------------------

async function waitForTiles(timeoutMs = 180000) {
  const t0 = performance.now();
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  await sleep(1500);
  let stable = 0;
  while (performance.now() - t0 < timeoutMs) {
    const done = Object.values(loaded).every((t) => !t.show || t.tilesLoaded) && scene.globe.tilesLoaded;
    stable = done ? stable + 1 : 0;
    if (stable >= 3) return { ok: true, ms: Math.round(performance.now() - t0) };
    await sleep(500);
  }
  return { ok: false, ms: Math.round(performance.now() - t0) };
}

window.__terrain3d = {
  viewer,
  state,
  visible,
  loaded,
  repairStats,
  setView,
  applyState,
  waitForTiles,
  async set({ view, layers, imagery, compare, split, sse }) {
    if (layers) for (const [k, v] of Object.entries(layers)) ($(`layer-${k}`).checked = visible[k] = v);
    if (imagery) {
      $('imagery').value = imagery;
      $('imagery').dispatchEvent(new Event('change'));
    }
    if (sse) state.sse = sse;
    if (compare !== undefined) state.compare = $('compare').checked = compare;
    if (split !== undefined) moveSlider(split);
    if (view) setView(view, 0);
    await applyState();
  },
};

const startView = location.hash.slice(1);
setView(VIEWS[startView] ? startView : 'overview', 0);
applyState().catch((err) => {
  console.error(err);
  $('loading').textContent = `圖資載入失敗：${err.message}`;
});

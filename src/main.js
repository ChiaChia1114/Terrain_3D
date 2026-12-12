import {
  Cartesian3,
  Cartographic,
  Cesium3DTileset,
  CesiumTerrainProvider,
  ClippingPolygon,
  ClippingPolygonCollection,
  Color,
  Credit,
  EllipsoidGeodesic,
  EllipsoidTerrainProvider,
  ImageryLayer,
  Math as CesiumMath,
  Matrix4,
  Rectangle,
  RequestScheduler,
  ScreenSpaceEventHandler,
  ScreenSpaceEventType,
  UrlTemplateImageryProvider,
  Viewer,
  sampleTerrainMostDetailed,
} from 'cesium';
import 'cesium/Build/Cesium/Widgets/widgets.css';
import './style.css';
import {
  BASEMAPS,
  BUILDINGS,
  BUILDING_POLICY,
  DATA_URL,
  MESHES,
  NLSC_CREDIT,
  TERRAIN_URL,
  VIEWS,
  wmtsUrl,
} from './layers.js';

const footprintFiles = import.meta.glob('./data/*-footprint.json', { eager: true, import: 'default' });
const footprintOf = (name) => footprintFiles[`./data/${name}`];

// 國土測繪中心主機支援 HTTP/2，提高每台主機的並行請求數（Cesium 預設 18）。
RequestScheduler.requestsByServer['3dtiles.nlsc.gov.tw:443'] = 36;
RequestScheduler.requestsByServer['wmts.nlsc.gov.tw:443'] = 36;

const $ = (id) => document.getElementById(id);
const credit = new Credit(NLSC_CREDIT, true);
const state = { sse: 16, imagery: 'PHOTO2' };
const visible = { mesh: true, buildings: true };

function imageryLayer(key) {
  const b = BASEMAPS[key];
  return new ImageryLayer(
    new UrlTemplateImageryProvider({ url: wmtsUrl(b.layer), maximumLevel: b.maximumLevel, credit }),
  );
}

const viewer = new Viewer('viewer', {
  baseLayer: imageryLayer(state.imagery),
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
// 與國土測繪中心 WMTS 在外海的「無資料」填色（RGB 24, 60, 74）一致，避免無影像處出現色差
scene.globe.baseColor = Color.fromCssColorString('#183c4a');
scene.globe.depthTestAgainstTerrain = true; // 3D 模型被山擋住時正確遮蔽
scene.highDynamicRange = false;
viewer.cesiumWidget.creditContainer.classList.add('credits');

function notice(text) {
  const el = $('notice');
  el.textContent = text;
  el.hidden = !text;
}

// ---------------------------------------------------------------------------
// 自建地形
// ---------------------------------------------------------------------------
const terrainReady = CesiumTerrainProvider.fromUrl(TERRAIN_URL)
  .then((provider) => {
    viewer.terrainProvider = provider;
    return true;
  })
  .catch((err) => {
    console.error(err);
    notice('找不到自建地形（public/terrain），目前以平面顯示。請先執行 tools/terrain/build_terrain.py。');
    return false;
  });

// ---------------------------------------------------------------------------
// 實景網格範圍：地形與建物模型在這些範圍內裁掉，避免與網格重疊閃爍
// ---------------------------------------------------------------------------
const meshPolygons = MESHES.map((m) => Cartesian3.fromDegreesArray(footprintOf(m.footprint).clip.flat()));
const makeClip = () =>
  new ClippingPolygonCollection({ polygons: meshPolygons.map((positions) => new ClippingPolygon({ positions })) });
if (meshPolygons.length) scene.globe.clippingPolygons = makeClip();

const tilesets = new Set();
function track(ts) {
  ts.__pending = 0;
  ts.loadProgress.addEventListener((p, q) => {
    ts.__pending = p + q;
    updateStatus();
  });
  ts.tileFailed.addEventListener(() => (ts.__failed = (ts.__failed || 0) + 1));
  tilesets.add(ts);
  return ts;
}

const meshTilesets = [];
for (const m of MESHES) {
  Cesium3DTileset.fromUrl(DATA_URL + m.url, { maximumScreenSpaceError: state.sse, credit })
    .then((ts) => {
      track(ts).show = visible.mesh;
      scene.primitives.add(ts);
      meshTilesets.push(ts);
    })
    .catch((err) => {
      console.error(err);
      notice(`實景網格「${m.name}」載入失敗：${err.message}`);
    });
}

// ---------------------------------------------------------------------------
// 建物模型：依鏡頭位置載入／釋放各縣市
// ---------------------------------------------------------------------------
const active = new Map(); // id -> { tileset, cancelled }
const geodesic = new EllipsoidGeodesic();
function distanceTo(carto, [lon, lat]) {
  geodesic.setEndPoints(
    new Cartographic(carto.longitude, carto.latitude, 0),
    Cartographic.fromDegrees(lon, lat),
  );
  return geodesic.surfaceDistance;
}

function activate(b) {
  const entry = { tileset: null, cancelled: false };
  active.set(b.id, entry);
  Cesium3DTileset.fromUrl(DATA_URL + b.url, {
    maximumScreenSpaceError: state.sse,
    clippingPolygons: meshPolygons.length ? makeClip() : undefined,
    credit,
  })
    .then((ts) => {
      if (entry.cancelled) return ts.destroy();
      entry.tileset = track(ts);
      if (BUILDING_POLICY.zOffset) {
        const up = scene.globe.ellipsoid.geodeticSurfaceNormal(Cartesian3.fromDegrees(...b.center));
        ts.modelMatrix = Matrix4.fromTranslation(Cartesian3.multiplyByScalar(up, BUILDING_POLICY.zOffset, up));
      }
      if (ts.clippingPolygons) ts.clippingPolygons.enabled = visible.mesh;
      scene.primitives.add(ts);
    })
    .catch((err) => {
      console.error(err);
      active.delete(b.id);
      notice(`建物模型「${b.county}」載入失敗：${err.message}`);
    });
}

function deactivate(id) {
  const entry = active.get(id);
  entry.cancelled = true;
  if (entry.tileset) {
    tilesets.delete(entry.tileset);
    scene.primitives.remove(entry.tileset); // remove 會一併 destroy
  }
  active.delete(id);
}

function updateBuildings() {
  const carto = viewer.camera.positionCartographic;
  const show = visible.buildings && carto.height < BUILDING_POLICY.maxHeight;
  for (const b of BUILDINGS) {
    const gap = distanceTo(carto, b.center) - b.radius;
    const want = show && gap < (active.has(b.id) ? BUILDING_POLICY.deactivate : BUILDING_POLICY.activate);
    if (want && !active.has(b.id)) activate(b);
    else if (!want && active.has(b.id)) deactivate(b.id);
  }
  updateStatus();
}
viewer.camera.percentageChanged = 0.02;
viewer.camera.changed.addEventListener(updateBuildings);
viewer.camera.moveEnd.addEventListener(updateBuildings);

// ---------------------------------------------------------------------------
// 介面
// ---------------------------------------------------------------------------
function applyQuality() {
  for (const ts of tilesets) ts.maximumScreenSpaceError = state.sse;
  scene.globe.maximumScreenSpaceError = Math.max(1, state.sse / 8);
}

$('layer-mesh').checked = visible.mesh;
$('layer-mesh').addEventListener('change', (e) => {
  visible.mesh = e.target.checked;
  for (const ts of meshTilesets) ts.show = visible.mesh;
  if (scene.globe.clippingPolygons) scene.globe.clippingPolygons.enabled = visible.mesh;
  for (const { tileset } of active.values()) if (tileset?.clippingPolygons) tileset.clippingPolygons.enabled = visible.mesh;
});
$('layer-buildings').checked = visible.buildings;
$('layer-buildings').addEventListener('change', (e) => {
  visible.buildings = e.target.checked;
  updateBuildings();
});
$('imagery').addEventListener('change', (e) => {
  state.imagery = e.target.value;
  viewer.imageryLayers.removeAll();
  viewer.imageryLayers.add(imageryLayer(state.imagery));
});
const qualityLabel = (sse) => (sse <= 8 ? '最高' : sse <= 14 ? '高' : sse <= 20 ? '標準' : '省流量');
$('quality').addEventListener('input', (e) => {
  state.sse = Number(e.target.value);
  $('quality-out').textContent = qualityLabel(state.sse);
  applyQuality();
});
$('quality-out').textContent = qualityLabel(state.sse);

function setView(name, duration = 1.6) {
  const v = VIEWS[name];
  const options = {
    destination: Cartesian3.fromDegrees(v.lon, v.lat, v.height),
    orientation: { heading: CesiumMath.toRadians(v.heading), pitch: CesiumMath.toRadians(v.pitch), roll: 0 },
  };
  if (duration === 0) viewer.camera.setView(options);
  else viewer.camera.flyTo({ ...options, duration });
}
$('views').innerHTML = Object.entries(VIEWS)
  .map(([k, v]) => `<button type="button" data-view="${k}">${v.label}</button>`)
  .join('');
$('views').addEventListener('click', (e) => {
  const k = e.target.closest('button')?.dataset.view;
  if (k) setView(k);
});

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
  const pending = [...tilesets].reduce((n, t) => n + (t.show ? t.__pending : 0), 0);
  const counties = [...active.keys()].map((id) => BUILDINGS.find((b) => b.id === id)?.county).filter(Boolean);
  $('loading').textContent =
    (pending > 0 ? `載入中 ${pending} 個瓦片` : '瓦片已載入') + (counties.length ? ` · 建物：${counties.join('、')}` : '');
  $('loading').classList.toggle('busy', pending > 0);
}

// ---------------------------------------------------------------------------
// 自動化介面（scripts/screenshots.mjs、驗收測試使用）
// ---------------------------------------------------------------------------
async function waitForTiles(timeoutMs = 300000) {
  const t0 = performance.now();
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  await terrainReady;
  await sleep(1500);
  let stable = 0;
  while (performance.now() - t0 < timeoutMs) {
    updateBuildings();
    const pendingActivation = [...active.values()].some((e) => !e.tileset && !e.cancelled);
    const done =
      !pendingActivation && [...tilesets].every((t) => !t.show || t.tilesLoaded) && scene.globe.tilesLoaded;
    stable = done ? stable + 1 : 0;
    if (stable >= 3) return { ok: true, ms: Math.round(performance.now() - t0) };
    await sleep(500);
  }
  return { ok: false, ms: Math.round(performance.now() - t0) };
}

window.__terrain3d = {
  viewer,
  testing: { Color, Rectangle, Cartesian3 }, // 驗收測試用（例如閃爍檢測的正對照）
  state,
  visible,
  active,
  tilesets,
  setView,
  waitForTiles,
  terrainReady,
  async set({ view, layers, imagery, sse }) {
    if (layers) {
      for (const [k, v] of Object.entries(layers)) {
        const box = $(`layer-${k}`);
        if (box && box.checked !== v) {
          box.checked = v;
          box.dispatchEvent(new Event('change'));
        }
      }
    }
    if (imagery && imagery !== state.imagery) {
      $('imagery').value = imagery;
      $('imagery').dispatchEvent(new Event('change'));
    }
    if (sse) {
      state.sse = sse;
      applyQuality();
    }
    if (view) setView(view, 0);
    updateBuildings();
  },
  // 以自建地形取樣高程（最細層），供驗收測試比對建物與實景網格
  async sampleTerrain(points) {
    await terrainReady;
    const cartos = points.map(([lon, lat]) => Cartographic.fromDegrees(lon, lat));
    const out = await sampleTerrainMostDetailed(viewer.terrainProvider, cartos);
    return out.map((c) => c.height);
  },
};

applyQuality();
const startView = location.hash.slice(1);
setView(VIEWS[startView] ? startView : 'puli', 0);
updateBuildings();

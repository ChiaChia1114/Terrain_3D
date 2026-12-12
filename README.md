# Terrain_3D：臺灣 3D 地形（自建地形＋實景網格＋3D 建物模型）

以 **CesiumJS** 呈現全臺 3D 場景，資料與 **Cesium for Unreal** 共用，目標是控制中心的 Digital Twin：

- **地形**：用內政部 20 m DTM 自行產製 quantized-mesh 地形（不再使用國土測繪中心測試版的 Terrain20M）。
- **有實景網格的地區**（目前免費服務只有埔里都市計畫）：顯示三維實景影像網格，並裁掉底下的地形與建物，避免重疊閃爍。
- **其他地區**：顯示國土測繪中心免費的 3D 建物模型（優先用分棟版），依鏡頭位置自動載入、釋放各縣市。
- **影像**：國土測繪中心 WMTS 正射影像，由 Cesium 原生鋪在地形上。

轉到 Unreal 的步驟見 [docs/UNREAL.md](docs/UNREAL.md)。

## 快速開始

```bash
npm install
# 產製資料（需要 Python 3.10+；DTM 請從 https://data.gov.tw/dataset/176927 下載「不分幅」檔）
scripts/prepare-data.sh 本島.zip 澎湖.zip 金門.zip
npm run dev        # http://localhost:5173
```

- 還沒有 DTM 時可以只跑 `scripts/prepare-data.sh`（不帶參數），檢視器會以平面地形顯示並出現提示。
- `public/terrain/` 與 `public/tilesets/` 是產生檔，不進版控。
- 若資料放在別台主機，用環境變數 `VITE_TERRAIN_URL`、`VITE_DATA_URL` 指定網址。

## 架構

```
內政部 20 m DTM（GeoTIFF, TWD97/TWVD2001）
  └─ tools/terrain/build_terrain.py ──> public/terrain/（quantized-mesh，第 0–14 層）
國土測繪中心 3D Tiles 服務清單
  └─ tools/tilesets/prepare_tilesets.py
       ├─ 實景網格：剪除不存在的層級、幾何誤差 ×16 ──> public/tilesets/mesh/<id>/
       └─ 建物模型：每縣市切成主索引＋子 tileset ──> public/tilesets/buildings/<代碼>/
src/main.js（CesiumJS 檢視器） / Cesium for Unreal（讀同一份資料）
```

## 自建地形

`tools/terrain/build_terrain.py`：

- 資料：內政部 2025 年版 20 m DTM「不分幅」檔（本島、澎湖、金門三個 GeoTIFF，無資料值 −32767）。
- 座標系以檔案內嵌為準：本島 TM 121°；澎湖、金門 TM 119°（其 Metadata.xml 誤寫 EPSG:3826，照它設定澎湖會跑到臺灣東邊海上）。
- 網格點位於像元中心：檔案標記 `AREA_OR_POINT=Point`，GDAL 已換算成角落慣例，不可再偏移半格（否則錯位 10 m）。
- 依 Cesium 的地理座標分割（TMS，第 0 層 2×1 塊）取樣，每塊 129×129 點，最細第 14 層約 8.7 m 間距（DTM 的 2 倍密度）。只到第 13 層（17.5 m）時，山區稜線在 DTM 網格點上的誤差 95% 達 6～7 m。
- 用 Delatin 建 TIN，第 14 層容許誤差 1 m，每往上一層加倍；粗層級先降採樣，避免遠景鋸齒。
- 每個 DEM 各自列入 `available` 範圍，不產製臺灣海峽的空白海面；全臺共 79,241 塊、2.4 GB，產製約 3 分鐘、記憶體約 4.5 GB。
- 自己實作 quantized-mesh 編碼（`tools/terrain/qmesh.py`，自我測試 `test_qmesh.py`）。常見的 Python 編碼器會把經緯度轉成 float32，在經度 121° 附近只剩約 1.5 m 精度，而且邊緣頂點可能被截斷而不被 Cesium 認成邊緣，造成裂縫。這裡全部用 float64，邊緣頂點精確落在 0 或 32767。

品質檢查（官方 DTM，2026-12-12）：

| 項目 | 結果 |
|---|---|
| Cesium 實際取樣 vs DTM（`sampleTerrainMostDetailed`，8 地區 320 點） | 中位數 0.23 m，95% 0.76 m；臺北、臺中、高雄、花蓮、埔里、澎湖、金門最大 ≤ 1.1 m，玉山最大 5.1 m |
| 第 14 層在 DTM 實測網格點上的誤差（各 300 點） | 臺北盆地 95% 0.74 m、埔里 95% 1.24 m；玉山、太魯閣中位數約 0.8 m、95% 3.3～3.8 m（約為 20 m DTM 山區本身的精度） |
| 相鄰瓦片共用邊兩側高差（第 13 層 1,319 組） | 最大 0.05 m（無裂縫，另由 Cesium 裙邊遮蔽） |
| DTM vs 國土測繪中心圖資（埔里 5 點，直接解析原始瓦片） | 建物底部 −0.27～+0.52 m；實景網格地面平均 −0.20 m（一點落在溝渠 −3.0 m） |
| 各地區只開地形的截圖（`docs/screenshots/terrain/`，8 個視角） | 全部載入完成，0 個失敗瓦片，無破洞、無錯位；軟體渲染下每個視角 7～35 秒 |
| 閃爍檢測（相機移 5 cm 前後比對，7 個視角） | 變化像素皆 < 0.002%（門檻 0.2%） |

### 高程基準

DTM、國土測繪中心的實景網格與建物模型都是 **TWVD2001 正高**，國土測繪中心把它直接當作橢球高使用。自建地形沿用相同約定，三者高度才會吻合。接入 GNSS 感測器時的換算方式見 [docs/UNREAL.md](docs/UNREAL.md#3-高程基準接感測器時一定要注意)。

### 已知限制（影像）

國土測繪中心的正射影像（PHOTO2）只涵蓋陸地與沿岸海域；外海在高縮放層級回傳單一顏色（RGB 24, 60, 74）的「無資料」圖磚，低縮放層級則有模糊的真實海面，因此近海會看到深淺交界（例如花蓮視角）。這是影像來源本身的特性，與地形無關；地球底色已設為同一顏色，避免無影像處另有色差。

## 實景網格與建物模型

`tools/tilesets/prepare_tilesets.py` 產生修正後的 tileset 與索引 `src/data/tilesets.json`：

- **實景網格**：國土測繪中心的 tileset 列到 L22，但伺服器只提供到 L20，L21／L22 回 HTTP 406（產製時逐層抽查）。幾何誤差約等於貼圖像素大小，偏小一個數量級，因此放大 16 倍。修正版直接存成檔案，網頁版與 Unreal 共用。
- **建物模型**：全縣的 tileset.json 很大（南投縣分棟版解壓後 30 MB、18.8 萬個節點），Cesium 一次載入會卡頓。這裡在第 5 層切開，主索引約 2,000 個節點，深層節點等鏡頭靠近才載入。模型檔（glb）仍向國土測繪中心串流。
- **檢視器載入策略**（`src/layers.js` 的 `BUILDING_POLICY`）：鏡頭離地 25 km 以下才顯示建物；縣市範圍邊緣在 8 km 內就載入，超過 20 km 就釋放。建物整體下移 0.5 m（`zOffset`）：埔里 26 棟實測建物底部比官方 DTM 高 +0.30 m（最大 +0.48 m），下移後底部埋入地形，不會露出細縫。
- **避免閃爍**：實景網格範圍（`src/data/puli-mesh-footprint.json`，由網格 L17 頂點實算後內縮 20 m）內，地形與建物都裁掉；貼在地表上的 3D 道路模型會與地形共平面而閃爍，所以不載入。

## 驗收工具

| 工具 | 檢查內容 |
|---|---|
| `tools/terrain/check_terrain.py` | 地形解碼高程 vs DEM、相鄰瓦片邊緣是否一致 |
| `tools/tilesets/check_alignment.py` | 建物逐棟底部 vs 地形（懸空／下沉量）、實景網格地面 vs 地形 |
| `scripts/flicker_check.mjs` | 各視角相機移動 5 cm 前後逐像素比對，偵測 z-fighting 閃爍 |
| `scripts/screenshots.mjs` | 各地區截圖、載入時間與傳輸量 |
| `tools/nlsc_tile_audit.py` | 國土測繪中心服務清單、網格層級、原始瓦片稽核 |

## 目前狀態

- [x] 自建地形：以官方 2025 年版 20 m DTM 產製全臺（本島、澎湖、金門）並通過品質檢查
- [x] 檢視器改版：自建地形、實景網格裁切、各縣市建物動態載入
- [x] 實景網格修正版、建物切分（以南投縣離線資料驗證）
- [ ] **實景網格與建物模型的全區驗收**（建物逐棟底部 vs 地形、埔里網格 vs 地形、開啟建物後的閃爍與截圖），以及其他縣市建物索引：國土測繪中心多維度平台 2026-12-11 18:00～12-14 08:00 調校，3D Tiles 主機暫停回應，恢復後執行

## 資料來源與授權

- 內政部地政司：20 公尺網格數值地形模型（政府資料開放授權條款第 1 版）
- 內政部國土測繪中心：三維實景影像網格模型、三維建物模型（免申請 3D Tiles 介接）、WMTS 正射影像
- 使用時請標示「圖資來源：內政部國土測繪中心、內政部地政司」

## 其他文件

- [docs/UNREAL.md](docs/UNREAL.md)：轉到 Unreal Engine 的步驟
- [docs/index.html](docs/index.html)：第一版（使用 Terrain20M）的成效報告與國土測繪中心圖資稽核紀錄

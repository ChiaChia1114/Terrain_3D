# 轉到 Unreal Engine（控制中心 Digital Twin）

網頁版與 Unreal 讀的是**同一套資料**，資料只要維護一份：

| 資料 | 格式 | 網頁版 | Unreal（Cesium for Unreal） |
|---|---|---|---|
| 自建地形 | quantized-mesh（`terrain/layer.json`） | `CesiumTerrainProvider` | Cesium3DTileset，Source 選 From Url，填 `layer.json` 網址 |
| 實景網格（已修正） | 3D Tiles（`tilesets/mesh/<id>/tileset.json`） | `Cesium3DTileset` | Cesium3DTileset，From Url |
| 3D 建物模型（已切分） | 3D Tiles（`tilesets/buildings/<代碼>/tileset.json`） | `Cesium3DTileset`，依鏡頭距離自動載入 | Cesium3DTileset，From Url |
| 正射影像 | WMTS（國土測繪中心） | `UrlTemplateImageryProvider` | 地形上加 Raster Overlay |
| 實景網格範圍 | GeoJSON（`docs/unreal/M03-footprint.geojson`） | `ClippingPolygonCollection` | Cartographic Polygon＋Polygon Raster Overlay |

## 1. 準備資料

在你的電腦上（需要臺灣網路才能下載 DTM）：

```bash
git clone <本 repo> && cd Terrain_3D
npm install
scripts/prepare-data.sh FT_20MDEM.2025.zip P_20MDEM.2025.zip K_20MDEM.2025.zip   # 本島、澎湖、金門
```

Windows 若沒有 bash，可在 PowerShell 逐一執行腳本裡的 `python tools/...` 指令。產出：

- `public/terrain/`：自建地形
- `public/tilesets/`：實景網格修正版、各縣市建物模型切分版

接著把 `public/` 用任何網頁伺服器提供給 Unreal 讀取，例如：

```bash
npx http-server public -p 8080 --cors
```

正式的控制中心建議放在內網主機或 CDN，並開啟 gzip 壓縮。

## 2. Unreal 場景設定

需求：Unreal Engine 5.6 以上、Cesium for Unreal 外掛（Fab 免費取得）、有獨立顯示卡的 Windows 電腦。

1. **CesiumGeoreference**：原點設在控制中心關注的位置，例如埔里 `120.9673, 23.9663`、高度 450 m。原點附近的浮點精度最好。
2. **地形**：新增 Blank 3D Tiles Tileset，Source 選 From Url，網址填 `http://<主機>:8080/terrain/layer.json`。
3. **正射影像**：在地形 tileset 上加 Raster Overlay。建議用 URL Template 類型，網址 `https://wmts.nlsc.gov.tw/wmts/PHOTO2/default/GoogleMapsCompatible/{z}/{y}/{x}`，投影選 Web Mercator。佔位符名稱請以外掛版本的說明為準。
4. **實景網格**：新增 3D Tiles Tileset，From Url 填 `http://<主機>:8080/tilesets/mesh/M03/tileset.json`。這份是修正後的版本：已剪除伺服器沒有的 L21／L22，幾何誤差也已放大 16 倍，直接用原始網址會破洞而且畫質很差。
5. **建物模型**：控制中心通常只看固定區域，直接載入相關縣市即可，例如南投縣 `tilesets/buildings/41/tileset.json`。各縣市代碼見 `src/data/tilesets.json`。建物底部實測比 DTM 高約 0.3 m（最大約 0.5 m），請把建物 tileset 的 Actor 往下移 0.5 m（Z = −50 cm），避免底部露出細縫；網頁版也做了同樣的處理。
6. **裁掉網格下方的地形與建物**：放一個 Cesium Cartographic Polygon，頂點用 `docs/unreal/M03-footprint.geojson` 裡 `kind = clip` 的多邊形，然後在地形與建物 tileset 上加 Polygon Raster Overlay 指向它。少了這一步，網格與地形重疊的地方會閃爍。

## 3. 高程基準（接感測器時一定要注意）

- 自建地形、實景網格、建物模型都使用 **TWVD2001 正高**，而且直接當作橢球高放進 Cesium。國土測繪中心的 3D 圖資本來就這樣處理，三者因此彼此吻合（驗收數據見 README）。
- 控制中心接入的即時資料若是 **GNSS 橢球高**，要先用內政部公告的大地起伏模型換算成 TWVD2001 正高，再放進場景；若是「海拔高度」，可直接使用。
- 不建議只把地形改成橢球高：建物與實景網格會和地形錯開。

## 4. 效能建議

- 各 tileset 的 Maximum Screen Space Error：控制中心大螢幕可從 16 開始調，越大越省資源。
- 建物模型的主索引已經切分，載入一個縣市時只會建立約 2,000 個節點（原始索引南投縣有 18.8 萬個）。
- 實景網格的貼圖已含空拍當下的光影，材質是「不受光照」（KHR_materials_unlit），Unreal 的即時光照不會改變它的外觀。

## 5. 授權提醒

- 免費串流的圖資請標示「圖資來源：內政部國土測繪中心」。
- 若之後購買其他地區的實景網格放進 Unreal 作品並對外收費，屬於加值型。依 2025-07-28 公布的收費標準，先買非加值型、之後轉加值用途可以只補差額。

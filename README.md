# Terrain_3D：臺灣 3D 地形初版（埔里實景網格）

以 **CesiumJS** 即時串流 **內政部國土測繪中心（NLSC）** 免申請開放的 3D Tiles，組成「實景網格＋20 m 數值地形＋正射影像＋3D 建物」的混合場景。初版選定 **南投縣埔里鎮**，因為它是目前免申請服務中唯一提供「三維實景影像網格模型」的地區。

![埔里市區全景](docs/screenshots/01-overview.jpg)

## 快速開始

```bash
npm install
npm run dev        # http://localhost:5173
# 或建置靜態檔：npm run build && npm run preview
```

不需要任何 API 金鑰（不使用 Cesium ion）。所有圖資都由瀏覽器直接向 `3dtiles.nlsc.gov.tw` 與 `wmts.nlsc.gov.tw` 讀取（兩者都回應 `Access-Control-Allow-Origin: *`）。

介面功能：

- 圖層開關：實景網格、20 m 數值地形、南投縣 3D 建物（分棟版）、3D 道路（地形貼合版）
- 影像：正射影像（無標註）、通用電子地圖、陰影圖，或地形瓦片內建貼圖（含標註）
- 比較模式：左右分割，左邊實景網格、右邊地形＋建物模型，可拖曳分割線
- 細緻度滑桿（Cesium 的 maximumScreenSpaceError，越右越省流量）
- 視角：埔里市區全景、市區近景、埔里盆地地形、全臺灣；網址加 `#basin` 等可直接開啟指定視角

## Gemini 對話內容分析與驗證

[Gemini 分享對話「台灣3D城市模型」](https://share.gemini.google/qGAb6LSzgPU9)共有三個提問：臺灣有沒有類似日本 PLATEAU 的 3D 城市模型、請畫示意圖比較各種圖資的效果、實景網格是否全臺都有。下表逐項比對 Gemini 的說法與本專案 2026-12-10 的實測結果。

| Gemini 的說法 | 實測結果 | 判定 |
|---|---|---|
| 國土測繪中心「多維度國家空間資訊服務平臺」（3dmaps.nlsc.gov.tw）是臺灣最接近 PLATEAU 的官方平台 | 網站可連線（HTTP 200） | ✅ |
| 提供免費、免申請的 OGC 3D Tiles 與 I3S 服務，清單在 `3dtiles.nlsc.gov.tw/tiles3d/Service`、`i3s.nlsc.gov.tw/i3s/Service` | 兩份清單都可取得，內容為 JSON；CORS 全開 | ✅ |
| 建物模型涵蓋全臺 | 3D Tiles 清單有 22 縣市建物模型，另有 13 縣市「分棟版」 | ✅（各縣市的 LOD 等級未逐一驗證） |
| 部分都會區已有三維實景影像網格模型，共 51 區 | **3D Tiles 與 I3S 兩份免申請清單的 MESH 群組都只有「埔里都市計畫」1 區**（另有 1 個測試圖層）。51 區應是指需透過國土測繪圖資 e 商城付費申購的實體圖資 | ⚠️ 需區分「可串流」與「可申購」 |
| 實景網格只涵蓋都市計畫區，沒有實景網格的地方要用「DTM＋正射影像＋LOD1 白模」混合補齊 | 與服務內容一致；本初版就是照這個混合圖層架構實作 | ✅ |
| 實景網格的實體檔收費標準（每公頃 40／80 元等） | 屬收費標準法規，不在本次實測範圍 | — 未驗證 |
| 第二個提問「示意圖比較」 | Gemini 的回覆是圖片，分享頁沒有可讀取的文字內容；本專案改以實際渲染截圖比較（見下方「成效」） | — |

## 使用的開放圖資

| 圖層 | 端點 | 格式／範圍 |
|---|---|---|
| 三維實景影像網格（埔里都市計畫） | `https://3dtiles.nlsc.gov.tw/MESH/tiles3d/M03/tileset.json` | 3D Tiles 1.0（b3dm），約 6.2 km²，L15–L20 |
| 20 m 數值地形（測試用） | `https://3dtiles.nlsc.gov.tw/Terrain20M/tiles3d/正射影像/0/0/0/tileset.json` | 3D Tiles 1.0（b3dm），全臺，第 0–20 層，每塊為 32×32 網格 |
| 南投縣三維建物（分棟版） | `https://3dtiles.nlsc.gov.tw/building/tiles3d/41/tileset.json` | 3D Tiles 1.1（glb） |
| 南投縣一般道路（地形貼合版） | `https://3dtiles.nlsc.gov.tw/road2nd/tiles3d/11/tileset.json` | 3D Tiles |
| 正射影像／通用電子地圖／陰影圖 | `https://wmts.nlsc.gov.tw/wmts/{PHOTO2,EMAP,MOI_HILLSHADE}/default/GoogleMapsCompatible/{z}/{y}/{x}` | WMTS（Web Mercator） |

使用時請標示「圖資來源：內政部國土測繪中心」（檢視器右下角已標示）。

## 實測發現與前端處理

這些問題都是直接解析瓦片得到的，可用 `python3 tools/nlsc_tile_audit.py <子指令>` 重現（需要 numpy；`footprint` 另需 shapely）。

1. **實景網格的 L21、L22 層實際上不存在。** tileset 列了 3,184 個 L21／L22 瓦片，但伺服器一律回 HTTP 406（內文為上游 404），L15–L20 則正常。近看時 Cesium 會因此出現破洞。
   → 前端載入前先剪除這兩層（`src/main.js` 的 `preparedTilesetUrl`）。
2. **實景網格的 geometricError 偏小約一個數量級。** 數值約等於貼圖像素大小（L20 為 0.0625 m），照預設門檻 Cesium 幾乎只會顯示最粗的根節點。
   → 前端放大 16 倍（`src/layers.js` 的 `geometricErrorScale`）。
3. **Terrain20M「正射影像」版的貼圖燒入了路名、道路編號與地標符號**，3D 檢視時很干擾，也無法關閉。
   → 改用 WMTS 正射影像 PHOTO2（無標註）披覆在地形上。Cesium 預設每塊地形瓦片只配 1 張影像瓦片，畫面很模糊，因此再提高 2 個影像層級（`src/drapeBoost.js`）。
4. **Terrain20M 部分瓦片的邊緣一整列頂點高程為 0**，在盆地裡拉出直落到海平面的「牆」。在埔里周邊抽查，第 14 層有 62%（10／16）、第 16 層有 17%（6／36）的瓦片有這個問題。
   → 前端攔截 b3dm，把這些頂點沿法向量抬高到最近的正常頂點高度（`src/terrainRepair.js`）。同一支程式也把地形細分上限設在第 16 層：原始資料是 20 m DTM，第 16 層的網格間距約 19 m，再往下只是內插，卻會多出大量請求。
5. **Terrain20M 同一個瓦片網址在不同請求間會回傳不同內容。** 例如 `14/7066/13696` 在 6 次請求中出現 3 種版本。第 20 層各版本高程一致，只差在影像編碼；第 14 層則有兩套高程：一套有零高程列，另一套與第 20 層相比整體偏低 12–18 m。推測是多台後端資料不一致，或瓦片為即時產製。相鄰瓦片拿到不同版本時，遠景山區可能出現台階。
   → 前端無法判斷，列為已知問題（服務本身標示「測試用」）。
6. **三者的垂直對位良好。** 在 5 個取樣點，實景網格地面（5% 分位數）與 20 m 地形相差 −3.4～+1.4 m，3D 建物底部與 20 m 地形相差 0.4 m 以內。三種圖資使用同一套高程基準。
7. 實景網格涵蓋範圍是由 L17 瓦片頂點實際計算的（`tools/nlsc_tile_audit.py footprint`），往內縮 20 m 後用來裁切下方的地形與建物模型，避免與網格重疊閃爍。

### 已知限制

- 切換影像（例如從「地形內建貼圖」切回正射影像）後，已載入的地形瓦片在新影像就緒前，會暫時顯示內建貼圖。
- 遠景偶爾會看到地形台階或接縫，來自上面第 5 點的地形多版本問題。
- 臺灣範圍外的部分粗層級地形瓦片請求會失敗（伺服器的錯誤回應沒有 CORS 標頭），瀏覽器主控台會出現錯誤訊息，但不影響畫面。
- 近景與建物圖層的流量很大（見下表），行動網路使用前要先評估。

## 成效

截圖為無頭 Chromium（SwiftShader 軟體渲染、1280×760）依序實際載入的畫面。載入秒數受軟體渲染拖累，有 GPU 的電腦會快很多。傳輸量是該畫面「新增」的量，表中註明是從空快取開始，或接在哪個畫面之後（沿用其快取），可作為流量的參考。

| 畫面 | 快取狀態 | 載入時間（軟體渲染） | 請求數 | 新增傳輸量 |
|---|---|---|---|---|
| [埔里市區全景](docs/screenshots/01-overview.jpg) | 空快取 | 307 秒 | 1326 | 61.1 MB |
| [市區近景](docs/screenshots/02-street.jpg) | 空快取 | 306 秒 | 1338 | 249.4 MB |
| [左右比較：實景網格 vs 建物模型](docs/screenshots/03-compare.jpg) | 接在近景之後 | 530 秒 | 1751 | 187.9 MB |
| [埔里盆地地形](docs/screenshots/04-basin.jpg) | 接在比較圖之後 | 114 秒 | 1166 | 7.2 MB |
| [沒有實景網格時](docs/screenshots/05-lod1-only.jpg) | 接在盆地之後 | 148 秒 | 661 | 148.2 MB |
| [地形內建貼圖](docs/screenshots/06-baked-texture.jpg) | 接在第 5 張之後 | 15 秒 | 94 | 0.0 MB |
| [全臺灣](docs/screenshots/07-taiwan.jpg) | 空快取 | 134 秒 | 773 | 9.3 MB |

所有截圖與報告頁：`docs/index.html`（可直接用瀏覽器開啟，或以 GitHub Pages 發布 `docs/` 資料夾）。

## 專案結構

```
index.html                    介面
src/main.js                   Cesium 檢視器、圖層管理、比較模式
src/layers.js                 NLSC 端點、預設視角
src/terrainRepair.js          Terrain20M 零高程頂點修補
src/drapeBoost.js             地形披覆影像的層級提升
src/data/puli-mesh-footprint.json   實景網格範圍（由 tools 計算）
scripts/screenshots.mjs       自動截圖與流量統計（Playwright）
tools/nlsc_tile_audit.py      圖資稽核：服務清單、網格層級、地形缺陷、高程對位、範圍
```

## 下一步建議

- **地形**：Terrain20M 是測試服務，有缺陷而且版本不穩定。正式版建議改用政府開放資料的 20 m（或申購的 5 m）DTM，自行產製 quantized-mesh 地形（例如 Cesium ion 上傳或 cesium-terrain-builder），再用 Cesium 原生地形與影像披覆，畫質與效能都會更好。
- **實景網格範圍**：免申請服務目前只有埔里。若要其他都市計畫區（例如臺中、臺南、高雄），需向國土測繪圖資 e 商城申購 3D Tiles 或 3MX，自行託管後即可沿用本檢視器。
- **流量**：近景畫面單次可能傳輸上百 MB，正式上線前應評估 CDN 快取、調整預設細緻度，並注意 NLSC 介接流量規範（座談會簡章提到免費方案每日 9 GB，需以平台現行公告為準）。
- **向國土測繪中心回報**：L21／L22 缺檔、geometricError 偏小、Terrain20M 零高程與多版本問題。

#!/usr/bin/env bash
# 全區驗收：實景網格、各縣市建物模型與自建地形是否吻合，以及開啟網格與建物後的閃爍與截圖。
# 需要能連到國土測繪中心 3D Tiles（3dtiles.nlsc.gov.tw，臺灣網路）。
#
# 用法：scripts/acceptance.sh 路徑/DEM_tawiwan_V2025.tif（或 FT_20MDEM.2025.zip）
# 結果：docs/acceptance/（JSON 與紀錄）、docs/screenshots/full/（各地區截圖）
set -euo pipefail
cd "$(dirname "$0")/.."
DTM="${1:?用法：scripts/acceptance.sh 本島DTM（.tif 或 .zip）}"

[ -d .venv-terrain ] || python3 -m venv .venv-terrain
# shellcheck disable=SC1091
. .venv-terrain/bin/activate
pip install -q -r tools/requirements.txt
[ -f public/terrain/layer.json ] || { echo "請先執行 scripts/prepare-data.sh 產製地形"; exit 1; }

echo "== 1. 產製實景網格修正版與全部縣市建物索引"
python tools/tilesets/prepare_tilesets.py

mkdir -p docs/acceptance
echo "== 2. 埔里實景網格地面 vs 地形"
python tools/tilesets/check_alignment.py --src "$DTM" --mesh public/tilesets/mesh/M03/tileset.json \
  --json docs/acceptance/mesh-M03.json | tee docs/acceptance/mesh-M03.log

echo "== 3. 各地區建物逐棟底部 vs 地形"
# 縣市:區域（west,south,east,north），取市中心與鄉鎮各一
REGIONS=(
  "臺北市:121.560,25.030,121.570,25.040"
  "新北市:121.460,25.005,121.470,25.015"
  "桃園市:121.300,24.985,121.310,24.995"
  "臺中市:120.640,24.155,120.650,24.165"
  "臺南市:120.200,22.990,120.210,23.000"
  "高雄市:120.300,22.620,120.310,22.630"
  "南投縣:120.960,23.900,120.975,23.915"
  "花蓮縣:121.600,23.970,121.610,23.980"
  "臺東縣:121.140,22.750,121.150,22.760"
)
for spec in "${REGIONS[@]}"; do
  county="${spec%%:*}"; region="${spec#*:}"
  code=$(python -c "import json,sys; d=json.load(open('src/data/tilesets.json')); print(next(b['id'] for b in d['buildings'] if b['county']==sys.argv[1]))" "$county")
  echo "-- $county（#$code）"
  python tools/tilesets/check_alignment.py --src "$DTM" --buildings "public/tilesets/buildings/$code/tileset.json" \
    --region "$region" --limit 60 --json "docs/acceptance/buildings-$code.json" | tee -a docs/acceptance/buildings.log
done

echo "== 4. 開啟網格與建物後的閃爍檢測與各地區截圖"
node -e "require('playwright')" 2>/dev/null || { npm i --no-save playwright && npx playwright install chromium; }
npx vite --port 4173 --strictPort > docs/acceptance/vite.log 2>&1 &
VITE_PID=$!
trap 'kill $VITE_PID 2>/dev/null || true' EXIT
for _ in $(seq 1 30); do curl -s -o /dev/null http://localhost:4173/ && break; sleep 1; done
node scripts/flicker_check.mjs http://localhost:4173/ | tee docs/acceptance/flicker.log
node scripts/screenshots.mjs http://localhost:4173/ docs/screenshots/full | tee docs/acceptance/screenshots.log

echo "完成。結果在 docs/acceptance/ 與 docs/screenshots/full/"

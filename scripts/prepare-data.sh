#!/usr/bin/env bash
# 一鍵產製檢視器（與 Cesium for Unreal）需要的資料：
#   1. 自建地形 public/terrain/（由內政部 20 m DTM 產製 quantized-mesh）
#   2. 3D Tiles 索引 public/tilesets/（實景網格修正版、各縣市建物模型切分版）
#
# 用法：scripts/prepare-data.sh 本島.zip [澎湖.zip] [金門.zip]（先列者優先；zip 或解壓後的 .tif 皆可）
# DTM 下載：https://data.gov.tw/dataset/176927 （TGOS 只開放臺灣境內連線）
set -euo pipefail
cd "$(dirname "$0")/.."

if [ ! -d .venv-terrain ]; then
  python3 -m venv .venv-terrain
fi
# shellcheck disable=SC1091
. .venv-terrain/bin/activate
pip install -q -r tools/requirements.txt

if [ $# -ge 1 ]; then
  # 座標系以檔案內嵌為準：本島 TM 121°，澎湖、金門 TM 119°（其 Metadata.xml 誤寫 EPSG:3826）
  args=()
  for f in "$@"; do args+=(--src "$f"); done
  rm -rf public/terrain
  python tools/terrain/build_terrain.py "${args[@]}" --out public/terrain --max-level 13
  python tools/terrain/check_terrain.py --terrain public/terrain "${args[@]}" --points 2000
else
  echo "未提供 DTM，略過地形產製（檢視器會以平面顯示）。"
fi

python tools/tilesets/prepare_tilesets.py
echo "完成。執行 npm run dev 檢視。"

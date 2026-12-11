#!/usr/bin/env bash
# 一鍵產製檢視器（與 Cesium for Unreal）需要的資料：
#   1. 自建地形 public/terrain/（由內政部 20 m DTM 產製 quantized-mesh）
#   2. 3D Tiles 索引 public/tilesets/（實景網格修正版、各縣市建物模型切分版）
#
# 用法：scripts/prepare-data.sh 路徑/不分幅_全台20MDEM(2025).zip [路徑/不分幅_澎湖20MDEM(2025).zip] [路徑/不分幅_金門20MDEM(2025).zip]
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
  args=(--src "$1:EPSG:3826")                       # 臺灣本島：TWD97 TM2 121°
  for extra in "${@:2}"; do
    case "$extra" in
      *金門*|*Kinmen*|*kinmen*) args+=(--src "$extra:EPSG:3825") ;;  # 金門：TM2 119°
      *) args+=(--src "$extra:EPSG:3826") ;;
    esac
  done
  rm -rf public/terrain
  python tools/terrain/build_terrain.py "${args[@]}" --out public/terrain --max-level 13
  python tools/terrain/check_terrain.py --terrain public/terrain "${args[@]}" --points 2000
else
  echo "未提供 DTM，略過地形產製（檢視器會以平面顯示）。"
fi

python tools/tilesets/prepare_tilesets.py
echo "完成。執行 npm run dev 檢視。"

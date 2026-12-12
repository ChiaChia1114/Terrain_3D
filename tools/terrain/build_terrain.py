#!/usr/bin/env python3
"""由 DEM 產製 Cesium quantized-mesh 地形瓦片（自建地形）。

資料來源建議：內政部 20 公尺網格數值地形模型（政府資料開放平臺 dataset 176927「不分幅」GeoTIFF）。
平面坐標 TWD97（臺灣本島、澎湖為 TM2 121°，EPSG:3826；金門為 TM2 119°，EPSG:3825），
高程為 TWVD2001 正高。國土測繪中心的 3D 建物與實景網格也以同一套高程直接當作橢球高使用，
因此這裡沿用相同約定（不加大地起伏），各圖資高度才會吻合。

用法：
  python tools/terrain/build_terrain.py --src DEM_tawiwan.tif [--src DEM_Penghu.tif --src DEM_KinMen.tif] \\
      --out public/terrain --max-level 14

輸出：public/terrain/layer.json 與 {z}/{x}/{y}.terrain（TMS 地理座標分割，第 0 層 2×1 塊）。
第 14 層取樣間距約 8.7 m（DTM 的 2 倍密度）；只到第 13 層（17.5 m）時，山區稜線在 DTM 網格點上的誤差 95% 達 6～7 m。
Cesium：CesiumTerrainProvider.fromUrl('terrain/')；Cesium for Unreal：Cesium3DTileset 的 URL 指向 layer.json。
"""
from __future__ import annotations

import argparse
import json
import math
import multiprocessing as mp
import os
import sys
import time
import zipfile
from dataclasses import dataclass

import numpy as np
import rasterio
from pydelatin import Delatin
from pyproj import Transformer
from scipy.ndimage import map_coordinates

sys.path.insert(0, os.path.dirname(__file__))
from qmesh import encode  # noqa: E402

GRID = 129          # 每塊瓦片的取樣格點數（128 個間隔）
NODATA_BELOW = -100  # 低於此值視為無資料（海面）


@dataclass
class Source:
    name: str
    data: list          # 金字塔：data[k] 為 2^k 倍降採樣後的陣列（float32，無資料為 0）
    transform: tuple    # (x0, dx, y0, dy)：左上角像元中心座標與間距
    to_src: Transformer
    bbox_ll: tuple      # (west, south, east, north)


def open_source(spec: str, pixel_is_point=None) -> Source:
    """spec：路徑[:EPSG]。未指定 EPSG 時採用檔案內嵌的座標系，兩者都沒有才預設 EPSG:3826。

    實測（2025 年版）：臺灣本島檔內嵌 TM 121°；澎湖、金門檔內嵌 TM 119°（其 Metadata.xml 誤寫 EPSG:3826），
    因此預設以檔案內嵌座標系為準。
    """
    path, _, crs = spec.partition(':')
    if path.lower().endswith('.zip'):
        with zipfile.ZipFile(path) as z:
            tifs = [n for n in z.namelist() if n.lower().endswith(('.tif', '.tiff'))]
            if not tifs:
                raise SystemExit(f'{path}: zip 內沒有 GeoTIFF')
            path = f'/vsizip/{path}/{tifs[0]}'
    with rasterio.open(path) as ds:
        arr = ds.read(1).astype(np.float32)
        t = ds.transform
        nodata = ds.nodata
        if not crs:
            crs = ds.crs.to_wkt() if ds.crs else 'EPSG:3826'
        crs_name = crs if crs.startswith('EPSG') else (ds.crs.to_string()[:60] if ds.crs else crs)
    if t.is_identity:
        raise SystemExit(f'{path}: GeoTIFF 沒有地理定位資訊，請先補上 world file')
    mask = ~np.isfinite(arr) | (arr < NODATA_BELOW)
    if nodata is not None:
        mask |= arr == nodata
    arr[mask] = 0.0
    # GDAL 讀 AREA_OR_POINT=Point 的檔案時，已把 transform 換算成「像元角落」慣例；
    # 因此網格點一律位於像元中心（= 角落 + 半格），與 .tfw 記錄的左上角網格點座標一致。
    x0 = t.c + t.a / 2
    y0 = t.f + t.e / 2
    pyramid = [arr]
    while min(pyramid[-1].shape) > 64:
        a = pyramid[-1]
        h, w = (a.shape[0] // 2) * 2, (a.shape[1] // 2) * 2
        pyramid.append(a[:h, :w].reshape(h // 2, 2, w // 2, 2).mean(axis=(1, 3)))
    to_ll = Transformer.from_crs(crs, 'EPSG:4326', always_xy=True)
    xs = [x0, x0 + t.a * (arr.shape[1] - 1)]
    ys = [y0, y0 + t.e * (arr.shape[0] - 1)]
    lons, lats = to_ll.transform(*np.meshgrid(xs, ys))
    valid = np.argwhere(~mask)
    print(f'{os.path.basename(path)}: {arr.shape[1]}×{arr.shape[0]} px，像元 {t.a:g}×{-t.e:g} m，'
          f'左上網格點 ({x0:.0f}, {y0:.0f})，有效 {len(valid) / arr.size:.0%}，'
          f'高程 {arr[~mask].min():.1f}～{arr[~mask].max():.1f} m', flush=True)
    return Source(path, pyramid, (x0, t.a, y0, t.e), Transformer.from_crs('EPSG:4326', crs, always_xy=True),
                  (float(np.min(lons)), float(np.min(lats)), float(np.max(lons)), float(np.max(lats))))


SOURCES: list[Source] = []


def tile_bounds(z: int, x: int, y: int) -> tuple[float, float, float, float]:
    size = 180.0 / (1 << z)
    west = -180.0 + x * size
    south = -90.0 + y * size
    return west, south, west + size, south + size


def sample_tile(bounds) -> np.ndarray:
    """回傳 GRID×GRID 高程，第 0 列為北緣。"""
    west, south, east, north = bounds
    lon = np.linspace(west, east, GRID)
    lat = np.linspace(north, south, GRID)
    LON, LAT = np.meshgrid(lon, lat)
    out = np.zeros(LON.shape, dtype=np.float64)
    spacing_m = (east - west) / (GRID - 1) * 111320 * math.cos(math.radians((north + south) / 2))
    for src in SOURCES:
        sw, ss, se, sn = src.bbox_ll
        if east < sw or west > se or north < ss or south > sn:
            continue
        x0, dx, y0, dy = src.transform
        # 依取樣間距挑選金字塔層級，避免遠景鋸齒
        k = max(0, min(len(src.data) - 1, int(math.floor(math.log2(max(spacing_m / abs(dx), 1.0))))))
        arr = src.data[k]
        f = 1 << k
        X, Y = src.to_src.transform(LON, LAT)
        col = ((X - x0) / dx - (f - 1) / 2) / f
        row = ((Y - y0) / dy - (f - 1) / 2) / f
        inside = (col >= 0) & (row >= 0) & (col <= arr.shape[1] - 1) & (row <= arr.shape[0] - 1)
        if not inside.any():
            continue
        vals = map_coordinates(arr, [row[inside], col[inside]], order=1, mode='nearest')
        cur = out[inside]
        out[inside] = np.where(cur != 0, cur, vals)  # 先列的來源優先
    return out


def sample_tile_point(lon: float, lat: float) -> float:
    """以原始解析度（不經金字塔）雙線性取樣單點高程，供檢查用。"""
    val = 0.0
    for src in SOURCES:
        x0, dx, y0, dy = src.transform
        X, Y = src.to_src.transform(lon, lat)
        col, row = (X - x0) / dx, (Y - y0) / dy
        arr = src.data[0]
        if 0 <= col <= arr.shape[1] - 1 and 0 <= row <= arr.shape[0] - 1:
            v = float(map_coordinates(arr, [[row], [col]], order=1)[0])
            if val == 0 and v != 0:
                val = v
    return val


def build_tile(args):
    z, x, y, out_dir, base_error, max_level = args
    bounds = tile_bounds(z, x, y)
    hm = sample_tile(bounds)
    max_error = min(base_error * (1 << (max_level - z)), 1000.0)
    if np.ptp(hm) < 1e-3:
        # 平坦（海面）：兩個三角形
        gx = np.array([0, GRID - 1, 0, GRID - 1]); gy = np.array([0, 0, GRID - 1, GRID - 1])
        h = np.full(4, hm[0, 0]); tris = np.array([[2, 1, 0], [2, 3, 1]])
    else:
        tin = Delatin(hm.astype(np.float32), height=GRID, width=GRID, max_error=max_error)
        verts = tin.vertices.astype(np.int64)
        # Delatin 的 y 以陣列最後一列（南緣）為 0；這裡的 gy 以北緣為 0
        gx, gy = verts[:, 0], (GRID - 1) - verts[:, 1]
        h = hm[gy, gx]  # 使用原始 float64 高程，不用 Delatin 內部的 float32
        tris = tin.triangles
    data = encode(gx, gy, h, tris, GRID, bounds)
    path = os.path.join(out_dir, str(z), str(x))
    os.makedirs(path, exist_ok=True)
    with open(os.path.join(path, f'{y}.terrain'), 'wb') as fh:
        fh.write(data)
    return len(data), len(gx)


def tile_range(z: int, bbox) -> tuple[int, int, int, int]:
    size = 180.0 / (1 << z)
    w, s, e, n = bbox
    x0 = int(math.floor((w + 180) / size)); x1 = int(math.floor((e + 180) / size))
    y0 = int(math.floor((s + 90) / size)); y1 = int(math.floor((n + 90) / size))
    return x0, y0, x1, y1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--src', action='append', required=True, help='DEM 路徑[:EPSG]，可重複；先列者優先')
    ap.add_argument('--out', default='public/terrain')
    ap.add_argument('--max-level', type=int, default=14)
    ap.add_argument('--error', type=float, default=1.0, help='最細層 TIN 最大高程誤差（公尺），每往上一層加倍')
    ap.add_argument('--workers', type=int, default=os.cpu_count())
    ap.add_argument('--attribution', default='內政部 20 公尺網格數值地形模型（TWVD2001 正高）')
    args = ap.parse_args()
    for spec in args.src:
        SOURCES.append(open_source(spec))
    bbox = (min(s.bbox_ll[0] for s in SOURCES), min(s.bbox_ll[1] for s in SOURCES),
            max(s.bbox_ll[2] for s in SOURCES), max(s.bbox_ll[3] for s in SOURCES))
    os.makedirs(args.out, exist_ok=True)
    jobs, available, seen = [], [], set()
    for z in range(args.max_level + 1):
        # 每個 DEM 各自列一個範圍，避免產製中間大片海面（例如臺灣海峽）
        rng = [(0, 0, 1, 0)] if z == 0 else sorted({tile_range(z, src.bbox_ll) for src in SOURCES})
        available.append([{'startX': a_, 'startY': b_, 'endX': c_, 'endY': d_} for a_, b_, c_, d_ in rng])
        for a_, b_, c_, d_ in rng:
            for x in range(a_, c_ + 1):
                for y in range(b_, d_ + 1):
                    if (z, x, y) not in seen:
                        seen.add((z, x, y))
                        jobs.append((z, x, y, args.out, args.error, args.max_level))
    print(f'範圍 {bbox}，共 {len(jobs)} 塊瓦片（第 0～{args.max_level} 層）', flush=True)
    t0 = time.time()
    total = verts = 0
    ctx = mp.get_context('fork')
    with ctx.Pool(args.workers) as pool:
        for i, (nbytes, nv) in enumerate(pool.imap_unordered(build_tile, jobs, chunksize=16), 1):
            total += nbytes; verts += nv
            if i % 2000 == 0 or i == len(jobs):
                print(f'  {i}/{len(jobs)}  {total / 1e6:.0f} MB  {time.time() - t0:.0f} s', flush=True)
    layer = {
        'tilejson': '2.1.0', 'name': 'Taiwan DTM', 'description': args.attribution,
        'version': time.strftime('%Y%m%d%H%M'), 'format': 'quantized-mesh-1.0', 'scheme': 'tms',
        'tiles': ['{z}/{x}/{y}.terrain?v={version}'], 'projection': 'EPSG:4326',
        'bounds': [-180, -90, 180, 90], 'minzoom': 0, 'maxzoom': args.max_level,
        'available': available, 'attribution': args.attribution,
        'extras': {'datum': 'TWVD2001 orthometric heights stored as ellipsoidal heights', 'dataBounds': bbox},
    }
    with open(os.path.join(args.out, 'layer.json'), 'w', encoding='utf-8') as fh:
        json.dump(layer, fh, ensure_ascii=False, indent=1)
    print(f'完成：{len(jobs)} 塊，{total / 1e6:.1f} MB，平均 {verts / len(jobs):.0f} 頂點，{time.time() - t0:.0f} s')


if __name__ == '__main__':
    main()

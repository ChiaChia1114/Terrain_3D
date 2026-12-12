#!/usr/bin/env python3
"""檢查自建地形瓦片：解碼後的高程是否等於 DEM，以及相鄰瓦片邊緣是否一致。

用法：python tools/terrain/check_terrain.py --terrain public/terrain --src DEM.tif:EPSG:3826 [--points 2000]
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(__file__))
import build_terrain as bt  # noqa: E402
from qmesh import decode  # noqa: E402


def load(terrain, z, x, y):
    path = os.path.join(terrain, str(z), str(x), f'{y}.terrain')
    with open(path, 'rb') as fh:
        return decode(fh.read())


def tile_of(lon, lat, z):
    size = 180.0 / (1 << z)
    return int((lon + 180) // size), int((lat + 90) // size)


def interp(tile, bounds, lon, lat):
    w, s, e, n = bounds
    u = (lon - w) / (e - w) * 32767
    v = (lat - s) / (n - s) * 32767
    U, V, H = tile['u'].astype(float), tile['v'].astype(float), tile['heights']
    for a, b, c in tile['triangles']:
        x1, y1, x2, y2, x3, y3 = U[a], V[a], U[b], V[b], U[c], V[c]
        det = (y2 - y3) * (x1 - x3) + (x3 - x2) * (y1 - y3)
        if det == 0:
            continue
        l1 = ((y2 - y3) * (u - x3) + (x3 - x2) * (v - y3)) / det
        l2 = ((y3 - y1) * (u - x3) + (x1 - x3) * (v - y3)) / det
        l3 = 1 - l1 - l2
        if min(l1, l2, l3) >= -1e-9:
            return l1 * H[a] + l2 * H[b] + l3 * H[c]
    return float('nan')


def edge_profile(tile, side):
    """回傳指定邊上頂點的 (位置 0..32767, 高程)，依位置排序。"""
    w, s, e, n = tile['edges']
    idx = {'west': w, 'south': s, 'east': e, 'north': n}[side]
    pos = tile['v'][idx] if side in ('west', 'east') else tile['u'][idx]
    order = np.argsort(pos)
    return pos[order], tile['heights'][idx][order]


def interior(lon, lat, radius_px=2):
    """該點周圍 ±radius_px 像元都有資料（非 0）才算內部點。"""
    for src in bt.SOURCES:
        x0, dx, y0, dy = src.transform
        X, Y = src.to_src.transform(lon, lat)
        col, row = (X - x0) / dx, (Y - y0) / dy
        arr = src.data[0]
        c0, r0 = int(col) - radius_px, int(row) - radius_px
        if c0 < 0 or r0 < 0 or c0 + 2 * radius_px + 1 >= arr.shape[1] or r0 + 2 * radius_px + 1 >= arr.shape[0]:
            continue
        if np.all(arr[r0:r0 + 2 * radius_px + 2, c0:c0 + 2 * radius_px + 2] != 0):
            return True
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--terrain', default='public/terrain')
    ap.add_argument('--src', action='append', required=True)
    ap.add_argument('--points', type=int, default=1000)
    ap.add_argument('--level', type=int)
    args = ap.parse_args()
    for spec in args.src:
        bt.SOURCES.append(bt.open_source(spec, None))
    layer = json.load(open(os.path.join(args.terrain, 'layer.json')))
    z = args.level if args.level is not None else layer['maxzoom']
    w, s, e, n = layer['extras']['dataBounds']
    rng = np.random.default_rng(1)
    lons = rng.uniform(w, e, args.points)
    lats = rng.uniform(s, n, args.points)

    # 1) 解碼高程 vs DEM
    errs = []
    cache = {}
    for lon, lat in zip(lons, lats):
        if not interior(lon, lat):
            continue  # 資料邊界（海岸、圖幅外緣）附近的高程本來就陡變，另行目視檢查
        x, y = tile_of(lon, lat, z)
        if (x, y) not in cache:
            if not os.path.exists(os.path.join(args.terrain, str(z), str(x), f'{y}.terrain')):
                continue  # 不在 available 範圍（由 Cesium 以上層瓦片補）
            cache[(x, y)] = load(args.terrain, z, x, y)
        t = cache[(x, y)]
        h = interp(t, bt.tile_bounds(z, x, y), lon, lat)
        ref = bt.sample_tile_point(lon, lat)
        errs.append(h - ref)
    errs = np.array(errs)
    ok = np.isfinite(errs)
    a = np.abs(errs[ok])
    print(f'第 {z} 層 {ok.sum()} 點：解碼高程 − DEM  平均 {errs[ok].mean():+.3f} m，'
          f'|誤差| 中位數 {np.median(a):.3f} m，95% {np.percentile(a, 95):.3f} m，最大 {a.max():.3f} m')

    # 2) 相鄰瓦片共用邊：兩側在同一位置的高程（線性內插）是否一致
    worst = 0.0
    pairs = 0
    for (x, y), t in list(cache.items()):
        if np.any(bt.sample_tile(bt.tile_bounds(z, x, y)) == 0):
            continue
        for dx, dy, side, other in ((1, 0, 'east', 'west'), (0, 1, 'north', 'south')):
            key = (x + dx, y + dy)
            path = os.path.join(args.terrain, str(z), str(key[0]), f'{key[1]}.terrain')
            if not os.path.exists(path):
                continue
            if np.any(bt.sample_tile(bt.tile_bounds(z, *key)) == 0):
                continue
            o = cache.get(key) or load(args.terrain, z, *key)
            p1, h1 = edge_profile(t, side)
            p2, h2 = edge_profile(o, other)
            if len(p1) < 2 or len(p2) < 2:
                print('邊緣頂點不足', (x, y), side); continue
            grid = np.linspace(0, 32767, 257)
            d = np.abs(np.interp(grid, p1, h1) - np.interp(grid, p2, h2))
            worst = max(worst, float(d.max())); pairs += 1
            for tt, nm in ((t, side), (o, other)):
                pp, _ = edge_profile(tt, nm)
                if pp.min() != 0 or pp.max() != 32767:
                    print('邊緣缺少角點', nm)
    print(f'相鄰瓦片共用邊 {pairs} 組：兩側高程最大差 {worst:.3f} m（由 Cesium 裙邊遮蔽）')


if __name__ == '__main__':
    main()

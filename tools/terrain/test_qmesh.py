#!/usr/bin/env python3
"""quantized-mesh 編碼器自我測試：python tools/terrain/test_qmesh.py"""
import os
import sys

import numpy as np
from pydelatin import Delatin

sys.path.insert(0, os.path.dirname(__file__))
from qmesh import decode, encode  # noqa: E402

GRID = 129


def check(seed, flat=False):
    rng = np.random.default_rng(seed)
    if flat:
        hm = np.full((GRID, GRID), 12.5)
    else:
        y, x = np.mgrid[0:GRID, 0:GRID] / (GRID - 1)
        hm = 500 + 300 * np.sin(6 * x + rng.uniform(0, 3)) * np.cos(4 * y) + rng.normal(0, 2, (GRID, GRID))
    tin = Delatin(hm.astype(np.float32), height=GRID, width=GRID, max_error=0.5)
    v = tin.vertices.astype(np.int64)
    gx, gy = v[:, 0], (GRID - 1) - v[:, 1]
    bounds = (120.9375, 23.9502, 120.9595, 23.9722)
    t = decode(encode(gx, gy, hm[gy, gx], tin.triangles, GRID, bounds))
    assert t['tail'] == 0, '解碼後有多餘位元組'
    cx = np.rint(t['u'] / 32767 * (GRID - 1)).astype(int)
    cy = (GRID - 1) - np.rint(t['v'] / 32767 * (GRID - 1)).astype(int)
    err = np.abs(t['heights'] - hm[cy, cx]).max()
    assert err < (t['hmax'] - t['hmin']) / 32767 + 1e-3, f'頂點高程誤差 {err}'
    tri = t['triangles']
    assert tri.min() >= 0 and tri.max() < len(t['u']), '索引超出範圍'
    u, vv = t['u'][tri].astype(float), t['v'][tri].astype(float)
    area = (u[:, 1] - u[:, 0]) * (vv[:, 2] - vv[:, 0]) - (u[:, 2] - u[:, 0]) * (vv[:, 1] - vv[:, 0])
    assert (area > 0).all(), '有三角形不是逆時針或退化'
    for name, idx, coord in zip(('西', '南', '東', '北'), t['edges'], (t['v'], t['u'], t['v'], t['u'])):
        pos = np.sort(coord[idx])
        assert pos[0] == 0 and pos[-1] == 32767, f'{name}緣缺少角點'
    return len(t['u']), err


if __name__ == '__main__':
    for seed in range(5):
        n, err = check(seed)
        print(f'隨機地形 #{seed}: {n} 頂點，最大量化誤差 {err:.4f} m')
    n, err = check(0, flat=True)
    print(f'平坦地形: {n} 頂點')
    print('全部通過')

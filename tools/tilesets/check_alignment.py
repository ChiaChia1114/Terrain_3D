#!/usr/bin/env python3
"""驗收：3D 建物模型、實景網格與自建地形（DEM）的高度是否吻合。

建物：每棟取最底一圈頂點（底部高程 + 0.3 m 內），逐點與 DEM 比較：
  懸空量 = max(頂點高程 − DEM)：> 0 表示該棟有一角浮在地面上（看得到縫）
  下沉量 = min(頂點高程 − DEM)：< 0 表示埋入地面（看不到，無害）
實景網格：取樣點周圍 25 m 內頂點高程的 5% 分位數視為地面，與 DEM 比較。

用法：
  python tools/tilesets/check_alignment.py --src DEM.tif:EPSG:3826 \\
      --buildings public/tilesets/buildings/41/tileset.json --region 120.95,23.95,120.99,23.98
  python tools/tilesets/check_alignment.py --src DEM.tif:EPSG:3826 --mesh public/tilesets/mesh/M03/tileset.json
"""
from __future__ import annotations

import argparse
import json
import math
import os
import struct
import sys
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

import numpy as np

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, '..'))
sys.path.insert(0, os.path.join(HERE, '..', 'terrain'))
import build_terrain as bt  # noqa: E402
import nlsc_tile_audit as audit  # noqa: E402

Y_UP_TO_Z_UP = np.array([[1, 0, 0], [0, 0, -1], [0, 1, 0]], float)


def read_json(path_or_url):
    if path_or_url.startswith('http'):
        return json.loads(audit.fetch(path_or_url))
    with open(path_or_url) as fh:
        return json.load(fh)


def leaf_contents(tileset_path, region, limit):
    """走訪 tileset（含外部子 tileset），回傳與 region 相交的最細層模型網址。"""
    w, s, e, n = region
    out = []

    def hits(tile):
        bv = tile['boundingVolume']
        if 'sphere' not in bv:
            return True
        x, y, z, r = bv['sphere']
        lon, lat, _ = audit.ecef2llh(x, y, z)
        dlon = r / (111320 * math.cos(math.radians(lat))); dlat = r / 110574
        return lon + dlon >= w and lon - dlon <= e and lat + dlat >= s and lat - dlat <= n

    def walk(tile, base):
        if len(out) >= limit or not hits(tile):
            return
        uris = [c['uri'] for c in (tile.get('contents') or ([tile['content']] if 'content' in tile else []))]
        kids = tile.get('children', [])
        for u in uris:
            full = u if u.startswith('http') else urllib.parse.urljoin(base, u)
            if full.endswith('.json'):
                sub_path = full if full.startswith('http') else os.path.normpath(os.path.join(os.path.dirname(base), u))
                sub = read_json(sub_path)
                walk(sub['root'], sub_path)
                return
        if not kids:
            out.extend(u if u.startswith('http') else urllib.parse.urljoin(base, u) for u in uris)
        for ch in kids:
            walk(ch, base)

    ts = read_json(tileset_path)
    walk(ts['root'], tileset_path)
    return out[:limit]


def glb_vertices(data):
    """回傳 (ECEF 頂點, 特徵 ID 或 None)。"""
    rtc = None
    if data[:4] == b'b3dm':
        _, _, _, ftj, ftb, btj, btb = struct.unpack_from('<4s6I', data, 0)
        ft = json.loads(data[28:28 + ftj]) if ftj else {}
        rtc = ft.get('RTC_CENTER')
        data = data[28 + ftj + ftb + btj + btb:]
    length = struct.unpack_from('<I', data, 8)[0]
    off, g, buf = 12, None, b''
    while off < length:
        clen, ctype = struct.unpack_from('<I4s', data, off)
        chunk = data[off + 8:off + 8 + clen]
        if ctype == b'JSON':
            g = json.loads(chunk)
        elif ctype[:3] == b'BIN':
            buf = chunk
        off += 8 + clen
    rtc = rtc or g.get('extensions', {}).get('CESIUM_RTC', {}).get('center') or [0, 0, 0]

    def accessor(i):
        acc = g['accessors'][i]
        bv = g['bufferViews'][acc['bufferView']]
        comps = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3, 'VEC4': 4}[acc['type']]
        dtype = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}[acc['componentType']]
        itemsize = np.dtype(dtype).itemsize * comps
        stride = bv.get('byteStride', itemsize)
        start = bv.get('byteOffset', 0) + acc.get('byteOffset', 0)
        arr = np.ndarray((acc['count'], comps), dtype, buf, start, (stride, np.dtype(dtype).itemsize))
        return arr.astype(np.float64)

    def node_matrices():
        mats = {}

        def m_of(n):
            if 'matrix' in n:
                return np.array(n['matrix'], float).reshape(4, 4).T
            m = np.eye(4)
            if 'translation' in n:
                m[:3, 3] = n['translation']
            if 'scale' in n:
                m[:3, :3] = m[:3, :3] @ np.diag(n['scale'])
            return m

        def walk(i, parent):
            node = g['nodes'][i]
            m = parent @ m_of(node)
            if 'mesh' in node:
                mats.setdefault(node['mesh'], []).append(m)
            for c in node.get('children', []):
                walk(c, m)
        for scene in g.get('scenes', [{'nodes': list(range(len(g['nodes'])))}]):
            for i in scene['nodes']:
                walk(i, np.eye(4))
        return mats

    pts, fids = [], []
    for mi, mats in node_matrices().items():
        for prim in g['meshes'][mi]['primitives']:
            p = accessor(prim['attributes']['POSITION'])
            fid_key = next((k for k in prim['attributes'] if k.startswith('_FEATURE_ID') or k == '_BATCHID'), None)
            fid = accessor(prim['attributes'][fid_key])[:, 0] if fid_key else None
            for m in mats:
                q = (p @ m[:3, :3].T + m[:3, 3]) @ Y_UP_TO_Z_UP.T + np.array(rtc)
                pts.append(q)
                fids.append(fid if fid is not None else np.full(len(q), -1.0))
    return np.vstack(pts), np.concatenate(fids)


def dem_at(lon, lat):
    return np.array([bt.sample_tile_point(a, b) for a, b in zip(lon, lat)])


def check_buildings(tileset, region, limit):
    urls = leaf_contents(tileset, region, limit)
    print(f'建物：區域 {region} 抽查 {len(urls)} 個最細層瓦片')
    gaps, sinks, skipped = [], [], []

    def one(url):
        try:
            data = audit.fetch(url)
        except OSError as err:  # 連不上（例如國土測繪中心維護）就略過，最後回報略過數
            skipped.append(url)
            return []
        pts, fid = glb_vertices(data)
        lon, lat, h = audit.ecef2llh(pts[:, 0], pts[:, 1], pts[:, 2])
        res = []
        w, s, e, n = region
        for f in np.unique(fid):
            sel = fid == f
            if not sel.any():
                continue
            lo, la, hh = lon[sel], lat[sel], h[sel]
            if not (w <= lo.mean() <= e and s <= la.mean() <= n):
                continue
            bottom = hh <= hh.min() + 0.3
            d = hh[bottom] - dem_at(lo[bottom], la[bottom])
            res.append((float(d.max()), float(d.min())))
        return res

    with ThreadPoolExecutor(8) as ex:
        for r in ex.map(one, urls):
            for g_, s_ in r:
                gaps.append(g_); sinks.append(s_)
    if skipped:
        print(f'  略過 {len(skipped)} 個無法下載的瓦片')
    gaps, sinks = np.array(gaps), np.array(sinks)
    if not len(gaps):
        print('  區域內沒有建物'); return None
    stats = {
        'buildings': int(len(gaps)),
        'gap_p50': round(float(np.median(gaps)), 2), 'gap_p95': round(float(np.percentile(gaps, 95)), 2),
        'gap_max': round(float(gaps.max()), 2),
        'floating_over_0_5m': round(float(np.mean(gaps > 0.5)), 4), 'floating_over_1m': round(float(np.mean(gaps > 1.0)), 4),
        'sink_p05': round(float(np.percentile(sinks, 5)), 2),
    }
    print(f'  {stats["buildings"]} 棟：懸空量中位數 {stats["gap_p50"]:+.2f} m，95% {stats["gap_p95"]:+.2f} m，最大 {stats["gap_max"]:+.2f} m；'
          f'懸空 > 0.5 m 占 {stats["floating_over_0_5m"]:.1%}、> 1 m 占 {stats["floating_over_1m"]:.1%}；下沉 5% 分位 {stats["sink_p05"]:+.2f} m')
    return stats


def check_mesh(tileset, points):
    print(f'實景網格：{len(points)} 個取樣點')
    rows = []
    for lon0, lat0 in points:
        urls = leaf_contents(tileset, (lon0 - 0.0003, lat0 - 0.0003, lon0 + 0.0003, lat0 + 0.0003), 4)
        hs = []
        for u in urls:
            try:
                pts, _ = glb_vertices(audit.fetch(u))
            except OSError:
                continue
            lon, lat, h = audit.ecef2llh(pts[:, 0], pts[:, 1], pts[:, 2])
            near = np.hypot(*audit.metres(lon, lat, lon0, lat0)) <= 25
            hs.append(h[near])
        hs = np.concatenate(hs) if hs else np.array([])
        if len(hs) < 20:
            continue
        ground = float(np.percentile(hs, 5))
        rows.append(ground - bt.sample_tile_point(lon0, lat0))
        print(f'  {lon0:.4f}, {lat0:.4f}: 網格地面 − DEM = {rows[-1]:+.2f} m')
    rows = np.array(rows)
    if len(rows):
        print(f'  中位數 {np.median(rows):+.2f} m，|差| 最大 {np.abs(rows).max():.2f} m')
    return rows.tolist()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--src', action='append', required=True)
    ap.add_argument('--buildings')
    ap.add_argument('--region', help='west,south,east,north')
    ap.add_argument('--limit', type=int, default=40)
    ap.add_argument('--mesh')
    ap.add_argument('--json', help='把結果寫成 JSON')
    args = ap.parse_args()
    for spec in args.src:
        bt.SOURCES.append(bt.open_source(spec, None))
    result = {}
    if args.buildings:
        result['buildings'] = check_buildings(args.buildings, tuple(map(float, args.region.split(','))), args.limit)
    if args.mesh:
        pts = [(120.9673, 23.9663), (120.9600, 23.9700), (120.9720, 23.9620), (120.9650, 23.9590), (120.9760, 23.9700)]
        result['mesh'] = check_mesh(args.mesh, pts)
    if args.json:
        with open(args.json, 'w') as fh:
            json.dump(result, fh, indent=1)


if __name__ == '__main__':
    main()

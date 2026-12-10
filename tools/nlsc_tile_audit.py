#!/usr/bin/env python3
"""國土測繪中心（NLSC）3D Tiles 稽核工具。

直接解析 tileset.json 與 b3dm/glb 瓦片（不經瀏覽器），檢查：
  services   列出 3D Tiles 服務清單的圖層
  mesh       實景網格各層級瓦片數，以及伺服器實際提供到哪一層
  terrain    Terrain20M 瓦片「最東欄高程為 0」缺陷的比例
  heights    同一點上實景網格、20 m 地形、3D 建物的地面高程（檢查垂直對位）
  footprint  由實景網格 L17 瓦片頂點計算覆蓋範圍，輸出前端裁切用多邊形

需要：Python 3.10+、numpy、shapely（footprint 才需要）。
用法：python3 tools/nlsc_tile_audit.py heights
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import os
import struct
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import numpy as np

BASE = 'https://3dtiles.nlsc.gov.tw'
MESH = f'{BASE}/MESH/tiles3d/M03/tileset.json'
TERRAIN = f'{BASE}/Terrain20M/tiles3d/' + urllib.parse.quote('正射影像') + '/0/0/0/tileset.json'
BUILDING = f'{BASE}/building/tiles3d/41/tileset.json'  # 南投縣分棟版
PULI = (120.9673, 23.9663)
CACHE = os.environ.get('NLSC_CACHE', os.path.join(os.path.dirname(__file__), '.cache'))

# --- WGS84 -----------------------------------------------------------------
A = 6378137.0
F = 1 / 298.257223563
E2 = F * (2 - F)
B = A * (1 - F)
EP2 = (A * A - B * B) / (B * B)


def ecef2llh(x, y, z):
    p = np.hypot(x, y)
    th = np.arctan2(z * A, p * B)
    lon = np.arctan2(y, x)
    lat = np.arctan2(z + EP2 * B * np.sin(th) ** 3, p - E2 * A * np.cos(th) ** 3)
    n = A / np.sqrt(1 - E2 * np.sin(lat) ** 2)
    return np.degrees(lon), np.degrees(lat), p / np.cos(lat) - n


def metres(lon, lat, lon0, lat0):
    return (lon - lon0) * 111320 * math.cos(math.radians(lat0)), (lat - lat0) * 110574


# --- 下載與解析 ---------------------------------------------------------------
def fetch(url: str) -> bytes:
    os.makedirs(CACHE, exist_ok=True)
    path = os.path.join(CACHE, hashlib.sha1(url.encode()).hexdigest())
    if not os.path.exists(path):
        req = urllib.request.Request(url, headers={'User-Agent': 'terrain3d-audit'})
        with urllib.request.urlopen(req, timeout=60) as r:
            data = r.read()
        with open(path, 'wb') as f:
            f.write(data)
    with open(path, 'rb') as f:
        data = f.read()
    return gzip.decompress(data) if data[:2] == b'\x1f\x8b' else data


def status(url: str) -> int:
    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'terrain3d-audit'})
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def load_json(url: str) -> dict:
    return json.loads(fetch(url))


Y_UP_TO_Z_UP = np.array([[1, 0, 0], [0, 0, -1], [0, 1, 0]], float)


def tile_positions(data: bytes) -> np.ndarray:
    """回傳瓦片所有頂點的 ECEF 座標（含 RTC_CENTER 與 Y-up→Z-up）。"""
    rtc = None
    if data[:4] == b'b3dm':
        _, _, _, ftj, ftb, btj, btb = struct.unpack_from('<4s6I', data, 0)
        ft = json.loads(data[28:28 + ftj]) if ftj else {}
        rtc = ft.get('RTC_CENTER')
        data = data[28 + ftj + ftb + btj + btb:]
    length = struct.unpack_from('<I', data, 8)[0]
    off, gltf, binbuf = 12, None, b''
    while off < length:
        clen, ctype = struct.unpack_from('<I4s', data, off)
        chunk = data[off + 8:off + 8 + clen]
        if ctype == b'JSON':
            gltf = json.loads(chunk)
        elif ctype[:3] == b'BIN':
            binbuf = chunk
        off += 8 + clen
    rtc = rtc or gltf.get('extensions', {}).get('CESIUM_RTC', {}).get('center') or [0, 0, 0]
    out = []
    for node in gltf.get('nodes', []):
        if 'mesh' not in node:
            continue
        m = np.eye(4)
        if 'matrix' in node:
            m = np.array(node['matrix'], float).reshape(4, 4).T
        elif 'translation' in node:
            m[:3, 3] = node['translation']
        for prim in gltf['meshes'][node['mesh']]['primitives']:
            acc = gltf['accessors'][prim['attributes']['POSITION']]
            bv = gltf['bufferViews'][acc['bufferView']]
            start = bv.get('byteOffset', 0) + acc.get('byteOffset', 0)
            stride = bv.get('byteStride', 12)
            p = np.ndarray((acc['count'], 3), '<f4', binbuf, start, (stride, 4)).astype(float)
            p = (p @ m[:3, :3].T + m[:3, 3]) @ Y_UP_TO_Z_UP.T + np.array(rtc)
            out.append(p)
    return np.vstack(out)


def content_uri(tile: dict) -> str | None:
    c = tile.get('content') or (tile.get('contents') or [None])[0]
    return c.get('uri') if c else None


def descend(url: str, lon0: float, lat0: float, skip=lambda uri: False) -> str:
    """沿著水平距離最近的子瓦片往下走到最細層，回傳該瓦片內容的網址（會進入外部 tileset）。"""
    base, node = url, load_json(url)['root']
    while True:
        cands = []
        for ch in node.get('children', []):
            uri = content_uri(ch) or ''
            if skip(uri):
                continue
            x, y, z, r = ch['boundingVolume']['sphere']
            lon, lat, _ = ecef2llh(x, y, z)
            d = math.hypot(*metres(lon, lat, lon0, lat0))
            if d <= r:
                cands.append((d, ch))
        if not cands:
            return urllib.parse.urljoin(base, content_uri(node))
        ch = min(cands, key=lambda c: c[0])[1]
        uri = content_uri(ch)
        if uri and uri.endswith('.json'):
            base = urllib.parse.urljoin(base, uri)
            node = load_json(base)['root']
        else:
            node = ch


def walk(tile: dict):
    yield tile
    for ch in tile.get('children', []):
        yield from walk(ch)


# --- 子指令 -------------------------------------------------------------------
def cmd_services(_):
    data = load_json(f'{BASE}/tiles3d/Service')
    for group, layers in data['LAYERS'].items():
        print(f'== {group} ({len(layers)})')
        for layer in layers:
            print(f"   {layer['Name']}  {layer['Url']}")


def cmd_mesh(_):
    ts = load_json(MESH)
    levels: dict[str, list[str]] = {}
    for t in walk(ts['root']):
        uri = content_uri(t)
        if uri:
            levels.setdefault(uri.rsplit('/', 1)[-1].split('_')[0], []).append(uri)
    base = MESH.rsplit('/', 1)[0] + '/'
    for lvl, uris in sorted(levels.items()):
        codes = [status(base + u) for u in uris[:3]]
        print(f'{lvl:>4}: {len(uris):5d} 個瓦片，抽查 HTTP {codes}')


def cmd_terrain(args):
    """以埔里為中心抽查一個方格內的地形瓦片，統計最東欄高程為 0 的比例。"""
    lon0, lat0 = PULI
    defect, total = 0, 0
    step = args.span / (args.grid - 1)
    pts = [(lon0 - args.span / 2 + i * step, lat0 - args.span / 2 + j * step)
           for i in range(args.grid) for j in range(args.grid)]
    seen = set()
    for lon, lat in pts:
        url = descend_to_level(TERRAIN, lon, lat, args.level)
        if url in seen:
            continue
        seen.add(url)
        p = tile_positions(fetch(url))
        lo, la, h = ecef2llh(p[:, 0], p[:, 1], p[:, 2])
        surf = h > -200
        zero = surf & (np.abs(h) < 0.5)
        total += 1
        if zero.any():
            defect += 1
            east = lo[zero].min() >= np.round(lo[surf], 7).max() - 1e-6
            print(f'  缺陷 {url.split("tiles3d/")[1]}  零高程頂點 {int(zero.sum())}（{"最東欄" if east else "其他位置"}）')
    print(f'第 {args.level} 層：抽查 {total} 塊瓦片，其中 {defect} 塊有零高程頂點（{defect / max(total, 1):.0%}）')


def descend_to_level(url: str, lon0: float, lat0: float, level: int) -> str:
    base, node, depth = url, load_json(url)['root'], 0
    while depth < level:
        best = None
        for ch in node.get('children', []):
            x, y, z, r = ch['boundingVolume']['sphere']
            lon, lat, _ = ecef2llh(x, y, z)
            d = math.hypot(*metres(lon, lat, lon0, lat0))
            if d <= r and (best is None or d < best[0]):
                best = (d, ch)
        if best is None:
            break
        base = urllib.parse.urljoin(base, content_uri(best[1]))
        node, depth = load_json(base)['root'], depth + 1
    return urllib.parse.urljoin(base, content_uri(node))


def cmd_heights(args):
    points = [(120.9673, 23.9663), (120.9600, 23.9700), (120.9720, 23.9620), (120.9650, 23.9590), (120.9760, 23.9700)]
    served = lambda uri: '/L21_' in uri or '/L22_' in uri  # noqa: E731 伺服器未提供的層級
    print('經度, 緯度 | 實景網格地面(p5) | 20 m 地形 | 建物底部(p5) | 網格−地形')
    for lon0, lat0 in points:
        row = []
        for url, radius, pick, skip in (
            (MESH, 25, lambda h: np.percentile(h, 5), served),
            (TERRAIN, 30, np.median, lambda u: False),
            (BUILDING, 25, lambda h: np.percentile(h, 5), lambda u: False),
        ):
            p = tile_positions(fetch(descend(url, lon0, lat0, skip)))
            lon, lat, h = ecef2llh(p[:, 0], p[:, 1], p[:, 2])
            near = (np.hypot(*metres(lon, lat, lon0, lat0)) <= radius) & (h > -200)
            row.append(float(pick(h[near])) if near.any() else float('nan'))
        print(f'{lon0:.4f}, {lat0:.4f} | {row[0]:8.2f} | {row[1]:8.2f} | {row[2]:8.2f} | {row[0] - row[1]:+.2f} m')


def cmd_footprint(args):
    from shapely.geometry import Polygon, box
    from shapely.ops import unary_union

    ts = load_json(MESH)
    base = MESH.rsplit('/', 1)[0] + '/'
    uris = [u for t in walk(ts['root']) if (u := content_uri(t)) and '/L17_' in u]
    lon0, lat0 = PULI
    mx, my = 111320 * math.cos(math.radians(lat0)), 110574
    cell = 8.0

    def cells(uri):
        p = tile_positions(fetch(base + uri))
        lon, lat, _ = ecef2llh(p[:, 0], p[:, 1], p[:, 2])
        ix = np.floor((lon - lon0) * mx / cell).astype(int)
        iy = np.floor((lat - lat0) * my / cell).astype(int)
        return set(zip(ix.tolist(), iy.tolist()))

    with ThreadPoolExecutor(8) as ex:
        occupied = set().union(*ex.map(cells, uris))
    geom = unary_union([box(x * cell, y * cell, (x + 1) * cell, (y + 1) * cell) for x, y in occupied])
    geom = geom.buffer(12).buffer(-12)
    main = max(getattr(geom, 'geoms', [geom]), key=lambda g: g.area)
    outer = Polygon(main.exterior)
    inner = outer.buffer(-args.inset, join_style=2)
    inner = max(getattr(inner, 'geoms', [inner]), key=lambda g: g.area)

    def to_ll(poly, tol):
        coords = list(poly.simplify(tol).exterior.coords)[:-1]
        return [[round(lon0 + x / mx, 6), round(lat0 + y / my, 6)] for x, y in coords]

    out = {'exact': to_ll(outer, 4), 'clip': to_ll(inner, 6)}
    print(f'L17 瓦片 {len(uris)} 塊，覆蓋 {outer.area / 1e6:.2f} km²，裁切多邊形 {len(out["clip"])} 點')
    if args.out:
        with open(args.out, 'w') as f:
            json.dump(out, f)
        print('已寫入', args.out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('services')
    sub.add_parser('mesh')
    t = sub.add_parser('terrain')
    t.add_argument('--level', type=int, default=16)
    t.add_argument('--grid', type=int, default=6, help='每邊抽樣點數')
    t.add_argument('--span', type=float, default=0.05, help='抽樣方格邊長（度）')
    sub.add_parser('heights')
    f = sub.add_parser('footprint')
    f.add_argument('--inset', type=float, default=20, help='裁切多邊形往內縮的距離（公尺）')
    f.add_argument('--out', default='src/data/puli-mesh-footprint.json')
    args = ap.parse_args()
    globals()[f'cmd_{args.cmd}'](args)


if __name__ == '__main__':
    main()

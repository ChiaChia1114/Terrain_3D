#!/usr/bin/env python3
"""產製檢視器（與 Cesium for Unreal）使用的 3D Tiles 索引。

1. 實景網格：下載國土測繪中心 tileset.json，剪除伺服器未提供的層級、放大幾何誤差、改成絕對網址。
2. 建物模型：每個縣市選用「分棟版」（沒有則用一般版），把巨大的 tileset.json
   （例如南投縣解壓後 30 MB、18.8 萬節點）切成「主索引＋外部子 tileset」，Cesium 只在鏡頭靠近時才載入深層節點，
   避免進入縣市時一次建立十幾萬個節點造成卡頓。模型檔（glb）仍向國土測繪中心串流。

輸出：public/tilesets/...（產生檔，不進版控）與 src/data/tilesets.json（索引，進版控）。
用法：python tools/tilesets/prepare_tilesets.py [--only buildings|mesh] [--counties 41,30]
"""
from __future__ import annotations

import argparse
import copy
import gzip
import json
import math
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

BASE = 'https://3dtiles.nlsc.gov.tw'
SERVICE = f'{BASE}/tiles3d/Service'
OUT = 'public/tilesets'
INDEX = 'src/data/tilesets.json'
SPLIT_DEPTH = 5          # 主索引保留到第幾層
MIN_SUBTREE = 32         # 子樹太小就不切
UA = {'User-Agent': 'terrain3d-prepare'}

# 實景網格的修正設定（實測結果，見 README「實測發現」）
MESH_FIXES = {
    # known_missing：2026-12 實測伺服器回 406 的層級，連不上伺服器抽查時使用
    'M03': {'name': '埔里都市計畫', 'geometric_error_scale': 16, 'footprint': 'puli-mesh-footprint.json',
            'known_missing': [21, 22]},
}

A = 6378137.0
F = 1 / 298.257223563
E2 = F * (2 - F)


def ecef_to_lonlat(x, y, z):
    lon = math.atan2(y, x)
    p = math.hypot(x, y)
    lat = math.atan2(z, p * (1 - E2))
    for _ in range(5):
        n = A / math.sqrt(1 - E2 * math.sin(lat) ** 2)
        lat = math.atan2(z + E2 * n * math.sin(lat), p)
    return math.degrees(lon), math.degrees(lat)


def get(url, local_cache=None):
    if local_cache and os.path.exists(local_cache):
        raw = open(local_cache, 'rb').read()
    else:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=120) as r:
            raw = r.read()
    return gzip.decompress(raw) if raw[:2] == b'\x1f\x8b' else raw


def status(url):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def contents_of(tile):
    if 'contents' in tile:
        return tile['contents']
    return [tile['content']] if 'content' in tile else []


def absolutize(tile, base):
    for c in contents_of(tile):
        c['uri'] = urllib.parse.urljoin(base, c['uri'])
    for ch in tile.get('children', []):
        absolutize(ch, base)


def count(tile):
    return 1 + sum(count(c) for c in tile.get('children', []))


def level_of(uri):
    m = re.search(r'(?:^|/)L(\d+)_', uri)
    return int(m.group(1)) if m else None


# ---------------------------------------------------------------------------
def prepare_mesh(entry, cache_dir):
    url = entry['Url']
    mid = url.rstrip('/').split('/')[-2]
    if mid not in MESH_FIXES:
        print(f'  略過 {entry["Name"]}（未設定修正參數）')
        return None
    fix = MESH_FIXES[mid]
    ts = json.loads(get(url, cache_dir and os.path.join(cache_dir, f'MESH_{mid}.json')))
    base = url.rsplit('/', 1)[0] + '/'
    # 找出伺服器實際未提供的層級：每層抽查 3 個瓦片
    by_level = {}
    def collect(t):
        for c in contents_of(t):
            lv = level_of(c['uri'])
            if lv is not None:
                by_level.setdefault(lv, []).append(c['uri'])
        for ch in t.get('children', []):
            collect(ch)
    collect(ts['root'])
    missing = set()
    try:
        for lv, uris in sorted(by_level.items()):
            codes = [status(urllib.parse.urljoin(base, u)) for u in uris[:3]]
            if all(c != 200 for c in codes):
                missing.add(lv)
            print(f'  L{lv}: {len(uris)} 個瓦片，抽查 {codes}')
    except (urllib.error.URLError, OSError) as err:
        missing = set(fix['known_missing'])
        print(f'  無法連線抽查（{err}），改用已知缺漏層級 {sorted(missing)}')
    scale = fix['geometric_error_scale']

    def fix_tile(t):
        t['geometricError'] = t.get('geometricError', 0) * scale
        kids = []
        for ch in t.get('children', []):
            uris = [c['uri'] for c in contents_of(ch)]
            if any(level_of(u) in missing for u in uris):
                continue
            fix_tile(ch)
            if contents_of(ch) or ch.get('children'):
                kids.append(ch)
        if kids:
            t['children'] = kids
        else:
            t.pop('children', None)
    ts['geometricError'] *= scale
    fix_tile(ts['root'])
    absolutize(ts['root'], base)
    ts.setdefault('asset', {}).setdefault('extras', {})['prepared'] = {
        'source': url, 'droppedLevels': sorted(missing), 'geometricErrorScale': scale}
    out = os.path.join(OUT, 'mesh', mid)
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, 'tileset.json'), 'w') as fh:
        json.dump(ts, fh, separators=(',', ':'))
    x, y, z, r = ts['root']['boundingVolume']['sphere']
    lon, lat = ecef_to_lonlat(x, y, z)
    # 範圍多邊形另存 GeoJSON，供 Cesium for Unreal 的 Cartographic Polygon 裁切地形與建物
    fp_path = os.path.join('src', 'data', fix['footprint'])
    if os.path.exists(fp_path):
        fp = json.load(open(fp_path))
        feats = [{'type': 'Feature', 'properties': {'id': mid, 'name': fix['name'], 'kind': k},
                  'geometry': {'type': 'Polygon', 'coordinates': [fp[k] + [fp[k][0]]]}} for k in ('exact', 'clip')]
        with open(os.path.join(out, 'footprint.geojson'), 'w', encoding='utf-8') as fh:
            json.dump({'type': 'FeatureCollection', 'features': feats}, fh, ensure_ascii=False)
    print(f'  {fix["name"]}：剪除 L{sorted(missing)}，剩 {count(ts["root"])} 節點')
    return {'id': mid, 'name': fix['name'], 'url': f'tilesets/mesh/{mid}/tileset.json', 'source': url,
            'footprint': fix['footprint'], 'center': [round(lon, 5), round(lat, 5)], 'radius': round(r)}


# ---------------------------------------------------------------------------
def split_tileset(ts, out_dir):
    """把深於 SPLIT_DEPTH 的子樹搬到外部 tileset。"""
    sub_dir = os.path.join(out_dir, 'sub')
    os.makedirs(sub_dir, exist_ok=True)
    n_files = 0

    def visit(t, depth):
        nonlocal n_files
        if depth == SPLIT_DEPTH:
            kids = t.get('children', [])
            if not kids or sum(count(k) for k in kids) < MIN_SUBTREE:
                return
            n_files += 1
            name = f'{n_files}.json'
            sub = {'asset': {'version': '1.1'}, 'geometricError': t['geometricError'],
                   'root': {'boundingVolume': copy.deepcopy(t['boundingVolume']),
                            'geometricError': t['geometricError'], 'refine': 'REPLACE', 'children': kids}}
            with open(os.path.join(sub_dir, name), 'w') as fh:
                json.dump(sub, fh, separators=(',', ':'))
            # 原節點保留自己的模型，底下改接一個指向外部 tileset 的空殼子節點
            t['children'] = [{'boundingVolume': copy.deepcopy(t['boundingVolume']),
                              'geometricError': t['geometricError'],
                              'content': {'uri': f'sub/{name}'}}]
            return
        for ch in t.get('children', []):
            visit(ch, depth + 1)

    visit(ts['root'], 0)
    return n_files


def prepare_buildings(entries, only, cache_dir):
    by_county = {}
    for e in entries:
        m = re.match(r'(.+?)(分棟版)?建物模型', e['Name'])
        county = m.group(1)
        code = e['Url'].rstrip('/').split('/')[-2]
        rank = 1 if m.group(2) else 0
        if county not in by_county or rank > by_county[county][0]:
            by_county[county] = (rank, code, e['Url'])
    index = []
    for county, (rank, code, url) in sorted(by_county.items(), key=lambda kv: int(kv[1][1])):
        if only and code not in only:
            continue
        ts = json.loads(get(url, cache_dir and os.path.join(cache_dir, f'building_{code}.json')))
        base = url.rsplit('/', 1)[0] + '/'
        total = count(ts['root'])
        absolutize(ts['root'], base)
        out = os.path.join(OUT, 'buildings', code)
        n_files = split_tileset(ts, out)
        ts.setdefault('asset', {}).setdefault('extras', {})['prepared'] = {'source': url, 'splitDepth': SPLIT_DEPTH}
        with open(os.path.join(out, 'tileset.json'), 'w') as fh:
            json.dump(ts, fh, separators=(',', ':'))
        x, y, z, r = ts['root']['boundingVolume']['sphere']
        lon, lat = ecef_to_lonlat(x, y, z)
        print(f'  {county}{"（分棟版）" if rank else ""} #{code}：{total} 節點 → 主索引 {count(ts["root"])} 節點＋{n_files} 個子檔')
        index.append({'id': code, 'county': county, 'individual': bool(rank),
                      'url': f'tilesets/buildings/{code}/tileset.json', 'source': url,
                      'center': [round(lon, 5), round(lat, 5)], 'radius': round(r)})
    return index


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--only', choices=['mesh', 'buildings'])
    ap.add_argument('--counties', help='只處理這些建物 tileset 代碼，逗號分隔')
    ap.add_argument('--cache', help='離線測試：從這個資料夾讀 Service.json、MESH_<id>.json、building_<code>.json')
    args = ap.parse_args()
    service = json.loads(get(SERVICE, args.cache and os.path.join(args.cache, 'Service.json')))['LAYERS']
    index = json.load(open(INDEX)) if os.path.exists(INDEX) else {}
    if args.only != 'buildings':
        print('實景網格：')
        index['meshes'] = [m for m in (prepare_mesh(e, args.cache) for e in service.get('MESH', [])) if m]
    if args.only != 'mesh':
        print('建物模型：')
        only = set(args.counties.split(',')) if args.counties else None
        new = prepare_buildings(service['BUILDING'], only, args.cache)
        old = [b for b in index.get('buildings', []) if not any(n['id'] == b['id'] for n in new)]
        index['buildings'] = sorted(old + new, key=lambda b: int(b['id']))
    os.makedirs(os.path.dirname(INDEX), exist_ok=True)
    with open(INDEX, 'w', encoding='utf-8') as fh:
        json.dump(index, fh, ensure_ascii=False, indent=1)
    print('索引已寫入', INDEX)


if __name__ == '__main__':
    main()

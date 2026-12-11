"""quantized-mesh-1.0 編碼器（Cesium 地形瓦片格式）。

規格：https://github.com/CesiumGS/quantized-mesh

為什麼不直接用現成套件：常見的 Python 編碼器會把經緯度轉成 float32（經度 121° 附近只剩約 1.5 m 精度），
而且邊緣頂點的 u/v 可能因截斷變成 32766，Cesium 便不會把它們當成瓦片邊緣、也就不會補裙邊，造成裂縫。
這裡所有座標都用 float64 計算，u/v 直接由整數網格位置換算，邊緣頂點一定是 0 或 32767。
"""
from __future__ import annotations

import struct

import numpy as np

A = 6378137.0
B = 6356752.3142451793
E2 = 1 - (B * B) / (A * A)
RADII = np.array([A, A, B])


def geodetic_to_ecef(lon_deg, lat_deg, h):
    lon = np.radians(lon_deg)
    lat = np.radians(lat_deg)
    n = A / np.sqrt(1 - E2 * np.sin(lat) ** 2)
    x = (n + h) * np.cos(lat) * np.cos(lon)
    y = (n + h) * np.cos(lat) * np.sin(lon)
    z = (n * (1 - E2) + h) * np.sin(lat)
    return np.stack([x, y, z], axis=-1)


def _zigzag(values: np.ndarray) -> np.ndarray:
    v = values.astype(np.int32)
    return ((v << 1) ^ (v >> 31)).astype(np.uint16)


def _delta_zigzag(q: np.ndarray) -> np.ndarray:
    d = np.diff(q.astype(np.int32), prepend=0)
    return _zigzag(d)


def _horizon_occlusion_point(ecef: np.ndarray, center: np.ndarray) -> np.ndarray:
    """依 Cesium EllipsoidalOccluder.computeHorizonCullingPoint 的演算法計算。"""
    scaled_center = center / RADII
    direction = scaled_center / np.linalg.norm(scaled_center)
    scaled = ecef / RADII
    mag2 = np.sum(scaled * scaled, axis=1)
    mag = np.sqrt(mag2)
    dirs = scaled / mag[:, None]
    mag2 = np.maximum(1.0, mag2)
    mag = np.maximum(1.0, mag)
    cos_a = dirs @ direction
    sin_a = np.linalg.norm(np.cross(dirs, direction), axis=1)
    cos_b = 1.0 / mag
    sin_b = np.sqrt(mag2 - 1.0) * cos_b
    denom = cos_a * cos_b - sin_a * sin_b
    if np.any(denom <= 1e-9):
        # 瓦片跨越角度太大（第 0、1 層），無法定出地平線遮蔽點；放在很遠處等同不做遮蔽剔除。
        return direction * 1e3 * RADII
    return direction * float(np.max(1.0 / denom)) * RADII


def encode_tile(gx: np.ndarray, gy: np.ndarray, heights: np.ndarray, triangles: np.ndarray,
                grid_size: int, bounds: tuple[float, float, float, float]) -> bytes:
    """編碼一塊地形瓦片。

    gx, gy：頂點的整數網格座標（0..grid_size-1），gy=0 為北緣。
    heights：頂點高程（公尺）。
    triangles：(n, 3) 頂點索引。
    bounds：(west, south, east, north) 度。
    """
    west, south, east, north = bounds
    n = grid_size - 1
    gx = np.asarray(gx, dtype=np.int64)
    gy = np.asarray(gy, dtype=np.int64)
    heights = np.asarray(heights, dtype=np.float64)
    tris = np.asarray(triangles, dtype=np.int64).reshape(-1, 3)

    # 依三角形中首次出現的順序重排頂點（high-water mark 編碼的前提）
    flat = tris.ravel()
    uniq, first = np.unique(flat, return_index=True)
    order = uniq[np.argsort(first)]
    seen = np.full(len(gx), -1, dtype=np.int64)
    seen[order] = np.arange(len(order))
    gx, gy, heights = gx[order], gy[order], heights[order]
    tris = seen[tris]

    u = np.rint(gx * 32767 / n).astype(np.int32)
    v = np.rint((n - gy) * 32767 / n).astype(np.int32)

    hmin, hmax = float(heights.min()), float(heights.max())
    if hmax - hmin < 1e-6:
        hq = np.zeros(len(heights), dtype=np.int32)
        hmax = hmin + 1e-3
    else:
        hq = np.rint((heights - hmin) / (hmax - hmin) * 32767).astype(np.int32)

    lon = west + (east - west) * gx / n
    lat = north - (north - south) * gy / n
    ecef = geodetic_to_ecef(lon, lat, heights)
    # 包圍球加入瓦片四角在最低/最高高程的位置，確保覆蓋整塊瓦片（含裙邊）
    corners_lon = np.array([west, east, west, east] * 2)
    corners_lat = np.array([south, south, north, north] * 2)
    corners_h = np.array([hmin] * 4 + [hmax] * 4)
    pts = np.vstack([ecef, geodetic_to_ecef(corners_lon, corners_lat, corners_h)])
    center = (pts.min(axis=0) + pts.max(axis=0)) / 2
    radius = float(np.max(np.linalg.norm(pts - center, axis=1)))
    occlusion = _horizon_occlusion_point(pts, center)

    out = bytearray()
    out += struct.pack('<3d', *center)
    out += struct.pack('<2f', hmin, hmax)
    out += struct.pack('<4d', *center, radius)
    out += struct.pack('<3d', *occlusion)

    count = len(u)
    out += struct.pack('<I', count)
    out += _delta_zigzag(u).tobytes()
    out += _delta_zigzag(v).tobytes()
    out += _delta_zigzag(hq).tobytes()

    use32 = count > 65536
    if use32 and len(out) % 4:
        out += b'\x00' * (4 - len(out) % 4)
    flat = tris.ravel()
    # high-water mark：codes[i] = 此前出現過的頂點數 − 索引（首次出現時為 0）
    is_first = np.zeros(len(flat), dtype=np.int64)
    _, first_pos = np.unique(flat, return_index=True)
    is_first[first_pos] = 1
    highest_before = np.cumsum(is_first) - is_first
    codes = highest_before - flat
    if np.any(codes < 0) or np.any(codes[first_pos] != 0):
        raise ValueError('high-water mark encoding failed')
    out += struct.pack('<I', len(tris))
    out += codes.astype(np.uint32 if use32 else np.uint16).tobytes()

    idx_type = np.uint32 if use32 else np.uint16
    for mask in (u == 0, v == 0, u == 32767, v == 32767):  # west, south, east, north
        edge = np.nonzero(mask)[0]
        out += struct.pack('<I', len(edge))
        out += edge.astype(idx_type).tobytes()
    return bytes(out)


def encode(gx, gy, heights, triangles, grid_size, bounds) -> bytes:
    """統一三角形為逆時針（由上往下看）、去除退化三角形，再交給 encode_tile。"""
    gx = np.asarray(gx)
    gy = np.asarray(gy)
    heights = np.asarray(heights)
    tris = np.asarray(triangles).reshape(-1, 3).copy()
    n = grid_size - 1
    u = gx.astype(np.int64)
    v = (n - gy).astype(np.int64)
    pu, pv = u[tris], v[tris]
    area = (pu[:, 1] - pu[:, 0]) * (pv[:, 2] - pv[:, 0]) - (pu[:, 2] - pu[:, 0]) * (pv[:, 1] - pv[:, 0])
    flip = area < 0
    tris[flip] = tris[flip][:, [0, 2, 1]]
    keep = area != 0  # 去除退化三角形
    return encode_tile(gx, gy, heights, tris[keep], grid_size, bounds)


def decode(data: bytes) -> dict:
    """簡易解碼器，供測試驗證用。"""
    off = 0
    center = struct.unpack_from('<3d', data, off); off += 24
    hmin, hmax = struct.unpack_from('<2f', data, off); off += 8
    sphere = struct.unpack_from('<4d', data, off); off += 32
    occl = struct.unpack_from('<3d', data, off); off += 24
    (count,) = struct.unpack_from('<I', data, off); off += 4

    def unzig(arr):
        a = arr.astype(np.int32)
        return np.cumsum((a >> 1) ^ (-(a & 1)))

    u = unzig(np.frombuffer(data, np.uint16, count, off)); off += 2 * count
    v = unzig(np.frombuffer(data, np.uint16, count, off)); off += 2 * count
    h = unzig(np.frombuffer(data, np.uint16, count, off)); off += 2 * count
    use32 = count > 65536
    if use32 and off % 4:
        off += 4 - off % 4
    (ntri,) = struct.unpack_from('<I', data, off); off += 4
    dt = np.uint32 if use32 else np.uint16
    codes = np.frombuffer(data, dt, ntri * 3, off).astype(np.int64); off += ntri * 3 * np.dtype(dt).itemsize
    idx = np.empty_like(codes)
    highest = 0
    for i, c in enumerate(codes):
        idx[i] = highest - c
        if c == 0:
            highest += 1
    edges = []
    for _ in range(4):
        (k,) = struct.unpack_from('<I', data, off); off += 4
        edges.append(np.frombuffer(data, dt, k, off).astype(np.int64)); off += k * np.dtype(dt).itemsize
    heights = hmin + (hmax - hmin) * h / 32767
    return dict(center=center, hmin=hmin, hmax=hmax, sphere=sphere, occlusion=occl, u=u, v=v,
                heights=heights, triangles=idx.reshape(-1, 3), edges=edges, size=len(data), tail=len(data) - off)

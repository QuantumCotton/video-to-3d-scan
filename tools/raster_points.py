#!/usr/bin/env python3
"""Browser-free asset check: render a GLB as a UV-colored point cloud.

Usage: python3 raster_points.py <model.glb> [outdir]   (run on the rig, numpy+PIL)

Separates 'asset broken' from 'page broken' with zero WebGL: parses the GLB
with stdlib struct/json, samples each vertex's color from its texture atlas
via the vertex UV, and paints z-ordered scatter renders from three poses
(top-down orthographic, iso, eye-level). Read the PNGs with vision — a
coherent scene in these renders means the VIEWER is the problem; the same
garbage in these renders means the ASSET (or its input footage) is.
"""
import struct, json, sys, io
import numpy as np
from PIL import Image

path = sys.argv[1] if len(sys.argv) > 1 else 'model.glb'
outdir = sys.argv[2] if len(sys.argv) > 2 else '/tmp'

data = open(path, 'rb').read()
clen, _ = struct.unpack('<II', data[12:20])
js = json.loads(data[20:20 + clen])
bin_start = 20 + clen + 8


def read_acc(i):
    acc = js['accessors'][i]
    bv = js['bufferViews'][acc['bufferView']]
    off = bin_start + bv.get('byteOffset', 0) + acc.get('byteOffset', 0)
    fmt = {5126: 'f4', 5123: 'u2', 5125: 'u4', 5121: 'u1'}[acc['componentType']]
    nc = {'VEC3': 3, 'VEC2': 2, 'SCALAR': 1}[acc['type']]
    return np.frombuffer(data, dtype=fmt, count=acc['count'] * nc,
                         offset=off).reshape(acc['count'], nc)


atlases = []
for img in js['images']:
    bv = js['bufferViews'][img['bufferView']]
    off = bin_start + bv.get('byteOffset', 0)
    blob = data[off:off + bv['byteLength']]
    atlases.append(np.asarray(Image.open(io.BytesIO(blob)).convert('RGB'), dtype=np.uint8))

pts, cols = [], []
for pi, p in enumerate(js['meshes'][0]['primitives']):
    pos = read_acc(p['attributes']['POSITION']).astype(np.float64)
    uv = read_acc(p['attributes']['TEXCOORD_0']).astype(np.float64)
    idx = read_acc(p['indices']).astype(np.int64).reshape(-1, 3)
    used = np.unique(idx)
    A = atlases[pi % len(atlases)]
    H, W = A.shape[:2]
    px = np.clip((uv[used, 0] * (W - 1)).astype(np.int32), 0, W - 1)
    py = np.clip(((1 - uv[used, 1]) * (H - 1)).astype(np.int32), 0, H - 1)
    pts.append(pos[used])
    cols.append(A[py, px])

P = np.vstack(pts)
C = np.vstack(cols)
print(f"point cloud: {len(P):,} points; bounds min {P.min(0).round(2)} max {P.max(0).round(2)}")


def render(view, name, Wc=1400, Hc=900, dot=2):
    if view == 'top':
        x, y, z = P[:, 0], P[:, 2], P[:, 1]
    elif view == 'iso':
        a = np.deg2rad(35)
        x = P[:, 0] + P[:, 2] * np.cos(a) * 0.5
        y = P[:, 2] * np.sin(a) * -0.5 - P[:, 1] * 0.55
        z = P[:, 1] + P[:, 2] * 0.28
    else:  # eye
        x, y, z = -P[:, 1] * 0.2 + P[:, 0], P[:, 2], P[:, 1] * 0.9 + P[:, 2] * 0.05
    nx = (x - x.min()) / (x.max() - x.min() + 1e-9)
    ny = (y - y.min()) / (y.max() - y.min() + 1e-9)
    sx = np.clip((nx * (Wc - 4) + 2).astype(np.int32), 0, Wc - 1)
    sy = np.clip(((1 - ny) * (Hc - 4) + 2).astype(np.int32), 0, Hc - 1)
    order = np.argsort(z)  # far first, near overwrites
    img = np.zeros((Hc, Wc, 3), dtype=np.uint8)
    img[:] = (10, 12, 16)
    so, sc, cc = sx[order], sy[order], C[order]
    for d in range(dot):
        img[np.clip(sc + d, 0, Hc - 1), np.clip(so + d, 0, Wc - 1)] = cc
        img[np.clip(sc, 0, Hc - 1), np.clip(so + d, 0, Wc - 1)] = cc
    out = f"{outdir}/{name}"
    Image.fromarray(img).save(out)
    print('wrote', out)


render('top', 'raster_top.png')
render('iso', 'raster_iso.png')
render('eye', 'raster_eye.png')

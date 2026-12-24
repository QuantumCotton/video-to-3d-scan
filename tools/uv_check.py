#!/usr/bin/env python3
"""Raw accessor UV sanity on a GLB — no loader, no browser, stdlib + numpy.

Usage: python3 uv_check.py <model.glb> [more.glb ...]   (run on the rig)
Healthy UVs: full 0..1 range, std >> 0, ~0% triangles with all-identical
UV corners, nonzero UV triangle areas. Degenerate UVs (constant values,
all-zero, collapsed areas) render as flat single-texel color bands even
though every structural check passes.
"""
import struct, json, sys
import numpy as np


def check(path):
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

    print(f"\n=== {path} ===")
    for mi, m in enumerate(js.get('meshes', [])):
        for pi, p in enumerate(m['primitives']):
            if 'TEXCOORD_0' not in p['attributes']:
                print(f"mesh{mi} prim{pi}: NO TEXCOORD_0")
                continue
            uv = read_acc(p['attributes']['TEXCOORD_0'])
            idx = read_acc(p['indices']).astype(np.int64).reshape(-1, 3)
            t_uv = uv[idx]  # NOTE: reshape indices to (N,3) BEFORE indexing
            same = (np.all(t_uv[:, 0] == t_uv[:, 1], axis=1) &
                    np.all(t_uv[:, 1] == t_uv[:, 2], axis=1))
            area = 0.5 * np.abs(
                (t_uv[:, 1, 0] - t_uv[:, 0, 0]) * (t_uv[:, 2, 1] - t_uv[:, 0, 1]) -
                (t_uv[:, 2, 0] - t_uv[:, 0, 0]) * (t_uv[:, 1, 1] - t_uv[:, 0, 1]))
            print(f"mesh{mi} prim{pi}: {len(idx):,} tris")
            print(f"  UV range u [{uv[:, 0].min():.4f},{uv[:, 0].max():.4f}] "
                  f"v [{uv[:, 1].min():.4f},{uv[:, 1].max():.4f}] "
                  f"std u {uv[:, 0].std():.4f} v {uv[:, 1].std():.4f}")
            print(f"  all-identical-corner tris {same.sum():,} ({100 * same.mean():.1f}%) "
                  f"· UVs exactly (0,0) {100 * ((uv[:, 0] == 0) & (uv[:, 1] == 0)).mean():.1f}% "
                  f"· UV tri-area median {np.median(area):.2e} max {area.max():.2e}")


if __name__ == '__main__':
    for p in sys.argv[1:]:
        check(p)

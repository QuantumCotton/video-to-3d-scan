#!/usr/bin/env python3
"""uv_pick.py <model.glb> <out_dir> — decides how the per-corner texture coordinates must be read, by measurement.
Writes the atlas images to <out_dir> and prints, for every candidate reading of the six numbers per triangle
(pairs = u0 v0 u1 v1 u2 v2 · trans = u0 u1 u2 v0 v1 v2, each with and without a vertical flip):
  shape   — median difference between the UV triangle's shape and the 3D triangle's shape (0 = identical shape)
  density — median change in texels-per-surface between faces that share a mesh edge (0 = perfectly continuous)
  background — share of triangle centres that land on the atlas's border colour (0 = all inside real texture)
The input must be a GLB whose TEXCOORD_0 is the raw pairs order (the converter's no-flip output)."""
import io, json, os, struct, sys
import numpy as np
from PIL import Image

SRC, OUT = sys.argv[1], sys.argv[2]
os.makedirs(OUT, exist_ok=True)
b = open(SRC, "rb").read()
jl, _ = struct.unpack_from("<II", b, 12); js = json.loads(b[20:20 + jl])
bl, _ = struct.unpack_from("<II", b, 20 + jl); buf = b[28 + jl:28 + jl + bl]

def acc(i):
    a = js["accessors"][i]; v = js["bufferViews"][a["bufferView"]]
    fmt = {5126: "<f4", 5123: "<u2", 5125: "<u4", 5121: "<u1"}[a["componentType"]]
    nc = {"VEC3": 3, "VEC2": 2, "SCALAR": 1}[a["type"]]
    o = v.get("byteOffset", 0) + a.get("byteOffset", 0)
    return np.frombuffer(buf, dtype=fmt, count=a["count"] * nc, offset=o).reshape(a["count"], nc)

pos = acc(js["meshes"][0]["primitives"][0]["attributes"]["POSITION"]).astype(np.float64)
atl = []
for n, im in enumerate(js.get("images", [])):
    v = js["bufferViews"][im["bufferView"]]; o = v.get("byteOffset", 0)
    img = Image.open(io.BytesIO(buf[o:o + v["byteLength"]])).convert("RGB")
    img.save(f"{OUT}/atlas{n}.png"); atl.append(np.asarray(img, np.float32))
I, R, M = [], [], []
for p in js["meshes"][0]["primitives"]:
    I.append(acc(p["indices"]).astype(np.int64).reshape(-1, 3))
    R.append(acc(p["attributes"]["TEXCOORD_0"]).astype(np.float64)[I[-1]].reshape(-1, 6))
    M.append(np.full(len(I[-1]), p.get("material", 0)))
I = np.concatenate(I); R = np.concatenate(R); M = np.concatenate(M)
T = pos[I]
e3 = np.sort(np.linalg.norm(np.stack([T[:, 0] - T[:, 1], T[:, 1] - T[:, 2], T[:, 2] - T[:, 0]], 1), axis=2), 1)
e3n = e3 / e3[:, 2:3]
area3 = 0.5 * np.linalg.norm(np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]), axis=1)

# faces that share a mesh edge and a tile: (min vertex, max vertex, tile) -> list of faces
E = np.concatenate([I[:, [0, 1]], I[:, [1, 2]], I[:, [2, 0]]])
E.sort(1); F = np.tile(np.arange(len(I)), 3)
key = (E[:, 0].astype(np.int64) * (len(pos) + 1) + E[:, 1]) * 8 + M[F]
o = np.argsort(key, kind="stable"); key, F = key[o], F[o]
same = key[1:] == key[:-1]
fa, fb = F[:-1][same], F[1:][same]
print(f"{len(I):,} triangles | {len(fa):,} shared-edge face pairs | atlases {[a.shape[:2] for a in atl]}")

for n, A in enumerate(atl):
    border = np.concatenate([A[0], A[-1], A[:, 0], A[:, -1]])
    col, cnt = np.unique(border.astype(np.int32), axis=0, return_counts=True)
    c = col[cnt.argmax()]
    print(f"atlas {n}: border colour RGB {tuple(int(x) for x in c)} covers {100*cnt.max()/len(border):.1f}% of the border")

def bg_hits(u, v, m):
    tot = 0; hits = 0
    for n, A in enumerate(atl):
        s = m == n
        if not s.any():
            continue
        border = np.concatenate([A[0], A[-1], A[:, 0], A[:, -1]]).astype(np.int32)
        col, cnt = np.unique(border, axis=0, return_counts=True); c = col[cnt.argmax()]
        ah, aw = A.shape[:2]
        px = A[np.clip((v[s] % 1.0 * (ah - 1)).astype(int), 0, ah - 1), np.clip((u[s] % 1.0 * (aw - 1)).astype(int), 0, aw - 1)].astype(np.int32)
        hits += int((np.abs(px - c).sum(1) <= 12).sum()); tot += int(s.sum())
    return 100.0 * hits / max(1, tot)

print(f"{'reading':16s} {'shape':>7s} {'density':>8s} {'background':>11s}")
for order in ("pairs", "trans"):
    for flip in ("", " v-flip", " u-flip", " uv-flip"):
        if order == "pairs":
            u = R[:, 0::2].copy(); v = R[:, 1::2].copy()
        else:
            u = R[:, :3].copy(); v = R[:, 3:].copy()
        if "v" in flip:
            v = 1 - v
        if "u" in flip:
            u = 1 - u
        e2 = np.sort(np.stack([np.hypot(u[:, 1] - u[:, 0], v[:, 1] - v[:, 0]),
                               np.hypot(u[:, 2] - u[:, 1], v[:, 2] - v[:, 1]),
                               np.hypot(u[:, 0] - u[:, 2], v[:, 0] - v[:, 2])], 1), 1)
        e2n = e2 / np.maximum(e2[:, 2:3], 1e-12)
        shape = float(np.median(np.abs(e2n - e3n).mean(1)))
        au = 0.5 * np.abs((u[:, 1] - u[:, 0]) * (v[:, 2] - v[:, 0]) - (u[:, 2] - u[:, 0]) * (v[:, 1] - v[:, 0]))
        dens = np.log(np.maximum(au, 1e-15) / np.maximum(area3, 1e-15))
        dd = np.abs(dens[fa] - dens[fb])
        density = float(np.median(dd))
        print(f"{order + flip:16s} {shape:7.3f} {density:8.3f} {bg_hits(u.mean(1), v.mean(1), M):10.2f}%")

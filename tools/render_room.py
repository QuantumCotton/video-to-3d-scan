#!/usr/bin/env python3
"""render_room.py — solid-render a GLB with no browser: real per-pixel triangle rasterisation (z-buffered,
textured from the model's own atlases, shaded from geometric face normals; needs no NORMAL attribute).
Stray fragments far from the main surface are dropped so the pictures frame the room.

usage: render_room.py <model.glb> <out_prefix> [--all] [--flip-y]
writes <out_prefix>_plan.png        ceiling removed, straight down (the floor plan)
       <out_prefix>_dollhouse.png   ceiling removed, three-quarter view into the room
       <out_prefix>_standing_N/E/S/W.png  eye-level perspective from the middle of the room, four headings
       --all    keep every cluster, to see what lies outside the main surface
       --flip-y draw the model mirrored top-to-bottom, to compare the two ways up
Shading is flat and simple on purpose: this is a check on the wiring and the orientation of a model, not a
beauty render. Exit code 1 if the model's wiring looks scrambled (most triangles far longer than the model is
thick with detail). Needs numpy and Pillow."""
import io, json, struct, sys, time
import numpy as np
from PIL import Image

SRC, PRE = sys.argv[1], sys.argv[2]
W, H = 1100, 700
EPS = -1e-4
NEAR = 0.35      # perspective views: triangles closer than this to the eye are skipped (units of the model)
FOV = 80.0
t0 = time.time()

b = open(SRC, "rb").read()
if struct.unpack_from("<I", b, 0)[0] != 0x46546C67:
    sys.exit("not a GLB")
jl, _ = struct.unpack_from("<II", b, 12); js = json.loads(b[20:20 + jl])
bl, _ = struct.unpack_from("<II", b, 20 + jl); buf = b[28 + jl:28 + jl + bl]

def acc(i):
    a = js["accessors"][i]; v = js["bufferViews"][a["bufferView"]]
    fmt = {5126: "<f4", 5123: "<u2", 5125: "<u4", 5121: "<u1"}[a["componentType"]]
    nc = {"VEC3": 3, "VEC2": 2, "SCALAR": 1}[a["type"]]
    o = v.get("byteOffset", 0) + a.get("byteOffset", 0)
    return np.frombuffer(buf, dtype=fmt, count=a["count"] * nc, offset=o).reshape(a["count"], nc)

def view_bytes(i):
    v = js["bufferViews"][i]; o = v.get("byteOffset", 0)
    return buf[o:o + v["byteLength"]]

pos = acc(js["meshes"][0]["primitives"][0]["attributes"]["POSITION"]).astype(np.float64)
if "--flip-y" in sys.argv:         # test the opposite up-direction: mirror the model top-to-bottom
    pos[:, 1] = -pos[:, 1]
atl = [np.asarray(Image.open(io.BytesIO(view_bytes(im["bufferView"]))).convert("RGB"), np.float32) for im in js.get("images", [])]
prims = []
for p in js["meshes"][0]["primitives"]:
    idx = acc(p["indices"]).astype(np.int64).reshape(-1, 3)
    uv = acc(p["attributes"]["TEXCOORD_0"]).astype(np.float64) if "TEXCOORD_0" in p["attributes"] else np.zeros((len(pos), 2))
    prims.append((idx, uv, p.get("material", 0)))

# ── wiring health ──
IDX = np.concatenate([i for i, _, _ in prims])
T = pos[IDX]
e = np.linalg.norm(np.stack([T[:, 0] - T[:, 1], T[:, 1] - T[:, 2], T[:, 2] - T[:, 0]], 1), axis=2).max(1)
span = float(np.linalg.norm(pos.max(0) - pos.min(0)))
long_share = float((e > 0.15 * span).mean())
print(f"{SRC.split('/')[-1]}: {len(IDX):,} triangles, {len(pos):,} vertices, atlases {[a.shape[:2] for a in atl]} | "
      f"triangles with an edge >15% of span: {100*long_share:.1f}% | median longest edge {100*np.median(e)/span:.3f}% of span", flush=True)

# ── main surface ──
cen = T.mean(1)
plo, phi = np.percentile(pos, [0.5, 99.5], axis=0)
vsz = max(0.25, float(0.01 * np.linalg.norm(phi - plo)))
origin = plo - 2 * vsz
dims = tuple(np.ceil((phi - plo + 4 * vsz) / vsz).astype(int) + 1)
c = np.clip(((cen - origin) / vsz).astype(int), 0, np.array(dims) - 1)
lin = np.ravel_multi_index((c[:, 0], c[:, 1], c[:, 2]), dims)
u, uc = np.unique(lin, return_counts=True)
vox = np.zeros(dims, bool); vox.flat[u] = True
mask = np.zeros(dims, bool); mask.flat[u[uc.argmax()]] = True
while True:
    g = mask.copy()
    g[1:] |= mask[:-1]; g[:-1] |= mask[1:]
    g[:, 1:] |= mask[:, :-1]; g[:, :-1] |= mask[:, 1:]
    g[:, :, 1:] |= mask[:, :, :-1]; g[:, :, 1:] |= mask[:, :, 1:]
    g &= vox
    if (g == mask).all():
        break
    mask = g
keep = mask[c[:, 0], c[:, 1], c[:, 2]]
if "--all" in sys.argv:          # keep every cluster, to see what lies outside the main surface
    keep[:] = True
off = 0; kp = []
for i, _, _ in prims:
    kp.append(keep[off:off + len(i)]); off += len(i)
R = cen[keep]
y0, y1 = float(R[:, 1].min()), float(R[:, 1].max())
cx, cz = float(np.median(R[:, 0])), float(np.median(R[:, 2]))
print(f"kept {100*keep.mean():.1f}% of triangles as the main surface | extent x {np.ptp(R[:,0]):.1f} · height {y1-y0:.1f} · z {np.ptp(R[:,2]):.1f} "
      f"| middle ({cx:.1f}, {cz:.1f}) (whole-model extent {np.ptp(pos, axis=0).round(1).tolist()})", flush=True)

def draw(px, py, dep, extra, light):
    img = np.full((H, W, 3), 22, np.float32)
    zbuf = np.full(H * W, -1e30)
    for pi, (idx, uv, mat) in enumerate(prims):
        k = kp[pi] & extra[pi]
        if not k.any():
            continue
        idx = idx[k]
        P = pos[idx]
        n = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]); n /= (np.linalg.norm(n, axis=1, keepdims=True) + 1e-12)
        shade = 0.6 + 0.4 * np.abs(n @ light)
        X = px[idx]; Y = py[idx]; D = dep[idx]; UV = uv[idx]
        x0 = np.clip(np.floor(X.min(1)), 0, W - 1).astype(np.int64); x1 = np.clip(np.ceil(X.max(1)), 0, W - 1).astype(np.int64)
        y0_ = np.clip(np.floor(Y.min(1)), 0, H - 1).astype(np.int64); y1_ = np.clip(np.ceil(Y.max(1)), 0, H - 1).astype(np.int64)
        w = x1 - x0 + 1; h = y1_ - y0_ + 1
        # a triangle bigger than 200,000 pixels of bounding box gets every Nth row; a sound mesh never reaches this
        stride = np.maximum(1, (w * h + 199_999) // 200_000)
        h = np.maximum(1, h // stride)
        counts = w * h
        tid = np.repeat(np.arange(len(idx)), counts)
        wr = np.repeat(w, counts); sr = np.repeat(stride, counts)
        kk = np.arange(len(tid)) - np.repeat(np.concatenate([[0], np.cumsum(counts)[:-1]]), counts)
        Xp = np.repeat(x0, counts) + (kk % wr) + 0.5
        Yp = np.repeat(y0_, counts) + (kk // wr) * sr + 0.5
        area2 = (X[tid, 1] - X[tid, 0]) * (Y[tid, 2] - Y[tid, 0]) - (X[tid, 2] - X[tid, 0]) * (Y[tid, 1] - Y[tid, 0])
        okt = np.abs(area2) > 1e-9
        a2 = np.where(okt, area2, 1.0)
        b0 = np.where(okt, ((X[tid, 1] - Xp) * (Y[tid, 2] - Yp) - (X[tid, 2] - Xp) * (Y[tid, 1] - Yp)) / a2, -1.0)
        b1 = np.where(okt, ((X[tid, 2] - Xp) * (Y[tid, 0] - Yp) - (X[tid, 0] - Xp) * (Y[tid, 2] - Yp)) / a2, -1.0)
        b2 = 1 - b0 - b1
        ins = (b0 >= EPS) & (b1 >= EPS) & (b2 >= EPS) & (Xp < W) & (Yp < H)
        if not ins.any():
            continue
        tid, Xp, Yp, b0, b1, b2 = tid[ins], Xp[ins], Yp[ins], b0[ins], b1[ins], b2[ins]
        depth = b0 * D[tid, 0] + b1 * D[tid, 1] + b2 * D[tid, 2]
        uu = b0 * UV[tid, 0, 0] + b1 * UV[tid, 1, 0] + b2 * UV[tid, 2, 0]
        vv = b0 * UV[tid, 0, 1] + b1 * UV[tid, 1, 1] + b2 * UV[tid, 2, 1]
        A = atl[mat % len(atl)]; ah, aw = A.shape[:2]
        uu = np.clip(uu % 1.0, 0, 1) * (aw - 1); vv = np.clip(vv % 1.0, 0, 1) * (ah - 1)
        col = A[vv.astype(np.int64), uu.astype(np.int64)] * shade[tid][:, None]
        key = Yp.astype(np.int64) * W + Xp.astype(np.int64)
        o = np.lexsort((-depth, key)); kk2 = key[o]
        first = np.ones(len(kk2), bool); first[1:] = kk2[1:] != kk2[:-1]
        kk2 = kk2[first]; dd = depth[o][first]; cc = col[o][first]
        upd = dd > zbuf[kk2]
        zbuf[kk2[upd]] = dd[upd]; img.reshape(-1, 3)[kk2[upd]] = np.clip(cc[upd], 0, 255)
    cov = 100.0 * (zbuf > -1e29).mean()
    return img, cov

ALL = [np.ones(len(i), bool) for i, _, _ in prims]
cut = y0 + 0.78 * (y1 - y0)
NOTCEIL = []
for i, _, _ in prims:
    NOTCEIL.append((pos[i][:, :, 1].max(1) <= cut))

def ortho(name, right, up, fwd, extra, light=None):
    u0 = pos @ right; v0 = pos @ up; d0 = pos @ fwd
    kv = np.concatenate([i[k & x].ravel() for (i, _, _), k, x in zip(prims, kp, extra)])
    umin, umax = np.percentile(u0[kv], [0.5, 99.5]); vmin, vmax = np.percentile(v0[kv], [0.5, 99.5])
    sc = min((W - 30) / max(1e-9, umax - umin), (H - 30) / max(1e-9, vmax - vmin))
    img, cov = draw((15 + (u0 - umin) * sc), (H - 15 - (v0 - vmin) * sc), d0, extra, fwd if light is None else light)
    Image.fromarray(img.astype(np.uint8)).save(f"{PRE}_{name}.png"); print(f"  {name}: {cov:.1f}% of frame covered", flush=True)

def persp(name, cam, fwd, extra):
    fwd = fwd / np.linalg.norm(fwd)
    right = np.cross(fwd, np.array([0, 1.0, 0])); right /= np.linalg.norm(right)
    up = np.cross(right, fwd)
    q = pos - np.array(cam)
    d = q @ fwd; u = q @ right; v = q @ up
    f = (W / 2) / np.tan(np.radians(FOV) / 2)
    px = W / 2 + f * u / np.maximum(d, 1e-3); py = H / 2 - f * v / np.maximum(d, 1e-3)
    vis = []
    for pi, (i, _, _) in enumerate(prims):
        vis.append((d[i].min(1) > NEAR) & extra[pi])
    img, cov = draw(px, py, d, vis, -fwd)
    Image.fromarray(img.astype(np.uint8)).save(f"{PRE}_{name}.png"); print(f"  {name}: {cov:.1f}% of frame covered", flush=True)

Z = np.array([0, 0, 1.0]); Yv = np.array([0, 1.0, 0]); Xv = np.array([1.0, 0, 0])
ortho("plan", Xv, -Z, Yv, NOTCEIL)
f = np.array([-0.50, 0.86, -0.55]); f /= np.linalg.norm(f); r = np.cross(Yv, f); r /= np.linalg.norm(r)
ortho("dollhouse", r, np.cross(f, r), f, NOTCEIL)
eye = (cx, y0 + 0.52 * (y1 - y0), cz)
for name, hd in (("N", (0, 0, 1.0)), ("E", (1.0, 0, 0)), ("S", (0, 0, -1.0)), ("W", (-1.0, 0, 0))):
    persp(f"standing_{name}", eye, np.array(hd), ALL)
print(f"eye position ({eye[0]:.1f}, {eye[1]:.1f}, {eye[2]:.1f}) | done {time.time()-t0:.0f}s")
sys.exit(1 if long_share > 0.5 else 0)

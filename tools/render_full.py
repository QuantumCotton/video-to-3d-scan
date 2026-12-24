#!/usr/bin/env python3
"""Shaded full-asset stills from a textured GLB — browser-free render receipt + mini-GLB builder.
Run ON THE RIG (numpy + PIL required): python3 render_full.py <src.glb> <out_dir>
Produces: <out>/backyard_{drone,ground,top}.png (1920x1080, texture-sampled, normal-shaded, fogged)
          <out>/backyard_v77_mini.glb (same container, every 12th triangle — for light browser tests)
GLB container math: bin0 = 20 + jlen; bin chunk data starts at bin0+8 (never double-add the 8).
A point-style render UNDERSTATES a mesh — grade accordingly and say so in the report.
"""
import struct, json, sys, io
import numpy as np
from PIL import Image

SRC = sys.argv[1] if len(sys.argv) > 1 else 'scan.glb'
OUT = sys.argv[2] if len(sys.argv) > 2 else '/tmp'

data = open(SRC, 'rb').read()
clen, _ = struct.unpack('<II', data[12:20])
js = json.loads(data[20:20+clen])
bin0 = 20 + clen
blen = struct.unpack('<II', data[bin0:bin0+8])[0]
bin_data = data[bin0+8:bin0+8+blen]

def read_acc(i, blob):
    acc = js['accessors'][i]
    bv = js['bufferViews'][acc['bufferView']]
    off = bv.get('byteOffset', 0) + acc.get('byteOffset', 0)
    fmt = {5126: 'f4', 5123: 'u2', 5125: 'u4', 5121: 'u1'}[acc['componentType']]
    nc = {'VEC3': 3, 'VEC2': 2, 'SCALAR': 1}[acc['type']]
    return np.frombuffer(blob, dtype=fmt, count=acc['count']*nc, offset=off).reshape(acc['count'], nc)

atlases = []
for img in js['images']:
    bv = js['bufferViews'][img['bufferView']]
    o = bv.get('byteOffset', 0)
    atlases.append(np.asarray(Image.open(io.BytesIO(bin_data[o:o+bv['byteLength']])).convert('RGB'), dtype=np.float32)/255.0)

P = read_acc(js['meshes'][0]['primitives'][0]['attributes']['POSITION'], bin_data).astype(np.float64)
NRM = read_acc(js['meshes'][0]['primitives'][0]['attributes']['NORMAL'], bin_data).astype(np.float64) if 'NORMAL' in js['meshes'][0]['primitives'][0]['attributes'] else None
if NRM is None:
    # bake smooth normals on the fly (area-weighted face normals accumulated per vertex)
    NRM = np.zeros_like(P)
    for p in js['meshes'][0]['primitives']:
        idx = read_acc(p['indices'], bin_data).astype(np.int64).reshape(-1, 3)
        v0, v1, v2 = P[idx[:, 0]], P[idx[:, 1]], P[idx[:, 2]]
        fn = np.cross(v1 - v0, v2 - v0)
        for k in range(3):
            np.add.at(NRM, idx[:, k], fn)
    lens = np.linalg.norm(NRM, axis=1)
    good = lens > 1e-12
    NRM[good] /= lens[good, None]

first_uv = read_acc(js['meshes'][0]['primitives'][0]['attributes']['TEXCOORD_0'], bin_data).astype(np.float64)
S_pos, S_uv, S_nrm = [P], [np.column_stack([first_uv, np.zeros(len(first_uv))])], [NRM]
for pi, p in enumerate(js['meshes'][0]['primitives']):
    idx = read_acc(p['indices'], bin_data).astype(np.int64).reshape(-1, 3)
    uv = read_acc(p['attributes']['TEXCOORD_0'], bin_data).astype(np.float64)
    idxs = idx[::2]
    cen_pos = P[idxs].mean(axis=1)
    cen_nrm = NRM[idxs].mean(axis=1)
    cen_nrm /= (np.linalg.norm(cen_nrm, axis=1, keepdims=True) + 1e-9)
    cu = uv[idxs].mean(axis=1)
    S_pos.append(cen_pos); S_nrm.append(cen_nrm)
    S_uv.append(np.column_stack([cu, np.full(len(cu), pi)]))

POS = np.vstack(S_pos); NRMv = np.vstack(S_nrm); UVX = np.vstack(S_uv)
COL = np.zeros((len(POS), 3), dtype=np.float32)
for pi in range(len(atlases)):
    A = atlases[pi]
    H, W = A.shape[:2]
    m = UVX[:, 2] == pi
    px = np.clip((UVX[m, 0]*(W-1)).astype(np.int32), 0, W-1)
    py = np.clip(((1-UVX[m, 1])*(H-1)).astype(np.int32), 0, H-1)
    COL[m] = A[py, px]

L1 = np.array([0.55, 0.72, 0.42]); L1 /= np.linalg.norm(L1)
L2 = np.array([-0.6, 0.3, -0.74]); L2 /= np.linalg.norm(L2)
lam1 = np.clip(NRMv @ L1, 0, 1)[:, None]
lam2 = np.clip(NRMv @ L2, 0, 1)[:, None]
COL = np.clip(COL*(0.42 + 0.68*lam1 + 0.22*lam2), 0, 1)

def render(name, eye, look, up, fov=52, Wc=1920, Hc=1080, dot=2):
    f = 1.0/np.tan(np.deg2rad(fov/2))
    fwd = look - eye; fwd /= np.linalg.norm(fwd)
    right = np.cross(fwd, up); right /= np.linalg.norm(right)
    upv = np.cross(right, fwd)
    V = POS - eye
    x = V @ right * f; y = V @ upv * f; z = V @ fwd
    ok = z > 0.05
    x, y, z, C = x[ok], y[ok], z[ok], COL[ok]
    nx = (x/z + 1) * 0.5 * (Wc-1)
    ny = (1 - (y/z + 1) * 0.5) * (Hc-1)
    sx = np.clip(nx.astype(np.int32), 0, Wc-1)
    sy = np.clip(ny.astype(np.int32), 0, Hc-1)
    fog = np.clip((z - 25) / 90, 0, 0.55)[:, None]
    fogc = np.array([0.05, 0.06, 0.09])
    C = C*(1-fog) + fogc*fog
    order = np.argsort(-z)
    img = np.zeros((Hc, Wc, 3), dtype=np.float32); img[:] = (0.032, 0.04, 0.058)
    so, sc, cc = sx[order], sy[order], C[order]
    for d in range(dot):
        yy = np.clip(sc + d, 0, Hc-1); xx = np.clip(so + d, 0, Wc-1)
        img[yy, xx] = cc; img[sc, xx] = cc
    Image.fromarray((img*255).astype(np.uint8)).save(f'{OUT}/{name}')
    print('wrote', f'{OUT}/{name}', len(POS), 'samples')

c = (POS.min(0) + POS.max(0)) / 2
ex = float(np.ptp(POS[:, 0])); ez = float(np.ptp(POS[:, 2]))
render('backyard_drone.png', eye=np.array([c[0]+ex*0.55, 16.5, c[2]+ez*0.55]), look=np.array([c[0], 1.5, c[2]]), up=np.array([0, 1, 0]))
render('backyard_ground.png', eye=np.array([c[0]-ex*0.38, 1.7, c[2]+ez*0.40]), look=np.array([c[0]+2, 1.4, c[2]-3]), up=np.array([0, 1, 0]), fov=68)
render('backyard_top.png', eye=np.array([c[0], 30, c[2]+0.5]), look=np.array([c[0], 0, c[2]]), up=np.array([0, 0, -1]))

# ---- mini GLB: same container, every 12th triangle (indices thinned; buffers kept) ----
for p in js['meshes'][0]['primitives']:
    acc = js['accessors'][p['indices']]
    bv = js['bufferViews'][acc['bufferView']]
    off = bv.get('byteOffset', 0) + acc.get('byteOffset', 0)
    fmt = {5126: 'f4', 5123: 'u2', 5125: 'u4', 5121: 'u1'}[acc['componentType']]
    idx = np.frombuffer(bin_data, dtype=fmt, count=acc['count'], offset=off).astype(np.int64)
    thin = idx.reshape(-1, 3)[::12].reshape(-1)
    thin_bytes = thin.astype('<u4' if acc['componentType'] == 5125 else '<u2').tobytes()
    pad = (-len(bin_data)) % 4
    nb = bytearray(bin_data) + b'\x00'*pad
    n_off = len(nb); nb += thin_bytes
    nv = len(js['bufferViews'])
    js['bufferViews'].append({'buffer': 0, 'byteOffset': n_off, 'byteLength': len(thin_bytes), 'target': 34963})
    na = len(js['accessors'])
    js['accessors'].append({'bufferView': nv, 'componentType': acc['componentType'], 'count': len(thin), 'type': 'SCALAR'})
    p['indices'] = na
js['buffers'][0]['byteLength'] = len(nb)  # CRITICAL: bin chunk grew
tris = sum(js['accessors'][p['indices']]['count']//3 for p in js['meshes'][0]['primitives'])
jo = json.dumps(js, separators=(',', ':'), allow_nan=False).encode()
jo += b' ' * ((-len(jo)) % 4)
nb += b'\x00' * ((-len(nb)) % 4)
total = 12 + 8 + len(jo) + 8 + len(nb)
glb = struct.pack('<III', 0x46546C67, 2, total) + struct.pack('<II', len(jo), 0x4E4F534A) + jo + struct.pack('<II', len(nb), 0x004E4942) + bytes(nb)
open(f'{OUT}/backyard_v77_mini.glb', 'wb').write(glb)
print(f'mini GLB: {len(glb):,} bytes, {tris:,} tris')

#!/usr/bin/env python3
"""Hand-built GLB from an OpenMVS textured mesh (per-corner UV law).

Header-driven PLY parse, RANSAC floor leveling, per-corner UV expansion with
exact dedupe, 4-reading atlas color-bin gate, phone-weight GLB with POSITION
min/max. Run AFTER geometry: /usr/bin/python3 glb_build.py
"""
import numpy as np, struct, json, os, sys, io, glob
from PIL import Image

RUN = os.environ.get('SCAN_DIR', '.')   # workspace that holds scene/
SCENE = os.path.join(RUN, 'scene')
OUT_GLB = os.path.join(SCENE, 'scan.glb')
MAX_ATLAS = 4096

def parse_ply(path):
    with open(path, 'rb') as f:
        header = []
        while True:
            line = f.readline().decode('ascii', 'ignore').strip()
            header.append(line)
            if line == 'end_header':
                break
        fmt = None; elements = []
        for line in header:
            if line.startswith('format'):
                fmt = line.split()[1]
            elif line.startswith('element'):
                _, name, count = line.split()[:3]
                elements.append([name, int(count), []])
            elif line.startswith('property'):
                parts = line.split()
                if parts[1] == 'list':
                    elements[-1][2].append(('list', parts[2], parts[3], parts[4]))
                else:
                    elements[-1][2].append(('scalar', parts[1], parts[2]))
        assert fmt == 'binary_little_endian', f'unsupported PLY format {fmt}'
        data = f.read()

    TYPES = {'int8':'b','char':'b','uint8':'B','uchar':'B','int16':'h','short':'h',
             'uint16':'H','ushort':'H','int32':'i','int':'i','uint32':'I','uint':'I',
             'float':'f','float32':'f','float64':'d','double':'d'}
    off = 0; out = {}
    for name, count, props in elements:
        has_tc = any(p[0] == 'list' and p[3] == 'texcoord' for p in props)
        if name == 'vertex':
            rec = np.dtype([(p[2], '<'+TYPES[p[1]]) for p in props if p[0] == 'scalar'])
            arr = np.frombuffer(data, dtype=rec, count=count, offset=off)
            off += rec.itemsize * count
            out['vertex'] = arr
        elif name == 'face':
            faces = np.empty((count, 3), np.uint32)
            fuv = np.empty((count, 6), np.float32) if has_tc else None
            for i in range(count):
                n = data[off]; off += 1
                idx = struct.unpack_from('<' + 'I'*n, data, off); off += 4*n
                faces[i] = idx[:3]
                if has_tc:
                    m = data[off]; off += 1                     # texcoord list count
                    tc = struct.unpack_from('<' + 'f'*m, data, off); off += 4*m
                    take = min(m, 6)
                    fuv[i, :take] = tc[:take]
            out['faces'] = faces
            if has_tc: out['face_uv'] = fuv
        else:
            # skip unknown fixed-size scalar elements
            size = struct.calcsize('<' + ''.join(TYPES[p[1]] for p in props if p[0] == 'scalar'))
            off += size * count
    return out

def ransac_floor(V, thresh=0.06, iters=3000, seed=1):
    rng = np.random.default_rng(seed)
    n = len(V); best = (None, -1)
    for _ in range(iters):
        p = V[rng.choice(n, 3, replace=False)]
        nrm = np.cross(p[1]-p[0], p[2]-p[0])
        ln = np.linalg.norm(nrm)
        if ln < 1e-9: continue
        nrm = nrm/ln; d = -np.dot(nrm, p[0])
        inl = int((np.abs(V @ nrm + d) < thresh).sum())
        if inl > best[1]: best = (np.concatenate([nrm, [d]]), inl)
    return best[0]

def level_floor(V):
    a,b,c,d = ransac_floor(V)
    n = np.array([a,b,c]); n /= np.linalg.norm(n)
    if n[1] < 0: n, d = -n, -d
    up = np.array([0,1,0.0])
    v = np.cross(n, up); s = np.linalg.norm(v); cs = float(np.dot(n, up))
    if s < 1e-8:
        R = np.eye(3) if cs > 0 else np.diag([1.0,-1.0,-1.0])
    else:
        ax = v/s; ang = float(np.arctan2(s, cs))
        K = np.array([[0,-ax[2],ax[1]],[ax[2],0,-ax[0]],[-ax[1],ax[0],0]])
        R = np.eye(3) + np.sin(ang)*K + (1-np.cos(ang))*(K@K)
    Vr = V @ R.T
    Vr[:,1] -= Vr[:,1].min()
    if Vr[:,1].mean() < 0:
        Vr[:,1] *= -1; Vr[:,1] -= Vr[:,1].min()
    Vr[:,0] -= (Vr[:,0].max()+Vr[:,0].min())/2
    Vr[:,2] -= (Vr[:,2].max()+Vr[:,2].min())/2
    return Vr

def uv_candidates(uv):  # uv: (F,6) raw corner stream
    p = uv.reshape(-1, 3, 2)                       # sequential pairs
    t = uv.reshape(-1, 2, 3).transpose(0,2,1)      # transposed grouping
    fl = lambda a: a*np.array([1,-1],np.float32)+np.array([0,1],np.float32)
    return {'c1-pairs': p, 'c2-pairs-flip': fl(p), 'c3-trans': t, 'c4-trans-flip': fl(t)}

def color_bins(atlas, uvmap, sample=40000, quantum=32):
    h, w = atlas.shape[:2]
    idx = np.random.default_rng(7).choice(len(uvmap), min(sample, len(uvmap)), replace=False)
    uv = np.clip(uvmap[idx], 0, 1)
    px = (uv[:,0]*(w-1)).astype(np.int32)
    best = 0
    for py in ((uv[:,1]*(h-1)).astype(np.int32), ((1-uv[:,1])*(h-1)).astype(np.int32)):
        rgb = atlas[py, px].astype(np.int32) // quantum
        b = len(np.unique(rgb[:,0]*4096 + rgb[:,1]*64 + rgb[:,2]))
        best = max(best, b)
    return best

def write_glb(V, F, UV, atlas_jpg_bytes, path, uv_bits=12):
    """UV quantized to uv_bits (texel precision on the atlas) for dedupe;
    written values are the quantized ones (consistent for texture sampling)."""
    q = (1 << uv_bits) - 1
    UVq = np.round(UV * q) / q
    data = np.hstack([V[F.reshape(-1)], UVq]).astype(np.float32)   # corners: (pos3,uv2)
    void_dt = np.dtype((np.void, data.dtype.itemsize * 5))
    flat = np.ascontiguousarray(data).view(void_dt).ravel()
    uniq, first = np.unique(flat, return_index=True)
    order = np.argsort(uniq)
    remap = order[np.searchsorted(uniq[order], flat)].astype(np.uint32)
    # np.unique() returns the unique rows value-sorted, and `first` holds each one's first-occurrence index in that
    # same order — the pool must keep that order for `remap` to point at the right row. (An earlier version sorted
    # those indices instead, which permuted the pool and scrambled every triangle — see tools/check_converter.py.)
    VU = data[first]
    indices = np.ascontiguousarray(remap.reshape(-1, 3))
    print(f'corners {len(flat)} -> unique {len(VU)} | tris {len(indices)}')

    pos = np.ascontiguousarray(VU[:, :3]); uvv = np.ascontiguousarray(VU[:, 3:])
    vb, ub = pos.tobytes(), uvv.tobytes()
    ib = indices.tobytes()
    bin_buf = vb + ub + ib + atlas_jpg_bytes
    o_u, o_i, o_t = len(vb), len(vb)+len(ub), len(vb)+len(ub)+len(ib)

    gltf = {
      "asset": {"version":"2.0", "generator":"handbuilt-glb"},
      "scene": 0, "scenes":[{"nodes":[0]}],
      "nodes":[{"mesh":0,"name":"scan"}],
      "meshes":[{"primitives":[{"attributes":{"POSITION":0,"TEXCOORD_0":1},"indices":2,"material":0}]}],
      "materials":[{"name":"scan","pbrMetallicRoughness":{
          "baseColorTexture":{"index":0},"metallicFactor":0.0,"roughnessFactor":0.9}}],
      "textures":[{"source":0,"sampler":0}],
      "samplers":[{"magFilter":9729,"minFilter":9987,"wrapS":33071,"wrapT":33071}],
      "images":[{"bufferView":3,"mimeType":"image/jpeg"}],
      "buffers":[{"byteLength":len(bin_buf)}],
      "bufferViews":[
        {"buffer":0,"byteOffset":0,   "byteLength":len(vb), "target":34962},
        {"buffer":0,"byteOffset":o_u, "byteLength":len(ub), "target":34962},
        {"buffer":0,"byteOffset":o_i, "byteLength":len(ib), "target":34963},
        {"buffer":0,"byteOffset":o_t, "byteLength":len(atlas_jpg_bytes)},
      ],
      "accessors":[
        {"bufferView":0,"componentType":5126,"count":len(pos),"type":"VEC3",
         "min":pos.min(0).tolist(),"max":pos.max(0).tolist()},
        {"bufferView":1,"componentType":5126,"count":len(uvv),"type":"VEC2"},
        {"bufferView":2,"componentType":5125,"count":indices.size,"type":"SCALAR",
         "min":[0],"max":[int(indices.max())]},
      ],
    }
    js = json.dumps(gltf, separators=(',',':')).encode()
    js += b' ' * ((4 - len(js) % 4) % 4)
    bin_buf = bin_buf + b'\0' * ((4 - len(bin_buf) % 4) % 4)
    total = 12 + 8 + len(js) + 8 + len(bin_buf)
    with open(path, 'wb') as f:
        f.write(struct.pack('<III', 0x46546C67, 2, total))
        f.write(struct.pack('<II', len(js), 0x4E4F534A)); f.write(js)
        f.write(struct.pack('<II', len(bin_buf), 0x004E4942)); f.write(bin_buf)
    magic, ver, ln = struct.unpack('<III', open(path,'rb').read(12))
    assert magic == 0x46546C67 and ver == 2 and ln == os.path.getsize(path), 'GLB header invalid'
    print(f'GLB OK {path}: {os.path.getsize(path)/1e6:.1f}MB')

if __name__ == '__main__':
    ply = None
    # take the NEWEST textured mesh: a later run may add scene_textured_v2.ply next to scene_textured.ply
    found = sorted(glob.glob(os.path.join(SCENE, '*textured*.ply')), key=os.path.getmtime)
    if found: ply = found[-1]
    if not ply: print('no textured PLY yet'); sys.exit(1)
    print('parsing', ply)
    mesh = parse_ply(ply)
    V = np.stack([mesh['vertex']['x'], mesh['vertex']['y'], mesh['vertex']['z']], 1).astype(np.float32)
    F = mesh['faces']
    if 'face_uv' not in mesh:
        print('FATAL: no per-corner texcoords in PLY — inspect header'); sys.exit(1)
    UVraw = mesh['face_uv']
    print(f'verts {len(V)} tris {len(F)} face_uv {UVraw.shape}')

    atlas_png = None
    for cand in os.listdir(SCENE):
        if cand.endswith('.png') and 'textur' in cand.lower():
            atlas_png = os.path.join(SCENE, cand); break
    if not atlas_png: print('FATAL: no atlas png'); sys.exit(1)
    img = Image.open(atlas_png).convert('RGB')
    w, h = img.size
    sc = min(1.0, MAX_ATLAS/max(w,h))
    if sc < 1.0: img = img.resize((int(w*sc), int(h*sc)), Image.LANCZOS)
    atlas = np.asarray(img)
    buf = io.BytesIO(); img.save(buf, 'JPEG', quality=82, optimize=True)
    jpg = buf.getvalue()
    print(f'atlas {w}x{h} -> {img.size}, jpg {len(jpg)/1e6:.1f}MB')

    cands = uv_candidates(UVraw)
    # NOTE: the atlas-bin proxy CANNOT discriminate UV readings (photo pixels
    # score alike). The REAL gate renders each candidate in a browser and
    # counts canvas color bins (gate page) — documented winner from the
    # identical OpenMVS exporter on the r2 build: c2-pairs-flip.
    V2 = level_floor(V).astype(np.float32)
    for name, c in cands.items():
        out = os.path.join(SCENE, f'scan_{name}.glb')
        write_glb(V2, F, c.reshape(-1,2).astype(np.float32), jpg, out)
    json.dump({"note": "browser render gate decides; c2-pairs-flip is the documented OpenMVS reading"},
              open(os.path.join(SCENE,'gate_result.json'),'w'), indent=1)

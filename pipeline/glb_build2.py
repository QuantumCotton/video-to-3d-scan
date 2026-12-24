#!/usr/bin/env python3
"""Hand-built GLB from an OpenMVS textured mesh (per-corner UV law).

v2: TILED atlas support — TextureMesh emitted 4 atlas tiles with a per-face
`texnumber` property; the GLB gets one primitive per tile with its own texture.
Header-driven PLY parse, RANSAC floor leveling, per-corner UV expansion with
12-bit quantized dedupe, 4 UV readings as candidate GLBs (browser gate picks).
Run AFTER geometry: /usr/bin/python3 glb_build2.py
"""
import numpy as np, struct, json, os, sys, io
from PIL import Image

RUN = os.environ.get('SCAN_DIR', '.')   # workspace that holds scene/
SCENE = os.path.join(RUN, 'scene')
MAX_ATLAS = 2048          # per tile (4 tiles ≈ 8192 effective — 2× the v76 density)

def parse_ply(path):
    comments = []
    with open(path, 'rb') as f:
        header = []
        while True:
            line = f.readline().decode('ascii', 'ignore').strip()
            header.append(line)
            if line == 'end_header':
                break
            if line.startswith('comment TextureFile'):
                comments.append(line.split()[-1])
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
        has_texnum = any(p[0] == 'scalar' and p[2] == 'texnumber' for p in props)
        if name == 'vertex':
            rec = np.dtype([(p[2], '<'+TYPES[p[1]]) for p in props if p[0] == 'scalar'])
            arr = np.frombuffer(data, dtype=rec, count=count, offset=off)
            off += rec.itemsize * count
            out['vertex'] = arr
        elif name == 'face':
            faces = np.empty((count, 3), np.uint32)
            fuv = np.empty((count, 6), np.float32) if has_tc else None
            fnum = np.empty(count, np.int32) if has_texnum else None
            for i in range(count):
                n = data[off]; off += 1
                idx = struct.unpack_from('<' + 'I'*n, data, off); off += 4*n
                faces[i] = idx[:3]
                if has_tc:
                    m = data[off]; off += 1
                    tc = struct.unpack_from('<' + 'f'*m, data, off); off += 4*m
                    take = min(m, 6)
                    fuv[i, :take] = tc[:take]
                if has_texnum:
                    fnum[i] = struct.unpack_from('<i', data, off)[0]; off += 4
            out['faces'] = faces
            if has_tc: out['face_uv'] = fuv
            if has_texnum: out['face_texnum'] = fnum
        else:
            size = struct.calcsize('<' + ''.join(TYPES[p[1]] for p in props if p[0] == 'scalar'))
            off += size * count
    out['texture_files'] = comments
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

def uv_candidates(uv):
    p = uv.reshape(-1, 3, 2)
    t = uv.reshape(-1, 2, 3).transpose(0,2,1)
    fl = lambda a: a*np.array([1,-1],np.float32)+np.array([0,1],np.float32)
    return {'c1-pairs': p, 'c2-pairs-flip': fl(p), 'c3-trans': t, 'c4-trans-flip': fl(t)}

def load_tiles(texture_files):
    tiles = []
    for name in texture_files:
        p = os.path.join(SCENE, name)
        if not os.path.exists(p): continue
        img = Image.open(p).convert('RGB')
        w, h = img.size
        sc = min(1.0, MAX_ATLAS/max(w,h))
        if sc < 1.0: img = img.resize((int(w*sc), int(h*sc)), Image.LANCZOS)
        buf = io.BytesIO(); img.save(buf, 'JPEG', quality=82, optimize=True)
        tiles.append({'img': img, 'jpg': buf.getvalue()})
        print(f'tile {name}: {w}x{h} -> {img.size}, jpg {len(buf.getvalue())/1e6:.2f}MB')
    return tiles

def write_glb_multitile(V, F, UV, texnum, tiles, path, uv_bits=12):
    """One primitive per atlas tile; shared dedupe pool keyed on (pos,uv,tile)."""
    q = (1 << uv_bits) - 1
    UVq = np.round(UV * q) / q
    tn = np.repeat(texnum.astype(np.float32), 3)   # per-face -> per-corner
    data = np.hstack([V[F.reshape(-1)], UVq, tn.reshape(-1,1)]).astype(np.float32)  # (pos3,uv2,tile)
    void_dt = np.dtype((np.void, data.dtype.itemsize * 6))
    flat = np.ascontiguousarray(data).view(void_dt).ravel()
    uniq, first = np.unique(flat, return_index=True)
    order = np.argsort(uniq)
    remap = order[np.searchsorted(uniq[order], flat)].astype(np.uint32)
    # np.unique() returns the unique rows value-sorted, and `first` holds each one's first-occurrence index in that
    # same order — the pool must keep that order for `remap` to point at the right row. (An earlier version sorted
    # those indices instead, which permuted the pool and scrambled every triangle — see tools/check_converter.py.)
    VU = data[first]
    print(f'corners {len(flat)} -> unique {len(VU)} | tris {len(F)}')

    pos = np.ascontiguousarray(VU[:, :3]); uvv = np.ascontiguousarray(VU[:, 3:5])
    tiles_v = VU[:, 5].astype(np.int32)
    vb, ub = pos.tobytes(), uvv.tobytes()
    bin_chunks = [vb, ub]
    views = [{"buffer":0,"byteOffset":0, "byteLength":len(vb), "target":34962},
             {"buffer":0,"byteOffset":len(vb), "byteLength":len(ub), "target":34962}]
    off = len(vb) + len(ub)
    accessors = [
        {"bufferView":0,"componentType":5126,"count":len(pos),"type":"VEC3",
         "min":pos.min(0).tolist(),"max":pos.max(0).tolist()},
        {"bufferView":1,"componentType":5126,"count":len(uvv),"type":"VEC2"},
    ]
    prims, mats, texs, imgs = [], [], [], []
    sams = [{"magFilter":9729,"minFilter":9987,"wrapS":33071,"wrapT":33071}]
    for t in range(len(tiles)):
        sel = (tiles_v == t)
        tri_sel = sel[remap]                   # per-corner tile flag: index the unique pool, not the PLY vertices
                                                # (an earlier version indexed with the PLY vertex indices, which drew
                                                # most triangles in the wrong texture tile, many of them twice)
        tri_mask = tri_sel.reshape(-1,3).any(axis=1)
        idx = remap.reshape(-1,3)[tri_mask]
        if len(idx) == 0: continue
        ib = np.ascontiguousarray(idx).tobytes()
        views.append({"buffer":0,"byteOffset":off,"byteLength":len(ib),"target":34963})
        accessors.append({"bufferView":len(views)-1,"componentType":5125,
                          "count":idx.size,"type":"SCALAR","min":[0],"max":[int(idx.max())]})
        bin_chunks.append(ib); off += len(ib)
        jpg = tiles[t]['jpg']
        views.append({"buffer":0,"byteOffset":off,"byteLength":len(jpg)})
        imgs.append({"bufferView":len(views)-1,"mimeType":"image/jpeg"})
        bin_chunks.append(jpg); off += len(jpg)
        mats.append({"name":f"tile{t}","pbrMetallicRoughness":{
            "baseColorTexture":{"index":t},"metallicFactor":0.0,"roughnessFactor":0.9}})
        texs.append({"source":t,"sampler":0})
        prims.append({"attributes":{"POSITION":0,"TEXCOORD_0":1},
                      "indices":2+t,"material":t})
    bin_buf = b''.join(bin_chunks)
    gltf = {
      "asset": {"version":"2.0", "generator":"handbuilt-glb-multitile"},
      "scene": 0, "scenes":[{"nodes":[0]}],
      "nodes":[{"mesh":0,"name":"scan"}],
      "meshes":[{"primitives":prims}],
      "materials":mats, "textures":texs, "samplers":sams, "images":imgs,
      "buffers":[{"byteLength":len(bin_buf)}],
      "bufferViews":views, "accessors":accessors,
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
    print(f'GLB OK {path}: {os.path.getsize(path)/1e6:.1f}MB, {len(prims)} tiles')

if __name__ == '__main__':
    ply = sys.argv[1] if len(sys.argv) > 1 else None
    if not ply:
        for cand in ['scene_textured_small.ply','scene_textured.ply']:
            p = os.path.join(SCENE, cand)
            if os.path.exists(p): ply = p; break
    if not ply: print('no textured PLY yet'); sys.exit(1)
    print('parsing', ply)
    mesh = parse_ply(ply)
    V = np.stack([mesh['vertex']['x'], mesh['vertex']['y'], mesh['vertex']['z']], 1).astype(np.float32)
    F = mesh['faces']
    if 'face_uv' not in mesh:
        print('FATAL: no per-corner texcoords in PLY'); sys.exit(1)
    UVraw = mesh['face_uv']
    texnum = mesh.get('face_texnum', np.zeros(len(F), np.int32))
    ntiles = int(texnum.max()) + 1 if len(texnum) else 1
    print(f'verts {len(V)} tris {len(F)} tiles {ntiles}')
    tiles = load_tiles(mesh.get('texture_files', []))
    assert len(tiles) >= ntiles, f'{len(tiles)} tiles loaded but mesh references {ntiles}'

    cands = uv_candidates(UVraw)
    V2 = level_floor(V).astype(np.float32)
    suffix = '_small' if 'small' in ply else ''
    for name, c in cands.items():
        out = os.path.join(SCENE, f'scan{suffix}_{name}.glb')
        write_glb_multitile(V2, F, c.reshape(-1,2).astype(np.float32), texnum, tiles, out)
    json.dump({"note":"browser render gate decides; c2-pairs-flip is the documented OpenMVS reading"},
              open(os.path.join(SCENE,'gate_result.json'),'w'), indent=1)

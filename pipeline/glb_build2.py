#!/usr/bin/env python3
"""Build a GLB from an OpenMVS textured mesh (a PLY that carries texture coordinates for every corner).

Steps, in order
  1. read the newest *textured*.ply in the scene folder (or the file you name)
  2. level the model on its dominant plane
  3. stand it the right way up: the ground is the busiest horizontal level, and it goes at the bottom
  4. drop what lies beneath the ground (nothing real is there), and above a ceiling where the scene has one
  5. keep the main surface and anything close to it; drop fragments that lie far away
  6. centre it, so a viewer that frames the bounding box frames the scene and nothing else
  7. write one GLB: a primitive per atlas tile over a shared vertex pool, every chunk 4-byte aligned

Texture coordinates. OpenMVS stores six numbers per face: u and v for each of the three corners, origin at the
bottom-left. glTF wants the origin at the top-left, so v is flipped. That reading is measured, not guessed:
tools/uv_pick.py scores every possible reading against the atlas itself, and this one puts no triangle on the
atlas filler colour.

usage:  SCAN_DIR=/path/to/workspace glb_build2.py            (reads SCAN_DIR/scene/)
        glb_build2.py [mesh.ply] [--atlas 2048] [--keep-all] [--no-upright] [--out scan.glb]
Needs numpy and Pillow. tools/tidy_glb.py applies steps 3-6 to a GLB that already exists.
Limits, stated: the ground test assumes no ceiling carries more detail than the ground (--no-upright if it does);
the top is only cut where a real horizontal ceiling is found, so an outdoor scene keeps its upper walls."""
import numpy as np, struct, json, os, sys, io, argparse
from PIL import Image

RUN = os.environ.get('SCAN_DIR', '.')   # workspace that holds scene/
SCENE = os.path.join(RUN, 'scene')

def find_textured_ply(scene):
    """The newest textured mesh in the scene folder. OpenMVS names its output <prefix>_textured.ply, and later
    re-runs <prefix>_textured_v2.ply, _v3, ... — a fixed file name silently skipped every re-run, so newest wins."""
    cands = [f for f in os.listdir(scene) if f.endswith('.ply') and 'textured' in f.lower()] if os.path.isdir(scene) else []
    if not cands:
        return None
    cands.sort(key=lambda f: os.path.getmtime(os.path.join(scene, f)), reverse=True)
    return os.path.join(scene, cands[0])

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
    """Rotate the model so its dominant plane is horizontal. Rotation only — no translation, no mirroring."""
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
    return V @ R.T

def _levels(T, flat, y0, y1):
    """Triangle counts per horizontal level (a hundred levels over the model's height)."""
    step = max(1e-9, (y1 - y0) / 100.0)
    h, edges = np.histogram(T.mean(1)[flat, 1], bins=np.arange(y0, y1 + step / 2, step))
    return h, (edges[:-1] + edges[1:]) / 2

def upright(V, F):
    """Stand the model on its ground. Levelling picks a plane but cannot tell ground from ceiling. The ground is the
    single busiest horizontal level — a floor, a deck or a patio carries far more detail than a plain ceiling — so
    whichever end of the model holds the busier level is the ground. Mirror the model if that end is on top.
    Returns (V, mirrored, busiest level in the top quarter, busiest level in the bottom quarter).
    Mirroring reverses the triangle winding — the caller swaps two corners to restore it.
    A scene whose ceiling is busier than its floor needs --no-upright."""
    T = V[F]
    n = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0])
    flat = np.abs(n[:, 1]) > 0.8 * np.linalg.norm(n, axis=1)
    y = T.mean(1)[:, 1]
    y0, y1 = float(y.min()), float(y.max())
    if not flat.any():
        return V, False, 0, 0
    h, mid = _levels(T, flat, y0, y1)
    top = mid >= y0 + 0.75 * (y1 - y0)
    bottom = mid <= y0 + 0.25 * (y1 - y0)
    tp = int(h[top].max()) if top.any() else 0
    bp = int(h[bottom].max()) if bottom.any() else 0
    if tp > bp:
        return V * np.array([1, -1, 1], V.dtype), True, tp, bp
    return V, False, tp, bp

def between_floor_and_ceiling(V, F, tol=0.15, ceiling_share=0.25):
    """Nothing real lies below the ground, so everything under it is dropped: a glossy or wet surface gives a
    reconstruction a second surface beneath itself — sometimes a thin underside, sometimes a mirrored copy of what
    stands on it. The ground is the height where near-horizontal triangles pile up most; where a surface and its
    mirror are equally busy, the one nearer the walls is the ground.
    The top is only cut where there is genuinely a ceiling: a horizontal level on the far side of the walls carrying
    at least `ceiling_share` of the ground's triangle count. An outdoor scene has none, and its upper walls are real.
    Returns (mask, report); the mask keeps everything between the two levels. Works with the model either way up."""
    T = V[F]
    n = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0])
    flat = np.abs(n[:, 1]) > 0.8 * np.linalg.norm(n, axis=1)
    y = T.mean(1)[:, 1]
    y0, y1 = float(y.min()), float(y.max())
    if flat.sum() < 50:
        return np.ones(len(F), bool), None
    h, mid = _levels(T, flat, y0, y1)
    if h.sum() < 50:
        return np.ones(len(F), bool), None
    ymid = float(np.median(y[~flat])) if (~flat).any() else float(mid[h.argmax()])   # where the walls are
    ties = np.flatnonzero(h == h.max())
    fl = float(mid[ties[np.abs(mid[ties] - ymid).argmin()]])
    side = 1.0 if ymid > fl else -1.0                  # the scene stands on this side of its ground
    far = np.flatnonzero(side * (mid - ymid) > 0)      # slabs beyond the walls, towards the top
    s = side * (y - fl)                                # height above the ground, whichever way up the model is
    cl = None
    if len(far):
        hf = h[far]
        strong = far[hf >= 0.34 * hf.max()]
        cand = strong[np.argmax(side * mid[strong])]
        if h[cand] >= ceiling_share * h.max():
            cl = float(mid[cand])                      # a plain ceiling gives few triangles: take the farthest slab
    keep = s >= -tol                                   # that still carries a third of the busiest slab up there
    if cl is not None:
        keep &= s <= side * (cl - fl) + tol
    return keep, {"floor": round(fl, 2), "ceiling": None if cl is None else round(cl, 2),
                  "dropped": int((~keep).sum()), "total": int(len(F))}

def main_surface(V, F, reach=0.10):
    """Find the room and drop what lies outside it. Returns (mask, report).
    1. Triangles are clustered on a coarse grid. The largest cluster is the main surface, and every cluster within
       `reach` (a fraction of its largest horizontal extent) belongs to the same place — where a floor did not
       reconstruct, one home splits into islands.
    2. The box around that core is the room, and everything outside the box is dropped however it is attached:
       reconstructions leak through windows into stretched sheets that hang off the real walls."""
    cen = V[F].mean(1)
    plo, phi = np.percentile(V, [0.5, 99.5], axis=0)
    T = V[F]
    edge = np.linalg.norm(T - T[:, [1, 2, 0]], axis=2).max(1)          # longest side of every triangle
    # cells about 1% of the scene, but never smaller than a handful of triangles: a cell the size of a triangle
    # shatters a perfectly continuous wall into thousands of fake clusters
    vsz = max(1e-9, 0.01 * float(np.linalg.norm(phi - plo)), 5.0 * float(np.median(edge)))
    origin = plo - 2 * vsz
    dims = tuple(np.maximum(1, np.ceil((phi - plo + 4 * vsz) / vsz).astype(int) + 1))
    c = np.floor((cen - origin) / vsz).astype(np.int64)
    inside = np.all((c >= 0) & (c < np.array(dims)), axis=1)
    lin = np.ravel_multi_index((c[inside, 0], c[inside, 1], c[inside, 2]), dims)
    vox = np.zeros(dims, bool); vox.flat[np.unique(lin)] = True
    label = np.zeros(dims, np.int32)
    lab_tri = np.zeros(len(F), np.int32)               # 0 = off the grid, or not part of the core
    n = 0
    while True:
        rest = np.flatnonzero((vox & (label == 0)).ravel())
        if not len(rest):
            break
        n += 1
        m = np.zeros(dims, bool); m.flat[rest[0]] = True
        while True:
            g = m.copy()                               # face-to-face neighbours only: diagonals would let the
            g[1:] |= m[:-1]; g[:-1] |= m[1:]           # stretched sheets count as part of the room
            g[:, 1:] |= m[:, :-1]; g[:, :-1] |= m[:, 1:]
            g[:, :, 1:] |= m[:, :, :-1]; g[:, :, 1:] |= m[:, :, 1:]
            g &= vox & (label == 0)
            if (g == m).all():
                break
            m = g
        label[m] = n
    lab_tri[inside] = label[c[inside, 0], c[inside, 1], c[inside, 2]]
    counts = np.bincount(lab_tri[inside], minlength=n + 1)
    lo = np.full((n + 1, 3), np.inf); hi = np.full((n + 1, 3), -np.inf)
    np.minimum.at(lo, lab_tri[inside], cen[inside]); np.maximum.at(hi, lab_tri[inside], cen[inside])
    main = int(counts[1:].argmax()) + 1
    main_extent = float(max(hi[main, 0] - lo[main, 0], hi[main, 2] - lo[main, 2]))
    reach_dist = reach * main_extent
    d = np.maximum(0, np.maximum(lo[main] - hi, lo - hi[main]))
    gap = np.linalg.norm(d, axis=1)
    core = np.isin(lab_tri, np.flatnonzero((gap <= reach_dist) & (np.arange(n + 1) >= 1)))
    # the room box is where the core's triangles ARE (1st-99th percentile), not their extremes: one long thin sheet
    # passing near the room would otherwise stretch the box to its far end
    core_c = cen[core]
    pad = max(vsz, 0.02 * main_extent)
    box_lo = np.percentile(core_c, 1.0, axis=0); box_hi = np.percentile(core_c, 99.0, axis=0)
    box_lo[1] = core_c[:, 1].min(); box_hi[1] = core_c[:, 1].max()      # height: keep all of it
    box_lo -= pad; box_hi += pad
    mask = np.all((cen >= box_lo) & (cen <= box_hi), axis=1)
    report = {"clusters": n, "main_triangles": int(counts[main]), "core_triangles": int(core.sum()),
              "kept_clusters": int(core.any() and len(np.unique(lab_tri[core]))), "total_triangles": int(len(F)),
              "kept_triangles": int(mask.sum()),
              "main_extent": [round(float(x), 2) for x in (hi[main] - lo[main])],
              "box": [round(float(x), 2) for x in (box_hi - box_lo)], "reach": round(reach_dist, 2), "voxel": round(vsz, 3)}
    return mask, report

def uv_candidates(uv):
    """Every way the six numbers per face could be read. 'c2-pairs-flip' is the one the atlas confirms."""
    p = uv.reshape(-1, 3, 2)
    t = uv.reshape(-1, 2, 3).transpose(0,2,1)
    fl = lambda a: a*np.array([1,-1],np.float32)+np.array([0,1],np.float32)
    return {'c1-pairs': p, 'c2-pairs-flip': fl(p), 'c3-trans': t, 'c4-trans-flip': fl(t)}

def load_tiles(texture_files, max_atlas=2048):
    tiles = []
    for name in texture_files:
        p = os.path.join(SCENE, name)
        if not os.path.exists(p): continue
        img = Image.open(p).convert('RGB')
        w, h = img.size
        sc = min(1.0, max_atlas/max(w,h))
        if sc < 1.0: img = img.resize((int(w*sc), int(h*sc)), Image.LANCZOS)
        buf = io.BytesIO(); img.save(buf, 'JPEG', quality=82, optimize=True)
        tiles.append({'img': img, 'jpg': buf.getvalue()})
        print(f'tile {name}: {w}x{h} -> {img.size}, jpg {len(buf.getvalue())/1e6:.2f}MB')
    return tiles

def write_glb_multitile(V, F, UV, texnum, tiles, path, uv_bits=12):
    """One primitive per atlas tile that has triangles; shared vertex pool keyed on (position, uv, tile)."""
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
    def pad4():
        # glTF wants every accessor to start on a multiple of its component size (4 bytes here). A JPEG is never
        # padded to 4 bytes, so without this the index buffer that follows it starts misaligned.
        nonlocal off
        pad = (-off) % 4
        if pad:
            bin_chunks.append(b'\0' * pad); off += pad
    for t in range(len(tiles)):
        sel = (tiles_v == t)
        tri_sel = sel[remap]                   # per-corner tile flag: index the unique pool, not the PLY vertices
                                                # (an earlier version indexed with the PLY vertex indices, which drew
                                                # most triangles in the wrong texture tile, many of them twice)
        tri_mask = tri_sel.reshape(-1,3).any(axis=1)
        idx = remap.reshape(-1,3)[tri_mask]
        if len(idx) == 0: continue             # a tile no triangle uses gets no primitive, image, texture or material
        ib = np.ascontiguousarray(idx).tobytes()
        pad4()
        views.append({"buffer":0,"byteOffset":off,"byteLength":len(ib),"target":34963})
        accessors.append({"bufferView":len(views)-1,"componentType":5125,
                          "count":idx.size,"type":"SCALAR","min":[0],"max":[int(idx.max())]})
        bin_chunks.append(ib); off += len(ib)
        # every index is the position of the thing being appended, never the tile number: a skipped tile in the
        # middle would otherwise point later primitives at an accessor, material or image that does not match
        pad4()
        jpg = tiles[t]['jpg']
        views.append({"buffer":0,"byteOffset":off,"byteLength":len(jpg)})
        imgs.append({"bufferView":len(views)-1,"mimeType":"image/jpeg"})
        bin_chunks.append(jpg); off += len(jpg)
        texs.append({"source":len(imgs)-1,"sampler":0})
        mats.append({"name":f"tile{t}","pbrMetallicRoughness":{
            "baseColorTexture":{"index":len(texs)-1},"metallicFactor":0.0,"roughnessFactor":0.9}})
        prims.append({"attributes":{"POSITION":0,"TEXCOORD_0":1},
                      "indices":len(accessors)-1,"material":len(mats)-1,"extras":{"tile":int(t)}})
    pad4()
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
    total = 12 + 8 + len(js) + 8 + len(bin_buf)
    with open(path, 'wb') as f:
        f.write(struct.pack('<III', 0x46546C67, 2, total))
        f.write(struct.pack('<II', len(js), 0x4E4F534A)); f.write(js)
        f.write(struct.pack('<II', len(bin_buf), 0x004E4942)); f.write(bin_buf)
    magic, ver, ln = struct.unpack('<III', open(path,'rb').read(12))
    assert magic == 0x46546C67 and ver == 2 and ln == os.path.getsize(path), 'GLB header invalid'
    print(f'GLB OK {path}: {os.path.getsize(path)/1e6:.1f}MB, {len(prims)} tiles')
    return len(prims)

def build(V, F, UVraw, texnum, tiles, out, keep_all=False, do_upright=True):
    """Steps 2-6 on arrays already in memory (shared by the PLY path and tools/tidy_glb.py).
    UVraw holds one row per triangle: the six numbers u0 v0 u1 v1 u2 v2 in their final orientation."""
    if len(UVraw) != len(F):
        raise ValueError(f'{len(UVraw)} texture rows for {len(F)} triangles')
    if do_upright:
        V, mirrored, top, bottom = upright(V, F)
        print(f'upright: busiest horizontal level — {top:,} triangles in the top quarter, {bottom:,} in the bottom quarter '
              f'-> {"mirrored: the ground was on top" if mirrored else "already the right way up"}')
        if mirrored:
            F = F[:, [0, 2, 1]]
            UVraw = UVraw.reshape(len(F), 3, 2)[:, [0, 2, 1]].reshape(UVraw.shape)
    if not keep_all:
        band, brep = between_floor_and_ceiling(V, F)
        if brep:
            print(f'ground at {brep["floor"]:.2f}, ' + (f'ceiling at {brep["ceiling"]:.2f}' if brep["ceiling"] is not None
                  else 'no ceiling found (nothing cut at the top)') +
                  f': dropped {brep["dropped"]:,} of {brep["total"]:,} triangles '
                  f'({100*brep["dropped"]/max(1,brep["total"]):.1f}%) lying below the ground'
                  + (' or above the ceiling' if brep["ceiling"] is not None else ''))
            F = F[band]; UVraw = UVraw[band]; texnum = texnum[band]
        keep, rep = main_surface(V, F)
        print(f'main surface: {rep["clusters"]} clusters | core {rep["core_triangles"]:,} of {rep["total_triangles"]:,} triangles '
              f'in {rep["kept_clusters"]} clusters (main extent {rep["main_extent"]}, reach {rep["reach"]}) | '
              f'kept everything inside the room box {rep["box"]}: {rep["kept_triangles"]:,} '
              f'({100*rep["kept_triangles"]/max(1,rep["total_triangles"]):.1f}%)')
        F = F[keep]; UVraw = UVraw[keep]; texnum = texnum[keep]
    used = V[F.reshape(-1)]
    lo, hi = used.min(0), used.max(0)
    V = V - np.array([(lo[0]+hi[0])/2, lo[1], (lo[2]+hi[2])/2], V.dtype)
    print(f'extent x {hi[0]-lo[0]:.2f} · height {hi[1]-lo[1]:.2f} · z {hi[2]-lo[2]:.2f}, floor at 0, centred')
    return write_glb_multitile(np.ascontiguousarray(V, dtype=np.float32), F,
                               np.ascontiguousarray(UVraw, dtype=np.float32).reshape(-1, 2), texnum, tiles, out)

if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('ply', nargs='?')
    ap.add_argument('--atlas', type=int, default=2048, help='longest side of each texture tile (default 2048)')
    ap.add_argument('--keep-all', action='store_true', help='drop nothing: keep far fragments and what lies beneath the ground')
    ap.add_argument('--no-upright', action='store_true', help='do not mirror the model to put the floor at the bottom')
    ap.add_argument('--out')
    a = ap.parse_args()
    ply = a.ply or find_textured_ply(SCENE)
    if not ply:
        print('no textured PLY in', SCENE); sys.exit(1)
    print('parsing', ply)
    mesh = parse_ply(ply)
    V = np.stack([mesh['vertex']['x'], mesh['vertex']['y'], mesh['vertex']['z']], 1).astype(np.float32)
    F = mesh['faces'].astype(np.int64)
    if 'face_uv' not in mesh:
        print('FATAL: no per-corner texcoords in PLY'); sys.exit(1)
    texnum = mesh.get('face_texnum', np.zeros(len(F), np.int32))
    ntiles = int(texnum.max()) + 1 if len(texnum) else 1
    print(f'verts {len(V)} tris {len(F)} tiles {ntiles}')
    tiles = load_tiles(mesh.get('texture_files', []), a.atlas)
    assert len(tiles) >= ntiles, f'{len(tiles)} tiles loaded but mesh references {ntiles}'
    out = a.out or os.path.join(SCENE, 'scan.glb')
    build(level_floor(V), F, uv_candidates(mesh['face_uv'])['c2-pairs-flip'].reshape(len(F), 6).astype(np.float32),
          texnum, tiles, out, keep_all=a.keep_all, do_upright=not a.no_upright)

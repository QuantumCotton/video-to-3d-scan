#!/usr/bin/env bash
# Build a phone-weight GLB from a heavy scan GLB: decimate geometry (UV-preserving via
# nearest-vertex transfer), keep JPEG atlases verbatim, drop normals (unlit viewers),
# validate from disk. See docs/phone-delivery.md for the recipe + budgets.
# Usage: SRC=<heavy.glb> DST=<phone.glb> TARGET_TOTAL=350000 bash build_phone_glb.sh
set -e
SRC="${SRC:-scan_full.glb}"
DST="${DST:-scan_phone.glb}"
TARGET_TOTAL="${TARGET_TOTAL:-350000}"
VENV="${HOME}/glbvenv"
if [ ! -x "$VENV/bin/python" ]; then
  python3 -m venv "$VENV"
  "$VENV/bin/pip" install --quiet fast_simplification numpy pillow scipy
fi
# an existing venv skips the bootstrap above — check imports directly and install what's missing
"$VENV/bin/python" -c "import fast_simplification, scipy, numpy, PIL" 2>/dev/null || \
  "$VENV/bin/pip" install --quiet fast_simplification numpy pillow scipy

"$VENV/bin/python" - "$SRC" "$DST" "$TARGET_TOTAL" <<'PYEOF'
import struct, json, io, os, sys
import numpy as np
import fast_simplification
from scipy.spatial import cKDTree
from PIL import Image

SRC, DST, TARGET_TOTAL = sys.argv[1], sys.argv[2], int(sys.argv[3])

def parse_glb(path):
    raw = open(path, 'rb').read()
    off = 12
    jl, _ = struct.unpack_from('<II', raw, off); off += 8
    g = json.loads(raw[off:off+jl]); off += jl
    bl, _ = struct.unpack_from('<II', raw, off); off += 8
    return g, raw[off:off+bl], raw

g, bin_data, raw = parse_glb(SRC)
bvs = g['bufferViews']; accs = g['accessors']
COMP = {5120:('b',1), 5121:('B',1), 5122:('h',2), 5123:('H',2), 5125:('I',4), 5126:('f',4)}
NCOMP = {'SCALAR':1, 'VEC2':2, 'VEC3':3, 'VEC4':4}

def read_accessor(ai):
    a = accs[ai]
    bv = bvs[a['bufferView']]
    fmt, csize = COMP[a['componentType']]
    n = NCOMP[a['type']]
    start = bv.get('byteOffset', 0) + a.get('byteOffset', 0)
    count = a['count']
    arr = np.frombuffer(bin_data[start:start+count*n*csize], dtype=np.dtype(fmt))
    arr = arr.reshape(count, n)
    if a.get('normalized'):
        arr = arr.astype(np.float32) / float(np.iinfo(np.dtype(fmt)).max)
    return arr.astype(np.float32)

total_tris = sum(accs[p['indices']]['count']//3 for m in g['meshes'] for p in m['primitives'])
print(f"source: {total_tris:,} tris")

def receipt(path):
    gg, bd, rr = parse_glb(path)
    aa = gg['accessors']
    tris = sum(aa[p['indices']]['count']//3 for m in gg['meshes'] for p in m['primitives'])
    dec = 0
    for im in gg.get('images', []):
        bv = gg['bufferViews'][im['bufferView']]
        pi = Image.open(io.BytesIO(bd[bv.get('byteOffset',0):bv.get('byteOffset',0)+bv['byteLength']]))
        dec += pi.size[0]*pi.size[1]*4
    print(f"  {os.path.basename(path)}: {len(rr)/1e6:.1f}MB | {tris:,} tris | decoded tex ~{dec/1e6:.0f}MB")
receipt(SRC)

out_bin = bytearray()
new_bvs = []; new_accs = []; new_meshes = []
def push_bv(data):
    pad = (-len(out_bin)) % 4
    out_bin.extend(b'\x00' * pad)
    off = len(out_bin)
    out_bin.extend(data)
    new_bvs.append({'byteOffset': off, 'byteLength': len(data)})
    return len(new_bvs) - 1

def push_acc(data, typ, comp, mn=None, mx=None):
    bvi = push_bv(data.tobytes())
    a = {'bufferView': bvi, 'componentType': comp, 'count': len(data), 'type': typ}
    if mn is not None:
        a['min'] = [round(float(x), 4) for x in mn]
        a['max'] = [round(float(x), 4) for x in mx]
    new_accs.append(a)
    return len(new_accs) - 1

reduction = 1.0 - min(1.0, TARGET_TOTAL / total_tris)
print(f"target_reduction per prim: {reduction:.3f}")
done_tris = 0
for mesh in g['meshes']:
    prims = []
    for pr in mesh['primitives']:
        pos = read_accessor(pr['attributes']['POSITION'])
        uv = read_accessor(pr['attributes']['TEXCOORD_0'])
        idx = read_accessor(pr['indices']).astype(np.int64).ravel()
        f0 = len(idx)//3
        target = max(10_000, int(f0 * TARGET_TOTAL / total_tris))
        scale = min(1.0, target / f0)
        v2, f2 = fast_simplification.simplify(pos, idx.reshape(-1, 3).astype(np.uint32), target_reduction=1.0-scale)
        _, nearest = cKDTree(pos).query(np.asarray(v2, dtype=np.float64), k=1)
        uv2 = uv[nearest]
        i2 = f2.astype(np.uint32).ravel()
        done_tris += len(f2)
        mn, mx = v2.min(axis=0), v2.max(axis=0)
        ai = push_acc(i2, 'SCALAR', 5125)
        ap = push_acc(v2.astype(np.float32), 'VEC3', 5126, mn, mx)
        au = push_acc(uv2.astype(np.float32), 'VEC2', 5126)
        prims.append({'attributes': {'POSITION': ap, 'TEXCOORD_0': au},
                      'indices': ai, 'material': pr.get('material', 0), 'mode': 4})
        print(f"  prim: {f0:,} -> {len(f2):,} tris | verts {len(pos):,} -> {len(v2):,}")
    new_meshes.append({'primitives': prims})

g2 = {}
for k, v in g.items():
    if k in ('meshes', 'accessors', 'bufferViews', 'buffers'):
        continue
    g2[k] = v
# re-pack image atlases into the new BIN (original bytes, new bufferViews) — skipping this
# leaves images pointing at garbage and validation dies with UnidentifiedImageError
for im in g.get('images', []):
    obv = bvs[im['bufferView']]
    blob = bin_data[obv.get('byteOffset', 0): obv.get('byteOffset', 0) + obv['byteLength']]
    im['bufferView'] = push_bv(blob)
g2['meshes'] = new_meshes
g2['accessors'] = new_accs
g2['bufferViews'] = new_bvs
g2['buffers'] = [{'byteLength': len(out_bin)}]

gj = json.dumps(g2, separators=(',',':')).encode(); gj += b' ' * ((-len(gj)) % 4)
out_bin_final = bytes(out_bin) + b'\x00' * ((-len(out_bin)) % 4)
out = bytearray()
out += struct.pack('<III', 0x46546C67, 2, 12+8+len(gj)+8+len(out_bin_final))
out += struct.pack('<II', len(gj), 0x4E4F534A); out += gj
out += struct.pack('<II', len(out_bin_final), 0x004E4942); out += out_bin_final
open(DST, 'wb').write(out)
print(f"WROTE {DST}: {len(out)/1e6:.1f}MB | {done_tris:,} tris (was {total_tris:,})")

# validate from disk: re-parse written file, ranges, atlas decodes, uv present
g3, b3, raw3 = parse_glb(DST)
a3 = g3['accessors']; bv3 = g3['bufferViews']
tris3 = sum(a3[p['indices']]['count']//3 for m in g3['meshes'] for p in m['primitives'])
assert tris3 == done_tris, "tri count mismatch after write"
for m in g3['meshes']:
    for p in m['primitives']:
        for k, ai in p['attributes'].items():
            assert a3[ai]['bufferView'] < len(bv3), f"attr bv out of range: {k}"
        assert a3[p['indices']]['bufferView'] < len(bv3), "index bv out of range"
        assert 'TEXCOORD_0' in p['attributes'], "uv lost"
for im in g3.get('images', []):
    bv = bv3[im['bufferView']]
    Image.open(io.BytesIO(b3[bv['byteOffset']: bv['byteOffset']+bv['byteLength']])).verify()
print(f"VALIDATION OK: {tris3:,} tris | uv all present | {len(g3.get('images', []))} atlases decode | {len(raw3)/1e6:.1f}MB")
PYEOF

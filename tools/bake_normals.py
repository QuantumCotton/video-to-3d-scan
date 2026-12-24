#!/usr/bin/env python3
"""Bake smooth vertex normals into the v77 GLB -> new variant backyard_v77_full.glb.
Never overwrites shipped files. Adds one NORMAL accessor shared by all primitives."""
import struct, json, sys
import numpy as np

SRC = sys.argv[1] if len(sys.argv) > 1 else 'scan_phone.glb'
DST = sys.argv[2] if len(sys.argv) > 2 else 'scan_with_normals.glb'

data = open(SRC, 'rb').read()
magic, ver, _ = struct.unpack('<III', data[:12])
assert magic == 0x46546C67
jlen, jtype = struct.unpack('<II', data[12:20])
js = json.loads(data[20:20+jlen])
bin_hdr = 20 + jlen
blen, btype = struct.unpack('<II', data[bin_hdr:bin_hdr+8])
bin_data = data[bin_hdr+8:bin_hdr+8+blen]
assert len(bin_data) == blen

def read_acc_from(binblob, acc):
    bv = js['bufferViews'][acc['bufferView']]
    off = bv.get('byteOffset', 0) + acc.get('byteOffset', 0)
    fmt = {5126: 'f4', 5123: 'u2', 5125: 'u4', 5121: 'u1'}[acc['componentType']]
    nc = {'VEC3': 3, 'VEC2': 2, 'SCALAR': 1}[acc['type']]
    return np.frombuffer(binblob, dtype=fmt, count=acc['count']*nc, offset=off).reshape(acc['count'], nc)

mesh = js['meshes'][0]
pos = read_acc_from(bin_data, js['accessors'][mesh['primitives'][0]['attributes']['POSITION']]).astype(np.float64)
nverts = len(pos)
normals = np.zeros((nverts, 3), dtype=np.float64)

for p in mesh['primitives']:
    idx = read_acc_from(bin_data, js['accessors'][p['indices']]).astype(np.int64).reshape(-1, 3)
    v0, v1, v2 = pos[idx[:, 0]], pos[idx[:, 1]], pos[idx[:, 2]]
    fn = np.cross(v1 - v0, v2 - v0)  # face normals (area-weighted by magnitude)
    # accumulate each face normal onto its 3 corners
    for k in range(3):
        np.add.at(normals, idx[:, k], fn)

lens = np.linalg.norm(normals, axis=1)
good = lens > 1e-12
out = np.zeros((nverts, 3), dtype=np.float32)
out[good] = (normals[good] / lens[good, None]).astype(np.float32)
print(f"normals baked: {nverts:,} verts; {good.sum():,} non-degenerate ({100*good.mean():.1f}%)")

# append to bin (4-byte aligned; float32 keeps alignment naturally)
pad = (-len(bin_data)) % 4
new_bin = bin_data + b'\x00' * pad
n_off = len(new_bin)
n_bytes = out.astype('<f4').tobytes()
new_bin += n_bytes

nv_idx = len(js['bufferViews'])
js['bufferViews'].append({'buffer': 0, 'byteOffset': n_off, 'byteLength': len(n_bytes), 'target': 34962})
na_idx = len(js['accessors'])
js['accessors'].append({
    'bufferView': nv_idx, 'componentType': 5126, 'count': nverts, 'type': 'VEC3',
    'min': out.min(0).tolist(), 'max': out.max(0).tolist(),
})
for p in mesh['primitives']:
    p['attributes']['NORMAL'] = na_idx
# CRITICAL: the bin chunk grew — the declared buffer length must cover the appended normals
js['buffers'][0]['byteLength'] = len(new_bin)

js_out = json.dumps(js, separators=(',', ':'), allow_nan=False).encode('utf-8')
jpad = (-len(js_out)) % 4
js_out += b' ' * jpad
binpad = (-len(new_bin)) % 4
new_bin += b'\x00' * binpad
total = 12 + 8 + len(js_out) + 8 + len(new_bin)
glb = struct.pack('<III', 0x46546C67, 2, total)
glb += struct.pack('<II', len(js_out), 0x4E4F534A)
glb += js_out
glb += struct.pack('<II', len(new_bin), 0x004E4942)
glb += new_bin
open(DST, 'wb').write(glb)
print(f"wrote {DST}: {len(glb):,} bytes (+{len(glb)-len(data):,})")

# self-check: re-parse and verify NORMAL accessor + no NaN
d2 = open(DST, 'rb').read()
m2, v2, t2 = struct.unpack('<III', d2[:12])
jl2, _ = struct.unpack('<II', d2[12:20])
j2 = json.loads(d2[20:20+jl2])
for p in j2['meshes'][0]['primitives']:
    assert 'NORMAL' in p['attributes'], "NORMAL missing!"
raw = json.dumps(j2)
assert 'NaN' not in raw and 'Infinity' not in raw
print("self-check: NORMAL present in all prims, JSON clean ✓")

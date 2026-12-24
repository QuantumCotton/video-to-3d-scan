#!/usr/bin/env python3
"""Stride-thin a GLB for phone delivery: keep every Nth triangle, leave all other
buffers untouched, append new index bufferViews. Validated phone lane — a stride-4
build (263K tris from a 1.05M-tri source) completed load+parse+draw on an iPhone.

Usage: thin_glb.py <src.glb> <dst.glb> [stride=4]

Notes:
- Vertex/UV/normal/texture buffers are NOT touched — same UV-seam smear risk as any
  decimation if stride ever skips chart boundaries; on textured outdoor captures the
  smear was not visible on a phone screen. Verify with an edge-stat + vision pass.
- Appends index data to the bin chunk and updates buffers[0].byteLength (the classic
  forgotten field — GLTFLoader fails while python re-parsers pass).
- Keeps the original index bufferViews in the file (unreferenced, ~3MB waste) —
  harmless; strip only if bandwidth matters.
"""
import struct, json, sys
import numpy as np

SRC = sys.argv[1]
DST = sys.argv[2]
STRIDE = int(sys.argv[3]) if len(sys.argv) > 3 else 4

data = open(SRC, 'rb').read()
clen, _ = struct.unpack('<II', data[12:20])
js = json.loads(data[20:20+clen])
bin0 = 20 + clen
blen = struct.unpack('<II', data[bin0:bin0+8])[0]
bin_data = bytearray(data[bin0+8:bin0+8+blen])

for mesh in js.get('meshes', []):
    for p in mesh['primitives']:
        acc = js['accessors'][p['indices']]
        bv = js['bufferViews'][acc['bufferView']]
        off = bv.get('byteOffset', 0) + acc.get('byteOffset', 0)
        fmt = {5126: 'f4', 5123: 'u2', 5125: 'u4', 5121: 'u1'}[acc['componentType']]
        idx = np.frombuffer(bytes(bin_data), dtype=fmt, count=acc['count'], offset=off).astype(np.int64)
        thin = idx.reshape(-1, 3)[::STRIDE].reshape(-1)
        out_fmt = '<u4' if acc['componentType'] == 5125 else '<u2'
        thin_bytes = thin.astype(out_fmt).tobytes()
        bin_data += b'\x00' * ((-len(bin_data)) % 4)
        n_off = len(bin_data)
        bin_data += thin_bytes
        nv = len(js['bufferViews'])
        js['bufferViews'].append({'buffer': 0, 'byteOffset': n_off, 'byteLength': len(thin_bytes), 'target': 34963})
        na = len(js['accessors'])
        js['accessors'].append({'bufferView': nv, 'componentType': acc['componentType'], 'count': len(thin), 'type': 'SCALAR'})
        p['indices'] = na

js['buffers'][0]['byteLength'] = len(bin_data)
tris = sum(js['accessors'][p['indices']]['count'] // 3 for m in js['meshes'] for p in m['primitives'])
jo = json.dumps(js, separators=(',', ':'), allow_nan=False).encode()
jo += b' ' * ((-len(jo)) % 4)
bin_data += b'\x00' * ((-len(bin_data)) % 4)
total = 12 + 8 + len(jo) + 8 + len(bin_data)
glb = struct.pack('<III', 0x46546C67, 2, total) + struct.pack('<II', len(jo), 0x4E4F534A) + jo + struct.pack('<II', len(bin_data), 0x004E4942) + bytes(bin_data)
open(DST, 'wb').write(glb)
print(f'wrote {DST}: {len(glb):,} bytes, {tris:,} tris (stride {STRIDE})')

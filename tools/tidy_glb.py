#!/usr/bin/env python3
"""Stand a GLB the right way up, drop what lies beneath its ground and far-away fragments, and centre it — on a
model that already exists.

For GLBs built before pipeline/glb_build2.py learned to do this itself (steps 3-6 of its header). Nothing else
changes: a triangle that is kept keeps its texture coordinates and its atlas image byte for byte, and its position
up to one mirror and one shift. It uses the converter's own functions, so both paths behave identically.

usage: tidy_glb.py <model.glb> <out.glb> [--keep-all] [--no-upright]
needs numpy and Pillow. Verify the result with:  check_converter.py --glb <out.glb>   and   render_room.py <out.glb> <prefix>"""
import argparse, importlib.util, json, os, struct, sys
import numpy as np

here = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("glb_build2", os.path.join(here, os.pardir, "pipeline", "glb_build2.py"))
conv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(conv)


def read(path):
    b = open(path, "rb").read()
    if struct.unpack_from("<I", b, 0)[0] != 0x46546C67:
        sys.exit(f"tidy_glb: {path} is not a GLB")
    jl, _ = struct.unpack_from("<II", b, 12)
    js = json.loads(b[20:20 + jl])
    bl, _ = struct.unpack_from("<II", b, 20 + jl)
    return js, b[28 + jl:28 + jl + bl]


def acc(js, buf, i):
    a = js["accessors"][i]
    v = js["bufferViews"][a["bufferView"]]
    fmt = {5126: "<f4", 5123: "<u2", 5125: "<u4", 5121: "<u1"}[a["componentType"]]
    nc = {"SCALAR": 1, "VEC2": 2, "VEC3": 3}[a["type"]]
    o = v.get("byteOffset", 0) + a.get("byteOffset", 0)
    return np.frombuffer(buf, dtype=fmt, count=a["count"] * nc, offset=o).reshape(a["count"], nc)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("model")
    ap.add_argument("out")
    ap.add_argument("--keep-all", action="store_true", help="drop nothing: keep far fragments and what lies beneath the ground")
    ap.add_argument("--no-upright", action="store_true", help="do not mirror the model to put the ground at the bottom")
    a = ap.parse_args()
    js, buf = read(a.model)
    prims = js["meshes"][0]["primitives"]
    pos = acc(js, buf, prims[0]["attributes"]["POSITION"]).astype(np.float64)
    F, UV, tile, tiles = [], [], [], {}
    for p in prims:
        idx = acc(js, buf, p["indices"]).astype(np.int64).reshape(-1, 3)
        if "TEXCOORD_0" not in p["attributes"]:
            sys.exit("tidy_glb: the model has no texture coordinates")
        uv = acc(js, buf, p["attributes"]["TEXCOORD_0"]).astype(np.float64)[idx].reshape(len(idx), 6)
        mat = js["materials"][p["material"]]
        tex = js["textures"][mat["pbrMetallicRoughness"]["baseColorTexture"]["index"]]
        img = js["images"][tex["source"]]
        view = js["bufferViews"][img["bufferView"]]
        off = view.get("byteOffset", 0)
        t = int(p.get("extras", {}).get("tile", p["material"]))
        tiles[t] = {"jpg": bytes(buf[off:off + view["byteLength"]])}
        F.append(idx); UV.append(uv); tile.append(np.full(len(idx), t, np.int32))
    F = np.concatenate(F); UV = np.concatenate(UV); tile = np.concatenate(tile)
    print(f"{os.path.basename(a.model)}: {len(pos):,} vertices, {len(F):,} triangles, {len(tiles)} atlas tiles in use")
    conv.build(pos, F, UV, tile, [tiles.get(k) for k in range(max(tiles) + 1)], a.out,
               keep_all=a.keep_all, do_upright=not a.no_upright)
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Check pipeline/glb_build2.py (PLY -> GLB) for triangle-connectivity damage.

Default: builds a small synthetic grid with two texture tiles, runs the converter's own
write_glb_multitile() on it, reads the GLB back and compares it with the input.

  python3 check_converter.py pipeline/glb_build2.py
  python3 check_converter.py pipeline/glb_build2.py --show-original     # also replay the two earlier versions of the code
  SCAN_DIR=/path/to/workspace python3 check_converter.py pipeline/glb_build2.py --ply scene/scene_textured.ply --out /tmp/chk
                                                                        # same checks on a real scan (needs Pillow + the atlas images)

Exit code 0 only if the converter AS WRITTEN passes every check:
  every output triangle is a real input triangle, every input triangle appears exactly once,
  each texture tile holds exactly the triangles the mesh assigns to it, no long-edge "spike" triangles.

No third-party packages except numpy (and Pillow for --ply)."""
import argparse, json, os, struct, sys, time, types
import numpy as np

A_FIX = "VU = data[first]"
A_ORIG = "VU = data[np.sort(first)]"
B_FIX = "tri_sel = sel[remap]"
B_ORIG = "tri_sel = sel[F.reshape(-1)]"
LONG_EDGE = 0.15


def variants(src):
    if src.count(A_FIX) + src.count(A_ORIG) != 1:
        sys.exit("check_converter: could not find the vertex-pool line in the converter")
    base = src.replace(A_FIX, A_ORIG)
    has_b = base.count(B_FIX) + base.count(B_ORIG) == 1
    base = base.replace(B_FIX, B_ORIG)
    return base, has_b


def source_for(base, has_b, level):
    s = base
    if level >= 1:
        s = s.replace(A_ORIG, A_FIX)
    if level >= 2 and has_b:
        s = s.replace(B_ORIG, B_FIX)
    return s


def load(source, need_pillow):
    if not need_pillow:
        sys.modules["PIL"] = types.SimpleNamespace(Image=object)   # only load_tiles() uses it
    ns = {"__name__": "converter_under_test"}
    exec(compile(source, "converter_under_test", "exec"), ns)
    return ns


def synthetic(nx=60, ny=40, s=0.1):
    V = np.array([[i * s, j * s, 0.0] for j in range(ny) for i in range(nx)], np.float32)
    F, tex = [], []
    for j in range(ny - 1):
        for i in range(nx - 1):
            a = j * nx + i
            F += [[a, a + 1, a + nx + 1], [a, a + nx + 1, a + nx]]
            tex += [(i + j) % 2] * 2
    UV = V[np.array(F).reshape(-1)][:, :2].copy()
    tiles = [{"jpg": b"\xff\xd8\xff\xe0" + bytes(61)}] * 2
    return V, np.array(F, np.int64), UV, np.array(tex, np.int32), tiles


def read_glb(path):
    b = open(path, "rb").read()
    if struct.unpack_from("<I", b, 0)[0] != 0x46546C67:
        sys.exit(f"check_converter: {path} is not a GLB")
    jl, _ = struct.unpack_from("<II", b, 12)
    js = json.loads(b[20:20 + jl])
    bl, _ = struct.unpack_from("<II", b, 20 + jl)
    buf = b[28 + jl:28 + jl + bl]

    def view(i):
        v = js["bufferViews"][i]
        o = v.get("byteOffset", 0)
        return buf[o:o + v["byteLength"]]

    pos = np.frombuffer(view(0), "<f4").reshape(-1, 3)
    parts = [np.frombuffer(view(a["bufferView"]), "<u4").reshape(-1, 3).astype(np.int64)
             for a in js["accessors"] if a.get("componentType") == 5125]
    return pos, parts


def keys(tri):
    r = np.ascontiguousarray(np.sort(np.round(tri, 4).astype(np.float32), axis=1)).reshape(-1, 9)
    return r.view(np.dtype((np.void, 36))).ravel().tolist()


def evaluate(ns, V2, F, uv, tn, tiles, path, ref_keys, span):
    ns["write_glb_multitile"](V2, F, uv, tn, tiles, path)
    pos, parts = read_glb(path)
    tri = pos[np.concatenate(parts)]
    e = np.stack([np.linalg.norm(tri[:, 0] - tri[:, 1], axis=1),
                  np.linalg.norm(tri[:, 1] - tri[:, 2], axis=1),
                  np.linalg.norm(tri[:, 2] - tri[:, 0], axis=1)], 1).max(1)
    out_keys = keys(tri)
    want = [int((tn == t).sum()) for t in range(len(tiles))]
    got = [len(p) for p in parts]
    return {
        "per_tile": got, "want": want, "total": sum(got), "faces": len(F),
        "real": 100.0 * sum(k in ref_keys for k in out_keys) / max(1, len(out_keys)),
        "distinct": 100.0 * len(set(out_keys) & ref_keys) / len(F),
        "long": 100.0 * float((e > LONG_EDGE * span).mean()),
        "median": 100.0 * float(np.median(e)) / span,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("converter")
    ap.add_argument("--ply")
    ap.add_argument("--out", default="/tmp/check_converter")
    ap.add_argument("--show-original", action="store_true")
    a = ap.parse_args()
    src = open(a.converter).read()
    base, has_b = variants(src)
    fixed_level = 2 if has_b else 1
    written_level = 2 if (has_b and B_FIX in src) else (1 if A_FIX in src else 0)
    levels = set()
    if a.show_original:
        levels.update(range(fixed_level + 1))
    levels.add(written_level)
    levels = sorted(levels)
    os.makedirs(a.out, exist_ok=True)

    ns0 = load(source_for(base, has_b, fixed_level), True) if a.ply else None
    t0 = time.time()
    if a.ply:
        m = ns0["parse_ply"](a.ply)
        V = np.stack([m["vertex"]["x"], m["vertex"]["y"], m["vertex"]["z"]], 1).astype(np.float32)
        F, UV = m["faces"], m["face_uv"]
        tn = m.get("face_texnum", np.zeros(len(F), np.int32))
        tiles = ns0["load_tiles"](m.get("texture_files", []))
        print(f"real scan {os.path.basename(a.ply)}: {len(V):,} verts, {len(F):,} faces, {len(tiles)} tiles | parsed {time.time()-t0:.1f}s")
    else:
        V, F, UV, tn, tiles = synthetic()
        print(f"synthetic grid: {len(V):,} verts, {len(F):,} faces, {len(tiles)} tiles")
    cand = ns0["uv_candidates"](UV)["c2-pairs-flip"] if a.ply else None
    uv = cand.reshape(-1, 2).astype(np.float32) if a.ply else UV
    V2 = (ns0["level_floor"](V) if a.ply else V).astype(np.float32)
    span = float(np.linalg.norm(V2.max(0) - V2.min(0)))
    ref_keys = set(keys(V2[F]))

    ok_all = True
    for lv in levels:
        ns = load(src if lv == written_level else source_for(base, has_b, lv), bool(a.ply))
        path = os.path.join(a.out, f"level{lv}.glb")
        t = time.time()
        r = evaluate(ns, V2, F, uv, tn, tiles, path, ref_keys, span)
        label = {0: "as first written           ", 1: "vertex order fixed         ", 2: "vertex order + tiles fixed "}.get(lv, f"level {lv}")
        ok = (r["real"] > 99.99 and r["distinct"] > 99.99 and r["long"] < 1.0 and r["per_tile"] == r["want"])
        tag = "AS WRITTEN " if lv == written_level else "earlier code"
        ok_all = ok_all and (ok or lv != written_level)
        print(f"{label} [{tag}] {'PASS' if ok else 'FAIL'} | "
              f"real triangles {r['real']:.2f}% | input triangles present {r['distinct']:.2f}% | "
              f"triangles with an edge >15% of span {r['long']:.1f}% (median longest edge {r['median']:.3f}%) | "
              f"triangles per tile {r['per_tile']} vs {r['want']} | {time.time()-t:.0f}s")
    print("RESULT:", "PASS - the converter as written preserves the mesh" if ok_all else "FAIL - see lines above")
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())

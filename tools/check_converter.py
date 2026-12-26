#!/usr/bin/env python3
"""Check pipeline/glb_build2.py (PLY -> GLB).

With no options it runs three tests and exits 0 only if the converter AS WRITTEN passes all of them.

  1. wiring      A small synthetic grid with three texture tiles — the middle one used by no triangle — goes
                 through the converter's own write_glb_multitile(). The GLB is read back and compared with the
                 input: every output triangle is a real input triangle, each appears exactly once, each tile holds
                 exactly the triangles the mesh assigns to it, no long-edge "spike" triangles. (numpy only)
  2. structure   On that GLB: every accessor starts on a multiple of its component size, nothing overruns its
                 buffer view or the file, and every primitive's indices / material / texture / image reference
                 exists and belongs to the right tile.
  3. end to end  The converter is run as a program, with no file name, on a tiny synthetic scene whose newest mesh
                 is called scene_textured_v2.ply — the name it used to skip. The scene is a closed box (dense floor,
                 one-plane ceiling, four walls) stored upside down for a y-down world, plus three things no real scene
                 has: a fragment far to one side, a second surface beneath the floor, and a scrap above the ceiling.
                 It must pick that file, put the dense plane (the ground) at the bottom, drop those three, centre the
                 room and give every corner the texture coordinate (u, 1-v). --keep-all and --no-upright are checked
                 to do what they say, and a copy of the scene with its ceiling removed must not be cut at the top.
                 (needs Pillow)

Options
  --show-original      also replay the two earlier versions of the two fixed lines, to show what they did
  --ply M --out DIR    tests 1-2 on a real scan (needs Pillow and the atlas images)
  --glb M              test the structure and wiring of a GLB that already exists"""
import argparse, json, os, struct, subprocess, sys, tempfile, time, types
import numpy as np

A_FIX = "VU = data[first]"
A_ORIG = "VU = data[np.sort(first)]"
B_FIX = "tri_sel = sel[remap]"
B_ORIG = "tri_sel = sel[F.reshape(-1)]"
LONG_EDGE = 0.15
COMP = {5120: 1, 5121: 1, 5122: 2, 5123: 2, 5125: 4, 5126: 4}
NCOMP = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}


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
    """A flat grid. Tiles 0 and 2 are used, tile 1 is not — the case that used to corrupt the references."""
    V = np.array([[i * s, j * s, 0.0] for j in range(ny) for i in range(nx)], np.float32)
    F, tex = [], []
    for j in range(ny - 1):
        for i in range(nx - 1):
            a = j * nx + i
            F += [[a, a + 1, a + nx + 1], [a, a + nx + 1, a + nx]]
            tex += [(i + j) % 2 * 2] * 2
    UV = V[np.array(F).reshape(-1)][:, :2].copy()
    tiles = [{"jpg": b"\xff\xd8\xff\xe0" + bytes(61 * (1 + k))} for k in range(3)]   # odd lengths, on purpose
    return V, np.array(F, np.int64), UV, np.array(tex, np.int32), tiles


def read_glb(path):
    b = open(path, "rb").read()
    if struct.unpack_from("<I", b, 0)[0] != 0x46546C67:
        sys.exit(f"check_converter: {path} is not a GLB")
    jl, _ = struct.unpack_from("<II", b, 12)
    js = json.loads(b[20:20 + jl])
    bl, _ = struct.unpack_from("<II", b, 20 + jl)
    return js, b[28 + jl:28 + jl + bl]


def acc(js, buf, i):
    a = js["accessors"][i]
    v = js["bufferViews"][a["bufferView"]]
    fmt = {5126: "<f4", 5123: "<u2", 5125: "<u4", 5121: "<u1"}[a["componentType"]]
    nc = NCOMP[a["type"]]
    o = v.get("byteOffset", 0) + a.get("byteOffset", 0)
    return np.frombuffer(buf, dtype=fmt, count=a["count"] * nc, offset=o).reshape(a["count"], nc)


def parts_of(js, buf):
    return [acc(js, buf, p["indices"]).astype(np.int64).reshape(-1, 3) for p in js["meshes"][0]["primitives"]]


def structure(path):
    """Everything a strict glTF loader or validator would reject, as a list of strings."""
    js, buf = read_glb(path)
    bad = []
    for k, bdef in enumerate(js["buffers"]):
        if not 0 <= len(buf) - bdef["byteLength"] <= 3:
            bad.append(f"buffer {k} claims {bdef['byteLength']} bytes, the file holds {len(buf)}")
    for k, v in enumerate(js["bufferViews"]):
        if v.get("byteOffset", 0) + v["byteLength"] > len(buf):
            bad.append(f"bufferView {k} runs past the end of the file")
    for k, a in enumerate(js["accessors"]):
        v = js["bufferViews"][a["bufferView"]]
        start = v.get("byteOffset", 0) + a.get("byteOffset", 0)
        cs = COMP[a["componentType"]]
        if start % cs:
            bad.append(f"accessor {k} starts at byte {start}, not a multiple of {cs}")
        if start + a["count"] * cs * NCOMP[a["type"]] > v.get("byteOffset", 0) + v["byteLength"]:
            bad.append(f"accessor {k} overruns its buffer view")
    prims = js["meshes"][0]["primitives"]
    if len(js["images"]) != len(prims) or len(js["textures"]) != len(prims) or len(js["materials"]) != len(prims):
        bad.append(f"{len(prims)} primitives but {len(js['materials'])} materials, "
                   f"{len(js['textures'])} textures, {len(js['images'])} images")
    for k, p in enumerate(prims):
        if js["accessors"][p["indices"]]["componentType"] != 5125:
            bad.append(f"primitive {k}: indices accessor is not an index accessor")
        for n, attr in p["attributes"].items():
            if js["accessors"][attr]["count"] != js["accessors"][prims[0]["attributes"]["POSITION"]]["count"]:
                bad.append(f"primitive {k}: attribute {n} has a different vertex count")
        m = js["materials"][p["material"]]
        t = js["textures"][m["pbrMetallicRoughness"]["baseColorTexture"]["index"]]
        tile = int(m["name"].replace("tile", ""))
        if p.get("extras", {}).get("tile", tile) != tile:
            bad.append(f"primitive {k} is tile {p['extras']['tile']} but uses material {m['name']}")
        if js["images"][t["source"]]["bufferView"] in [js["images"][o["source"]]["bufferView"]
                                                        for o in js["textures"] if o is not t]:
            bad.append(f"primitive {k} shares its image with another tile")
    return bad


def keys(tri):
    r = np.ascontiguousarray(np.sort(np.round(tri, 4).astype(np.float32), axis=1)).reshape(-1, 9)
    return r.view(np.dtype((np.void, 36))).ravel().tolist()


def wiring(path, span=None):
    js, buf = read_glb(path)
    pos = acc(js, buf, js["meshes"][0]["primitives"][0]["attributes"]["POSITION"]).astype(np.float64)
    parts = parts_of(js, buf)
    tri = pos[np.concatenate(parts)]
    e = np.stack([np.linalg.norm(tri[:, 0] - tri[:, 1], axis=1),
                  np.linalg.norm(tri[:, 1] - tri[:, 2], axis=1),
                  np.linalg.norm(tri[:, 2] - tri[:, 0], axis=1)], 1).max(1)
    if span is None:
        span = float(np.linalg.norm(pos.max(0) - pos.min(0)))
    return {"pos": pos, "parts": parts, "tri": tri,
            "long": 100.0 * float((e > LONG_EDGE * span).mean()),
            "median": 100.0 * float(np.median(e)) / span, "span": span}


def evaluate(ns, V2, F, uv, tn, tiles, path, ref_keys, span):
    ns["write_glb_multitile"](V2, F, uv, tn, tiles, path)
    w = wiring(path, span)
    out_keys = keys(w["tri"])
    want = [int((tn == t).sum()) for t in range(len(tiles))]
    got = [len(p) for p in w["parts"]]
    return {
        "per_tile": got, "want": [x for x in want if x], "total": sum(got), "faces": len(F),
        "real": 100.0 * sum(k in ref_keys for k in out_keys) / max(1, len(out_keys)),
        "distinct": 100.0 * len(set(out_keys) & ref_keys) / len(F),
        "long": w["long"], "median": w["median"], "struct": structure(path),
    }


FLOOR, CEIL = 5.0, 1.0            # source coordinates: y points down, so the floor has the larger y


def synthetic_scene(root):
    """A tiny OpenMVS-style scene: a closed 4x4 box (dense floor, sparse ceiling, four walls) plus a fragment far to
    one side, stored in y-down coordinates. A stale scene_textured.ply sits beside the newer scene_textured_v2.ply.
    Returns (raw texture coordinate of every vertex, keyed by rounded position)."""
    from PIL import Image
    scene = os.path.join(root, "scene")
    os.makedirs(scene)
    for n, col in enumerate(((200, 60, 60), (60, 200, 60), (60, 60, 200))):
        Image.new("RGB", (16, 16), col).save(os.path.join(scene, f"a{n}.png"))
    verts, faces, uvs, tex = [], [], [], []
    raw_uv, raw_any = {}, {}        # position -> the coordinate used when writing; and every coordinate seen there

    def add(x, y, z, u, v):
        verts.append((x, y, z))
        key = (round(x, 5), round(y, 5), round(z, 5))
        raw_uv.setdefault(key, (u, v))
        raw_any.setdefault(key, set()).add((u, v))
        return len(verts) - 1

    def face(tri, tile):
        faces.append(tri)
        tex.append(tile)
        for v in tri:
            uvs.append(raw_uv[(round(verts[v][0], 5), round(verts[v][1], 5), round(verts[v][2], 5))])

    def grid(y, nx, nz, x0, z0, sx, sz, tile):
        ids = [[add(x0 + sx * i / nx, y, z0 + sz * j / nz, i / nx, j / nz) for i in range(nx + 1)] for j in range(nz + 1)]
        for j in range(nz):
            for i in range(nx):
                a = ids[j][i]
                face((a, ids[j][i + 1], ids[j + 1][i + 1]), tile(i, j))
                face((a, ids[j + 1][i + 1], ids[j + 1][i]), tile(i, j))

    def wall(ax, az, bx, bz, n=32, m=32):
        """A wall strip between the two planes, finely divided the way a real mesh is (n along, m up)."""
        ids = [[add(ax + (bx - ax) * k / n, FLOOR + (CEIL - FLOOR) * t / m, az + (bz - az) * k / n, k / n, 1.0 - t / m)
                for k in range(n + 1)] for t in range(m + 1)]
        for t in range(m):
            for k in range(n):
                face((ids[t][k], ids[t][k + 1], ids[t + 1][k + 1]), 0)
                face((ids[t][k], ids[t + 1][k + 1], ids[t + 1][k]), 0)

    grid(FLOOR, 40, 40, 0, 0, 4, 4, lambda i, j: 0 if i < 20 else 2)   # dense floor, split over tiles 0 and 2
    grid(CEIL, 32, 32, 0, 0, 4, 4, lambda i, j: 0)                     # a real ceiling: one plane, well populated
    wall(0, 0, 4, 0); wall(4, 0, 4, 4); wall(4, 4, 0, 4); wall(0, 4, 0, 0)
    grid(FLOOR, 2, 2, 30, 0, 0.2, 0.2, lambda i, j: 0)                # a fragment far to one side
    grid(FLOOR + 0.4, 40, 40, 0, 0, 4, 4, lambda i, j: 0)            # a mirror ghost of the floor, beneath it
    grid(CEIL - 0.4, 2, 2, 1, 1, 0.4, 0.4, lambda i, j: 0)           # a scrap of roof, above the ceiling
    header = (b"ply\nformat binary_little_endian 1.0\n" + b"".join(f"comment TextureFile a{n}.png\n".encode() for n in range(3))
              + f"element vertex {len(verts)}\nproperty float x\nproperty float y\nproperty float z\n".encode())
    old = time.time() - 5000
    stale = os.path.join(scene, "scene_textured.ply")
    open(stale, "wb").write(header + b"element face 0\nproperty list uchar uint vertex_indices\n"
                             b"property list uchar float texcoord\nproperty int texnumber\nend_header\n")
    os.utime(stale, (old, old))
    with open(os.path.join(scene, "scene_textured_v2.ply"), "wb") as f:
        f.write(header + f"element face {len(faces)}\n".encode()
                + b"property list uchar uint vertex_indices\nproperty list uchar float texcoord\n"
                b"property int texnumber\nend_header\n")
        for x, y, z in verts:
            f.write(struct.pack("<3f", x, y, z))
        for k, tri in enumerate(faces):
            f.write(b"\x03" + struct.pack("<3I", *tri) + b"\x06" + struct.pack("<6f", *sum(uvs[3 * k:3 * k + 3], ()))
                    + struct.pack("<i", tex[k]))
    return raw_any


def end_to_end(converter, out_dir):
    """Run the converter as a program on the synthetic scene. Returns a list of failure strings (empty = pass)."""
    root = tempfile.mkdtemp(prefix="e2e_", dir=out_dir)
    raw_any = synthetic_scene(root)
    out = os.path.join(root, "scene", "scan.glb")

    def run(*extra):
        return subprocess.run([sys.executable, converter, *extra], env=dict(os.environ, SCAN_DIR=root),
                              capture_output=True, text=True)

    def triangles():
        js, buf = read_glb(out)
        pos = acc(js, buf, js["meshes"][0]["primitives"][0]["attributes"]["POSITION"]).astype(np.float64)
        parts = parts_of(js, buf)
        return js, buf, pos, parts, pos[np.concatenate(parts)]

    r = run()
    if r.returncode != 0:
        return [f"the converter exited {r.returncode}: {r.stderr.strip()[-300:]}"]
    js, buf, pos, parts, tri = triangles()
    per_tile = [len(p) for p in parts]
    low = int((tri[:, :, 1].max(1) < 1e-3).sum())        # triangles lying on the floor level
    high = int((tri[:, :, 1].min(1) > 3.999).sum())      # triangles lying at ceiling level
    lo, hi = pos.min(0), pos.max(0)
    print(f"  end to end: read scene_textured_v2.ply | {len(tri):,} triangles, per tile {per_tile} | "
          f"on the floor level {low:,}, at ceiling level {high:,} | floor at y {lo[1]:+.4f}, "
          f"centre x {(lo[0]+hi[0])/2:+.4f} z {(lo[2]+hi[2])/2:+.4f}")
    bad = [] if "scene_textured_v2.ply" in r.stdout else ["it did not read scene_textured_v2.ply"]
    if len(tri) != 13440:
        bad.append(f"{len(tri):,} triangles written, expected 13,440 (the far fragment, the under-surface and the roof scrap should be dropped)")
    if per_tile != [11840, 1600]:
        bad.append(f"triangles per tile {per_tile}, expected [11840, 1600] — tile 1 has none and must be skipped")
    if (low, high) != (3200, 2048):
        bad.append(f"the wrong way up: {low:,} triangles at the bottom, {high:,} at the top (expected 3,200 and 2,048)")
    if abs((lo[0] + hi[0]) / 2) > 1e-3 or abs((lo[2] + hi[2]) / 2) > 1e-3 or abs(lo[1]) > 1e-3:
        bad.append(f"not centred: x {(lo[0]+hi[0])/2:+.3f} z {(lo[2]+hi[2])/2:+.3f} floor {lo[1]:+.3f}")
    wrong = 0
    for prim in js["meshes"][0]["primitives"]:
        idx = acc(js, buf, prim["indices"]).astype(np.int64).reshape(-1, 3)
        uv = acc(js, buf, prim["attributes"]["TEXCOORD_0"]).astype(np.float64)[idx]
        q = pos[idx] + np.array([2.0, 0.0, 2.0])             # undo the centring
        q[:, :, 1] = FLOOR - q[:, :, 1]                       # undo the mirroring
        for j in range(3):
            for c in range(len(idx)):        # a corner is right if its (u, 1-v) is any coordinate recorded there
                a, b, d = (round(float(x), 5) for x in q[c, j])
                want = raw_any[(a, b, d)]
                if not any(abs(uv[c, j, 0] - u) <= 0.01 and abs(uv[c, j, 1] - (1 - v)) <= 0.01 for u, v in want):
                    wrong += 1
    if wrong:
        bad.append(f"{wrong:,} corners carry a texture coordinate that is not (u, 1-v) of their own position")
    bad += structure(out)
    r2 = run("--keep-all")
    n2 = len(triangles()[4])
    if r2.returncode != 0 or n2 != 16656:
        bad.append(f"--keep-all wrote {n2:,} triangles, expected 16,656 (fragment, under-surface and roof scrap all kept)")
    r3 = run("--no-upright")
    t3 = triangles()[4]
    on_floor = int((np.abs(t3[:, :, 1] - 4.0) < 0.01).all(1).sum())    # the dense plane itself, wherever it ended up
    if r3.returncode != 0 or on_floor != 3200 or len(t3) != 13440:
        bad.append(f"--no-upright: {on_floor:,} triangles on the dense plane and {len(t3):,} in all "
                   f"(expected 3,200 on top and the room without its scraps = 13,440)")
    # a scene with no ceiling is an outdoor scene: its upper walls are real and must not be cut, while whatever lies
    # beneath its ground still goes
    src = open(converter).read()
    m = load(src, True)
    mesh = m["parse_ply"](os.path.join(root, "scene", "scene_textured_v2.ply"))
    V = np.stack([mesh["vertex"]["x"], mesh["vertex"]["y"], mesh["vertex"]["z"]], 1).astype(np.float32)
    Fs = mesh["faces"].astype(np.int64)
    at = lambda lvl: (np.abs(V[Fs][:, :, 1] - lvl) < 1e-6).all(1)      # triangles lying exactly on a level
    keep, rep = m["between_floor_and_ceiling"](V, Fs[~at(CEIL)])
    want = int((~at(CEIL) & ~at(FLOOR + 0.4)).sum())
    if rep is None or rep["ceiling"] is not None or int(keep.sum()) != want:
        bad.append(f"no-ceiling scene: kept {int(keep.sum()):,} of {int((~at(CEIL)).sum()):,} triangles "
                   f"(expected {want:,}: the scrap above dropped, nothing else), ceiling reported {rep and rep['ceiling']}")
    else:
        print("  no ceiling  : nothing cut at the top (the scrap up there is kept); the surface beneath the ground dropped   PASS")
    return bad


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("converter", nargs="?")
    ap.add_argument("--ply")
    ap.add_argument("--glb")
    ap.add_argument("--out", default=None)
    ap.add_argument("--show-original", action="store_true")
    a = ap.parse_args()
    if a.glb:
        w = wiring(a.glb)
        bad = structure(a.glb)
        print(f"{a.glb}: {len(w['tri']):,} triangles in {len(w['parts'])} primitives | triangles with an edge >15% of span "
              f"{w['long']:.1f}% (median longest edge {w['median']:.3f}%) | structure problems: {len(bad)}")
        for s in bad:
            print("   ", s)
        ok = w["long"] < 1.0 and not bad
        print("RESULT:", "PASS" if ok else "FAIL")
        return 0 if ok else 1
    if not a.converter:
        sys.exit("check_converter: name the converter (pipeline/glb_build2.py), or use --glb")
    src = open(a.converter).read()
    base, has_b = variants(src)
    fixed_level = 2 if has_b else 1
    written_level = 2 if (has_b and B_FIX in src) else (1 if A_FIX in src else 0)
    levels = set()
    if a.show_original:
        levels.update(range(fixed_level + 1))
    levels.add(written_level)
    levels = sorted(levels)
    out = a.out or tempfile.mkdtemp(prefix="check_converter_")
    os.makedirs(out, exist_ok=True)
    try:
        import PIL  # noqa: F401
        have_pillow = True
    except Exception:
        have_pillow = False
        if a.ply:
            sys.exit("check_converter: --ply needs Pillow")
    real_pil = a.ply is not None or have_pillow      # with Pillow present, let the converter import the real one

    ns0 = load(source_for(base, has_b, fixed_level), real_pil)
    t0 = time.time()
    if a.ply:
        m = ns0["parse_ply"](a.ply)
        V = np.stack([m["vertex"]["x"], m["vertex"]["y"], m["vertex"]["z"]], 1).astype(np.float32)
        F, UV = m["faces"].astype(np.int64), m["face_uv"]
        tn = m.get("face_texnum", np.zeros(len(F), np.int32))
        tiles = ns0["load_tiles"](m.get("texture_files", []))
        print(f"real scan {os.path.basename(a.ply)}: {len(V):,} verts, {len(F):,} faces, {len(tiles)} tiles | parsed {time.time()-t0:.1f}s")
        uv = ns0["uv_candidates"](UV)["c2-pairs-flip"].reshape(-1, 2).astype(np.float32)
        V2 = ns0["level_floor"](V).astype(np.float32)
    else:
        V, F, UV, tn, tiles = synthetic()
        print(f"synthetic grid: {len(V):,} verts, {len(F):,} faces, 3 tiles (tile 1 unused)")
        uv, V2 = UV, V
    span = float(np.linalg.norm(V2.max(0) - V2.min(0)))
    ref_keys = set(keys(V2[F]))

    ok_all = True
    for lv in levels:
        ns = load(src if lv == written_level else source_for(base, has_b, lv), real_pil)
        path = os.path.join(out, f"level{lv}.glb")
        t = time.time()
        r = evaluate(ns, V2, F, uv, tn, tiles, path, ref_keys, span)
        label = {0: "as first written           ", 1: "vertex order fixed         ", 2: "vertex order + tiles fixed "}.get(lv, f"level {lv}")
        ok = (r["real"] > 99.99 and r["distinct"] > 99.99 and r["long"] < 1.0 and r["per_tile"] == r["want"]
              and (lv != written_level or not r["struct"]))
        tag = "AS WRITTEN " if lv == written_level else "earlier code"
        ok_all = ok_all and (ok or lv != written_level)
        print(f"{label} [{tag}] {'PASS' if ok else 'FAIL'} | "
              f"real triangles {r['real']:.2f}% | input triangles present {r['distinct']:.2f}% | "
              f"triangles with an edge >15% of span {r['long']:.1f}% (median longest edge {r['median']:.3f}%) | "
              f"triangles per tile {r['per_tile']} vs {r['want']} | structure problems {len(r['struct'])} | {time.time()-t:.0f}s")
        for s in r["struct"][:6]:
            print("     ", s)
    if not a.ply:
        if have_pillow:
            bad = end_to_end(os.path.abspath(a.converter), out)
            print("end to end, run as a program       [AS WRITTEN ] " + ("PASS" if not bad else "FAIL"))
            for s in bad:
                print("     ", s)
            ok_all = ok_all and not bad
        else:
            print("end to end: SKIPPED (needs Pillow) - install Pillow and re-run for the full test")
    print("RESULT:", "PASS - the converter as written preserves the mesh and writes a well-formed GLB" if ok_all
          else "FAIL - see lines above")
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())

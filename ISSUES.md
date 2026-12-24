# Open issues — help wanted

Three problems. The cause of #2 is found and fixed in this repository — the wiring is verified by reading the files
back, not yet by eye. #1 and #3 are open.
Facts only; what we do not know is stated as not known.

## 1. The viewer hard-reboots a flagship Android phone — HIGH, open

**Device:** Pixel 10 Pro (Android). Browser versions were not recorded.

**Symptom:** with `viewer/viewer-earlier-build.html` and its model loaded, the **whole phone reboots** — a full device restart, not a tab crash. Reproducible across several attempts. Earlier iterations of the same build also crashed the browser.

**The stable build (`viewer/index.html`) does not do it.** The two builds load the same geometry. Everything else being equal, exactly three things differ:

| | Earlier build (reboots) | Stable build |
|---|---|---|
| Renderer | `new THREE.WebGLRenderer({antialias:true})` | `{antialias:false}` |
| Pixel ratio | `Math.min(devicePixelRatio, 2)` | `1` |
| Textures | 3 × 1024×1024 JPEG atlases (12.0 MB decoded) | 3 × 512×512 (3.0 MB decoded) |
| Geometry | 1,052,600 triangles · 1,609,851 vertices · single mesh · 27.3 MB GLB | identical (26.7 MB GLB) |

All three were changed at once to get a usable build for the people waiting on it, so **which one triggers the reboot is not known**.

Also relevant: the oldest version of this viewer called `location.reload()` automatically on `webglcontextrestored` — context loss, reload, crash again. The earlier-build file here already has the manual-reload version.

**Not known:** the mechanism. Suspects are a GPU driver panic, an Android framework restart after a GPU hang, or a thermal watchdog. We have no kernel or GPU logs from the phone, and we have not captured the GPU renderer string.

**Questions for anyone who knows this stack**
1. Known Chrome-on-Android issues with MSAA plus a high device pixel ratio on a ~1M-triangle textured mesh?
2. Is a full-device reboot (rather than a renderer crash) a recognised signature on Pixel-class devices — and what typically causes it?
3. Without root, what evidence can a consumer phone give after such a reboot? Which parts of a bugreport would show a GPU or watchdog cause?
4. In what order would you bisect the three variables to be safe?

**Model file:** not in the repo (private property). It can be shared privately with anyone seriously digging in.

## 2. Exports from the mesh-to-GLB converter were garbage — MEDIUM, cause found and fixed

**Symptom as we first described it:** exports from our own converter (`pipeline/glb_build2.py`, PLY → glTF) came out with
broken triangle indexing — triangles with edges as long as the whole model ("spike soup"), which no viewer fix repairs.

**Cause: two bugs in the converter, not in OpenMVS.**

1. *Vertex order.* `np.unique(…, return_index=True)` returns the unique vertices sorted by value, together with the index
   of each one's first occurrence. The triangle indices were built against that sorted order, but the vertex pool was
   assembled by sorting the occurrence indices instead — a different order. So every index pointed at the wrong vertex.
   One line: use the occurrence indices as given.
2. *Texture tile.* To decide which atlas a triangle belongs to, the code looked up each corner's tile in the
   deduplicated vertex pool, but indexed it with the corner's original PLY vertex number instead of its pool index.
   The pool has more entries than the PLY has vertices, so nothing raised an error; the tiles were simply wrong, and most
   triangles were drawn in the wrong one, about 40% of them twice. One line: index with the pool index.

**Proof.** `tools/check_converter.py` feeds a converter the real scan, reads the GLB back and compares:

| Final scan, 882,942 triangles, 3 atlases | Real triangles | Input triangles present | Edge > 15% of span | Triangles per atlas |
|---|---|---|---|---|
| Code as first written | 0.00% | 0.00% | 41.0% | 847,314 / 340,015 / 34,281 |
| Vertex order fixed | 100.00% | 100.00% | 0.0% | 878,507 / 346,932 / 34,331 |
| Both fixed (this repo) | 100.00% | 100.00% | 0.0% | 706,849 / 162,278 / 13,815 — exactly the mesh's own split |

On the larger scan (4,658,977 triangles, 4 atlases): 0.00% real triangles as first written, 17.7% long edges, 7,991,385
triangles emitted for 4,658,977 inputs. Both fixed: 100% real, 0.0% long edges, 2,720,128 / 1,251,285 / 609,100 / 78,464 —
again the mesh's own split. An export of ours measured earlier showed more than 90% long-edge triangles.

```
python3 tools/check_converter.py pipeline/glb_build2.py --show-original
```

**The model our viewer site serves was one of those exports.** Built from a 783,740-triangle textured mesh, it holds
1,052,600 triangles, 89.5% of them with an edge longer than 15% of the model's span. Through the fixed converter the
same mesh gives exactly 783,740 triangles and 0.0% long edges. Numbers: `pipeline/logs/last-run-result.txt`.

**Fixed in:** `pipeline/glb_build2.py` and `pipeline/glb_build.py`, each changed line carries a comment.

**Not done / not known — read this before trusting the fix:**
- **Geometry is verified by reading the GLB back, not by eye.** A fixed file loads in `viewer/index.html` without an
  error, but the screenshot we captured (software rendering, the viewer's default view) does not show a clean room — it
  shows torn strips. We have not established whether that is the viewing angle, the viewer's wall and ceiling crop, the
  UV reading, or the mesh itself. Until someone looks at a proper render, treat this as "wiring corrected", nothing more.
- Exports still carry **no normals** — in a PBR viewer they render as flat, broken bands (workaround: `tools/bake_normals.py`, or unlit materials as this viewer uses).
- The UV orientation is one of four candidates, picked by eye. It has never been validated on a correctly wired mesh,
  because every export up to now was scrambled.
- The model files our viewer pages load are still the broken exports. They are not in the repo (private property).
  Rebuilding them with the fixed converter is the next step on our side.

**Wanted:** a review of the two fixes, a look at a fixed export in a real viewer, and a known-good way to get normals and UV orientation without guessing.

## 3. Decimation smears textures across UV seams — LOW, open

`tools/build_phone_glb.sh` decimates with `fast_simplification` and transfers UVs from the nearest original vertex. Across UV chart boundaries this smears textures ("not stitched"). Current workaround: leave geometry untouched and shrink textures instead.

**Wanted:** a decimation approach that respects UV chart seams (meshoptimizer simplify with attribute error, or a chart-aware split), keeping the container-level build (no trimesh round-trip — it drops PBR textures).

---

If you help with any of these, open an issue or a pull request. Reproduction steps and files that are not public can be provided privately.

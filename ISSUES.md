# Open issues — help wanted

Three problems we have not solved. Facts only; what we do not know is stated as not known.

## 1. The viewer hard-reboots a flagship Android phone — HIGH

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

## 2. The mesh-to-GLB step is the weakest link — MEDIUM

OpenMVS gives us a textured PLY. Our own converter turns that into glTF, and:
- the exports carry **no normals** — in a PBR viewer they render as flat, broken bands (workaround: `tools/bake_normals.py`, or unlit materials as this viewer uses);
- some exports came out with **broken triangle indexing** — more than ~90% of triangles had an edge longer than 15% of the model's span ("spike soup"), which no viewer fix repairs.

**Not known:** whether OpenMVS's output or our converter is at fault. The converter source is being added to `pipeline/`.

**Wanted:** a known-good OpenMVS → glTF path, or a review of the converter once it is up.

## 3. Decimation smears textures across UV seams — LOW

`tools/build_phone_glb.sh` decimates with `fast_simplification` and transfers UVs from the nearest original vertex. Across UV chart boundaries this smears textures ("not stitched"). Current workaround: leave geometry untouched and shrink textures instead.

**Wanted:** a decimation approach that respects UV chart seams (meshoptimizer simplify with attribute error, or a chart-aware split), keeping the container-level build (no trimesh round-trip — it drops PBR textures).

---

If you help with any of these, open an issue or a pull request. Reproduction steps and files that are not public can be provided privately.

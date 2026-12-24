# Pipeline — phone photos to GLB

The reconstruction stage runs [OpenMVS](https://github.com/cdcseacave/openMVS) v2.3.0 inside Docker on a Linux box.
It is CPU work — no GPU is attached to the container — and the limiting resource is memory: the mesh stage peaked at
39.9 GB on our scan. The code is in [`pipeline/`](../pipeline/README.md), with the run log of our reference scan.

## Input
Calibrated frames in OpenMVS "interface" form — the images plus a camera solve (a `sparse/` folder in COLMAP format).
Our reference scan: **422 photos from a phone walk-around**. See `capture-guide.md` for how to film.

## Stage chain
The runner is checkpointed: it stamps a `CURRENT_STAGE` file at each stage and removes it when the run finishes, so a
killed run resumes instead of restarting.

| Stage | OpenMVS step | What it does | Notes from our runs |
|---|---|---|---|
| S0 | Interface | Import the calibrated cameras + images | seconds. It wants the folder that *contains* `sparse/`, not `sparse/` itself. |
| S1 | Densify | Per-image depth maps → a dense point cloud (`scene_dense.mvs`) | 18 min on our scan, 18,259,192 points, 21.8 GB peak |
| S2 | ReconstructMesh | Delaunay meshing of the dense cloud → `scene_mesh.ply` | **the memory peak** — 25.7–39.9 GB depending on flags. Without a face budget it died on our 31 GB machine. Not run by `runner.sh`; see `pipeline/README.md` section 3. |
| S3 | Refine | Mesh refinement | 32 min, 29.5 GB peak |
| S4 | TextureMesh | Project the photos onto the mesh and bake texture atlases → `scene_textured.ply` | 6 min, 12.6 GB peak. After the line "Assigning the best view to each face" the log goes silent for minutes while the atlas bakes. That is normal — judge liveness by the process, not the log tail. |

Standalone re-texture of an existing mesh (the same command the runner uses):

```bash
docker exec -w /data/scene openmvs /usr/local/bin/OpenMVS/TextureMesh \
  -i scene_dense.mvs -m scene_mesh.ply -o scene_textured.ply --resolution-level 1
```

## Mesh to GLB
The textured PLY is converted to glTF by our own converter (`pipeline/glb_build2.py`), producing:
- a **full** build (~1.05M triangles for our reference scan),
- **phone-weight** builds via `tools/build_phone_glb.sh` (decimation with nearest-vertex UV transfer),
- four **texture-orientation variants** per build (`c1-pairs`, `c2-pairs-flip`, `c3-trans`, `c4-trans-flip`), because the UV
  V direction differs between exports — the right one is picked by eye on a side-by-side gate page.

Normals are not present in these exports; the viewer uses unlit materials so it does not need them, but any PBR viewer
does — `tools/bake_normals.py` adds them.

The converter shipped here had two indexing bugs that destroyed the mesh it was given. Both are fixed in this copy and
covered by `tools/check_converter.py`. History and proof: ISSUES.md, issue 2. Decimation across UV seams is still open:
ISSUES.md, issue 3.

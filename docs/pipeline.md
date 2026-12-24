# Pipeline — phone video to GLB

The reconstruction stage runs on a Linux box with a large GPU, using [OpenMVS](https://github.com/cdcseacave/openMVS) inside Docker (OpenMVS binaries at `/usr/local/bin/OpenMVS`; the scan workspace is bind-mounted as `/data`).

## Input
Calibrated frames in OpenMVS "interface" form — the images plus a camera solve (a `sparse/` folder). Our reference scan: **422 frames from a phone walk-around**. See `capture-guide.md` for how to film.

## Stage chain
The runner is checkpointed: it stamps a `CURRENT_STAGE` file at each stage and removes it when the run finishes, so a killed run resumes instead of restarting.

| Stage | OpenMVS step | What it does | Notes from our runs |
|---|---|---|---|
| S0 | Interface | Import the calibrated cameras + images | cheap |
| S1 | Densify | Per-image depth maps → a dense point cloud (`scene_dense.ply`) | long stage; ~18 million points on our scan |
| S2 | ReconstructMesh | Delaunay meshing of the dense cloud → `scene_mesh.ply` | **the memory peak** — about 40 GB VmPeak on our scan. This is the stage that needs a big machine. |
| S3 | Refine | Mesh refinement | |
| S4 | TextureMesh | Project the photos onto the mesh and bake texture atlases → `scene_textured.ply` | after the line "Assigning the best view to each face" the log goes silent for minutes while the atlas bakes. That is normal — judge liveness by the process, not the log tail. |

Standalone re-texture of an existing mesh (same command the runner uses):

```bash
docker exec -w /data/scene mvs /usr/local/bin/OpenMVS/TextureMesh \
  -i scene_dense.mvs -m scene_mesh.ply -o scene_textured.ply --resolution-level 1
```

## Mesh to GLB
The textured PLY is converted to glTF by a hand-rolled converter, producing:
- a **full** build (~1.05M triangles for our reference scan),
- **phone-weight** builds via `tools/build_phone_glb.sh` (decimation with nearest-vertex UV transfer),
- four **texture-orientation variants** per build (`pairs`, `pairs-flip`, `trans`, `trans-flip`), because the UV V direction differs between exports — the right one is picked by eye on a side-by-side gate page.

Normals are not present in these exports; the viewer uses unlit materials so it does not need them, but any PBR viewer does — `tools/bake_normals.py` adds them.

This conversion step is the weakest link in the chain — see ISSUES.md #2.

## Not in the repo yet
The runner itself (`runner.sh`), its watchdog, the PLY→GLB converter (`glb_build.py`) and the deploy script live on the capture workstation and are being added. This page documents what they do in the meantime.

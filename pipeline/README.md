# Reconstruction pipeline — OpenMVS in Docker

This is the code that turns calibrated photos into a textured mesh, as it ran on our workstation.
Paths and scan-specific names are made generic. Two bugs in the PLY→GLB converter are fixed and marked
(section 5 and [ISSUES.md](../ISSUES.md), issue 2). Everything else is as it ran, weaknesses included.

## What it needs

- **Docker. No GPU** — the container is started without any devices attached; every stage is CPU.
- **RAM more than speed.** Measured on our reference scan (422 photos at 10.9 MP, on a 24-thread Ryzen 9 5900X with 31 GB RAM):

| Stage | Peak memory (VmPeak) | Time on that machine |
|---|---|---|
| Densify | 21.8 GB | 18 min |
| Mesh | 25.7–39.9 GB, depending on flags | 5–8 min |
| Refine | 29.5 GB | 32 min |
| Texture | 12.6 GB | 6 min |

- Disk: about 2 GB in `scene/` for a scan this size, plus about 5 GB for the image.

## Files

| Path | Role |
|---|---|
| `docker/Dockerfile` | builds the OpenMVS image |
| `runner.sh` | the stage chain, checkpointed |
| `watchdog.sh` | restarts a stalled or dead run from its checkpoint |
| `status_push.sh` | writes a status JSON every 45 seconds |
| `glb_build.py` | PLY → GLB, single atlas (the earlier version) |
| `glb_build2.py` | PLY → GLB, one primitive per atlas tile (what we used) |
| `logs/` | the log of our latest run, and what its result measured — see [logs/README.md](logs/README.md) |

## 1. Build the image

```bash
cd pipeline/docker
git clone --recursive https://github.com/cdcseacave/openMVS openMVS
git clone https://github.com/cnr-isti-vclab/vcglib vcglib
docker build -t openmvs-jemalloc:local .
```

We used OpenMVS v2.3.0 (commit `ce03889e2055`) and vcglib commit `5cae2abc2f90` on `ubuntu:24.04`.
The tools end up in `/usr/local/bin/OpenMVS` inside the image.

Two lines in the Dockerfile are deliberate:

- `-D_FORTIFY_SOURCE=0` — with the default build, densify aborted at startup on our data
  (`*** buffer overflow detected ***: terminated`). We did not chase the overflow itself.
- `ENV LD_PRELOAD=…libjemalloc.so.2` — puts jemalloc in place of glibc's allocator. We did not measure its effect on its own.

## 2. Lay out the workspace

```
~/scan/
  images/     the photos
  sparse/     the camera solve, COLMAP format (cameras, images, points)
  scene/      created by the runner — every stage output lands here
  logs/
  alert.sh    optional: watchdog.sh calls `alert.sh "<message>"`
```

## 3. Run

```bash
RUN=~/scan bash runner.sh
```

It starts the container if needed (`--shm-size=8g`, workspace mounted at `/data`), then runs each stage whose output is not there yet:

| Stage | Command, run inside the container in `/data/scene` | Output |
|---|---|---|
| S0 | `InterfaceCOLMAP -i /data/scene -o scene.mvs --image-folder /data/images` | `scene.mvs` |
| S1 | `DensifyPointCloud scene.mvs --resolution-level 2 -o scene_dense.mvs` | `scene_dense.mvs`, `scene_dense.ply` |
| S2 | `ReconstructMesh` — **not run by this script**, see below | `scene_mesh.ply` |
| S3 | `RefineMesh -i scene_dense.mvs -m scene_mesh.ply -o scene_refined.mvs --resolution-level 2 --max-face-area 16` | `scene_refined.ply` |
| S4 | `TextureMesh -i scene_dense.mvs -m scene_refined.ply -o scene_textured.ply --resolution-level 1` | `scene_textured.ply` + atlas images |

**The mesh step is missing from `runner.sh`.** As published, S2 only prints a message when `scene/scene_mesh.ply` is absent,
and S3 then fails for lack of it. We ran it by hand:

```bash
docker exec -w /data/scene openmvs /usr/local/bin/OpenMVS/ReconstructMesh \
  scene_dense.mvs -o scene_mesh.ply -d 4 --target-face-num 900000 --remove-spurious 50
```

What the flags do on our scan (measured):

| `ReconstructMesh` flags | Result | Peak memory |
|---|---|---|
| `-d 5` | 5,813,046 verts / 11,619,344 faces — too heavy to be the final mesh | 25.7 GB |
| `-d 5 --target-face-num 800000 --remove-spurious 50` | 391,641 verts / 783,740 faces | 25.8 GB |
| `-d 4 --target-face-num 900000 --remove-spurious 50` | 441,239 verts / 882,942 faces — the mesh we shipped | 39.9 GB |

Run with no flags it exited after about 3 minutes on our 31 GB machine, with no error line in the log — we did not
establish why. All three variants in the table completed.

S3 and S4 in the table refine and texture whichever mesh `scene/scene_mesh.ply` holds. Our shipped model used the
last row above as the mesh and was textured with the same S4 command (5 min 32 s, 29,549 patches, three 8192² atlases).
Both of those steps are in `logs/last-run-mesh.log` and `logs/last-run-texture.log`.

## 4. Watchdog and status

`watchdog.sh`, from cron every 5 minutes: if the log has not been written to for 20 minutes it kills the OpenMVS
process and relaunches `runner.sh`, which resumes at its checkpoint (`CURRENT_STAGE`). After 3 restarts it only alerts.
It also relaunches a runner that has died. Alerts go to `alert.sh "<message>"` in the workspace — not included, wire your own.

There is no lock: launching the runner from cron and by hand at the same time gives two runners — add `flock` if you
schedule it. And a silent stage is not a dead stage: texturing prints nothing for minutes while it bakes the atlas.

`status_push.sh` parses the log into a small status JSON every 45 seconds, and copies it to `STATUS_TARGET`
(`user@host:/path`) if that variable is set.

## 5. PLY → GLB

```bash
SCAN_DIR=~/scan python3 glb_build2.py
```

Reads `scene/scene_textured_small.ply`, or `scene/scene_textured.ply`, scales each atlas down to 2048 px, levels the
floor, and writes four GLBs: `scan_c1-pairs.glb`, `scan_c2-pairs-flip.glb`, `scan_c3-trans.glb`, `scan_c4-trans-flip.glb`.
OpenMVS does not state which UV convention it wrote, so all four readings are produced and the right one is picked by eye
(the pairs reading with V flipped is the one that has been right for us). Needs numpy and Pillow.

**Two bugs are fixed in this copy, each marked by a comment on the line:**

1. *Vertex order.* The vertex pool was assembled in a different order from the one the triangle indices assumed, so every
   triangle joined three unrelated vertices. On our final scan 41% of the triangles had an edge longer than 15% of the
   model's span, and not one output triangle was a real input triangle.
2. *Texture tile.* Triangles were assigned to their atlas tile through the wrong index, so most were drawn in the wrong
   tile and about 40% of them twice.

`python3 tools/check_converter.py pipeline/glb_build2.py` reproduces both failures and the fix. On our two real scans the
fixed converter emits 100% of the input triangles, each exactly once, in the right tile. The model our viewer site serves
was built by the broken converter and measures 89.5% long-edge triangles; the same mesh through this one measures 0.0%
(`logs/last-run-result.txt`).

That is a check on the wiring, done by reading the file back. It is not a visual check: loaded in the viewer, a fixed file
opens without an error but has not yet been seen to render as a clean room (ISSUES.md, issue 2, "Not done").

`glb_build.py` is the earlier single-atlas version. It had bug 1 and carries the same fix.

## Not included

- Our deploy scripts and the alert hook.
- A render-proof script that forced the software browser onto the workstation's hardware GPU. It hung the GPU driver and
  froze the whole machine. `tools/xvfb_render_proof.sh` is the safe variant.

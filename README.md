# Video → 3D Scan

Turn a phone walk-around of a space into a navigable 3D model (GLB) and open it in a mobile-first web viewer.

**Status: works end to end — with problems we have not been able to solve. See [ISSUES.md](ISSUES.md). Help wanted.**

**Update:** the converter has been rewritten and the viewer repaired — details in [ISSUES.md](ISSUES.md).

- `pipeline/glb_build2.py` now reads the newest textured mesh, stands the model on its ground, drops what lies beneath
  it, crops far fragments, centres the model and writes a correctly aligned GLB. A test builds a synthetic scene and
  checks the whole of that end to end (`tools/check_converter.py`). `tools/render_room.py` draws a model with no
  browser, so a result can be looked at.
- The viewer keeps each model's scale to itself, measures only the surface you can see, and no longer switches its
  own cut tools off when the page loads in a hidden tab.
- `pipeline/runner.sh` now has the mesh step it was missing.
- What a corrected export of our reference scan shows: upright, centred, recognisable as the outside of a house —
  and still rough, because of the capture (ISSUES.md, issue 2). Issues 1 and 3 are open.

## What is here

| Folder | What it is |
|---|---|
| `viewer/` | Self-contained WebGL viewer (three.js r160, no build step). Orbit / zoom, crop walls, X-ray, ceiling cut for a dollhouse view, level dials, tap-to-measure with tape calibration (scale stored per model), preset views. Loads any GLB. |
| `tools/` | GLB surgery and diagnostics: phone-weight decimation, normals baking, UV checks, offline renders, headless render proof; `tidy_glb.py` (repair an existing GLB), `render_room.py` (draw a model with no browser), `uv_pick.py` (measure how the texture coordinates must be read), `check_converter.py` (the converter's test). |
| `pipeline/` | Reconstruction, as it ran: the OpenMVS Dockerfile, the stage runner, its watchdog, a status feed, the PLY→GLB converters, and the run log of our reference scan. Start at `pipeline/README.md`. |
| `docs/` | Pipeline, capture guide, phone weight gates, viewer hardening. |

## View a model

1. Put a GLB next to `viewer/index.html` named `scan.glb`, or pass it by URL.
2. Serve the folder over HTTP — ES modules do not load from `file://`:
   `python3 -m http.server 8080` → open `http://localhost:8080/viewer/`
3. URL parameters:

| Param | Meaning | Default |
|---|---|---|
| `?glb=<url>` | model to load | `scan.glb` |
| `?title=<text>` | heading shown top-left | "3D SCAN" |
| `?room=minX,minZ,maxX,maxZ` | bounds the crop-wall sliders work against, in model units | the model's bounding box |

`viewer/chooser.example.html` is a two-door landing page (phone build / full build) you can rename for your own files.

**No model files are included** — the scans we have are of private property.

## How a scan is made

Film → calibrated frames → OpenMVS in Docker (densify → mesh → refine → texture) → GLB builds (full and phone-weight) → this viewer.
The reconstruction is CPU-only; it needs memory (up to about 40 GB on our scan), not a GPU.
Details: `docs/pipeline.md`, `pipeline/README.md` and `docs/capture-guide.md`.

## Two viewer builds, on purpose

- `viewer/index.html` — the stable build.
- `viewer/viewer-earlier-build.html` — the earlier build that **hard-rebooted a flagship phone**. It loads no model unless you pass `?glb=`. Do not open it on a phone.

They differ by three settings. The list, and what we do not know about it, is in ISSUES.md.

## License

The code in this repository is all rights reserved; no license is granted yet.
The vendored three.js r160 files under `viewer/js/` are MIT — see `viewer/js/LICENSE-three.txt`.
OpenMVS and vcglib are not included; `pipeline/docker/Dockerfile` fetches them from their own repositories under their own licenses.

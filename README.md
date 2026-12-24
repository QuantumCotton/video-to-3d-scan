# Video → 3D Scan

Turn a phone walk-around of a space into a navigable 3D model (GLB) and open it in a mobile-first web viewer.

**Status: works end to end — with problems we have not been able to solve. See [ISSUES.md](ISSUES.md). Help wanted.**

## What is here

| Folder | What it is |
|---|---|
| `viewer/` | Self-contained WebGL viewer (three.js r160, no build step). Orbit / zoom, crop walls, X-ray, ceiling cut for a dollhouse view, level dials, tap-to-measure with tape calibration, preset views. Loads any GLB. |
| `tools/` | GLB surgery and diagnostics: phone-weight decimation, normals baking, UV checks, offline renders, headless render proof. |
| `docs/` | Pipeline, capture guide, phone weight gates, viewer hardening. |
| `pipeline/` | Reconstruction scripts — **being added** (they are on the capture workstation, currently offline). `docs/pipeline.md` documents the stage chain meanwhile. |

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
Details: `docs/pipeline.md` and `docs/capture-guide.md`.

## Two viewer builds, on purpose

- `viewer/index.html` — the stable build.
- `viewer/viewer-earlier-build.html` — the earlier build that **hard-rebooted a flagship phone**. It loads no model unless you pass `?glb=`. Do not open it on a phone.

They differ by three settings. The list, and what we do not know about it, is in ISSUES.md.

## License

The code in this repository is all rights reserved; no license is granted yet.
The vendored three.js r160 files under `viewer/js/` are MIT — see `viewer/js/LICENSE-three.txt`.

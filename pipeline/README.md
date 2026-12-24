# Reconstruction pipeline

This folder will hold the stage runner (`runner.sh`), its watchdog, the PLY→GLB converter (`glb_build.py`) and the deploy script. They live on the capture workstation, which is offline right now, and are being added.

Until then `docs/pipeline.md` documents the exact stage chain (OpenMVS: Interface → Densify → ReconstructMesh → Refine → TextureMesh) and the re-texture command.

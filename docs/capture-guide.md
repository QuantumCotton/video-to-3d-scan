# Capture guide — filming a scene so the scan comes out clean

- **Walk slowly.** Deliberate loops at two heights (chest height and again at eye level or above).
- **Overlap 60–80%** between consecutive frames, and show every surface from several angles.
- **Lock exposure and focus.** Avoid motion blur, glare and very uneven light.
- **Close the loop** — end where you started, so the camera solve is constrained.
- Hard subjects: shiny, transparent, or completely featureless surfaces.
- Our reference scan is 422 frames from one phone walk-around.

## Before blaming the pipeline
A model that "comes out broken" is usually the wrong footage, faithfully reconstructed. Montage about nine frames sampled across the video into one contact sheet and **look at it** before touching a single reconstruction setting. (We once ran a job expecting a kitchen, having fed it a video that was entirely the backyard — the solver registered nearly every frame and rebuilt the yard beautifully.)

A high registered-frame count proves the solver is healthy, not that the subject is right.

## Cheap checks on a finished model
- `tools/uv_check.py` — UV sanity (range, degenerate triangles, UV area).
- `tools/raster_points.py` — UV-coloured point renders straight from the GLB.
- `tools/render_full.py` — shaded stills at drone / ground / top poses.
- Mesh wiring: the fraction of triangles whose longest edge exceeds ~15% of the model's span. A healthy surface mesh is overwhelmingly short local edges; a high fraction means the triangle indexing itself is broken, and no viewer fix will help.
- `tools/headless_render_proof.sh <url>` — headless Chromium render check (software WebGL, no GPU needed). Marked UNVALIDATED until someone gets a clean first pass.

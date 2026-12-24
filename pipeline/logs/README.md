# The last run

Logs of the most recent run, 9 November 2026, and what its result measures. Earlier runs are not included.

| File | What it is |
|---|---|
| `last-run-mesh.log` | `ReconstructMesh` on the dense cloud — the mesh the run shipped |
| `last-run-texture.log` | `TextureMesh` on that mesh — the textured result |
| `last-run-result.txt` | what the output files measure: as the run left them, and through the fixed converter |

Both steps completed normally: an 882,942-triangle mesh with three 8192 × 8192 atlases.
The result went wrong one step later, in our PLY → GLB converter. Measurements are in `last-run-result.txt`;
cause and fix are in [ISSUES.md](../../ISSUES.md), issue 2.

## How the logs were edited

Removed: one `Camera model loaded` line per camera, progress lines carrying an ETA, and empty lines.
Replaced: file names with generic ones. Nothing else was changed.
On OpenMVS's lines the clock is UTC (local time was UTC−8).

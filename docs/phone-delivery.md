# Phone delivery — weight gates, payload receipts, GLB decimation

## Triage: the model loads but a phone shows a blank canvas
Work top-down; each cause has a distinct fingerprint:

1. **Loader stuck at "…0% (retry N)" forever, page UI fine** → the background GLB fetch is being blocked by HTTP basic auth. In-app browsers don't carry page-navigation credentials into JS fetch() — a desktop browser loads the identical bundle fine. Fix = serve the bundle from a URL that needs no login, not a viewer code change.
2. **The loaded-hint appears but the canvas shows only the clear color** → the render process died around first paint. Cause class: payload weight OOM. In these viewers the hint string is the LAST statement of the GLTFLoader success callback — its presence proves the model fully downloaded AND parsed on that device, so the failure is downstream of loading and NO JS error handler will ever fire (the render process itself died). Fix = measure the payload, ship a phone-weight build (below). Instrumentation cannot recover this one; only a lighter model can.
3. **Draws counted but geometry invisible** → clipping planes hiding the scene; the auto-unclip recovery in the hardened viewer covers it (see viewer-hardening.md).
4. **Geometry drawn white-on-white** → texture atlas failed to upload, often oversized for the GPU's `maxTextureSize`; the texture audit downscales oversized maps before upload.
5. **"GPU CONTEXT LOST" chip** → context died under memory pressure; the hardened viewer stops the render loop and shows a MANUAL reload chip — never an automatic reload, because context-loss → reload → re-crash loops freeze the whole phone.

## Payload receipt — run BEFORE choosing a fix
Parse the GLB container directly (stdlib + PIL): magic `0x46546C67`; chunks are `(uint32 len, uint32 type)` pairs after the 12-byte header — JSON chunk, then BIN chunk. Print: vertices + triangles (sum accessor counts over primitives), per-image mimeType + pixel dims + file bytes, decoded RAM = w×h×4 summed.

Then decide the lever. **File size lies**: a ~26MB GLB carried ~250-300MB transient load (geometry float buffers + decoded atlas + GPU upload). The whale in the v77 crop build was 1.05M triangles while textures were small — measure, don't assume. If textures are the whale, downscale atlases server-side instead of at runtime.

## Phone-weight build — decimate at the GLB level (never round-trip through trimesh)
Trimesh's GLB export drops PBR texture images entirely (exports 0 images) and can lose UVs — materials must NOT pass through a trimesh Scene round-trip. The working recipe operates on the container directly; `tools/build_phone_glb.sh` wraps all of it:

1. Per primitive: read POSITION / TEXCOORD_0 / indices from the BIN (respect accessor `byteOffset` + bufferView `byteOffset`; guard the normalized-u16 uv case).
2. `fast_simplification.simplify(positions, triangles.reshape(-1,3).astype(np.uint32), target_reduction=…)` — triangles MUST be 2-D (n,3) or it raises `must be 2 dimensional`; per-primitive share = TARGET_TOTAL × prim_tris / total_tris. Older versions lack `attrs`/`simplify_with_attributes` — don't depend on them; use the KDTree fallback.
3. UV transfer: `cKDTree(original_positions).query(new_vertices, k=1)` → `uv2 = original_uv[nearest]`. Nearest-vertex transfer keeps texturing; texture-chart seams may soften slightly — acceptable for a phone build.
4. Drop the NORMAL attribute entirely — these viewers use unlit `MeshBasicMaterial`, so normals are dead weight (~12 bytes/vertex) and the glTF normal attribute is optional.
5. Rebuild JSON + BIN from scratch: new accessors (POSITION accessor MUST carry min/max), uint32 indices, every bufferView 4-byte aligned; copy the original JPEG atlas bytes verbatim into NEW bufferViews and repoint each image's `bufferView` index — forgetting this leaves images pointing at garbage and validation dies with PIL `UnidentifiedImageError`.
6. Validate from disk: re-parse the WRITTEN file, triangles count matches, every accessor/image bufferView index in range, every atlas decodes via PIL, TEXCOORD_0 present on every primitive.
7. Ship: viewer loads the phone file with a fresh cache-bust query (`?p=N`), texture anisotropy trimmed 8 → 4 (mip GPU memory), deploy the full bundle, byte-verify live incl. GLB md5.

Budgets that pass on phones: ~350K triangles, decoded textures ≤~50MB. Keep the full-res GLB deployed next to the phone build (desktop comparison + gate history), and archive the pre-change viewer as a separate `-orig` file — the standing link points at whichever build phones should load next.

## Browser-side note for weight diagnosis
`setClearColor` exists in these viewers — a canvas showing only the clear color (near-white) is an EMPTY frame, and on a phone it is indistinguishable from a dead renderer process showing the page background. Desktop confirmation of 'the model was 86% loaded' says nothing about whether a phone survives first paint; only the payload receipt and a real phone run settle it.

## Remap + visual-proof notes
- **Re-laying-out a GLB with byte-copied bufferViews is the safe remap** — copy each source bufferView's bytes byte-identically into the new BIN, re-point accessors at the new views, and keep accessor `byteOffset` untouched: it is relative to ITS bufferView, so byte-identical copies keep every read valid, interleaved and multi-accessor views included. Rewriting views without preserving contents corrupts reads with no error at build time.
- **Per-primitive atlas mapping**: prim → `materials[prim.material].pbrMetallicRoughness.baseColorTexture.index` → `textures[i].source` → image; a silent fallback (prim order, 'last atlas') paints whole prims from the wrong atlas — symptom: a software-render proof showing a handful of flat colors instead of photo variety.
- **Software-rasterizer proofs (painter's algorithm, PIL polygons, centroid-UV fills) prove COVERAGE and contrast only** — never texture fidelity: centroid sampling quantizes color per triangle, and a near wall filling the frame legitimately shows few dominant colors. Read std / unique-colors / background-fraction as blank-vs-painted signal, nothing finer.
- **Stability ladder for crash-prone phones, cheapest lever first**: atlases down one step (decoded RAM = w×h×4) → `setPixelRatio(1)` → `antialias:false` → geometry decimation LAST (UV-chart smear; keep geometry byte-identical when the device already renders it). Ship every step as a NEW viewer+GLB pair — the standing URL points at whichever pair should load next.

# Viewer hardening — blank-screen diagnosis + self-reporting instrumentation

## Decision table — what the phone shows vs what it means

| Symptom | What it proves | First response |
|---|---|---|
| 'LOADING… 0% (retry N)' forever | Page loaded; the GLB fetch keeps failing — some in-app browsers don't pass page-level HTTP auth to `fetch()` (the HTML rides the top-level auth, `fetch()` does not) | Serve the bundle from a URL that needs no login |
| 'loaded ✓' hint + blank canvas filled with the page's `setClearColor` color | GLTFLoader success callback COMPLETED (the hint is its last statement): download, parse, camera framing, material build all done — nothing is reaching the framebuffer: clipping planes, oversized textures, or a dead context | Paint receipt → auto-unclip → texture audit (snippets below) |
| Blank canvas in the page BODY's color, no clear-color tint | WebGL context died at/near creation — the renderer never painted a frame | Context-loss guard + visible JS-error chip |
| 'FAILED:' banner or LDERR page title | Loader error path fired (`reportLoadError`) | Read the message; check the GLB URL + byte size live |
| Canvas 'white' but geometry may actually be present | Untextured MeshBasicMaterial renders flat white and fills the view exactly like an empty frame — indistinguishable by eye | texAudit separates it: 'atlas NONE' = texture layer dead; tris>0 + atlas listed = textures rendering white |

Diagnostic anchors inside the viewer HTML: the `'loaded ✓ …'` hint line is the LAST statement of the load callback — seeing it on screen proves everything before it finished, so the failure is render-side only. `renderer.setClearColor(...)` names the exact 'empty frame' color to expect in a screenshot. BUILD rule: keep load-completion markers at the END of the load callback so any phone report narrows the failure without devtools.

## Self-reporting hardening (ship with every new viewer)

Four blocks wired into the viewer HTML before first phone exposure. Reference builds: `viewer/index.html` (hardened) and `viewer/viewer-earlier-build.html` in this repo.

1. Chip + guards — insert right after `document.body.appendChild(renderer.domElement)`:

```js
window.__diag = { contextLost:false, texAudit:'', recovered:'' };
const d = document.createElement('div'); d.id='diagchip';
d.style.cssText='position:fixed;left:8px;bottom:96px;z-index:60;background:rgba(10,12,16,.88);color:#ffd9d9;font:12px/1.45 monospace;padding:7px 10px;border-radius:8px;display:none;max-width:92vw;white-space:pre-wrap';
document.body.appendChild(d);
renderer.domElement.addEventListener('webglcontextlost',(e)=>{ e.preventDefault(); window.__diag.contextLost=true;
  const eb=document.getElementById('diagchip'); if(eb){eb.style.display='block'; eb.textContent='GPU CONTEXT LOST — tap screen to restore';}});
renderer.domElement.addEventListener('webglcontextrestored',()=>{ window.__diag.contextLost=false; location.reload(); });
renderer.domElement.addEventListener('pointerdown',()=>{ if(window.__diag.contextLost){ const x=renderer.getContext().getExtension('WEBGL_lose_context'); x&&x.restoreContext(); }});
window.addEventListener('error',(ev)=>{ const eb=document.getElementById('diagchip');
  if(eb){eb.style.display='block'; eb.textContent='JS ERROR: '+String(ev.message||'').slice(0,140);}});
```

2. Texture audit — insert inside the load callback right after the material traverse:

```js
const maxTex = renderer.capabilities.maxTextureSize || 4096;
const seen = new Map(); let over = 0, nMaps = 0;
for (const m of modelMats) {
  const img = m.map && m.map.image; if (!img || !img.width) continue;
  nMaps++; const key = img.width+'x'+img.height; seen.set(key,(seen.get(key)||0)+1);
  if (img.width > maxTex || img.height > maxTex) {   // oversized atlas renders WHITE on phones
    const s = maxTex / Math.max(img.width, img.height);
    const c = document.createElement('canvas');
    c.width = Math.floor(img.width*s); c.height = Math.floor(img.height*s);
    c.getContext('2d').drawImage(img,0,0,c.width,c.height);
    m.map.image = c; m.map.needsUpdate = true; over++;
  }
}
window.__diag.texAudit = 'GPU max tex '+maxTex+'px · meshes '+modelMats.length+' · mapped '+nMaps+' · atlas '+([...seen.keys()].join(' + ')||'NONE')+(over?' · downscaled '+over:'');
```

3. Paint receipt + auto-recovery — insert at the END of the load callback (after the hint line):

```js
setTimeout(() => {
  const inf = renderer.info.render;                        // counts reflect the LAST rendered frame
  const lost = renderer.getContext().isContextLost();
  const eb = document.getElementById('diagchip');
  if ((inf.triangles||0) === 0) {
    renderer.localClippingEnabled = false;                 // suspect #1: material clippingPlanes hiding the room
    for (const m of modelMats) m.clippingPlanes = null;
    renderer.render(scene, camera);
    if ((renderer.info.render.triangles||0) > 0) {
      window.__diag.recovered = 'clipping was hiding the room';
      if (eb){eb.style.display='block'; eb.textContent='room was clipped out — cuts disabled, room restored';}
    } else if (eb){eb.style.display='block';
      eb.textContent='paint: '+inf.calls+' draws · still empty · '+window.__diag.texAudit+(lost?' · CONTEXT LOST':'');}
  }
}, 2500);
```

## Techniques

- **Instrument the page, not the harness.** For WebGL-heavy pages, external JS evaluation starves whenever the page parses a big GLB or spins its render loop (evaluate needs the main thread; heavy viewers barely yield it) — bake diagnostics INTO the page (`__diag` object + chip + console lines) so the report exists without any devtools, which is also the only option on a phone.
- **Patch viewers by string surgery with count-verified anchors, then `node --check` the extracted module block** (write it to `.mjs` so node parses the imports) before any deploy.
- **Update the phone door in place, keep the original.** New hardening replaces the viewer at the SAME URL with the earlier build preserved as a sibling file — byte-verify both live (changed md5 on the hardened page, unchanged on the original).
- **The GLB cache-bust query (e.g. `?g=1`) decouples viewer deploys from model downloads** — a viewer-only redeploy never re-downloads the model.
- **Staging rebuilds FULLY from the live tree on every phone-door deploy** (fetch all files fresh, rewrite the redirect index, THEN overlay the patched viewer) — a partial or stale staging dir silently drops files from the published site.

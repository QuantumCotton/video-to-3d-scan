#!/usr/bin/env bash
# STATUS: UNVALIDATED — the first full run was still in flight when this was filed.
# Run it once end-to-end and confirm a 'SCENE PAINTED' verdict before trusting outputs.
#
# Headless pixel-verdict for a viewer page: loads the URL in headless Chromium
# (SwiftShader WebGL, no GPU needed), waits through fetch+parse, reads the page's
# own paint-stamp chip + console, screenshots, and prints a pixel-stat verdict.
# Usage: headless_render_proof.sh <viewer-url> [out.png] [wait-ms]
set -e
URL="${1:?usage: headless_render_proof.sh <viewer-url> [out.png] [wait-ms]}"
OUT="${2:-/tmp/render_proof.png}"
WAIT="${3:-75000}"
VENV=~/glbvenv
[ -x "$VENV/bin/python" ] || VENV="$HOME/.venv"   # adjust to the box's venv
if ! "$VENV/bin/python" -c "import playwright" 2>/dev/null; then
  "$VENV/bin/pip" install --quiet playwright
  "$VENV/bin/python" -m playwright install chromium
fi
"$VENV/bin/python" - "$URL" "$OUT" "$WAIT" <<'PYEOF'
import asyncio, json, sys
from playwright.async_api import async_playwright
URL, OUT, WAIT = sys.argv[1], sys.argv[2], int(sys.argv[3])
async def main():
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(args=[
            '--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader',
            '--no-sandbox', '--disable-dev-shm-usage'])
        page = await browser.new_page(viewport={'width': 420, 'height': 860})
        logs = []
        page.on('console', lambda m: logs.append(f"{m.type}: {m.text[:200]}"))
        page.on('pageerror', lambda e: logs.append(f"PAGEERROR: {str(e)[:200]}"))
        await page.goto(URL, timeout=60000)
        await page.wait_for_timeout(WAIT)
        state = await page.evaluate('''() => ({title: document.title,
            diag: window.__diag || null,
            err: (document.getElementById('err')||{textContent:''}).textContent,
            hint: (document.getElementById('hint')||{textContent:''}).textContent,
            canvases: document.querySelectorAll('canvas').length})''')
        await page.screenshot(path=OUT)
        await browser.close()
        print("STATE:", json.dumps(state)[:600])
        print("CONSOLE:")
        for l in logs[-12:]:
            print("  ", l)
asyncio.run(main())
PYEOF
python3 - "$OUT" <<'PYEOF'
import sys
import numpy as np
from PIL import Image
arr = np.asarray(Image.open(sys.argv[1]).convert('RGB'))
gray = arr.mean(axis=2)
clear = (np.abs(arr - np.array([223,227,232])).sum(axis=2) < 18).mean()
white = (arr > 250).all(axis=2).mean()
uniq = len(np.unique(arr[::5,::5].reshape(-1,3), axis=0))
print(f"PIXELS: std {gray.std():.1f} | clear-bg {clear:.3f} | pure-white {white:.3f} | unique colors {uniq:,}")
print("VERDICT:", "SCENE PAINTED" if gray.std() > 25 and uniq > 300 else "BLANK/BROKEN — read STATE/CONSOLE above")
PYEOF

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Chụp 1 góc cận cảnh riêng khu vực vừa nâng cấp LOD3 để kiểm định thị giác."""
import argparse
import base64
import functools
import pathlib
import sys
import threading
import time
from http.server import ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import qa_visual_suite as qvs  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--x", type=float, required=True)
    ap.add_argument("--z", type=float, required=True)
    ap.add_argument("--dist", type=float, default=600.0)
    ap.add_argument("--yaw", type=float, default=-0.45)
    ap.add_argument("--pitch", type=float, default=0.52)
    ap.add_argument("--minutes", type=int, default=930)
    ap.add_argument("--night", type=int, default=38)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    from playwright.sync_api import sync_playwright
    handler = functools.partial(qvs.QuietHandler, directory=str(ROOT))
    server = qvs.HighBacklogHTTPServer(("127.0.0.1", 0), handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{port}/index.html"

    exe = qvs.find_chromium_executable()
    chrome_args = ["--enable-webgl", "--ignore-gpu-blocklist", "--disable-dev-shm-usage", "--headless=new", "--window-position=-32000,-32000", "--disable-gpu-sandbox"]
    launch_kw = {"headless": True, "args": chrome_args}
    if exe:
        launch_kw["executable_path"] = exe

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(**launch_kw)
            ctx = browser.new_context(viewport={"width": 1280, "height": 720}, device_scale_factor=1)
            page = ctx.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_function("() => window.__hcmcViewer && window.__hcmcViewer.setPaused", timeout=40000)
            page.evaluate("() => window.__hcmcViewer.setPaused(true)")
            page.evaluate(f"() => window.__hcmcViewer.setView({args.x}, {args.z}, {args.dist}, {args.yaw}, {args.pitch}, {args.minutes}, {args.night})")
            time.sleep(1.5)
            deadline = time.time() + 40.0
            while time.time() < deadline:
                st = page.evaluate("() => window.__hcmcViewer.getStats()")
                if st.get("tilesLoaded", 0) >= 15 and st.get("pendingLoads", 0) <= 10:
                    break
                time.sleep(0.35)
            time.sleep(1.5)
            b64 = page.evaluate("() => window.__hcmcViewer.captureCanvas()")
            st = page.evaluate("() => window.__hcmcViewer.getStats()")
            out_p = pathlib.Path(args.out)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_bytes(base64.b64decode(b64.split(",", 1)[1]))
            print(f"[CAPTURE] {out_p.name} | mbs={st.get('microblocksLoaded')} lms={st.get('landmarksLoaded')} tris={st.get('triangles')}")
            browser.close()
    finally:
        server.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

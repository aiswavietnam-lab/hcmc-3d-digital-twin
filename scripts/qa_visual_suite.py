#!/usr/bin/env python3
"""
qa_visual_suite.py — HCMC 3D Digital Twin Automated Visual & Regression QA Suite
Designed for scheduled Antigravity Cloud QA runs & pre-release verification.

Performs:
  1) Static & Asset Integrity Gate:
     - JS syntax check (js/pbr_studio_engine.js, js/hcmc_viewer.js)
     - 2D FFT anti-checkerboard PBR audit (assets/pbr/roof_*_albedo.jpg)
     - api/world-index.json URL integrity (0 missing files) & GitHub Pages 1GB size budget
  2) Headless Chromium WebGL Visual Suite (6 mandatory views incl. 3 close-ups at 360-760m):
     - 01_closeup_binhthanh_apartments_day.png  (dist=380m — roof PBR, wall UVs, whole-building cutouts)
     - 02_closeup_q4_tubehouses_day.png         (dist=360m — clay/metal/concrete roofs, canal Z-fighting)
     - 03_closeup_q1_microblocks_day.png        (dist=760m — LOD3 Q1 microblocks & winding integrity)
     - 04_overview_q1_saigon_river_day.png      (dist=1450m — Q1 CBD, Saigon River, Thu Thiem, Ba Son)
     - 05_outer_tansonnhhat_ring2_day.png       (dist=1900m — Tan Son Nhat runway & Ring 2 UINT8 color)
     - 06_q1_saigon_night.png                   (dist=1150m — 21:00 Saigon night emissive & reflections)
  3) Runtime Assertions:
     - 0 pageerror, 0 console error, 0 HTTP >= 400
     - Writes structured qa_report.json to --out directory (default: /tmp/hcmc_qa_visual)
"""
from __future__ import annotations

import argparse
import base64
import functools
import json
import os
import pathlib
import shutil
import subprocess
import sys
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parents[1]
LIVE_URL = "https://aiswavietnam-lab.github.io/hcmc-3d-digital-twin/"

# 6 mandatory QA camera presets: (filename, (x, z, dist, yaw, pitch, minutes, nightPct), min_tiles, min_mbs, min_lms)
QA_VIEWS = [
    ("01_closeup_binhthanh_apartments_day", (1950, -1450, 380, 0.45, 0.72, 1000, 38), 10, 0, 12),
    ("02_closeup_q4_tubehouses_day",        (-650,  1550, 360, 0.55, 0.72, 1000, 38), 14, 0, 16),
    ("03_closeup_q1_microblocks_day",       (-680,  -240, 760, 0.52, 0.54,  910, 38), 16, 12, 24),
    ("04_overview_q1_saigon_river_day",     ( 350,   350, 1450, 0.72, 0.50,  910, 38), 18, 12, 30),
    ("05_outer_tansonnhhat_ring2_day",      (-4250, -4500, 1900, 0.55, 0.62,  870, 38), 14, 0, 20),
    ("06_q1_saigon_night",                  ( 450,   200, 1150, 0.72, 0.50, 1260, 85), 16, 12, 30),
]


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass


class HighBacklogHTTPServer(ThreadingHTTPServer):
    request_queue_size = 128


def compute_publish_size_mb() -> float:
    total = 0
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in (".git", "__pycache__", "node_modules")]
        for fn in filenames:
            try:
                total += (pathlib.Path(dirpath) / fn).stat().st_size
            except OSError:
                pass
    return round(total / (1024 * 1024), 2)


def run_static_checks() -> dict:
    errors: list[str] = []

    # 1. JS syntax check
    for js_rel in ("js/pbr_studio_engine.js", "js/hcmc_viewer.js"):
        r = subprocess.run(["node", "--check", str(ROOT / js_rel)], capture_output=True, text=True)
        if r.returncode != 0:
            errors.append(f"JS syntax error in {js_rel}: {r.stderr.strip()}")

    # 2. 2D FFT anti-checkerboard PBR audit
    r_pbr = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "sync_from_drive.py"), "--audit-pbr"],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
    )
    if r_pbr.returncode != 0:
        errors.append(f"PBR anti-checkerboard audit failed: {(r_pbr.stdout + r_pbr.stderr).strip()}")

    # 3. world-index.json URL integrity
    wi_path = ROOT / "api" / "world-index.json"
    missing_urls: list[str] = []
    stats = {}
    if not wi_path.exists():
        errors.append("Missing api/world-index.json")
    else:
        wi = json.loads(wi_path.read_text(encoding="utf-8"))
        stats = wi.get("stats", {})
        for group_key, url_fields in (
            ("tiles", ("glb_url", "scatter_url", "satellite_url", "traffic_url")),
            ("landmarks", ("glb_url",)),
            ("microblocks", ("glb_url",)),
        ):
            for item in wi.get(group_key, []):
                for uf in url_fields:
                    u = item.get(uf)
                    if not u:
                        continue
                    rel = u.lstrip("./")
                    if not (ROOT / rel).exists():
                        missing_urls.append(rel)
        if missing_urls:
            errors.append(f"{len(missing_urls)} missing asset URLs in api/world-index.json: {missing_urls[:5]}")

    # 4. Publish size check (< 995 MB hard limit for GitHub Pages 1 GB budget)
    size_mb = compute_publish_size_mb()
    if size_mb > 995.0:
        errors.append(f"Publish size {size_mb:.1f} MB exceeds safe GitHub Pages threshold (995 MB)")

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "pbr_audit_output": r_pbr.stdout.strip(),
        "publish_size_mb": size_mb,
        "missing_urls_count": len(missing_urls),
        "world_index_stats": stats,
    }


def find_chromium_executable() -> str | None:
    if sys.platform == "win32":
        win_cands = [
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        ]
        for cand in win_cands:
            if cand and pathlib.Path(cand).exists():
                return cand
    for cand in ("/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser"):
        if shutil.which(cand) or pathlib.Path(cand).exists():
            return cand
    return None


def run_webgl_suite(mode: str, out_dir: pathlib.Path, live_url: str) -> dict:
    from playwright.sync_api import sync_playwright

    out_dir.mkdir(parents=True, exist_ok=True)
    server = None
    target_url = live_url
    if mode == "local":
        handler = functools.partial(QuietHandler, directory=str(ROOT))
        server = HighBacklogHTTPServer(("127.0.0.1", 0), handler)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        target_url = f"http://127.0.0.1:{port}/index.html"

    page_errors: list[str] = []
    console_errors: list[str] = []
    http_errors: list[dict] = []
    captures: list[dict] = []

    exe = find_chromium_executable()
    chrome_args = [
        "--enable-webgl",
        "--ignore-gpu-blocklist",
        "--disable-dev-shm-usage",
    ]
    if sys.platform == "win32":
        chrome_args.extend([
            "--headless=new",
            "--window-position=-32000,-32000",
            "--disable-gpu-sandbox",
        ])
    else:
        chrome_args.extend([
            "--use-gl=angle",
            "--use-angle=swiftshader",
            "--enable-unsafe-swiftshader",
            "--no-sandbox",
            "--disable-gpu-sandbox",
        ])
    launch_kwargs: dict = {
        "headless": True,
        "args": chrome_args,
    }
    if exe:
        launch_kwargs["executable_path"] = exe

    t_start = time.time()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(**launch_kwargs)
            ctx = browser.new_context(viewport={"width": 1280, "height": 720}, device_scale_factor=1)
            page = ctx.new_page()
            page.on("pageerror", lambda err: page_errors.append(str(err)))
            page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
            page.on(
                "response",
                lambda resp: http_errors.append({"status": resp.status, "url": resp.url})
                if resp.status >= 400
                else None,
            )

            page.goto(target_url, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_function("() => window.__hcmcViewer && window.__hcmcViewer.setPaused", timeout=40000)
            page.evaluate("() => window.__hcmcViewer.setPaused(true)")

            for name, view, min_tiles, min_mbs, min_lms in QA_VIEWS:
                t_v = time.time()
                x, z, dist, yaw, pitch, minutes, night_pct = view
                page.evaluate(f"() => window.__hcmcViewer.setView({x}, {z}, {dist}, {yaw}, {pitch}, {minutes}, {night_pct})")
                time.sleep(1.0)  # allow dynamic streamer to enqueue new tiles/landmarks around target

                # Wait up to 50s per view for tiles, microblocks, landmarks & newly enqueued nearby loads
                deadline = time.time() + 50.0
                st = {}
                while time.time() < deadline:
                    st = page.evaluate("() => window.__hcmcViewer.getStats()")
                    ok_t = st.get("tilesLoaded", 0) >= min_tiles
                    ok_m = st.get("microblocksLoaded", 0) >= min_mbs
                    ok_l = st.get("landmarksLoaded", 0) >= min_lms
                    ok_q = st.get("pendingLoads", 0) <= (25 if dist >= 1600 else 95)
                    if ok_t and ok_m and ok_l and ok_q:
                        break
                    time.sleep(0.35)

                time.sleep(1.2)
                b64 = page.evaluate("() => window.__hcmcViewer.captureCanvas()")
                img_path = out_dir / f"{name}.png"
                img_path.write_bytes(base64.b64decode(b64.split(",", 1)[1]))
                st = page.evaluate("() => window.__hcmcViewer.getStats()")
                elapsed = round(time.time() - t_v, 1)
                print(
                    f"[QA VIEW] {name}.png ({elapsed}s) | tiles={st.get('tilesLoaded')} "
                    f"mbs={st.get('microblocksLoaded')} lms={st.get('landmarksLoaded')} "
                    f"tris={st.get('triangles')}",
                    flush=True,
                )
                captures.append({
                    "name": name,
                    "path": str(img_path),
                    "elapsed_s": elapsed,
                    "view": {"x": x, "z": z, "dist": dist, "minutes": minutes, "night_pct": night_pct},
                    "stats": st,
                })

            browser.close()
    finally:
        if server is not None:
            server.shutdown()

    return {
        "ok": len(page_errors) == 0 and len(console_errors) == 0 and len(http_errors) == 0,
        "mode": mode,
        "elapsed_total_s": round(time.time() - t_start, 1),
        "page_errors": page_errors,
        "console_errors": console_errors,
        "http_errors": http_errors,
        "captures": captures,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="HCMC 3D Digital Twin Automated Visual & Regression QA Suite")
    parser.add_argument("--mode", choices=["local", "live"], default="local", help="Chạy kiểm thử trên bản cục bộ hay trang GitHub Pages live")
    parser.add_argument("--url", default=LIVE_URL, help="URL live khi chạy --mode live")
    parser.add_argument("--out", default="/tmp/hcmc_qa_visual", help="Thư mục xuất ảnh PNG và qa_report.json (nằm ngoài repo)")
    parser.add_argument("--skip-webgl", action="store_true", help="Chỉ chạy kiểm định tĩnh (JS, FFT PBR, world-index, dung lượng)")
    args = parser.parse_args()

    out_dir = pathlib.Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    static_res = run_static_checks()
    print(
        f"[QA STATIC] ok={static_res['ok']} | size={static_res['publish_size_mb']}MB | "
        f"missing_urls={static_res['missing_urls_count']} | {static_res['pbr_audit_output']}",
        flush=True,
    )
    if static_res["errors"]:
        for err in static_res["errors"]:
            print(f"  [FAIL] {err}", flush=True)

    webgl_res = None
    if not args.skip_webgl:
        webgl_res = run_webgl_suite(args.mode, out_dir, args.url)
        print(
            f"[QA WEBGL] ok={webgl_res['ok']} | page_errors={len(webgl_res['page_errors'])} "
            f"console_errors={len(webgl_res['console_errors'])} http>=400={len(webgl_res['http_errors'])} "
            f"({webgl_res['elapsed_total_s']}s)",
            flush=True,
        )

    overall_ok = static_res["ok"] and (True if webgl_res is None else webgl_res["ok"])
    report = {
        "overall_ok": overall_ok,
        "static": static_res,
        "webgl": webgl_res,
    }
    report_path = out_dir / "qa_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[QA REPORT] Written to {report_path} (overall_ok={overall_ok})", flush=True)
    return 0 if overall_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

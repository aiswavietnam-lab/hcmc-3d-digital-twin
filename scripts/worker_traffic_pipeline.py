#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
worker_traffic_pipeline.py — Chạy pipeline dựng, chuẩn hóa, nén Draco và kiểm định
chi tiết giao thông 3D (TF_<TILE_ID>.glb) cô lập theo từng nhóm (G01..G20).

Tuyệt đối KHÔNG ghi vào bất kỳ tệp dùng chung nào để an toàn tuyệt đối khi chạy
song song đồng thời 20 nhóm subagent.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import shutil
import subprocess
import sys
import time
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT / "scripts"
WORKER_JS = SCRIPTS_DIR / "draco_compress_worker.mjs"
ASSETS_TRAFFIC_DIR = ROOT / "assets" / "traffic"
STAGE_RAW_DIR = pathlib.Path(
    r"D:\MAA\HCMC_3D_DIGITAL_TWIN\OUTPUT\01_SAN_PHAM_TRUC_QUAN\drive_uncompressed_stage\traffic_network"
)
META_DIR = pathlib.Path(r"D:\MAA\HCMC_3D_DIGITAL_TWIN\OUTPUT\02_NHAT_KY_HE_THONG_AI\traffic_meta")
WORKER_TMP_ROOT = pathlib.Path(r"D:\MAA\HCMC_3D_DIGITAL_TWIN\OUTPUT\02_NHAT_KY_HE_THONG_AI\worker_tmp")
WORKER_REPORT_ROOT = pathlib.Path(r"D:\MAA\HCMC_3D_DIGITAL_TWIN\OUTPUT\02_NHAT_KY_HE_THONG_AI\worker_reports")
DRACO_LOCK_DIR = pathlib.Path(r"D:\MAA\HCMC_3D_DIGITAL_TWIN\OUTPUT\02_NHAT_KY_HE_THONG_AI\draco_locks")
SHARED_TMP_D = pathlib.Path(r"D:\MAA\HCMC_3D_DIGITAL_TWIN\OUTPUT\02_NHAT_KY_HE_THONG_AI\tmp")
TOOLS_NODE_MODULES = r"D:\MAA\HCMC_3D_DIGITAL_TWIN\tools_env\node_modules"

sys.path.insert(0, str(SCRIPTS_DIR))
import build_tile_traffic_detail as btd  # noqa: E402
import sync_from_drive as sfd  # noqa: E402


def _acquire_draco_slot(group_id: str, max_slots: int = 6) -> pathlib.Path:
    DRACO_LOCK_DIR.mkdir(parents=True, exist_ok=True)
    while True:
        now = time.time()
        for i in range(max_slots):
            lp = DRACO_LOCK_DIR / f"slot_{i}.lock"
            try:
                if lp.exists() and (now - lp.stat().st_mtime) > 120.0:
                    lp.unlink(missing_ok=True)
            except OSError:
                pass
            try:
                fd = os.open(str(lp), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(f"TF_{group_id}:{os.getpid()}:{now:.2f}\n")
                return lp
            except FileExistsError:
                continue
            except OSError:
                continue
        time.sleep(0.35)


def _atomic_copy(src: pathlib.Path, dst: pathlib.Path, tag: str) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp_dst = dst.with_name(f"{dst.name}.tmp.{tag}")
    shutil.copy2(src, tmp_dst)
    os.replace(tmp_dst, dst)


def main() -> int:
    parser = argparse.ArgumentParser(description="Chạy pipeline dựng giao thông 3D theo nhóm subagent")
    parser.add_argument("--group-id", required=True)
    parser.add_argument("--tiles", nargs="+", required=True)
    parser.add_argument("--skip-drive-copy", action="store_true")
    args = parser.parse_args()

    gid = args.group_id.strip()
    t0 = time.time()
    STAGE_RAW_DIR.mkdir(parents=True, exist_ok=True)
    META_DIR.mkdir(parents=True, exist_ok=True)
    ASSETS_TRAFFIC_DIR.mkdir(parents=True, exist_ok=True)
    WORKER_REPORT_ROOT.mkdir(parents=True, exist_ok=True)

    tmp_dir = WORKER_TMP_ROOT / f"TF_{gid}"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir, ignore_errors=True)
    tmp_dir.mkdir(parents=True, exist_ok=True)

    build_meta: dict[str, dict[str, Any]] = {}
    jobs: list[dict[str, Any]] = []
    errors: list[str] = []

    try:
        for tid in args.tiles:
            raw_p = STAGE_RAW_DIR / f"TF_{tid}.glb"
            meta_p = META_DIR / f"{tid}.json"
            res = btd.build_tile_traffic(tid, raw_p, meta_p)
            if not res.get("valid"):
                errors.append(f"{tid}: GLB raw không hợp lệ ({res.get('note')})")
                continue
            tmp_p = tmp_dir / f"TF_{tid}.glb"
            shutil.copy2(raw_p, tmp_p)
            san = sfd.sanitize_microblock_glb(tmp_p)
            res["flipped_sanitized"] = int(san.get("flipped_tris", 0))
            res["raw_bytes"] = raw_p.stat().st_size
            res["tmp_path"] = str(tmp_p)
            build_meta[tid] = res
            jobs.append({"filePath": str(tmp_p), "kind": "traffic", "force": True})

        if not jobs:
            raise RuntimeError(f"[{gid}] Không dựng được ô giao thông nào: {errors}")

        jobs_manifest = tmp_dir / "jobs.json"
        jobs_manifest.write_text(json.dumps(jobs, ensure_ascii=False, indent=2), encoding="utf-8")

        SHARED_TMP_D.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ)
        env["HCMC_TOOLS_NODE_MODULES"] = TOOLS_NODE_MODULES
        env["NODE_OPTIONS"] = "--max-old-space-size=512"
        env["VIPS_CONCURRENCY"] = "1"
        env["UV_THREADPOOL_SIZE"] = "1"
        env["TEMP"] = str(SHARED_TMP_D)
        env["TMP"] = str(SHARED_TMP_D)
        env["TMPDIR"] = str(SHARED_TMP_D)

        draco_results = None
        last_err = ""
        for attempt in range(1, 4):
            lock_p = _acquire_draco_slot(gid, max_slots=6)
            try:
                proc = subprocess.run(
                    ["node", str(WORKER_JS), str(jobs_manifest)],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    env=env,
                )
            finally:
                try:
                    lock_p.unlink(missing_ok=True)
                except OSError:
                    pass
            if proc.returncode == 0:
                lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
                parsed_res = json.loads(lines[-1])
                if all(r.get("ok") for r in parsed_res):
                    draco_results = parsed_res
                    break
                last_err = "; ".join(str(r.get("error")) for r in parsed_res if not r.get("ok"))
            else:
                last_err = f"exit={proc.returncode} {proc.stdout[-250:]} {proc.stderr[-250:]}"
            time.sleep(1.2)

        if draco_results is None:
            raise RuntimeError(f"[{gid}] Draco thất bại: {last_err}")

        draco_by_name = {pathlib.Path(r["filePath"]).name: r for r in draco_results}
        tile_reports = []
        tot_raw = tot_draco = tot_tris = tot_lights = tot_sigs = 0

        for tid in args.tiles:
            if tid not in build_meta:
                tile_reports.append({"tile_id": tid, "valid": False, "error": "build_failed"})
                continue
            meta = build_meta[tid]
            tmp_p = pathlib.Path(meta["tmp_path"])
            dr_res = draco_by_name.get(tmp_p.name, {})
            ok_v, note_v = sfd.is_valid_glb(tmp_p)
            parsed = sfd._parse_glb_header_and_json(tmp_p)
            has_draco = bool(parsed and "KHR_draco_mesh_compression" in parsed[1].get("extensionsUsed", []))
            new_sz = tmp_p.stat().st_size
            if not (ok_v and has_draco and new_sz <= 165 * 1024):
                err = f"{tid}: fail post-draco (ok={ok_v} '{note_v}', draco={has_draco}, size={new_sz})"
                errors.append(err)
                tile_reports.append({"tile_id": tid, "valid": False, "error": err})
                continue

            _atomic_copy(tmp_p, ASSETS_TRAFFIC_DIR / f"TF_{tid}.glb", gid)
            tot_raw += meta["raw_bytes"]
            tot_draco += new_sz
            tot_tris += meta["tris"]
            tot_lights += len(meta["streetlights"])
            tot_sigs += len(meta["signals"])
            tile_reports.append({
                "tile_id": tid,
                "valid": True,
                "tris": meta["tris"],
                "raw_kb": meta["raw_kb"],
                "draco_kb": round(new_sz / 1024.0, 2),
                "lights": len(meta["streetlights"]),
                "signals": len(meta["signals"]),
                "intersections": meta["intersections"],
            })

        all_valid = (len(errors) == 0) and (len(tile_reports) == len(args.tiles)) and all(t.get("valid") for t in tile_reports)
        report = {
            "group_id": gid,
            "count": len(args.tiles),
            "valid_count": sum(1 for t in tile_reports if t.get("valid")),
            "all_valid": all_valid,
            "total_raw_kb": round(tot_raw / 1024.0, 2),
            "total_draco_kb": round(tot_draco / 1024.0, 2),
            "total_tris": tot_tris,
            "total_lights": tot_lights,
            "total_signals": tot_sigs,
            "elapsed_sec": round(time.time() - t0, 2),
            "errors": errors,
            "tiles": tile_reports,
        }
        (WORKER_REPORT_ROOT / f"traffic_{gid}.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(
            f"[{gid}] DONE valid={report['valid_count']}/{report['count']} raw={report['total_raw_kb']}KB -> draco={report['total_draco_kb']}KB "
            f"tris={tot_tris} lights={tot_lights} sigs={tot_sigs} ({report['elapsed_sec']}s)"
        )
        return 0 if all_valid else 1
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())

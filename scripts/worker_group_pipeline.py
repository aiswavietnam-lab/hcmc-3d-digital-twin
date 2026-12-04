#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
worker_group_pipeline.py — Công cụ dựng, chuẩn hóa hình học, nén Draco và
đồng bộ Google Drive cô lập theo từng nhóm (G01..G10) cho HCMC 3D Digital Twin.

Tuyệt đối KHÔNG ghi vào bất kỳ tệp dùng chung nào (drive_state.json,
api/world-index.json, state/LOCAL_UPGRADE_LOG.json, .git) để an toàn khi chạy
song song đồng thời nhiều nhóm subagent.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT / "scripts"
WORKER_JS = SCRIPTS_DIR / "draco_compress_worker.mjs"
ASSETS_MB_DIR = ROOT / "assets" / "microblocks"
DRIVE_DEFAULT = pathlib.Path(r"I:\My Drive\02 JOB\02 WORKING\VIBE CODE\HCMC_3D_DIGITAL_TWIN")
STAGE_RAW_DIR = pathlib.Path(
    r"D:\MAA\HCMC_3D_DIGITAL_TWIN\OUTPUT\01_SAN_PHAM_TRUC_QUAN\drive_uncompressed_stage\lod3_microblocks_q1"
)
WORKER_TMP_ROOT = pathlib.Path(r"D:\MAA\HCMC_3D_DIGITAL_TWIN\OUTPUT\02_NHAT_KY_HE_THONG_AI\worker_tmp")
WORKER_REPORT_ROOT = pathlib.Path(r"D:\MAA\HCMC_3D_DIGITAL_TWIN\OUTPUT\02_NHAT_KY_HE_THONG_AI\worker_reports")
DRACO_LOCK_DIR = pathlib.Path(r"D:\MAA\HCMC_3D_DIGITAL_TWIN\OUTPUT\02_NHAT_KY_HE_THONG_AI\draco_locks")
SHARED_TMP_D = pathlib.Path(r"D:\MAA\HCMC_3D_DIGITAL_TWIN\OUTPUT\02_NHAT_KY_HE_THONG_AI\tmp")
TOOLS_NODE_MODULES = r"D:\MAA\HCMC_3D_DIGITAL_TWIN\tools_env\node_modules"


def _acquire_draco_slot(group_id: str, max_slots: int = 6) -> pathlib.Path:
    DRACO_LOCK_DIR.mkdir(parents=True, exist_ok=True)
    while True:
        now = time.time()
        for i in range(max_slots):
            lp = DRACO_LOCK_DIR / f"slot_{i}.lock"
            try:
                if lp.exists() and (now - lp.stat().st_mtime) > 150.0:
                    lp.unlink(missing_ok=True)
            except OSError:
                pass
            try:
                fd = os.open(str(lp), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(f"{group_id}:{os.getpid()}:{now:.2f}\n")
                return lp
            except FileExistsError:
                continue
            except OSError:
                continue
        time.sleep(0.4)

sys.path.insert(0, str(SCRIPTS_DIR))
import build_lod3_microblock as blm  # noqa: E402
import sync_from_drive as sfd  # noqa: E402


def _compute_microblock_bounds(block_id: str, tile_specs: dict[str, Any]) -> dict[str, float]:
    m = re.match(r"M_([EW]\d{2}_[NS]\d{2})_C(\d+)_R(\d+)", block_id)
    if not m:
        raise ValueError(f"Mã tiểu ô không hợp lệ: {block_id}")
    parent_tid = "T_" + m.group(1)
    col, row = int(m.group(2)), int(m.group(3))
    sp = tile_specs.get(parent_tid)
    if not sp or "bounds" not in sp:
        raise KeyError(f"Không tìm thấy thông số biên cho ô cha {parent_tid}")
    pb = sp["bounds"]
    mx0 = float(pb["x_min"]) + col * 500.0
    mz0 = float(pb["z_min"]) + row * 500.0
    return {
        "x_min": mx0,
        "x_max": mx0 + 500.0,
        "z_min": mz0,
        "z_max": mz0 + 500.0,
    }


def _atomic_copy_to_assets(src_file: pathlib.Path, dst_file: pathlib.Path, group_id: str) -> None:
    dst_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_dst = dst_file.with_name(f"{dst_file.name}.tmp.{group_id}")
    shutil.copy2(src_file, tmp_dst)
    os.replace(tmp_dst, dst_file)


def _count_glb_tris(glb_path: pathlib.Path) -> int:
    parsed = sfd._parse_glb_header_and_json(glb_path)
    if not parsed:
        return 0
    _, g, _ = parsed
    accs = g.get("accessors", [])
    tris = 0
    for m in g.get("meshes", []):
        for pr in m.get("primitives", []):
            ii = pr.get("indices")
            if ii is not None and ii < len(accs):
                tris += int(accs[ii].get("count", 0)) // 3
            else:
                pi = pr.get("attributes", {}).get("POSITION")
                if pi is not None and pi < len(accs):
                    tris += int(accs[pi].get("count", 0)) // 3
    return tris


def main() -> int:
    parser = argparse.ArgumentParser(description="Chạy pipeline dựng + nén Draco cô lập theo nhóm subagent")
    parser.add_argument("--group-id", required=True, help="Mã nhóm cô lập, ví dụ G01..G10")
    parser.add_argument("--blocks", nargs="+", required=True, help="Danh sách mã tiểu ô M_... của nhóm")
    parser.add_argument(
        "--from-stage",
        action="store_true",
        help="Dùng thẳng bản raw trong thư mục stage trên ổ D (bỏ qua đọc/ghi ổ Google Drive I:)",
    )
    parser.add_argument(
        "--skip-drive-copy",
        action="store_true",
        help="Không sao chép sang ổ I: khi chạy song song 20 nhóm (dùng gis_cache trên ổ D)",
    )
    args = parser.parse_args()

    group_id = args.group_id.strip()
    t0 = time.time()

    drive_root = None if (args.from_stage or args.skip_drive_copy) else (DRIVE_DEFAULT if DRIVE_DEFAULT.exists() else None)
    STAGE_RAW_DIR.mkdir(parents=True, exist_ok=True)
    ASSETS_MB_DIR.mkdir(parents=True, exist_ok=True)
    WORKER_REPORT_ROOT.mkdir(parents=True, exist_ok=True)

    tmp_dir = WORKER_TMP_ROOT / group_id
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir, ignore_errors=True)
    tmp_dir.mkdir(parents=True, exist_ok=True)

    contract, contract_r2, contract_r3, _, _, _ = sfd._load_contracts_local()
    tile_specs = sfd._build_merged_tile_specs(contract, contract_r2, contract_r3)

    build_meta: dict[str, dict[str, Any]] = {}
    jobs: list[dict[str, Any]] = []
    errors: list[str] = []

    try:
        for bid in args.blocks:
            exp_bounds = _compute_microblock_bounds(bid, tile_specs)
            raw_stage_path = STAGE_RAW_DIR / f"{bid}.glb"

            if args.from_stage and raw_stage_path.exists():
                ok_raw, note_raw = sfd.is_valid_hcmc_microblock_glb(raw_stage_path, exp_bounds)
                if not ok_raw:
                    errors.append(f"{bid}: kiểm định bản raw trên stage thất bại ({note_raw})")
                    continue
                buildings_cnt = -1
                tris_cnt = _count_glb_tris(raw_stage_path)
            else:
                res = blm.build_microblock(bid, raw_stage_path, drive_root)
                if not res.get("valid"):
                    errors.append(f"{bid}: kiểm định bản raw thất bại ({res.get('note')})")
                    continue
                buildings_cnt = int(res.get("buildings", 0))
                tris_cnt = int(res.get("total_tris", 0))

                if drive_root is not None:
                    drv_mb_dir = drive_root / "02_ASSETS_3D" / "lod3_microblocks_q1"
                    drv_mb_dir.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(raw_stage_path, drv_mb_dir / f"{bid}.glb")

            tmp_p = tmp_dir / f"{bid}.glb"
            shutil.copy2(raw_stage_path, tmp_p)
            san = sfd.sanitize_microblock_glb(tmp_p)

            build_meta[bid] = {
                "block_id": bid,
                "buildings": buildings_cnt,
                "total_tris": tris_cnt,
                "raw_bytes": raw_stage_path.stat().st_size,
                "raw_mb": round(raw_stage_path.stat().st_size / 1048576.0, 2),
                "flipped_tris_sanitized": int(san.get("flipped_tris", 0)),
                "bounds": exp_bounds,
                "tmp_path": str(tmp_p),
            }
            jobs.append({"filePath": str(tmp_p), "kind": "microblock", "force": True})
            print(
                f"[{group_id}] Prepared {bid}: bldgs={buildings_cnt} tris={tris_cnt} "
                f"raw={build_meta[bid]['raw_mb']}MB flipped={san.get('flipped_tris', 0)}",
                flush=True,
            )

        if not jobs:
            raise RuntimeError(f"[{group_id}] Không có tiểu ô nào được dựng thành công: {errors}")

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
            lock_p = _acquire_draco_slot(group_id, max_slots=6)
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
                last_err = f"exit={proc.returncode} stdout={proc.stdout[-300:]} stderr={proc.stderr[-300:]}"

            print(f"[{group_id}] Draco attempt {attempt}/3 retry: {last_err[:180]}", flush=True)
            time.sleep(1.5)

        if draco_results is None:
            raise RuntimeError(f"[{group_id}] draco_compress_worker.mjs thất bại sau 3 lần thử: {last_err}")

        draco_by_path = {pathlib.Path(r["filePath"]).name: r for r in draco_results}

        block_reports: list[dict[str, Any]] = []
        total_raw_bytes = 0
        total_draco_bytes = 0
        total_tris = 0
        total_buildings = 0
        all_valid = len(errors) == 0

        for bid in args.blocks:
            if bid not in build_meta:
                all_valid = False
                block_reports.append({"block_id": bid, "valid": False, "error": "build_failed"})
                continue

            meta = build_meta[bid]
            tmp_p = pathlib.Path(meta["tmp_path"])
            dr_res = draco_by_path.get(tmp_p.name, {})
            if not dr_res.get("ok"):
                all_valid = False
                err = f"{bid}: nén Draco thất bại ({dr_res.get('error')})"
                errors.append(err)
                block_reports.append({"block_id": bid, "valid": False, "error": err})
                continue

            ok_v, note_v = sfd.is_valid_hcmc_microblock_glb(tmp_p, meta["bounds"])
            parsed = sfd._parse_glb_header_and_json(tmp_p)
            has_draco = bool(
                parsed and "KHR_draco_mesh_compression" in parsed[1].get("extensionsUsed", [])
            )
            orig_size = int(dr_res.get("origSize", meta["raw_bytes"]))
            new_size = tmp_p.stat().st_size

            checks_ok = (
                ok_v
                and has_draco
                and new_size < orig_size
                and new_size <= 12 * 1024 * 1024
            )
            if not checks_ok:
                all_valid = False
                err = (
                    f"{bid}: kiểm định sau nén thất bại (ok={ok_v} '{note_v}', "
                    f"has_draco={has_draco}, orig={orig_size}, new={new_size})"
                )
                errors.append(err)
                block_reports.append({"block_id": bid, "valid": False, "error": err})
                continue

            final_asset_p = ASSETS_MB_DIR / f"{bid}.glb"
            _atomic_copy_to_assets(tmp_p, final_asset_p, group_id)

            draco_mb = round(new_size / 1048576.0, 2)
            total_raw_bytes += orig_size
            total_draco_bytes += new_size
            total_tris += meta["total_tris"]
            total_buildings += meta["buildings"]

            block_reports.append(
                {
                    "block_id": bid,
                    "valid": True,
                    "buildings": meta["buildings"],
                    "total_tris": meta["total_tris"],
                    "raw_mb": meta["raw_mb"],
                    "draco_mb": draco_mb,
                    "saved_pct": round((1.0 - new_size / orig_size) * 100.0, 1),
                    "draco_primitives": int(dr_res.get("dracoPrimitives", 0)),
                    "flipped_tris_sanitized": meta["flipped_tris_sanitized"],
                    "drive_synced": drive_root is not None,
                    "asset_path": str(final_asset_p),
                }
            )
            print(
                f"[{group_id}] OK {bid}: {meta['raw_mb']:.2f} MB -> {draco_mb:.2f} MB "
                f"(draco_prims={dr_res.get('dracoPrimitives', 0)})",
                flush=True,
            )

        all_valid = all_valid and (len(block_reports) == len(args.blocks)) and all(b.get("valid") for b in block_reports)

        report = {
            "group_id": group_id,
            "count": len(args.blocks),
            "valid_count": sum(1 for b in block_reports if b.get("valid")),
            "all_valid": all_valid,
            "total_raw_mb": round(total_raw_bytes / 1048576.0, 2),
            "total_draco_mb": round(total_draco_bytes / 1048576.0, 2),
            "total_tris": total_tris,
            "total_buildings": total_buildings,
            "elapsed_sec": round(time.time() - t0, 2),
            "errors": errors,
            "blocks": block_reports,
        }
        report_path = WORKER_REPORT_ROOT / f"{group_id}.json"
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(
            f"[{group_id}] DONE valid={report['valid_count']}/{report['count']} "
            f"all_valid={all_valid} raw={report['total_raw_mb']}MB -> draco={report['total_draco_mb']}MB "
            f"tris={total_tris} elapsed={report['elapsed_sec']}s",
            flush=True,
        )
        return 0 if all_valid else 1
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())

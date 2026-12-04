#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
optimize_glb_bundle.py — Công cụ nén Draco + tối ưu texture hàng loạt theo từng lô
cho kho HCMC 3D Digital Twin (giữ nguyên lưới TERRAIN raw float32 để khóa biên 0.000m
và tương thích 100% với GitHub Actions CI).
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
WORKER_JS = ROOT / "scripts" / "draco_compress_worker.mjs"
DRIVE_STATE_PATH = ROOT / "scripts" / "drive_state.json"

sys.path.insert(0, str(ROOT / "scripts"))
import sync_from_drive as sfd  # noqa: E402


def validate_file(path: pathlib.Path, kind: str, tile_specs: dict, lm_map: dict, mb_bounds: dict) -> tuple[bool, str]:
    if kind == "tile":
        sp = tile_specs.get(path.stem, {})
        return sfd.is_valid_hcmc_tile_glb(path, sp.get("bounds"))
    if kind == "microblock":
        bid = path.stem
        exp_b = mb_bounds.get(bid)
        return sfd.is_valid_hcmc_microblock_glb(path, exp_b)
    if kind == "landmark":
        return sfd.is_valid_hcmc_landmark_glb(path, lm_map.get(path.stem))
    return sfd.is_valid_glb(path)


def main() -> int:
    parser = argparse.ArgumentParser(description="Optimize GLB bundle with Draco + Texture compression")
    parser.add_argument("--target", choices=["microblocks", "tiles", "landmarks"], required=True)
    parser.add_argument("--batch-start", type=int, default=0)
    parser.add_argument("--batch-size", type=int, default=30)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    kind_map = {
        "microblocks": (ROOT / "assets" / "microblocks", "microblock"),
        "tiles": (ROOT / "assets" / "tiles", "tile"),
        "landmarks": (ROOT / "assets" / "landmarks", "landmark"),
    }
    target_dir, kind = kind_map[args.target]
    all_files = sorted(target_dir.glob("*.glb"))
    batch = all_files[args.batch_start : args.batch_start + args.batch_size]
    if not batch:
        print(f"[OPT] No files in slice [{args.batch_start}:{args.batch_start + args.batch_size}]")
        return 0

    contract, contract_r2, contract_r3, lm_reg, lod3_contract, _ = sfd._load_contracts_local()
    tile_specs = sfd._build_merged_tile_specs(contract, contract_r2, contract_r3)
    lm_map = {l["id"]: l for l in lm_reg.get("landmarks", []) if l.get("id")}
    mb_bounds = {
        b["block_id"]: b["bounds_m"]
        for b in lod3_contract.get("lod3_cbd_microblocks_T_E00_S00", {}).get("blocks", [])
    }

    if args.dry_run:
        tot = sum(p.stat().st_size for p in batch) / 1048576.0
        print(f"[OPT DRY-RUN] target={args.target} count={len(batch)} total={tot:.2f} MB")
        return 0

    # Sanitize raw geometry before Draco compression
    for p in batch:
        parsed = sfd._parse_glb_header_and_json(p)
        if parsed:
            _, g, _ = parsed
            if "KHR_draco_mesh_compression" in g.get("extensionsUsed", []) and not args.force:
                continue
        if kind == "tile":
            sp = tile_specs.get(p.stem)
            if sp:
                sfd.sanitize_tile_glb(p, sp["bounds"])
        elif kind == "microblock":
            sfd.sanitize_microblock_glb(p)

    # Copy batch to temp working files so original stays untouched if validation fails
    tmp_dir = pathlib.Path(tempfile.mkdtemp(prefix="hcmc_opt_"))
    try:
        jobs = []
        tmp_map: dict[pathlib.Path, pathlib.Path] = {}
        for p in batch:
            parsed = sfd._parse_glb_header_and_json(p)
            if parsed and "KHR_draco_mesh_compression" in parsed[1].get("extensionsUsed", []) and not args.force:
                continue
            tp = tmp_dir / p.name
            shutil.copy2(p, tp)
            tmp_map[tp] = p
            jobs.append({"filePath": str(tp), "kind": kind, "force": args.force})

        if not jobs:
            print(f"[OPT] All {len(batch)} files in batch already Draco-compressed.")
            return 0

        manifest = tmp_dir / "jobs.json"
        manifest.write_text(json.dumps(jobs), encoding="utf-8")

        env = dict(os.environ)
        env.setdefault("HCMC_TOOLS_NODE_MODULES", r"D:\MAA\HCMC_3D_DIGITAL_TWIN\tools_env\node_modules")
        proc = subprocess.run(
            ["node", str(WORKER_JS), str(manifest)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
        )
        if proc.returncode != 0:
            print(proc.stdout)
            print(proc.stderr)
            raise RuntimeError(f"Worker exited with {proc.returncode}")

        results = json.loads(proc.stdout.strip().splitlines()[-1])
        drive_state = json.loads(DRIVE_STATE_PATH.read_text(encoding="utf-8")) if DRIVE_STATE_PATH.exists() else {}

        orig_sum = 0
        new_sum = 0
        ok_count = 0
        fail_count = 0
        for res in results:
            tp = pathlib.Path(res["filePath"])
            orig_p = tmp_map[tp]
            if not res.get("ok"):
                fail_count += 1
                print(f"  [FAIL] {orig_p.name}: {res.get('error')}")
                continue
            ok_v, note = validate_file(tp, kind, tile_specs, lm_map, mb_bounds)
            if not ok_v:
                orig_ok, orig_note = validate_file(orig_p, kind, tile_specs, lm_map, mb_bounds)
                if not orig_ok and "checkerboard" in orig_note and "checkerboard" in note:
                    print(f"  [WARN PREEXISTING CARO] {orig_p.name}: {note} (keeping Draco geometry compression)")
                else:
                    fail_count += 1
                    print(f"  [REJECT VALIDATION] {orig_p.name}: {note}")
                    continue

            o_sz = res["origSize"]
            n_sz = res["newSize"]
            if n_sz < o_sz:
                shutil.move(str(tp), str(orig_p))
                orig_sum += o_sz
                new_sum += n_sz
                ok_count += 1
                rel = orig_p.relative_to(ROOT).as_posix()
                if rel in drive_state and isinstance(drive_state[rel], dict):
                    drive_state[rel]["draco_optimized"] = True
                print(
                    f"  [OK] {orig_p.name:36s}: {o_sz/1048576:5.2f} -> {n_sz/1048576:5.2f} MB "
                    f"(-{(1.0 - n_sz/o_sz)*100:4.1f}% | draco_prims={res.get('dracoPrimitives',0)})"
                )
            else:
                orig_sum += o_sz
                new_sum += o_sz
                print(f"  [KEEP ORIG] {orig_p.name}: optimized ({n_sz}) >= orig ({o_sz})")

        if DRIVE_STATE_PATH.exists():
            DRIVE_STATE_PATH.write_text(json.dumps(drive_state, ensure_ascii=False, indent=2), encoding="utf-8")

        print(
            f"[OPT SUMMARY] {args.target}[{args.batch_start}:{args.batch_start+len(batch)}] "
            f"ok={ok_count} fail={fail_count} | {orig_sum/1048576:.2f} MB -> {new_sum/1048576:.2f} MB"
        )
        return 1 if fail_count > 0 else 0
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())

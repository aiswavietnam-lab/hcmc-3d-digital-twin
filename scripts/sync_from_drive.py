#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Đồng bộ tự động dữ liệu 3D HCMC_3D_DIGITAL_TWIN (v4.0 PBR Studio + Multi-Ring + 123+ Landmarks)
từ Google Drive lên GitHub Pages.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import re
import shutil
import subprocess
from datetime import datetime, timezone

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS_TILES_DIR = ROOT / "assets" / "tiles"
ASSETS_GIS_DIR = ROOT / "assets" / "gis"
ASSETS_LANDMARKS_DIR = ROOT / "assets" / "landmarks"
ASSETS_PBR_DIR = ROOT / "assets" / "pbr"
ASSETS_ARCH_DIR = ROOT / "assets" / "archetypes"
API_DIR = ROOT / "api"
STATE_DIR = ROOT / "state"

DUP_RE = re.compile(r" \(\d+\)(\.[^.]+)$")


def strip_dup(name: str) -> str:
    return DUP_RE.sub(r"\1", name)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def copy_if_changed(src: pathlib.Path, dst: pathlib.Path, fast_size_skip: bool = False) -> bool:
    dst.parent.mkdir(parents=True, exist_ok=True)
    src_size = src.stat().st_size
    if dst.exists() and dst.stat().st_size == src_size:
        # On Google Drive for Desktop stream mounts (G:/I:), avoid forcing a full cloud download
        # just to SHA-256 hash huge binary assets whose size already matches!
        if fast_size_skip and src_size > 0:
            return False
        if sha256_bytes(dst.read_bytes()) == sha256_bytes(src.read_bytes()):
            return False
    shutil.copy2(src, dst)
    return True


def dedup_dir_files(folder: pathlib.Path) -> dict[str, pathlib.Path]:
    chosen: dict[str, tuple[float, pathlib.Path]] = {}
    if not folder.exists():
        return {}
    for p in folder.rglob("*"):
        if not p.is_file():
            continue
        logical = strip_dup(p.name)
        mt = p.stat().st_mtime
        prev = chosen.get(logical)
        if prev is None or mt > prev[0] or (mt == prev[0] and p.name == logical):
            chosen[logical] = (mt, p)
    return {k: v[1] for k, v in chosen.items()}


def sync_from_local_drive(drive_root: pathlib.Path) -> dict:
    for d in (ASSETS_TILES_DIR, ASSETS_GIS_DIR, ASSETS_LANDMARKS_DIR, ASSETS_PBR_DIR, ASSETS_ARCH_DIR, API_DIR, STATE_DIR):
        d.mkdir(parents=True, exist_ok=True)

    print(f"[1/5] Đang đọc hợp đồng & trạng thái từ: {drive_root}", flush=True)
    arch_dir = drive_root / "01_DATA_REFS" / "architecture"
    contract = json.loads((arch_dir / "GRID_CONTRACT.json").read_text(encoding="utf-8"))
    contract_r2 = json.loads((arch_dir / "GRID_CONTRACT_R2.json").read_text(encoding="utf-8")) if (arch_dir / "GRID_CONTRACT_R2.json").exists() else {}
    contract_r3 = json.loads((arch_dir / "GRID_CONTRACT_R3.json").read_text(encoding="utf-8")) if (arch_dir / "GRID_CONTRACT_R3.json").exists() else {}
    lm_registry = json.loads((arch_dir / "LANDMARKS_MASTER_REGISTRY.json").read_text(encoding="utf-8")) if (arch_dir / "LANDMARKS_MASTER_REGISTRY.json").exists() else {}
    task_board = json.loads((drive_root / "00_STATE" / "TASK_BOARD.json").read_text(encoding="utf-8"))

    (STATE_DIR / "TASK_BOARD.json").write_text(json.dumps(task_board, ensure_ascii=False, indent=2), encoding="utf-8")

    # 1. Sync Ring 1 + Ring 2 + Ring 3 tiles (fast size skip for already-cloned binary assets!)
    print("[2/5] Kiểm tra 143+ ô 3D & ảnh vệ tinh (chỉ tải các file mới/thay đổi)...", flush=True)
    copied = 0
    for ring_folder in ("ring1_tiles", "ring2_tiles", "ring3_tiles"):
        tile_files = dedup_dir_files(drive_root / "02_ASSETS_3D" / ring_folder)
        for logical, src in tile_files.items():
            if logical.endswith(".glb") or logical.endswith("_scatter_trees.bin") or logical.endswith("_qa_gate1.json"):
                is_bin = logical.endswith(".glb") or logical.endswith(".bin")
                if copy_if_changed(src, ASSETS_TILES_DIR / logical, fast_size_skip=is_bin):
                    copied += 1
                    if copied % 10 == 0:
                        print(f"      -> Đã đồng bộ {copied} file mới...", flush=True)

    # 2. Sync satellite JPGs
    gis_files = dedup_dir_files(drive_root / "01_DATA_REFS" / "gis_tiles")
    for logical, src in gis_files.items():
        if logical.endswith("_satellite.jpg"):
            if copy_if_changed(src, ASSETS_GIS_DIR / logical, fast_size_skip=True):
                copied += 1

    # 3. Sync ALL Landmarks GLBs (Ring 1 + Ring 2 + Wave 2 + Ring 3)
    lm_files = dedup_dir_files(drive_root / "02_ASSETS_3D" / "landmarks")
    lm_glbs = [(logical, src) for logical, src in sorted(lm_files.items()) if logical.endswith(".glb")]
    print(f"[3/5] Đồng bộ {len(lm_glbs)} công trình biểu tượng 3D & cây nhiệt đới...", flush=True)
    lm_copied = 0
    for idx, (logical, src) in enumerate(lm_glbs, 1):
        if copy_if_changed(src, ASSETS_LANDMARKS_DIR / logical, fast_size_skip=True):
            copied += 1
            lm_copied += 1
            if lm_copied <= 5 or lm_copied % 10 == 0 or idx == len(lm_glbs):
                print(f"      -> Biểu tượng [{idx}/{len(lm_glbs)}]: +{logical}", flush=True)

    # 3b. Sync Saigon Tropical 3D Tree Prototypes GLB
    tree_proto_src = drive_root / "02_ASSETS_3D" / "saigon_archetypes" / "tropical_trees" / "saigon_trees_lod_prototypes.glb"
    if tree_proto_src.exists():
        if copy_if_changed(tree_proto_src, ASSETS_ARCH_DIR / "saigon_trees_lod_prototypes.glb", fast_size_skip=True):
            copied += 1

    # 3c. Sync PBR Studio Texture Atlas & Web UI from 04_QA_BUILDS/gh_pages_web (only when newer)
    web_upgrade_dir = drive_root / "04_QA_BUILDS" / "gh_pages_web"
    if web_upgrade_dir.exists():
        pbr_src_dir = web_upgrade_dir / "assets" / "pbr"
        if pbr_src_dir.exists():
            for p in pbr_src_dir.glob("*"):
                if p.is_file() and copy_if_changed(p, ASSETS_PBR_DIR / p.name, fast_size_skip=True):
                    copied += 1
        for ui_rel in [
            "index.html",
            "css/style.css",
            "js/pbr_studio_engine.js",
            "js/hcmc_viewer.js",
            ".github/workflows/daily-sync-drive.yml",
        ]:
            src_ui = web_upgrade_dir / ui_rel
            dst_ui = ROOT / ui_rel
            if src_ui.exists() and (not dst_ui.exists() or src_ui.stat().st_mtime > dst_ui.stat().st_mtime):
                if copy_if_changed(src_ui, dst_ui):
                    copied += 1

    print("[4/5] Đang tạo chỉ mục world-index.json (143 ô + 123 biểu tượng)...", flush=True)

    # 4. Read locks & results
    locks_files = dedup_dir_files(drive_root / "00_STATE" / "locks")
    results_files = dedup_dir_files(drive_root / "00_STATE" / "results")
    released = {k[:-14] for k in locks_files if k.endswith(".released.json")}
    active_locks = {}
    for k, p in locks_files.items():
        if k.endswith(".lock.json"):
            tid = k[:-10]
            if tid not in released:
                try:
                    active_locks[tid] = json.loads(p.read_text(encoding="utf-8"))
                except Exception:
                    pass

    # 5. Merge tile descriptors from Ring 1 + Ring 2 + Ring 3
    merged_specs: dict[str, dict] = {}
    seam_r2 = contract_r2.get("seam_authority_ring2", {})
    seam_r3 = contract_r3.get("seam_authority_ring3", {})

    for item in contract.get("ring1_gis_summary", []):
        tid = item["tile_id"]
        cx, cz = item["ix"] * 2000.0, item["iz"] * 2000.0
        merged_specs[tid] = {
            "tile_id": tid, "ring": "RING_1", "ix": item["ix"], "iz": item["iz"],
            "tile_size_m": 2000.0, "center_x": cx, "center_z": cz,
            "bounds": {"x_min": cx - 1000.0, "x_max": cx + 1000.0, "z_min": cz - 1000.0, "z_max": cz + 1000.0},
            "buildings_gis": item.get("buildings", 0), "roads_gis": item.get("roads", 0), "water_polys": item.get("water_polys", 0),
        }

    for item in contract_r2.get("ring2_summary", []):
        tid = item["tile_id"]
        if tid in merged_specs:
            continue
        sinfo = seam_r2.get(tid, {})
        b = sinfo.get("bounds_m") or {
            "x_min": item["ix"] * 2000.0 - 1000.0, "x_max": item["ix"] * 2000.0 + 1000.0,
            "z_min": item["iz"] * 2000.0 - 1000.0, "z_max": item["iz"] * 2000.0 + 1000.0,
        }
        cx, cz = 0.5 * (b["x_min"] + b["x_max"]), 0.5 * (b["z_min"] + b["z_max"])
        merged_specs[tid] = {
            "tile_id": tid, "ring": "RING_2", "ix": item["ix"], "iz": item["iz"],
            "tile_size_m": 2000.0, "center_x": cx, "center_z": cz, "bounds": b,
            "buildings_gis": item.get("buildings", 0), "roads_gis": item.get("roads", 0), "water_polys": item.get("water_polys", 0),
        }

    for item in contract_r3.get("ring3_summary", []):
        tid = item["tile_id"]
        if tid in merged_specs:
            continue
        sinfo = seam_r3.get(tid, {})
        tsize = float(item.get("tile_size_m") or sinfo.get("tile_size_m") or 4000.0)
        b = item.get("bounds_m") or sinfo.get("bounds_m") or {
            "x_min": item["center_x"] - tsize * 0.5, "x_max": item["center_x"] + tsize * 0.5,
            "z_min": item["center_z"] - tsize * 0.5, "z_max": item["center_z"] + tsize * 0.5,
        }
        cx, cz = 0.5 * (b["x_min"] + b["x_max"]), 0.5 * (b["z_min"] + b["z_max"])
        merged_specs[tid] = {
            "tile_id": tid, "ring": "RING_3", "ix": item.get("ix", int(round(cx / 2000.0))), "iz": item.get("iz", int(round(cz / 2000.0))),
            "tile_size_m": tsize, "center_x": cx, "center_z": cz, "bounds": b,
            "buildings_gis": item.get("buildings", 0), "roads_gis": item.get("roads", 0), "water_polys": item.get("water_polys", 0),
        }

    tiles_out = []
    ready_count = locked_count = 0
    ready_r1 = total_r1 = ready_r2 = total_r2 = ready_r3 = total_r3 = 0
    total_area_km2 = 0.0

    for tid, spec in merged_specs.items():
        glb_p = ASSETS_TILES_DIR / f"{tid}.glb"
        scat_p = ASSETS_TILES_DIR / f"{tid}_scatter_trees.bin"
        qa_p = ASSETS_TILES_DIR / f"{tid}_qa_gate1.json"
        sat_p = ASSETS_GIS_DIR / f"{tid}_satellite.jpg"

        status, worker_id = "pending", None
        if glb_p.exists():
            status = "ready"
            ready_count += 1
        else:
            lk = active_locks.get(f"TILE_3D_{tid}") or active_locks.get(f"TILE_3D_R2_{tid}") or active_locks.get(f"TILE_3D_R3_{tid}")
            if lk:
                status = "locked"
                locked_count += 1
                worker_id = lk.get("worker_id")

        rn = spec["ring"]
        if rn == "RING_1":
            total_r1 += 1; ready_r1 += (status == "ready")
        elif rn == "RING_2":
            total_r2 += 1; ready_r2 += (status == "ready")
        else:
            total_r3 += 1; ready_r3 += (status == "ready")

        b = spec["bounds"]
        total_area_km2 += ((b["x_max"] - b["x_min"]) * (b["z_max"] - b["z_min"])) / 1_000_000.0
        qa_obj = None
        if qa_p.exists():
            try:
                qa_obj = json.loads(qa_p.read_text(encoding="utf-8"))
            except Exception:
                pass

        tiles_out.append({
            **spec,
            "glb_url": f"./assets/tiles/{tid}.glb" if glb_p.exists() else None,
            "glb_bytes": glb_p.stat().st_size if glb_p.exists() else 0,
            "scatter_url": f"./assets/tiles/{tid}_scatter_trees.bin" if scat_p.exists() else None,
            "scatter_bytes": scat_p.stat().st_size if scat_p.exists() else 0,
            "qa_gate1": qa_obj,
            "satellite_url": f"./assets/gis/{tid}_satellite.jpg" if sat_p.exists() else None,
            "status": status,
            "worker_id": worker_id,
        })

    # 6. Combine Master Registry Landmarks (all 123+ with exact ground_y, cutout_radius_m) + fallback contracts
    combined_landmarks = []
    seen_lm = set()
    sources = [
        (lm_registry.get("landmarks", []), "WAVE_2"),
        (contract.get("landmark_world_anchors_ring1", []), "RING_1"),
        (contract_r2.get("landmark_world_anchors_ring2", []), "RING_2"),
        (contract_r3.get("landmark_world_anchors_ring3", []), "RING_3"),
    ]
    for src_list, def_ring in sources:
        for lm in src_list:
            lid = lm.get("id")
            if not lid or lid in seen_lm:
                continue
            seen_lm.add(lid)
            entry = {
                "id": lid,
                "name": lm.get("name", lid),
                "ring": lm.get("ring", def_ring),
                "tile_id": lm.get("tile_id", "T_E00_S00"),
                "x": float(lm["x"]),
                "z": float(lm["z"]),
                "ground_y": float(lm.get("ground_y", 4.0)),
                "plinth_offset": float(lm.get("plinth_offset", -0.4)),
                "height_m": float(lm.get("height_m", 35.0)),
                "cutout_radius_m": float(lm.get("cutout_radius_m", 0.0)),
            }
            combined_landmarks.append(entry)

    lm_assets = [
        {"name": p.name, "url": f"./assets/landmarks/{p.name}", "size": p.stat().st_size}
        for p in sorted(ASSETS_LANDMARKS_DIR.glob("*.glb"))
    ]

    r12_tiles = [t for t in tiles_out if t["ring"] in ("RING_1", "RING_2")]
    grid_bounds = {
        "ix_min": min((t["ix"] for t in r12_tiles), default=-5),
        "ix_max": max((t["ix"] for t in r12_tiles), default=7),
        "iz_min": min((t["iz"] for t in r12_tiles), default=-5),
        "iz_max": max((t["iz"] for t in r12_tiles), default=5),
        "world_x_min": min((t["bounds"]["x_min"] for t in tiles_out), default=-11000.0),
        "world_x_max": max((t["bounds"]["x_max"] for t in tiles_out), default=15000.0),
        "world_z_min": min((t["bounds"]["z_min"] for t in tiles_out), default=-11000.0),
        "world_z_max": max((t["bounds"]["z_max"] for t in tiles_out), default=11000.0),
    }

    world_index = {
        "project": "HCMC_3D_DIGITAL_TWIN",
        "viewer_engine_version": "4.0.0-pbr-studio",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "origin": contract.get("coordinate_reference_system", {}),
        "grid_bounds": grid_bounds,
        "landmarks": combined_landmarks,
        "landmarks_assets": lm_assets,
        "tiles": tiles_out,
        "stats": {
            "total_tiles": len(tiles_out),
            "total_ring1_tiles": total_r1,
            "ready_ring1_tiles": ready_r1,
            "total_ring2_tiles": total_r2,
            "ready_ring2_tiles": ready_r2,
            "total_ring3_tiles": total_r3,
            "ready_ring3_tiles": ready_r3,
            "ready_tiles": ready_count,
            "locked_tiles": locked_count,
            "total_area_km2": round(total_area_km2, 1),
            "landmarks_count": len(lm_assets),
            "results_count": sum(1 for k in results_files if k.endswith("_result.json")),
            "total_tasks": len(task_board.get("tasks", [])),
        },
    }
    (API_DIR / "world-index.json").write_text(json.dumps(world_index, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[sync_from_drive v4.1] copied={copied} ready={ready_count}/{len(tiles_out)} (R1={ready_r1}/{total_r1}, R2={ready_r2}/{total_r2}, R3={ready_r3}/{total_r3}) lm={len(lm_assets)}/{len(combined_landmarks)} area={total_area_km2:.0f}km2", flush=True)
    return world_index


def main():
    import sys
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    parser = argparse.ArgumentParser()
    parser.add_argument("--local-drive", default="")
    parser.add_argument("--push", action="store_true")
    args = parser.parse_args()

    local_candidates = [
        args.local_drive,
        r"I:\My Drive\02 JOB\02 WORKING\VIBE CODE\HCMC_3D_DIGITAL_TWIN",
        r"G:\My Drive\02 JOB\02 WORKING\VIBE CODE\HCMC_3D_DIGITAL_TWIN",
    ]
    drive_root = None
    for c in local_candidates:
        if c and pathlib.Path(c, "01_DATA_REFS", "architecture", "GRID_CONTRACT.json").exists():
            drive_root = pathlib.Path(c)
            break

    if drive_root is not None:
        sync_from_local_drive(drive_root)
    else:
        raise RuntimeError("Local Drive mount not found.")

    if args.push:
        print("[5/5] Đang đóng gói Git commit & đẩy lên GitHub Pages...", flush=True)
        un = subprocess.run(["git", "-C", str(ROOT), "config", "user.name"], capture_output=True, text=True)
        ue = subprocess.run(["git", "-C", str(ROOT), "config", "user.email"], capture_output=True, text=True)
        if not un.stdout.strip():
            subprocess.run(["git", "-C", str(ROOT), "config", "user.name", "aiswavietnam-lab"], check=True)
        if not ue.stdout.strip():
            subprocess.run(["git", "-C", str(ROOT), "config", "user.email", "ai.swavietnam@gmail.com"], check=True)

        subprocess.run(["git", "-C", str(ROOT), "add", "-A"], check=True)
        st = subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain"], capture_output=True, text=True)
        if st.stdout.strip():
            ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            subprocess.run(["git", "-C", str(ROOT), "commit", "-m", f"Sync HCMC 3D PBR Studio v4.0 + 123 Landmarks ({ts})"], check=True)
            subprocess.run(["git", "-C", str(ROOT), "pull", "--rebase", "origin", "main"], check=False)
            subprocess.run(["git", "-C", str(ROOT), "push", "origin", "main"], check=True)
            print("[sync_from_drive] Pushed updates to GitHub!", flush=True)
        else:
            print("[sync_from_drive] No changes to commit.", flush=True)


if __name__ == "__main__":
    main()

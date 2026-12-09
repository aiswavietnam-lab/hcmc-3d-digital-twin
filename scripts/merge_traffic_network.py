#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
merge_traffic_network.py — Hợp nhất dữ liệu giao thông từ 143 ô quy hoạch TP.HCM:
  1. Đóng gói nhị phân `assets/traffic/traffic_props_instances.bin` (đèn đường & đèn tín hiệu ngã tư).
  2. Xây dựng `assets/gis/city_life_corridors.json` (hành lang xe cộ toàn TP, cầu cạn Metro Số 1,
     luồng tàu sông Sài Gòn & đường băng sân bay Tân Sơn Nhất).
  3. Đồng bộ tuần tự bản raw `TF_*.glb` + `saigon_traffic_prototypes.glb` lên Google Drive.
"""
from __future__ import annotations

import argparse
import json
import math
import pathlib
import shutil
import struct
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
ASSETS_TRAFFIC = ROOT / "assets" / "traffic"
ASSETS_GIS = ROOT / "assets" / "gis"
ASSETS_ARCH = ROOT / "assets" / "archetypes"
META_DIR = pathlib.Path(r"D:\MAA\HCMC_3D_DIGITAL_TWIN\OUTPUT\02_NHAT_KY_HE_THONG_AI\traffic_meta")
STAGE_RAW_DIR = pathlib.Path(
    r"D:\MAA\HCMC_3D_DIGITAL_TWIN\OUTPUT\01_SAN_PHAM_TRUC_QUAN\drive_uncompressed_stage\traffic_network"
)
DRIVE_TRAFFIC_DIR = pathlib.Path(
    r"I:\My Drive\02 JOB\02 WORKING\VIBE CODE\HCMC_3D_DIGITAL_TWIN\02_ASSETS_3D\traffic_network"
)

PRIORITY_KEYWORDS = (
    "tôn đức thắng", "nguyễn huệ", "lê lợi", "lê duẩn", "hàm nghi", "võ văn kiệt",
    "điện biên phủ", "mai chí thọ", "nguyễn hữu cảnh", "cầu ba son", "cầu thủ thiêm",
    "cầu sài gòn", "cầu phú mỹ", "cầu bình lợi", "nam kỳ khởi nghĩa", "pasteur",
    "hai bà trưng", "nguyễn thị minh khai", "trần hưng đạo", "bến vân đồn",
    "phạm văn đồng", "xa lộ hà nội", "trường chinh", "cộng hòa", "nguyễn văn linh",
    "huỳnh tấn phát", "nguyễn tất thành", "kinh dương vương", "quốc lộ 1",
    "quốc lộ 13", "đồng văn cống", "hoàng sa", "trường sa", "cách mạng tháng tám",
    "ba tháng hai", "hùng vương", "nguyễn tri phương", "nguyễn văn trỗi", "hoàng văn thụ",
)

METRO_LINE1_TILES_ORDER = [
    "T_E01_S00", "T_E01_N01", "T_E02_N01", "T_E03_N01",
    "T_E03_N02", "T_E03_N03", "T_E04_N03", "T_E04_N04",
    "T_E05_N04", "T_E05_N05", "T_E06_N05",
]


def _dist2d(a: list[float], b: list[float]) -> float:
    return math.hypot(a[0] - b[0], a[2] - b[2])


def _chain_segments(segs: list[list[list[float]]], max_gap_m: float = 28.0) -> list[list[list[float]]]:
    """Nối các đoạn polyline rời qua biên ô thành chuỗi hành lang dài liên tục."""
    pool = [list(s) for s in segs if len(s) >= 2]
    chains: list[list[list[float]]] = []
    while pool:
        cur = pool.pop(0)
        changed = True
        while changed:
            changed = False
            best_i = -1
            best_mode = ""
            best_d = max_gap_m
            for idx, cand in enumerate(pool):
                d_ee = _dist2d(cur[-1], cand[0])
                d_er = _dist2d(cur[-1], cand[-1])
                d_se = _dist2d(cur[0], cand[-1])
                d_sr = _dist2d(cur[0], cand[0])
                for d_val, mode in ((d_ee, "append"), (d_er, "append_rev"), (d_se, "prepend"), (d_sr, "prepend_rev")):
                    if d_val < best_d:
                        best_d = d_val
                        best_i = idx
                        best_mode = mode
            if best_i >= 0:
                cand = pool.pop(best_i)
                if best_mode == "append":
                    cur.extend(cand[1:] if _dist2d(cur[-1], cand[0]) < 2.0 else cand)
                elif best_mode == "append_rev":
                    cand_r = list(reversed(cand))
                    cur.extend(cand_r[1:] if _dist2d(cur[-1], cand_r[0]) < 2.0 else cand_r)
                elif best_mode == "prepend":
                    cur = (cand[:-1] if _dist2d(cand[-1], cur[0]) < 2.0 else cand) + cur
                elif best_mode == "prepend_rev":
                    cand_r = list(reversed(cand))
                    cur = (cand_r[:-1] if _dist2d(cand_r[-1], cur[0]) < 2.0 else cand_r) + cur
                changed = True
        chains.append(cur)
    return chains


def _poly_len(pts: list[list[float]]) -> float:
    return sum(_dist2d(pts[i], pts[i + 1]) for i in range(len(pts) - 1))


def _downsample_pts(pts: list[list[float]], max_pts: int = 28) -> list[list[float]]:
    if len(pts) <= max_pts:
        return [[round(p[0], 1), round(p[1], 2), round(p[2], 1)] for p in pts]
    idxs = [round(i * (len(pts) - 1) / (max_pts - 1)) for i in range(max_pts)]
    return [[round(pts[k][0], 1), round(pts[k][1], 2), round(pts[k][2], 1)] for k in idxs]


def build_props_bin(metas: list[dict[str, Any]], out_bin: pathlib.Path) -> tuple[int, int, int]:
    """Đóng gói nhị phân đèn đường & đèn tín hiệu ngã tư (20 bytes/bản ghi)."""
    records: list[tuple[float, float, float, float, int]] = []
    n_light_single = n_light_double = n_signal = 0
    seen_grid: set[tuple[int, int, int]] = set()

    for m in metas:
        for lt in m.get("streetlights", []):
            x, y, z, rot_y, kind_f = float(lt[0]), float(lt[1]), float(lt[2]), float(lt[3]), int(round(lt[4]))
            gk = (int(round(x * 0.2)), int(round(z * 0.2)), kind_f)
            if gk in seen_grid:
                continue
            seen_grid.add(gk)
            kind = 1 if kind_f == 1 else 0
            if kind == 1:
                n_light_double += 1
            else:
                n_light_single += 1
            records.append((x, y, z, rot_y, kind))

        for sg in m.get("signals", []):
            x, y, z, rot_y, phase = float(sg[0]), float(sg[1]), float(sg[2]), float(sg[3]), int(round(sg[4]))
            gk = (int(round(x * 0.25)), int(round(z * 0.25)), 2)
            if gk in seen_grid:
                continue
            seen_grid.add(gk)
            packed = 2 | ((phase & 0xFF) << 8)
            n_signal += 1
            records.append((x, y, z, rot_y, packed))

    buf = bytearray()
    buf.extend(struct.pack("<8sII", b"HCMC_TRF", 1, len(records)))
    for x, y, z, rot_y, packed in records:
        buf.extend(struct.pack("<ffffI", x, y, z, rot_y, packed))

    out_bin.parent.mkdir(parents=True, exist_ok=True)
    out_bin.write_bytes(bytes(buf))
    return n_light_single, n_light_double, n_signal


def build_corridors_v2(metas: list[dict[str, Any]], old_corridors_path: pathlib.Path, out_path: pathlib.Path) -> dict[str, Any]:
    # Giữ lại hành lang lõi trung tâm cũ nếu hợp lệ + bổ sung đại lộ mới trên toàn 143 ô
    by_name: dict[str, list[dict[str, Any]]] = {}
    for m in metas:
        for c in m.get("corridors", []):
            nm = str(c.get("name") or "").strip()
            pts = c.get("pts", [])
            if len(pts) < 2:
                continue
            by_name.setdefault(nm, []).append(c)

    # Bổ sung trực tiếp các nhánh cầu chính của 10 cầu giao thông Hero để dòng xe leo dốc khớp cao độ mặt cầu thật
    bg_path = pathlib.Path(r"D:\MAA\HCMC_3D_DIGITAL_TWIN\OUTPUT\02_NHAT_KY_HE_THONG_AI\global_bridge_graph.json")
    if bg_path.exists():
        bg = json.loads(bg_path.read_text(encoding="utf-8"))
        for hid, chs in bg.get("hero_bridges", {}).items():
            if hid in ("cau_mong_heritage", "cau_anh_sao"):
                continue
            for ch in chs:
                pts3 = [[round(float(p[0]), 1), round(float(p[1]) + 0.16, 2), round(float(p[2]), 1)] for p in ch.get("pts", [])]
                if len(pts3) >= 2 and _poly_len(pts3) >= 160.0:
                    nm = str(ch.get("name") or hid)
                    by_name.setdefault(nm, []).append({
                        "name": nm,
                        "width_m": float(ch.get("width_m") or 12.0),
                        "is_bridge": True,
                        "pts": pts3,
                    })

    scored_roads: list[dict[str, Any]] = []
    for nm, items in by_name.items():
        segs = [it["pts"] for it in items]
        avg_w = max(float(it.get("width_m", 10.0)) for it in items)
        any_br = any(bool(it.get("is_bridge")) for it in items)
        chains = _chain_segments(segs, max_gap_m=24.0)
        nm_l = nm.lower()
        is_prio_kw = any(k in nm_l for k in PRIORITY_KEYWORDS)
        for ch in chains:
            ln = _poly_len(ch)
            if ln < 240.0:
                continue
            cx = sum(p[0] for p in ch) / len(ch)
            cz = sum(p[2] for p in ch) / len(ch)
            dist_cbd = math.hypot(cx - 400.0, cz - 200.0)
            is_hero_br = any_br and any(k in nm_l for k in (
                "cầu ba son", "cầu thủ thiêm", "cầu sài gòn", "cầu phú mỹ",
                "cầu calmette", "cầu kênh tẻ", "cầu ông lãnh", "cầu khánh hội",
                "cầu chữ y", "cầu nguyễn văn cừ",
            ))
            score = (5500.0 if is_hero_br else (3500.0 if is_prio_kw else 0.0)) + min(4500.0, ln) + avg_w * 45.0 - dist_cbd * 0.12
            scored_roads.append({
                "name": nm,
                "width_m": round(avg_w, 1),
                "is_bridge": any_br,
                "length_m": round(ln, 1),
                "pts": _downsample_pts(ch, 24),
                "_cx": cx,
                "_cz": cz,
                "_score": score,
                "_hero_br": is_hero_br,
            })

    # Chọn lọc cân bằng theo vùng: đảm bảo phủ đều cả trung tâm lẫn 4 hướng Vành đai 2
    scored_roads.sort(key=lambda r: -r["_score"])
    selected_roads: list[dict[str, Any]] = []
    cell_counts: dict[tuple[int, int], int] = {}
    for r in scored_roads:
        ck = (int(round(r["_cx"] / 4000.0)), int(round(r["_cz"] / 4000.0)))
        if not r.get("_hero_br") and cell_counts.get(ck, 0) >= 8 and len(selected_roads) >= 90:
            continue
        cell_counts[ck] = cell_counts.get(ck, 0) + 1
        r_clean = {k: v for k, v in r.items() if not k.startswith("_")}
        selected_roads.append(r_clean)
        if len(selected_roads) >= 195:
            break

    # Tuyến Metro Số 1 Bến Thành - Suối Tiên (nối liền qua các ô cầu cạn)
    meta_by_tid = {m["tile_id"]: m for m in metas}
    longest_per_tile: list[list[list[float]]] = []
    for tid in METRO_LINE1_TILES_ORDER:
        m = meta_by_tid.get(tid)
        if not m:
            continue
        segs = m.get("metro_segments", [])
        if not segs:
            continue
        best_seg = max(segs, key=_poly_len)
        # Định hướng Tây-Nam -> Đông-Bắc (x tăng dần)
        if best_seg[0][0] > best_seg[-1][0]:
            best_seg = list(reversed(best_seg))
        longest_per_tile.append(best_seg)

    metro_chained = _chain_segments(longest_per_tile, max_gap_m=60.0)
    metro_lines: list[dict[str, Any]] = []
    for idx_m, ch in enumerate(metro_chained):
        ln = _poly_len(ch)
        if ln < 450.0:
            continue
        # Tuyến khứ hồi offset ngang 2.1m trên dầm U đôi
        pts_fwd = _downsample_pts(ch, 64)
        metro_lines.append({
            "name": f"METRO_LINE1_L{idx_m+1}",
            "length_m": round(ln, 1),
            "pts": pts_fwd,
        })

    # Luồng tàu sông Sài Gòn: giữ 2 luồng chuẩn trung tâm + chọn thêm luồng chính ngoài vùng Cát Lái/Bình Lợi
    river_lanes: list[dict[str, Any]] = []
    if old_corridors_path.exists():
        try:
            old_d = json.loads(old_corridors_path.read_text(encoding="utf-8"))
            for rl in old_d.get("river_lanes", []):
                if len(rl.get("pts", [])) >= 4:
                    river_lanes.append(rl)
        except Exception:
            pass

    raw_wl: list[list[list[float]]] = []
    for m in metas:
        for wl in m.get("water_lanes", []):
            raw_wl.append(wl)
    for idx_w, ch in enumerate(_chain_segments(raw_wl, max_gap_m=90.0)):
        ln = _poly_len(ch)
        if ln >= 900.0 and len(river_lanes) < 10:
            river_lanes.append({"name": f"HCMC_RIVER_CHANNEL_{idx_w+1}", "pts": _downsample_pts(ch, 20)})

    # 2 đường băng cất hạ cánh sân bay Tân Sơn Nhất (lăn trên đường băng -> cất cánh nhẹ lên trời)
    airport_lanes = [
        {
            "name": "TSN_RWY_25R_07L",
            "pts": [
                [-2480.0, 9.85, -5060.0],
                [-3500.0, 9.85, -4882.0],
                [-4700.0, 9.85, -4674.0],
                [-5480.0, 12.50, -4538.0],
                [-6450.0, 115.00, -4368.0],
            ],
        },
        {
            "name": "TSN_RWY_25L_07R",
            "pts": [
                [-6015.0, 9.85, -3788.0],
                [-5050.0, 9.85, -4040.0],
                [-3790.0, 12.00, -4368.0],
                [-2750.0, 108.00, -4640.0],
            ],
        },
    ]

    payload = {
        "schema": "hcmc-city-life-v2",
        "roads": selected_roads,
        "metro_lines": metro_lines,
        "river_lanes": river_lanes,
        "airport_lanes": airport_lanes,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return {
        "roads": len(selected_roads),
        "metro_lines": len(metro_lines),
        "river_lanes": len(river_lanes),
        "airport_lanes": len(airport_lanes),
        "size_kb": round(out_path.stat().st_size / 1024.0, 1),
    }


def sync_raw_traffic_to_drive() -> int:
    if not DRIVE_TRAFFIC_DIR.parent.exists():
        return 0
    DRIVE_TRAFFIC_DIR.mkdir(parents=True, exist_ok=True)
    copied = 0
    for p in sorted(STAGE_RAW_DIR.glob("TF_*.glb")):
        dst = DRIVE_TRAFFIC_DIR / p.name
        if not dst.exists() or dst.stat().st_size != p.stat().st_size:
            shutil.copy2(p, dst)
        copied += 1
    proto = ASSETS_ARCH / "saigon_traffic_prototypes.glb"
    if proto.exists():
        shutil.copy2(proto, DRIVE_TRAFFIC_DIR / proto.name)
    return copied


def main() -> int:
    parser = argparse.ArgumentParser(description="Merge 143-tile traffic metadata & sync to Drive")
    parser.add_argument("--skip-drive-sync", action="store_true")
    args = parser.parse_args()

    meta_files = sorted(META_DIR.glob("T_*.json"))
    metas = [json.loads(p.read_text(encoding="utf-8")) for p in meta_files]
    if len(metas) < 143:
        raise RuntimeError(f"Expected 143 traffic metadata JSON files, found {len(metas)}")

    out_bin = ASSETS_TRAFFIC / "traffic_props_instances.bin"
    n_s, n_d, n_sig = build_props_bin(metas, out_bin)
    bin_kb = out_bin.stat().st_size / 1024.0

    corridor_path = ASSETS_GIS / "city_life_corridors.json"
    c_stats = build_corridors_v2(metas, corridor_path, corridor_path)
    drv_cnt = 0 if args.skip_drive_sync else sync_raw_traffic_to_drive()

    print(
        f"[MERGE TRAFFIC] metas={len(metas)} | props_bin={bin_kb:.1f}KB "
        f"(light_single={n_s}, light_double={n_d}, signals={n_sig}) | "
        f"corridors={c_stats} | drive_raw_synced={drv_cnt}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

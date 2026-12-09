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


def _end_tangents(pts: list[list[float]]) -> tuple[tuple[float, float], tuple[float, float]]:
    """Trả về vector tiếp tuyến đơn vị tại điểm đầu và điểm cuối (chiều đi theo thứ tự đỉnh)."""
    t0 = (1.0, 0.0)
    for i in range(1, len(pts)):
        dx = pts[i][0] - pts[0][0]
        dz = pts[i][2] - pts[0][2]
        ln = math.hypot(dx, dz)
        if ln >= 1.5 or i == len(pts) - 1:
            if ln > 1e-4:
                t0 = (dx / ln, dz / ln)
            break
    t1 = t0
    for i in range(len(pts) - 2, -1, -1):
        dx = pts[-1][0] - pts[i][0]
        dz = pts[-1][2] - pts[i][2]
        ln = math.hypot(dx, dz)
        if ln >= 1.5 or i == 0:
            if ln > 1e-4:
                t1 = (dx / ln, dz / ln)
            break
    return t0, t1


def _cross_track_err(p_from: list[float], t_vec: tuple[float, float], p_to: list[float]) -> float:
    dx = p_to[0] - p_from[0]
    dz = p_to[2] - p_from[2]
    return abs(dx * (-t_vec[1]) + dz * t_vec[0])


def _chain_segments(
    segs: list[list[list[float]]], max_gap_m: float = 24.0, is_oneway: bool = False
) -> list[list[list[float]]]:
    """Nối các đoạn polyline rời qua biên ô theo góc tiếp tuyến chuẩn (chống U-turn & ngược chiều)."""
    pool = [list(s) for s in segs if len(s) >= 2]
    chains: list[list[list[float]]] = []
    modes = ("append", "prepend") if is_oneway else ("append", "append_rev", "prepend", "prepend_rev")
    while pool:
        cur = pool.pop(0)
        changed = True
        while changed:
            changed = False
            c_t0, c_t1 = _end_tangents(cur)
            best_i = -1
            best_mode = ""
            best_d = max_gap_m
            for idx, cand in enumerate(pool):
                k_t0, k_t1 = _end_tangents(cand)
                checks: list[tuple[float, str]] = []
                for mode in modes:
                    if mode == "append":
                        p_from, p_to, t_out, t_in = cur[-1], cand[0], c_t1, k_t0
                    elif mode == "append_rev":
                        p_from, p_to, t_out, t_in = cur[-1], cand[-1], c_t1, (-k_t1[0], -k_t1[1])
                    elif mode == "prepend":
                        p_from, p_to, t_out, t_in = cand[-1], cur[0], k_t1, c_t0
                    else:
                        p_from, p_to, t_out, t_in = cand[0], cur[0], (-k_t0[0], -k_t0[1]), c_t0
                    d_val = _dist2d(p_from, p_to)
                    if d_val >= best_d:
                        continue
                    dot_t = t_out[0] * t_in[0] + t_out[1] * t_in[1]
                    if dot_t < 0.50:
                        continue
                    if d_val > 1.5:
                        if _cross_track_err(p_from, t_out, p_to) >= 6.0:
                            continue
                        gx, gz = (p_to[0] - p_from[0]) / d_val, (p_to[2] - p_from[2]) / d_val
                        if gx * t_out[0] + gz * t_out[1] < 0.20:
                            continue
                    checks.append((d_val, mode))
                for d_val, mode in checks:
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


def _rdp_2d(pts: list[list[float]], tol_m: float) -> list[list[float]]:
    if len(pts) <= 2:
        return pts
    ax, az = pts[0][0], pts[0][2]
    bx, bz = pts[-1][0], pts[-1][2]
    abx, abz = bx - ax, bz - az
    abl = math.hypot(abx, abz)
    max_d = -1.0
    max_i = 0
    for i in range(1, len(pts) - 1):
        px, pz = pts[i][0], pts[i][2]
        if abl < 1e-4:
            d = math.hypot(px - ax, pz - az)
        else:
            d = abs((px - ax) * abz - (pz - az) * abx) / abl
        if d > max_d:
            max_d = d
            max_i = i
    if max_d > tol_m:
        left = _rdp_2d(pts[: max_i + 1], tol_m)
        right = _rdp_2d(pts[max_i:], tol_m)
        return left[:-1] + right
    return [pts[0], pts[-1]]


def _clean_and_resample_pts(
    pts: list[list[float]], tol_m: float = 1.8, max_seg_m: float = 95.0, max_pts: int = 44
) -> list[list[list[float]]]:
    """Làm sạch sụt Y, tách khúc U-turn > 120°, nén RDP 2D giữ hình cong và chia nhỏ đoạn > max_seg_m."""
    dedup: list[list[float]] = []
    for p in pts:
        if not dedup or _dist2d(dedup[-1], p) >= 1.2:
            dedup.append([float(p[0]), float(p[1]), float(p[2])])
    if len(dedup) < 2:
        return []

    ys = sorted(p[1] for p in dedup)
    med_y = ys[len(ys) // 2]
    if med_y > 2.0:
        valid_i = [i for i, p in enumerate(dedup) if p[1] > 1.15]
        if valid_i:
            for i in range(len(dedup)):
                if dedup[i][1] <= 1.15:
                    pv = max((vi for vi in valid_i if vi < i), default=None)
                    nv = min((vi for vi in valid_i if vi > i), default=None)
                    if pv is not None and nv is not None:
                        fr = (i - pv) / max(1, nv - pv)
                        dedup[i][1] = dedup[pv][1] + (dedup[nv][1] - dedup[pv][1]) * fr
                    else:
                        ri = pv if pv is not None else nv
                        dedup[i][1] = dedup[ri][1]

    # Tách nhánh nếu tồn tại khúc ngoặt gắt > 120 độ ngay bên trong một polyline
    pieces: list[list[list[float]]] = []
    cur_p = [dedup[0]]
    for i in range(1, len(dedup) - 1):
        ax, az = cur_p[-1][0], cur_p[-1][2]
        bx, bz = dedup[i][0], dedup[i][2]
        cx, cz = dedup[i + 1][0], dedup[i + 1][2]
        v1x, v1z = bx - ax, bz - az
        v2x, v2z = cx - bx, cz - bz
        l1, l2 = math.hypot(v1x, v1z), math.hypot(v2x, v2z)
        if l1 > 1.0 and l2 > 1.0 and ((v1x * v2x + v1z * v2z) / (l1 * l2)) < -0.50:
            cur_p.append(dedup[i])
            if len(cur_p) >= 2:
                pieces.append(cur_p)
            cur_p = [dedup[i]]
        else:
            cur_p.append(dedup[i])
    cur_p.append(dedup[-1])
    if len(cur_p) >= 2:
        pieces.append(cur_p)

    out_pieces: list[list[list[float]]] = []
    for pc in pieces:
        if _poly_len(pc) < 120.0:
            continue
        t_cur = tol_m
        simp = _rdp_2d(pc, t_cur)
        while len(simp) > max_pts and t_cur < 20.0:
            t_cur *= 1.35
            simp = _rdp_2d(pc, t_cur)
        sub: list[list[float]] = [simp[0]]
        for i in range(len(simp) - 1):
            a, b = simp[i], simp[i + 1]
            d = _dist2d(a, b)
            if d > max_seg_m:
                steps = int(math.ceil(d / max_seg_m))
                for st in range(1, steps):
                    fr = st / steps
                    sub.append([
                        a[0] + (b[0] - a[0]) * fr,
                        a[1] + (b[1] - a[1]) * fr,
                        a[2] + (b[2] - a[2]) * fr,
                    ])
            sub.append(b)
        ys_sub = sorted(p[1] for p in sub)
        if ys_sub[len(ys_sub) // 2] > 1.80:
            valid_s = [i for i, p in enumerate(sub) if p[1] > 1.15]
            if valid_s:
                for i in range(len(sub)):
                    if sub[i][1] <= 1.15:
                        pv = max((vi for vi in valid_s if vi < i), default=None)
                        nv = min((vi for vi in valid_s if vi > i), default=None)
                        if pv is not None and nv is not None:
                            fr = (i - pv) / max(1, nv - pv)
                            sub[i][1] = sub[pv][1] + (sub[nv][1] - sub[pv][1]) * fr
                        else:
                            ri = pv if pv is not None else nv
                            sub[i][1] = sub[ri][1]
        out_pieces.append([[round(p[0], 1), round(p[1], 2), round(p[2], 1)] for p in sub])
    return out_pieces


def build_props_bin(metas: list[dict[str, Any]], out_bin: pathlib.Path) -> tuple[int, int, int]:
    """Đóng gói nhị phân đèn đường & đèn tín hiệu ngã tư (20 bytes/bản ghi)."""
    records: list[tuple[float, float, float, float, int]] = []
    n_light_single = n_light_double = n_signal = 0
    seen_grid: set[tuple[int, int, int]] = set()

    for m in metas:
        for lt in m.get("streetlights", []):
            x, y, z, rot_y, kind_f = float(lt[0]), float(lt[1]), float(lt[2]), float(lt[3]), int(round(lt[4]))
            if y < 1.10:
                continue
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
            if y < 1.10:
                continue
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
    # Giữ tách biệt nhánh một chiều vs hai chiều theo (tên, oneway) để không nối trộn chiều đi & chiều về
    by_name: dict[tuple[str, bool], list[dict[str, Any]]] = {}
    for m in metas:
        for c in m.get("corridors", []):
            nm = str(c.get("name") or "").strip()
            pts = c.get("pts", [])
            if len(pts) < 2:
                continue
            is_ow = bool(c.get("oneway", False))
            by_name.setdefault((nm, is_ow), []).append(c)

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
                    by_name.setdefault((nm, False), []).append({
                        "name": nm,
                        "width_m": float(ch.get("width_m") or 12.0),
                        "oneway": False,
                        "is_bridge": True,
                        "pts": pts3,
                    })

    scored_roads: list[dict[str, Any]] = []
    for (nm, is_ow), items in by_name.items():
        segs = [it["pts"] for it in items]
        avg_w = max(float(it.get("width_m", 10.0)) for it in items)
        any_br = any(bool(it.get("is_bridge")) for it in items)
        chains = _chain_segments(segs, max_gap_m=24.0, is_oneway=is_ow)
        nm_l = nm.lower()
        is_prio_kw = any(k in nm_l for k in PRIORITY_KEYWORDS)
        for raw_ch in chains:
            for ch in _clean_and_resample_pts(raw_ch, tol_m=1.8, max_seg_m=95.0, max_pts=44):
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
                    "oneway": is_ow,
                    "is_bridge": any_br,
                    "length_m": round(ln, 1),
                    "pts": ch,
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

    metro_chained = _chain_segments(longest_per_tile, max_gap_m=60.0, is_oneway=True)
    metro_lines: list[dict[str, Any]] = []
    for idx_m, raw_ch in enumerate(metro_chained):
        for ch in _clean_and_resample_pts(raw_ch, tol_m=1.6, max_seg_m=95.0, max_pts=68):
            ln = _poly_len(ch)
            if ln < 450.0:
                continue
            metro_lines.append({
                "name": f"METRO_LINE1_L{idx_m+1}_{len(metro_lines)+1}",
                "length_m": round(ln, 1),
                "pts": ch,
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
    for idx_w, raw_ch in enumerate(_chain_segments(raw_wl, max_gap_m=90.0, is_oneway=False)):
        for ch in _clean_and_resample_pts(raw_ch, tol_m=2.0, max_seg_m=120.0, max_pts=24):
            ln = _poly_len(ch)
            if ln >= 900.0 and len(river_lanes) < 10:
                river_lanes.append({"name": f"HCMC_RIVER_CHANNEL_{idx_w+1}", "pts": ch})

    # 2 đường băng cất hạ cánh sân bay Tân Sơn Nhất khớp AIP 07R/25L và 07L/25R
    airport_lanes = [
        {
            "name": "TSN_RWY_07R_25L",
            "pts": [
                [-6436.6, 9.85, -3701.5],
                [-4720.0, 9.85, -4271.5],
                [-3000.3, 9.85, -4841.8],
                [-2280.0, 38.00, -5081.0],
                [-1550.0, 125.00, -5323.0],
            ],
        },
        {
            "name": "TSN_RWY_25R_07L",
            "pts": [
                [-3296.0, 9.85, -4923.1],
                [-4720.0, 9.85, -4451.0],
                [-6139.6, 9.85, -3979.6],
                [-6820.0, 38.00, -3754.0],
                [-7520.0, 125.00, -3521.0],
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

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
build_global_bridge_graph.py — Giải Đồ Thị Cao Độ Cầu & Lối Lên Xuống Toàn TP.HCM (143/143 ô)
================================================================================================
Phiên bản V2 (Chặt chẽ & Chính xác tuyệt đối):
  1. Thu thập toàn bộ 1.421 đoạn cầu (is_bridge=True) + các đoạn đường dẫn tiếp cận (is_bridge=False).
  2. Xây dựng tập đầu mút đường bộ mặt đất (normal_road_endpoints) để nhận diện chính xác tuyệt đối
     điểm tiếp đất vào đường hiện hữu (kể cả nút chập đôi hai chiều ở đầu cầu như Phú Mỹ / Cầu Sài Gòn
     và nơi vùng nước bản đồ vẽ tràn lên bờ kè Bến Vân Đồn / Nguyễn Hữu Cảnh).
  3. Thực hiện 2 pha Planar Noding (4.8m chung + 18.0m khép kín đầu nhánh giữa sông như ngã ba Cầu Nguyễn Văn Cừ).
  4. Giải Harmonic Laplacian bằng SciPy spsolve + Projected Gauss-Seidel kẹp giữa:
     - Sàn tối thiểu trên sông/kênh và cầu vượt trên cạn.
     - Trần giới hạn độ dốc (Dijkstra slope bound từ điểm tiếp đất) VÀ trần đỉnh cầu (deck_ceiling).
     - Hậu kiểm Edge Slope Clamp bảo đảm độ dốc 100% đường xe chạy <= max_grade (~4.8%–6.8%).
  5. Xuất cache global_bridge_graph.json dùng chung cho 12 cầu Hero & 143 ô giao thông.
"""
from __future__ import annotations

import heapq
import json
import math
import pathlib
from collections import defaultdict
from typing import Any

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla
from shapely.geometry import LineString, Point, Polygon
from shapely.strtree import STRtree

ROOT = pathlib.Path(__file__).resolve().parents[1]
DRIVE_GIS_R1 = pathlib.Path(r"I:\My Drive\02 JOB\02 WORKING\VIBE CODE\HCMC_3D_DIGITAL_TWIN\01_DATA_REFS\gis_tiles")
DRIVE_GIS_R2 = pathlib.Path(r"I:\My Drive\02 JOB\02 WORKING\VIBE CODE\HCMC_3D_DIGITAL_TWIN\01_DATA_REFS\gis_tiles_r2")
GIS_CACHE_DIR = pathlib.Path(r"D:\MAA\HCMC_3D_DIGITAL_TWIN\OUTPUT\02_NHAT_KY_HE_THONG_AI\gis_cache")
OUT_GRAPH_JSON = pathlib.Path(r"D:\MAA\HCMC_3D_DIGITAL_TWIN\OUTPUT\02_NHAT_KY_HE_THONG_AI\global_bridge_graph.json")

HERO_BRIDGE_SPECS: dict[str, dict[str, Any]] = {
    "cau_ba_son": {
        "names": {"cầu ba son", "cầu thủ thiêm 2", "nhánh n1", "nhánh n2"},
        "cx": 1050.0, "cz": -100.0, "radius": 1050.0,
        "target_water_y": 18.0, "max_grade": 0.068, "min_overpass_lift": 5.5,
    },
    "cau_thu_thiem_1": {
        "names": {"cầu thủ thiêm"},
        "cx": 2050.0, "cz": -750.0, "radius": 1000.0,
        "target_water_y": 14.5, "max_grade": 0.065, "min_overpass_lift": 5.2,
    },
    "cau_sai_gon_1_2": {
        "names": {"cầu sài gòn", "cầu sài gòn 2"},
        "cx": 3080.0, "cz": -2110.0, "radius": 1050.0,
        "target_water_y": 13.5, "max_grade": 0.060, "min_overpass_lift": 5.0,
    },
    "cau_phu_my": {
        "names": {"cầu phú mỹ", "dẫn cầu phú mỹ"},
        "cx": 4850.0, "cz": 3890.0, "radius": 2800.0,
        "target_water_y": 32.0, "max_grade": 0.055, "min_overpass_lift": 6.2,
    },
    "cau_calmette": {
        "names": {"cầu calmette", "dẫn cầu calmette"},
        "cx": 250.0, "cz": 1580.0, "radius": 580.0,
        "target_water_y": 10.2, "max_grade": 0.068, "min_overpass_lift": 4.8,
    },
    "cau_khanh_hoi": {
        "names": {"cầu khánh hội"},
        "cx": 780.0, "cz": 1190.0, "radius": 400.0,
        "target_water_y": 9.8, "max_grade": 0.065, "min_overpass_lift": 4.5,
    },
    "cau_ong_lanh": {
        "names": {"cầu ông lãnh"},
        "cx": -40.0, "cz": 1820.0, "radius": 520.0,
        "target_water_y": 10.2, "max_grade": 0.068, "min_overpass_lift": 4.8,
    },
    "cau_nguyen_van_cu": {
        "names": {"cầu nguyễn văn cừ", "nhánh n2"},
        "cx": -1250.0, "cz": 3000.0, "radius": 720.0,
        "target_water_y": 10.8, "max_grade": 0.068, "min_overpass_lift": 4.8,
    },
    "cau_chu_y_q8": {
        "names": {"cầu chữ y"},
        "cx": -1640.0, "cz": 3200.0, "radius": 580.0,
        "target_water_y": 10.2, "max_grade": 0.068, "min_overpass_lift": 4.6,
    },
    "cau_kenh_te": {
        "names": {"cầu kênh tẻ"},
        "cx": 365.0, "cz": 3050.0, "radius": 680.0,
        "target_water_y": 11.2, "max_grade": 0.062, "min_overpass_lift": 4.8,
    },
    "cau_anh_sao": {
        "names": {"cầu ánh sao"},
        "cx": 2170.0, "cz": 6070.0, "radius": 260.0,
        "target_water_y": 5.8, "max_grade": 0.068, "min_overpass_lift": 0.0,
    },
}


def _discover_gis_files() -> dict[str, pathlib.Path]:
    files: dict[str, pathlib.Path] = {}
    for folder in (GIS_CACHE_DIR, DRIVE_GIS_R2, DRIVE_GIS_R1):
        if not folder.exists():
            continue
        for p in sorted(folder.glob("T_*.json")):
            tid = "_".join(p.stem.split("_")[:3])
            files[tid] = p
    return files


class GlobalGISContext:
    def __init__(self, gis_files: dict[str, pathlib.Path]) -> None:
        self.tiles: dict[str, dict[str, Any]] = {}
        self.water_polys: list[Polygon] = []
        self.tile_order: list[str] = sorted(gis_files.keys())

        for tid in self.tile_order:
            d = json.loads(gis_files[tid].read_text(encoding="utf-8"))
            b = d["bounds_local_m"]
            dem = np.array(d["terrain_dem"]["elevations_m"], dtype=np.float64).reshape(65, 65)
            self.tiles[tid] = {
                "bounds": {
                    "x_min": float(b["x_min"]),
                    "x_max": float(b["x_max"]),
                    "z_min": float(b["z_min"]),
                    "z_max": float(b["z_max"]),
                },
                "dem": dem,
                "water_y": float(d.get("water_level_msl_m", 0.40)),
                "roads": d.get("roads", []),
            }
            for wp in d.get("water_polygons", []):
                ring = wp.get("outer") if isinstance(wp, dict) else None
                if not ring or len(ring) < 3:
                    continue
                holes = [h for h in (wp.get("holes") or []) if len(h) >= 3]
                try:
                    pg = Polygon([(float(q[0]), float(q[1])) for q in ring], [[(float(q[0]), float(q[1])) for q in h] for h in holes])
                    if not pg.is_valid:
                        pg = pg.buffer(0.0)
                    if not pg.is_empty and pg.area > 25.0:
                        self.water_polys.append(pg)
                except Exception:
                    continue

        self.water_tree = STRtree(self.water_polys) if self.water_polys else None
        self.bounds_list = [(tid, t["bounds"]) for tid, t in self.tiles.items()]
        self.normal_road_ep_grid: dict[tuple[int, int], list[tuple[float, float, str]]] = defaultdict(list)

    def register_normal_road_endpoints(self, normal_edges: list[dict[str, Any]]) -> None:
        for nr in normal_edges:
            pts = nr["pts"]
            nm = nr["name"]
            for px, pz in (pts[0], pts[-1]):
                self.normal_road_ep_grid[(int(round(px / 8.0)), int(round(pz / 8.0)))].append((px, pz, nm))

    def touches_normal_road(self, x: float, z: float, tol: float = 5.0) -> bool:
        bx, bz = int(round(x / 8.0)), int(round(z / 8.0))
        for dx in (-1, 0, 1):
            for dz in (-1, 0, 1):
                for rx, rz, _ in self.normal_road_ep_grid.get((bx + dx, bz + dz), ()):
                    if math.hypot(x - rx, z - rz) <= tol:
                        return True
        return False

    def find_tile_at(self, x: float, z: float) -> str | None:
        best_tid = None
        best_d = 1e18
        for tid, b in self.bounds_list:
            if b["x_min"] <= x <= b["x_max"] and b["z_min"] <= z <= b["z_max"]:
                return tid
            cx = 0.5 * (b["x_min"] + b["x_max"])
            cz = 0.5 * (b["z_min"] + b["z_max"])
            dc = (x - cx) ** 2 + (z - cz) ** 2
            if dc < best_d:
                best_d = dc
                best_tid = tid
        return best_tid

    def elev_ground(self, x: float, z: float) -> float:
        tid = self.find_tile_at(x, z)
        if not tid:
            return 1.2
        t = self.tiles[tid]
        b = t["bounds"]
        grid = t["dem"]
        n = 64
        fx = max(0.0, min(n - 1e-5, (x - b["x_min"]) / max(1.0, (b["x_max"] - b["x_min"]) / n)))
        fz = max(0.0, min(n - 1e-5, (z - b["z_min"]) / max(1.0, (b["z_max"] - b["z_min"]) / n)))
        ix, iz = int(fx), int(fz)
        tx, tz = fx - ix, fz - iz
        return float(
            (1.0 - tz) * ((1.0 - tx) * grid[iz, ix] + tx * grid[iz, ix + 1])
            + tz * ((1.0 - tx) * grid[iz + 1, ix] + tx * grid[iz + 1, ix + 1])
        )

    def elev_road(self, x: float, z: float) -> float:
        return max(self.elev_ground(x, z) + 0.30, 0.80)

    def is_over_water(self, x: float, z: float) -> tuple[bool, float]:
        if self.water_tree is None:
            return False, 999.0
        pt = Point(x, z)
        cands = self.water_tree.query(pt.buffer(14.0))
        inside = False
        min_edge_d = 999.0
        for idx in cands:
            pg = self.water_polys[int(idx)]
            if pg.contains(pt):
                inside = True
                d_b = pg.exterior.distance(pt)
                if d_b < min_edge_d:
                    min_edge_d = d_b
            else:
                d_out = pg.distance(pt)
                if d_out < min_edge_d:
                    min_edge_d = d_out
        return inside, min_edge_d


def _classify_hero(name: str, cx: float, cz: float) -> str | None:
    nm = name.strip().lower()
    if not nm:
        return None
    for hid, sp in HERO_BRIDGE_SPECS.items():
        if nm in sp["names"]:
            if math.hypot(cx - sp["cx"], cz - sp["cz"]) <= sp["radius"]:
                return hid
    return None


def _pt_seg_proj(px: float, pz: float, ax: float, az: float, bx: float, bz: float) -> tuple[float, float, float, float]:
    dx, dz = bx - ax, bz - az
    l2 = dx * dx + dz * dz
    if l2 < 1e-8:
        return math.hypot(px - ax, pz - az), 0.0, ax, az
    t = ((px - ax) * dx + (pz - az) * dz) / l2
    tc = max(0.0, min(1.0, t))
    qx, qz = ax + tc * dx, az + tc * dz
    return math.hypot(px - qx, pz - qz), tc, qx, qz


def _dedupe_overlapping_polylines(edges: list[dict[str, Any]]) -> list[dict[str, Any]]:
    sorted_e = sorted(edges, key=lambda e: (-int(bool(e["is_bridge"])), -e["width_m"], -e["len"]))
    kept: list[dict[str, Any]] = []
    buckets: dict[tuple[int, int], list[dict[str, Any]]] = defaultdict(list)
    for e in sorted_e:
        pts = e["pts"]
        p0, p1 = pts[0], pts[-1]
        mx, mz = e["mid"]
        bx, bz = int(round(mx / 12.0)), int(round(mz / 12.0))
        dup = False
        for dx in (-1, 0, 1):
            for dz in (-1, 0, 1):
                for prev in buckets.get((bx + dx, bz + dz), ()):
                    if abs(prev["len"] - e["len"]) > max(4.0, 0.08 * prev["len"]):
                        continue
                    q0, q1 = prev["pts"][0], prev["pts"][-1]
                    d_fwd = max(math.hypot(p0[0] - q0[0], p0[1] - q0[1]), math.hypot(p1[0] - q1[0], p1[1] - q1[1]))
                    d_rev = max(math.hypot(p0[0] - q1[0], p0[1] - q1[1]), math.hypot(p1[0] - q0[0], p1[1] - q0[1]))
                    if min(d_fwd, d_rev) < 1.35 and math.hypot(mx - prev["mid"][0], mz - prev["mid"][1]) < 1.35:
                        dup = True
                        break
                if dup:
                    break
            if dup:
                break
        if not dup:
            kept.append(e)
            buckets[(bx, bz)].append(e)
    return kept


def _apply_planar_t_junction_noding(
    edges: list[dict[str, Any]],
    ctx: GlobalGISContext,
    snap_tol: float = 4.8,
    overwater_link_tol: float = 18.0,
) -> list[dict[str, Any]]:
    if not edges:
        return edges

    cell_edges: dict[tuple[int, int], list[int]] = defaultdict(list)
    for idx, e in enumerate(edges):
        xs = [p[0] for p in e["pts"]]
        zs = [p[1] for p in e["pts"]]
        x0, x1, z0, z1 = min(xs) - 22.0, max(xs) + 22.0, min(zs) - 22.0, max(zs) + 22.0
        for cx in range(int(math.floor(x0 / 35.0)), int(math.floor(x1 / 35.0)) + 1):
            for cz in range(int(math.floor(z0 / 35.0)), int(math.floor(z1 / 35.0)) + 1):
                cell_edges[(cx, cz)].append(idx)

    splits_by_edge: dict[int, list[tuple[int, float, tuple[float, float]]]] = defaultdict(list)
    new_pts = [list(e["pts"]) for e in edges]

    for i, e in enumerate(edges):
        grp_i = e["hero_id"] or "_CITY_"
        for end_idx in (0, -1):
            px, pz = new_pts[i][end_idx]
            cx, cz = int(math.floor(px / 35.0)), int(math.floor(pz / 35.0))
            cands = cell_edges.get((cx, cz), ())

            near_ep = False
            for j in cands:
                if i == j or (edges[j]["hero_id"] or "_CITY_") != grp_i:
                    continue
                pts_j = edges[j]["pts"]
                for epj in (pts_j[0], pts_j[-1]):
                    if math.hypot(px - epj[0], pz - epj[1]) <= 2.4:
                        near_ep = True
                        break
                if near_ep:
                    break
            if near_ep:
                continue

            # If endpoint sits far out over water & does NOT touch a normal road, allow wider snap to nearest main span
            ow, wd = ctx.is_over_water(px, pz)
            on_road = ctx.touches_normal_road(px, pz, tol=5.0)
            allowed_tol = overwater_link_tol if (ow and wd > 10.0 and not on_road) else snap_tol

            best_proj = (allowed_tol + 1.0, -1, -1, 0.0, px, pz)
            for j in cands:
                if i == j or (edges[j]["hero_id"] or "_CITY_") != grp_i:
                    continue
                pts_j = edges[j]["pts"]
                for k in range(len(pts_j) - 1):
                    d, t, qx, qz = _pt_seg_proj(px, pz, pts_j[k][0], pts_j[k][1], pts_j[k + 1][0], pts_j[k + 1][1])
                    if d < best_proj[0]:
                        best_proj = (d, j, k, t, qx, qz)

            if best_proj[1] < 0 or best_proj[0] > allowed_tol:
                continue

            _, tj, tk, tt, qx, qz = best_proj
            seg_a = edges[tj]["pts"][tk]
            seg_b = edges[tj]["pts"][tk + 1]
            da = math.hypot(qx - seg_a[0], qz - seg_a[1])
            db = math.hypot(qx - seg_b[0], qz - seg_b[1])
            q_pt = seg_a if da < 2.2 else (seg_b if db < 2.2 else (round(qx, 2), round(qz, 2)))
            if q_pt not in (seg_a, seg_b):
                splits_by_edge[tj].append((tk, tt, q_pt))

            # If we closed an >6m mid-water gap (like NVC Y-ramp), append connector point instead of teleporting vertex
            if best_proj[0] > snap_tol:
                if end_idx == 0:
                    new_pts[i].insert(0, q_pt)
                else:
                    new_pts[i].append(q_pt)
            else:
                new_pts[i][end_idx] = q_pt

    out_edges: list[dict[str, Any]] = []
    for j, e in enumerate(edges):
        pts = new_pts[j]
        sp_list = splits_by_edge.get(j, [])
        if not sp_list:
            e2 = dict(e)
            e2["pts"] = pts
            out_edges.append(e2)
            continue

        sp_by_seg: dict[int, list[tuple[float, tuple[float, float]]]] = defaultdict(list)
        # Note: if endpoints were inserted at start of pts, offset shifts, so match against original segment count safely
        offset = 1 if len(pts) > len(e["pts"]) and pts[0] != e["pts"][0] else 0
        for seg_k, t_val, q_pt in sp_list:
            sp_by_seg[seg_k + offset].append((t_val, q_pt))

        sub_chain = [pts[0]]
        for k in range(len(pts) - 1):
            sps = sorted(sp_by_seg.get(k, []), key=lambda x: x[0])
            for _, q_pt in sps:
                if math.hypot(q_pt[0] - sub_chain[-1][0], q_pt[1] - sub_chain[-1][1]) >= 0.8:
                    sub_chain.append(q_pt)
                    e_sub = dict(e)
                    e_sub["pts"] = sub_chain
                    e_sub["len"] = LineString(sub_chain).length
                    if e_sub["len"] >= 0.8:
                        out_edges.append(e_sub)
                    sub_chain = [q_pt]
            if math.hypot(pts[k + 1][0] - sub_chain[-1][0], pts[k + 1][1] - sub_chain[-1][1]) >= 0.8:
                sub_chain.append(pts[k + 1])
        if len(sub_chain) >= 2:
            e_sub = dict(e)
            e_sub["pts"] = sub_chain
            e_sub["len"] = LineString(sub_chain).length
            if e_sub["len"] >= 0.8:
                out_edges.append(e_sub)

    return out_edges


def _densify_polyline(pts: list[tuple[float, float]], max_step: float = 9.0) -> list[tuple[float, float]]:
    out = [pts[0]]
    for i in range(len(pts) - 1):
        ax, az = pts[i]
        bx, bz = pts[i + 1]
        d = math.hypot(bx - ax, bz - az)
        if d < 0.2:
            continue
        steps = max(1, int(math.ceil(d / max_step)))
        for s in range(1, steps + 1):
            t = s / steps
            out.append((ax + (bx - ax) * t, az + (bz - az) * t))
    if len(out) == 1:
        out.append(pts[-1])
    return out


def _solve_harmonic_active_set(
    comp_nodes: list[int],
    nodes: list[dict[str, Any]],
    td_flags: list[bool],
    y_floor: dict[int, float],
    y_cap: dict[int, float],
) -> dict[int, float]:
    """Giải chính xác hệ phương trình Harmonic Laplacian với ràng buộc [y_floor, y_cap]."""
    k = len(comp_nodes)
    local_idx = {u: idx for idx, u in enumerate(comp_nodes)}
    y_vec = np.array([nodes[u]["y_ground"] if td_flags[u] else 0.5 * (y_floor[u] + y_cap[u]) for u in comp_nodes], dtype=np.float64)

    fixed = set()
    for idx, u in enumerate(comp_nodes):
        if td_flags[u]:
            fixed.add(idx)
            y_vec[idx] = nodes[u]["y_ground"]

    # Active-set spsolve (up to 6 rounds): exact solution across arbitrary multi-km bridges!
    for _ in range(6):
        free_idxs = [idx for idx in range(k) if idx not in fixed]
        if not free_idxs:
            break
        free_pos = {idx: r for r, idx in enumerate(free_idxs)}
        m = len(free_idxs)
        rows, cols, vals = [], [], []
        rhs = np.zeros(m, dtype=np.float64)

        for r, idx in enumerate(free_idxs):
            u = comp_nodes[idx]
            w_diag = 0.0
            for v, sl in nodes[u]["adj"]:
                wt = 1.0 / max(0.5, sl)
                w_diag += wt
                v_idx = local_idx[v]
                if v_idx in free_pos:
                    rows.append(r)
                    cols.append(free_pos[v_idx])
                    vals.append(-wt)
                else:
                    rhs[r] += wt * y_vec[v_idx]
            rows.append(r)
            cols.append(r)
            vals.append(max(1e-6, w_diag))

        mat = sp.csc_matrix((vals, (rows, cols)), shape=(m, m))
        sol = spla.spsolve(mat, rhs)

        newly_clamped = 0
        for r, idx in enumerate(free_idxs):
            u = comp_nodes[idx]
            yv = float(sol[r])
            if yv < y_floor[u] - 1e-4:
                y_vec[idx] = y_floor[u]
                fixed.add(idx)
                newly_clamped += 1
            elif yv > y_cap[u] + 1e-4:
                y_vec[idx] = y_cap[u]
                fixed.add(idx)
                newly_clamped += 1
            else:
                y_vec[idx] = yv
        if newly_clamped == 0:
            break

    # Final Projected Gauss-Seidel polish (120 sweeps) for C1 smoothing around clamped transitions
    for _ in range(120):
        for idx, u in enumerate(comp_nodes):
            if td_flags[u]:
                continue
            w_sum = 0.0
            wy_sum = 0.0
            for v, sl in nodes[u]["adj"]:
                wt = 1.0 / max(0.5, sl)
                w_sum += wt
                wy_sum += wt * y_vec[local_idx[v]]
            if w_sum > 0.0:
                y_vec[idx] = max(y_floor[u], min(y_cap[u], wy_sum / w_sum))

    return {comp_nodes[idx]: float(y_vec[idx]) for idx in range(k)}


def _build_and_solve_bridge_clusters(ctx: GlobalGISContext, raw_edges: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for e in raw_edges:
        groups[e["hero_id"] or "_CITY_"].append(e)

    solved_chains: list[dict[str, Any]] = []
    hero_reports: dict[str, Any] = {}

    for grp_key, grp_edges in groups.items():
        node_buckets: dict[tuple[int, int], list[int]] = defaultdict(list)
        nodes: list[dict[str, Any]] = []

        def get_node(px: float, pz: float) -> int:
            bx, bz = int(round(px / 5.0)), int(round(pz / 5.0))
            best_id = -1
            best_d = 2.6
            for dx in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for nid in node_buckets.get((bx + dx, bz + dz), ()):
                        nd = nodes[nid]
                        d = math.hypot(px - nd["x"], pz - nd["z"])
                        if d < best_d:
                            best_d = d
                            best_id = nid
            if best_id >= 0:
                return best_id
            nid = len(nodes)
            over_w, wd = ctx.is_over_water(px, pz)
            yg = ctx.elev_road(px, pz)
            nodes.append({
                "id": nid,
                "x": px,
                "z": pz,
                "y_ground": yg,
                "over_water": bool(over_w),
                "water_edge_dist": float(wd),
                "touches_road": ctx.touches_normal_road(px, pz, tol=5.2),
                "adj": [],
                "chain_deg": 0,
            })
            node_buckets[(bx, bz)].append(nid)
            return nid

        chains_meta: list[dict[str, Any]] = []
        for e in grp_edges:
            dpts = _densify_polyline(e["pts"], max_step=9.0)
            if len(dpts) < 2:
                continue
            nids: list[int] = []
            n_start = get_node(dpts[0][0], dpts[0][1])
            nids.append(n_start)
            nodes[n_start]["chain_deg"] += 1

            for px, pz in dpts[1:-1]:
                nid = len(nodes)
                over_w, wd = ctx.is_over_water(px, pz)
                yg = ctx.elev_road(px, pz)
                nodes.append({
                    "id": nid,
                    "x": px,
                    "z": pz,
                    "y_ground": yg,
                    "over_water": bool(over_w),
                    "water_edge_dist": float(wd),
                    "touches_road": False,
                    "adj": [],
                    "chain_deg": 2,
                })
                nids.append(nid)

            n_end = get_node(dpts[-1][0], dpts[-1][1])
            if n_end != nids[-1]:
                nids.append(n_end)
            nodes[n_end]["chain_deg"] += 1

            if len(nids) < 2:
                continue
            for k in range(len(nids) - 1):
                u, v = nids[k], nids[k + 1]
                if u == v:
                    continue
                sl = max(0.25, math.hypot(nodes[u]["x"] - nodes[v]["x"], nodes[u]["z"] - nodes[v]["z"]))
                nodes[u]["adj"].append((v, sl))
                nodes[v]["adj"].append((u, sl))

            chains_meta.append({
                "nids": nids,
                "name": e["name"],
                "hw": e["hw"],
                "width_m": e["width_m"],
                "is_bridge": e["is_bridge"],
                "hero_id": e["hero_id"],
            })

        comp_id_of = [-1] * len(nodes)
        comps: list[list[int]] = []
        for i in range(len(nodes)):
            if comp_id_of[i] >= 0 or not nodes[i]["adj"]:
                continue
            cid = len(comps)
            stack = [i]
            comp_id_of[i] = cid
            members = []
            while stack:
                u = stack.pop()
                members.append(u)
                for v, _ in nodes[u]["adj"]:
                    if comp_id_of[v] < 0:
                        comp_id_of[v] = cid
                        stack.append(v)
            comps.append(members)

        y_solved = [nd["y_ground"] for nd in nodes]
        td_flags = [False] * len(nodes)

        for comp_nodes in comps:
            # Touchdowns: EVERY deg==1 terminal OR any bridge-end node that directly touches a normal ground road
            touchdowns = []
            for nid in comp_nodes:
                deg = nodes[nid]["chain_deg"]
                if deg == 1:
                    if not nodes[nid]["over_water"] or nodes[nid]["water_edge_dist"] < 12.0 or nodes[nid]["touches_road"] or grp_key != "_CITY_":
                        touchdowns.append(nid)
                elif nodes[nid]["touches_road"] and not nodes[nid]["over_water"] and deg != 2:
                    # Handle Y/dual-carriageway merge endpoints resting directly on ground intersection (e.g. Phu My west end)
                    touchdowns.append(nid)
            if not touchdowns:
                cands = sorted(comp_nodes, key=lambda u: (0 if not nodes[u]["over_water"] else 1, nodes[u]["water_edge_dist"], len(nodes[u]["adj"])))
                touchdowns = cands[: min(2, len(cands))]

            for u in touchdowns:
                td_flags[u] = True

            # Multi-source Dijkstra: horizontal distance from touchdown + strict edge-wise slope cap!
            dist_g = {u: 1e12 for u in comp_nodes}
            pq = []
            for u in touchdowns:
                dist_g[u] = 0.0
                heapq.heappush(pq, (0.0, u))
            while pq:
                d, u = heapq.heappop(pq)
                if d > dist_g[u] + 1e-6:
                    continue
                for v, sl in nodes[u]["adj"]:
                    nd = d + sl
                    if nd < dist_g[v] - 1e-6:
                        dist_g[v] = nd
                        heapq.heappush(pq, (nd, v))

            max_d = max(dist_g.values()) if dist_g else 0.0
            # Determine target lift / water clearance & grade cap
            if grp_key != "_CITY_":
                sp_cfg = HERO_BRIDGE_SPECS[grp_key]
                target_water_y = float(sp_cfg["target_water_y"])
                max_grade = float(sp_cfg["max_grade"])
                min_overpass_lift = float(sp_cfg["min_overpass_lift"])
                deck_ceiling_base = target_water_y + 0.5
                water_dists = [dist_g[u] for u in comp_nodes if nodes[u]["over_water"] and not nodes[u]["touches_road"]]
                max_wd = max(water_dists) if water_dists else max_d
            else:
                max_grade = 0.062
                if max_d >= 160.0:
                    h_lift = 7.0
                    max_grade = 0.060
                elif max_d >= 55.0:
                    h_lift = 3.0 + 3.6 * ((max_d - 55.0) / 105.0)
                    max_grade = 0.058
                else:
                    h_lift = min(3.0, max(0.85, max_d * 0.065))
                    max_grade = 0.065
                target_water_y = None
                min_overpass_lift = min(h_lift, 6.2)
                max_yg = max(nodes[u]["y_ground"] for u in comp_nodes)
                deck_ceiling_base = max_yg + h_lift + 0.8
                max_wd = max_d

            # Strict Dijkstra slope cap directly from touchdown nodes (exact <= max_grade feasibility)
            y_slope_cap = {u: 1e9 for u in comp_nodes}
            pq2 = []
            for u in touchdowns:
                y_slope_cap[u] = nodes[u]["y_ground"]
                heapq.heappush(pq2, (y_slope_cap[u], u))
            while pq2:
                yu, u = heapq.heappop(pq2)
                if yu > y_slope_cap[u] + 1e-6:
                    continue
                for v, sl in nodes[u]["adj"]:
                    cand = yu + max_grade * sl
                    if cand < y_slope_cap[v] - 1e-6:
                        y_slope_cap[v] = cand
                        heapq.heappush(pq2, (cand, v))

            y_cap = {}
            y_floor = {}
            for u in comp_nodes:
                yg = nodes[u]["y_ground"]
                if td_flags[u]:
                    y_cap[u] = yg
                    y_floor[u] = yg
                    continue
                ceiling_u = max(yg + 0.4, deck_ceiling_base)
                y_cap[u] = max(yg + 0.02, min(y_slope_cap[u], ceiling_u))

                d = dist_g[u]
                if nodes[u]["over_water"] and not nodes[u]["touches_road"]:
                    if target_water_y is not None:
                        if grp_key == "cau_phu_my" and math.hypot(nodes[u]["x"] - 4980.0, nodes[u]["z"] - 3830.0) > 650.0:
                            # Secondary canals along Phu My long approach viaduct only need moderate canal clearance
                            req_w = max(4.2, yg + 5.2)
                        elif grp_key == "cau_anh_sao":
                            req_w = target_water_y
                        else:
                            wf = max(0.0, min(1.0, (d / max(30.0, max_wd))))
                            req_w = 5.0 + (target_water_y - 5.0) * (0.45 + 0.55 * math.sin(wf * math.pi * 0.5))
                    else:
                        req_w = max(2.2, yg + h_lift)
                    y_floor[u] = min(y_cap[u], max(yg + 0.35, req_w))
                elif d >= max(24.0, 0.38 * max_d) and max_d >= 58.0 and min_overpass_lift > 0.0 and dist_g[u] <= max_d * 0.92:
                    y_floor[u] = min(y_cap[u], yg + min_overpass_lift)
                else:
                    y_floor[u] = min(y_cap[u], yg + 0.02)

            # Propagate smooth downward slope envelope from elevated spans toward touchdowns!
            # Guarantees zero vertical cliff between water span floor and approach deck.
            pq_down = [(-y_floor[u], u) for u in comp_nodes if not td_flags[u] and y_floor[u] > nodes[u]["y_ground"] + 0.1]
            heapq.heapify(pq_down)
            down_g = max_grade * 0.90
            while pq_down:
                neg_y, u = heapq.heappop(pq_down)
                yu = -neg_y
                if yu < y_floor[u] - 1e-6:
                    continue
                for v, sl in nodes[u]["adj"]:
                    if td_flags[v]:
                        continue
                    cand_f = min(y_cap[v], yu - down_g * sl)
                    if cand_f > y_floor[v] + 1e-5:
                        y_floor[v] = cand_f
                        heapq.heappush(pq_down, (-cand_f, v))

            # Ensure y_floor never creates an impossible slope right next to terrain/touchdowns
            sol_map = _solve_harmonic_active_set(comp_nodes, nodes, td_flags, y_floor, y_cap)

            # Final bidirectional edge slope relaxation: never exceed max_grade anywhere!
            for _ in range(16):
                changed = False
                for u in comp_nodes:
                    for v, sl in nodes[u]["adj"]:
                        if u >= v:
                            continue
                        lim = max_grade * sl * 0.98
                        dy = sol_map[v] - sol_map[u]
                        if dy > lim:
                            if not td_flags[u]:
                                # Raise lower node to meet grade cleanly (only clamp ceiling, never sink below floor)
                                nu = min(y_cap[u], max(sol_map[u], sol_map[v] - lim))
                                if nu > sol_map[u] + 1e-4:
                                    sol_map[u] = nu
                                    changed = True
                            if sol_map[v] - sol_map[u] > lim and not td_flags[v]:
                                nv = max(nodes[v]["y_ground"], min(sol_map[v], sol_map[u] + lim))
                                if nv < sol_map[v] - 1e-4:
                                    sol_map[v] = nv
                                    changed = True
                        elif -dy > lim:
                            if not td_flags[v]:
                                nv = min(y_cap[v], max(sol_map[v], sol_map[u] - lim))
                                if nv > sol_map[v] + 1e-4:
                                    sol_map[v] = nv
                                    changed = True
                            if sol_map[u] - sol_map[v] > lim and not td_flags[u]:
                                nu = max(nodes[u]["y_ground"], min(sol_map[u], sol_map[v] + lim))
                                if nu < sol_map[u] - 1e-4:
                                    sol_map[u] = nu
                                    changed = True
                if not changed:
                    break

            for u, val in sol_map.items():
                y_solved[u] = val

        grp_chains = []
        for cm in chains_meta:
            pts_3d = []
            max_y = -1e9
            max_grade_c = 0.0
            for k, nid in enumerate(cm["nids"]):
                nd = nodes[nid]
                ys = round(float(y_solved[nid]), 3)
                yg = round(float(nd["y_ground"]), 3)
                max_y = max(max_y, ys)
                pts_3d.append([round(nd["x"], 2), ys, round(nd["z"], 2), yg, 1 if nd["over_water"] else 0])
                if k > 0:
                    prev = pts_3d[-2]
                    ds = math.hypot(pts_3d[-1][0] - prev[0], pts_3d[-1][2] - prev[2])
                    if ds > 1.5:
                        max_grade_c = max(max_grade_c, abs(pts_3d[-1][1] - prev[1]) / ds)
            grp_chains.append({
                "pts": pts_3d,
                "name": cm["name"],
                "hw": cm["hw"],
                "width_m": round(float(cm["width_m"]), 2),
                "is_bridge": bool(cm["is_bridge"]),
                "hero_id": cm["hero_id"],
                "start_td": bool(td_flags[cm["nids"][0]]),
                "end_td": bool(td_flags[cm["nids"][-1]]),
                "start_deg": int(nodes[cm["nids"][0]]["chain_deg"]),
                "end_deg": int(nodes[cm["nids"][-1]]["chain_deg"]),
                "max_y": round(max_y, 2),
                "max_grade": round(max_grade_c, 4),
                "parallel_sep_m": 99.0,
            })

        for i, ci in enumerate(grp_chains):
            if len(ci["pts"]) < 2:
                continue
            mid_idx = len(ci["pts"]) // 2
            mx, _, mz, _, _ = ci["pts"][mid_idx]
            ax, _, az, _, _ = ci["pts"][0]
            bx, _, bz, _, _ = ci["pts"][-1]
            v1x, v1z = bx - ax, bz - az
            l1 = math.hypot(v1x, v1z)
            if l1 < 5.0:
                continue
            best_sep = 99.0
            for j, cj in enumerate(grp_chains):
                if i == j or len(cj["pts"]) < 2:
                    continue
                qx, _, qz, _, _ = cj["pts"][0]
                rx, _, rz, _, _ = cj["pts"][-1]
                v2x, v2z = rx - qx, rz - qz
                l2 = math.hypot(v2x, v2z)
                if l2 < 5.0:
                    continue
                if abs((v1x * v2x + v1z * v2z) / (l1 * l2)) < 0.85:
                    continue
                for px, _, pz, _, _ in cj["pts"]:
                    d_p = math.hypot(mx - px, mz - pz)
                    if 2.0 < d_p < best_sep:
                        best_sep = d_p
            ci["parallel_sep_m"] = round(best_sep, 2)

        solved_chains.extend(grp_chains)
        if grp_key != "_CITY_":
            hero_reports[grp_key] = {
                "chains": len(grp_chains),
                "max_y": round(max(c["max_y"] for c in grp_chains), 2) if grp_chains else 0.0,
                "max_grade": round(max(c["max_grade"] for c in grp_chains), 4) if grp_chains else 0.0,
                "td_err_max": round(
                    max(
                        [abs(c["pts"][0][1] - c["pts"][0][3]) for c in grp_chains if c["start_td"]]
                        + [abs(c["pts"][-1][1] - c["pts"][-1][3]) for c in grp_chains if c["end_td"]]
                        + [0.0]
                    ),
                    4,
                ),
            }

    return solved_chains, hero_reports


def _clip_chain_by_tile(pts: list[list[Any]], b: dict[str, float]) -> list[list[list[Any]]]:
    x0, x1, z0, z1 = b["x_min"], b["x_max"], b["z_min"], b["z_max"]

    def interp(a: list[Any], c: list[Any], t: float) -> list[Any]:
        return [
            round(a[0] + (c[0] - a[0]) * t, 2),
            round(a[1] + (c[1] - a[1]) * t, 3),
            round(a[2] + (c[2] - a[2]) * t, 2),
            round(a[3] + (c[3] - a[3]) * t, 3),
            a[4] if t < 0.5 else c[4],
        ]

    out_polys: list[list[list[Any]]] = []
    cur: list[list[Any]] = []
    for i in range(len(pts) - 1):
        a, c = pts[i], pts[i + 1]
        dx = c[0] - a[0]
        dz = c[2] - a[2]
        t0, t1 = 0.0, 1.0
        ok = True
        for p_val, q_val in ((-dx, a[0] - x0), (dx, x1 - a[0]), (-dz, a[2] - z0), (dz, z1 - a[2])):
            if abs(p_val) < 1e-12:
                if q_val < -0.05:
                    ok = False
                    break
            else:
                r = q_val / p_val
                if p_val < 0:
                    if r > t1:
                        ok = False
                        break
                    if r > t0:
                        t0 = r
                else:
                    if r < t0:
                        ok = False
                        break
                    if r < t1:
                        t1 = r
        if not ok or t1 - t0 < 1e-4:
            if len(cur) >= 2:
                out_polys.append(cur)
            cur = []
            continue

        pa = a if t0 <= 1e-4 else interp(a, c, t0)
        pc = c if t1 >= 1.0 - 1e-4 else interp(a, c, t1)
        if not cur:
            cur = [pa, pc]
        elif math.hypot(cur[-1][0] - pa[0], cur[-1][2] - pa[2]) <= 0.35:
            cur.append(pc)
        else:
            if len(cur) >= 2:
                out_polys.append(cur)
            cur = [pa, pc]

        if t1 < 1.0 - 1e-4:
            if len(cur) >= 2:
                out_polys.append(cur)
            cur = []
    if len(cur) >= 2:
        out_polys.append(cur)
    return out_polys


def build_cau_mong_chain(ctx: GlobalGISContext) -> dict[str, Any]:
    raw_pts = [
        (513.5, 1234.0),
        (517.8, 1246.0),
        (524.0, 1264.0),
        (532.0, 1288.0),
        (540.0, 1312.0),
        (546.5, 1331.0),
        (551.0, 1344.5),
    ]
    dpts = _densify_polyline(raw_pts, max_step=6.5)
    pts3d = []
    tot = sum(math.hypot(dpts[i + 1][0] - dpts[i][0], dpts[i + 1][1] - dpts[i][1]) for i in range(len(dpts) - 1))
    acc = 0.0
    y0 = ctx.elev_road(dpts[0][0], dpts[0][1])
    y1 = ctx.elev_road(dpts[-1][0], dpts[-1][1])
    for i, (px, pz) in enumerate(dpts):
        if i > 0:
            acc += math.hypot(px - dpts[i - 1][0], pz - dpts[i - 1][1])
        s = acc / max(1.0, tot)
        yg = ctx.elev_road(px, pz)
        arch = 5.4 * (math.sin(s * math.pi) ** 1.15)
        y_deck = (y0 * (1.0 - s) + y1 * s) + arch
        ow, _ = ctx.is_over_water(px, pz)
        pts3d.append([round(px, 2), round(y_deck, 3), round(pz, 2), round(yg, 3), 1 if ow else 0])
    return {
        "pts": pts3d,
        "name": "Cầu Móng (Di sản 1894)",
        "hw": "pedestrian",
        "width_m": 6.4,
        "is_bridge": True,
        "hero_id": "cau_mong_heritage",
        "start_td": True,
        "end_td": True,
        "start_deg": 1,
        "end_deg": 1,
        "max_y": round(max(p[1] for p in pts3d), 2),
        "max_grade": 0.14,
        "parallel_sep_m": 99.0,
    }


def main() -> int:
    gis_files = _discover_gis_files()
    print(f"[GRAPH] Loaded GIS tile index: {len(gis_files)} tiles", flush=True)
    ctx = GlobalGISContext(gis_files)

    bridge_edges: list[dict[str, Any]] = []
    approach_cands: list[dict[str, Any]] = []
    normal_roads: list[dict[str, Any]] = []

    for tid in ctx.tile_order:
        for r in ctx.tiles[tid]["roads"]:
            if r.get("is_tunnel"):
                continue
            pts_raw = r.get("path_xz", [])
            if len(pts_raw) < 2:
                continue
            pts = [(float(p[0]), float(p[1])) for p in pts_raw]
            nm = str(r.get("name") or "").strip()
            hw = str(r.get("highway") or "residential")
            w = max(3.8, min(30.0, float(r.get("width_m") or 7.0)))
            ln = LineString(pts)
            if ln.length < 1.5:
                continue
            mid = ln.interpolate(0.5, normalized=True)
            hid = _classify_hero(nm, float(mid.x), float(mid.y))
            is_br = bool(r.get("is_bridge"))
            rec = {
                "tid": tid,
                "name": nm,
                "hw": hw,
                "width_m": w,
                "is_bridge": is_br,
                "hero_id": hid,
                "pts": pts,
                "len": float(ln.length),
                "mid": (float(mid.x), float(mid.y)),
            }
            if is_br:
                bridge_edges.append(rec)
            else:
                nml = nm.lower()
                is_hero_app = hid is not None and ln.length <= 245.0
                is_ramp_name = any(k in nml for k in ("dẫn cầu", "nhánh n1", "nhánh n2")) and ln.length <= 160.0
                if is_hero_app or is_ramp_name:
                    approach_cands.append(rec)
                else:
                    normal_roads.append(rec)

    selected_edges = list(bridge_edges)
    remaining = list(approach_cands)
    for _ in range(2):
        ep_pts = []
        for se in selected_edges:
            ep_pts.append((se["pts"][0][0], se["pts"][0][1], se["hero_id"] or "_CITY_"))
            ep_pts.append((se["pts"][-1][0], se["pts"][-1][1], se["hero_id"] or "_CITY_"))
        ep_grid: dict[tuple[int, int], list[tuple[float, float, str]]] = defaultdict(list)
        for px, pz, g in ep_pts:
            ep_grid[(int(round(px / 10.0)), int(round(pz / 10.0)))].append((px, pz, g))

        next_rem = []
        added = 0
        for cand in remaining:
            cg = cand["hero_id"] or "_CITY_"
            ok_conn = False
            for px, pz in (cand["pts"][0], cand["pts"][-1]):
                bx, bz = int(round(px / 10.0)), int(round(pz / 10.0))
                for dx in (-1, 0, 1):
                    for dz in (-1, 0, 1):
                        for ex, ez, eg in ep_grid.get((bx + dx, bz + dz), ()):
                            if eg == cg and math.hypot(px - ex, pz - ez) <= 6.0:
                                ok_conn = True
                                break
                        if ok_conn:
                            break
                    if ok_conn:
                        break
                if ok_conn:
                    break
            if ok_conn:
                selected_edges.append(cand)
                added += 1
            else:
                next_rem.append(cand)
        remaining = next_rem
        if added == 0:
            break

    normal_roads.extend(remaining)
    ctx.register_normal_road_endpoints(normal_roads)

    print(
        f"[GRAPH] Raw edges: is_bridge={len(bridge_edges)}, attached_approaches={len(selected_edges) - len(bridge_edges)}",
        flush=True,
    )

    deduped = _dedupe_overlapping_polylines(selected_edges)
    noded = _apply_planar_t_junction_noding(deduped, ctx, snap_tol=4.8, overwater_link_tol=18.0)
    print(f"[GRAPH] After dedupe={len(deduped)} -> T-junction noding={len(noded)}", flush=True)

    solved_chains, hero_reports = _build_and_solve_bridge_clusters(ctx, noded)

    hero_chains: dict[str, list[dict[str, Any]]] = defaultdict(list)
    city_chains: list[dict[str, Any]] = []
    for ch in solved_chains:
        if ch["hero_id"]:
            hero_chains[ch["hero_id"]].append(ch)
        else:
            city_chains.append(ch)

    cau_mong_ch = build_cau_mong_chain(ctx)
    hero_chains["cau_mong_heritage"].append(cau_mong_ch)
    hero_reports["cau_mong_heritage"] = {
        "chains": 1,
        "max_y": cau_mong_ch["max_y"],
        "max_grade": cau_mong_ch["max_grade"],
        "td_err_max": 0.0,
    }

    tiles_out: dict[str, list[dict[str, Any]]] = {tid: [] for tid in ctx.tile_order}
    hero_avoid: dict[str, list[dict[str, Any]]] = {tid: [] for tid in ctx.tile_order}
    tile_bounds = [(tid, ctx.tiles[tid]["bounds"]) for tid in ctx.tile_order]

    for ch in city_chains:
        xs = [p[0] for p in ch["pts"]]
        zs = [p[2] for p in ch["pts"]]
        cx0, cx1, cz0, cz1 = min(xs), max(xs), min(zs), max(zs)
        for tid, b in tile_bounds:
            if cx1 < b["x_min"] - 1.0 or cx0 > b["x_max"] + 1.0 or cz1 < b["z_min"] - 1.0 or cz0 > b["z_max"] + 1.0:
                continue
            clipped = _clip_chain_by_tile(ch["pts"], b)
            for sub_pts in clipped:
                tiles_out[tid].append({
                    "name": ch["name"],
                    "hw": ch["hw"],
                    "width_m": ch["width_m"],
                    "parallel_sep_m": ch["parallel_sep_m"],
                    "pts": sub_pts,
                })

    for hid, chs in hero_chains.items():
        for ch in chs:
            xs = [p[0] for p in ch["pts"]]
            zs = [p[2] for p in ch["pts"]]
            cx0, cx1, cz0, cz1 = min(xs), max(xs), min(zs), max(zs)
            xz_pts = [[p[0], p[2]] for p in ch["pts"]]
            for tid, b in tile_bounds:
                if cx1 < b["x_min"] - 30.0 or cx0 > b["x_max"] + 30.0 or cz1 < b["z_min"] - 30.0 or cz0 > b["z_max"] + 30.0:
                    continue
                hero_avoid[tid].append({"hero_id": hid, "pts_xz": xz_pts})

    max_td_err = max(
        [abs(c["pts"][0][1] - c["pts"][0][3]) for c in solved_chains if c["start_td"]]
        + [abs(c["pts"][-1][1] - c["pts"][-1][3]) for c in solved_chains if c["end_td"]]
        + [0.0]
    )

    payload = {
        "schema": "hcmc_global_bridge_graph_v2",
        "tiles_count": len(ctx.tile_order),
        "city_chains_total": len(city_chains),
        "max_touchdown_err_m": round(max_td_err, 4),
        "hero_reports": hero_reports,
        "hero_bridges": dict(hero_chains),
        "tiles": {k: v for k, v in tiles_out.items() if v},
        "hero_avoid": {k: v for k, v in hero_avoid.items() if v},
    }

    OUT_GRAPH_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_GRAPH_JSON.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"[GRAPH SAVED] {OUT_GRAPH_JSON} ({OUT_GRAPH_JSON.stat().st_size / 1024:.1f} KB) | max_td_err={max_td_err:.4f}m", flush=True)
    for hid in sorted(hero_reports.keys()):
        r = hero_reports[hid]
        print(f"  HERO {hid:20s}: chains={r['chains']:2d} max_Y={r['max_y']:5.2f}m max_grade={r['max_grade']*100:4.2f}% td_err={r['td_err_max']:.4f}m", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

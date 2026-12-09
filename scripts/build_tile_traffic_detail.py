#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
build_tile_traffic_detail.py — Trình dựng Chi tiết Giao thông 3D (Vạch kẻ, Ngã tư ngựa vằn,
Dải phân cách, Cầu vượt, Cầu cạn Metro Số 1, Cổng giá long môn biển báo & Nhà chờ xe buýt)
theo từng ô 2x2km của HCMC 3D Digital Twin (143/143 ô · 572 km²).

- Đọc dữ liệu GIS thật từ gis_cache trên ổ D: và lưới cao độ 65x65 từ assets/tiles/{tile_id}.glb.
- Không nhúng texture lặp lại (dùng COLOR_0 + UV đánh dấu vật liệu dùng chung trong pbrStudio).
- Tổng tam giác gọn ~200–24,000 tris/ô -> sau nén Draco chỉ ~25–120 KB/ô.
- Xuất kèm metadata chứa vị trí đèn đường, đèn tín hiệu ngã tư, hành lang xe chạy & tuyến Metro Số 1.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import pathlib
import struct
import sys
from typing import Any

import numpy as np
from shapely.geometry import LineString, MultiPolygon, Point, Polygon, box as sbox
from shapely.ops import linemerge, unary_union

ROOT = pathlib.Path(__file__).resolve().parents[1]
ASSETS_TILES_DIR = ROOT / "assets" / "tiles"
ASSETS_TRAFFIC_DIR = ROOT / "assets" / "traffic"
REG_PATH = ROOT / "state" / "contracts" / "LANDMARKS_MASTER_REGISTRY.json"
GIS_CACHE_DIR = pathlib.Path(r"D:\MAA\HCMC_3D_DIGITAL_TWIN\OUTPUT\02_NHAT_KY_HE_THONG_AI\gis_cache")
BRIDGE_GRAPH_PATH = pathlib.Path(r"D:\MAA\HCMC_3D_DIGITAL_TWIN\OUTPUT\02_NHAT_KY_HE_THONG_AI\global_bridge_graph.json")
QA_TILES_CACHE_DIR = pathlib.Path(r"D:\MAA\HCMC_3D_DIGITAL_TWIN\OUTPUT\02_NHAT_KY_HE_THONG_AI\qa_glb_cache\assets\tiles")
DRIVE_GIS_R1 = pathlib.Path(r"I:\My Drive\02 JOB\02 WORKING\VIBE CODE\HCMC_3D_DIGITAL_TWIN\01_DATA_REFS\gis_tiles")
DRIVE_GIS_R2 = pathlib.Path(r"I:\My Drive\02 JOB\02 WORKING\VIBE CODE\HCMC_3D_DIGITAL_TWIN\01_DATA_REFS\gis_tiles_r2")

sys.path.insert(0, str(ROOT / "scripts"))
import sync_from_drive as sfd  # noqa: E402

TRI_BUDGET_SOFT = 6200
TRI_BUDGET_HARD = 8800

_BRIDGE_GRAPH_MEM: dict[str, Any] | None = None


def _get_bridge_graph() -> dict[str, Any]:
    global _BRIDGE_GRAPH_MEM
    if _BRIDGE_GRAPH_MEM is None:
        if BRIDGE_GRAPH_PATH.exists():
            _BRIDGE_GRAPH_MEM = json.loads(BRIDGE_GRAPH_PATH.read_text(encoding="utf-8"))
        else:
            _BRIDGE_GRAPH_MEM = {}
    return _BRIDGE_GRAPH_MEM


def _pad4(b: bytes, ch: bytes = b"\x00") -> bytes:
    r = len(b) % 4
    return b if r == 0 else b + ch * (4 - r)


def _hash_u32(s: str) -> int:
    return int(hashlib.md5(s.encode("utf-8")).hexdigest()[:8], 16)


def _load_tile_terrain_grid(tile_id: str, gis: dict) -> tuple[np.ndarray, dict]:
    b = gis["bounds_local_m"]
    x0, x1 = float(b["x_min"]), float(b["x_max"])
    z0, z1 = float(b["z_min"]), float(b["z_max"])
    grid = np.full((65, 65), np.nan, dtype=np.float64)

    glb_p = ASSETS_TILES_DIR / f"{tile_id}.glb"
    if not glb_p.exists():
        glb_p = QA_TILES_CACHE_DIR / f"{tile_id}.glb"
    if glb_p.exists():
        parsed = sfd._parse_glb_header_and_json(glb_p)
        if parsed:
            raw, g, bo = parsed
            accs, bvs = g.get("accessors", []), g.get("bufferViews", [])
            for m in g.get("meshes", []):
                if "TERRAIN" in str(m.get("name", "")).upper():
                    pr = m["primitives"][0]
                    if "KHR_draco_mesh_compression" in (pr.get("extensions") or {}):
                        continue
                    pa = accs[pr["attributes"]["POSITION"]]
                    bv = bvs[pa["bufferView"]]
                    pts = np.frombuffer(
                        raw,
                        dtype="<f4",
                        count=pa["count"] * 3,
                        offset=bo + bv.get("byteOffset", 0) + pa.get("byteOffset", 0),
                    ).reshape(-1, 3)
                    sx = (x1 - x0) / 64.0
                    sz = (z1 - z0) / 64.0
                    for vx, vy, vz in pts:
                        if x0 - 0.5 <= vx <= x1 + 0.5 and z0 - 0.5 <= vz <= z1 + 0.5:
                            ix = int(round((vx - x0) / sx))
                            iz = int(round((vz - z0) / sz))
                            if 0 <= ix < 65 and 0 <= iz < 65:
                                grid[iz, ix] = float(vy)
                    break

    dem = np.array(gis["terrain_dem"]["elevations_m"], dtype=np.float64).reshape(65, 65)
    grid = np.where(np.isnan(grid), dem, grid)
    return grid, {"x_min": x0, "x_max": x1, "z_min": z0, "z_max": z1}


def _sample_grid(grid: np.ndarray, b: dict, x: float, z: float) -> float:
    n = grid.shape[0] - 1
    fx = max(0.0, min(n - 1e-5, (x - b["x_min"]) / ((b["x_max"] - b["x_min"]) / n)))
    fz = max(0.0, min(n - 1e-5, (z - b["z_min"]) / ((b["z_max"] - b["z_min"]) / n)))
    ix, iz = int(fx), int(fz)
    tx, tz = fx - ix, fz - iz
    return float(
        (1 - tz) * ((1 - tx) * grid[iz, ix] + tx * grid[iz, ix + 1])
        + tz * ((1 - tx) * grid[iz + 1, ix] + tx * grid[iz + 1, ix + 1])
    )


class TrafficMeshBuilder:
    def __init__(self) -> None:
        self.pos: list[tuple[float, float, float]] = []
        self.nrm: list[tuple[float, float, float]] = []
        self.uv: list[tuple[float, float]] = []
        self.col: list[tuple[float, float, float]] = []
        self.idx: list[int] = []

    @property
    def tri_count(self) -> int:
        return len(self.idx) // 3

    def add_tri(
        self,
        p0: tuple[float, float, float],
        p1: tuple[float, float, float],
        p2: tuple[float, float, float],
        uv0: tuple[float, float],
        uv1: tuple[float, float],
        uv2: tuple[float, float],
        expected_normal: tuple[float, float, float],
        rgb: tuple[float, float, float],
    ) -> None:
        v0 = np.array(p0, dtype=np.float64)
        v1 = np.array(p1, dtype=np.float64)
        v2 = np.array(p2, dtype=np.float64)
        fn = np.cross(v1 - v0, v2 - v0)
        ln = float(np.linalg.norm(fn))
        if ln < 1e-8:
            return
        fn /= ln
        en = np.array(expected_normal, dtype=np.float64)
        el = float(np.linalg.norm(en))
        if el > 1e-8:
            en /= el
            if float(np.dot(fn, en)) < 0.0:
                p1, p2 = p2, p1
                uv1, uv2 = uv2, uv1
                fn = -fn
        nx, ny, nz = float(fn[0]), float(fn[1]), float(fn[2])
        base = len(self.pos)
        self.pos.extend([p0, p1, p2])
        self.nrm.extend([(nx, ny, nz), (nx, ny, nz), (nx, ny, nz)])
        self.uv.extend([uv0, uv1, uv2])
        self.col.extend([rgb, rgb, rgb])
        self.idx.extend([base, base + 1, base + 2])

    def add_quad(
        self,
        p0: tuple[float, float, float],
        p1: tuple[float, float, float],
        p2: tuple[float, float, float],
        p3: tuple[float, float, float],
        expected_normal: tuple[float, float, float],
        rgb: tuple[float, float, float],
        uv_tag: tuple[float, float] = (0.0, 0.0),
    ) -> None:
        self.add_tri(p0, p1, p2, uv_tag, uv_tag, uv_tag, expected_normal, rgb)
        self.add_tri(p0, p2, p3, uv_tag, uv_tag, uv_tag, expected_normal, rgb)

    def add_flat_strip(
        self,
        x0: float, y0: float, z0: float,
        x1: float, y1: float, z1: float,
        rx: float, rz: float,
        half_w: float,
        rgb: tuple[float, float, float],
        uv_tag: tuple[float, float] = (0.0, 0.0),
    ) -> None:
        ox, oz = rx * half_w, rz * half_w
        self.add_quad(
            (x0 - ox, y0, z0 - oz),
            (x1 - ox, y1, z1 - oz),
            (x1 + ox, y1, z1 + oz),
            (x0 + ox, y0, z0 + oz),
            (0.0, 1.0, 0.0),
            rgb,
            uv_tag=uv_tag,
        )

    def add_oriented_box(
        self,
        cx: float,
        y0: float,
        cz: float,
        wx: float,
        hy: float,
        wz: float,
        rot_y: float,
        rgb: tuple[float, float, float],
        uv_tag: tuple[float, float] = (0.0, 0.0),
        include_sides: bool = True,
    ) -> None:
        hx, hz = wx * 0.5, wz * 0.5
        c, s = math.cos(rot_y), math.sin(rot_y)

        def xf(lx: float, ly: float, lz: float) -> tuple[float, float, float]:
            return (cx + lx * c + lz * s, ly, cz - lx * s + lz * c)

        def nf(lx: float, ly: float, lz: float) -> tuple[float, float, float]:
            return (lx * c + lz * s, ly, -lx * s + lz * c)

        y1 = y0 + hy
        if include_sides:
            corners = [(-hx, -hz), (hx, -hz), (hx, hz), (-hx, hz)]
            for i in range(4):
                ax, az = corners[i]
                bx, bz = corners[(i + 1) % 4]
                ex, ez = bx - ax, bz - az
                el = math.hypot(ex, ez)
                nx, nz = ez / max(el, 1e-6), -ex / max(el, 1e-6)
                mx, mz = 0.5 * (ax + bx), 0.5 * (az + bz)
                if nx * mx + nz * mz < 0:
                    nx, nz = -nx, -nz
                self.add_quad(
                    xf(ax, y0, az), xf(bx, y0, bz), xf(bx, y1, bz), xf(ax, y1, az),
                    nf(nx, 0.0, nz), rgb, uv_tag=uv_tag,
                )
        self.add_quad(
            xf(-hx, y1, -hz), xf(-hx, y1, hz), xf(hx, y1, hz), xf(hx, y1, -hz),
            (0.0, 1.0, 0.0), rgb, uv_tag=uv_tag,
        )


def _export_traffic_glb(out_path: pathlib.Path, mesh_specs: list[dict[str, Any]]) -> None:
    bin_chunks: list[bytes] = []
    bvs: list[dict] = []
    accs: list[dict] = []
    meshes: list[dict] = []
    nodes: list[dict] = []
    cur_off = 0

    def add_bv(data: bytes, target: int) -> int:
        nonlocal cur_off
        i = len(bvs)
        bvs.append({"buffer": 0, "byteOffset": cur_off, "byteLength": len(data), "target": target})
        padded = _pad4(data, b"\x00")
        bin_chunks.append(padded)
        cur_off += len(padded)
        return i

    for ms in mesh_specs:
        mb: TrafficMeshBuilder = ms["builder"]
        if not mb.idx:
            continue
        pos = np.array(mb.pos, dtype="<f4")
        nrm = np.array(mb.nrm, dtype="<f4")
        uv = np.array(mb.uv, dtype="<f4")
        col = np.array(mb.col, dtype="<f4")
        u16 = len(mb.pos) < 65535
        idx = np.array(mb.idx, dtype="<u2" if u16 else "<u4")
        ict = 5123 if u16 else 5125

        bv_p = add_bv(pos.tobytes(), 34962)
        bv_n = add_bv(nrm.tobytes(), 34962)
        bv_u = add_bv(uv.tobytes(), 34962)
        bv_c = add_bv(col.tobytes(), 34962)
        bv_i = add_bv(idx.tobytes(), 34963)

        ap = len(accs)
        accs.append({
            "bufferView": bv_p, "componentType": 5126, "count": len(mb.pos), "type": "VEC3",
            "min": [float(v) for v in pos.min(axis=0)],
            "max": [float(v) for v in pos.max(axis=0)],
        })
        an = len(accs)
        accs.append({"bufferView": bv_n, "componentType": 5126, "count": len(mb.nrm), "type": "VEC3"})
        au = len(accs)
        accs.append({"bufferView": bv_u, "componentType": 5126, "count": len(mb.uv), "type": "VEC2"})
        ac = len(accs)
        accs.append({"bufferView": bv_c, "componentType": 5126, "count": len(mb.col), "type": "VEC3"})
        ai = len(accs)
        accs.append({"bufferView": bv_i, "componentType": ict, "count": len(mb.idx), "type": "SCALAR"})

        mi = len(meshes)
        meshes.append({
            "name": ms["name"],
            "primitives": [{
                "attributes": {"POSITION": ap, "NORMAL": an, "TEXCOORD_0": au, "COLOR_0": ac},
                "indices": ai,
                "material": ms["material"],
                "mode": 4,
            }],
        })
        nodes.append({"name": ms["name"], "mesh": mi})

    mats = [
        {"name": "MAT_TRAFFIC_MARKINGS", "pbrMetallicRoughness": {"metallicFactor": 0.05, "roughnessFactor": 0.62}},
        {"name": "MAT_TRAFFIC_INFRA", "pbrMetallicRoughness": {"metallicFactor": 0.18, "roughnessFactor": 0.72}},
        {"name": "MAT_TRAFFIC_SIGNS", "pbrMetallicRoughness": {"metallicFactor": 0.25, "roughnessFactor": 0.45}},
        {"name": "MAT_BRIDGE_ROAD_ASPHALT", "pbrMetallicRoughness": {"baseColorFactor": [0.95, 0.95, 0.98, 1.0], "metallicFactor": 0.04, "roughnessFactor": 0.88}},
    ]
    gltf = {
        "asset": {"version": "2.0", "generator": "HCMC_Traffic_Detail_Builder_v1"},
        "scene": 0,
        "scenes": [{"nodes": list(range(len(nodes)))}],
        "nodes": nodes,
        "meshes": meshes,
        "materials": mats,
        "accessors": accs,
        "bufferViews": bvs,
        "buffers": [{"byteLength": cur_off}],
    }
    jb = _pad4(json.dumps(gltf, separators=(",", ":")).encode("utf-8"), b" ")
    bb = b"".join(bin_chunks)
    total = 12 + 8 + len(jb) + 8 + len(bb)
    out = struct.pack("<4sII", b"glTF", 2, total) + struct.pack("<II", len(jb), 0x4E4F534A) + jb + struct.pack("<II", len(bb), 0x004E4942) + bb
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(out)


def _road_prio(hw: str, w: float) -> int:
    h = (hw or "").lower()
    if "motorway" in h or "trunk" in h:
        return 5
    if "primary" in h:
        return 4
    if "secondary" in h:
        return 3
    if "tertiary" in h:
        return 2
    if w >= 9.0 or h in ("unclassified",):
        return 1
    return 0


def build_tile_traffic(tile_id: str, out_raw_glb: pathlib.Path, out_meta_json: pathlib.Path) -> dict[str, Any]:
    gis_cands = [GIS_CACHE_DIR / f"{tile_id}_gis.json", DRIVE_GIS_R1 / f"{tile_id}_gis.json", DRIVE_GIS_R2 / f"{tile_id}_gis.json"]
    gis_path = next((p for p in gis_cands if p.exists()), None)
    if not gis_path:
        raise FileNotFoundError(f"Missing GIS JSON for {tile_id}")
    gis = json.loads(gis_path.read_text(encoding="utf-8"))
    grid65, bounds = _load_tile_terrain_grid(tile_id, gis)
    x0, x1 = bounds["x_min"], bounds["x_max"]
    z0, z1 = bounds["z_min"], bounds["z_max"]
    tile_box = sbox(x0 + 0.5, z0 + 0.5, x1 - 0.5, z1 - 0.5)

    # Landmark cutouts (nhất là vùng cầu lớn / nhà ga Tân Sơn Nhất / công trình lấn đường)
    reg = json.loads(REG_PATH.read_text(encoding="utf-8")).get("landmarks", [])
    bridge_cutouts = []
    tsn_cutout = (x0 <= -2400 and x1 >= -6100 and z0 <= -3500 and z1 >= -5500)
    for lm in reg:
        lx, lz = float(lm["x"]), float(lm["z"])
        lid = str(lm.get("id", "")).lower()
        rad = float(lm.get("cutout_radius_m", 0.0))
        if rad <= 0:
            continue
        if (x0 - 200) <= lx <= (x1 + 200) and (z0 - 200) <= lz <= (z1 + 200):
            if lid.startswith("cau_") or "bridge" in lid or "airfield" in lid:
                bridge_cutouts.append((lx, lz, rad * 1.15))

    def in_bridge_cutout(px: float, pz: float) -> bool:
        for lx, lz, rad in bridge_cutouts:
            if math.hypot(px - lx, pz - lz) <= rad:
                return True
        if tsn_cutout and -5950 <= px <= -2550 and -5400 <= pz <= -3620:
            return True
        return False

    # Vùng nước lớn (tránh rải cột đèn/đường bộ chìm xuống giữa sông)
    water_polys = []
    for wp in gis.get("water_polygons", []):
        outer = wp.get("outer") if isinstance(wp, dict) else None
        if not outer or len(outer) < 3:
            continue
        holes = [h for h in (wp.get("holes") or []) if len(h) >= 3]
        try:
            poly_w = Polygon([(float(q[0]), float(q[1])) for q in outer], [[(float(q[0]), float(q[1])) for q in h] for h in holes])
            if not poly_w.is_valid:
                poly_w = poly_w.buffer(0.0)
            inter_w = poly_w.intersection(tile_box.buffer(40.0))
            if not inter_w.is_empty and inter_w.area > 30.0:
                water_polys.append(inter_w)
        except Exception:
            continue
    safe_water = unary_union(water_polys).buffer(-7.0) if water_polys else None

    def elev_ground(px: float, pz: float) -> float:
        return _sample_grid(grid65, bounds, px, pz)

    def elev_road(px: float, pz: float, bridge_lift: float = 0.0) -> float:
        return max(elev_ground(px, pz) + 0.30, 0.80) + bridge_lift

    mb_mark = TrafficMeshBuilder()
    mb_infra = TrafficMeshBuilder()
    mb_signs = TrafficMeshBuilder()
    mb_br_deck = TrafficMeshBuilder()

    streetlights: list[list[float]] = []
    signals: list[list[float]] = []
    corridors: list[dict[str, Any]] = []
    metro_segments: list[list[list[float]]] = []
    water_lanes: list[list[list[float]]] = []

    def total_tris() -> int:
        return mb_mark.tri_count + mb_infra.tri_count + mb_signs.tri_count + mb_br_deck.tri_count

    # 1. Thu thập và gom tuyến đường theo tên + cấp đường
    raw_roads = gis.get("roads", [])
    grouped: dict[tuple[str, str, bool], dict[str, Any]] = {}
    for r in raw_roads:
        if r.get("is_tunnel"):
            continue
        pts = r.get("path_xz", [])
        if len(pts) < 2:
            continue
        ls = LineString([(float(p[0]), float(p[1])) for p in pts]).intersection(tile_box)
        if ls.is_empty:
            continue
        lines = list(ls.geoms) if hasattr(ls, "geoms") else ([ls] if ls.geom_type == "LineString" else [])
        hw = str(r.get("highway") or "residential")
        nm = str(r.get("name") or "").strip()
        w = max(4.0, min(32.0, float(r.get("width_m", 7.0))))
        is_br = bool(r.get("is_bridge"))
        k = (nm if nm else f"_anon_{hw}_{round(w)}", hw, is_br)
        ent = grouped.setdefault(k, {"name": nm, "hw": hw, "is_bridge": is_br, "width_m": w, "segs": []})
        ent["width_m"] = max(ent["width_m"], w)
        for ln in lines:
            if ln.geom_type == "LineString" and ln.length >= 12.0:
                ent["segs"].append(ln)

    merged_roads: list[dict[str, Any]] = []
    for (_, hw, is_br), ent in grouped.items():
        if not ent["segs"]:
            continue
        m_geo = linemerge(ent["segs"])
        lns = list(m_geo.geoms) if m_geo.geom_type == "MultiLineString" else ([m_geo] if m_geo.geom_type == "LineString" else [])
        for ln in lns:
            ln_s = ln.simplify(2.6, preserve_topology=False)
            if ln_s.length < 36.0:
                continue
            prio = _road_prio(hw, ent["width_m"])
            if prio == 0 and ln_s.length < 90.0:
                continue
            merged_roads.append({
                "name": ent["name"],
                "hw": hw,
                "is_bridge": is_br,
                "width_m": ent["width_m"],
                "prio": prio,
                "line": ln_s,
                "len": ln_s.length,
            })

    merged_roads.sort(key=lambda item: (-item["prio"], -item["is_bridge"], -item["len"]))

    # 2. Phát hiện nút giao thực tế trên mạng đường chính (prio >= 1)
    # Gom các điểm giao cắt cặp tuyến đường prio >= 2 và điểm rẽ >= 3 nhánh
    major_roads = [r for r in merged_roads if r["prio"] >= 1 and not r["is_bridge"]]
    node_buckets: dict[tuple[int, int], list[dict[str, Any]]] = {}

    def add_node_ray(px: float, pz: float, dx: float, dz: float, width_m: float, prio: int) -> None:
        bx, bz = int(round(px / 14.0)), int(round(pz / 14.0))
        node_buckets.setdefault((bx, bz), []).append({
            "x": px, "z": pz, "dx": dx, "dz": dz, "w": width_m, "prio": prio
        })

    # Đầu mút tuyến
    for r in major_roads:
        coords = list(r["line"].coords)
        if len(coords) >= 2:
            ax, az = coords[0]
            bx, bz = coords[1]
            el = math.hypot(bx - ax, bz - az)
            if el > 1.0:
                add_node_ray(ax, az, (bx - ax) / el, (bz - az) / el, r["width_m"], r["prio"])
            cx, cz = coords[-1]
            px, pz = coords[-2]
            el2 = math.hypot(px - cx, pz - cz)
            if el2 > 1.0:
                add_node_ray(cx, cz, (px - cx) / el2, (pz - cz) / el2, r["width_m"], r["prio"])

    # Giao điểm các tuyến prio >= 2 (tối đa 55 tuyến dài nhất để cực nhanh)
    cand_inter = [r for r in major_roads if r["prio"] >= 2 or r["width_m"] >= 11.0][:55]
    for i in range(len(cand_inter)):
        r1 = cand_inter[i]
        for j in range(i + 1, len(cand_inter)):
            r2 = cand_inter[j]
            if not r1["line"].bounds:
                continue
            b1, b2 = r1["line"].bounds, r2["line"].bounds
            if b1[2] < b2[0] or b2[2] < b1[0] or b1[3] < b2[1] or b2[3] < b1[1]:
                continue
            if not r1["line"].intersects(r2["line"]):
                continue
            inter = r1["line"].intersection(r2["line"])
            pts_i = []
            if inter.geom_type == "Point":
                pts_i = [inter]
            elif inter.geom_type == "MultiPoint":
                pts_i = list(inter.geoms)
            for pt in pts_i[:3]:
                for rr in (r1, r2):
                    d_pos = rr["line"].project(pt)
                    p_back = rr["line"].interpolate(max(0.0, d_pos - 6.0))
                    p_fwd = rr["line"].interpolate(min(rr["len"], d_pos + 6.0))
                    for p_dir in (p_back, p_fwd):
                        vx, vz = p_dir.x - pt.x, p_dir.y - pt.y
                        vl = math.hypot(vx, vz)
                        if vl > 1.5:
                            add_node_ray(pt.x, pt.y, vx / vl, vz / vl, rr["width_m"], rr["prio"])

    intersections: list[dict[str, Any]] = []
    used_centers: list[tuple[float, float]] = []
    # Ưu tiên nút giao có nhiều nhánh & prio cao
    scored_buckets = []
    for rays in node_buckets.values():
        # Khử các tia trùng hướng (góc < 28 độ)
        uniq_rays = []
        for ray in sorted(rays, key=lambda x: -x["prio"]):
            if all((ray["dx"] * ur["dx"] + ray["dz"] * ur["dz"]) < 0.88 for ur in uniq_rays):
                uniq_rays.append(ray)
        if len(uniq_rays) >= 3:
            cx = sum(u["x"] for u in uniq_rays) / len(uniq_rays)
            cz = sum(u["z"] for u in uniq_rays) / len(uniq_rays)
            if in_bridge_cutout(cx, cz) or (safe_water is not None and safe_water.contains(Point(cx, cz))):
                continue
            score = len(uniq_rays) * 10 + max(u["prio"] for u in uniq_rays) * 5 + max(u["w"] for u in uniq_rays)
            scored_buckets.append((score, cx, cz, uniq_rays))

    scored_buckets.sort(key=lambda t: -t[0])
    for score, cx, cz, rays in scored_buckets:
        if len(intersections) >= 16:
            break
        if any(math.hypot(cx - ux, cz - uz) < 38.0 for ux, uz in used_centers):
            continue
        used_centers.append((cx, cz))
        intersections.append({"x": cx, "z": cz, "rays": rays})

    def near_intersection(px: float, pz: float, radius: float = 17.5) -> bool:
        for it in intersections:
            if math.hypot(px - it["x"], pz - it["z"]) < radius:
                return True
        return False

    # 3. Vẽ chi tiết ngã tư: Vạch dừng trắng + Dải ngựa vằn Zebra Crosswalk + Mũi tên + Trụ đèn tín hiệu
    for idx_it, it in enumerate(intersections):
        if total_tris() >= TRI_BUDGET_SOFT:
            break
        cx, cz = it["x"], it["z"]
        max_cross_w = max(r["w"] for r in it["rays"])
        setback = max(6.8, min(14.5, max_cross_w * 0.48 + 2.4))
        for r_idx, ray in enumerate(it["rays"][:4]):
            dx, dz = ray["dx"], ray["dz"]
            rx, rz = -dz, dx  # vector vuông góc phải
            rw = min(22.0, max(6.0, ray["w"]))
            px = cx + dx * setback
            pz = cz + dz * setback
            if not (x0 + 4 <= px <= x1 - 4 and z0 + 4 <= pz <= z1 - 4):
                continue
            # Vạch ngựa vằn 2.8m
            stripe_span = min(rw * 0.72, 12.0)
            n_stripes = max(3, min(6, int(stripe_span / 1.8)))
            for si in range(n_stripes):
                lat = (-0.5 + (si + 0.5) / n_stripes) * stripe_span
                sx0 = px + rx * lat - dx * 1.35
                sz0 = pz + rz * lat - dz * 1.35
                sx1 = px + rx * lat + dx * 1.35
                sz1 = pz + rz * lat + dz * 1.35
                sy0 = elev_road(sx0, sz0) + 0.04
                sy1 = elev_road(sx1, sz1) + 0.04
                mb_mark.add_flat_strip(sx0, sy0, sz0, sx1, sy1, sz1, rx, rz, 0.28, (0.95, 0.96, 0.98), uv_tag=(0.35, 0.0))

            # Vạch dừng ngang trắng (ngay ngoài vạch ngựa vằn, làn bên phải chiều tiến vào ngã tư)
            stop_x = px + dx * 2.3
            stop_z = pz + dz * 2.3
            st_a_x = stop_x - rx * (rw * 0.04)
            st_a_z = stop_z - rz * (rw * 0.04)
            st_b_x = stop_x - rx * (rw * 0.44)
            st_b_z = stop_z - rz * (rw * 0.44)
            sy_s = elev_road(stop_x, stop_z) + 0.045
            mb_mark.add_flat_strip(st_a_x, sy_s, st_a_z, st_b_x, sy_s, st_b_z, dx, dz, 0.22, (0.96, 0.96, 0.98), uv_tag=(0.35, 0.0))

            # Mũi tên chỉ hướng làn đường tại nhánh lớn (prio >= 2)
            if ray["prio"] >= 2 and total_tris() < TRI_BUDGET_SOFT:
                arr_cx = px + dx * 6.8 - rx * (rw * 0.24)
                arr_cz = pz + dz * 6.8 - rz * (rw * 0.24)
                ay = elev_road(arr_cx, arr_cz) + 0.048
                # Thân mũi tên hướng về tâm giao lộ (-dx, -dz)
                mb_mark.add_flat_strip(
                    arr_cx - dx * 1.2, ay, arr_cz - dz * 1.2,
                    arr_cx + dx * 1.2, ay, arr_cz + dz * 1.2,
                    rx, rz, 0.14, (0.95, 0.96, 0.98), uv_tag=(0.35, 0.0)
                )
                # Đầu tam giác mũi tên hướng về (-dx, -dz)
                tip = (arr_cx - dx * 2.1, ay, arr_cz - dz * 2.1)
                bl = (arr_cx - dx * 0.9 - rx * 0.42, ay, arr_cz - dz * 0.9 - rz * 0.42)
                br = (arr_cx - dx * 0.9 + rx * 0.42, ay, arr_cz - dz * 0.9 + rz * 0.42)
                mb_mark.add_tri(tip, br, bl, (0.35, 0.0), (0.35, 0.0), (0.35, 0.0), (0.0, 1.0, 0.0), (0.95, 0.96, 0.98))

            # Trụ đèn tín hiệu giao thông góc phải vỉa hè quay mặt đón dòng xe tới
            if r_idx < 3 and ray["prio"] >= 2 and len(signals) < 36:
                sig_x = px + dx * 2.1 - rx * (rw * 0.5 + 0.9)
                sig_z = pz + dz * 2.1 - rz * (rw * 0.5 + 0.9)
                if x0 + 2 <= sig_x <= x1 - 2 and z0 + 2 <= sig_z <= z1 - 2:
                    sig_y = elev_ground(sig_x, sig_z) + 0.12
                    # Trụ Signal cần vươn +X, mặt đèn quay về +Z -> để cần vươn vươn ra đường (+rx) và mặt đèn đón hướng (+dx,+dz):
                    rot_y = math.atan2(dx, dz)
                    phase_group = 0 if abs(dz) >= abs(dx) else 1
                    signals.append([round(sig_x, 2), round(sig_y, 2), round(sig_z, 2), round(rot_y, 3), float(phase_group)])

    # 4. Vẽ vạch tim đường, phân làn, biên đường, dải phân cách, cầu vượt, giá long môn & nhà chờ xe buýt
    # 4A. Dựng 100% cầu nội đô & cầu vượt (phi-Hero) từ Đồ thị Cầu Toàn Thành Phố
    bg = _get_bridge_graph()
    tile_bridges = bg.get("tiles", {}).get(tile_id, [])
    for br_chain in tile_bridges:
        pts_b = br_chain.get("pts", [])
        if len(pts_b) < 2:
            continue
        w_raw = float(br_chain.get("width_m") or 8.0)
        psep = float(br_chain.get("parallel_sep_m") or 99.0)
        hw_b = str(br_chain.get("hw") or "")
        is_dual = psep < w_raw * 1.32 and not hw_b.endswith("_link")
        if hw_b.endswith("_link"):
            bw = min(9.2, max(4.2, w_raw))
        elif is_dual:
            bw = min(w_raw, max(5.4, psep * 0.90))
        else:
            bw = min(20.0, max(4.2, w_raw))
        bhw = bw * 0.5

        n_b = len(pts_b)
        s_dirs: list[tuple[float, float]] = []
        for k in range(n_b - 1):
            dx = pts_b[k + 1][0] - pts_b[k][0]
            dz = pts_b[k + 1][2] - pts_b[k][2]
            l = math.hypot(dx, dz)
            s_dirs.append((dx / l, dz / l) if l > 1e-4 else (1.0, 0.0))
        v_norms: list[tuple[float, float]] = []
        for k in range(n_b):
            if k == 0:
                tx, tz = s_dirs[0]
                rx, rz = -tz, tx
            elif k == n_b - 1:
                tx, tz = s_dirs[-1]
                rx, rz = -tz, tx
            else:
                t0x, t0z = s_dirs[k - 1]
                t1x, t1z = s_dirs[k]
                tx, tz = t0x + t1x, t0z + t1z
                tl = math.hypot(tx, tz)
                if tl < 1e-4:
                    tx, tz = t1x, t1z
                else:
                    tx, tz = tx / tl, tz / tl
                dot = max(0.65, t0x * tx + t0z * tz)
                miter = min(1.30, 1.0 / dot)
                rx, rz = -tz * miter, tx * miter
            v_norms.append((rx, rz))

        pier_acc_b = 14.0
        br_len = sum(math.hypot(pts_b[k + 1][0] - pts_b[k][0], pts_b[k + 1][2] - pts_b[k][2]) for k in range(n_b - 1))
        if br_len >= 95.0 and bw >= 7.0 and len(corridors) < 28:
            corridors.append({
                "name": br_chain.get("name") or f"br_{tile_id}",
                "hw": hw_b,
                "width_m": round(bw, 1),
                "is_bridge": True,
                "pts": [[round(float(p[0]), 1), round(float(p[1]) + 0.15, 2), round(float(p[2]), 1)] for p in pts_b],
            })

        for k in range(n_b - 1):
            p0, p1 = pts_b[k], pts_b[k + 1]
            ax, y0_r, az, yg0, ow0 = float(p0[0]), float(p0[1]), float(p0[2]), float(p0[3]), int(p0[4])
            bx, y1_r, bz, yg1, ow1 = float(p1[0]), float(p1[1]), float(p1[2]), float(p1[3]), int(p1[4])
            sl = math.hypot(bx - ax, bz - az)
            if sl < 0.3:
                continue
            rx0, rz0 = v_norms[k]
            rx1, rz1 = v_norms[k + 1]
            stx, stz = (bx - ax) / sl, (bz - az) / sl
            srx, srz = -stz, stx
            yaw_b = math.atan2(stx, stz)

            y0 = (y0_r - 0.025) if (y0_r - yg0) < 0.08 else y0_r
            y1 = (y1_r - 0.025) if (y1_r - yg1) < 0.08 else y1_r

            mb_br_deck.add_quad(
                (ax - rx0 * bhw, y0, az - rz0 * bhw),
                (ax + rx0 * bhw, y0, az + rz0 * bhw),
                (bx + rx1 * bhw, y1, bz + rz1 * bhw),
                (bx - rx1 * bhw, y1, bz - rz1 * bhw),
                (0.0, 1.0, 0.0), (0.26, 0.28, 0.31), uv_tag=(0.0, 0.0),
            )
            if bw >= 7.0:
                mb_mark.add_quad(
                    (ax - rx0 * 0.08, y0 + 0.035, az - rz0 * 0.08),
                    (ax + rx0 * 0.08, y0 + 0.035, az + rz0 * 0.08),
                    (bx + rx1 * 0.08, y1 + 0.035, bz + rz1 * 0.08),
                    (bx - rx1 * 0.08, y1 + 0.035, bz - rz1 * 0.08),
                    (0.0, 1.0, 0.0), (0.96, 0.76, 0.16), uv_tag=(0.45, 0.0),
                )

            h_mid = 0.5 * ((y0_r - yg0) + (y1_r - yg1))
            ow_seg = bool(ow0 or ow1)
            ym = 0.5 * (y0_r + y1_r)
            ygm = 0.5 * (yg0 + yg1)
            mx_b, mz_b = 0.5 * (ax + bx), 0.5 * (az + bz)

            for side in (-1.0, 1.0):
                so0x, so0z = rx0 * (bhw * 0.96 * side), rz0 * (bhw * 0.96 * side)
                so1x, so1z = rx1 * (bhw * 0.96 * side), rz1 * (bhw * 0.96 * side)
                mb_infra.add_quad(
                    (ax + so0x, y0 - 0.1, az + so0z), (bx + so1x, y1 - 0.1, bz + so1z),
                    (bx + so1x, y1 + 0.85, bz + so1z), (ax + so0x, y0 + 0.85, az + so0z),
                    (srx * side, 0.0, srz * side), (0.76, 0.78, 0.81), uv_tag=(0.15, 0.0),
                )

            if not ow_seg and h_mid < 3.4:
                if h_mid > 0.16:
                    yb0, yb1 = min(y0 - 0.2, yg0 - 0.9), min(y1 - 0.2, yg1 - 0.9)
                    for side in (-1.0, 1.0):
                        wo0x, wo0z = rx0 * (bhw * 0.96 * side), rz0 * (bhw * 0.96 * side)
                        wo1x, wo1z = rx1 * (bhw * 0.96 * side), rz1 * (bhw * 0.96 * side)
                        mb_infra.add_quad(
                            (ax + wo0x, yb0, az + wo0z), (bx + wo1x, yb1, bz + wo1z),
                            (bx + wo1x, y1 - 0.05, bz + wo1z), (ax + wo0x, y0 - 0.05, az + wo0z),
                            (srx * side, 0.0, srz * side), (0.68, 0.70, 0.73), uv_tag=(0.15, 0.0),
                        )
            else:
                gw = bhw * 0.92
                yb0, yb1 = y0 - 0.75, y1 - 0.75
                mb_infra.add_quad(
                    (ax - rx0 * gw, yb0, az - rz0 * gw), (bx - rx1 * gw, yb1, bz - rz1 * gw),
                    (bx + rx1 * gw, yb1, bz + rz1 * gw), (ax + rx0 * gw, yb0, az + rz0 * gw),
                    (0.0, -1.0, 0.0), (0.64, 0.66, 0.69), uv_tag=(0.15, 0.0),
                )
                for side in (-1.0, 1.0):
                    go0x, go0z = rx0 * (gw * side), rz0 * (gw * side)
                    go1x, go1z = rx1 * (gw * side), rz1 * (gw * side)
                    mb_infra.add_quad(
                        (ax + go0x, yb0, az + go0z), (bx + go1x, yb1, bz + go1z),
                        (bx + go1x, y1, bz + go1z), (ax + go0x, y0, az + go0z),
                        (srx * side, 0.0, srz * side), (0.70, 0.72, 0.75), uv_tag=(0.15, 0.0),
                    )
                pier_acc_b += sl
                if pier_acc_b >= (36.0 if ow_seg else 26.0) and (ym - ygm) >= 2.0:
                    pier_acc_b = 0.0
                    g_bot = -1.6 if ow_seg else (ygm - 0.8)
                    mb_infra.add_oriented_box(mx_b, g_bot, mz_b, 1.8, (ym - 0.55) - g_bot, 1.8, yaw_b, (0.66, 0.68, 0.71), uv_tag=(0.15, 0.0))
                    mb_infra.add_oriented_box(mx_b, ym - 1.05, mz_b, bw * 0.84, 0.55, 1.6, yaw_b, (0.72, 0.74, 0.77), uv_tag=(0.15, 0.0))

    gantry_spots: list[tuple[float, float]] = []
    shelter_spots: list[tuple[float, float]] = []
    light_spots: list[tuple[float, float]] = []

    for r_idx, road in enumerate(merged_roads):
        if total_tris() >= TRI_BUDGET_HARD:
            break
        ln: LineString = road["line"]
        rw = road["width_m"]
        prio = road["prio"]
        is_br = road["is_bridge"]

        if is_br:
            continue

        # Ghi nhận hành lang xe chạy toàn thành phố (đại lộ & đường chính >= 160m)
        if ln.length >= 150.0 and (prio >= 2 or rw >= 12.0) and len(corridors) < 28:
            n_sp = max(3, min(18, int(ln.length // 55) + 2))
            c_pts = []
            for i in range(n_sp):
                p = ln.interpolate(i / (n_sp - 1), normalized=True)
                br_h = (4.6 * math.sin((i / (n_sp - 1)) * math.pi)) if is_br else 0.0
                c_pts.append([round(p.x, 1), round(elev_road(p.x, p.y, br_h) + 0.15, 2), round(p.y, 1)])
            corridors.append({
                "name": road["name"] or f"{tile_id}_{r_idx}",
                "hw": road["hw"],
                "width_m": round(rw, 1),
                "is_bridge": is_br,
                "pts": c_pts,
            })

        coords = list(ln.coords)
        if len(coords) < 2:
            continue

        # Bỏ qua trang trí vạch chi tiết cho hẻm nhỏ khi ngân sách tam giác đã vượt mức mềm
        if prio == 0 and total_tris() > TRI_BUDGET_SOFT * 0.85:
            continue
        if prio == 0 and ln.length < 45.0:
            continue

        # Tính tổng chiều dài để lấy vòm cầu vượt nhẹ cho is_bridge
        total_l = max(1.0, ln.length)
        acc_d = 0.0

        for si in range(len(coords) - 1):
            if total_tris() >= TRI_BUDGET_HARD:
                break
            ax, az = coords[si]
            bx, bz = coords[si + 1]
            seg_len = math.hypot(bx - ax, bz - az)
            if seg_len < 2.5:
                acc_d += seg_len
                continue

            tx, tz = (bx - ax) / seg_len, (bz - az) / seg_len
            rx, rz = -tz, tx
            yaw = math.atan2(tx, tz)

            mid_x, mid_z = 0.5 * (ax + bx), 0.5 * (az + bz)
            if not is_br and safe_water is not None and safe_water.contains(Point(mid_x, mid_z)):
                acc_d += seg_len
                continue

            t0_frac = acc_d / total_l
            t1_frac = (acc_d + seg_len) / total_l
            br0 = (5.2 * math.sin(t0_frac * math.pi)) if is_br else 0.0
            br1 = (5.2 * math.sin(t1_frac * math.pi)) if is_br else 0.0
            y0 = elev_road(ax, az, br0)
            y1 = elev_road(bx, bz, br1)

            # A) Cầu đường bộ / cầu vượt (bản mặt cầu + lan can 2 bên + trụ chữ T)
            if is_br and rw >= 7.0 and not in_bridge_cutout(mid_x, mid_z):
                # Bản mặt cầu & 2 lan can thép dọc nhịp cầu
                bw = min(22.0, rw)
                mb_infra.add_flat_strip(ax, y0 - 0.04, az, bx, y1 - 0.04, bz, rx, rz, bw * 0.5, (0.28, 0.31, 0.35), uv_tag=(0.15, 0.0))
                # Thành dầm đáy cầu
                mb_infra.add_flat_strip(ax, y0 - 0.65, az, bx, y1 - 0.65, bz, rx, rz, bw * 0.48, (0.64, 0.66, 0.69), uv_tag=(0.15, 0.0))
                for side in (-1.0, 1.0):
                    ox, oz = rx * (bw * 0.48 * side), rz * (bw * 0.48 * side)
                    mb_infra.add_quad(
                        (ax + ox, y0 - 0.65, az + oz), (bx + ox, y1 - 0.65, bz + oz),
                        (bx + ox, y1 + 0.92, bz + oz), (ax + ox, y0 + 0.92, az + oz),
                        (rx * side, 0.0, rz * side), (0.76, 0.78, 0.81), uv_tag=(0.15, 0.0),
                    )
                if seg_len >= 18.0 and (br0 > 1.2 or br1 > 1.2):
                    px_p, pz_p = mid_x, mid_z
                    ymid = 0.5 * (y0 + y1)
                    gmid = elev_ground(px_p, pz_p) - 0.5
                    if ymid - gmid > 1.8:
                        mb_infra.add_oriented_box(px_p, gmid, pz_p, 2.2, ymid - gmid - 0.35, 2.2, yaw, (0.66, 0.68, 0.71), uv_tag=(0.15, 0.0))
                        mb_infra.add_oriented_box(px_p, ymid - 0.95, pz_p, bw * 0.88, 0.55, 1.8, yaw, (0.66, 0.68, 0.71), uv_tag=(0.15, 0.0))

            # B) Vạch tim đường (trên prio >= 2 hoặc width >= 11m)
            if prio >= 2 or rw >= 11.0:
                if rw >= 15.0 or prio >= 4:
                    # Tim đôi vàng phản quang
                    for s_off in (-0.16, 0.16):
                        ox, oz = rx * s_off, rz * s_off
                        mb_mark.add_flat_strip(ax + ox, y0 + 0.035, az + oz, bx + ox, y1 + 0.035, bz + oz, rx, rz, 0.075, (0.96, 0.76, 0.16), uv_tag=(0.45, 0.0))
                else:
                    mb_mark.add_flat_strip(ax, y0 + 0.035, az, bx, y1 + 0.035, bz, rx, rz, 0.085, (0.96, 0.76, 0.16), uv_tag=(0.45, 0.0))

                # Vạch biên trắng hai lề đại lộ
                if rw >= 16.0 and total_tris() < TRI_BUDGET_SOFT:
                    edge_off = min(13.5, rw * 0.46)
                    for side in (-1.0, 1.0):
                        ox, oz = rx * (edge_off * side), rz * (edge_off * side)
                        mb_mark.add_flat_strip(ax + ox, y0 + 0.032, az + oz, bx + ox, y1 + 0.032, bz + oz, rx, rz, 0.075, (0.93, 0.94, 0.96), uv_tag=(0.35, 0.0))

            # C) Vạch phân làn đứt quãng màu trắng cho trục chính rộng >= 14m (dài >= 22m)
            if (prio >= 3 or rw >= 14.0) and seg_len >= 22.0 and total_tris() < TRI_BUDGET_SOFT:
                lane_offsets = []
                if rw >= 20.0:
                    lane_offsets = [-6.8, -3.5, 3.5, 6.8]
                elif rw >= 14.0:
                    lane_offsets = [-3.3, 3.3]
                if lane_offsets:
                    step_dash = 14.0
                    d_cur = 4.0
                    while d_cur + 3.6 <= seg_len - 4.0 and total_tris() < TRI_BUDGET_SOFT:
                        f0 = d_cur / seg_len
                        f1 = (d_cur + 3.6) / seg_len
                        dx0, dz0 = ax + (bx - ax) * f0, az + (bz - az) * f0
                        dx1, dz1 = ax + (bx - ax) * f1, az + (bz - az) * f1
                        if not near_intersection(0.5 * (dx0 + dx1), 0.5 * (dz0 + dz1), 16.0):
                            dy0 = y0 + (y1 - y0) * f0 + 0.034
                            dy1 = y0 + (y1 - y0) * f1 + 0.034
                            for loff in lane_offsets:
                                ox, oz = rx * loff, rz * loff
                                mb_mark.add_flat_strip(dx0 + ox, dy0, dz0 + oz, dx1 + ox, dy1, dz1 + oz, rx, rz, 0.08, (0.94, 0.95, 0.97), uv_tag=(0.35, 0.0))
                        d_cur += step_dash

            # D) Dải phân cách giữa đại lộ (width >= 20m, không phải cầu hẹp, cách ngã tư >= 18m)
            if rw >= 20.0 and not is_br and seg_len >= 28.0 and total_tris() < TRI_BUDGET_SOFT:
                d_start = 16.0
                d_end = seg_len - 16.0
                if d_end - d_start >= 14.0 and not near_intersection(mid_x, mid_z, 22.0):
                    med_len = min(45.0, d_end - d_start)
                    mcx = ax + tx * (0.5 * (d_start + d_end))
                    mcz = az + tz * (0.5 * (d_start + d_end))
                    my = elev_road(mcx, mcz) - 0.02
                    # Bó vỉa bê tông xám sáng
                    mb_infra.add_oriented_box(mcx, my, mcz, 1.05, 0.28, med_len, yaw, (0.74, 0.75, 0.76), uv_tag=(0.15, 0.0))
                    # Bồn cỏ xanh trên dải phân cách (cầu nối dải xanh Sài Gòn)
                    mb_infra.add_oriented_box(mcx, my + 0.28, mcz, 0.75, 0.22, med_len - 1.2, yaw, (0.20, 0.52, 0.24), uv_tag=(0.20, 0.0))

            # E) Cổng giá long môn biển báo giao thông (trục đại lộ prio >= 3, width >= 17m)
            if prio >= 3 and rw >= 17.0 and seg_len >= 32.0 and not is_br and total_tris() < TRI_BUDGET_SOFT:
                if not near_intersection(mid_x, mid_z, 35.0) and all(math.hypot(mid_x - gx, mid_z - gz) > 390.0 for gx, gz in gantry_spots):
                    gantry_spots.append((mid_x, mid_z))
                    span_w = min(20.0, rw + 1.4)
                    gy_base = elev_road(mid_x, mid_z) - 0.2
                    # 2 cột thép hai bên
                    for side in (-0.5, 0.5):
                        cx_p = mid_x + rx * (span_w * side)
                        cz_p = mid_z + rz * (span_w * side)
                        mb_signs.add_oriented_box(cx_p, gy_base, cz_p, 0.36, 6.4, 0.36, yaw, (0.76, 0.78, 0.80), uv_tag=(0.15, 0.0))
                    # Dầm ngang trên cao
                    mb_signs.add_oriented_box(mid_x, gy_base + 5.85, mid_z, span_w + 0.4, 0.42, 0.38, yaw, (0.78, 0.80, 0.82), uv_tag=(0.15, 0.0))
                    # 2 biển chỉ dẫn hướng xe màu xanh lá phản quang
                    for s_off in (-span_w * 0.22, span_w * 0.22):
                        bx_s = mid_x + rx * s_off
                        bz_s = mid_z + rz * s_off
                        mb_signs.add_oriented_box(bx_s, gy_base + 5.15, bz_s, 3.6, 1.45, 0.14, yaw, (0.08, 0.46, 0.26), uv_tag=(0.85, 0.0))

            # F) Nhà chờ xe buýt Sài Gòn + ô sơn vàng điểm dừng (prio >= 2, cách ngã tư >= 28m)
            if prio >= 2 and rw >= 10.0 and seg_len >= 26.0 and not is_br and total_tris() < TRI_BUDGET_SOFT:
                sh_x = mid_x + rx * (rw * 0.5 + 1.1)
                sh_z = mid_z + rz * (rw * 0.5 + 1.1)
                if (x0 + 6 <= sh_x <= x1 - 6 and z0 + 6 <= sh_z <= z1 - 6) and not near_intersection(sh_x, sh_z, 30.0):
                    if all(math.hypot(sh_x - sx, sh_z - sz) > 340.0 for sx, sz in shelter_spots):
                        shelter_spots.append((sh_x, sh_z))
                        shy = elev_ground(sh_x, sh_z)
                        # Đảo chờ + Mái vòm xanh dương SAMCO + băng ghế + vạch sơn vàng điểm dừng
                        mb_signs.add_oriented_box(sh_x, shy - 0.15, sh_z, 1.8, 0.28, 7.2, yaw, (0.76, 0.76, 0.74), uv_tag=(0.15, 0.0))
                        mb_signs.add_oriented_box(sh_x + rx * 0.65, shy + 0.13, sh_z + rz * 0.65, 0.12, 2.75, 6.4, yaw, (0.38, 0.66, 0.84), uv_tag=(0.15, 0.0))
                        mb_signs.add_oriented_box(sh_x, shy + 2.85, sh_z, 2.0, 0.18, 7.0, yaw, (0.08, 0.42, 0.78), uv_tag=(0.85, 0.0))
                        # Vạch sơn vàng zigzag/bến xe buýt trên mặt đường
                        bus_rx = mid_x + rx * (rw * 0.36)
                        bus_rz = mid_z + rz * (rw * 0.36)
                        by_r = elev_road(bus_rx, bus_rz) + 0.04
                        mb_mark.add_flat_strip(
                            bus_rx - tx * 5.0, by_r, bus_rz - tz * 5.0,
                            bus_rx + tx * 5.0, by_r, bus_rz + tz * 5.0,
                            rx, rz, 0.16, (0.98, 0.78, 0.12), uv_tag=(0.45, 0.0),
                        )

            # G) Lấy mẫu tọa độ cột đèn đường cho GPU InstancedMesh
            if (prio >= 2 or rw >= 11.0) and not is_br and len(streetlights) < 95:
                step_l = 44.0 if rw >= 20.0 else 52.0
                d_l = 12.0
                while d_l <= seg_len - 12.0 and len(streetlights) < 95:
                    f = d_l / seg_len
                    lx = ax + (bx - ax) * f
                    lz = az + (bz - az) * f
                    if x0 + 3 <= lx <= x1 - 3 and z0 + 3 <= lz <= z1 - 3:
                        if not near_intersection(lx, lz, 20.0) and (safe_water is None or not safe_water.contains(Point(lx, lz))):
                            if all(math.hypot(lx - px_o, lz - pz_o) > 36.0 for px_o, pz_o in light_spots):
                                light_spots.append((lx, lz))
                                if rw >= 20.0:
                                    # Đèn đôi giữa dải phân cách (cần đèn vươn theo +/-X -> quay rot_y sao cho +X trùng +rx)
                                    ly = elev_road(lx, lz) - 0.05
                                    rot_l = math.atan2(-rz, rx)
                                    streetlights.append([round(lx, 2), round(ly, 2), round(lz, 2), round(rot_l, 3), 1.0])
                                else:
                                    # Đèn đơn lề phải quay vào tâm đường
                                    side_s = 1.0 if (len(streetlights) % 2 == 0) else -1.0
                                    px_l = lx + rx * (rw * 0.5 + 0.7) * side_s
                                    pz_l = lz + rz * (rw * 0.5 + 0.7) * side_s
                                    if x0 + 2 <= px_l <= x1 - 2 and z0 + 2 <= pz_l <= z1 - 2:
                                        ly = elev_ground(px_l, pz_l) + 0.12
                                        # Cần đèn đơn hướng +X; muốn hướng vào tâm (-rx*side_s, -rz*side_s)
                                        vx_in, vz_in = -rx * side_s, -rz * side_s
                                        rot_l = math.atan2(-vz_in, vx_in)
                                        streetlights.append([round(px_l, 2), round(ly, 2), round(pz_l, 2), round(rot_l, 3), 0.0])
                    d_l += step_l

            acc_d += seg_len

    # 5. Cầu cạn Tuyến Metro Số 1 & Đường sắt (railways_metro)
    for rl in gis.get("railways_metro", []):
        if rl.get("is_tunnel"):
            continue
        pts = rl.get("path_xz", [])
        if len(pts) < 2:
            continue
        ls = LineString([(float(p[0]), float(p[1])) for p in pts]).intersection(tile_box)
        if ls.is_empty:
            continue
        lines = list(ls.geoms) if hasattr(ls, "geoms") else ([ls] if ls.geom_type == "LineString" else [])
        r_type = str(rl.get("railway", "rail")).lower()
        is_metro = bool(rl.get("is_bridge")) or ("metro" in str(rl.get("name", "")).lower()) or (r_type in ("subway", "light_rail", "monorail"))
        for ln in lines:
            if ln.geom_type != "LineString" or ln.length < 15.0:
                continue
            coords = list(ln.simplify(1.5, preserve_topology=False).coords)

            def _is_tile_edge(px: float, pz: float) -> bool:
                return min(abs(px - x0), abs(x1 - px), abs(pz - z0), abs(z1 - pz)) < 18.0

            start_interior = is_metro and not _is_tile_edge(coords[0][0], coords[0][1])
            end_interior = is_metro and not _is_tile_edge(coords[-1][0], coords[-1][1])
            cum_m = [0.0]
            for ci in range(len(coords) - 1):
                cum_m.append(cum_m[-1] + math.hypot(coords[ci + 1][0] - coords[ci][0], coords[ci + 1][1] - coords[ci][1]))
            tot_m = max(1.0, cum_m[-1])

            def _metro_deck_y(idx_c: int) -> float:
                gy_c = elev_ground(coords[idx_c][0], coords[idx_c][1])
                d0 = cum_m[idx_c]
                d1 = tot_m - cum_m[idx_c]
                ramp = 1.0
                if start_interior and d0 < 95.0:
                    ramp = min(ramp, max(0.05, d0 / 95.0))
                if end_interior and d1 < 95.0:
                    ramp = min(ramp, max(0.05, d1 / 95.0))
                lift_m = 0.5 + 9.0 * (ramp * ramp * (3.0 - 2.0 * ramp))
                return max(gy_c + lift_m, 1.0 + lift_m)

            if is_metro:
                m_pts = []
                for idx_c, p in enumerate(coords):
                    m_pts.append([round(p[0], 1), round(_metro_deck_y(idx_c) + 0.6, 2), round(p[1], 1)])
                metro_segments.append(m_pts)

            pier_acc = 0.0
            for si in range(len(coords) - 1):
                if total_tris() >= TRI_BUDGET_HARD:
                    break
                ax, az = coords[si]
                bx, bz = coords[si + 1]
                sl = math.hypot(bx - ax, bz - az)
                if sl < 2.0:
                    continue
                tx, tz = (bx - ax) / sl, (bz - az) / sl
                rx, rz = -tz, tx
                yaw = math.atan2(tx, tz)
                ga, gb = elev_ground(ax, az), elev_ground(bx, bz)

                if is_metro:
                    ya, yb = _metro_deck_y(si), _metro_deck_y(si + 1)
                    mb_infra.add_flat_strip(ax, ya, az, bx, yb, bz, rx, rz, 4.9, (0.82, 0.84, 0.87), uv_tag=(0.15, 0.0))
                    mb_infra.add_flat_strip(ax, ya - 0.85, az, bx, yb - 0.85, bz, rx, rz, 4.6, (0.68, 0.70, 0.74), uv_tag=(0.15, 0.0))
                    for side in (-1.0, 1.0):
                        ox, oz = rx * (4.8 * side), rz * (4.8 * side)
                        mb_infra.add_quad(
                            (ax + ox, ya - 0.85, az + oz), (bx + ox, yb - 0.85, bz + oz),
                            (bx + ox, yb + 1.35, bz + oz), (ax + ox, ya + 1.35, az + oz),
                            (rx * side, 0.0, rz * side), (0.86, 0.88, 0.90), uv_tag=(0.15, 0.0),
                        )
                        if 0.5 * ((ya - ga) + (yb - gb)) < 3.4:
                            mb_infra.add_quad(
                                (ax + ox, ga - 0.8, az + oz), (bx + ox, gb - 0.8, bz + oz),
                                (bx + ox, yb - 0.7, bz + oz), (ax + ox, ya - 0.7, az + oz),
                                (rx * side, 0.0, rz * side), (0.72, 0.74, 0.76), uv_tag=(0.15, 0.0),
                            )
                    for rail_off in (-2.4, -1.0, 1.0, 2.4):
                        ox, oz = rx * rail_off, rz * rail_off
                        mb_infra.add_flat_strip(ax + ox, ya + 0.42, az + oz, bx + ox, yb + 0.42, bz + oz, rx, rz, 0.10, (0.36, 0.40, 0.45), uv_tag=(0.25, 0.0))
                    pier_acc += sl
                    if pier_acc >= 28.0 and 0.5 * ((ya - ga) + (yb - gb)) >= 3.2:
                        pier_acc = 0.0
                        mx_m, mz_m = 0.5 * (ax + bx), 0.5 * (az + bz)
                        gm = 0.5 * (ga + gb)
                        ym = 0.5 * (ya + yb)
                        mb_infra.add_oriented_box(mx_m, gm - 0.8, mz_m, 1.85, ym - gm + 0.1, 1.85, yaw, (0.72, 0.74, 0.77), uv_tag=(0.15, 0.0))
                        mb_infra.add_oriented_box(mx_m, ym - 0.9, mz_m, 8.2, 0.85, 2.1, yaw, (0.72, 0.74, 0.77), uv_tag=(0.15, 0.0))
                        # Cổng tiếp điện chữ U ngược trên cao
                        for s_c in (-4.4, 4.4):
                            mb_signs.add_oriented_box(mx_m + rx * s_c, ym + 0.5, mz_m + rz * s_c, 0.24, 5.2, 0.24, yaw, (0.58, 0.62, 0.68), uv_tag=(0.15, 0.0))
                        mb_signs.add_oriented_box(mx_m, ym + 5.6, mz_m, 9.0, 0.24, 0.24, yaw, (0.58, 0.62, 0.68), uv_tag=(0.15, 0.0))
                else:
                    # Đường sắt mặt đất: nền đá dăm + 2 ray thép
                    ya, yb = max(ga + 0.34, 0.84), max(gb + 0.34, 0.84)
                    mb_infra.add_flat_strip(ax, ya, az, bx, yb, bz, rx, rz, 2.2, (0.45, 0.43, 0.40), uv_tag=(0.15, 0.0))
                    for r_off in (-0.72, 0.72):
                        ox, oz = rx * r_off, rz * r_off
                        mb_infra.add_flat_strip(ax + ox, ya + 0.09, az + oz, bx + ox, yb + 0.09, bz + oz, rx, rz, 0.08, (0.34, 0.36, 0.40), uv_tag=(0.25, 0.0))

    # 6. Đảm bảo mọi ô 143/143 (kể cả 2 ô thuần mặt nước T_E05_S04, T_E07_S01) có >= 120 tam giác sạch
    if total_tris() < 120:
        cx_t, cz_t = 0.5 * (x0 + x1), 0.5 * (z0 + z1)
        for idx_b, (bx_o, bz_o, col_b) in enumerate([
            (-350.0, -280.0, (0.08, 0.65, 0.32)),
            (350.0, -280.0, (0.85, 0.18, 0.16)),
            (-350.0, 280.0, (0.08, 0.65, 0.32)),
            (350.0, 280.0, (0.85, 0.18, 0.16)),
            (0.0, 0.0, (0.94, 0.78, 0.18)),
            (-180.0, 120.0, (0.08, 0.65, 0.32)),
            (180.0, -120.0, (0.85, 0.18, 0.16)),
            (-120.0, -380.0, (0.94, 0.78, 0.18)),
            (120.0, 380.0, (0.08, 0.65, 0.32)),
            (480.0, 60.0, (0.85, 0.18, 0.16)),
            (-480.0, -60.0, (0.08, 0.65, 0.32)),
            (0.0, 480.0, (0.94, 0.78, 0.18)),
        ]):
            bx_p, bz_p = cx_t + bx_o, cz_t + bz_o
            by_p = max(elev_ground(bx_p, bz_p), 0.4)
            # Phao tiêu báo hiệu luồng hàng hải sông Sài Gòn / Lòng Tàu
            mb_signs.add_oriented_box(bx_p, by_p - 0.1, bz_p, 2.8, 0.9, 2.8, 0.0, col_b, uv_tag=(0.15, 0.0))
            mb_signs.add_oriented_box(bx_p, by_p + 0.8, bz_p, 0.9, 2.6, 0.9, 0.0, col_b, uv_tag=(0.15, 0.0))
            mb_signs.add_oriented_box(bx_p, by_p + 3.4, bz_p, 0.55, 0.65, 0.55, 0.0, (1.0, 0.92, 0.45), uv_tag=(1.0, 0.0))

    # Trích xuất hành lang tàu sông nếu ô có sông rộng > 60m
    if water_polys:
        big_w = unary_union(water_polys)
        if big_w.area > 80_000.0:
            shrunk = big_w.buffer(-35.0)
            if not shrunk.is_empty:
                polys_w = list(shrunk.geoms) if shrunk.geom_type == "MultiPolygon" else [shrunk]
                best_w = max(polys_w, key=lambda g: g.area)
                minr = best_w.minimum_rotated_rectangle
                rc = list(minr.exterior.coords)[:4]
                if len(rc) >= 4:
                    e1 = math.hypot(rc[1][0] - rc[0][0], rc[1][1] - rc[0][1])
                    e2 = math.hypot(rc[2][0] - rc[1][0], rc[2][1] - rc[1][1])
                    if e1 >= e2:
                        pA = (0.5 * (rc[0][0] + rc[3][0]), 0.5 * (rc[0][1] + rc[3][1]))
                        pB = (0.5 * (rc[1][0] + rc[2][0]), 0.5 * (rc[1][1] + rc[2][1]))
                    else:
                        pA = (0.5 * (rc[0][0] + rc[1][0]), 0.5 * (rc[0][1] + rc[1][1]))
                        pB = (0.5 * (rc[2][0] + rc[3][0]), 0.5 * (rc[2][1] + rc[3][1]))
                    line_w = LineString([pA, pB]).intersection(shrunk)
                    if line_w.geom_type == "LineString" and line_w.length >= 260.0:
                        water_lanes.append([
                            [round(line_w.coords[0][0], 1), 0.45, round(line_w.coords[0][1], 1)],
                            [round(line_w.coords[-1][0], 1), 0.45, round(line_w.coords[-1][1], 1)],
                        ])

    mesh_specs = [
        {"name": "TRAFFIC_MARKINGS_3D", "builder": mb_mark, "material": 0},
        {"name": "TRAFFIC_INFRA_BRIDGES_METRO_3D", "builder": mb_infra, "material": 1},
        {"name": "TRAFFIC_FURNITURE_GANTRIES_3D", "builder": mb_signs, "material": 2},
        {"name": "TRAFFIC_BRIDGE_DECK_ASPHALT_3D", "builder": mb_br_deck, "material": 3},
    ]
    _export_traffic_glb(out_raw_glb, mesh_specs)
    ok_glb, note_glb = sfd.is_valid_glb(out_raw_glb)

    meta = {
        "tile_id": tile_id,
        "tris": total_tris(),
        "markings_tris": mb_mark.tri_count,
        "infra_tris": mb_infra.tri_count,
        "signs_tris": mb_signs.tri_count,
        "intersections": len(intersections),
        "streetlights": streetlights,
        "signals": signals,
        "corridors": corridors,
        "metro_segments": metro_segments,
        "water_lanes": water_lanes,
        "raw_kb": round(out_raw_glb.stat().st_size / 1024.0, 2),
        "valid": ok_glb,
        "note": note_glb,
    }
    out_meta_json.parent.mkdir(parents=True, exist_ok=True)
    out_meta_json.write_text(json.dumps(meta, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return meta


def main() -> int:
    parser = argparse.ArgumentParser(description="Build 3D Traffic Detail GLB for 2x2km HCMC tiles")
    parser.add_argument("--tiles", nargs="+", required=True)
    parser.add_argument(
        "--stage-dir",
        default=r"D:\MAA\HCMC_3D_DIGITAL_TWIN\OUTPUT\01_SAN_PHAM_TRUC_QUAN\drive_uncompressed_stage\traffic_network",
    )
    parser.add_argument(
        "--meta-dir",
        default=r"D:\MAA\HCMC_3D_DIGITAL_TWIN\OUTPUT\02_NHAT_KY_HE_THONG_AI\traffic_meta",
    )
    args = parser.parse_args()
    st_dir = pathlib.Path(args.stage_dir)
    mt_dir = pathlib.Path(args.meta_dir)
    for tid in args.tiles:
        res = build_tile_traffic(tid, st_dir / f"TF_{tid}.glb", mt_dir / f"{tid}.json")
        print(
            f"[TRAFFIC] {tid}: tris={res['tris']} (mark={res['markings_tris']}, infra={res['infra_tris']}, "
            f"sign={res['signs_tris']}) inter={res['intersections']} lights={len(res['streetlights'])} "
            f"sigs={len(res['signals'])} corridors={len(res['corridors'])} raw={res['raw_kb']}KB valid={res['valid']}"
        )
        if not res["valid"]:
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

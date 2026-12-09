#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
build_hero_bridges_gis.py — Dựng lại 100% chuẩn xác 12 cây cầu biểu tượng (Hero Landmarks)
kèm đầy đủ lối lên xuống tiếp cận từ Đồ thị Cầu Toàn Thành Phố (`global_bridge_graph.json`).

Tính năng nổi bật:
  - Dùng chung chính xác mặt cắt tuyến & cao độ đã giải từ `global_bridge_graph.json`.
  - Tọa độ chuẩn (anchor tại tâm cầu vượt sông, rotation_y=0.0, ground_y=0.0, plinth_offset=0.0).
  - Lối lên xuống (approach ramps):
      + Nhánh rẽ N1/N2, Dẫn Cầu Calmette, Dẫn Cầu Phú Mỹ, 3 nhánh Chữ Y, 4 nhánh Nguyễn Văn Cừ,
        nhánh Nguyễn Hữu Cảnh Thủ Thiêm 1, bậc thang Cầu Móng & Quảng trường Mặt Trăng/Mặt Trời Cầu Ánh Sao.
      + Phần thấp sát đất (<3.4m): tường chắn đất bê tông mố cầu kín đáy, cắm sâu -1.2m dưới DEM.
      + Phần cao (>=3.4m): dầm hộp vát cạnh + trụ chữ T / trụ sông chống va tàu, giữ thông thoáng
        hoàn toàn đường Võ Văn Kiệt, Bến Vân Đồn, Tôn Đức Thắng chạy dưới gầm cầu.
      + Tại nút rẽ chữ T/Y: thêm tấm sàn nối góc khép kín khe chữ V.
  - Kiến trúc biểu tượng: Trụ tháp nghiêng 113m đầu rồng + 56 cáp Ba Son, 2 tháp chữ H 145m +
    88 cáp Phú Mỹ, vòm thép xanh ngọc tán đinh Cầu Móng 1894, thác nước LED Cầu Ánh Sao.
  - Tự kiểm tra mặt pháp tuyến CCW (`sanitize`), nén Draco qua `draco_compress_worker.mjs`
    và cập nhật `api/world-index.json` + xuất metadata tọa độ beacon đêm chuẩn.
"""
from __future__ import annotations

import json
import math
import os
import pathlib
import shutil
import struct
import subprocess
import sys
from typing import Any

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT / "scripts"
ASSETS_LM_DIR = ROOT / "assets" / "landmarks"
WORLD_INDEX_PATH = ROOT / "api" / "world-index.json"
REG_PATH = ROOT / "state" / "contracts" / "LANDMARKS_MASTER_REGISTRY.json"
GRAPH_JSON = pathlib.Path(r"D:\MAA\HCMC_3D_DIGITAL_TWIN\OUTPUT\02_NHAT_KY_HE_THONG_AI\global_bridge_graph.json")
RAW_STAGE_DIR = pathlib.Path(r"D:\MAA\HCMC_3D_DIGITAL_TWIN\OUTPUT\01_SAN_PHAM_TRUC_QUAN\drive_uncompressed_stage\landmarks_bridges")
META_OUT_JSON = pathlib.Path(r"D:\MAA\HCMC_3D_DIGITAL_TWIN\OUTPUT\02_NHAT_KY_HE_THONG_AI\hero_bridges_meta.json")
TOOLS_NODE_MODULES = r"D:\MAA\HCMC_3D_DIGITAL_TWIN\tools_env\node_modules"
DRACO_WORKER = SCRIPTS_DIR / "draco_compress_worker.mjs"

sys.path.insert(0, str(SCRIPTS_DIR))
import sync_from_drive as sfd  # noqa: E402


def _pad4(b: bytes, ch: bytes = b"\x00") -> bytes:
    r = len(b) % 4
    return b if r == 0 else b + ch * (4 - r)


class BridgeMesh:
    """Bộ gom hình học chuẩn CCW (yêu cầu 3D Right-Handed glTF, +Y up)."""

    def __init__(self, ax: float, az: float) -> None:
        self.ax = ax
        self.az = az
        self.pos: list[tuple[float, float, float]] = []
        self.nrm: list[tuple[float, float, float]] = []
        self.uv: list[tuple[float, float]] = []
        self.col: list[tuple[float, float, float, float]] = []
        self.idx: list[int] = []

    def _loc(self, wx: float, wy: float, wz: float) -> tuple[float, float, float]:
        return (float(wx - self.ax), float(wy), float(wz - self.az))

    def add_tri(
        self,
        p0: tuple[float, float, float],
        p1: tuple[float, float, float],
        p2: tuple[float, float, float],
        uv0: tuple[float, float],
        uv1: tuple[float, float],
        uv2: tuple[float, float],
        expected_n: tuple[float, float, float] | None = None,
        rgba: tuple[float, float, float, float] = (1.0, 1.0, 1.0, 1.0),
    ) -> None:
        v0 = np.array(p0, dtype=np.float64)
        v1 = np.array(p1, dtype=np.float64)
        v2 = np.array(p2, dtype=np.float64)
        fn = np.cross(v1 - v0, v2 - v0)
        ln = float(np.linalg.norm(fn))
        if ln < 1e-8:
            return
        fn /= ln
        if expected_n is not None:
            en = np.array(expected_n, dtype=np.float64)
            el = float(np.linalg.norm(en))
            if el > 1e-8 and float(np.dot(fn, en / el)) < 0.0:
                p1, p2 = p2, p1
                uv1, uv2 = uv2, uv1
                fn = -fn
        nx, ny, nz = float(fn[0]), float(fn[1]), float(fn[2])
        b = len(self.pos)
        self.pos.extend([p0, p1, p2])
        self.nrm.extend([(nx, ny, nz)] * 3)
        self.uv.extend([uv0, uv1, uv2])
        self.col.extend([rgba, rgba, rgba])
        self.idx.extend([b, b + 1, b + 2])

    def add_quad_w(
        self,
        wp0: tuple[float, float, float],
        wp1: tuple[float, float, float],
        wp2: tuple[float, float, float],
        wp3: tuple[float, float, float],
        uv0: tuple[float, float] = (0.0, 0.0),
        uv1: tuple[float, float] = (1.0, 0.0),
        uv2: tuple[float, float] = (1.0, 1.0),
        uv3: tuple[float, float] = (0.0, 1.0),
        expected_n: tuple[float, float, float] | None = None,
        rgba: tuple[float, float, float, float] = (1.0, 1.0, 1.0, 1.0),
    ) -> None:
        p0 = self._loc(*wp0)
        p1 = self._loc(*wp1)
        p2 = self._loc(*wp2)
        p3 = self._loc(*wp3)
        self.add_tri(p0, p1, p2, uv0, uv1, uv2, expected_n, rgba)
        self.add_tri(p0, p2, p3, uv0, uv2, uv3, expected_n, rgba)

    def add_oriented_box_w(
        self,
        wx: float,
        y_bot: float,
        wz: float,
        w_dir: float,
        height: float,
        w_perp: float,
        tx: float,
        tz: float,
        rgba: tuple[float, float, float, float] = (0.78, 0.80, 0.82, 1.0),
        uv_scale: float = 0.1,
    ) -> None:
        """Hộp xoay theo hướng (tx, tz) và trục vuông góc rx=-tz, rz=tx; đáy tại y_bot."""
        if height <= 0.02 or w_dir <= 0.02 or w_perp <= 0.02:
            return
        rx, rz = -tz, tx
        hd, hp = 0.5 * w_dir, 0.5 * w_perp
        y0, y1 = y_bot, y_bot + height

        def pt(sd: float, sy: float, sp: float) -> tuple[float, float, float]:
            return (wx + tx * sd + rx * sp, sy, wz + tz * sd + rz * sp)

        p000, p100, p101, p001 = pt(-hd, y0, -hp), pt(hd, y0, -hp), pt(hd, y0, hp), pt(-hd, y0, hp)
        p010, p110, p111, p011 = pt(-hd, y1, -hp), pt(hd, y1, -hp), pt(hd, y1, hp), pt(-hd, y1, hp)
        u_d, u_p, u_h = w_dir * uv_scale, w_perp * uv_scale, height * uv_scale
        self.add_quad_w(p010, p011, p111, p110, (0, 0), (0, u_p), (u_d, u_p), (u_d, 0), (0, 1, 0), rgba)
        self.add_quad_w(p000, p100, p101, p001, (0, 0), (u_d, 0), (u_d, u_p), (0, u_p), (0, -1, 0), rgba)
        self.add_quad_w(p001, p101, p111, p011, (0, 0), (u_d, 0), (u_d, u_h), (0, u_h), (rx, 0, rz), rgba)
        self.add_quad_w(p100, p000, p010, p110, (0, 0), (u_d, 0), (u_d, u_h), (0, u_h), (-rx, 0, -rz), rgba)
        self.add_quad_w(p101, p100, p110, p111, (0, 0), (u_p, 0), (u_p, u_h), (0, u_h), (tx, 0, tz), rgba)
        self.add_quad_w(p000, p001, p011, p010, (0, 0), (u_p, 0), (u_p, u_h), (0, u_h), (-tx, 0, -tz), rgba)

    def add_prism_beam_w(
        self,
        a: tuple[float, float, float],
        b: tuple[float, float, float],
        radius: float,
        segs: int = 6,
        rgba: tuple[float, float, float, float] = (0.85, 0.87, 0.90, 1.0),
    ) -> None:
        va = np.array(a, dtype=np.float64)
        vb = np.array(b, dtype=np.float64)
        axis = vb - va
        L = float(np.linalg.norm(axis))
        if L < 0.1:
            return
        axis /= L
        ref = np.array([0.0, 1.0, 0.0]) if abs(axis[1]) < 0.9 else np.array([1.0, 0.0, 0.0])
        u = np.cross(axis, ref)
        u /= max(1e-8, float(np.linalg.norm(u)))
        v = np.cross(axis, u)
        ring_a = [tuple(va + (math.cos(2 * math.pi * i / segs) * u + math.sin(2 * math.pi * i / segs) * v) * radius) for i in range(segs)]
        ring_b = [tuple(vb + (math.cos(2 * math.pi * i / segs) * u + math.sin(2 * math.pi * i / segs) * v) * radius) for i in range(segs)]
        for i in range(segs):
            j = (i + 1) % segs
            ang_m = 2.0 * math.pi * (i + 0.5) / segs
            en = tuple(math.cos(ang_m) * u + math.sin(ang_m) * v)
            self.add_quad_w(ring_a[i], ring_a[j], ring_b[j], ring_b[i], (i / segs, 0.0), ((i + 1) / segs, 0.0), ((i + 1) / segs, L * 0.1), (i / segs, L * 0.1), en, rgba)

    def add_cylinder_w(
        self,
        wx: float,
        y0: float,
        wz: float,
        y1: float,
        r_bot: float,
        r_top: float,
        segs: int = 10,
        rgba: tuple[float, float, float, float] = (0.78, 0.79, 0.80, 1.0),
    ) -> None:
        if y1 <= y0 + 0.05:
            return
        for i in range(segs):
            a0 = 2.0 * math.pi * i / segs
            a1 = 2.0 * math.pi * (i + 1) / segs
            am = 0.5 * (a0 + a1)
            c0, s0 = math.cos(a0), math.sin(a0)
            c1, s1 = math.cos(a1), math.sin(a1)
            p0 = (wx + c0 * r_bot, y0, wz + s0 * r_bot)
            p1 = (wx + c1 * r_bot, y0, wz + s1 * r_bot)
            p2 = (wx + c1 * r_top, y1, wz + s1 * r_top)
            p3 = (wx + c0 * r_top, y1, wz + s0 * r_top)
            self.add_quad_w(p0, p1, p2, p3, (i / segs, 0.0), ((i + 1) / segs, 0.0), ((i + 1) / segs, 1.0), (i / segs, 1.0), (math.cos(am), 0.15, math.sin(am)), rgba)

    def add_disc_cap_w(
        self,
        wx: float,
        wy: float,
        wz: float,
        radius: float,
        thickness: float = 1.1,
        segs: int = 12,
        rgba_top: tuple[float, float, float, float] = (0.24, 0.26, 0.29, 1.0),
        rgba_side: tuple[float, float, float, float] = (0.74, 0.76, 0.78, 1.0),
        m_side: BridgeMesh | None = None,
    ) -> None:
        """Đĩa lấp kín góc nhọn chữ V tại nút giao nhánh rẽ trên cầu."""
        yc = self._loc(wx, wy, wz)
        yb = self._loc(wx, wy - thickness, wz)
        side_target = m_side or self
        for i in range(segs):
            a0 = 2.0 * math.pi * i / segs
            a1 = 2.0 * math.pi * (i + 1) / segs
            c0, s0 = math.cos(a0) * radius, math.sin(a0) * radius
            c1, s1 = math.cos(a1) * radius, math.sin(a1) * radius
            pt0 = self._loc(wx + c0, wy, wz + s0)
            pt1 = self._loc(wx + c1, wy, wz + s1)
            pb0 = self._loc(wx + c0 * 0.92, wy - thickness, wz + s0 * 0.92)
            pb1 = self._loc(wx + c1 * 0.92, wy - thickness, wz + s1 * 0.92)
            self.add_tri(yc, pt1, pt0, (0.5, 0.5), (1.0, 0.5), (0.5, 1.0), (0.0, 1.0, 0.0), rgba_top)
            side_target.add_tri(yb, pb0, pb1, (0.5, 0.5), (1.0, 0.5), (0.5, 1.0), (0.0, -1.0, 0.0), rgba_side)
            side_target.add_quad_w(
                (wx + c0 * 0.92, wy - thickness, wz + s0 * 0.92),
                (wx + c1 * 0.92, wy - thickness, wz + s1 * 0.92),
                (wx + c1, wy, wz + s1),
                (wx + c0, wy, wz + s0),
                (0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0),
                (math.cos(0.5 * (a0 + a1)), 0.0, math.sin(0.5 * (a0 + a1))),
                rgba_side,
            )


def _export_hero_bridge_glb(out_path: pathlib.Path, specs: list[tuple[str, BridgeMesh, int]], materials: list[dict[str, Any]]) -> None:
    bin_chunks: list[bytes] = []
    bvs: list[dict[str, Any]] = []
    accs: list[dict[str, Any]] = []
    meshes_j: list[dict[str, Any]] = []
    nodes_j: list[dict[str, Any]] = []

    def add_bv(data: bytes, target: int) -> int:
        off = sum(len(c) for c in bin_chunks)
        p = _pad4(data, b"\x00")
        bin_chunks.append(p)
        bvs.append({"buffer": 0, "byteOffset": off, "byteLength": len(data), "target": target})
        return len(bvs) - 1

    for mesh_name, mb, mat_idx in specs:
        if not mb.idx:
            continue
        pos = np.array(mb.pos, dtype="<f4")
        nrm = np.array(mb.nrm, dtype="<f4")
        uv = np.array(mb.uv, dtype="<f4")
        col = np.clip(np.array(mb.col, dtype="<f4"), 0.0, 1.0)
        idx_arr = np.array(mb.idx, dtype="<u4")

        bv_p = add_bv(pos.tobytes(), 34962)
        bv_n = add_bv(nrm.tobytes(), 34962)
        bv_u = add_bv(uv.tobytes(), 34962)
        bv_c = add_bv(col.tobytes(), 34962)
        bv_i = add_bv(idx_arr.tobytes(), 34963)

        pmin = [round(float(x), 5) for x in pos.min(axis=0)]
        pmax = [round(float(x), 5) for x in pos.max(axis=0)]
        a_p = len(accs)
        accs.append({"bufferView": bv_p, "componentType": 5126, "count": len(pos), "type": "VEC3", "min": pmin, "max": pmax})
        a_n = len(accs)
        accs.append({"bufferView": bv_n, "componentType": 5126, "count": len(nrm), "type": "VEC3"})
        a_u = len(accs)
        accs.append({"bufferView": bv_u, "componentType": 5126, "count": len(uv), "type": "VEC2"})
        a_c = len(accs)
        accs.append({"bufferView": bv_c, "componentType": 5126, "count": len(col), "type": "VEC4"})
        a_i = len(accs)
        accs.append({"bufferView": bv_i, "componentType": 5125, "count": len(idx_arr), "type": "SCALAR", "min": [0], "max": [int(idx_arr.max())]})

        mi = len(meshes_j)
        meshes_j.append({
            "name": mesh_name,
            "primitives": [{
                "attributes": {"POSITION": a_p, "NORMAL": a_n, "TEXCOORD_0": a_u, "COLOR_0": a_c},
                "indices": a_i,
                "material": mat_idx,
            }],
        })
        nodes_j.append({"name": mesh_name, "mesh": mi})

    full_bin = _pad4(b"".join(bin_chunks), b"\x00")
    gltf = {
        "asset": {"version": "2.0", "generator": "HCMC_3D_HeroBridges_GIS_v2"},
        "scene": 0,
        "scenes": [{"nodes": list(range(len(nodes_j)))}],
        "nodes": nodes_j,
        "meshes": meshes_j,
        "materials": materials,
        "accessors": accs,
        "bufferViews": bvs,
        "buffers": [{"byteLength": len(full_bin)}],
    }
    jb = _pad4(json.dumps(gltf, separators=(",", ":")).encode("utf-8"), b" ")
    total = 12 + 8 + len(jb) + 8 + len(full_bin)
    hdr = struct.pack("<3I", 0x46546C67, 2, total)
    jh = struct.pack("<2I", len(jb), 0x4E4F534A)
    bh = struct.pack("<2I", len(full_bin), 0x004E4942)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(hdr + jh + jb + bh + full_bin)


def _compute_chain_normals(pts: list[list[Any]]) -> list[tuple[float, float, float, float]]:
    """Tính tiếp tuyến & pháp tuyến ngang (tx, tz, rx, rz) có mitered join mượt cho chuỗi 3D."""
    n = len(pts)
    seg_dirs: list[tuple[float, float]] = []
    for i in range(n - 1):
        dx = float(pts[i + 1][0] - pts[i][0])
        dz = float(pts[i + 1][2] - pts[i][2])
        l = math.hypot(dx, dz)
        seg_dirs.append((dx / l, dz / l) if l > 1e-5 else (1.0, 0.0))

    res: list[tuple[float, float, float, float]] = []
    for i in range(n):
        if i == 0:
            tx, tz = seg_dirs[0]
            rx, rz = -tz, tx
        elif i == n - 1:
            tx, tz = seg_dirs[-1]
            rx, rz = -tz, tx
        else:
            t0x, t0z = seg_dirs[i - 1]
            t1x, t1z = seg_dirs[i]
            tx, tz = t0x + t1x, t0z + t1z
            tl = math.hypot(tx, tz)
            if tl < 1e-4:
                tx, tz = t1x, t1z
            else:
                tx, tz = tx / tl, tz / tl
            rx, rz = -tz, tx
            # Safe miter length factor
            dot = max(0.65, t0x * tx + t0z * tz)
            miter = min(1.32, 1.0 / dot)
            rx, rz = rx * miter, rz * miter
        res.append((tx, tz, rx, rz))
    return res


def _compute_bridge_anchor(lid: str, chains: list[dict[str, Any]]) -> tuple[float, float, tuple[float, float]]:
    """Tìm tâm nhịp vượt sông (hoặc tâm khối cầu) và vector hướng trục chính (ux, uz)."""
    water_pts: list[tuple[float, float]] = []
    all_pts: list[tuple[float, float]] = []
    for ch in chains:
        for p in ch["pts"]:
            all_pts.append((p[0], p[2]))
            if p[4]:
                water_pts.append((p[0], p[2]))
    pts_ref = water_pts if water_pts else all_pts
    if lid == "cau_phu_my":
        # Center on Saigon River main span around (4980, 3830) rather than 2km western approach viaduct
        river_pts = [p for p in water_pts if math.hypot(p[0] - 4980.0, p[1] - 3830.0) < 420.0]
        if river_pts:
            pts_ref = river_pts

    arr = np.array(pts_ref, dtype=np.float64)
    cx, cz = float(arr[:, 0].mean()), float(arr[:, 1].mean())
    if len(arr) >= 3:
        cov = np.cov((arr - [cx, cz]).T)
        vals, vecs = np.linalg.eigh(cov)
        ax_vec = vecs[:, int(np.argmax(vals))]
        ux, uz = float(ax_vec[0]), float(ax_vec[1])
    else:
        ux, uz = 1.0, 0.0
    return cx, cz, (ux, uz)


def build_one_hero_bridge(
    lid: str,
    chains: list[dict[str, Any]],
    out_raw_glb: pathlib.Path,
) -> dict[str, Any]:
    ax, az, (axis_ux, axis_uz) = _compute_bridge_anchor(lid, chains)
    m_deck = BridgeMesh(ax, az)
    m_mark = BridgeMesh(ax, az)
    m_struct = BridgeMesh(ax, az)
    m_rail = BridgeMesh(ax, az)
    m_lamps = BridgeMesh(ax, az)

    is_pedestrian = lid in ("cau_mong_heritage", "cau_anh_sao")
    is_ba_son = lid == "cau_ba_son"
    is_phu_my = lid == "cau_phu_my"
    is_mong = lid == "cau_mong_heritage"
    is_anh_sao = lid == "cau_anh_sao"

    # Build normalized chains with effective half-width + detect shared T/Y junctions
    from collections import Counter
    node_hits: Counter[tuple[int, int]] = Counter()
    for ch in chains:
        pts = ch["pts"]
        node_hits[(int(round(pts[0][0] * 2)), int(round(pts[0][2] * 2)))] += 1
        node_hits[(int(round(pts[-1][0] * 2)), int(round(pts[-1][2] * 2)))] += 1

    junction_done: set[tuple[int, int]] = set()
    main_river_span_info: list[tuple[float, float, float, float, float]] = []  # (x, y, z, tx, tz)

    for ch in chains:
        pts = ch["pts"]
        if len(pts) < 2:
            continue
        w_raw = float(ch.get("width_m") or 10.0)
        psep = float(ch.get("parallel_sep_m") or 99.0)
        hw_str = str(ch.get("hw") or "")
        is_dual_half = psep < w_raw * 1.35 and not hw_str.endswith("_link")
        if is_mong:
            w_eff = 6.2
        elif is_anh_sao:
            w_eff = 9.0
        elif hw_str.endswith("_link"):
            w_eff = min(9.2, max(6.8, w_raw))
        elif is_dual_half:
            w_eff = min(w_raw, max(6.8, psep * 0.90))
        else:
            w_eff = min(19.5, max(7.2, w_raw))
        half_w = w_eff * 0.5
        girder_d = 1.65 if (is_ba_son or is_phu_my) and not hw_str.endswith("_link") else (1.20 if not is_pedestrian else 0.95)
        norms = _compute_chain_normals(pts)

        # Record junction gore discs at T/Y nodes
        for idx_end in (0, -1):
            p_end = pts[idx_end]
            jk = (int(round(p_end[0] * 2)), int(round(p_end[2] * 2)))
            if node_hits[jk] >= 3 and jk not in junction_done:
                junction_done.add(jk)
                m_deck.add_disc_cap_w(
                    p_end[0], p_end[1] - 0.005, p_end[2],
                    radius=max(4.4, half_w * 0.95),
                    thickness=girder_d * 0.85,
                    segs=10,
                    rgba_top=(0.24, 0.26, 0.29, 1.0),
                    rgba_side=(0.74, 0.76, 0.79, 1.0),
                    m_side=m_struct,
                )

        acc_len = 0.0
        pier_acc = 18.0  # start slightly offset from touchdown
        lamp_acc = 10.0
        post_acc = 0.0
        total_chain_len = sum(math.hypot(pts[k + 1][0] - pts[k][0], pts[k + 1][2] - pts[k][2]) for k in range(len(pts) - 1))

        for k in range(len(pts) - 1):
            p0, p1 = pts[k], pts[k + 1]
            ax0, y0_raw, az0, yg0, ow0 = float(p0[0]), float(p0[1]), float(p0[2]), float(p0[3]), int(p0[4])
            bx1, y1_raw, bz1, yg1, ow1 = float(p1[0]), float(p1[1]), float(p1[2]), float(p1[3]), int(p1[4])
            seg_len = math.hypot(bx1 - ax0, bz1 - az0)
            if seg_len < 0.3:
                continue

            # Subtle feather down (-3cm) only at very terminal touchdown edge to blend cleanly into ground road without Z-fighting
            y0 = (y0_raw - 0.03) if (k == 0 and ch.get("start_td")) else y0_raw
            y1 = (y1_raw - 0.03) if (k == len(pts) - 2 and ch.get("end_td")) else y1_raw

            tx0, tz0, rx0, rz0 = norms[k]
            tx1, tz1, rx1, rz1 = norms[k + 1]
            seg_tx, seg_tz = (bx1 - ax0) / seg_len, (bz1 - az0) / seg_len
            seg_rx, seg_rz = -seg_tz, seg_tx

            # Asphalt / Pedestrian Deck quad strip
            u0_v, u1_v = acc_len * 0.08, (acc_len + seg_len) * 0.08
            deck_col = (0.58, 0.56, 0.52, 1.0) if is_pedestrian else (0.26, 0.28, 0.31, 1.0)
            dl0 = (ax0 - rx0 * half_w, y0, az0 - rz0 * half_w)
            dr0 = (ax0 + rx0 * half_w, y0, az0 + rz0 * half_w)
            dr1 = (bx1 + rx1 * half_w, y1, bz1 + rz1 * half_w)
            dl1 = (bx1 - rx1 * half_w, y1, bz1 - rz1 * half_w)
            m_deck.add_quad_w(dl0, dr0, dr1, dl1, (0.0, u0_v), (1.0, u0_v), (1.0, u1_v), (0.0, u1_v), (0.0, 1.0, 0.0), deck_col)

            # Lane markings (unless pedestrian bridge)
            if not is_pedestrian and seg_len >= 1.5:
                if not hw_str.endswith("_link") and not is_dual_half and w_eff >= 12.0:
                    # Yellow double center line
                    for lo in (-0.18, 0.18):
                        m_mark.add_quad_w(
                            (ax0 + rx0 * (lo - 0.08), y0 + 0.035, az0 + rz0 * (lo - 0.08)),
                            (ax0 + rx0 * (lo + 0.08), y0 + 0.035, az0 + rz0 * (lo + 0.08)),
                            (bx1 + rx1 * (lo + 0.08), y1 + 0.035, bz1 + rz1 * (lo + 0.08)),
                            (bx1 + rx1 * (lo - 0.08), y1 + 0.035, bz1 + rz1 * (lo - 0.08)),
                            expected_n=(0.0, 1.0, 0.0),
                            rgba=(0.96, 0.78, 0.16, 1.0),
                        )
                else:
                    # Subtle white dashed centerline or edge lines
                    for side in (-1.0, 1.0):
                        eo = side * (half_w - 0.75)
                        m_mark.add_quad_w(
                            (ax0 + rx0 * (eo - 0.07), y0 + 0.032, az0 + rz0 * (eo - 0.07)),
                            (ax0 + rx0 * (eo + 0.07), y0 + 0.032, az0 + rz0 * (eo + 0.07)),
                            (bx1 + rx1 * (eo + 0.07), y1 + 0.032, bz1 + rz1 * (eo + 0.07)),
                            (bx1 + rx1 * (eo - 0.07), y1 + 0.032, bz1 + rz1 * (eo - 0.07)),
                            expected_n=(0.0, 1.0, 0.0),
                            rgba=(0.92, 0.94, 0.96, 1.0),
                        )

            h0 = y0_raw - yg0
            h1 = y1_raw - yg1
            h_mid = 0.5 * (h0 + h1)
            ow_seg = bool(ow0 or ow1)
            ym = 0.5 * (y0_raw + y1_raw)
            ygm = 0.5 * (yg0 + yg1)
            xm, zm = 0.5 * (ax0 + bx1), 0.5 * (az0 + bz1)

            # Collect main river segments for Ba Son & Phu My tower placement
            if ow_seg and not hw_str.endswith("_link"):
                main_river_span_info.append((xm, ym, zm, seg_tx, seg_tz))

            # Substructure:
            # 1) Low approach ramp on land (< 3.4m): SOLID retaining abutment walls down to ground - 1.2m!
            if not ow_seg and h_mid < 3.4:
                if h_mid > 0.14 or k == 0 or k == len(pts) - 2:
                    yb0 = min(y0 - 0.25, yg0 - 1.15)
                    yb1 = min(y1 - 0.25, yg1 - 1.15)
                    wall_hw = half_w - 0.08
                    wcol = (0.70, 0.72, 0.74, 1.0)
                    # Left and right solid embankment walls
                    m_struct.add_quad_w(
                        (ax0 + rx0 * wall_hw, yb0, az0 + rz0 * wall_hw),
                        (bx1 + rx1 * wall_hw, yb1, bz1 + rz1 * wall_hw),
                        (bx1 + rx1 * wall_hw, y1 + 0.12, bz1 + rz1 * wall_hw),
                        (ax0 + rx0 * wall_hw, y0 + 0.12, az0 + rz0 * wall_hw),
                        (0, 0), (1, 0), (1, 0.4), (0, 0.4), (seg_rx, 0.0, seg_rz), wcol,
                    )
                    m_struct.add_quad_w(
                        (bx1 - rx1 * wall_hw, yb1, bz1 - rz1 * wall_hw),
                        (ax0 - rx0 * wall_hw, yb0, az0 - rz0 * wall_hw),
                        (ax0 - rx0 * wall_hw, y0 + 0.12, az0 - rz0 * wall_hw),
                        (bx1 - rx1 * wall_hw, y1 + 0.12, bz1 - rz1 * wall_hw),
                        (0, 0), (1, 0), (1, 0.4), (0, 0.4), (-seg_rx, 0.0, -seg_rz), wcol,
                    )
                    # Concrete sidewalk curbs top
                    for sv in (-1.0, 1.0):
                        in_w = wall_hw - 0.48
                        c0_o = (ax0 + rx0 * (sv * wall_hw), y0 + 0.12, az0 + rz0 * (sv * wall_hw))
                        c0_i = (ax0 + rx0 * (sv * in_w), y0 + 0.12, az0 + rz0 * (sv * in_w))
                        c1_i = (bx1 + rx1 * (sv * in_w), y1 + 0.12, bz1 + rz1 * (sv * in_w))
                        c1_o = (bx1 + rx1 * (sv * wall_hw), y1 + 0.12, bz1 + rz1 * (sv * wall_hw))
                        if sv > 0:
                            m_struct.add_quad_w(c0_i, c0_o, c1_o, c1_i, expected_n=(0, 1, 0), rgba=wcol)
                        else:
                            m_struct.add_quad_w(c0_o, c0_i, c1_i, c1_o, expected_n=(0, 1, 0), rgba=wcol)
            else:
                # 2) Elevated viaduct or river span: trapezoidal box girder + piers!
                tw = half_w - 0.12
                bw = max(2.2, half_w * 0.68)
                yb0 = y0 - girder_d
                yb1 = y1 - girder_d
                gcol = (0.78, 0.80, 0.82, 1.0)
                # Right & left sloped webs
                m_struct.add_quad_w(
                    (ax0 + rx0 * bw, yb0, az0 + rz0 * bw),
                    (bx1 + rx1 * bw, yb1, bz1 + rz1 * bw),
                    (bx1 + rx1 * tw, y1, bz1 + rz1 * tw),
                    (ax0 + rx0 * tw, y0, az0 + rz0 * tw),
                    (0, 0), (1, 0), (1, 0.35), (0, 0.35), (seg_rx, -0.35, seg_rz), gcol,
                )
                m_struct.add_quad_w(
                    (bx1 - rx1 * bw, yb1, bz1 - rz1 * bw),
                    (ax0 - rx0 * bw, yb0, az0 - rz0 * bw),
                    (ax0 - rx0 * tw, y0, az0 - rz0 * tw),
                    (bx1 - rx1 * tw, y1, bz1 - rz1 * tw),
                    (0, 0), (1, 0), (1, 0.35), (0, 0.35), (-seg_rx, -0.35, -seg_rz), gcol,
                )
                # Soffit bottom slab
                m_struct.add_quad_w(
                    (ax0 - rx0 * bw, yb0, az0 - rz0 * bw),
                    (bx1 - rx1 * bw, yb1, bz1 - rz1 * bw),
                    (bx1 + rx1 * bw, yb1, bz1 + rz1 * bw),
                    (ax0 + rx0 * bw, yb0, az0 + rz0 * bw),
                    (0, 0), (1, 0), (1, 1), (0, 1), (0, -1, 0), gcol,
                )

                # Bridge piers (keep clear of main cable-stayed navigation span for Ba Son & Phu My)
                pier_spacing = 54.0 if ow_seg else 30.0
                pier_acc += seg_len
                if pier_acc >= pier_spacing:
                    pier_acc = 0.0
                    skip_main_channel = (
                        (is_ba_son and math.hypot(xm - 1160.0, zm + 6.0) < 115.0)
                        or (is_phu_my and math.hypot(xm - 4980.0, zm - 3830.0) < 175.0)
                        or (is_mong and ow_seg)
                        or (is_anh_sao and ow_seg)
                    )
                    if not skip_main_channel and (ym - ygm) >= 2.2:
                        if ow_seg:
                            # River twin-column pier + crash-protection pile cap
                            p_base = -2.2
                            for sv in (-0.32, 0.32):
                                m_struct.add_cylinder_w(
                                    xm + seg_rx * (w_eff * sv), p_base, zm + seg_rz * (w_eff * sv),
                                    ym - girder_d + 0.15, 1.35, 1.15, segs=8, rgba=(0.74, 0.75, 0.77, 1.0),
                                )
                            m_struct.add_oriented_box_w(
                                xm, -0.6, zm, 4.4, 2.2, w_eff * 0.85, seg_tx, seg_tz, rgba=(0.68, 0.70, 0.72, 1.0),
                            )
                            m_struct.add_oriented_box_w(
                                xm, ym - girder_d - 0.9, zm, 2.8, 1.15, w_eff * 0.82, seg_tx, seg_tz, rgba=(0.78, 0.80, 0.82, 1.0),
                            )
                        else:
                            # Urban land T-pier (keeps ground streets underneath completely clear!)
                            g_bot = ygm - 1.0
                            col_w = 1.6 if not is_dual_half else 1.3
                            m_struct.add_oriented_box_w(
                                xm, g_bot, zm, col_w * 1.35, (ym - girder_d) - g_bot + 0.1, col_w, seg_tx, seg_tz, rgba=(0.74, 0.76, 0.78, 1.0),
                            )
                            m_struct.add_oriented_box_w(
                                xm, ym - girder_d - 0.75, zm, 2.2, 0.95, w_eff * 0.78, seg_tx, seg_tz, rgba=(0.78, 0.80, 0.82, 1.0),
                            )

            # Continuous side safety barriers + steel guardrails + median divider
            r_col = (0.18, 0.56, 0.48, 1.0) if is_mong else (0.76, 0.80, 0.84, 1.0)
            post_acc += seg_len
            do_post = post_acc >= 16.0
            if do_post:
                post_acc = 0.0
            for sv in (-1.0, 1.0):
                ro = sv * (half_w - 0.22)
                p_ra = (ax0 + rx0 * ro, y0, az0 + rz0 * ro)
                p_rb = (bx1 + rx1 * ro, y1, bz1 + rz1 * ro)
                # Concrete curb (low quad wall)
                m_rail.add_quad_w(
                    (p_ra[0], p_ra[1], p_ra[2]),
                    (p_rb[0], p_rb[1], p_rb[2]),
                    (p_rb[0], p_rb[1] + 0.42, p_rb[2]),
                    (p_ra[0], p_ra[1] + 0.42, p_ra[2]),
                    expected_n=(seg_rx * sv, 0.2, seg_rz * sv), rgba=(0.82, 0.84, 0.86, 1.0),
                )
                # Top steel handrail bar
                m_rail.add_prism_beam_w(
                    (p_ra[0], p_ra[1] + 1.05, p_ra[2]),
                    (p_rb[0], p_rb[1] + 1.05, p_rb[2]),
                    0.075, segs=4, rgba=r_col,
                )
                if do_post:
                    m_rail.add_oriented_box_w(p_ra[0], p_ra[1] + 0.40, p_ra[2], 0.11, 0.65, 0.11, seg_tx, seg_tz, rgba=r_col)

            # Center median barrier for single dual-way wide decks
            if not is_pedestrian and not is_dual_half and not hw_str.endswith("_link") and w_eff >= 12.5:
                m_rail.add_quad_w(
                    (ax0, y0, az0), (bx1, y1, bz1), (bx1, y1 + 0.68, bz1), (ax0, y0 + 0.68, az0),
                    expected_n=(seg_rx, 0.3, seg_rz), rgba=(0.84, 0.85, 0.86, 1.0),
                )

            # Streetlights along bridge + Starlight LED water curtain
            lamp_acc += seg_len
            if is_anh_sao and lamp_acc >= 9.0:
                lamp_acc = 0.0
                for sv in (-1.0, 1.0):
                    # Side water-spray LED strips + starlight arches
                    m_lamps.add_oriented_box_w(
                        xm + seg_rx * (sv * (half_w + 0.15)), ym - 0.15, zm + seg_rz * (sv * (half_w + 0.15)),
                        3.5, 0.28, 0.28, seg_tx, seg_tz, rgba=(0.45, 0.88, 1.0, 1.0),
                    )
                if ow_seg:
                    m_lamps.add_prism_beam_w((xm - seg_rx * half_w, ym, zm - seg_rz * half_w), (xm, ym + 4.8, zm), 0.14, segs=5, rgba=(0.75, 0.92, 1.0, 1.0))
                    m_lamps.add_prism_beam_w((xm + seg_rx * half_w, ym, zm + seg_rz * half_w), (xm, ym + 4.8, zm), 0.14, segs=5, rgba=(0.75, 0.92, 1.0, 1.0))
            elif not is_anh_sao and lamp_acc >= 32.0:
                lamp_acc = 0.0
                for sv in ((-1.0, 1.0) if not is_dual_half else (1.0,)):
                    lo = sv * (half_w - 0.35)
                    lx, lz = xm + seg_rx * lo, zm + seg_rz * lo
                    pole_h = 4.2 if is_mong else 6.4
                    m_rail.add_oriented_box_w(lx, ym + 0.35, lz, 0.18, pole_h, 0.18, seg_tx, seg_tz, rgba=(0.72, 0.76, 0.80, 1.0))
                    m_lamps.add_oriented_box_w(lx - seg_rx * (sv * 1.1), ym + pole_h + 0.25, lz - seg_rz * (sv * 1.1), 0.55, 0.24, 0.95, seg_tx, seg_tz, rgba=(1.0, 0.92, 0.65, 1.0))

            acc_len += seg_len

    # ==========================================================================
    # Signature Bridge Superstructures (aligned with actual GIS river crossings)
    # ==========================================================================
    extra_meta: dict[str, Any] = {}

    if is_ba_son and main_river_span_info:
        # Locate center of Saigon River crossing on Cau Ba Son
        pts_arr = np.array([[p[0], p[1], p[2]] for p in main_river_span_info], dtype=np.float64)
        mean_tx = float(np.median([p[3] for p in main_river_span_info]))
        mean_tz = float(np.median([p[4] for p in main_river_span_info]))
        tl = max(1e-6, math.hypot(mean_tx, mean_tz))
        utx, utz = mean_tx / tl, mean_tz / tl
        urx, urz = -utz, utx
        # Orient axis from Q1 toward Thu Thiem (+X direction)
        if utx < 0:
            utx, utz = -utx, -utz
            urx, urz = -utz, utx

        rc_x, rc_y, rc_z = float(pts_arr[:, 0].mean()), float(pts_arr[:, 1].max()), float(pts_arr[:, 2].mean())
        # Tower stands near Thu Thiem side of center span (~42m east of mid river) leaning slightly toward Thu Thiem
        tow_x = rc_x + utx * 38.0
        tow_z = rc_z + utz * 38.0
        tow_h = 113.0
        lean_x = tow_x + utx * 16.0
        lean_z = tow_z + utz * 16.0

        # Measure full outer lateral width across both carriageways near tower
        proj_r = [(p[0] - tow_x) * urx + (p[2] - tow_z) * urz for p in main_river_span_info]
        outer_r = max(16.5, max(abs(min(proj_r)), abs(max(proj_r))) + 8.5)

        # River fender base + twin leaning dragon-head A-frame tower legs straddling OUTSIDE roadways
        m_struct.add_oriented_box_w(tow_x, -2.0, tow_z, 18.0, 5.2, outer_r * 2.35, utx, utz, rgba=(0.74, 0.76, 0.78, 1.0))
        for sv in (-1.0, 1.0):
            leg_bot = (tow_x + urx * (sv * outer_r), 2.5, tow_z + urz * (sv * outer_r))
            leg_top = (lean_x + urx * (sv * 2.2), tow_h - 4.0, lean_z + urz * (sv * 2.2))
            m_struct.add_prism_beam_w(leg_bot, leg_top, 2.3, segs=6, rgba=(0.92, 0.93, 0.94, 1.0))
        # Spire head + crossbeams + LED crown
        m_struct.add_oriented_box_w(lean_x, tow_h - 6.0, lean_z, 5.8, 6.5, 5.8, utx, utz, rgba=(0.94, 0.95, 0.96, 1.0))
        m_lamps.add_oriented_box_w(lean_x, tow_h - 3.2, lean_z, 6.1, 1.8, 6.1, utx, utz, rgba=(1.0, 0.90, 0.55, 1.0))
        # Lower & upper crossbeams clearing roadway
        m_struct.add_oriented_box_w(tow_x + utx * 2.5, rc_y - 3.0, tow_z + utz * 2.5, 5.5, 2.6, outer_r * 2.15, utx, utz, rgba=(0.86, 0.88, 0.90, 1.0))
        mid_cross_x = 0.35 * tow_x + 0.65 * lean_x
        mid_cross_z = 0.35 * tow_z + 0.65 * lean_z
        m_struct.add_oriented_box_w(mid_cross_x, tow_h * 0.65, mid_cross_z, 3.8, 3.2, outer_r * 0.95, utx, utz, rgba=(0.90, 0.92, 0.94, 1.0))

        # 56 asymmetric stay cables anchored cleanly to outer edges of bridge decks
        for ci in range(1, 15):
            anchor_h = 62.0 + (tow_h - 68.0) * (ci / 14.0)
            frac_t = (anchor_h - 2.5) / (tow_h - 6.5)
            cx_top = tow_x + (lean_x - tow_x) * frac_t
            cz_top = tow_z + (lean_z - tow_z) * frac_t
            for side_u, count_scale in ((-1.0, 12.5), (1.0, 9.0)):
                du = side_u * (16.0 + ci * count_scale)
                ax_d = tow_x + utx * du
                az_d = tow_z + utz * du
                # Sample actual deck Y nearest (ax_d, az_d)
                best_y = rc_y
                best_d2 = 1e12
                for px, py, pz, _, _ in main_river_span_info:
                    d2 = (px - ax_d) ** 2 + (pz - az_d) ** 2
                    if d2 < best_d2:
                        best_d2 = d2
                        best_y = py
                if best_d2 > 2200.0:
                    continue
                for sv in (-1.0, 1.0):
                    p_top = (cx_top + urx * (sv * (2.2 + 0.6 * (1.0 - frac_t) * outer_r * 0.35)), anchor_h, cz_top + urz * (sv * (2.2 + 0.6 * (1.0 - frac_t) * outer_r * 0.35)))
                    p_anc = (ax_d + urx * (sv * (outer_r - 2.4)), best_y + 0.4, az_d + urz * (sv * (outer_r - 2.4)))
                    m_rail.add_prism_beam_w(p_top, p_anc, 0.15, segs=4, rgba=(0.92, 0.94, 0.96, 1.0))

        extra_meta["beacon_top"] = [round(lean_x, 1), round(tow_h + 4.0, 1), round(lean_z, 1)]

    elif is_phu_my and main_river_span_info:
        near_river = [p for p in main_river_span_info if math.hypot(p[0] - 4980.0, p[2] - 3830.0) < 420.0] or main_river_span_info
        pts_arr = np.array([[p[0], p[1], p[2]] for p in near_river], dtype=np.float64)
        mean_tx = float(np.median([p[3] for p in near_river]))
        mean_tz = float(np.median([p[4] for p in near_river]))
        tl = max(1e-6, math.hypot(mean_tx, mean_tz))
        utx, utz = mean_tx / tl, mean_tz / tl
        urx, urz = -utz, utx
        rc_x, rc_y, rc_z = float(pts_arr[:, 0].mean()), float(pts_arr[:, 1].max()), float(pts_arr[:, 2].mean())
        proj_r = [(p[0] - rc_x) * urx + (p[2] - rc_z) * urz for p in near_river]
        outer_r = max(18.5, max(abs(min(proj_r)), abs(max(proj_r))) + 8.0)

        py_h = 145.0
        beacons = []
        for s_py in (-1.0, 1.0):
            px = rc_x + utx * (s_py * 185.0)
            pz = rc_z + utz * (s_py * 185.0)
            m_struct.add_oriented_box_w(px, -2.5, pz, 14.0, 5.5, outer_r * 2.35, utx, utz, rgba=(0.74, 0.76, 0.78, 1.0))
            for sv in (-1.0, 1.0):
                lx = px + urx * (sv * outer_r)
                lz = pz + urz * (sv * outer_r)
                m_struct.add_oriented_box_w(lx, 0.0, lz, 4.8, py_h, 4.2, utx, utz, rgba=(0.90, 0.91, 0.92, 1.0))
                m_lamps.add_oriented_box_w(lx, py_h - 3.0, lz, 5.0, 2.2, 4.4, utx, utz, rgba=(1.0, 0.85, 0.45, 1.0))
            m_struct.add_oriented_box_w(px, rc_y - 3.2, pz, 4.2, 2.8, outer_r * 2.15, utx, utz, rgba=(0.88, 0.90, 0.92, 1.0))
            m_struct.add_oriented_box_w(px, py_h * 0.66, pz, 3.6, 3.4, outer_r * 2.10, utx, utz, rgba=(0.90, 0.91, 0.92, 1.0))
            m_struct.add_oriented_box_w(px, py_h * 0.90, pz, 3.2, 3.2, outer_r * 2.05, utx, utz, rgba=(0.90, 0.91, 0.92, 1.0))
            beacons.append([round(px, 1), round(py_h + 3.0, 1), round(pz, 1)])

            for ci in range(1, 13):
                ah = py_h * (0.68 + 0.27 * (ci / 12.0))
                for side_u in (-1.0, 1.0):
                    du = side_u * (18.0 + ci * 12.0)
                    ax_d = px + utx * du
                    az_d = pz + utz * du
                    best_y = rc_y
                    best_d2 = 1e12
                    for qx, qy, qz, _, _ in near_river:
                        d2 = (qx - ax_d) ** 2 + (qz - az_d) ** 2
                        if d2 < best_d2:
                            best_d2 = d2
                            best_y = qy
                    if best_d2 > 3600.0:
                        continue
                    for sv in (-1.0, 1.0):
                        p_top = (px + urx * (sv * (outer_r - 1.0)), ah, pz + urz * (sv * (outer_r - 1.0)))
                        p_anc = (ax_d + urx * (sv * (outer_r - 2.6)), best_y + 0.4, az_d + urz * (sv * (outer_r - 2.6)))
                        m_rail.add_prism_beam_w(p_top, p_anc, 0.16, segs=4, rgba=(0.92, 0.94, 0.96, 1.0))
        extra_meta["beacons"] = beacons

    elif is_mong and chains:
        # Iconic 1894 teal riveted steel arch truss over Ben Nghe Canal + granite gateway piers at ends
        pts = chains[0]["pts"]
        # Use portion spanning canal & approaches (~90% of bridge)
        n_tr = min(22, len(pts) - 1)
        s0_i = max(1, int(len(pts) * 0.12))
        s1_i = min(len(pts) - 1, int(len(pts) * 0.88))
        hw_m = 3.15
        norms_m = _compute_chain_normals(pts)
        for k in range(s0_i, s1_i):
            a, b = pts[k], pts[k + 1]
            _, _, rx0, rz0 = norms_m[k]
            _, _, rx1, rz1 = norms_m[k + 1]
            f0 = (k - s0_i) / max(1, s1_i - s0_i)
            f1 = (k + 1 - s0_i) / max(1, s1_i - s0_i)
            ya_top = a[1] + 1.2 + 5.8 * math.sin(f0 * math.pi)
            yb_top = b[1] + 1.2 + 5.8 * math.sin(f1 * math.pi)
            for sv in (-1.0, 1.0):
                p_bot_a = (a[0] + rx0 * sv * hw_m, a[1], a[2] + rz0 * sv * hw_m)
                p_top_a = (a[0] + rx0 * sv * hw_m, ya_top, a[2] + rz0 * sv * hw_m)
                p_bot_b = (b[0] + rx1 * sv * hw_m, b[1], b[2] + rz1 * sv * hw_m)
                p_top_b = (b[0] + rx1 * sv * hw_m, yb_top, b[2] + rz1 * sv * hw_m)
                teal = (0.16, 0.56, 0.48, 1.0)
                m_rail.add_prism_beam_w(p_top_a, p_top_b, 0.22, segs=6, rgba=teal)
                m_rail.add_prism_beam_w(p_bot_a, p_top_a, 0.16, segs=5, rgba=teal)
                m_rail.add_prism_beam_w(p_bot_a, p_top_b, 0.11, segs=4, rgba=teal)
                m_rail.add_prism_beam_w(p_top_a, p_bot_b, 0.11, segs=4, rgba=teal)

    elif is_anh_sao and chains:
        # Moon & Sun landmark plazas at two ends of Starlight Bridge
        pts = chains[0]["pts"]
        p_sun = pts[0]
        p_moon = pts[-1]
        # Sun Plaza tower & circular pedestal on East bank (raised +0.24m to clear park roads cleanly)
        m_struct.add_disc_cap_w(p_sun[0], p_sun[1] + 0.24, p_sun[2], radius=14.0, thickness=1.6, segs=16, rgba_top=(0.82, 0.80, 0.74, 1.0), rgba_side=(0.74, 0.72, 0.68, 1.0))
        m_lamps.add_cylinder_w(p_sun[0], p_sun[1] + 0.24, p_sun[2], p_sun[1] + 12.2, 1.2, 0.45, segs=8, rgba=(1.0, 0.86, 0.42, 1.0))
        # Moon Plaza crescent arch & circular terrace on West bank (raised +0.24m)
        m_struct.add_disc_cap_w(p_moon[0], p_moon[1] + 0.24, p_moon[2], radius=14.0, thickness=1.6, segs=16, rgba_top=(0.80, 0.82, 0.86, 1.0), rgba_side=(0.72, 0.74, 0.78, 1.0))
        m_lamps.add_prism_beam_w((p_moon[0] - 5.5, p_moon[1] + 0.2, p_moon[2] - 4.0), (p_moon[0], p_moon[1] + 8.7, p_moon[2]), 0.35, segs=6, rgba=(0.70, 0.90, 1.0, 1.0))
        m_lamps.add_prism_beam_w((p_moon[0] + 5.5, p_moon[1] + 0.2, p_moon[2] + 4.0), (p_moon[0], p_moon[1] + 8.7, p_moon[2]), 0.35, segs=6, rgba=(0.70, 0.90, 1.0, 1.0))

    materials = [
        {"name": "MAT_BRIDGE_ROAD_ASPHALT", "pbrMetallicRoughness": {"baseColorFactor": [0.95, 0.95, 0.98, 1.0], "metallicFactor": 0.04, "roughnessFactor": 0.88}},
        {"name": "MAT_BRIDGE_MARKINGS", "pbrMetallicRoughness": {"baseColorFactor": [1.0, 1.0, 1.0, 1.0], "metallicFactor": 0.05, "roughnessFactor": 0.55}},
        {"name": "MAT_BRIDGE_CONCRETE", "pbrMetallicRoughness": {"baseColorFactor": [0.92, 0.92, 0.92, 1.0], "metallicFactor": 0.06, "roughnessFactor": 0.84}},
        {"name": "MAT_BRIDGE_STEEL", "pbrMetallicRoughness": {"baseColorFactor": [0.95, 0.96, 0.98, 1.0], "metallicFactor": 0.72, "roughnessFactor": 0.36}},
        {"name": "MAT_BRIDGE_NIGHT_LIGHTS", "pbrMetallicRoughness": {"baseColorFactor": [1.0, 0.92, 0.72, 1.0], "metallicFactor": 0.2, "roughnessFactor": 0.30}, "emissiveFactor": [1.0, 0.88, 0.58] if not is_anh_sao else [0.55, 0.88, 1.0]},
    ]
    specs = [
        ("BRIDGE_DECK_ASPHALT", m_deck, 0),
        ("BRIDGE_MARKINGS", m_mark, 1),
        ("BRIDGE_PIERS_GIRDERS_ABUTMENTS", m_struct, 2),
        ("BRIDGE_RAILINGS_CABLES", m_rail, 3),
        ("BRIDGE_NIGHT_LIGHTS", m_lamps, 4),
    ]
    _export_hero_bridge_glb(out_raw_glb, specs, materials)

    # Calculate world-space height & tris stats
    max_y = max((max(p[1] for p in c["pts"]) for c in chains), default=12.0)
    tris = sum(len(mb.idx) // 3 for _, mb, _ in specs)
    return {
        "id": lid,
        "anchor_x": round(ax, 3),
        "anchor_z": round(az, 3),
        "max_y_m": round(max_y, 2),
        "tris": tris,
        "extra": extra_meta,
    }


def main() -> int:
    if not GRAPH_JSON.exists():
        raise FileNotFoundError(f"Missing global bridge graph: {GRAPH_JSON}")
    graph = json.loads(GRAPH_JSON.read_text(encoding="utf-8"))
    hero_bridges: dict[str, list[dict[str, Any]]] = graph["hero_bridges"]

    RAW_STAGE_DIR.mkdir(parents=True, exist_ok=True)
    ASSETS_LM_DIR.mkdir(parents=True, exist_ok=True)

    meta_results: dict[str, Any] = {}
    draco_jobs: list[dict[str, Any]] = []

    for lid in sorted(hero_bridges.keys()):
        raw_p = RAW_STAGE_DIR / f"{lid}.glb"
        res = build_one_hero_bridge(lid, hero_bridges[lid], raw_p)
        out_p = ASSETS_LM_DIR / f"{lid}.glb"
        shutil.copy2(raw_p, out_p)
        san = sfd.sanitize_microblock_glb(out_p)
        res["raw_kb"] = round(raw_p.stat().st_size / 1024.0, 1)
        res["flipped_sanitized"] = int(san.get("flipped_tris", 0))
        meta_results[lid] = res
        draco_jobs.append({"filePath": str(out_p), "kind": "landmark", "force": True})

    # Batch Draco compress all 12 hero bridges
    jobs_file = RAW_STAGE_DIR / "hero_bridges_draco_jobs.json"
    jobs_file.write_text(json.dumps(draco_jobs, ensure_ascii=False, indent=2), encoding="utf-8")
    env = dict(os.environ)
    env["HCMC_TOOLS_NODE_MODULES"] = TOOLS_NODE_MODULES
    env["NODE_OPTIONS"] = "--max-old-space-size=1024"
    cp = subprocess.run(["node", str(DRACO_WORKER), str(jobs_file)], env=env, capture_output=True, text=True)
    if cp.returncode != 0:
        raise RuntimeError(f"Draco failed:\n{cp.stdout}\n{cp.stderr}")

    tot_kb = 0.0
    for lid, res in sorted(meta_results.items()):
        out_p = ASSETS_LM_DIR / f"{lid}.glb"
        ok, note = sfd.is_valid_glb(out_p)
        sz_b = out_p.stat().st_size
        res["draco_bytes"] = sz_b
        res["draco_kb"] = round(sz_b / 1024.0, 1)
        res["valid"] = ok
        tot_kb += res["draco_kb"]
        print(
            f"[HERO BRIDGE] {lid:20s} anchor=({res['anchor_x']:7.1f},{res['anchor_z']:7.1f}) "
            f"tris={res['tris']:6d} raw={res['raw_kb']:6.1f}KB -> draco={res['draco_kb']:5.1f}KB valid={ok}",
            flush=True,
        )
        if not ok:
            raise RuntimeError(f"Invalid GLB {lid}: {note}")

    print(f"[HERO BRIDGES TOTAL] 12 bridges = {tot_kb/1024.0:.2f} MB", flush=True)

    # Update api/world-index.json cleanly (world-space anchors, rotation_y=0.0, ground_y=0.0, plinth_offset=0.0)
    wi = json.loads(WORLD_INDEX_PATH.read_text(encoding="utf-8"))
    for lm in wi.get("landmarks", []):
        lid = lm.get("id")
        if lid in meta_results:
            r = meta_results[lid]
            lm["x"] = r["anchor_x"]
            lm["z"] = r["anchor_z"]
            lm["ground_y"] = 0.0
            lm["plinth_offset"] = 0.0
            lm["rotation_y"] = 0.0
            lm["scale_xz"] = 1.0
            lm["cutout_radius_m"] = 0.0
            if lid not in ("cau_ba_son", "cau_phu_my"):
                lm["height_m"] = max(12.0, r["max_y_m"] + 4.0)
    for asset in wi.get("landmarks_assets", []):
        nm = str(asset.get("name", ""))
        lid = nm.replace(".glb", "")
        if lid in meta_results:
            asset["size"] = meta_results[lid]["draco_bytes"]
    WORLD_INDEX_PATH.write_text(json.dumps(wi, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    # Also keep LANDMARKS_MASTER_REGISTRY.json synced if present
    if REG_PATH.exists():
        reg = json.loads(REG_PATH.read_text(encoding="utf-8"))
        for lm in reg.get("landmarks", []):
            lid = lm.get("id")
            if lid in meta_results:
                r = meta_results[lid]
                lm["x"] = r["anchor_x"]
                lm["z"] = r["anchor_z"]
                lm["ground_y"] = 0.0
                lm["plinth_offset"] = 0.0
                lm["rotation_y"] = 0.0
                lm["scale_xz"] = 1.0
                lm["cutout_radius_m"] = 0.0
        REG_PATH.write_text(json.dumps(reg, ensure_ascii=False, indent=2), encoding="utf-8")

    META_OUT_JSON.write_text(json.dumps(meta_results, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

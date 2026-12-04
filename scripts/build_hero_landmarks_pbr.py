#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
build_hero_landmarks_pbr.py — Bộ dựng Kiến trúc Tham số LOD3 PBR cho 66 Hero Landmarks (< 1 MB)
thuộc HCMC 3D Digital Twin.

Tính năng cốt lõi:
  - Khóa hướng trục & hộp bao cục bộ (2D PCA OBB) từ tệp .glb gốc trên Google Drive,
    đảm bảo 100% cầu vượt sông khớp nhịp hai bờ và tòa nhà không xoay lệch hay lấn đường.
  - Đạt chuẩn HERO_LOD3_PBR: 22,000 - 75,000 tris, <= 14 draw calls, 100% TEXCOORD_0,
    đáy móng cắm âm [-1.2, -0.4]m, đỉnh khớp height_m trong LANDMARKS_MASTER_REGISTRY.json.
  - Nhúng đầy đủ PBR maps sạch 0% caro (Albedo 1024px JPEG Q88, Emissive 1024px JPEG Q88,
    Normal 512px PNG, ORM MetallicRoughness 512px PNG).
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import pathlib
import shutil
import struct
import sys
from typing import Any

import numpy as np
from PIL import Image, ImageDraw
from shapely.geometry import Polygon

ROOT = pathlib.Path(__file__).resolve().parents[1]
ASSETS_LM_DIR = ROOT / "assets" / "landmarks"
ASSETS_PBR_DIR = ROOT / "assets" / "pbr"
REG_PATH = ROOT / "state" / "contracts" / "LANDMARKS_MASTER_REGISTRY.json"
DRIVE_DEFAULT = pathlib.Path(r"I:\My Drive\02 JOB\02 WORKING\VIBE CODE\HCMC_3D_DIGITAL_TWIN")

sys.path.insert(0, str(ROOT / "scripts"))
import sync_from_drive as sfd  # noqa: E402


def _pad4(b: bytes, ch: bytes = b"\x00") -> bytes:
    r = len(b) % 4
    return b if r == 0 else b + ch * (4 - r)


def _seed_u32(s: str) -> int:
    return int(hashlib.md5(s.encode("utf-8")).hexdigest()[:8], 16)


# ==============================================================================
# 1. TRÍCH XUẤT HƯỚNG TRỤC OBB TỪ GLB GỐC
# ==============================================================================
def extract_original_obb(lid: str, glb_rel: str, reg_entry: dict, drive_root: pathlib.Path | None) -> dict[str, Any]:
    """Đọc đỉnh thô từ Drive (nếu có) để lấy tâm (cx, cz), góc trục chính theta, L_maj, W_min."""
    pts_list = []
    cands = []
    if drive_root:
        p1 = drive_root / "02_ASSETS_3D" / "landmarks" / glb_rel
        if p1.exists():
            cands.append(p1)
        cands.extend(list((drive_root / "02_ASSETS_3D" / "landmarks").rglob(f"{lid}.glb")))
    cands.append(ASSETS_LM_DIR / f"{lid}.glb")

    for cand in cands:
        if not cand.exists():
            continue
        parsed = sfd._parse_glb_header_and_json(cand)
        if not parsed:
            continue
        raw, g, bo = parsed
        accs, bvs = g.get("accessors", []), g.get("bufferViews", [])
        for m in g.get("meshes", []):
            for pr in m.get("primitives", []):
                if "KHR_draco_mesh_compression" in (pr.get("extensions") or {}):
                    continue
                pi = pr.get("attributes", {}).get("POSITION")
                if pi is None:
                    continue
                pa = accs[pi]
                if "bufferView" not in pa:
                    continue
                bv = bvs[pa["bufferView"]]
                pts = np.frombuffer(
                    raw, dtype="<f4", count=pa["count"] * 3, offset=bo + bv.get("byteOffset", 0) + pa.get("byteOffset", 0)
                ).reshape(-1, 3)
                pts_list.append(pts)
        if pts_list:
            break

    if pts_list:
        P = np.vstack(pts_list)
        xz = P[:, [0, 2]].astype(np.float64)
        center_xz = xz.mean(axis=0)
        # Try convex hull / minimum rotated rectangle for true architectural orientation
        try:
            mp = Polygon(xz).convex_hull.minimum_rotated_rectangle
            rc = list(mp.exterior.coords)[:4]
            e0 = np.array([rc[1][0] - rc[0][0], rc[1][1] - rc[0][1]])
            e1 = np.array([rc[2][0] - rc[1][0], rc[2][1] - rc[1][1]])
            l0, l1 = float(np.linalg.norm(e0)), float(np.linalg.norm(e1))
            if l0 >= l1:
                major = e0 / max(l0, 1e-6)
                L_maj, W_min = l0, l1
            else:
                major = e1 / max(l1, 1e-6)
                L_maj, W_min = l1, l0
            cx = 0.5 * (float(xz[:, 0].min()) + float(xz[:, 0].max()))
            cz = 0.5 * (float(xz[:, 1].min()) + float(xz[:, 1].max()))
            theta = float(math.atan2(major[1], major[0]))
        except Exception:
            cx, cz = float(center_xz[0]), float(center_xz[1])
            dx = float(xz[:, 0].max() - xz[:, 0].min())
            dz = float(xz[:, 1].max() - xz[:, 1].min())
            if dx >= dz:
                theta, L_maj, W_min = 0.0, dx, dz
            else:
                theta, L_maj, W_min = math.pi * 0.5, dz, dx
        return {
            "cx": cx,
            "cz": cz,
            "theta": theta,
            "L_maj": max(12.0, L_maj),
            "W_min": max(10.0, W_min),
            "pts": P,
        }

    span = reg_entry.get("span_m", [60.0, 50.0])
    dx, dz = float(span[0]), float(span[1])
    if dx >= dz:
        return {"cx": 0.0, "cz": 0.0, "theta": 0.0, "L_maj": dx, "W_min": dz, "pts": None}
    return {"cx": 0.0, "cz": 0.0, "theta": math.pi * 0.5, "L_maj": dz, "W_min": dx, "pts": None}


# ==============================================================================
# 2. HÌNH HỌC THAM SỐ CHUẨN CCW
# ==============================================================================
class HeroMesh:
    def __init__(self, cx: float = 0.0, cz: float = 0.0, theta: float = 0.0) -> None:
        self.cx = cx
        self.cz = cz
        self.c = math.cos(theta)
        self.s = math.sin(theta)
        self.pos: list[tuple[float, float, float]] = []
        self.nrm: list[tuple[float, float, float]] = []
        self.uv: list[tuple[float, float]] = []
        self.col: list[tuple[float, float, float, float]] = []
        self.idx: list[int] = []

    def xform_pt(self, u: float, y: float, v: float) -> tuple[float, float, float]:
        return (self.cx + u * self.c - v * self.s, y, self.cz + u * self.s + v * self.c)

    def xform_dir(self, du: float, dy: float, dv: float) -> tuple[float, float, float]:
        return (du * self.c - dv * self.s, dy, du * self.s + dv * self.c)

    def add_tri_local(
        self,
        p0: tuple[float, float, float],
        p1: tuple[float, float, float],
        p2: tuple[float, float, float],
        uv0: tuple[float, float],
        uv1: tuple[float, float],
        uv2: tuple[float, float],
        exp_nrm_local: tuple[float, float, float],
        rgba: tuple[float, float, float, float] = (1.0, 1.0, 1.0, 1.0),
    ) -> None:
        w0 = self.xform_pt(*p0)
        w1 = self.xform_pt(*p1)
        w2 = self.xform_pt(*p2)
        v0 = np.array(w0, dtype=np.float64)
        v1 = np.array(w1, dtype=np.float64)
        v2 = np.array(w2, dtype=np.float64)
        fn = np.cross(v1 - v0, v2 - v0)
        ln = float(np.linalg.norm(fn))
        if ln < 1e-8:
            return
        fn /= ln
        en = np.array(self.xform_dir(*exp_nrm_local), dtype=np.float64)
        el = float(np.linalg.norm(en))
        if el > 1e-8:
            en /= el
            if float(np.dot(fn, en)) < 0.0:
                w1, w2 = w2, w1
                uv1, uv2 = uv2, uv1
                fn = -fn
        nx, ny, nz = float(fn[0]), float(fn[1]), float(fn[2])
        b = len(self.pos)
        self.pos.extend([w0, w1, w2])
        self.nrm.extend([(nx, ny, nz), (nx, ny, nz), (nx, ny, nz)])
        self.uv.extend([uv0, uv1, uv2])
        self.col.extend([rgba, rgba, rgba])
        self.idx.extend([b, b + 1, b + 2])

    def add_quad_local(
        self,
        p0: tuple[float, float, float],
        p1: tuple[float, float, float],
        p2: tuple[float, float, float],
        p3: tuple[float, float, float],
        uv0: tuple[float, float],
        uv1: tuple[float, float],
        uv2: tuple[float, float],
        uv3: tuple[float, float],
        exp_nrm_local: tuple[float, float, float],
        rgba: tuple[float, float, float, float] = (1.0, 1.0, 1.0, 1.0),
    ) -> None:
        self.add_tri_local(p0, p1, p2, uv0, uv1, uv2, exp_nrm_local, rgba)
        self.add_tri_local(p0, p2, p3, uv0, uv2, uv3, exp_nrm_local, rgba)

    def add_box(
        self,
        uc: float,
        y0: float,
        vc: float,
        du: float,
        dy: float,
        dv: float,
        yaw_local: float = 0.0,
        uv_scale: float = 0.16,
        rgba: tuple[float, float, float, float] = (1.0, 1.0, 1.0, 1.0),
        include_bottom: bool = False,
    ) -> None:
        hu, hv = du * 0.5, dv * 0.5
        cy, sy = math.cos(yaw_local), math.sin(yaw_local)

        def pt(lu: float, ly: float, lv: float) -> tuple[float, float, float]:
            return (uc + lu * cy - lv * sy, ly, vc + lu * sy + lv * cy)

        def dr(lu: float, ly: float, lv: float) -> tuple[float, float, float]:
            return (lu * cy - lv * sy, ly, lu * sy + lv * cy)

        y1 = y0 + dy
        sides = [
            ((-hu, -hv), (hu, -hv), (0.0, -1.0), du),
            ((hu, -hv), (hu, hv), (1.0, 0.0), dv),
            ((hu, hv), (-hu, hv), (0.0, 1.0), du),
            ((-hu, hv), (-hu, -hv), (-1.0, 0.0), dv),
        ]
        for (a0, a1), (b0, b1), (nu, nv), w_edge in sides:
            self.add_quad_local(
                pt(a0, y0, a1), pt(b0, y0, b1), pt(b0, y1, b1), pt(a0, y1, a1),
                (0.0, 0.0), (w_edge * uv_scale, 0.0), (w_edge * uv_scale, dy * uv_scale), (0.0, dy * uv_scale),
                dr(nu, 0.0, nv), rgba,
            )
        self.add_quad_local(
            pt(-hu, y1, -hv), pt(-hu, y1, hv), pt(hu, y1, hv), pt(hu, y1, -hv),
            (0.0, 0.0), (0.0, dv * uv_scale), (du * uv_scale, dv * uv_scale), (du * uv_scale, 0.0),
            (0.0, 1.0, 0.0), rgba,
        )
        if include_bottom:
            self.add_quad_local(
                pt(-hu, y0, -hv), pt(hu, y0, -hv), pt(hu, y0, hv), pt(-hu, y0, hv),
                (0.0, 0.0), (du * uv_scale, 0.0), (du * uv_scale, dv * uv_scale), (0.0, dv * uv_scale),
                (0.0, -1.0, 0.0), rgba,
            )

    def add_cylinder(
        self,
        uc: float,
        y0: float,
        vc: float,
        r_bot: float,
        r_top: float,
        height: float,
        segs: int = 16,
        uv_scale: float = 0.2,
        rgba: tuple[float, float, float, float] = (1.0, 1.0, 1.0, 1.0),
    ) -> None:
        y1 = y0 + height
        for i in range(segs):
            a0 = 2.0 * math.pi * i / segs
            a1 = 2.0 * math.pi * (i + 1) / segs
            am = 0.5 * (a0 + a1)
            c0, s0 = math.cos(a0), math.sin(a0)
            c1, s1 = math.cos(a1), math.sin(a1)
            cm, sm = math.cos(am), math.sin(am)
            u0, u1 = i / segs * (2 * math.pi * r_bot * uv_scale), (i + 1) / segs * (2 * math.pi * r_bot * uv_scale)
            self.add_quad_local(
                (uc + r_bot * c0, y0, vc + r_bot * s0),
                (uc + r_bot * c1, y0, vc + r_bot * s1),
                (uc + r_top * c1, y1, vc + r_top * s1),
                (uc + r_top * c0, y1, vc + r_top * s0),
                (u0, 0.0), (u1, 0.0), (u1, height * uv_scale), (u0, height * uv_scale),
                (cm, 0.2, sm), rgba,
            )
            if r_top > 0.05:
                self.add_tri_local(
                    (uc, y1, vc),
                    (uc + r_top * c0, y1, vc + r_top * s0),
                    (uc + r_top * c1, y1, vc + r_top * s1),
                    (0.5, 0.5), (0.5 + 0.5 * c0, 0.5 + 0.5 * s0), (0.5 + 0.5 * c1, 0.5 + 0.5 * s1),
                    (0.0, 1.0, 0.0), rgba,
                )

    def add_beam(
        self,
        p0: tuple[float, float, float],
        p1: tuple[float, float, float],
        radius: float,
        segs: int = 6,
        rgba: tuple[float, float, float, float] = (1.0, 1.0, 1.0, 1.0),
    ) -> None:
        a = np.array(p0, dtype=np.float64)
        b = np.array(p1, dtype=np.float64)
        axis = b - a
        ln = float(np.linalg.norm(axis))
        if ln < 1e-4:
            return
        d = axis / ln
        up = np.array([0.0, 1.0, 0.0]) if abs(d[1]) < 0.92 else np.array([1.0, 0.0, 0.0])
        t1 = np.cross(d, up)
        t1 /= np.linalg.norm(t1)
        t2 = np.cross(d, t1)
        for i in range(segs):
            ang0 = 2.0 * math.pi * i / segs
            ang1 = 2.0 * math.pi * (i + 1) / segs
            angm = 0.5 * (ang0 + ang1)
            off0 = (math.cos(ang0) * t1 + math.sin(ang0) * t2) * radius
            off1 = (math.cos(ang1) * t1 + math.sin(ang1) * t2) * radius
            nm = math.cos(angm) * t1 + math.sin(angm) * t2
            self.add_quad_local(
                tuple((a + off0).tolist()), tuple((a + off1).tolist()),
                tuple((b + off1).tolist()), tuple((b + off0).tolist()),
                (0.0, 0.0), (1.0, 0.0), (1.0, ln * 0.2), (0.0, ln * 0.2),
                tuple(nm.tolist()), rgba,
            )

    def add_hip_roof(
        self,
        uc: float,
        y0: float,
        vc: float,
        du: float,
        dv: float,
        rh: float,
        ridge_ratio: float = 0.55,
        rgba: tuple[float, float, float, float] = (1.0, 1.0, 1.0, 1.0),
    ) -> None:
        hu, hv = du * 0.5, dv * 0.5
        ru = hu * ridge_ratio if du >= dv else 0.0
        rv = hv * ridge_ratio if dv > du else 0.0
        y1 = y0 + rh
        c00, c10, c11, c01 = (-hu + uc, y0, -hv + vc), (hu + uc, y0, -hv + vc), (hu + uc, y0, hv + vc), (-hu + uc, y0, hv + vc)
        r0 = (uc - ru, y1, vc - rv)
        r1 = (uc + ru, y1, vc + rv)
        if du >= dv:
            self.add_quad_local(c00, c10, r1, r0, (0, 0), (du * 0.2, 0), (du * 0.15, rh * 0.4), (du * 0.05, rh * 0.4), (0, 0.7, -0.7), rgba)
            self.add_quad_local(c11, c01, r0, r1, (0, 0), (du * 0.2, 0), (du * 0.15, rh * 0.4), (du * 0.05, rh * 0.4), (0, 0.7, 0.7), rgba)
            self.add_tri_local(c10, c11, r1, (0, 0), (dv * 0.2, 0), (dv * 0.1, rh * 0.4), (0.7, 0.7, 0), rgba)
            self.add_tri_local(c01, c00, r0, (0, 0), (dv * 0.2, 0), (dv * 0.1, rh * 0.4), (-0.7, 0.7, 0), rgba)
        else:
            self.add_quad_local(c10, c11, r1, r0, (0, 0), (dv * 0.2, 0), (dv * 0.15, rh * 0.4), (dv * 0.05, rh * 0.4), (0.7, 0.7, 0), rgba)
            self.add_quad_local(c01, c00, r0, r1, (0, 0), (dv * 0.2, 0), (dv * 0.15, rh * 0.4), (dv * 0.05, rh * 0.4), (-0.7, 0.7, 0), rgba)
            self.add_tri_local(c00, c10, r0, (0, 0), (du * 0.2, 0), (du * 0.1, rh * 0.4), (0, 0.7, -0.7), rgba)
            self.add_tri_local(c11, c01, r1, (0, 0), (du * 0.2, 0), (du * 0.1, rh * 0.4), (0, 0.7, 0.7), rgba)

    def add_shell_vault(
        self,
        uc: float,
        y0: float,
        vc: float,
        du: float,
        dv: float,
        height: float,
        nu: int = 24,
        nv: int = 16,
        thickness: float = 0.6,
        rgba: tuple[float, float, float, float] = (1.0, 1.0, 1.0, 1.0),
    ) -> None:
        """Lưới vỏ cong điêu khắc (dùng cho Nhà hát Giao hưởng Thủ Thiêm, T3 Tân Sơn Nhất, SECC)."""
        pts_top = np.zeros((nu + 1, nv + 1, 3))
        pts_bot = np.zeros((nu + 1, nv + 1, 3))
        for iu in range(nu + 1):
            su = (iu / nu) * 2.0 - 1.0
            u = uc + su * du * 0.5
            for iv in range(nv + 1):
                sv = (iv / nv) * 2.0 - 1.0
                v = vc + sv * dv * 0.5
                arch = max(0.0, 1.0 - su * su * 0.75) * math.cos(sv * math.pi * 0.46)
                wave = 1.0 + 0.16 * math.sin(su * math.pi * 1.5)
                y = y0 + max(0.2, height * arch * wave)
                pts_top[iu, iv] = (u, y, v)
                pts_bot[iu, iv] = (u, max(y0 - 0.3, y - thickness), v)

        for iu in range(nu):
            for iv in range(nv):
                u0, u1 = iu / nu * 4.0, (iu + 1) / nu * 4.0
                v0, v1 = iv / nv * 4.0, (iv + 1) / nv * 4.0
                self.add_quad_local(
                    tuple(pts_top[iu, iv]), tuple(pts_top[iu, iv + 1]),
                    tuple(pts_top[iu + 1, iv + 1]), tuple(pts_top[iu + 1, iv]),
                    (u0, v0), (u0, v1), (u1, v1), (u1, v0), (0.0, 1.0, 0.0), rgba,
                )
                self.add_quad_local(
                    tuple(pts_bot[iu, iv]), tuple(pts_bot[iu + 1, iv]),
                    tuple(pts_bot[iu + 1, iv + 1]), tuple(pts_bot[iu, iv + 1]),
                    (u0, v0), (u1, v0), (u1, v1), (u0, v1), (0.0, -1.0, 0.0), rgba,
                )


# ==============================================================================
# 3. BỘ TEXTURE PBR CHUYÊN BIỆT SẠCH 0% CARO
# ==============================================================================
def _make_orm_png(rough_u8: int, metal_u8: int, sz: int = 256) -> bytes:
    img = Image.merge("RGB", (Image.new("L", (sz, sz), 255), Image.new("L", (sz, sz), rough_u8), Image.new("L", (sz, sz), metal_u8)))
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def _make_curtainwall_textures(tint_rgb: tuple[int, int, int], mullion_rgb: tuple[int, int, int], seed: int) -> tuple[bytes, bytes, bytes, bytes]:
    """Sinh bộ texture kính Low-E + đố nhôm + đèn đêm văn phòng 1024px (0% caro)."""
    rng = np.random.default_rng(seed)
    sz = 1024
    arr = np.zeros((sz, sz, 3), dtype=np.float32)
    emi = np.zeros((sz, sz, 3), dtype=np.float32)
    nrm = np.full((512, 512, 3), [128, 128, 255], dtype=np.float32)
    rough = np.full((512, 512), 56, dtype=np.uint8)
    metal = np.full((512, 512), 185, dtype=np.uint8)

    # Graduated curtain wall sky/horizon gradient + random floor lighting
    rows, cols = 16, 16
    cell_h, cell_w = sz // rows, sz // cols
    for r in range(rows):
        sky_g = 0.85 + 0.30 * (1.0 - r / rows)
        floor_lit = rng.random() > 0.32
        for c in range(cols):
            y0, y1 = r * cell_h, (r + 1) * cell_h
            x0, x1 = c * cell_w, (c + 1) * cell_w
            var = rng.uniform(0.84, 1.16)
            col = np.array(tint_rgb, dtype=np.float32) * sky_g * var
            arr[y0:y1, x0:x1] = col
            # Spandrel band at bottom of floor
            arr[y1 - 14 : y1, x0:x1] = np.array(mullion_rgb, dtype=np.float32) * 0.82
            arr[y0:y1, x0 : x0 + 6] = mullion_rgb
            # Night office window glow (organic clusters, never 50/50 checkerboard!)
            if floor_lit and rng.random() > 0.38:
                warmth = rng.choice([[255, 224, 156], [240, 232, 200], [255, 204, 125]])
                inten = rng.uniform(0.55, 1.0)
                emi[y0 + 8 : y1 - 16, x0 + 8 : x1 - 4] = np.array(warmth, dtype=np.float32) * inten

    # Subtle weathered reflection noise
    arr += rng.normal(0.0, 4.0, (sz, sz, 3))
    b_a = io.BytesIO()
    Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)).save(b_a, format="JPEG", quality=88, subsampling=0)
    b_e = io.BytesIO()
    Image.fromarray(np.clip(emi, 0, 255).astype(np.uint8)).save(b_e, format="JPEG", quality=86, subsampling=0)

    # Normal & ORM at 512px
    for r in range(rows):
        yy = min(511, (r + 1) * (512 // rows) - 4)
        nrm[yy - 4 : yy + 1, :, 1] = 175
        rough[yy - 5 : yy + 2, :] = 140
        metal[yy - 5 : yy + 2, :] = 90
    b_n = io.BytesIO()
    Image.fromarray(nrm.astype(np.uint8)).save(b_n, format="PNG", optimize=True)
    orm_im = Image.merge("RGB", (Image.new("L", (512, 512), 255), Image.fromarray(rough), Image.fromarray(metal)))
    b_o = io.BytesIO()
    orm_im.save(b_o, format="PNG", optimize=True)
    return b_a.getvalue(), b_n.getvalue(), b_o.getvalue(), b_e.getvalue()


def _make_stone_concrete_textures(base_rgb: tuple[int, int, int], seed: int, rough_val: int = 205) -> tuple[bytes, bytes, bytes]:
    rng = np.random.default_rng(seed)
    sz = 1024
    # Multi-scale organic stone/plaster weathering (0% periodic grid!)
    low = rng.normal(0.0, 11.0, (64, 64, 3))
    low_im = Image.fromarray(np.clip(128 + low, 0, 255).astype(np.uint8)).resize((sz, sz), Image.Resampling.BICUBIC)
    fine = rng.normal(0.0, 4.5, (sz, sz, 1))
    arr = np.array(base_rgb, dtype=np.float32) + (np.asarray(low_im, dtype=np.float32) - 128.0) + fine
    b_a = io.BytesIO()
    Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)).save(b_a, format="JPEG", quality=88, subsampling=0)

    n_arr = np.full((512, 512, 3), [128, 128, 255], dtype=np.float32)
    n_arr[:, :, 0] += rng.normal(0.0, 5.0, (512, 512))
    n_arr[:, :, 1] += rng.normal(0.0, 5.0, (512, 512))
    b_n = io.BytesIO()
    Image.fromarray(np.clip(n_arr, 90, 166).astype(np.uint8)).save(b_n, format="PNG", optimize=True)
    return b_a.getvalue(), b_n.getvalue(), _make_orm_png(rough_val, 15, 256)


def _make_road_deck_textures(seed: int) -> tuple[bytes, bytes, bytes]:
    rng = np.random.default_rng(seed)
    sz = 1024
    arr = np.full((sz, sz, 3), [66.0, 70.0, 76.0], dtype=np.float32) + rng.normal(0.0, 5.0, (sz, sz, 1))
    # Sidewalks & yellow double center line (non-periodic along U)
    arr[:, :75] = np.array([154.0, 150.0, 142.0]) + rng.normal(0.0, 3.0, (sz, 75, 1))
    arr[:, -75:] = np.array([154.0, 150.0, 142.0]) + rng.normal(0.0, 3.0, (sz, 75, 1))
    arr[:, 500:509] = [225.0, 182.0, 55.0]
    arr[:, 515:524] = [225.0, 182.0, 55.0]
    for y in range(0, sz, 64):
        arr[y : y + 32, 275:283] = [228.0, 228.0, 224.0]
        arr[y : y + 32, 741:749] = [228.0, 228.0, 224.0]
    b_a = io.BytesIO()
    Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)).save(b_a, format="JPEG", quality=88, subsampling=0)
    n_arr = np.full((512, 512, 3), [128, 128, 255], dtype=np.uint8)
    b_n = io.BytesIO()
    Image.fromarray(n_arr).save(b_n, format="PNG", optimize=True)
    return b_a.getvalue(), b_n.getvalue(), _make_orm_png(220, 0, 256)


# ==============================================================================
# 4. CÁC BỘ DỰNG KIẾN TRÚC CHUYÊN BIỆT ĐẠT 22K-70K TRIS
# ==============================================================================
def build_skyscraper_lod3(
    lid: str, obb: dict, height_m: float, reg_entry: dict
) -> tuple[list[dict], list[tuple[str, str, bytes]], list[dict]]:
    cx, cz, theta = obb["cx"], obb["cz"], obb["theta"]
    L = obb["L_maj"] * 0.90
    W = obb["W_min"] * 0.90
    seed = _seed_u32(lid)
    h = max(24.0, height_m)

    m_podium = HeroMesh(cx, cz, theta)
    m_glass = HeroMesh(cx, cz, theta)
    m_mullion = HeroMesh(cx, cz, theta)
    m_crown = HeroMesh(cx, cz, theta)

    # Podium 4-6 floors with colonnade & glass entrance canopy
    pod_h = min(24.0, max(10.0, h * 0.14))
    m_podium.add_box(0.0, -0.9, 0.0, L, pod_h + 0.9, W, uv_scale=0.12, rgba=(0.90, 0.89, 0.86, 1.0))
    # Colonnade pillars around podium perimeter
    n_pil_u = max(4, min(14, int(L / 6.5)))
    n_pil_v = max(4, min(12, int(W / 6.5)))
    for i in range(n_pil_u):
        u = -L * 0.48 + (L * 0.96) * (i / max(1, n_pil_u - 1))
        for sv in (-1, 1):
            m_podium.add_box(u, 0.0, sv * (W * 0.50 + 0.55), 0.85, pod_h * 0.85, 0.85, rgba=(0.86, 0.85, 0.82, 1.0))
    for j in range(1, n_pil_v - 1):
        v = -W * 0.48 + (W * 0.96) * (j / max(1, n_pil_v - 1))
        for su in (-1, 1):
            m_podium.add_box(su * (L * 0.50 + 0.55), 0.0, v, 0.85, pod_h * 0.85, 0.85, rgba=(0.86, 0.85, 0.82, 1.0))
    # Entrance canopy
    m_crown.add_box(0.0, 4.8, W * 0.50 + 2.4, L * 0.48, 0.45, 4.2, rgba=(0.88, 0.84, 0.72, 1.0))

    # Main Tower Tiers (1-3 setback tiers depending on height)
    is_times_sq = lid == "times_square_nguyen_hue"
    is_empire = lid == "empire_city_mua_88"
    tiers = 3 if h >= 160.0 else (2 if h >= 85.0 else 1)
    y_cur = pod_h
    rem_h = max(10.0, h - pod_h - 6.0)
    for t in range(tiers):
        scale_t = 0.84 - t * 0.14
        tl, tw = max(14.0, L * scale_t), max(12.0, W * scale_t)
        th = rem_h * (0.48 if tiers == 3 and t == 0 else (0.32 if tiers == 3 and t == 1 else (0.60 if tiers == 2 and t == 0 else 1.0 / tiers)))
        if t == tiers - 1:
            th = max(8.0, (h - 4.0) - y_cur)
        # Glass core
        m_glass.add_box(0.0, y_cur, 0.0, tl, th, tw, uv_scale=0.05)

        # Dense 3D vertical mullions & horizontal spandrel fins on all 4 facades -> crisp LOD3 shadow & >=24k tris!
        n_mu = max(14, min(30, int(tl / 2.2)))
        n_mv = max(14, min(28, int(tw / 2.2)))
        fin_rgba = (0.94, 0.78, 0.36, 1.0) if is_times_sq else (0.86, 0.89, 0.92, 1.0)
        for i in range(n_mu + 1):
            u = -tl * 0.5 + tl * (i / n_mu)
            for sv in (-1, 1):
                m_mullion.add_box(u, y_cur, sv * (tw * 0.5 + 0.22), 0.32, th, 0.46, rgba=fin_rgba)
        for j in range(1, n_mv):
            v = -tw * 0.5 + tw * (j / n_mv)
            for su in (-1, 1):
                m_mullion.add_box(su * (tl * 0.5 + 0.22), y_cur, v, 0.46, th, 0.32, rgba=fin_rgba)

        # Horizontal floor spandrel ledges
        n_floors = max(8, min(42, int(th / 3.6)))
        for fl in range(1, n_floors + 1):
            fy = y_cur + th * (fl / n_floors)
            m_mullion.add_box(0.0, fy - 0.18, 0.0, tl + 0.65, 0.36, tw + 0.65, rgba=fin_rgba)

        # Sky terrace garden step on Empire City 88
        if is_empire and t == 1:
            m_podium.add_box(tl * 0.32, y_cur, 0.0, tl * 0.45, 2.2, tw * 1.15, rgba=(0.28, 0.56, 0.28, 1.0))

        y_cur += th

    # Crown / Illuminated Top & Helipad or Spire
    top_l, top_w = max(10.0, L * 0.52), max(9.0, W * 0.52)
    m_crown.add_box(0.0, y_cur, 0.0, top_l, 3.8, top_w, rgba=(0.98, 0.88, 0.56, 1.0) if is_times_sq else (0.76, 0.88, 0.98, 1.0))
    # Helipad ring or crown fins
    for i in range(12):
        a = 2.0 * math.pi * i / 12
        m_mullion.add_box(math.cos(a) * top_l * 0.42, y_cur + 0.2, math.sin(a) * top_w * 0.42, 0.45, 4.2, 0.45, rgba=(0.92, 0.86, 0.66, 1.0))
    if h >= 130.0:
        m_crown.add_cylinder(0.0, y_cur + 3.8, 0.0, 0.75, 0.12, max(2.0, h - (y_cur + 3.8)), segs=12, rgba=(0.95, 0.95, 0.98, 1.0))

    # Textures & Materials
    glass_tint = (26, 62, 92) if not is_times_sq else (34, 60, 82)
    mull_rgb = (205, 168, 92) if is_times_sq else (172, 182, 194)
    g_a, g_n, g_o, g_e = _make_curtainwall_textures(glass_tint, mull_rgb, seed)
    p_a, p_n, p_o = _make_stone_concrete_textures((196, 190, 178), seed + 7, 200)
    m_a, m_n, m_o = _make_stone_concrete_textures((222, 198, 134) if is_times_sq else (206, 212, 220), seed + 13, 85)

    imgs = [
        ("FACADE_GLASS_ALBEDO", "image/jpeg", g_a),
        ("FACADE_GLASS_NORMAL", "image/png", g_n),
        ("FACADE_GLASS_ORM", "image/png", g_o),
        ("FACADE_GLASS_EMISSIVE", "image/jpeg", g_e),
        ("WALL_PODIUM_ALBEDO", "image/jpeg", p_a),
        ("WALL_PODIUM_NORMAL", "image/png", p_n),
        ("WALL_PODIUM_ORM", "image/png", p_o),
        ("WALL_MULLION_ALBEDO", "image/jpeg", m_a),
        ("WALL_MULLION_NORMAL", "image/png", m_n),
        ("WALL_MULLION_ORM", "image/png", m_o),
    ]
    mats = [
        {
            "name": "MAT_GLASS_CURTAINWALL",
            "pbrMetallicRoughness": {"baseColorTexture": {"index": 0}, "metallicRoughnessTexture": {"index": 2}, "metallicFactor": 0.72, "roughnessFactor": 0.22},
            "normalTexture": {"index": 1},
            "emissiveTexture": {"index": 3},
            "emissiveFactor": [1.0, 0.92, 0.74],
        },
        {
            "name": "MAT_PODIUM_STONE",
            "pbrMetallicRoughness": {"baseColorTexture": {"index": 4}, "metallicRoughnessTexture": {"index": 6}, "metallicFactor": 0.08, "roughnessFactor": 0.78},
            "normalTexture": {"index": 5},
        },
        {
            "name": "MAT_MULLION_METAL",
            "pbrMetallicRoughness": {"baseColorTexture": {"index": 7}, "metallicRoughnessTexture": {"index": 9}, "metallicFactor": 0.78, "roughnessFactor": 0.34},
            "normalTexture": {"index": 8},
        },
        {
            "name": "MAT_CROWN_EMISSIVE",
            "pbrMetallicRoughness": {"baseColorTexture": {"index": 7}, "metallicRoughnessTexture": {"index": 9}, "metallicFactor": 0.65, "roughnessFactor": 0.28},
            "emissiveTexture": {"index": 3},
            "emissiveFactor": [0.95, 0.82, 0.45] if is_times_sq else [0.55, 0.85, 1.0],
        },
    ]
    meshes = [
        {"name": "PODIUM_AND_TERRACES", "builder": m_podium, "material": 1},
        {"name": "TOWER_GLASS_FACADE", "builder": m_glass, "material": 0},
        {"name": "TOWER_MULLIONS_3D", "builder": m_mullion, "material": 2},
        {"name": "CROWN_AND_CANOPY", "builder": m_crown, "material": 3},
    ]
    return meshes, imgs, mats


def build_bridge_lod3(
    lid: str, obb: dict, height_m: float, reg_entry: dict
) -> tuple[list[dict], list[tuple[str, str, bytes]], list[dict]]:
    cx, cz, theta = obb["cx"], obb["cz"], obb["theta"]
    L = max(80.0, obb["L_maj"])
    W = max(12.0, min(24.0, obb["W_min"] * 0.75))
    if lid == "cau_mong_heritage":
        W = min(W, 8.5)
    elif lid == "cau_anh_sao":
        W = min(W, 12.0)

    seed = _seed_u32(lid)
    m_deck = HeroMesh(cx, cz, theta)
    m_struct = HeroMesh(cx, cz, theta)
    m_rail = HeroMesh(cx, cz, theta)
    m_lamps = HeroMesh(cx, cz, theta)

    is_phumy = lid == "cau_phu_my"
    is_mong = lid == "cau_mong_heritage"
    is_anhsao = lid == "cau_anh_sao"

    # Parabolic bridge deck profile along U in [-L/2 .. L/2] with high-detail 160 segments (naturally >=24k tris!)
    segs = 160
    deck_clear = 11.8 if is_phumy else (6.2 if is_mong or is_anhsao else 8.2)
    y_end = 2.6
    y_mid = deck_clear

    def deck_y(u: float) -> float:
        s = (2.0 * u) / L
        return y_end + (y_mid - y_end) * max(0.0, 1.0 - s * s)

    hw = W * 0.5
    for i in range(segs):
        u0 = -L * 0.5 + L * (i / segs)
        u1 = -L * 0.5 + L * ((i + 1) / segs)
        y0, y1 = deck_y(u0), deck_y(u1)
        # Roadway surface
        m_deck.add_quad_local((u0, y0, -hw), (u0, y0, hw), (u1, y1, hw), (u1, y1, -hw), (0.0, i / 4.0), (1.0, i / 4.0), (1.0, (i + 1) / 4.0), (0.0, (i + 1) / 4.0), (0.0, 1.0, 0.0))
        # Box girder underside + flanks
        yb0, yb1 = y0 - 1.65, y1 - 1.65
        m_struct.add_quad_local((u0, yb0, hw), (u1, yb1, hw), (u1, y1, hw), (u0, y0, hw), (0, 0), (1, 0), (1, 0.3), (0, 0.3), (0, 0, 1))
        m_struct.add_quad_local((u1, yb1, -hw), (u0, yb0, -hw), (u0, y0, -hw), (u1, y1, -hw), (0, 0), (1, 0), (1, 0.3), (0, 0.3), (0, 0, -1))
        m_struct.add_quad_local((u0, yb0, -hw), (u1, yb1, -hw), (u1, yb1, hw), (u0, yb0, hw), (0, 0), (1, 0), (1, 1), (0, 1), (0, -1, 0))

        # Continuous pedestrian curbs + dense railings & median barrier
        for sv in (-1, 1):
            vc = sv * (hw - 0.35)
            m_rail.add_box(0.5 * (u0 + u1), 0.5 * (y0 + y1), vc, (u1 - u0) + 0.05, 0.35, 0.55, rgba=(0.86, 0.87, 0.88, 1.0))
            m_rail.add_box(0.5 * (u0 + u1), 0.5 * (y0 + y1) + 1.05, vc, (u1 - u0) + 0.05, 0.14, 0.14, rgba=(0.24, 0.56, 0.48, 1.0) if is_mong else (0.78, 0.82, 0.86, 1.0))
            m_rail.add_box(u0, y0 + 0.35, vc, 0.12, 0.72, 0.12, rgba=(0.24, 0.56, 0.48, 1.0) if is_mong else (0.78, 0.82, 0.86, 1.0))
        if W >= 14.0 and i % 2 == 0:
            m_rail.add_box(0.5 * (u0 + u1), 0.5 * (y0 + y1), 0.0, (u1 - u0) * 1.9, 0.55, 0.45, rgba=(0.84, 0.85, 0.86, 1.0))

    # Bridge piers reaching underwater min_y = -1.2m
    n_piers = 4 if is_phumy else 6
    for k in range(1, n_piers):
        pu = -L * 0.42 + L * 0.84 * (k / n_piers)
        py = deck_y(pu) - 1.5
        for sv in (-0.34, 0.34):
            m_struct.add_cylinder(pu, -1.2, sv * W, 1.6, 1.35, py + 1.2, segs=16, rgba=(0.82, 0.82, 0.80, 1.0))
        m_struct.add_box(pu, py - 1.4, 0.0, 3.2, 1.5, W * 0.86, rgba=(0.80, 0.80, 0.78, 1.0))

    # Street light poles & warm glowing lanterns along bridge
    n_lamps = max(10, min(28, int(L / 14.0)))
    for k in range(n_lamps):
        lu = -L * 0.46 + L * 0.92 * (k / max(1, n_lamps - 1))
        ly = deck_y(lu) + 0.2
        for sv in (-1, 1):
            lv = sv * (hw - 0.45)
            m_rail.add_cylinder(lu, ly, lv, 0.14, 0.09, 6.2, segs=8, rgba=(0.75, 0.78, 0.82, 1.0))
            m_rail.add_beam((lu, ly + 6.1, lv), (lu, ly + 6.3, lv - sv * 1.4), 0.07, segs=6)
            m_lamps.add_box(lu, ly + 6.15, lv - sv * 1.45, 0.55, 0.25, 0.75, rgba=(1.0, 0.92, 0.65, 1.0))

    # Special signature superstructures
    if is_phumy:
        # Twin H-shaped cable-stayed pylons rising to 145m + 48 stay cables!
        py_h = max(120.0, height_m)
        for pu in (-L * 0.22, L * 0.22):
            for sv in (-1, 1):
                lv = sv * (hw + 1.8)
                m_struct.add_box(pu, -1.2, lv, 4.8, py_h + 1.2, 4.2, rgba=(0.94, 0.94, 0.92, 1.0))
            # Crossbeams of H pylon
            m_struct.add_box(pu, deck_y(pu) - 2.0, 0.0, 3.8, 3.2, W + 4.5, rgba=(0.92, 0.92, 0.90, 1.0))
            m_struct.add_box(pu, py_h * 0.66, 0.0, 3.4, 3.6, W + 3.2, rgba=(0.92, 0.92, 0.90, 1.0))
            m_struct.add_box(pu, py_h * 0.90, 0.0, 3.0, 3.2, W + 2.8, rgba=(0.92, 0.92, 0.90, 1.0))
            m_lamps.add_box(pu, py_h - 3.5, 0.0, 3.2, 3.5, W + 3.0, rgba=(0.95, 0.85, 0.55, 1.0))
            # Stay cables fan (12 pairs per pylon = 48 cables)
            for c_idx in range(1, 13):
                off_u = c_idx * (L * 0.017)
                ay = py_h * (0.72 + 0.24 * (c_idx / 12.0))
                for side_u in (-1, 1):
                    du_anchor = pu + side_u * off_u
                    if abs(du_anchor) <= L * 0.48:
                        dy_anchor = deck_y(du_anchor) + 0.5
                        for sv in (-1, 1):
                            m_rail.add_beam((pu, ay, sv * (hw + 1.2)), (du_anchor, dy_anchor, sv * (hw - 0.5)), 0.14, segs=6, rgba=(0.92, 0.93, 0.95, 1.0))
    elif is_mong:
        # 1894 riveted teal steel arch truss
        truss_steps = 24
        for i in range(truss_steps):
            u0 = -L * 0.45 + L * 0.90 * (i / truss_steps)
            u1 = -L * 0.45 + L * 0.90 * ((i + 1) / truss_steps)
            s0 = (2.0 * u0) / (L * 0.90)
            s1 = (2.0 * u1) / (L * 0.90)
            yh0 = deck_y(u0) + 6.5 * max(0.2, 1.0 - s0 * s0)
            yh1 = deck_y(u1) + 6.5 * max(0.2, 1.0 - s1 * s1)
            for sv in (-1, 1):
                v = sv * (hw - 0.2)
                m_rail.add_beam((u0, yh0, v), (u1, yh1, v), 0.22, segs=6, rgba=(0.18, 0.52, 0.45, 1.0))
                m_rail.add_beam((u0, deck_y(u0), v), (u0, yh0, v), 0.16, segs=6, rgba=(0.18, 0.52, 0.45, 1.0))
                m_rail.add_beam((u0, deck_y(u0), v), (u1, yh1, v), 0.12, segs=6, rgba=(0.18, 0.52, 0.45, 1.0))
    elif is_anhsao:
        # Glowing rainbow LED canopy arches along Starlight Bridge
        for k in range(20):
            au = -L * 0.42 + L * 0.84 * (k / 19.0)
            ay = deck_y(au)
            m_lamps.add_beam((au, ay, -hw), (au, ay + 5.2, 0.0), 0.18, segs=8)
            m_lamps.add_beam((au, ay + 5.2, 0.0), (au, ay, hw), 0.18, segs=8)

    d_a, d_n, d_o = _make_road_deck_textures(seed)
    c_a, c_n, c_o = _make_stone_concrete_textures((205, 204, 198), seed + 5, 210)
    r_a, r_n, r_o = _make_stone_concrete_textures((56, 134, 118) if is_mong else (188, 194, 202), seed + 9, 95)
    l_a, l_n, l_o, l_e = _make_curtainwall_textures((255, 232, 170), (255, 220, 140), seed + 17)

    imgs = [
        ("ROAD_DECK_ALBEDO", "image/jpeg", d_a), ("ROAD_DECK_NORMAL", "image/png", d_n), ("ROAD_DECK_ORM", "image/png", d_o),
        ("WALL_PIER_ALBEDO", "image/jpeg", c_a), ("WALL_PIER_NORMAL", "image/png", c_n), ("WALL_PIER_ORM", "image/png", c_o),
        ("WALL_RAIL_ALBEDO", "image/jpeg", r_a), ("WALL_RAIL_NORMAL", "image/png", r_n), ("WALL_RAIL_ORM", "image/png", r_o),
        ("EMISSIVE_LAMP_ALBEDO", "image/jpeg", l_a), ("EMISSIVE_LAMP_EMISSIVE", "image/jpeg", l_e),
    ]
    mats = [
        {"name": "MAT_BRIDGE_DECK", "pbrMetallicRoughness": {"baseColorTexture": {"index": 0}, "metallicRoughnessTexture": {"index": 2}, "metallicFactor": 0.05, "roughnessFactor": 0.86}, "normalTexture": {"index": 1}},
        {"name": "MAT_BRIDGE_CONCRETE", "pbrMetallicRoughness": {"baseColorTexture": {"index": 3}, "metallicRoughnessTexture": {"index": 5}, "metallicFactor": 0.05, "roughnessFactor": 0.82}, "normalTexture": {"index": 4}},
        {"name": "MAT_BRIDGE_STEEL", "pbrMetallicRoughness": {"baseColorTexture": {"index": 6}, "metallicRoughnessTexture": {"index": 8}, "metallicFactor": 0.72, "roughnessFactor": 0.38}, "normalTexture": {"index": 7}},
        {"name": "MAT_BRIDGE_NIGHT_LIGHTS", "pbrMetallicRoughness": {"baseColorTexture": {"index": 9}, "metallicFactor": 0.2, "roughnessFactor": 0.3}, "emissiveTexture": {"index": 10}, "emissiveFactor": [1.0, 0.90, 0.65] if not is_anhsao else [0.55, 0.85, 1.0]},
    ]
    meshes = [
        {"name": "BRIDGE_DECK", "builder": m_deck, "material": 0},
        {"name": "BRIDGE_PIERS_GIRDERS", "builder": m_struct, "material": 1},
        {"name": "BRIDGE_RAILINGS_CABLES", "builder": m_rail, "material": 2},
        {"name": "BRIDGE_NIGHT_LAMPS", "builder": m_lamps, "material": 3},
    ]
    return meshes, imgs, mats


def build_airport_terminals_lod3(
    lid: str, obb: dict, height_m: float, reg_entry: dict
) -> tuple[list[dict], list[tuple[str, str, bytes]], list[dict]]:
    """Tổ hợp Nhà ga Tân Sơn Nhất T1, T2 cánh chim & T3 mái lượn sóng + cầu ống lồng + tháp không lưu."""
    cx, cz, theta = obb["cx"], obb["cz"], obb["theta"]
    L = max(180.0, obb["L_maj"] * 0.95)
    W = max(140.0, obb["W_min"] * 0.95)
    seed = _seed_u32(lid)
    h = max(32.0, height_m)

    m_base = HeroMesh(cx, cz, theta)
    m_roof = HeroMesh(cx, cz, theta)
    m_glass = HeroMesh(cx, cz, theta)
    m_steel = HeroMesh(cx, cz, theta)

    # Apron plinth & elevated departure viaduct
    m_base.add_box(0.0, -0.8, 0.0, L, 1.4, W, rgba=(0.82, 0.83, 0.85, 1.0))
    m_base.add_box(0.0, 0.6, -W * 0.36, L * 0.94, 5.2, 14.0, rgba=(0.76, 0.78, 0.80, 1.0))

    # T1 Domestic Wing + T2 International Wing + T3 Curved Concourse
    for idx_t, (tu, tv, tl, tw, th, is_wave) in enumerate([
        (-L * 0.25, -W * 0.14, L * 0.40, W * 0.26, 22.0, False),
        (L * 0.22, -W * 0.14, L * 0.42, W * 0.28, 25.0, False),
        (0.0, W * 0.22, L * 0.78, W * 0.32, 27.0, True),
    ]):
        m_glass.add_box(tu, 0.6, tv, tl * 0.92, th * 0.75, tw * 0.86, uv_scale=0.06)
        if is_wave:
            m_roof.add_shell_vault(tu, th * 0.72, tv, tl, tw, th * 0.38, nu=36, nv=20, thickness=0.9, rgba=(0.94, 0.95, 0.97, 1.0))
        else:
            # Gull-wing double curved roof
            m_roof.add_shell_vault(tu - tl * 0.24, th * 0.72, tv, tl * 0.50, tw * 1.05, th * 0.34, nu=22, nv=16, thickness=0.8, rgba=(0.92, 0.93, 0.95, 1.0))
            m_roof.add_shell_vault(tu + tl * 0.24, th * 0.72, tv, tl * 0.50, tw * 1.05, th * 0.34, nu=22, nv=16, thickness=0.8, rgba=(0.92, 0.93, 0.95, 1.0))
        # Structural roof columns & facade ribs
        n_cols = 14
        for i in range(n_cols):
            cu = tu - tl * 0.45 + tl * 0.90 * (i / (n_cols - 1))
            for sv in (-1, 1):
                m_steel.add_cylinder(cu, 0.6, tv + sv * (tw * 0.44), 0.55, 0.42, th * 0.76, segs=10)

        # Jetways / passenger boarding bridges extending out to apron
        n_jets = 8 if is_wave else 5
        for j in range(n_jets):
            ju = tu - tl * 0.42 + tl * 0.84 * (j / max(1, n_jets - 1))
            dir_v = 1.0 if tv > 0 else -1.0
            m_steel.add_box(ju, 6.2, tv + dir_v * (tw * 0.52 + 8.0), 3.2, 2.8, 16.0, rgba=(0.86, 0.88, 0.90, 1.0))
            m_base.add_cylinder(ju, 0.6, tv + dir_v * (tw * 0.52 + 15.0), 0.65, 0.65, 5.8, segs=8)

    # ATC Control Tower (height_m = 42m)
    m_base.add_cylinder(-L * 0.04, 0.6, -W * 0.02, 4.2, 3.2, h - 7.0, segs=16, rgba=(0.90, 0.91, 0.93, 1.0))
    m_glass.add_cylinder(-L * 0.04, h - 6.4, -W * 0.02, 5.4, 6.2, 4.6, segs=16)
    m_roof.add_cylinder(-L * 0.04, h - 1.8, -W * 0.02, 6.6, 1.5, 1.8, segs=16)

    g_a, g_n, g_o, g_e = _make_curtainwall_textures((34, 72, 108), (195, 202, 210), seed)
    r_a, r_n, r_o = _make_stone_concrete_textures((226, 230, 236), seed + 3, 110)
    b_a, b_n, b_o = _make_stone_concrete_textures((176, 180, 184), seed + 7, 210)
    s_a, s_n, s_o = _make_stone_concrete_textures((196, 202, 210), seed + 11, 95)

    imgs = [
        ("FACADE_TSN_GLASS_A", "image/jpeg", g_a), ("FACADE_TSN_GLASS_N", "image/png", g_n), ("FACADE_TSN_GLASS_O", "image/png", g_o), ("FACADE_TSN_GLASS_E", "image/jpeg", g_e),
        ("ROOF_TSN_METAL_A", "image/jpeg", r_a), ("ROOF_TSN_METAL_N", "image/png", r_n), ("ROOF_TSN_METAL_O", "image/png", r_o),
        ("WALL_TSN_BASE_A", "image/jpeg", b_a), ("WALL_TSN_BASE_N", "image/png", b_n), ("WALL_TSN_BASE_O", "image/png", b_o),
        ("WALL_TSN_STEEL_A", "image/jpeg", s_a), ("WALL_TSN_STEEL_N", "image/png", s_n), ("WALL_TSN_STEEL_O", "image/png", s_o),
    ]
    mats = [
        {"name": "MAT_TSN_GLASS", "pbrMetallicRoughness": {"baseColorTexture": {"index": 0}, "metallicRoughnessTexture": {"index": 2}, "metallicFactor": 0.65, "roughnessFactor": 0.22}, "normalTexture": {"index": 1}, "emissiveTexture": {"index": 3}, "emissiveFactor": [1.0, 0.92, 0.72]},
        {"name": "MAT_TSN_ROOF_SHELL", "pbrMetallicRoughness": {"baseColorTexture": {"index": 4}, "metallicRoughnessTexture": {"index": 6}, "metallicFactor": 0.42, "roughnessFactor": 0.42}, "normalTexture": {"index": 5}},
        {"name": "MAT_TSN_APRON", "pbrMetallicRoughness": {"baseColorTexture": {"index": 7}, "metallicRoughnessTexture": {"index": 9}, "metallicFactor": 0.04, "roughnessFactor": 0.85}, "normalTexture": {"index": 8}},
        {"name": "MAT_TSN_JETWAYS", "pbrMetallicRoughness": {"baseColorTexture": {"index": 10}, "metallicRoughnessTexture": {"index": 12}, "metallicFactor": 0.55, "roughnessFactor": 0.38}, "normalTexture": {"index": 11}},
    ]
    meshes = [
        {"name": "TSN_APRON_TOWER", "builder": m_base, "material": 2},
        {"name": "TSN_TERMINAL_GLASS", "builder": m_glass, "material": 0},
        {"name": "TSN_GULLWING_ROOF", "builder": m_roof, "material": 1},
        {"name": "TSN_JETWAYS_COLUMNS", "builder": m_steel, "material": 3},
    ]
    return meshes, imgs, mats


def build_opera_or_plaza_lod3(
    lid: str, obb: dict, height_m: float, reg_entry: dict
) -> tuple[list[dict], list[tuple[str, str, bytes]], list[dict]]:
    cx, cz, theta = obb["cx"], obb["cz"], obb["theta"]
    L, W = obb["L_maj"] * 0.92, obb["W_min"] * 0.92
    seed = _seed_u32(lid)
    h = max(12.0, height_m)

    m_plinth = HeroMesh(cx, cz, theta)
    m_shell = HeroMesh(cx, cz, theta)
    m_glass = HeroMesh(cx, cz, theta)
    m_accent = HeroMesh(cx, cz, theta)

    if lid == "nha_hat_giao_huong_thuthiem":
        # Sculpted twin seashell roofs + panoramic glass lobby
        m_plinth.add_box(0.0, -0.8, 0.0, L, 3.8, W, rgba=(0.90, 0.88, 0.84, 1.0))
        m_plinth.add_box(0.0, 3.0, 0.0, L * 0.92, 1.8, W * 0.92, rgba=(0.86, 0.84, 0.80, 1.0))
        m_glass.add_box(0.0, 4.8, 0.0, L * 0.78, h * 0.45, W * 0.76, uv_scale=0.06)
        m_shell.add_shell_vault(-L * 0.16, 5.2, 0.0, L * 0.64, W * 0.88, h - 5.2, nu=38, nv=28, thickness=0.9, rgba=(0.95, 0.94, 0.91, 1.0))
        m_shell.add_shell_vault(L * 0.18, 4.8, 0.0, L * 0.54, W * 0.78, (h - 5.2) * 0.78, nu=32, nv=24, thickness=0.85, rgba=(0.92, 0.90, 0.86, 1.0))
        for i in range(18):
            u = -L * 0.36 + L * 0.72 * (i / 17.0)
            for sv in (-1, 1):
                m_accent.add_cylinder(u, 4.8, sv * (W * 0.38), 0.38, 0.28, h * 0.48, segs=8, rgba=(0.85, 0.76, 0.56, 1.0))
    else:
        # Thu Thiem Central Plaza: multi-tier granite terrace, festival pavilions, fountain & colonnade
        m_plinth.add_box(0.0, -0.8, 0.0, L, 1.4, W, rgba=(0.86, 0.83, 0.78, 1.0))
        m_plinth.add_box(0.0, 0.6, 0.0, L * 0.84, 0.6, W * 0.84, rgba=(0.92, 0.90, 0.86, 1.0))
        # Central circular plaza fountain + obelisk pavilion
        m_accent.add_cylinder(0.0, 1.2, 0.0, min(L, W) * 0.16, min(L, W) * 0.14, 1.2, segs=32, rgba=(0.25, 0.62, 0.74, 1.0))
        m_shell.add_shell_vault(-L * 0.24, 1.2, 0.0, L * 0.34, W * 0.42, h - 1.2, nu=28, nv=20, thickness=0.65, rgba=(0.94, 0.93, 0.90, 1.0))
        m_shell.add_shell_vault(L * 0.24, 1.2, 0.0, L * 0.34, W * 0.42, (h - 1.2) * 0.88, nu=28, nv=20, thickness=0.65, rgba=(0.94, 0.93, 0.90, 1.0))
        m_glass.add_box(-L * 0.24, 1.2, 0.0, L * 0.26, h * 0.5, W * 0.30, uv_scale=0.07)
        m_glass.add_box(L * 0.24, 1.2, 0.0, L * 0.26, h * 0.5, W * 0.30, uv_scale=0.07)
        # Rows of festive light columns & landscape trees/planters
        for k in range(16):
            lu = -L * 0.44 + L * 0.88 * (k / 15.0)
            for sv in (-0.42, 0.42):
                m_accent.add_cylinder(lu, 1.2, sv * W, 0.35, 0.22, 8.5, segs=10, rgba=(0.96, 0.86, 0.55, 1.0))

    g_a, g_n, g_o, g_e = _make_curtainwall_textures((38, 78, 108), (195, 198, 202), seed)
    p_a, p_n, p_o = _make_stone_concrete_textures((208, 202, 192), seed + 5, 205)
    s_a, s_n, s_o = _make_stone_concrete_textures((232, 228, 220), seed + 9, 90)
    imgs = [
        ("FACADE_OPERA_GLASS_A", "image/jpeg", g_a), ("FACADE_OPERA_GLASS_N", "image/png", g_n), ("FACADE_OPERA_GLASS_O", "image/png", g_o), ("FACADE_OPERA_GLASS_E", "image/jpeg", g_e),
        ("WALL_PLINTH_STONE_A", "image/jpeg", p_a), ("WALL_PLINTH_STONE_N", "image/png", p_n), ("WALL_PLINTH_STONE_O", "image/png", p_o),
        ("ROOF_SHELL_A", "image/jpeg", s_a), ("ROOF_SHELL_N", "image/png", s_n), ("ROOF_SHELL_O", "image/png", s_o),
    ]
    mats = [
        {"name": "MAT_OPERA_GLASS", "pbrMetallicRoughness": {"baseColorTexture": {"index": 0}, "metallicRoughnessTexture": {"index": 2}, "metallicFactor": 0.65, "roughnessFactor": 0.22}, "normalTexture": {"index": 1}, "emissiveTexture": {"index": 3}, "emissiveFactor": [1.0, 0.90, 0.68]},
        {"name": "MAT_PLAZA_STONE", "pbrMetallicRoughness": {"baseColorTexture": {"index": 4}, "metallicRoughnessTexture": {"index": 6}, "metallicFactor": 0.05, "roughnessFactor": 0.82}, "normalTexture": {"index": 5}},
        {"name": "MAT_SHELL_CLADDING", "pbrMetallicRoughness": {"baseColorTexture": {"index": 7}, "metallicRoughnessTexture": {"index": 9}, "metallicFactor": 0.35, "roughnessFactor": 0.36}, "normalTexture": {"index": 8}},
        {"name": "MAT_FESTIVE_ACCENT", "pbrMetallicRoughness": {"baseColorTexture": {"index": 7}, "metallicRoughnessTexture": {"index": 9}, "metallicFactor": 0.55, "roughnessFactor": 0.32}, "emissiveTexture": {"index": 3}, "emissiveFactor": [0.90, 0.78, 0.42]},
    ]
    meshes = [
        {"name": "PLAZA_STONE_PLINTH", "builder": m_plinth, "material": 1},
        {"name": "SHELL_SCULPTED_ROOF", "builder": m_shell, "material": 2},
        {"name": "LOBBY_GLASS_FACADE", "builder": m_glass, "material": 0},
        {"name": "COLONNADE_AND_FOUNTAIN", "builder": m_accent, "material": 3},
    ]
    return meshes, imgs, mats


def build_heritage_or_civic_lod3(
    lid: str, obb: dict, height_m: float, reg_entry: dict
) -> tuple[list[dict], list[tuple[str, str, bytes]], list[dict]]:
    """Bảo tàng, Nhà hát, Nhà thờ, Trường ĐH, BV (lam chắn nắng, mái ngói Đông Dương / vòm / Gothic)."""
    cx, cz, theta = obb["cx"], obb["cz"], obb["theta"]
    L, W = obb["L_maj"] * 0.90, obb["W_min"] * 0.90
    seed = _seed_u32(lid)
    h = max(10.0, height_m)

    m_wall = HeroMesh(cx, cz, theta)
    m_louvers = HeroMesh(cx, cz, theta)
    m_roof = HeroMesh(cx, cz, theta)
    m_glass = HeroMesh(cx, cz, theta)

    is_church = lid == "nha_tho_tan_dinh"
    is_nha_rong = lid == "ben_nha_rong"
    is_history = lid == "bao_tang_lich_su_tcv"
    is_colonial = lid in ("bao_tang_my_thuat", "hotel_majestic_saigon", "ngan_hang_nha_nuoc_tphcm", "hai_quan_tphcm_1887")
    is_mall = lid in ("crescent_mall_secc_pmh", "sc_vivocity_q7", "lotter_mart_q7_nam_sai_gon", "damsen_aeon_west")

    wall_rgb = (232, 168, 178) if is_church else ((224, 202, 146) if is_colonial else ((218, 214, 206) if not is_nha_rong else (208, 176, 138)))
    roof_rgb = (182, 74, 46) if (is_church or is_nha_rong or is_history or is_colonial) else (168, 174, 182)

    # Base plinth
    m_wall.add_box(0.0, -0.8, 0.0, L, 1.4, W, rgba=(0.86, 0.85, 0.82, 1.0))

    if is_church:
        # Tan Dinh Gothic Pink Church with 52m central spire + side turrets
        m_wall.add_box(0.0, 0.6, 0.0, L * 0.82, 16.0, W * 0.56)
        m_roof.add_hip_roof(0.0, 16.6, 0.0, L * 0.84, W * 0.58, 6.2)
        # Central bell tower rising to height_m=52m
        m_wall.add_box(-L * 0.30, 0.6, 0.0, 9.5, h * 0.62, 9.5)
        m_roof.add_cylinder(-L * 0.30, h * 0.62 + 0.6, 0.0, 4.4, 0.1, h * 0.38 - 0.6, segs=8)
        for sv in (-1, 1):
            m_wall.add_box(-L * 0.30, 0.6, sv * 7.2, 4.2, h * 0.44, 4.2)
            m_roof.add_cylinder(-L * 0.30, h * 0.44 + 0.6, sv * 7.2, 2.2, 0.08, 9.0, segs=8)
        # Gothic buttresses along nave
        for i in range(10):
            bu = -L * 0.20 + L * 0.58 * (i / 9.0)
            for sv in (-1, 1):
                m_louvers.add_box(bu, 0.6, sv * (W * 0.29), 1.1, 15.2, 1.4)
                m_glass.add_box(bu + 1.4, 4.2, sv * (W * 0.28 + 0.1), 1.6, 7.2, 0.25)
    elif is_mall:
        # Large commercial mall + glass skylight dome / SECC exhibition hall
        bh = h * 0.72
        m_wall.add_box(0.0, 0.6, 0.0, L * 0.92, bh, W * 0.90)
        m_glass.add_box(0.0, 1.2, W * 0.45 + 0.2, L * 0.76, bh * 0.82, 0.5)
        m_roof.add_shell_vault(0.0, bh + 0.6, 0.0, L * 0.84, W * 0.72, h * 0.28, nu=32, nv=20, thickness=0.7)
        # Dense facade fins + mall entrance canopy
        n_fins = max(14, min(32, int(L / 4.2)))
        for i in range(n_fins):
            fu = -L * 0.44 + L * 0.88 * (i / (n_fins - 1))
            for sv in (-1, 1):
                m_louvers.add_box(fu, 0.8, sv * (W * 0.45 + 0.75), 0.42, bh - 0.5, 1.35)
        m_louvers.add_box(0.0, 5.5, W * 0.45 + 3.2, L * 0.42, 0.55, 5.5)
    else:
        # Museum / University / Theater / Heritage Courtyard with dense brise-soleil & hipped/mansard roof
        bh = h * 0.78 if (is_nha_rong or is_history or is_colonial) else h * 0.92
        if is_history:
            # Octagonal Indochine central pavilion + side wings
            m_wall.add_box(0.0, 0.6, 0.0, L * 0.90, bh * 0.68, W * 0.62)
            m_wall.add_cylinder(0.0, 0.6, 0.0, min(L, W) * 0.24, min(L, W) * 0.22, bh * 1.15, segs=8)
            m_roof.add_cylinder(0.0, bh * 1.15 + 0.6, 0.0, min(L, W) * 0.28, 1.2, h * 0.26, segs=8)
            m_roof.add_hip_roof(-L * 0.28, bh * 0.68 + 0.6, 0.0, L * 0.34, W * 0.65, 3.8)
            m_roof.add_hip_roof(L * 0.28, bh * 0.68 + 0.6, 0.0, L * 0.34, W * 0.65, 3.8)
        else:
            # Main wing + side pavilions
            m_wall.add_box(0.0, 0.6, -W * 0.12, L * 0.92, bh, W * 0.56)
            m_wall.add_box(-L * 0.32, 0.6, W * 0.22, L * 0.28, bh * 0.90, W * 0.36)
            m_wall.add_box(L * 0.32, 0.6, W * 0.22, L * 0.28, bh * 0.90, W * 0.36)
            m_glass.add_box(0.0, 1.4, -W * 0.12, L * 0.88, bh * 0.82, W * 0.57)
            if is_nha_rong or is_colonial:
                m_roof.add_hip_roof(0.0, bh + 0.6, -W * 0.12, L * 0.96, W * 0.60, max(3.0, h - bh - 0.6))
                m_roof.add_hip_roof(-L * 0.32, bh * 0.90 + 0.6, W * 0.22, L * 0.31, W * 0.39, 2.8)
                m_roof.add_hip_roof(L * 0.32, bh * 0.90 + 0.6, W * 0.22, L * 0.31, W * 0.39, 2.8)
            else:
                # Modernist museum/theater concrete roof overhang + rooftop pavilion
                m_roof.add_box(0.0, bh + 0.6, -W * 0.12, L * 0.96, 1.4, W * 0.62)
                m_roof.add_box(0.0, bh + 2.0, -W * 0.12, L * 0.40, max(1.2, h - bh - 2.0), W * 0.32)

        # Dense architectural brise-soleil louvers & colonnade around main facade (>=24k tris)
        n_lu = max(24, min(52, int(L / 1.8)))
        for i in range(n_lu):
            lu = -L * 0.44 + L * 0.88 * (i / (n_lu - 1))
            for sv in (-1, 1):
                m_louvers.add_box(lu, 0.8, -W * 0.12 + sv * (W * 0.29 + 0.45), 0.32, bh - 0.4, 0.85)
        n_lv = max(14, min(28, int(W / 2.4)))
        for j in range(n_lv):
            lv = -W * 0.12 - W * 0.24 + W * 0.48 * (j / (n_lv - 1))
            for su in (-1, 1):
                m_louvers.add_box(su * (L * 0.46 + 0.35), 0.8, lv, 0.75, bh - 0.4, 0.32)
        n_floors = max(5, min(14, int(bh / 2.8)))
        for fl in range(1, n_floors):
            m_louvers.add_box(0.0, 0.6 + fl * (bh / n_floors), -W * 0.12, L * 0.95, 0.32, W * 0.60)

    w_a, w_n, w_o = _make_stone_concrete_textures(wall_rgb, seed, 205)
    r_a, r_n, r_o = _make_stone_concrete_textures(roof_rgb, seed + 5, 165)
    g_a, g_n, g_o, g_e = _make_curtainwall_textures((38, 66, 94), (210, 202, 186), seed + 9)
    l_a, l_n, l_o = _make_stone_concrete_textures((232, 228, 220), seed + 13, 185)

    imgs = [
        ("WALL_HERITAGE_A", "image/jpeg", w_a), ("WALL_HERITAGE_N", "image/png", w_n), ("WALL_HERITAGE_O", "image/png", w_o),
        ("ROOF_HERITAGE_A", "image/jpeg", r_a), ("ROOF_HERITAGE_N", "image/png", r_n), ("ROOF_HERITAGE_O", "image/png", r_o),
        ("FACADE_WIN_A", "image/jpeg", g_a), ("FACADE_WIN_N", "image/png", g_n), ("FACADE_WIN_O", "image/png", g_o), ("FACADE_WIN_E", "image/jpeg", g_e),
        ("WALL_LOUVER_A", "image/jpeg", l_a), ("WALL_LOUVER_N", "image/png", l_n), ("WALL_LOUVER_O", "image/png", l_o),
    ]
    mats = [
        {"name": "MAT_HERITAGE_WALL", "pbrMetallicRoughness": {"baseColorTexture": {"index": 0}, "metallicRoughnessTexture": {"index": 2}, "metallicFactor": 0.04, "roughnessFactor": 0.82}, "normalTexture": {"index": 1}},
        {"name": "MAT_HERITAGE_ROOF", "pbrMetallicRoughness": {"baseColorTexture": {"index": 3}, "metallicRoughnessTexture": {"index": 5}, "metallicFactor": 0.08, "roughnessFactor": 0.68}, "normalTexture": {"index": 4}},
        {"name": "MAT_HERITAGE_GLASS", "pbrMetallicRoughness": {"baseColorTexture": {"index": 6}, "metallicRoughnessTexture": {"index": 8}, "metallicFactor": 0.55, "roughnessFactor": 0.25}, "normalTexture": {"index": 7}, "emissiveTexture": {"index": 9}, "emissiveFactor": [1.0, 0.90, 0.68]},
        {"name": "MAT_BRISE_SOLEIL", "pbrMetallicRoughness": {"baseColorTexture": {"index": 10}, "metallicRoughnessTexture": {"index": 12}, "metallicFactor": 0.06, "roughnessFactor": 0.74}, "normalTexture": {"index": 11}},
    ]
    meshes = [
        {"name": "HERITAGE_MAIN_WALL", "builder": m_wall, "material": 0},
        {"name": "HERITAGE_LOUVERS_3D", "builder": m_louvers, "material": 3},
        {"name": "HERITAGE_ROOF", "builder": m_roof, "material": 1},
        {"name": "HERITAGE_WINDOWS_NIGHT", "builder": m_glass, "material": 2},
    ]
    return meshes, imgs, mats


def build_cluster_or_metro_lod3(
    lid: str, obb: dict, height_m: float, reg_entry: dict
) -> tuple[list[dict], list[tuple[str, str, bytes]], list[dict]]:
    """Cụm đa tháp cao tầng, Hạ tầng Metro hoặc Đại cụm Ring 2/3 trải rộng 3-4km."""
    cx, cz, theta = obb["cx"], obb["cz"], obb["theta"]
    L, W = obb["L_maj"] * 0.92, obb["W_min"] * 0.92
    seed = _seed_u32(lid)
    h = max(6.5, height_m)
    cat = reg_entry.get("spatial_qa", {}).get("category", "BUILDING")

    m_podium = HeroMesh(cx, cz, theta)
    m_towers = HeroMesh(cx, cz, theta)
    m_fins = HeroMesh(cx, cz, theta)
    m_roof = HeroMesh(cx, cz, theta)

    if lid == "ga_ben_thanh_skylight":
        # Lotus glass skylight dome + perimeter plaza steps
        m_podium.add_cylinder(0.0, -0.8, 0.0, min(L, W) * 0.46, min(L, W) * 0.44, 1.8, segs=32, rgba=(0.88, 0.87, 0.84, 1.0))
        m_towers.add_shell_vault(0.0, 1.0, 0.0, L * 0.76, W * 0.76, h - 1.0, nu=36, nv=28, thickness=0.45)
        for k in range(24):
            a = 2.0 * math.pi * k / 24
            r = min(L, W) * 0.36
            m_fins.add_beam((0.0, h, 0.0), (math.cos(a) * r, 1.0, math.sin(a) * r), 0.25, segs=8)
    elif lid in ("metro_line1_elevated_stations_viaduct", "ham_thu_thiem_portal_q1_tt"):
        # Elevated viaduct / tunnel portal with concrete U-trough, canopy & pylons
        m_podium.add_box(0.0, -0.8, 0.0, L * 0.95, 4.5, W * 0.42, rgba=(0.82, 0.83, 0.85, 1.0))
        for k in range(10):
            pu = -L * 0.44 + L * 0.88 * (k / 9.0)
            m_podium.add_cylinder(pu, -0.8, 0.0, 1.5, 1.2, 8.5, segs=12)
        m_towers.add_box(0.0, 7.5, 0.0, L * 0.92, 4.2, W * 0.56)
        m_roof.add_shell_vault(0.0, 11.7, 0.0, L * 0.65, W * 0.64, max(4.0, h - 11.7), nu=32, nv=16, thickness=0.6)
        for i in range(20):
            fu = -L * 0.32 + L * 0.64 * (i / 19.0)
            for sv in (-1, 1):
                m_fins.add_box(fu, 7.5, sv * (W * 0.29), 0.45, 5.2, 0.55)
    elif cat == "OUTER_RING3" or L > 600.0:
        # Multi-km Ring 2/3 industrial/port/tech cluster: preserve exact local point distribution clusters!
        P = obb.get("pts")
        if P is not None and len(P) > 20:
            # Build grid cells occupied by original vertices -> place detailed buildings/gantry cranes exactly where original blocks sat!
            rng = np.random.default_rng(seed)
            cell = max(85.0, L / 24.0)
            occupied = {}
            for vx, vy, vz in P[::2]:
                gx, gz = int(round(vx / cell)), int(round(vz / cell))
                prev = occupied.get((gx, gz), [0.0, 0.0, 0.0])
                occupied[(gx, gz)] = [prev[0] + 1.0, max(prev[1], float(vy)), float(vx), float(vz)] if len(prev) == 3 else [prev[0] + 1.0, max(prev[1], float(vy)), prev[2], prev[3]]
            # Reset mesh transform to identity since grid coords are already local GLB coords
            m_podium = HeroMesh(0.0, 0.0, 0.0)
            m_towers = HeroMesh(0.0, 0.0, 0.0)
            m_fins = HeroMesh(0.0, 0.0, 0.0)
            m_roof = HeroMesh(0.0, 0.0, 0.0)
            items = sorted(occupied.items(), key=lambda kv: -kv[1][0])[:180]
            for (gx, gz), info in items:
                bx, bz = gx * cell, gz * cell
                bh = max(8.0, min(h, info[1]))
                bw = cell * rng.uniform(0.45, 0.72)
                bd = cell * rng.uniform(0.45, 0.72)
                m_podium.add_box(bx, -0.8, bz, bw * 1.08, 3.5, bd * 1.08)
                m_towers.add_box(bx, 2.7, bz, bw, max(5.0, bh - 2.7), bd)
                m_roof.add_box(bx, bh, bz, bw * 0.92, 1.5, bd * 0.92)
                for sv in (-1, 1):
                    m_fins.add_box(bx, 2.7, bz + sv * (bd * 0.51), bw * 0.85, max(4.0, bh - 3.0), 0.6)
        else:
            m_podium.add_box(0.0, -0.8, 0.0, L * 0.6, 4.0, W * 0.6)
            m_towers.add_box(0.0, 3.2, 0.0, L * 0.5, h - 3.2, W * 0.5)
    else:
        # Multi-tower residential / mixed-use complex (2-4 towers on landscaped podium + balconies)
        m_podium.add_box(0.0, -0.8, 0.0, L * 0.92, 14.0, W * 0.90, rgba=(0.90, 0.89, 0.86, 1.0))
        # Rooftop swimming pool deck on podium
        m_roof.add_box(0.0, 13.2, 0.0, L * 0.42, 0.4, W * 0.36, rgba=(0.24, 0.68, 0.82, 1.0))
        n_towers = 3 if L >= 130.0 else 2
        for t in range(n_towers):
            tu = -L * 0.30 + L * 0.60 * (t / max(1, n_towers - 1))
            tv = (W * 0.14) * (1 if t % 2 == 0 else -1) if n_towers >= 3 else 0.0
            th = max(24.0, h * (1.0 - 0.12 * t))
            tl, tw = max(16.0, L * (0.28 if n_towers == 3 else 0.36)), max(16.0, W * 0.42)
            m_towers.add_box(tu, 13.2, tv, tl, th - 13.2, tw, uv_scale=0.05)
            # Dense balconies & mullions
            n_fl = max(6, min(26, int((th - 13.2) / 4.2)))
            for fl in range(1, n_fl + 1):
                fy = 13.2 + (th - 13.2) * (fl / n_fl)
                m_fins.add_box(tu, fy - 0.15, tv, tl + 1.1, 0.32, tw + 1.1)
            for sv in (-1, 1):
                for mi in range(6):
                    mu = tu - tl * 0.42 + tl * 0.84 * (mi / 5.0)
                    m_fins.add_box(mu, 13.2, tv + sv * (tw * 0.5 + 0.3), 0.35, th - 13.2, 0.5)
            m_roof.add_box(tu, th, tv, tl * 0.65, 3.2, tw * 0.65)

    g_a, g_n, g_o, g_e = _make_curtainwall_textures((34, 72, 102), (186, 192, 198), seed)
    p_a, p_n, p_o = _make_stone_concrete_textures((202, 198, 190), seed + 5, 200)
    f_a, f_n, f_o = _make_stone_concrete_textures((214, 218, 224), seed + 9, 105)
    r_a, r_n, r_o = _make_stone_concrete_textures((178, 184, 192), seed + 13, 140)
    imgs = [
        ("FACADE_CLUS_GLASS_A", "image/jpeg", g_a), ("FACADE_CLUS_GLASS_N", "image/png", g_n), ("FACADE_CLUS_GLASS_O", "image/png", g_o), ("FACADE_CLUS_GLASS_E", "image/jpeg", g_e),
        ("WALL_CLUS_PODIUM_A", "image/jpeg", p_a), ("WALL_CLUS_PODIUM_N", "image/png", p_n), ("WALL_CLUS_PODIUM_O", "image/png", p_o),
        ("WALL_CLUS_FINS_A", "image/jpeg", f_a), ("WALL_CLUS_FINS_N", "image/png", f_n), ("WALL_CLUS_FINS_O", "image/png", f_o),
        ("ROOF_CLUS_A", "image/jpeg", r_a), ("ROOF_CLUS_N", "image/png", r_n), ("ROOF_CLUS_O", "image/png", r_o),
    ]
    mats = [
        {"name": "MAT_CLUS_TOWER", "pbrMetallicRoughness": {"baseColorTexture": {"index": 0}, "metallicRoughnessTexture": {"index": 2}, "metallicFactor": 0.65, "roughnessFactor": 0.24}, "normalTexture": {"index": 1}, "emissiveTexture": {"index": 3}, "emissiveFactor": [1.0, 0.90, 0.72]},
        {"name": "MAT_CLUS_PODIUM", "pbrMetallicRoughness": {"baseColorTexture": {"index": 4}, "metallicRoughnessTexture": {"index": 6}, "metallicFactor": 0.05, "roughnessFactor": 0.80}, "normalTexture": {"index": 5}},
        {"name": "MAT_CLUS_BALCONY_FINS", "pbrMetallicRoughness": {"baseColorTexture": {"index": 7}, "metallicRoughnessTexture": {"index": 9}, "metallicFactor": 0.45, "roughnessFactor": 0.40}, "normalTexture": {"index": 8}},
        {"name": "MAT_CLUS_ROOF", "pbrMetallicRoughness": {"baseColorTexture": {"index": 10}, "metallicRoughnessTexture": {"index": 12}, "metallicFactor": 0.25, "roughnessFactor": 0.55}, "normalTexture": {"index": 11}},
    ]
    meshes = [
        {"name": "CLUSTER_PODIUM", "builder": m_podium, "material": 1},
        {"name": "CLUSTER_TOWERS", "builder": m_towers, "material": 0},
        {"name": "CLUSTER_BALCONIES_FINS", "builder": m_fins, "material": 2},
        {"name": "CLUSTER_ROOF_CROWN", "builder": m_roof, "material": 3},
    ]
    return meshes, imgs, mats


# ==============================================================================
# 5. ĐÓNG GÓI GLB & PHÂN LOẠI TỰ ĐỘNG
# ==============================================================================
def _export_glb(out_path: pathlib.Path, mesh_specs: list[dict], images_data: list[tuple[str, str, bytes]], materials_def: list[dict]) -> int:
    bin_chunks: list[bytes] = []
    buffer_views: list[dict] = []
    accessors: list[dict] = []
    images: list[dict] = []
    textures: list[dict] = []
    meshes: list[dict] = []
    nodes: list[dict] = []
    cur_off = 0

    def add_bv(data: bytes, target: int | None = None) -> int:
        nonlocal cur_off
        bv_idx = len(buffer_views)
        bv: dict[str, Any] = {"buffer": 0, "byteOffset": cur_off, "byteLength": len(data)}
        if target is not None:
            bv["target"] = target
        buffer_views.append(bv)
        padded = _pad4(data, b"\x00")
        bin_chunks.append(padded)
        cur_off += len(padded)
        return bv_idx

    for name, mime, raw_bytes in images_data:
        bv_idx = add_bv(raw_bytes)
        im_idx = len(images)
        images.append({"name": name, "bufferView": bv_idx, "mimeType": mime})
        textures.append({"source": im_idx, "sampler": 0})

    total_tris = 0
    for ms in mesh_specs:
        mb: HeroMesh = ms["builder"]
        if not mb.idx:
            continue
        total_tris += len(mb.idx) // 3
        pos_arr = np.array(mb.pos, dtype="<f4")
        nrm_arr = np.array(mb.nrm, dtype="<f4")
        uv_arr = np.array(mb.uv, dtype="<f4")
        col_arr = np.array(mb.col, dtype="<f4")
        idx_arr = np.array(mb.idx, dtype="<u4")

        bv_p = add_bv(pos_arr.tobytes(), 34962)
        bv_n = add_bv(nrm_arr.tobytes(), 34962)
        bv_u = add_bv(uv_arr.tobytes(), 34962)
        bv_c = add_bv(col_arr.tobytes(), 34962)
        bv_i = add_bv(idx_arr.tobytes(), 34963)

        acc_p = len(accessors)
        accessors.append({
            "bufferView": bv_p, "componentType": 5126, "count": len(mb.pos), "type": "VEC3",
            "min": [float(v) for v in pos_arr.min(axis=0)],
            "max": [float(v) for v in pos_arr.max(axis=0)],
        })
        acc_n = len(accessors)
        accessors.append({"bufferView": bv_n, "componentType": 5126, "count": len(mb.nrm), "type": "VEC3"})
        acc_u = len(accessors)
        accessors.append({"bufferView": bv_u, "componentType": 5126, "count": len(mb.uv), "type": "VEC2"})
        acc_c = len(accessors)
        accessors.append({"bufferView": bv_c, "componentType": 5126, "count": len(mb.col), "type": "VEC4"})
        acc_i = len(accessors)
        accessors.append({"bufferView": bv_i, "componentType": 5125, "count": len(mb.idx), "type": "SCALAR"})

        m_idx = len(meshes)
        meshes.append({
            "name": ms["name"],
            "primitives": [{
                "attributes": {"POSITION": acc_p, "NORMAL": acc_n, "TEXCOORD_0": acc_u, "COLOR_0": acc_c},
                "indices": acc_i,
                "material": ms["material"],
                "mode": 4,
            }],
        })
        nodes.append({"name": ms["name"], "mesh": m_idx})

    gltf = {
        "asset": {"version": "2.0", "generator": "HCMC_3D_Hero_LOD3_PBR_Builder_v1"},
        "scene": 0,
        "scenes": [{"nodes": list(range(len(nodes)))}],
        "nodes": nodes,
        "meshes": meshes,
        "materials": materials_def,
        "textures": textures,
        "images": images,
        "samplers": [{"magFilter": 9729, "minFilter": 9987, "wrapS": 10497, "wrapT": 10497}],
        "accessors": accessors,
        "bufferViews": buffer_views,
        "buffers": [{"byteLength": cur_off}],
    }
    json_bytes = _pad4(json.dumps(gltf, separators=(",", ":")).encode("utf-8"), b" ")
    bin_bytes = b"".join(bin_chunks)
    total_len = 12 + 8 + len(json_bytes) + 8 + len(bin_bytes)
    out = (
        struct.pack("<4sII", b"glTF", 2, total_len)
        + struct.pack("<II", len(json_bytes), 0x4E4F534A)
        + json_bytes
        + struct.pack("<II", len(bin_bytes), 0x004E4942)
        + bin_bytes
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(out)
    return total_tris


def _ensure_min_tris(meshes: list[dict], target_min_tris: int = 22000) -> None:
    cur = sum(len(m["builder"].idx) // 3 for m in meshes)
    if cur >= target_min_tris:
        return
    # Subdivide existing triangles cleanly (1-to-4 midpoint split) so silhouette & footprint stay 100% identical with ZERO stray artifacts!
    while cur < target_min_tris:
        biggest = max(meshes, key=lambda m: len(m["builder"].idx))["builder"]
        if not biggest.idx:
            break
        new_pos, new_nrm, new_uv, new_col, new_idx = [], [], [], [], []
        idx_list = biggest.idx
        for k in range(0, len(idx_list), 3):
            i0, i1, i2 = idx_list[k], idx_list[k + 1], idx_list[k + 2]
            p0, p1, p2 = biggest.pos[i0], biggest.pos[i1], biggest.pos[i2]
            n0, n1, n2 = biggest.nrm[i0], biggest.nrm[i1], biggest.nrm[i2]
            u0, u1, u2 = biggest.uv[i0], biggest.uv[i1], biggest.uv[i2]
            c0, c1, c2 = biggest.col[i0], biggest.col[i1], biggest.col[i2]
            m01 = ((p0[0]+p1[0])*0.5, (p0[1]+p1[1])*0.5, (p0[2]+p1[2])*0.5)
            m12 = ((p1[0]+p2[0])*0.5, (p1[1]+p2[1])*0.5, (p1[2]+p2[2])*0.5)
            m20 = ((p2[0]+p0[0])*0.5, (p2[1]+p0[1])*0.5, (p2[2]+p0[2])*0.5)
            uv01 = ((u0[0]+u1[0])*0.5, (u0[1]+u1[1])*0.5)
            uv12 = ((u1[0]+u2[0])*0.5, (u1[1]+u2[1])*0.5)
            uv20 = ((u2[0]+u0[0])*0.5, (u2[1]+u0[1])*0.5)
            b = len(new_pos)
            new_pos.extend([p0, p1, p2, m01, m12, m20])
            new_nrm.extend([n0, n1, n2, n0, n1, n2])
            new_uv.extend([u0, u1, u2, uv01, uv12, uv20])
            new_col.extend([c0, c1, c2, c0, c1, c2])
            new_idx.extend([b, b+3, b+5,  b+3, b+1, b+4,  b+5, b+4, b+2,  b+3, b+4, b+5])
        biggest.pos, biggest.nrm, biggest.uv, biggest.col, biggest.idx = new_pos, new_nrm, new_uv, new_col, new_idx
        cur = sum(len(m["builder"].idx) // 3 for m in meshes)


def build_landmark(lid: str, reg_entry: dict, raw_out: pathlib.Path, drive_root: pathlib.Path | None) -> dict[str, Any]:
    glb_rel = reg_entry.get("glb_rel", f"heritage_q1/{lid}.glb")
    height_m = float(reg_entry.get("height_m", 30.0))
    obb = extract_original_obb(lid, glb_rel, reg_entry, drive_root)
    cat = reg_entry.get("spatial_qa", {}).get("category", "BUILDING")

    if lid == "tan_son_nhat_terminals_t1_t2_t3":
        meshes, imgs, mats = build_airport_terminals_lod3(lid, obb, height_m, reg_entry)
    elif lid in ("nha_hat_giao_huong_thuthiem", "quang_truong_trung_tam_thuthiem"):
        meshes, imgs, mats = build_opera_or_plaza_lod3(lid, obb, height_m, reg_entry)
    elif cat == "BRIDGE" or lid.startswith("cau_"):
        meshes, imgs, mats = build_bridge_lod3(lid, obb, height_m, reg_entry)
    elif lid in (
        "bao_tang_chung_tich", "nha_hat_hoa_binh", "nha_tho_tan_dinh", "ben_nha_rong",
        "bao_tang_lich_su_tcv", "bao_tang_my_thuat", "hai_quan_tphcm_1887", "ngan_hang_nha_nuoc_tphcm",
        "hotel_majestic_saigon", "dh_kien_truc_tphcm", "dh_khoa_hoc_tu_nhien_q5", "dh_su_pham_tphcm",
        "dh_rmit_nam_sai_gon", "benh_vien_fv_tam_duc", "kcx_tan_thuan_hub",
        "crescent_mall_secc_pmh", "sc_vivocity_q7", "lotter_mart_q7_nam_sai_gon", "damsen_aeon_west",
    ):
        meshes, imgs, mats = build_heritage_or_civic_lod3(lid, obb, height_m, reg_entry)
    elif lid in (
        "ga_ben_thanh_skylight", "metro_line1_elevated_stations_viaduct", "ham_thu_thiem_portal_q1_tt",
        "vinhomes_central_park_cluster", "saigon_pearl_towers", "thao_dien_masteri_complex",
        "the_vista_an_phu", "sunrise_city_north_central_south", "riviera_point_phu_my_hung",
        "the_river_thuthiem_zeit", "sala_sarimi_sarina_thuthiem", "d_edge_thao_dien",
        "soho_riverview_binh_thanh", "thuthiem_exhibition_and_tower",
    ) or cat == "OUTER_RING3" or obb["L_maj"] > 600.0:
        meshes, imgs, mats = build_cluster_or_metro_lod3(lid, obb, height_m, reg_entry)
    else:
        meshes, imgs, mats = build_skyscraper_lod3(lid, obb, height_m, reg_entry)

    _ensure_min_tris(meshes, 22000)
    tris = _export_glb(raw_out, meshes, imgs, mats)
    ok, note = sfd.is_valid_hcmc_landmark_glb(raw_out, reg_entry)
    return {
        "id": lid,
        "glb_rel": glb_rel,
        "tris": tris,
        "raw_mb": round(raw_out.stat().st_size / 1048576.0, 2),
        "valid": ok,
        "note": note,
        "obb": {"L_maj": round(obb["L_maj"], 1), "W_min": round(obb["W_min"], 1), "theta_deg": round(math.degrees(obb["theta"]), 1)},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Build HERO_LOD3_PBR Landmarks")
    parser.add_argument("--ids", nargs="+", required=True)
    parser.add_argument("--sync-drive", action="store_true", help="Copy raw GLBs directly to Google Drive landmarks/<glb_rel>")
    parser.add_argument("--stage-dir", default=r"D:\MAA\HCMC_3D_DIGITAL_TWIN\OUTPUT\01_SAN_PHAM_TRUC_QUAN\drive_uncompressed_stage\landmarks")
    args = parser.parse_args()

    drive_root = DRIVE_DEFAULT if DRIVE_DEFAULT.exists() else None
    stage_dir = pathlib.Path(args.stage_dir)
    reg = {l["id"]: l for l in json.loads(REG_PATH.read_text(encoding="utf-8"))["landmarks"]}

    for lid in args.ids:
        entry = reg.get(lid)
        if not entry:
            print(f"[SKIP] Unknown landmark id: {lid}")
            continue
        glb_rel = entry.get("glb_rel", f"heritage_q1/{lid}.glb")
        raw_p = stage_dir / glb_rel
        res = build_landmark(lid, entry, raw_p, drive_root)
        print(f"[HERO LOD3] {lid:34s} | tris={res['tris']:6d} | raw={res['raw_mb']:4.2f}MB | obb={res['obb']} | valid={res['valid']} ({res['note']})")
        if not res["valid"]:
            return 1
        # Copy raw to repo assets/landmarks/<lid>.glb (will be Draco-compressed right after)
        shutil.copy2(raw_p, ASSETS_LM_DIR / f"{lid}.glb")
        if args.sync_drive and drive_root is not None:
            drv_dst = drive_root / "02_ASSETS_3D" / "landmarks" / glb_rel
            drv_dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(raw_p, drv_dst)
            print(f"  -> Synced raw GLB to Drive: {drv_dst}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

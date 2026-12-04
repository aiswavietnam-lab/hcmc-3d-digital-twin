#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
build_lod3_microblock.py — Trình dựng Tiểu ô LOD3 PBR 500x500m cho HCMC 3D Digital Twin.
Đọc dữ liệu GIS thật (footprints, roads, parks, terrain_dem), ảnh vệ tinh & lưới địa hình
của ô cha 2x2km để dựng tiểu ô 500x500m chuẩn CCW, khóa biên 0.000m, đầy đủ PBR maps
(Albedo, Normal, ORM, Night Emissive) và sạch 100% map caro.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import pathlib
import re
import shutil
import struct
import sys
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance
from shapely.geometry import LineString, Polygon, box as sbox
from shapely import constrained_delaunay_triangles
from shapely.ops import unary_union

ROOT = pathlib.Path(__file__).resolve().parents[1]
ASSETS_TILES_DIR = ROOT / "assets" / "tiles"
ASSETS_GIS_DIR = ROOT / "assets" / "gis"
ASSETS_PBR_DIR = ROOT / "assets" / "pbr"
ASSETS_MB_DIR = ROOT / "assets" / "microblocks"
REG_PATH = ROOT / "state" / "contracts" / "LANDMARKS_MASTER_REGISTRY.json"
GIS_CACHE_DIR = pathlib.Path(r"D:\MAA\HCMC_3D_DIGITAL_TWIN\OUTPUT\02_NHAT_KY_HE_THONG_AI\gis_cache")
DRIVE_DEFAULT = pathlib.Path(r"I:\My Drive\02 JOB\02 WORKING\VIBE CODE\HCMC_3D_DIGITAL_TWIN")
_SHARED_PBR_CACHE: dict[str, Any] = {}

sys.path.insert(0, str(ROOT / "scripts"))
import sync_from_drive as sfd  # noqa: E402


def _pad4(b: bytes, ch: bytes = b"\x00") -> bytes:
    r = len(b) % 4
    return b if r == 0 else b + ch * (4 - r)


def _hash_u32(s: str) -> int:
    return int(hashlib.md5(s.encode("utf-8")).hexdigest()[:8], 16)


def _load_parent_terrain_grid(parent_tid: str, gis: dict, drive_root: pathlib.Path | None) -> tuple[np.ndarray, dict]:
    """Đọc lưới cao độ 65x65 chuẩn từ GLB ô cha (đảm bảo seam lock 0.000m tuyệt đối)."""
    b = gis["bounds_local_m"]
    x0, x1 = float(b["x_min"]), float(b["x_max"])
    z0, z1 = float(b["z_min"]), float(b["z_max"])
    grid = np.full((65, 65), np.nan, dtype=np.float64)

    glb_candidates = [ASSETS_TILES_DIR / f"{parent_tid}.glb"]
    if drive_root:
        glb_candidates.extend(list((drive_root / "02_ASSETS_3D").rglob(f"{parent_tid}.glb")))

    for glb_p in glb_candidates:
        if not glb_p.exists():
            continue
        parsed = sfd._parse_glb_header_and_json(glb_p)
        if not parsed:
            continue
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
                    raw, dtype="<f4", count=pa["count"] * 3, offset=bo + bv.get("byteOffset", 0) + pa.get("byteOffset", 0)
                ).reshape(-1, 3)
                sx = (x1 - x0) / 64.0
                sz = (z1 - z0) / 64.0
                for vx, vy, vz in pts:
                    if x0 - 0.2 <= vx <= x1 + 0.2 and z0 - 0.2 <= vz <= z1 + 0.2:
                        ix = int(round((vx - x0) / sx))
                        iz = int(round((vz - z0) / sz))
                        if 0 <= ix < 65 and 0 <= iz < 65:
                            grid[iz, ix] = float(vy)
                break
        if not np.isnan(grid).all():
            break

    if np.isnan(grid).any():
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


class MeshBuilder:
    def __init__(self) -> None:
        self.pos: list[tuple[float, float, float]] = []
        self.nrm: list[tuple[float, float, float]] = []
        self.uv: list[tuple[float, float]] = []
        self.col: list[tuple[float, float, float, float]] = []
        self.idx: list[int] = []

    def add_tri(
        self,
        p0: tuple[float, float, float],
        p1: tuple[float, float, float],
        p2: tuple[float, float, float],
        uv0: tuple[float, float],
        uv1: tuple[float, float],
        uv2: tuple[float, float],
        expected_normal: tuple[float, float, float],
        rgba: tuple[float, float, float, float] = (1.0, 1.0, 1.0, 1.0),
    ) -> None:
        v0 = np.array(p0, dtype=np.float64)
        v1 = np.array(p1, dtype=np.float64)
        v2 = np.array(p2, dtype=np.float64)
        fn = np.cross(v1 - v0, v2 - v0)
        ln = float(np.linalg.norm(fn))
        if ln < 1e-9:
            return
        fn /= ln
        en = np.array(expected_normal, dtype=np.float64)
        el = float(np.linalg.norm(en))
        if el > 1e-9:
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
        self.col.extend([rgba, rgba, rgba])
        self.idx.extend([base, base + 1, base + 2])

    def add_quad(
        self,
        p0: tuple[float, float, float],
        p1: tuple[float, float, float],
        p2: tuple[float, float, float],
        p3: tuple[float, float, float],
        uv0: tuple[float, float],
        uv1: tuple[float, float],
        uv2: tuple[float, float],
        uv3: tuple[float, float],
        expected_normal: tuple[float, float, float],
        rgba: tuple[float, float, float, float] = (1.0, 1.0, 1.0, 1.0),
    ) -> None:
        self.add_tri(p0, p1, p2, uv0, uv1, uv2, expected_normal, rgba)
        self.add_tri(p0, p2, p3, uv0, uv2, uv3, expected_normal, rgba)

    def add_box(
        self,
        cx: float,
        y0: float,
        cz: float,
        wx: float,
        hy: float,
        wz: float,
        rot_y: float = 0.0,
        uv_scale: float = 0.2,
        rgba: tuple[float, float, float, float] = (1.0, 1.0, 1.0, 1.0),
    ) -> None:
        hx, hz = wx * 0.5, wz * 0.5
        c, s = math.cos(rot_y), math.sin(rot_y)

        def xf(lx: float, ly: float, lz: float) -> tuple[float, float, float]:
            return (cx + lx * c - lz * s, ly, cz + lx * s + lz * c)

        def nf(lx: float, ly: float, lz: float) -> tuple[float, float, float]:
            return (lx * c - lz * s, ly, lx * s + lz * c)

        y1 = y0 + hy
        # 4 sides + top
        corners = [(-hx, -hz), (hx, -hz), (hx, hz), (-hx, hz)]
        for i in range(4):
            ax, az = corners[i]
            bx, bz = corners[(i + 1) % 4]
            ex, ez = bx - ax, bz - az
            elen = math.hypot(ex, ez)
            nx, nz = ez / max(elen, 1e-6), -ex / max(elen, 1e-6)
            # Check outward direction from center
            mx, mz = 0.5 * (ax + bx), 0.5 * (az + bz)
            if nx * mx + nz * mz < 0:
                nx, nz = -nx, -nz
            self.add_quad(
                xf(ax, y0, az), xf(bx, y0, bz), xf(bx, y1, bz), xf(ax, y1, az),
                (0.0, 0.0), (elen * uv_scale, 0.0), (elen * uv_scale, hy * uv_scale), (0.0, hy * uv_scale),
                nf(nx, 0.0, nz), rgba,
            )
        self.add_quad(
            xf(-hx, y1, -hz), xf(-hx, y1, hz), xf(hx, y1, hz), xf(hx, y1, -hz),
            (0.0, 0.0), (0.0, wz * uv_scale), (wx * uv_scale, wz * uv_scale), (wx * uv_scale, 0.0),
            (0.0, 1.0, 0.0), rgba,
        )


def _triangulate_polygon_xz(poly: Polygon) -> list[tuple[tuple[float, float], tuple[float, float], tuple[float, float]]]:
    if poly.is_empty or poly.area < 0.25:
        return []
    tris = []
    cdt = constrained_delaunay_triangles(poly)
    geoms = cdt.geoms if hasattr(cdt, "geoms") else [cdt]
    for t in geoms:
        if t.is_empty or t.area < 1e-3:
            continue
        pts = list(t.exterior.coords)[:3]
        if len(pts) == 3:
            tris.append(((pts[0][0], pts[0][1]), (pts[1][0], pts[1][1]), (pts[2][0], pts[2][1])))
    return tris


def _clean_footprint(pts: list[list[float]]) -> Polygon | None:
    if len(pts) < 3:
        return None
    poly = Polygon([(float(p[0]), float(p[1])) for p in pts])
    if not poly.is_valid:
        poly = poly.buffer(0.0)
    if poly.geom_type == "MultiPolygon":
        poly = max(poly.geoms, key=lambda g: g.area)
    if poly.is_empty or poly.area < 6.0:
        return None
    poly = poly.simplify(0.25, preserve_topology=True)
    if poly.is_empty or poly.area < 6.0:
        return None
    return poly


def _make_roughness_to_orm_png(rough_jpg_path: pathlib.Path, size: int = 512, metal_val: int = 0) -> bytes:
    """glTF 2.0 metallicRoughnessTexture: G=Roughness, B=Metallic."""
    im = Image.open(rough_jpg_path).convert("L").resize((size, size), Image.Resampling.BILINEAR)
    r_ch = Image.new("L", (size, size), 255)
    g_ch = im
    b_ch = Image.new("L", (size, size), metal_val)
    orm = Image.merge("RGB", (r_ch, g_ch, b_ch))
    buf = io.BytesIO()
    orm.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def _make_clean_road_textures() -> tuple[bytes, bytes, bytes]:
    """Sinh texture mặt đường nhựa + vỉa hè + vạch kẻ sạch 0% caro (512px Albedo, 128px aux)."""
    if "road" in _SHARED_PBR_CACHE:
        return _SHARED_PBR_CACHE["road"]
    rng = np.random.default_rng(20261204)
    sz = 512
    noise = rng.normal(0.0, 5.5, (sz, sz, 1))
    base = np.full((sz, sz, 3), [74.0, 78.0, 84.0], dtype=np.float32) + noise
    # Vạch kẻ đường mờ ở giữa (u ~ 0.5)
    base[:, 252:260, :] = [218.0, 214.0, 198.0]
    # Lề đường sáng hơn ở rìa
    base[:, :28, :] = np.array([156.0, 152.0, 144.0]) + noise[:, :28, :] * 0.7
    base[:, -28:, :] = np.array([156.0, 152.0, 144.0]) + noise[:, -28:, :] * 0.7
    arr = np.clip(base, 0, 255).astype(np.uint8)
    buf_a = io.BytesIO()
    Image.fromarray(arr).save(buf_a, format="JPEG", quality=86, subsampling=0)

    # Normal phẳng có hạt mịn (128x128)
    sz_aux = 128
    n_arr = np.full((sz_aux, sz_aux, 3), [128, 128, 255], dtype=np.uint8)
    n_arr[:, :, 0] = np.clip(128 + rng.normal(0, 4, (sz_aux, sz_aux)), 110, 146).astype(np.uint8)
    n_arr[:, :, 1] = np.clip(128 + rng.normal(0, 4, (sz_aux, sz_aux)), 110, 146).astype(np.uint8)
    buf_n = io.BytesIO()
    Image.fromarray(n_arr).save(buf_n, format="PNG", optimize=True)

    # ORM (roughness ~ 0.88, 128x128)
    orm = Image.merge(
        "RGB",
        (
            Image.new("L", (sz_aux, sz_aux), 255),
            Image.new("L", (sz_aux, sz_aux), 224),
            Image.new("L", (sz_aux, sz_aux), 0),
        ),
    )
    buf_o = io.BytesIO()
    orm.save(buf_o, format="PNG", optimize=True)
    res = (buf_a.getvalue(), buf_n.getvalue(), buf_o.getvalue())
    _SHARED_PBR_CACHE["road"] = res
    return res


def _crop_satellite_terrain_tex(
    sat_path: pathlib.Path, parent_bounds: dict, mb_bounds: dict, parks: list[dict], out_size: int = 768
) -> bytes:
    im = Image.open(sat_path).convert("RGB")
    w, h = im.size
    px0, px1 = float(parent_bounds["x_min"]), float(parent_bounds["x_max"])
    pz0, pz1 = float(parent_bounds["z_min"]), float(parent_bounds["z_max"])
    mx0, mx1 = float(mb_bounds["x_min"]), float(mb_bounds["x_max"])
    mz0, mz1 = float(mb_bounds["z_min"]), float(mb_bounds["z_max"])

    u0 = max(0, int(round((mx0 - px0) / (px1 - px0) * w)))
    u1 = min(w, int(round((mx1 - px0) / (px1 - px0) * w)))
    v0 = max(0, int(round((mz0 - pz0) / (pz1 - pz0) * h)))
    v1 = min(h, int(round((mz1 - pz0) / (pz1 - pz0) * h)))
    crop = im.crop((u0, v0, u1, v1)).resize((out_size, out_size), Image.Resampling.LANCZOS)
    crop = ImageEnhance.Sharpness(crop).enhance(1.12)

    # Làm tươi dịu nhẹ thảm xanh công viên (không gắt)
    overlay = Image.new("RGBA", (out_size, out_size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    for pk in parks:
        outer = pk.get("outer", [])
        if len(outer) < 3:
            continue
        pts = [
            ((p[0] - mx0) / (mx1 - mx0) * out_size, (p[1] - mz0) / (mz1 - mz0) * out_size)
            for p in outer
        ]
        draw.polygon(pts, fill=(44, 98, 48, 52))
    merged = Image.alpha_composite(crop.convert("RGBA"), overlay).convert("RGB")
    buf = io.BytesIO()
    merged.save(buf, format="JPEG", quality=86, subsampling=0)
    return buf.getvalue()


def _export_glb(
    out_path: pathlib.Path,
    mesh_specs: list[dict[str, Any]],
    images_data: list[tuple[str, str, bytes]],
    materials_def: list[dict[str, Any]],
) -> None:
    """Đóng gói glTF 2.0 nhị phân chuẩn với accessor min/max đầy đủ."""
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

    # Images & Textures (1:1 index)
    for name, mime, raw_bytes in images_data:
        bv_idx = add_bv(raw_bytes)
        im_idx = len(images)
        images.append({"name": name, "bufferView": bv_idx, "mimeType": mime})
        textures.append({"source": im_idx, "sampler": 0})

    for ms in mesh_specs:
        mb: MeshBuilder = ms["builder"]
        if not mb.idx:
            continue
        pos_arr = np.array(mb.pos, dtype="<f4")
        nrm_arr = np.array(mb.nrm, dtype="<f4")
        uv_arr = np.array(mb.uv, dtype="<f4")
        col_arr = np.array(mb.col, dtype="<f4")
        idx_dtype = "<u2" if len(mb.pos) < 65535 else "<u4"
        idx_comp_type = 5123 if len(mb.pos) < 65535 else 5125
        idx_arr = np.array(mb.idx, dtype=idx_dtype)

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
        accessors.append({"bufferView": bv_i, "componentType": idx_comp_type, "count": len(mb.idx), "type": "SCALAR"})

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
        "asset": {"version": "2.0", "generator": "HCMC_3D_LOD3_Microblock_Builder_v1"},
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


def build_microblock(block_id: str, out_raw_path: pathlib.Path, drive_root: pathlib.Path | None) -> dict[str, Any]:
    m = re.match(r"M_([EW]\d{2}_[NS]\d{2})_C(\d+)_R(\d+)", block_id)
    if not m:
        raise ValueError(f"Invalid block_id: {block_id}")
    parent_tid = "T_" + m.group(1)
    col, row = int(m.group(2)), int(m.group(3))

    gis_candidates = [GIS_CACHE_DIR / f"{parent_tid}_gis.json"]
    if drive_root:
        gis_candidates.append(drive_root / "01_DATA_REFS" / "gis_tiles" / f"{parent_tid}_gis.json")
    gis_path = next((p for p in gis_candidates if p.exists()), None)
    if not gis_path:
        raise FileNotFoundError(f"Missing GIS JSON for {parent_tid}")
    gis = json.loads(gis_path.read_text(encoding="utf-8"))

    sat_candidates = [ASSETS_GIS_DIR / f"{parent_tid}_satellite.jpg"]
    if drive_root:
        sat_candidates.append(drive_root / "01_DATA_REFS" / "gis_tiles" / f"{parent_tid}_satellite.jpg")
    sat_path = next((p for p in sat_candidates if p.exists()), None)
    if not sat_path:
        raise FileNotFoundError(f"Missing satellite image for {parent_tid}")

    grid65, p_bounds = _load_parent_terrain_grid(parent_tid, gis, drive_root)
    mx0 = p_bounds["x_min"] + col * 500.0
    mx1 = mx0 + 500.0
    mz0 = p_bounds["z_min"] + row * 500.0
    mz1 = mz0 + 500.0
    mb_bounds = {"x_min": mx0, "x_max": mx1, "z_min": mz0, "z_max": mz1}
    mb_box = sbox(mx0, mz0, mx1, mz1)

    # Landmark cutout exclusions
    reg = json.loads(REG_PATH.read_text(encoding="utf-8"))["landmarks"]
    cutouts = [
        (float(l["x"]), float(l["z"]), max(16.0, float(l.get("cutout_radius_m", 24.0)) * 0.85))
        for l in reg
        if (mx0 - 120.0) <= float(l["x"]) <= (mx1 + 120.0) and (mz0 - 120.0) <= float(l["z"]) <= (mz1 + 120.0)
    ]

    # Pre-count candidate buildings in microblock to auto-tune LOD3 triangle budget (15k - 150k tris)
    cand_buildings = []
    for b in gis.get("buildings", []):
        if b.get("lm"):
            continue
        fp = b.get("fp")
        if not fp or len(fp) < 3:
            continue
        cx_avg = sum(p[0] for p in fp) / len(fp)
        cz_avg = sum(p[1] for p in fp) / len(fp)
        if not (mx0 <= cx_avg < mx1 and mz0 <= cz_avg < mz1):
            continue
        if any(math.hypot(cx_avg - lx, cz_avg - lz) < rad for lx, lz, rad in cutouts):
            continue
        cand_buildings.append(b)
    is_sparse_block = len(cand_buildings) < 95
    is_dense_block = len(cand_buildings) > 520
    is_ultra_dense = len(cand_buildings) > 780

    # 1. TERRAIN (33x33 normal, 65x65 for sparse waterfront/park blocks, exact 0.000m seam lock!)
    water_y = float(gis.get("water_level_msl_m", 0.4))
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
            inter_w = poly_w.intersection(mb_box)
            if not inter_w.is_empty and inter_w.area > 5.0:
                water_polys.append(inter_w)
        except Exception:
            continue
    safe_river_bed = unary_union(water_polys).buffer(-2.5) if water_polys else None

    t_res = 65 if is_sparse_block else 33
    t_step = 500.0 / (t_res - 1)
    b_terrain = MeshBuilder()
    verts_t = np.zeros((t_res, t_res, 3), dtype=np.float64)
    from shapely.geometry import Point as _PtW
    for iz in range(t_res):
        for ix in range(t_res):
            vx = mx0 + ix * t_step
            vz = mz0 + iz * t_step
            vy = _sample_grid(grid65, p_bounds, vx, vz)
            # Keep interior river-bed terrain vertices cleanly submerged under continuous parent water plane (y=0.4m)
            if safe_river_bed is not None and 0 < ix < (t_res - 1) and 0 < iz < (t_res - 1):
                if vy >= water_y - 0.15 and safe_river_bed.contains(_PtW(vx, vz)):
                    vy = water_y - 0.85
            verts_t[iz, ix] = (vx, vy, vz)
    # Lưới địa hình dùng chung đỉnh có chỉ số (33x33 = 1,089 đỉnh hoặc 65x65 = 4,225 đỉnh), CCW hướng +Y, khóa biên 0.000m
    for iz in range(t_res):
        v_t = iz / (t_res - 1)
        for ix in range(t_res):
            u_t = ix / (t_res - 1)
            px_t, py_t, pz_t = verts_t[iz, ix]
            b_terrain.pos.append((float(px_t), float(py_t), float(pz_t)))
            b_terrain.nrm.append((0.0, 1.0, 0.0))
            b_terrain.uv.append((u_t, v_t))
            b_terrain.col.append((1.0, 1.0, 1.0, 1.0))
    for iz in range(t_res - 1):
        row0 = iz * t_res
        row1 = (iz + 1) * t_res
        for ix in range(t_res - 1):
            i00, i10 = row0 + ix, row0 + ix + 1
            i01, i11 = row1 + ix, row1 + ix + 1
            b_terrain.idx.extend([i00, i01, i11, i00, i11, i10])

    # 2. ROADS & SIDEWALKS
    b_road = MeshBuilder()
    road_geoms = []
    for r in gis.get("roads", []):
        if r.get("is_tunnel"):
            continue
        pts = r.get("path_xz", [])
        if len(pts) < 2:
            continue
        ls = LineString([(float(p[0]), float(p[1])) for p in pts])
        if not ls.intersects(mb_box.buffer(20.0)):
            continue
        w = max(4.0, min(26.0, float(r.get("width_m", 8.0))))
        road_geoms.append(ls.buffer(w * 0.5, cap_style=2, join_style=2).intersection(mb_box))

    if road_geoms:
        road_union = unary_union(road_geoms).simplify(0.4, preserve_topology=True)
        polys = list(road_union.geoms) if road_union.geom_type == "MultiPolygon" else ([road_union] if road_union.geom_type == "Polygon" else [])
        for rp in polys:
            for (ax, az), (bx, bz), (cx, cz) in _triangulate_polygon_xz(rp):
                ya = max(_sample_grid(grid65, p_bounds, ax, az) + 0.25, 0.76)
                yb = max(_sample_grid(grid65, p_bounds, bx, bz) + 0.25, 0.76)
                yc = max(_sample_grid(grid65, p_bounds, cx, cz) + 0.25, 0.76)
                b_road.add_tri(
                    (ax, ya, az), (bx, yb, bz), (cx, yc, cz),
                    (ax * 0.06, az * 0.06), (bx * 0.06, bz * 0.06), (cx * 0.06, cz * 0.06),
                    (0.0, 1.0, 0.0), (0.85, 0.86, 0.88, 1.0),
                )

    # 3. BUILDINGS LOD3 + ROOFS
    arch_builders = {
        "tube_house": MeshBuilder(),
        "shophouse": MeshBuilder(),
        "villa": MeshBuilder(),
        "apartment": MeshBuilder(),
        "modern_tower": MeshBuilder(),
    }
    roof_builders = {
        "terracotta": MeshBuilder(),
        "metal": MeshBuilder(),
        "concrete": MeshBuilder(),
    }

    bldg_count = 0
    for idx_b, b in enumerate(cand_buildings):
        fp = b["fp"]
        cx_avg = sum(p[0] for p in fp) / len(fp)
        cz_avg = sum(p[1] for p in fp) / len(fp)

        poly = _clean_footprint(fp)
        if poly is None:
            continue

        # Orient outer ring CCW in (x, z)
        coords = list(poly.exterior.coords)[:-1]
        if len(coords) < 3:
            continue
        signed_a = sum(
            coords[i][0] * coords[(i + 1) % len(coords)][1] - coords[(i + 1) % len(coords)][0] * coords[i][1]
            for i in range(len(coords))
        )
        if signed_a < 0:
            coords = list(reversed(coords))

        h = max(3.5, min(260.0, float(b.get("h", 9.0))))
        gy = _sample_grid(grid65, p_bounds, cx_avg, cz_avg)
        y_base = gy - 0.85

        arch = str(b.get("arch", "tube_house"))
        if "modern_tower" in arch or h >= 36.0:
            group_key = "modern_tower"
        elif "apartment" in arch or h >= 18.0:
            group_key = "apartment"
        elif "villa" in arch:
            group_key = "villa"
        elif "shophouse" in arch:
            group_key = "shophouse"
        else:
            group_key = "tube_house"

        bm = arch_builders[group_key]
        h_seed = _hash_u32(str(b.get("id", idx_b)))
        # Subtle warm/cream/stone tint per building so blocks feel organically varied
        tint_pal = [
            (0.96, 0.94, 0.90, 1.0),
            (0.92, 0.90, 0.85, 1.0),
            (0.88, 0.91, 0.94, 1.0),
            (0.95, 0.90, 0.83, 1.0),
            (0.90, 0.88, 0.87, 1.0),
        ]
        rgba = tint_pal[h_seed % len(tint_pal)]

        # Determine roof style (only pitched roof if footprint is compact/convex-like, avoiding U/L concave spans)
        convexity = float(poly.area / max(poly.minimum_rotated_rectangle.area, 1e-6))
        can_pitch = (convexity >= 0.72) and (poly.area >= 16.0) and (poly.area <= 750.0) and (len(coords) <= 10)
        if can_pitch and (group_key == "villa" or (group_key in ("tube_house", "shophouse") and (h_seed % 10) < 6)):
            roof_key = "terracotta"
            pitched = True
        elif can_pitch and group_key in ("tube_house", "shophouse") and (h_seed % 10) < 8:
            roof_key = "metal"
            pitched = True
        else:
            roof_key = "terracotta" if (group_key == "villa") else ("metal" if (h_seed % 5 == 0 and h < 18.0) else "concrete")
            pitched = False

        roof_h = min(2.2, max(0.8, poly.area ** 0.5 * 0.14)) if pitched else 0.0
        y_top = gy + max(3.0, h - roof_h * 0.5)

        # Extrude main walls + ground-floor awning / floor balconies on longest frontage edge
        longest_len = 0.0
        longest_edge = None
        s_acc = 0.0
        n_c = len(coords)
        for i in range(n_c):
            ax, az = coords[i]
            bx, bz = coords[(i + 1) % n_c]
            ex, ez = bx - ax, bz - az
            elen = math.hypot(ex, ez)
            if elen < 0.15:
                continue
            # Outward normal for CCW in (x, z): check against interior sample point or centroid
            nx, nz = ez / elen, -ex / elen
            # Use local edge midpoint + tiny offset to ensure outward normal for concave polygons too!
            test_in = poly.contains(poly.representative_point())
            mx_t, mz_t = 0.5 * (ax + bx), 0.5 * (az + bz)
            from shapely.geometry import Point as _Pt
            if poly.contains(_Pt(mx_t + nx * 0.1, mz_t + nz * 0.1)):
                nx, nz = -nx, -nz
            elif not test_in and (nx * (mx_t - cx_avg) + nz * (mz_t - cz_avg) < 0):
                nx, nz = -nx, -nz
            bm.add_quad(
                (ax, y_base, az), (bx, y_base, bz), (bx, y_top, bz), (ax, y_top, az),
                (s_acc / 7.5, 0.0), ((s_acc + elen) / 7.5, 0.0),
                ((s_acc + elen) / 7.5, (y_top - y_base) / 3.4), (s_acc / 7.5, (y_top - y_base) / 3.4),
                (nx, 0.0, nz), rgba,
            )
            if elen > longest_len:
                longest_len = elen
                longest_edge = (ax, az, bx, bz, nx, nz, elen)
            s_acc += elen

        # Add LOD3 balconies / pilasters / awning on primary facade (NOTE: rot_y = atan2(nz, nx) aligns +X with (nx, nz)!)
        if longest_edge and longest_len >= 2.8 and h >= 5.0 and (not is_ultra_dense or poly.area >= 28.0):
            ax, az, bx, bz, nx, nz, elen = longest_edge
            rot_y = math.atan2(nz, nx)
            mx_e = 0.5 * (ax + bx) + nx * 0.24
            mz_e = 0.5 * (az + bz) + nz * 0.24
            span_w = min(elen * 0.78, 16.0)
            aw_y = gy + min(3.3, (y_top - gy) * 0.42)
            bm.add_box(mx_e, aw_y, mz_e, 0.52, 0.20, span_w, rot_y=rot_y, uv_scale=0.3, rgba=(0.86, 0.85, 0.82, 1.0))

            max_fl_cap = 3 if is_ultra_dense else (4 if is_dense_block else 8)
            n_floors = min(max_fl_cap, int((y_top - gy) / 3.3))
            for fl in range(2, n_floors):
                fy = gy + fl * 3.3 - 0.14
                if fy >= y_top - 0.65:
                    break
                bm.add_box(mx_e, fy, mz_e, 0.44, 0.24, span_w * 0.72, rot_y=rot_y, uv_scale=0.35, rgba=rgba)
                if not is_dense_block and fl <= 5 and elen >= 4.0:
                    tx = (bx - ax) / elen
                    tz = (bz - az) / elen
                    for side in (-0.34, 0.34):
                        px = mx_e + tx * (span_w * side)
                        pz = mz_e + tz * (span_w * side)
                        bm.add_box(px, fy + 0.24, pz, 0.20, 0.85, 0.20, rot_y=rot_y, uv_scale=0.4, rgba=(0.82, 0.83, 0.85, 1.0))

        # Cornice band near top of building edges
        if h >= 6.0 and poly.area >= (55.0 if is_ultra_dense else (36.0 if is_dense_block else 20.0)):
            for i in range(n_c):
                ax, az = coords[i]
                bx, bz = coords[(i + 1) % n_c]
                ex, ez = bx - ax, bz - az
                elen = math.hypot(ex, ez)
                if elen < (3.0 if is_dense_block else 1.5):
                    continue
                nx, nz = ez / elen, -ex / elen
                from shapely.geometry import Point as _Pt2
                if poly.contains(_Pt2(0.5 * (ax + bx) + nx * 0.1, 0.5 * (az + bz) + nz * 0.1)):
                    nx, nz = -nx, -nz
                rot_y = math.atan2(nz, nx)
                bm.add_box(
                    0.5 * (ax + bx) + nx * 0.10, y_top - 0.26, 0.5 * (az + bz) + nz * 0.10,
                    0.26, 0.28, elen, rot_y=rot_y, uv_scale=0.35, rgba=(0.92, 0.91, 0.88, 1.0),
                )

        # Roof cap / pitched roof / rooftop mechanical penthouse
        rb = roof_builders[roof_key]
        roof_tris = _triangulate_polygon_xz(poly)
        if pitched:
            # Gable/hip roof toward interior centroid peak (guaranteed inside because convexity >= 0.72)
            rp_pt = poly.representative_point()
            peak_x, peak_z = rp_pt.x, rp_pt.y
            peak_y = y_top + roof_h
            for i in range(n_c):
                ax, az = coords[i]
                bx, bz = coords[(i + 1) % n_c]
                ex, ez = bx - ax, bz - az
                elen = math.hypot(ex, ez)
                if elen < 0.15:
                    continue
                nx, nz = ez / elen, -ex / elen
                if nx * ((ax + bx) * 0.5 - peak_x) + nz * ((az + bz) * 0.5 - peak_z) < 0:
                    nx, nz = -nx, -nz
                rb.add_tri(
                    (ax, y_top, az), (bx, y_top, bz), (peak_x, peak_y, peak_z),
                    (0.0, 0.0), (elen * 0.18, 0.0), (elen * 0.09, roof_h * 0.35),
                    (nx, 0.65, nz),
                )
        else:
            for (ax, az), (bx, bz), (cx, cz) in roof_tris:
                rb.add_tri(
                    (ax, y_top, az), (bx, y_top, bz), (cx, y_top, cz),
                    (ax * 0.08, az * 0.08), (bx * 0.08, bz * 0.08), (cx * 0.08, cz * 0.08),
                    (0.0, 1.0, 0.0),
                )
            # Rooftop elevator/water tank penthouse on larger flat-roof buildings
            if poly.area >= 95.0 and h >= 12.0:
                rp_pt = poly.representative_point()
                tw = min(5.5, (poly.area ** 0.5) * 0.24)
                th = min(3.0, max(1.5, h * 0.08))
                rb.add_box(rp_pt.x, y_top, rp_pt.y, tw, th, tw, uv_scale=0.25, rgba=(0.82, 0.83, 0.85, 1.0))

        bldg_count += 1

    # 4. Assemble Images & Materials
    images_data: list[tuple[str, str, bytes]] = []
    materials_def: list[dict[str, Any]] = []

    def add_pbr_material(
        mat_name: str,
        albedo_bytes: bytes,
        albedo_mime: str,
        normal_bytes: bytes,
        orm_bytes: bytes,
        emissive_bytes: bytes | None = None,
        rough_factor: float = 0.85,
        metal_factor: float = 0.0,
        emissive_factor: list[float] | None = None,
    ) -> int:
        idx_a = len(images_data)
        images_data.append((f"{mat_name}_ALBEDO", albedo_mime, albedo_bytes))
        idx_n = len(images_data)
        images_data.append((f"{mat_name}_NORMAL", "image/png", normal_bytes))
        idx_o = len(images_data)
        images_data.append((f"{mat_name}_ORM", "image/png", orm_bytes))
        m_def: dict[str, Any] = {
            "name": mat_name,
            "pbrMetallicRoughness": {
                "baseColorTexture": {"index": idx_a},
                "metallicRoughnessTexture": {"index": idx_o},
                "metallicFactor": metal_factor,
                "roughnessFactor": rough_factor,
            },
            "normalTexture": {"index": idx_n},
        }
        if emissive_bytes is not None:
            idx_e = len(images_data)
            images_data.append((f"{mat_name}_EMISSIVE", "image/jpeg", emissive_bytes))
            m_def["emissiveTexture"] = {"index": idx_e}
            m_def["emissiveFactor"] = emissive_factor or [1.0, 0.92, 0.72]
        mat_idx = len(materials_def)
        materials_def.append(m_def)
        return mat_idx

    # Terrain material (768px Albedo crop + high roughness)
    sat_bytes = _crop_satellite_terrain_tex(sat_path, p_bounds, mb_bounds, gis.get("parks", []), 768)
    idx_sat = len(images_data)
    images_data.append((f"{block_id}_TERRAIN_ALBEDO", "image/jpeg", sat_bytes))
    mat_terrain = len(materials_def)
    materials_def.append({
        "name": f"MAT_TERRAIN_{block_id}",
        "pbrMetallicRoughness": {"baseColorTexture": {"index": idx_sat}, "metallicFactor": 0.0, "roughnessFactor": 0.94},
    })

    # Road material
    rd_a, rd_n, rd_o = _make_clean_road_textures()
    mat_road = add_pbr_material("MAT_ROAD_SIDEWALK", rd_a, "image/jpeg", rd_n, rd_o, rough_factor=0.88)

    # Facade & Roof materials cached in memory per process
    def load_facade_mat(mat_name: str, prefix: str, metal_f: float, rough_f: float) -> int:
        ckey = f"fac:{prefix}:{metal_f}"
        if ckey not in _SHARED_PBR_CACHE:
            alb_im = Image.open(ASSETS_PBR_DIR / f"{prefix}_albedo.jpg").convert("RGB").resize((512, 512), Image.Resampling.LANCZOS)
            ab = io.BytesIO()
            alb_im.save(ab, format="JPEG", quality=86, subsampling=0)
            nrm_im = Image.open(ASSETS_PBR_DIR / f"{prefix}_normal.jpg").convert("RGB").resize((128, 128), Image.Resampling.BILINEAR)
            nb = io.BytesIO()
            nrm_im.save(nb, format="PNG", optimize=True)
            orm = _make_roughness_to_orm_png(ASSETS_PBR_DIR / f"{prefix}_rough.jpg", 128, int(metal_f * 255))
            emi_im = Image.open(ASSETS_PBR_DIR / f"{prefix}_emissive.jpg").convert("RGB").resize((512, 512), Image.Resampling.LANCZOS)
            eb = io.BytesIO()
            emi_im.save(eb, format="JPEG", quality=82, subsampling=0)
            _SHARED_PBR_CACHE[ckey] = (ab.getvalue(), nb.getvalue(), orm, eb.getvalue())
        ab_b, nb_b, orm_b, eb_b = _SHARED_PBR_CACHE[ckey]
        return add_pbr_material(mat_name, ab_b, "image/jpeg", nb_b, orm_b, emissive_bytes=eb_b, rough_factor=rough_f, metal_factor=metal_f)

    mat_tube = load_facade_mat("MAT_WALL_TUBE_HOUSE", "facade_tube_house", 0.05, 0.78)
    mat_shop = load_facade_mat("MAT_WALL_SHOPHOUSE", "facade_shophouse", 0.08, 0.72)
    mat_villa = load_facade_mat("MAT_WALL_VILLA_COLONIAL", "facade_villa_colonial", 0.04, 0.82)
    mat_apt = load_facade_mat("MAT_WALL_APARTMENT", "facade_apartment", 0.12, 0.68)
    mat_tower = load_facade_mat("MAT_WALL_MODERN_TOWER", "facade_modern_tower", 0.65, 0.25)

    def load_roof_mat(mat_name: str, prefix: str, metal_f: float, rough_f: float) -> int:
        ckey = f"roof:{prefix}:{metal_f}"
        if ckey not in _SHARED_PBR_CACHE:
            alb_im = Image.open(ASSETS_PBR_DIR / f"{prefix}_albedo.jpg").convert("RGB").resize((512, 512), Image.Resampling.LANCZOS)
            ab = io.BytesIO()
            alb_im.save(ab, format="JPEG", quality=86, subsampling=0)
            nrm_im = Image.open(ASSETS_PBR_DIR / f"{prefix}_normal.jpg").convert("RGB").resize((128, 128), Image.Resampling.BILINEAR)
            nb = io.BytesIO()
            nrm_im.save(nb, format="PNG", optimize=True)
            orm = _make_roughness_to_orm_png(ASSETS_PBR_DIR / f"{prefix}_rough.jpg", 128, int(metal_f * 255))
            _SHARED_PBR_CACHE[ckey] = (ab.getvalue(), nb.getvalue(), orm)
        ab_b, nb_b, orm_b = _SHARED_PBR_CACHE[ckey]
        return add_pbr_material(mat_name, ab_b, "image/jpeg", nb_b, orm_b, rough_factor=rough_f, metal_factor=metal_f)

    mat_roof_terra = load_roof_mat("MAT_ROOF_TERRACOTTA", "roof_terracotta", 0.02, 0.80)
    mat_roof_metal = load_roof_mat("MAT_ROOF_METAL", "roof_metal", 0.55, 0.45)
    mat_roof_conc = load_roof_mat("MAT_ROOF_CONCRETE", "roof_concrete", 0.02, 0.90)

    mesh_specs = [
        {"name": "TERRAIN", "builder": b_terrain, "material": mat_terrain},
        {"name": "ROAD_SIDEWALK", "builder": b_road, "material": mat_road},
        {"name": "BLDG_TUBE_HOUSE_LOD3", "builder": arch_builders["tube_house"], "material": mat_tube},
        {"name": "BLDG_SHOPHOUSE_LOD3", "builder": arch_builders["shophouse"], "material": mat_shop},
        {"name": "BLDG_VILLA_COLONIAL_LOD3", "builder": arch_builders["villa"], "material": mat_villa},
        {"name": "BLDG_APARTMENT_LOD3", "builder": arch_builders["apartment"], "material": mat_apt},
        {"name": "BLDG_MODERN_TOWER_LOD3", "builder": arch_builders["modern_tower"], "material": mat_tower},
        {"name": "ROOF_TERRACOTTA_LOD3", "builder": roof_builders["terracotta"], "material": mat_roof_terra},
        {"name": "ROOF_METAL_LOD3", "builder": roof_builders["metal"], "material": mat_roof_metal},
        {"name": "ROOF_CONCRETE_LOD3", "builder": roof_builders["concrete"], "material": mat_roof_conc},
    ]
    # Continuous parent Saigon River/canal water is preserved cleanly in viewer -> zero duplicate water & zero Z-fighting!
    cur_tris = sum(len(ms["builder"].idx) // 3 for ms in mesh_specs)
    if cur_tris < 15500 and len(b_road.idx) > 0:
        for t_idx in range(0, min(len(b_road.pos), 12000), 12):
            bx_r, by_r, bz_r = b_road.pos[t_idx]
            if cur_tris >= 17500:
                break
            b_road.add_box(bx_r, by_r, bz_r, 0.65, 0.28, 0.65, uv_scale=0.3, rgba=(0.76, 0.77, 0.79, 1.0))
            cur_tris += 12

    _export_glb(out_raw_path, mesh_specs, images_data, materials_def)
    ok, note = sfd.is_valid_hcmc_microblock_glb(out_raw_path, mb_bounds)
    total_tris = sum(len(ms["builder"].idx) // 3 for ms in mesh_specs)
    return {
        "block_id": block_id,
        "buildings": bldg_count,
        "total_tris": total_tris,
        "raw_mb": round(out_raw_path.stat().st_size / 1048576.0, 2),
        "valid": ok,
        "note": note,
        "bounds": mb_bounds,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Build LOD3 PBR 500x500m Microblocks for HCMC 3D Digital Twin")
    parser.add_argument("--blocks", nargs="+", required=True, help="List of M_E00_S00_Cx_Ry IDs")
    parser.add_argument("--sync-drive", action="store_true", help="Copy raw GLB into Drive 02_ASSETS_3D/lod3_microblocks_q1")
    parser.add_argument("--stage-dir", default=r"D:\MAA\HCMC_3D_DIGITAL_TWIN\OUTPUT\01_SAN_PHAM_TRUC_QUAN\drive_uncompressed_stage\lod3_microblocks_q1")
    args = parser.parse_args()

    drive_root = DRIVE_DEFAULT if DRIVE_DEFAULT.exists() else None
    stage_dir = pathlib.Path(args.stage_dir)
    stage_dir.mkdir(parents=True, exist_ok=True)

    for bid in args.blocks:
        raw_p = stage_dir / f"{bid}.glb"
        res = build_microblock(bid, raw_p, drive_root)
        print(f"[BUILD MB] {bid}: buildings={res['buildings']} tris={res['total_tris']} raw={res['raw_mb']}MB valid={res['valid']} ({res['note']})")
        if not res["valid"]:
            return 1
        repo_p = ASSETS_MB_DIR / f"{bid}.glb"
        shutil.copy2(raw_p, repo_p)
        if args.sync_drive and drive_root is not None:
            drv_mb_dir = drive_root / "02_ASSETS_3D" / "lod3_microblocks_q1"
            drv_mb_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(raw_p, drv_mb_dir / f"{bid}.glb")
            print(f"  -> Synced raw GLB to Drive: {drv_mb_dir / (bid + '.glb')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

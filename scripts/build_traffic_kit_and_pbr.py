#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
build_traffic_kit_and_pbr.py — Chuẩn bị vật liệu nhựa đường PBR (0% caro) và
bộ mẫu phương tiện + cột đèn đường + đèn tín hiệu giao thông Sài Gòn nén Draco.
"""
from __future__ import annotations

import json
import os
import pathlib
import struct
import subprocess
import sys
from typing import Any

import numpy as np
from PIL import Image, ImageFilter

ROOT = pathlib.Path(__file__).resolve().parents[1]
ASSETS_PBR = ROOT / "assets" / "pbr"
ASSETS_ARCH = ROOT / "assets" / "archetypes"
DRIVE_FCM = pathlib.Path(
    r"I:\My Drive\02 JOB\02 WORKING\VIBE CODE\HCMC_3D_DIGITAL_TWIN\02_ASSETS_3D\saigon_archetypes\flyover_canal_metro"
)
TOOLS_NODE_MODULES = r"D:\MAA\HCMC_3D_DIGITAL_TWIN\tools_env\node_modules"
DRACO_JS = ROOT / "scripts" / "draco_compress_worker.mjs"
TMP_DIR = pathlib.Path(r"D:\MAA\HCMC_3D_DIGITAL_TWIN\OUTPUT\02_NHAT_KY_HE_THONG_AI\tmp")

sys.path.insert(0, str(ROOT / "scripts"))
import sync_from_drive as sfd  # noqa: E402


def _pad4(b: bytes, ch: bytes = b"\x00") -> bytes:
    r = len(b) % 4
    return b if r == 0 else b + ch * (4 - r)


def _tileable_fbm(size: int, seed: int, octaves: list[tuple[int, float]]) -> np.ndarray:
    """Tạo nhiễu liền mạch không chu kỳ caro bằng nội suy tuần hoàn nhiều tần số."""
    rng = np.random.default_rng(seed)
    acc = np.zeros((size, size), dtype=np.float64)
    for freq, amp in octaves:
        grid = rng.uniform(-1.0, 1.0, (freq, freq))
        ys = (np.arange(size) / size) * freq
        xs = (np.arange(size) / size) * freq
        iy0 = np.floor(ys).astype(int) % freq
        ix0 = np.floor(xs).astype(int) % freq
        iy1 = (iy0 + 1) % freq
        ix1 = (ix0 + 1) % freq
        ty = ys - np.floor(ys)
        tx = xs - np.floor(xs)
        sy = ty * ty * (3.0 - 2.0 * ty)
        sx = tx * tx * (3.0 - 2.0 * tx)
        v00 = grid[iy0[:, None], ix0[None, :]]
        v10 = grid[iy0[:, None], ix1[None, :]]
        v01 = grid[iy1[:, None], ix0[None, :]]
        v11 = grid[iy1[:, None], ix1[None, :]]
        interp = (1.0 - sy[:, None]) * ((1.0 - sx[None, :]) * v00 + sx[None, :] * v10) + sy[:, None] * (
            (1.0 - sx[None, :]) * v01 + sx[None, :] * v11
        )
        acc += amp * interp
    return acc


def build_road_asphalt_pbr() -> None:
    ASSETS_PBR.mkdir(parents=True, exist_ok=True)
    sz = 512
    rng = np.random.default_rng(202612041)

    # Nhựa đường đá dăm tự nhiên không sọc/không caro
    fbm = _tileable_fbm(sz, 421, [(4, 0.35), (11, 0.30), (29, 0.22), (71, 0.13)])
    grit = rng.normal(0.0, 0.45, (sz, sz))
    height = 0.55 * fbm + 0.45 * grit

    albedo = np.zeros((sz, sz, 3), dtype=np.float32)
    albedo[:, :, 0] = 56.0 + height * 13.0 + rng.uniform(-3.0, 3.0, (sz, sz))
    albedo[:, :, 1] = 60.0 + height * 13.0 + rng.uniform(-3.0, 3.0, (sz, sz))
    albedo[:, :, 2] = 66.0 + height * 13.5 + rng.uniform(-3.0, 3.0, (sz, sz))
    alb_bytes_im = Image.fromarray(np.clip(albedo, 0, 255).astype(np.uint8)).filter(
        ImageFilter.GaussianBlur(radius=0.35)
    )
    alb_path = ASSETS_PBR / "road_asphalt_albedo.jpg"
    alb_bytes_im.save(alb_path, format="JPEG", quality=88, subsampling=0)

    is_caro, snr = sfd._is_checkerboard_caro_image(alb_path.read_bytes())
    if is_caro:
        raise RuntimeError(f"road_asphalt_albedo.jpg failed anti-caro FFT check (SNR={snr:.1f})")

    # Normal map từ đạo hàm độ cao hạt đá dăm
    dx = np.roll(height, -1, axis=1) - np.roll(height, 1, axis=1)
    dy = np.roll(height, -1, axis=0) - np.roll(height, 1, axis=0)
    strength = 1.65
    nx = -dx * strength
    ny = -dy * strength
    nz = np.ones_like(height)
    nlen = np.sqrt(nx * nx + ny * ny + nz * nz) + 1e-8
    nrm_rgb = np.stack(
        [
            np.clip((nx / nlen * 0.5 + 0.5) * 255.0, 0, 255),
            np.clip((ny / nlen * 0.5 + 0.5) * 255.0, 0, 255),
            np.clip((nz / nlen * 0.5 + 0.5) * 255.0, 0, 255),
        ],
        axis=2,
    ).astype(np.uint8)
    Image.fromarray(nrm_rgb).save(ASSETS_PBR / "road_asphalt_normal.jpg", format="JPEG", quality=88, subsampling=0)

    # Roughness map (0.78..0.94 đá dăm nhựa đường hơi bóng vết bánh xe)
    rough = np.clip(218.0 - height * 22.0, 185, 244).astype(np.uint8)
    Image.fromarray(rough).save(ASSETS_PBR / "road_asphalt_rough.jpg", format="JPEG", quality=86, subsampling=0)
    print(f"[PBR] Built road_asphalt_{{albedo,normal,rough}}.jpg (FFT caro={is_caro}, SNR={snr:.2f})")


def _parse_glb(path: pathlib.Path) -> tuple[bytes, dict, int]:
    raw = path.read_bytes()
    jlen = struct.unpack_from("<I", raw, 12)[0]
    g = json.loads(raw[20 : 20 + jlen].decode("utf-8"))
    return raw, g, 28 + jlen


def _read_acc(raw: bytes, g: dict, bo: int, acc_idx: int) -> np.ndarray:
    acc = g["accessors"][acc_idx]
    bv = g["bufferViews"][acc["bufferView"]]
    comp_map = {5120: "<i1", 5121: "<u1", 5122: "<i2", 5123: "<u2", 5125: "<u4", 5126: "<f4"}
    ncomp_map = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}
    dt = np.dtype(comp_map[acc["componentType"]])
    nc = ncomp_map[acc["type"]]
    off = bo + bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
    stride = bv.get("byteStride") or (dt.itemsize * nc)
    if stride == dt.itemsize * nc:
        arr = np.frombuffer(raw, dtype=dt, count=acc["count"] * nc, offset=off).reshape(acc["count"], nc).copy()
    else:
        arr = np.zeros((acc["count"], nc), dtype=dt)
        for i in range(acc["count"]):
            arr[i] = np.frombuffer(raw, dtype=dt, count=nc, offset=off + i * stride)
    if acc["type"] == "SCALAR":
        return arr.reshape(-1)
    return arr.astype(np.float64)


def _extract_mesh_parts(
    glb_path: pathlib.Path,
    mesh_index: int = 0,
    clip_xz: tuple[float, float, float, float] | None = None,
    skip_materials: set[str] | None = None,
    rec_offset: tuple[float, float, float] | None = None,
    rotate_y_ccw_90: bool = False,
    rotate_y_180: bool = False,
    min_y_ground: bool = True,
    signal_phase_mode: bool = False,
    scale_factor: float = 1.0,
) -> dict[str, np.ndarray]:
    """Tách & chuẩn hóa hình học 1 mẫu phương tiện/trụ đèn thành 1 primitive thống nhất có COLOR_0 & cờ UV."""
    raw, g, bo = _parse_glb(glb_path)
    mesh = g["meshes"][mesh_index]
    mats = g.get("materials", [])

    pos_chunks, nrm_chunks, uv_chunks, col_chunks, idx_chunks = [], [], [], [], []
    v_offset = 0

    for pr in mesh.get("primitives", []):
        mat_idx = pr.get("material", 0)
        mat = mats[mat_idx] if mat_idx < len(mats) else {}
        mat_name = str(mat.get("name", ""))
        if skip_materials and mat_name in skip_materials:
            continue

        attrs = pr["attributes"]
        p = _read_acc(raw, g, bo, attrs["POSITION"])
        n = _read_acc(raw, g, bo, attrs["NORMAL"]) if "NORMAL" in attrs else np.tile([0.0, 1.0, 0.0], (len(p), 1))
        if "indices" in pr:
            tris = _read_acc(raw, g, bo, pr["indices"]).astype(np.int64).reshape(-1, 3)
        else:
            tris = np.arange(len(p), dtype=np.int64).reshape(-1, 3)

        if clip_xz is not None:
            xmin, xmax, zmin, zmax = clip_xz
            cent = (p[tris[:, 0]] + p[tris[:, 1]] + p[tris[:, 2]]) / 3.0
            keep = (
                (cent[:, 0] >= xmin)
                & (cent[:, 0] <= xmax)
                & (cent[:, 2] >= zmin)
                & (cent[:, 2] <= zmax)
            )
            tris = tris[keep]
        if len(tris) == 0:
            continue

        # Flatten triangles for clean non-shared material baking
        tp = p[tris.reshape(-1)].copy()
        tn = n[tris.reshape(-1)].copy()

        bcf = mat.get("pbrMetallicRoughness", {}).get("baseColorFactor", [0.85, 0.85, 0.85, 1.0])
        emi = mat.get("emissiveFactor") or [0.0, 0.0, 0.0]
        is_emi = (mat_name == "emissive_night") or (sum(emi) > 0.25)

        tuv = np.zeros((len(tp), 2), dtype=np.float64)
        if signal_phase_mode and is_emi:
            # Gán nhãn vị trí từng cụm đèn theo chiều X/Y để phân tách Đỏ/Vàng/Xanh trong shader:
            # Đầu đèn tín hiệu ở cụm trái/giữa/phải hoặc trên/dưới
            for ti in range(len(tris)):
                c = tp[ti * 3 : ti * 3 + 3].mean(axis=0)
                if c[0] > 1.8:
                    # Đèn trên cần vươn ngang: 3 bóng xếp dọc/ngang theo X (1.8..3.2m)
                    band = 0.25 if c[0] < 2.25 else (0.50 if c[0] < 2.60 else 0.75)
                elif c[1] < 4.0:
                    # Đèn gắn thân cột thấp hơn (y=3.0..3.6) -> trên là Đỏ, dưới là Vàng/Xanh
                    band = 0.25 if c[1] > 3.30 else (0.50 if c[1] > 3.12 else 0.75)
                else:
                    # Đèn phụ ở y=4.2..5.5
                    band = 0.25 if c[0] < 0.7 else (0.50 if c[0] < 1.25 else 0.75)
                tuv[ti * 3 : ti * 3 + 3, 0] = 2.0  # u = 2.0 đánh dấu bóng đèn tín hiệu
                tuv[ti * 3 : ti * 3 + 3, 1] = band
        else:
            tuv[:, 0] = 1.0 if is_emi else 0.0
            tuv[:, 1] = 0.0

        tcol = np.tile(np.array(bcf[:3], dtype=np.float64), (len(tp), 1))

        # Kiểm tra chiều CCW so với pháp tuyến đỉnh
        v0 = tp[0::3]
        v1 = tp[1::3]
        v2 = tp[2::3]
        fn = np.cross(v1 - v0, v2 - v0)
        an = (tn[0::3] + tn[1::3] + tn[2::3]) / 3.0
        dots = np.sum(fn * an, axis=1)
        loc_idx = np.arange(len(tp), dtype=np.int64).reshape(-1, 3)
        bad = dots < 0.0
        if np.any(bad):
            loc_idx[bad, 1], loc_idx[bad, 2] = loc_idx[bad, 2].copy(), loc_idx[bad, 1].copy()

        pos_chunks.append(tp)
        nrm_chunks.append(tn)
        uv_chunks.append(tuv)
        col_chunks.append(tcol)
        idx_chunks.append(loc_idx.reshape(-1) + v_offset)
        v_offset += len(tp)

    pos = np.vstack(pos_chunks)
    nrm = np.vstack(nrm_chunks)
    uv = np.vstack(uv_chunks)
    col = np.vstack(col_chunks)
    idx = np.concatenate(idx_chunks)

    if rec_offset is not None:
        pos[:, 0] -= rec_offset[0]
        pos[:, 1] -= rec_offset[1]
        pos[:, 2] -= rec_offset[2]
    else:
        cx = 0.5 * (pos[:, 0].min() + pos[:, 0].max())
        cz = 0.5 * (pos[:, 2].min() + pos[:, 2].max())
        pos[:, 0] -= cx
        pos[:, 2] -= cz

    if min_y_ground:
        pos[:, 1] -= pos[:, 1].min()

    if rotate_y_ccw_90:
        # Đưa trục -X (mũi tàu Metro / máy bay) về hướng +Z chuẩn: x' = z, z' = -x
        px, pz = pos[:, 0].copy(), pos[:, 2].copy()
        pos[:, 0], pos[:, 2] = pz, -px
        nx, nz = nrm[:, 0].copy(), nrm[:, 2].copy()
        nrm[:, 0], nrm[:, 2] = nz, -nx
    elif rotate_y_180:
        pos[:, 0] = -pos[:, 0]
        pos[:, 2] = -pos[:, 2]
        nrm[:, 0] = -nrm[:, 0]
        nrm[:, 2] = -nrm[:, 2]

    if abs(scale_factor - 1.0) > 1e-4:
        pos *= scale_factor

    # Chuẩn hóa pháp tuyến độ dài 1
    nl = np.linalg.norm(nrm, axis=1, keepdims=True)
    nl[nl < 1e-8] = 1.0
    nrm = nrm / nl

    return {
        "pos": pos.astype(np.float32),
        "nrm": nrm.astype(np.float32),
        "uv": uv.astype(np.float32),
        "col": col.astype(np.float32),
        "idx": idx.astype(np.uint32),
    }


def _repack_indexed_mesh(d: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    """Hàn đỉnh trùng khớp để tăng tỷ lệ nén Draco mà giữ nguyên COLOR_0/UV."""
    pos, nrm, uv, col, idx = d["pos"], d["nrm"], d["uv"], d["col"], d["idx"]
    # Lượng tử hóa khóa đỉnh theo 1mm + màu + UV
    key_map: dict[tuple[int, ...], int] = {}
    new_pos, new_nrm, new_uv, new_col = [], [], [], []
    remap = np.zeros(len(pos), dtype=np.uint32)
    for i in range(len(pos)):
        k = (
            int(round(float(pos[i, 0]) * 1000)),
            int(round(float(pos[i, 1]) * 1000)),
            int(round(float(pos[i, 2]) * 1000)),
            int(round(float(nrm[i, 0]) * 50)),
            int(round(float(nrm[i, 1]) * 50)),
            int(round(float(nrm[i, 2]) * 50)),
            int(round(float(uv[i, 0]) * 20)),
            int(round(float(uv[i, 1]) * 20)),
            int(round(float(col[i, 0]) * 50)),
            int(round(float(col[i, 1]) * 50)),
            int(round(float(col[i, 2]) * 50)),
        )
        ni = key_map.get(k)
        if ni is None:
            ni = len(new_pos)
            key_map[k] = ni
            new_pos.append(pos[i])
            new_nrm.append(nrm[i])
            new_uv.append(uv[i])
            new_col.append(col[i])
        remap[i] = ni
    return {
        "pos": np.array(new_pos, dtype=np.float32),
        "nrm": np.array(new_nrm, dtype=np.float32),
        "uv": np.array(new_uv, dtype=np.float32),
        "col": np.array(new_col, dtype=np.float32),
        "idx": remap[idx],
    }


def _export_multi_mesh_glb(out_path: pathlib.Path, items: list[tuple[str, dict[str, np.ndarray]]]) -> None:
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

    for name, d in items:
        d = _repack_indexed_mesh(d)
        pos, nrm, uv, col, idx = d["pos"], d["nrm"], d["uv"], d["col"], d["idx"]
        idx_u16 = len(pos) < 65535
        idx_arr = idx.astype(np.uint16 if idx_u16 else np.uint32)
        idx_ct = 5123 if idx_u16 else 5125

        bv_p = add_bv(pos.tobytes(), 34962)
        bv_n = add_bv(nrm.tobytes(), 34962)
        bv_u = add_bv(uv.tobytes(), 34962)
        bv_c = add_bv(col.tobytes(), 34962)
        bv_i = add_bv(idx_arr.tobytes(), 34963)

        ap = len(accs)
        accs.append({
            "bufferView": bv_p, "componentType": 5126, "count": len(pos), "type": "VEC3",
            "min": [float(v) for v in pos.min(axis=0)],
            "max": [float(v) for v in pos.max(axis=0)],
        })
        an = len(accs)
        accs.append({"bufferView": bv_n, "componentType": 5126, "count": len(nrm), "type": "VEC3"})
        au = len(accs)
        accs.append({"bufferView": bv_u, "componentType": 5126, "count": len(uv), "type": "VEC2"})
        ac = len(accs)
        accs.append({"bufferView": bv_c, "componentType": 5126, "count": len(col), "type": "VEC3"})
        ai = len(accs)
        accs.append({"bufferView": bv_i, "componentType": idx_ct, "count": len(idx_arr), "type": "SCALAR"})

        mi = len(meshes)
        meshes.append({
            "name": name,
            "primitives": [{
                "attributes": {"POSITION": ap, "NORMAL": an, "TEXCOORD_0": au, "COLOR_0": ac},
                "indices": ai,
                "material": 0,
                "mode": 4,
            }],
        })
        nodes.append({"name": name, "mesh": mi})

    gltf = {
        "asset": {"version": "2.0", "generator": "HCMC_Traffic_Prototype_Builder_v1"},
        "scene": 0,
        "scenes": [{"nodes": list(range(len(nodes)))}],
        "nodes": nodes,
        "meshes": meshes,
        "materials": [{"name": "SAIGON_TRAFFIC_SHARED", "pbrMetallicRoughness": {"metallicFactor": 0.25, "roughnessFactor": 0.45}}],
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


def build_traffic_prototypes() -> pathlib.Path:
    items: list[tuple[str, dict[str, np.ndarray]]] = []

    # 1. 4 kiểu xe máy Sài Gòn (mũi +Z sẵn trên M01/M02/M04/M06? M01 headlight ở maxZ=+0.68 -> +Z!)
    moto_path = DRIVE_FCM / "saigon_motorbike_stream_lod.glb"
    for out_nm, m_idx in [
        ("PROTO_MOTO_0", 0),
        ("PROTO_MOTO_1", 1),
        ("PROTO_MOTO_2", 3),
        ("PROTO_MOTO_3", 5),
    ]:
        items.append((out_nm, _extract_mesh_parts(moto_path, mesh_index=m_idx)))

    # 2. Xe buýt & Taxi Sài Gòn (cắt quanh grid_offset_xz)
    bus_path = DRIVE_FCM / "saigon_bus_and_vinbus_vehicles.glb"
    bus_specs = [
        ("PROTO_BUS_VINBUS", (-13.5, -8.5), 2.5, 6.8),
        ("PROTO_BUS_DOUBLE", (-4.5, -8.5), 2.5, 6.8),
        ("PROTO_BUS_SAMCO", (4.5, -8.5), 2.5, 6.8),
        ("PROTO_TAXI_VINASUN", (-4.5, 8.5), 2.0, 3.5),
        ("PROTO_TAXI_XANHSM", (4.5, 8.5), 2.0, 3.5),
        ("PROTO_TAXI_MAILINH", (13.5, 8.5), 2.0, 3.5),
    ]
    for nm, (cx, cz), dx, dz in bus_specs:
        items.append((nm, _extract_mesh_parts(
            bus_path, mesh_index=0,
            clip_xz=(cx - dx, cx + dx, cz - dz, cz + dz),
            rec_offset=(cx, 0.0, cz),
        )))

    # 3. Đoàn tàu Metro Số 1 3 toa (bỏ qua cây/bồn cây trang trí đi kèm)
    metro_path = DRIVE_FCM / "metro_line1_train_3car.glb"
    items.append(("PROTO_METRO_TRAIN_3CAR", _extract_mesh_parts(
        metro_path, mesh_index=0,
        clip_xz=(-32.5, 32.5, -1.95, 1.95),
        skip_materials={"foliage_leaf", "bark"},
        rec_offset=(0.0, 0.0, 0.0),
        rotate_y_ccw_90=True,
    )))

    # 4. Tàu sông & Sà lan Sài Gòn
    wb_path = DRIVE_FCM / "saigon_waterbus_and_barge.glb"
    for nm, (cx, cz), dx, dz in [
        ("PROTO_BOAT_WATERBUS", (-15.0, -12.0), 4.5, 11.5),
        ("PROTO_BOAT_CRUISE", (0.0, -12.0), 4.8, 12.2),
        ("PROTO_BOAT_BARGE", (15.0, -12.0), 4.8, 12.6),
    ]:
        items.append((nm, _extract_mesh_parts(
            wb_path, mesh_index=0,
            clip_xz=(cx - dx, cx + dx, cz - dz, cz + dz),
            rec_offset=(cx, 0.0, cz),
        )))

    # 5. Máy bay Airbus A321neo (thu nhỏ nhẹ cho sân bay Tân Sơn Nhất đúng kích thước thật)
    air_path = DRIVE_FCM / "airport_aircraft_lod_kit.glb"
    items.append(("PROTO_AIRCRAFT_A321", _extract_mesh_parts(
        air_path, mesh_index=0,
        clip_xz=(-72.0, -32.0, -23.0, 23.0),
        skip_materials={"foliage_leaf", "bark"},
        rec_offset=(-52.0, 0.0, 0.0),
        rotate_y_ccw_90=True,
    )))

    # 6. Cột đèn đường đơn, đèn đôi dải phân cách & trụ đèn tín hiệu giao thông (bỏ qua bồn cây trang trí dưới chân trụ)
    lt_path = DRIVE_FCM / "streetlights_and_traffic_signals.glb"
    items.append(("PROTO_LIGHT_SINGLE", _extract_mesh_parts(
        lt_path, mesh_index=0,
        skip_materials={"foliage_leaf", "bark"},
        clip_xz=(-0.9, 4.6, -0.7, 0.7),
        rec_offset=(0.0, 0.0, 0.0),
    )))
    items.append(("PROTO_LIGHT_DOUBLE", _extract_mesh_parts(
        lt_path, mesh_index=1,
        skip_materials={"foliage_leaf", "bark"},
        clip_xz=(-4.3, 4.3, -0.7, 0.7),
        rec_offset=(0.0, 0.0, 0.0),
    )))
    items.append(("PROTO_TRAFFIC_SIGNAL", _extract_mesh_parts(
        lt_path, mesh_index=2,
        skip_materials={"foliage_leaf", "bark"},
        clip_xz=(-1.2, 7.3, -0.7, 0.8),
        rec_offset=(0.0, 0.0, 0.0),
        signal_phase_mode=True,
    )))

    out_glb = ASSETS_ARCH / "saigon_traffic_prototypes.glb"
    _export_multi_mesh_glb(out_glb, items)
    raw_kb = out_glb.stat().st_size / 1024.0

    # Nén Draco siêu gọn bằng draco_compress_worker.mjs
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    jobs_p = TMP_DIR / "proto_draco_jobs.json"
    jobs_p.write_text(json.dumps([{"filePath": str(out_glb), "kind": "traffic", "force": True}]), encoding="utf-8")
    env = dict(os.environ)
    env["HCMC_TOOLS_NODE_MODULES"] = TOOLS_NODE_MODULES
    env["NODE_OPTIONS"] = "--max-old-space-size=512"
    proc = subprocess.run(["node", str(DRACO_JS), str(jobs_p)], capture_output=True, text=True, encoding="utf-8", env=env)
    if proc.returncode != 0:
        raise RuntimeError(f"Draco prototype compression failed: {proc.stdout} {proc.stderr}")
    opt_kb = out_glb.stat().st_size / 1024.0
    print(f"[PROTO GLB] {len(items)} prototypes -> raw={raw_kb:.1f}KB -> draco={opt_kb:.1f}KB ({out_glb})")
    return out_glb


def main() -> int:
    build_road_asphalt_pbr()
    build_traffic_prototypes()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

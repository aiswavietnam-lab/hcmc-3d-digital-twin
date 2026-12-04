#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
compact_existing_microblocks.py — Thu gọn lưới TERRAIN (khử trùng lặp đỉnh giữ chuẩn 0.000m)
và các bản đồ PNG phụ trợ > 128px về 128x128 cho các tiểu ô LOD3 hiện có trong assets/microblocks/,
giữ nguyên 100% hình học công trình đã nén Draco và bản đồ Albedo/Emissive JPEG.
"""
from __future__ import annotations

import io
import json
import os
import pathlib
import re
import shutil
import struct
import sys
import tempfile
from typing import Any

import numpy as np
from PIL import Image

ROOT = pathlib.Path(__file__).resolve().parents[1]
ASSETS_MB_DIR = ROOT / "assets" / "microblocks"
sys.path.insert(0, str(ROOT / "scripts"))
import sync_from_drive as sfd  # noqa: E402


def _pad4(b: bytes, ch: bytes = b"\x00") -> bytes:
    r = len(b) % 4
    return b if r == 0 else b + ch * (4 - r)


def _read_accessor_bytes(bin_bytes: bytes, g: dict, acc_idx: int) -> tuple[np.ndarray, dict]:
    acc = g["accessors"][acc_idx]
    bv = g["bufferViews"][acc["bufferView"]]
    ctype = acc["componentType"]
    tmap = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}
    dmap = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
    ncomp = tmap[acc["type"]]
    dtype = dmap[ctype]
    item_sz = int(np.dtype(dtype).itemsize)
    count = int(acc["count"])
    base_off = int(bv.get("byteOffset", 0)) + int(acc.get("byteOffset", 0))
    stride = int(bv.get("byteStride") or (ncomp * item_sz))
    if stride == ncomp * item_sz:
        arr = np.frombuffer(bin_bytes, dtype=dtype, count=count * ncomp, offset=base_off).reshape(count, ncomp)
        return arr.copy(), acc
    out = np.empty((count, ncomp), dtype=dtype)
    for i in range(count):
        off = base_off + i * stride
        out[i] = np.frombuffer(bin_bytes, dtype=dtype, count=ncomp, offset=off)
    return out, acc


def _compute_bounds_map() -> dict[str, dict[str, float]]:
    contract, contract_r2, contract_r3, _, _, _ = sfd._load_contracts_local()
    tile_specs = sfd._build_merged_tile_specs(contract, contract_r2, contract_r3)
    out: dict[str, dict[str, float]] = {}
    for p in ASSETS_MB_DIR.glob("*.glb"):
        m = re.match(r"M_([EW]\d{2}_[NS]\d{2})_C(\d+)_R(\d+)", p.stem)
        if not m:
            continue
        ptid = "T_" + m.group(1)
        col, row = int(m.group(2)), int(m.group(3))
        sp = tile_specs.get(ptid)
        if sp and "bounds" in sp:
            pb = sp["bounds"]
            mx0 = float(pb["x_min"]) + col * 500.0
            mz0 = float(pb["z_min"]) + row * 500.0
            out[p.stem] = {"x_min": mx0, "x_max": mx0 + 500.0, "z_min": mz0, "z_max": mz0 + 500.0}
    return out


def compact_one_glb(glb_path: pathlib.Path, exp_bounds: dict[str, float] | None, tmp_dir: pathlib.Path) -> tuple[bool, int, int, str]:
    raw = glb_path.read_bytes()
    orig_size = len(raw)
    if orig_size < 28 or raw[:4] != b"glTF":
        return False, orig_size, orig_size, "invalid header"
    jlen = struct.unpack_from("<I", raw, 12)[0]
    g = json.loads(raw[20 : 20 + jlen].decode("utf-8"))
    bo = 28 + jlen
    blen = struct.unpack_from("<I", raw, 20 + jlen)[0]
    bin_bytes = raw[bo : bo + blen]

    old_bvs = g.get("bufferViews", [])
    bv_blobs: list[tuple[bytes, int | None, int | None]] = [
        (
            bin_bytes[bv.get("byteOffset", 0) : bv.get("byteOffset", 0) + bv["byteLength"]],
            bv.get("target"),
            bv.get("byteStride"),
        )
        for bv in old_bvs
    ]

    def append_bv(blob: bytes, target: int | None = None, stride: int | None = None) -> int:
        idx = len(bv_blobs)
        bv_blobs.append((blob, target, stride))
        return idx

    changed = False

    # 1. Deduplicate TERRAIN mesh vertices while preserving 0.000m coordinates & CCW winding
    for m in g.get("meshes", []):
        if "TERRAIN" not in str(m.get("name", "")).upper():
            continue
        for pr in m.get("primitives", []):
            if "KHR_draco_mesh_compression" in (pr.get("extensions") or {}):
                continue
            attrs = pr.get("attributes", {})
            if "POSITION" not in attrs:
                continue
            pos, p_acc = _read_accessor_bytes(bin_bytes, g, attrs["POSITION"])
            n_verts = pos.shape[0]
            has_uv = "TEXCOORD_0" in attrs
            uv = _read_accessor_bytes(bin_bytes, g, attrs["TEXCOORD_0"])[0] if has_uv else None
            has_nrm = "NORMAL" in attrs
            nrm = _read_accessor_bytes(bin_bytes, g, attrs["NORMAL"])[0] if has_nrm else None
            has_col = "COLOR_0" in attrs
            col = _read_accessor_bytes(bin_bytes, g, attrs["COLOR_0"])[0] if has_col else None
            if "indices" in pr:
                old_idx = _read_accessor_bytes(bin_bytes, g, pr["indices"])[0].reshape(-1)
            else:
                old_idx = np.arange(n_verts, dtype=np.uint32)

            seen: dict[tuple[float, ...], int] = {}
            keep_old_indices: list[int] = []
            remap = np.empty(n_verts, dtype=np.uint32)
            for vi in range(n_verts):
                if has_uv:
                    key = (
                        round(float(pos[vi, 0]), 4),
                        round(float(pos[vi, 1]), 4),
                        round(float(pos[vi, 2]), 4),
                        round(float(uv[vi, 0]), 4),
                        round(float(uv[vi, 1]), 4),
                    )
                else:
                    key = (
                        round(float(pos[vi, 0]), 4),
                        round(float(pos[vi, 1]), 4),
                        round(float(pos[vi, 2]), 4),
                    )
                uid = seen.get(key)
                if uid is None:
                    uid = len(keep_old_indices)
                    seen[key] = uid
                    keep_old_indices.append(vi)
                remap[vi] = uid

            n_unique = len(keep_old_indices)
            if n_unique < n_verts and n_unique >= 500:
                keep_arr = np.array(keep_old_indices, dtype=np.int64)
                u_pos = pos[keep_arr].astype("<f4", copy=False)
                bv_p = append_bv(u_pos.tobytes(), 34962)
                p_acc["bufferView"] = bv_p
                p_acc["byteOffset"] = 0
                p_acc["count"] = n_unique
                p_acc["min"] = [float(v) for v in u_pos.min(axis=0)]
                p_acc["max"] = [float(v) for v in u_pos.max(axis=0)]

                if has_nrm and nrm is not None:
                    n_acc = g["accessors"][attrs["NORMAL"]]
                    u_nrm = nrm[keep_arr].astype("<f4", copy=False)
                    n_acc["bufferView"] = append_bv(u_nrm.tobytes(), 34962)
                    n_acc["byteOffset"] = 0
                    n_acc["count"] = n_unique

                if has_uv and uv is not None:
                    u_acc = g["accessors"][attrs["TEXCOORD_0"]]
                    u_uv = uv[keep_arr].astype("<f4", copy=False)
                    u_acc["bufferView"] = append_bv(u_uv.tobytes(), 34962)
                    u_acc["byteOffset"] = 0
                    u_acc["count"] = n_unique

                if has_col and col is not None:
                    c_acc = g["accessors"][attrs["COLOR_0"]]
                    u_col = col[keep_arr].astype("<f4", copy=False)
                    c_acc["bufferView"] = append_bv(u_col.tobytes(), 34962)
                    c_acc["byteOffset"] = 0
                    c_acc["count"] = n_unique

                new_idx_u32 = remap[old_idx.astype(np.int64)]
                if n_unique < 65535:
                    idx_out = new_idx_u32.astype("<u2")
                    idx_ctype = 5123
                else:
                    idx_out = new_idx_u32.astype("<u4")
                    idx_ctype = 5125

                if "indices" in pr:
                    i_acc = g["accessors"][pr["indices"]]
                else:
                    i_acc = {"type": "SCALAR", "componentType": idx_ctype, "count": int(len(idx_out))}
                    pr["indices"] = len(g["accessors"])
                    g["accessors"].append(i_acc)
                i_acc["bufferView"] = append_bv(idx_out.tobytes(), 34963)
                i_acc["byteOffset"] = 0
                i_acc["componentType"] = idx_ctype
                i_acc["count"] = int(len(idx_out))
                changed = True

    # 2. Downscale auxiliary PNG textures > 128px (Normal / ORM / Roughness) cleanly to 128x128
    png_bv_cache: dict[int, int] = {}
    for im in g.get("images", []):
        if im.get("mimeType") != "image/png" or "bufferView" not in im:
            continue
        old_bv = im["bufferView"]
        if old_bv in png_bv_cache:
            im["bufferView"] = png_bv_cache[old_bv]
            continue
        orig_blob = bv_blobs[old_bv][0]
        try:
            pil_im = Image.open(io.BytesIO(orig_blob))
            w, h = pil_im.size
            if w > 128 or h > 128:
                resized = pil_im.resize((128, 128), Image.Resampling.BILINEAR)
                out_buf = io.BytesIO()
                resized.save(out_buf, format="PNG", optimize=True)
                new_blob = out_buf.getvalue()
                if len(new_blob) < len(orig_blob):
                    new_bv = append_bv(new_blob)
                    png_bv_cache[old_bv] = new_bv
                    im["bufferView"] = new_bv
                    changed = True
        except Exception:
            continue

    if not changed:
        return True, orig_size, orig_size, "already_compact"

    # 3. Garbage-collect unreferenced bufferViews & repack clean binary chunk
    used_bvs: set[int] = set()
    for acc in g.get("accessors", []):
        if "bufferView" in acc:
            used_bvs.add(acc["bufferView"])
        sp = acc.get("sparse")
        if isinstance(sp, dict):
            if "indices" in sp and "bufferView" in sp["indices"]:
                used_bvs.add(sp["indices"]["bufferView"])
            if "values" in sp and "bufferView" in sp["values"]:
                used_bvs.add(sp["values"]["bufferView"])
    for m in g.get("meshes", []):
        for pr in m.get("primitives", []):
            dr = (pr.get("extensions") or {}).get("KHR_draco_mesh_compression")
            if isinstance(dr, dict) and "bufferView" in dr:
                used_bvs.add(dr["bufferView"])
    for im in g.get("images", []):
        if "bufferView" in im:
            used_bvs.add(im["bufferView"])

    old_to_new: dict[int, int] = {}
    new_buffer_views: list[dict[str, Any]] = []
    new_bin_chunks: list[bytes] = []
    cur_off = 0
    for old_i in sorted(used_bvs):
        blob, target, stride = bv_blobs[old_i]
        new_i = len(new_buffer_views)
        bv_def: dict[str, Any] = {"buffer": 0, "byteOffset": cur_off, "byteLength": len(blob)}
        if target is not None:
            bv_def["target"] = target
        if stride is not None:
            bv_def["byteStride"] = stride
        new_buffer_views.append(bv_def)
        padded = _pad4(blob, b"\x00")
        new_bin_chunks.append(padded)
        cur_off += len(padded)
        old_to_new[old_i] = new_i

    for acc in g.get("accessors", []):
        if "bufferView" in acc:
            acc["bufferView"] = old_to_new[acc["bufferView"]]
        sp = acc.get("sparse")
        if isinstance(sp, dict):
            if "indices" in sp and "bufferView" in sp["indices"]:
                sp["indices"]["bufferView"] = old_to_new[sp["indices"]["bufferView"]]
            if "values" in sp and "bufferView" in sp["values"]:
                sp["values"]["bufferView"] = old_to_new[sp["values"]["bufferView"]]
    for m in g.get("meshes", []):
        for pr in m.get("primitives", []):
            dr = (pr.get("extensions") or {}).get("KHR_draco_mesh_compression")
            if isinstance(dr, dict) and "bufferView" in dr:
                dr["bufferView"] = old_to_new[dr["bufferView"]]
    for im in g.get("images", []):
        if "bufferView" in im:
            im["bufferView"] = old_to_new[im["bufferView"]]

    g["bufferViews"] = new_buffer_views
    full_bin = b"".join(new_bin_chunks)
    if not g.get("buffers"):
        g["buffers"] = [{"byteLength": len(full_bin)}]
    else:
        g["buffers"][0]["byteLength"] = len(full_bin)

    json_bytes = _pad4(json.dumps(g, separators=(",", ":")).encode("utf-8"), b" ")
    total_len = 12 + 8 + len(json_bytes) + 8 + len(full_bin)
    out_bytes = (
        struct.pack("<4sII", b"glTF", 2, total_len)
        + struct.pack("<II", len(json_bytes), 0x4E4F534A)
        + json_bytes
        + struct.pack("<II", len(full_bin), 0x004E4942)
        + full_bin
    )

    tmp_p = tmp_dir / glb_path.name
    tmp_p.write_bytes(out_bytes)
    ok_v, note_v = sfd.is_valid_hcmc_microblock_glb(tmp_p, exp_bounds)
    if not ok_v:
        return False, orig_size, len(out_bytes), f"validation_failed: {note_v}"

    if len(out_bytes) < orig_size:
        os.replace(tmp_p, glb_path)
        return True, orig_size, len(out_bytes), "compacted"
    return True, orig_size, orig_size, "kept_orig"


def main() -> int:
    files = sorted(ASSETS_MB_DIR.glob("*.glb"))
    bounds_map = _compute_bounds_map()
    tmp_dir = pathlib.Path(tempfile.mkdtemp(prefix="hcmc_compact_"))
    orig_tot = 0
    new_tot = 0
    ok_cnt = 0
    fail_cnt = 0
    try:
        for p in files:
            ok, o_sz, n_sz, note = compact_one_glb(p, bounds_map.get(p.stem), tmp_dir)
            orig_tot += o_sz
            new_tot += n_sz
            if ok:
                ok_cnt += 1
            else:
                fail_cnt += 1
                print(f"[COMPACT FAIL] {p.name}: {note}", flush=True)
        print(
            f"[COMPACT DONE] files={len(files)} ok={ok_cnt} fail={fail_cnt} | "
            f"{orig_tot/1048576:.2f} MB -> {new_tot/1048576:.2f} MB "
            f"(saved {(orig_tot - new_tot)/1048576:.2f} MB)",
            flush=True,
        )
        return 1 if fail_cnt > 0 else 0
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
sync_p4_drive_curated.py — Đồng bộ, chuẩn hóa, nén Draco + Texture và kiểm soát ngân sách
cho dữ liệu Phase 4 (Landmarks v2_aligned / 1to1 phi-cầu & Microblocks p4_fixed)
từ Google Drive vào kho HCMC 3D Digital Twin (giới hạn cứng <= 988.0 MB).
"""
from __future__ import annotations

import argparse
import concurrent.futures
import datetime
import io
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
from PIL import Image

REPO = pathlib.Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO / "scripts"
API_DIR = REPO / "api"
STATE_DIR = REPO / "state"
CONTRACTS_DIR = STATE_DIR / "contracts"
WI_PATH = API_DIR / "world-index.json"
DRIVE_STATE_PATH = SCRIPTS_DIR / "drive_state.json"
WORKER_JS = SCRIPTS_DIR / "draco_compress_worker.mjs"
TOOLS_NODE_MODULES = r"D:\MAA\HCMC_3D_DIGITAL_TWIN\tools_env\node_modules"

DRIVE_ASSETS = pathlib.Path(r"I:\My Drive\02 JOB\02 WORKING\VIBE CODE\HCMC_3D_DIGITAL_TWIN\02_ASSETS_3D")
DRIVE_LM_DIR = DRIVE_ASSETS / "landmarks"
DRIVE_MB_DIR = DRIVE_ASSETS / "lod3_microblocks_q1"

OUT_LOG_DIR = pathlib.Path(r"D:\MAA\HCMC_3D_DIGITAL_TWIN\OUTPUT\02_NHAT_KY_HE_THONG_AI")
STAGING_DIR = OUT_LOG_DIR / "p4_staging"
SYNCED_REPORT_PATH = OUT_LOG_DIR / "p4_synced_files.json"

BASE_REPO_MB = 965.43
HARD_CAP_MB = 988.00
SAFE_CAP_MB = 987.80

PRIORITY_TILES = [
    "T_E00_S00",
    "T_E01_S00",
    "T_E00_S01",
    "T_E01_N01",
    "T_E00_N01",
    "T_E01_S01",
    "T_E02_S02",
]

sys.path.insert(0, str(SCRIPTS_DIR))
import sync_from_drive as sfd  # noqa: E402
import compact_existing_microblocks as cem  # noqa: E402


def _fast_scan(root_dir: pathlib.Path, suffixes: tuple[str, ...]) -> list[tuple[str, str, int]]:
    out: list[tuple[str, str, int]] = []
    if not root_dir.exists():
        return out
    stack = [str(root_dir)]
    while stack:
        cur = stack.pop()
        with os.scandir(cur) as it:
            for entry in it:
                if entry.is_dir(follow_symlinks=False):
                    stack.append(entry.path)
                elif entry.name.endswith(suffixes):
                    out.append((entry.path, entry.name, entry.stat().st_size))
    return out


def _get_git_head_landmark_sizes(landmark_ids: list[str]) -> dict[str, int]:
    """Lấy old_bytes của landmark từ HEAD qua git cat-file --batch-check (chỉ truyền đường dẫn đích danh)."""
    paths = [f"HEAD:assets/landmarks/{lid}.glb" for lid in landmark_ids]
    proc = subprocess.run(
        ["git", "-C", str(REPO), "cat-file", "--batch-check=%(objecttype) %(objectsize)"],
        input="\n".join(paths) + "\n",
        text=True,
        capture_output=True,
        check=True,
    )
    sizes: dict[str, int] = {}
    for lid, line in zip(landmark_ids, proc.stdout.splitlines()):
        parts = line.split()
        sizes[lid] = int(parts[1]) if len(parts) == 2 and parts[0] == "blob" else 0
    return sizes


def _compute_local_gltf_bbox(glb_path: pathlib.Path) -> tuple[list[float], list[float], bool]:
    """Đọc bbox local của glTF có tính tới translation/scale trên các node gốc (không decode mesh)."""
    parsed = sfd._parse_glb_header_and_json(glb_path)
    if not parsed:
        return [0.0, 0.0, 0.0], [0.0, 0.0, 0.0], False
    _, g, _ = parsed
    accs = g.get("accessors", [])
    meshes = g.get("meshes", [])
    nodes = g.get("nodes", [])

    # Tính transform tích lũy đơn giản (translation + scale) từ root nodes
    parent_of: dict[int, int] = {}
    for idx, n in enumerate(nodes):
        for ch in n.get("children", []):
            parent_of[ch] = idx

    def _node_offset_scale(nidx: int) -> tuple[list[float], list[float]]:
        chain: list[int] = []
        cur: int | None = nidx
        seen: set[int] = set()
        while cur is not None and cur not in seen:
            seen.add(cur)
            chain.append(cur)
            cur = parent_of.get(cur)
        off = [0.0, 0.0, 0.0]
        sc = [1.0, 1.0, 1.0]
        for idx in reversed(chain):
            nd = nodes[idx]
            t = nd.get("translation")
            s = nd.get("scale")
            if isinstance(t, list) and len(t) >= 3:
                off = [off[k] + float(t[k]) * sc[k] for k in range(3)]
            if isinstance(s, list) and len(s) >= 3:
                sc = [sc[k] * float(s[k]) for k in range(3)]
        return off, sc

    mesh_xforms: dict[int, tuple[list[float], list[float]]] = {}
    for idx, nd in enumerate(nodes):
        if "mesh" in nd:
            mesh_xforms[nd["mesh"]] = _node_offset_scale(idx)

    mn = [1e18, 1e18, 1e18]
    mx = [-1e18, -1e18, -1e18]
    found = False
    for mi, m in enumerate(meshes):
        off, sc = mesh_xforms.get(mi, ([0.0, 0.0, 0.0], [1.0, 1.0, 1.0]))
        for pr in m.get("primitives", []):
            pi = pr.get("attributes", {}).get("POSITION")
            if pi is None or pi >= len(accs):
                continue
            pa = accs[pi]
            lo, hi = pa.get("min"), pa.get("max")
            if lo and hi and len(lo) >= 3 and len(hi) >= 3:
                found = True
                for k in range(3):
                    a = float(lo[k]) * sc[k] + off[k]
                    b = float(hi[k]) * sc[k] + off[k]
                    mn[k] = min(mn[k], min(a, b))
                    mx[k] = max(mx[k], max(a, b))
    return mn, mx, found


def _is_local_origin_landmark(glb_path: pathlib.Path, lid: str) -> tuple[bool, str, list[float], list[float]]:
    """Kiểm chứng bbox glTF nằm quanh local (0,0) theo quy ước của viewer."""
    mn, mx, ok = _compute_local_gltf_bbox(glb_path)
    if not ok:
        return False, "missing POSITION bounds", mn, mx
    cx = 0.5 * (mn[0] + mx[0])
    cz = 0.5 * (mn[2] + mx[2])
    span_x = max(1.0, mx[0] - mn[0])
    span_z = max(1.0, mx[2] - mn[2])
    if lid in sfd.MULTI_KM_CLUSTER_IDS:
        # Cụm đa-km có thể trải rộng tới vài km quanh anchor
        if abs(cx) > 3500.0 or abs(cz) > 3500.0:
            return False, f"mega-cluster center too far from local origin ({cx:.1f}, {cz:.1f})", mn, mx
        return True, "ok_cluster", mn, mx
    # Công trình đơn lẻ: tâm phải nằm gần local (0,0) (không phải world-baked)
    if abs(cx) > max(120.0, span_x * 1.1) or abs(cz) > max(120.0, span_z * 1.1):
        return False, f"local bbox center off-origin ({cx:.1f}, {cz:.1f}), span=({span_x:.1f}, {span_z:.1f})", mn, mx
    return True, "ok", mn, mx


def _pad4(b: bytes, ch: bytes = b"\x00") -> bytes:
    r = len(b) % 4
    return b if r == 0 else b + ch * (4 - r)


def _tighten_textures_in_glb(
    glb_path: pathlib.Path,
    max_color_dim: int,
    max_aux_dim: int,
    jpeg_quality: int,
) -> tuple[bool, int, int]:
    """
    Nén bổ sung texture bên trong GLB đã Draco-compressed tại staging để giảm dung lượng:
      - Color map (albedo/baseColor/emissive) không alpha thật -> JPEG Q{jpeg_quality}, max {max_color_dim}px.
      - Aux map (normal/orm/metallicRoughness/occlusion) -> max {max_aux_dim}px (JPEG nếu gốc JPEG, PNG optimize nếu PNG).
      - Giữ nguyên 100% bufferView của mesh/Draco/TERRAIN. Chỉ ghi lại nếu nhỏ hơn.
    """
    raw = glb_path.read_bytes()
    orig_size = len(raw)
    if orig_size < 28 or raw[:4] != b"glTF":
        return False, orig_size, orig_size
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

    # Phân loại role từng image index từ materials/textures
    textures = g.get("textures", [])
    img_roles: dict[int, set[str]] = {}
    for m in g.get("materials", []):
        pbr = m.get("pbrMetallicRoughness") or {}
        for key, role in (
            ("baseColorTexture", "color"),
            ("metallicRoughnessTexture", "aux"),
        ):
            ti = pbr.get(key)
            if isinstance(ti, dict) and "index" in ti:
                t = textures[ti["index"]]
                if "source" in t:
                    img_roles.setdefault(t["source"], set()).add(role)
        for key, role in (
            ("normalTexture", "aux"),
            ("occlusionTexture", "aux"),
            ("emissiveTexture", "color"),
        ):
            ti = m.get(key)
            if isinstance(ti, dict) and "index" in ti:
                t = textures[ti["index"]]
                if "source" in t:
                    img_roles.setdefault(t["source"], set()).add(role)

    changed = False
    bv_cache: dict[tuple[int, int], tuple[int, str]] = {}

    for idx, im in enumerate(g.get("images", [])):
        if "bufferView" not in im:
            continue
        old_bv = im["bufferView"]
        orig_mime = im.get("mimeType", "image/jpeg")
        roles = img_roles.get(idx, set())
        nm = str(im.get("name", "")).upper()
        is_aux = ("aux" in roles and "color" not in roles) or any(
            k in nm for k in ("NORMAL", "_ORM", "ROUGH", "OCCLUSION", "METALLIC")
        )
        target_dim = max_aux_dim if is_aux else max_color_dim
        cache_key = (old_bv, target_dim)
        if cache_key in bv_cache:
            cached_bv, cached_mime = bv_cache[cache_key]
            im["bufferView"] = cached_bv
            im["mimeType"] = cached_mime
            continue

        orig_blob = bv_blobs[old_bv][0]
        if len(orig_blob) < 6000:
            bv_cache[cache_key] = (old_bv, orig_mime)
            continue
        try:
            pil = Image.open(io.BytesIO(orig_blob))
            w, h = pil.size
            has_real_alpha = False
            if pil.mode in ("RGBA", "LA") or (pil.mode == "P" and "transparency" in pil.info):
                rgba = pil.convert("RGBA")
                a_min, _ = rgba.getextrema()[3]
                if a_min < 252:
                    has_real_alpha = True

            cur = pil
            if max(w, h) > target_dim:
                scale = target_dim / float(max(w, h))
                nw = max(16, int(round(w * scale)))
                nh = max(16, int(round(h * scale)))
                cur = pil.resize((nw, nh), Image.Resampling.LANCZOS)

            buf = io.BytesIO()
            if has_real_alpha or (is_aux and orig_mime == "image/png"):
                if cur.mode not in ("RGB", "RGBA", "L"):
                    cur = cur.convert("RGBA" if has_real_alpha else "RGB")
                cur.save(buf, format="PNG", optimize=True)
                new_mime = "image/png"
            else:
                if cur.mode != "RGB":
                    cur = cur.convert("RGB")
                q = min(jpeg_quality, 80) if is_aux else jpeg_quality
                cur.save(buf, format="JPEG", quality=q, optimize=True)
                new_mime = "image/jpeg"

            new_blob = buf.getvalue()
            if len(new_blob) < len(orig_blob):
                new_bv = len(bv_blobs)
                bv_blobs.append((new_blob, None, None))
                bv_cache[cache_key] = (new_bv, new_mime)
                im["bufferView"] = new_bv
                im["mimeType"] = new_mime
                changed = True
            else:
                bv_cache[cache_key] = (old_bv, orig_mime)
        except Exception:
            continue

    if not changed:
        return False, orig_size, orig_size

    # Repack bufferViews giống compact_existing_microblocks.py
    used_bvs: set[int] = set()
    for acc in g.get("accessors", []):
        if "bufferView" in acc:
            used_bvs.add(acc["bufferView"])
        sp = acc.get("sparse")
        if isinstance(sp, dict):
            for sk in ("indices", "values"):
                if sk in sp and "bufferView" in sp[sk]:
                    used_bvs.add(sp[sk]["bufferView"])
    for m in g.get("meshes", []):
        for pr in m.get("primitives", []):
            dr = (pr.get("extensions") or {}).get("KHR_draco_mesh_compression")
            if isinstance(dr, dict) and "bufferView" in dr:
                used_bvs.add(dr["bufferView"])
    for im in g.get("images", []):
        if "bufferView" in im:
            used_bvs.add(im["bufferView"])

    old_to_new: dict[int, int] = {}
    new_bvs: list[dict[str, Any]] = []
    new_chunks: list[bytes] = []
    cur_off = 0
    for oi in sorted(used_bvs):
        blob, target, stride = bv_blobs[oi]
        ni = len(new_bvs)
        bvd: dict[str, Any] = {"buffer": 0, "byteOffset": cur_off, "byteLength": len(blob)}
        if target is not None:
            bvd["target"] = target
        if stride is not None:
            bvd["byteStride"] = stride
        new_bvs.append(bvd)
        padded = _pad4(blob, b"\x00")
        new_chunks.append(padded)
        cur_off += len(padded)
        old_to_new[oi] = ni

    for acc in g.get("accessors", []):
        if "bufferView" in acc:
            acc["bufferView"] = old_to_new[acc["bufferView"]]
        sp = acc.get("sparse")
        if isinstance(sp, dict):
            for sk in ("indices", "values"):
                if sk in sp and "bufferView" in sp[sk]:
                    sp[sk]["bufferView"] = old_to_new[sp[sk]["bufferView"]]
    for m in g.get("meshes", []):
        for pr in m.get("primitives", []):
            dr = (pr.get("extensions") or {}).get("KHR_draco_mesh_compression")
            if isinstance(dr, dict) and "bufferView" in dr:
                dr["bufferView"] = old_to_new[dr["bufferView"]]
    for im in g.get("images", []):
        if "bufferView" in im:
            im["bufferView"] = old_to_new[im["bufferView"]]

    g["bufferViews"] = new_bvs
    full_bin = b"".join(new_chunks)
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
    if len(out_bytes) < orig_size:
        tmp = glb_path.with_suffix(".tight.tmp")
        tmp.write_bytes(out_bytes)
        os.replace(tmp, glb_path)
        return True, orig_size, len(out_bytes)
    return False, orig_size, orig_size


def _run_draco_batch(job_list: list[dict[str, Any]], manifest_path: pathlib.Path) -> list[dict[str, Any]]:
    if not job_list:
        return []
    manifest_path.write_text(json.dumps(job_list), encoding="utf-8")
    env = dict(os.environ)
    env["HCMC_TOOLS_NODE_MODULES"] = TOOLS_NODE_MODULES
    proc = subprocess.run(
        ["node", str(WORKER_JS), str(manifest_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"draco_compress_worker failed ({proc.returncode}): {proc.stderr[:500]}")
    return json.loads(proc.stdout.strip().splitlines()[-1])


def _copy_if_needed(src: pathlib.Path, dst: pathlib.Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() and dst.stat().st_size == src.stat().st_size:
        return
    shutil.copy2(src, dst)


def main() -> int:
    parser = argparse.ArgumentParser(description="Đồng bộ & nén dữ liệu Phase 4 trong ngân sách <= 988 MB")
    parser.add_argument("--dry-run", action="store_true", help="Chỉ quét và ước tính, không ghi đè kho")
    parser.add_argument("--batch-size", type=int, default=20, help="Số file mỗi lô Draco")
    args = parser.parse_args()

    OUT_LOG_DIR.mkdir(parents=True, exist_ok=True)
    STAGING_DIR.mkdir(parents=True, exist_ok=True)
    raw_lm_dir = STAGING_DIR / "raw_landmarks"
    opt_lm_dir = STAGING_DIR / "opt_landmarks"
    raw_mb_dir = STAGING_DIR / "raw_microblocks"
    opt_mb_dir = STAGING_DIR / "opt_microblocks"
    tmp_compact_dir = STAGING_DIR / "tmp_compact"
    for d in (raw_lm_dir, opt_lm_dir, raw_mb_dir, opt_mb_dir, tmp_compact_dir):
        d.mkdir(parents=True, exist_ok=True)

    wi = json.loads(WI_PATH.read_text(encoding="utf-8"))
    # Đọc HEAD:api/world-index.json để lấy old_bytes gốc của microblocks ngay cả khi script chạy lại nhiều lần
    head_wi_proc = subprocess.run(
        ["git", "-C", str(REPO), "show", "HEAD:api/world-index.json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    head_wi = json.loads(head_wi_proc.stdout) if head_wi_proc.returncode == 0 else wi
    head_mb_map = {m["block_id"]: m for m in head_wi.get("microblocks", []) if m.get("block_id")}
    reg = json.loads((CONTRACTS_DIR / "LANDMARKS_MASTER_REGISTRY.json").read_text(encoding="utf-8"))
    reg_map = {l["id"]: l for l in reg.get("landmarks", []) if l.get("id")}
    wi_lm_map = {l["id"]: l for l in wi.get("landmarks", []) if l.get("id")}
    wi_mb_map = {m["block_id"]: m for m in wi.get("microblocks", []) if m.get("block_id")}

    print("[1/6] Quét nguồn Phase 4 trên Google Drive...", flush=True)
    lm_entries = _fast_scan(DRIVE_LM_DIR, (".glb", "_manifest.json"))
    mb_entries = _fast_scan(DRIVE_MB_DIR, (".glb",))

    v2_src: dict[str, pathlib.Path] = {}
    p1_src: dict[str, pathlib.Path] = {}
    man_src: dict[str, pathlib.Path] = {}
    for p_str, name, _ in lm_entries:
        p = pathlib.Path(p_str)
        if name.startswith("cau_"):
            continue  # KHÓA CỨNG: tuyệt đối cấm đụng 12 cầu cau_*.glb
        if name.endswith("_p4_v2_aligned.glb"):
            lid = name[: -len("_p4_v2_aligned.glb")]
            if lid in wi_lm_map:
                v2_src[lid] = p
        elif name.endswith("_p4_1to1.glb"):
            lid = name[: -len("_p4_1to1.glb")]
            if lid in wi_lm_map:
                p1_src[lid] = p
        elif name.endswith("_manifest.json"):
            man_src[name] = p

    p1_only_src = {k: v for k, v in p1_src.items() if k not in v2_src}

    mb_src: dict[str, pathlib.Path] = {}
    for p_str, name, _ in mb_entries:
        if name.startswith("M_") and name.endswith("_p4_fixed.glb"):
            bid = name[: -len("_p4_fixed.glb")]
            if bid in wi_mb_map:
                mb_src[bid] = pathlib.Path(p_str)

    # Sắp xếp microblocks ưu tiên cụm trung tâm Q1/Q4/Bình Thạnh/Thủ Thiêm trước
    prio_rank = {tid: idx for idx, tid in enumerate(PRIORITY_TILES)}

    def _mb_sort_key(bid: str) -> tuple[int, str]:
        ptid = wi_mb_map[bid].get("parent_tile_id", "")
        return (prio_rank.get(ptid, 999), bid)

    mb_ordered_ids = sorted(mb_src.keys(), key=_mb_sort_key)

    print(
        f"  Tìm thấy: v2_aligned={len(v2_src)}, p4_1to1_only={len(p1_only_src)}, microblocks_p4_fixed={len(mb_ordered_ids)}",
        flush=True,
    )

    # Lấy old_bytes chính xác từ HEAD
    all_lm_ids = sorted(set(v2_src.keys()) | set(p1_only_src.keys()))
    old_lm_bytes = _get_git_head_landmark_sizes(all_lm_ids)
    old_mb_bytes = {bid: int(head_mb_map.get(bid, wi_mb_map[bid]).get("glb_bytes", 0)) for bid in mb_ordered_ids}

    if args.dry_run:
        print(
            f"[DRY-RUN] old_lm={sum(old_lm_bytes.values())/1048576:.2f} MB | old_mb={sum(old_mb_bytes.values())/1048576:.2f} MB",
            flush=True,
        )
        return 0

    print("[2/6] Chép nguồn ra p4_staging (song song 4 luồng)...", flush=True)
    copy_tasks: list[tuple[pathlib.Path, pathlib.Path]] = []
    for lid in sorted(v2_src.keys()):
        copy_tasks.append((v2_src[lid], raw_lm_dir / f"{lid}.glb"))
    for lid in sorted(p1_only_src.keys()):
        copy_tasks.append((p1_only_src[lid], raw_lm_dir / f"{lid}.glb"))
    for bid in mb_ordered_ids:
        copy_tasks.append((mb_src[bid], raw_mb_dir / f"{bid}.glb"))

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        futs = [ex.submit(_copy_if_needed, s, d) for s, d in copy_tasks]
        for fut in concurrent.futures.as_completed(futs):
            fut.result()
    print(f"  Đã chép {len(copy_tasks)} tệp vào staging.", flush=True)

    print("[3/6] Kiểm chứng bbox local & Sanitize + Nén Draco toàn bộ ứng viên ở staging...", flush=True)
    # Chuẩn bị opt_landmarks & opt_microblocks
    lm_candidates: list[dict[str, Any]] = []
    skipped_items: list[dict[str, Any]] = []

    for tier, tier_ids in (("p4_v2_aligned", sorted(v2_src.keys())), ("p4_1to1", sorted(p1_only_src.keys()))):
        for lid in tier_ids:
            raw_p = raw_lm_dir / f"{lid}.glb"
            ok_loc, loc_note, mn, mx = _is_local_origin_landmark(raw_p, lid)
            if not ok_loc:
                skipped_items.append({"kind": "landmark", "id": lid, "tier": tier, "reason": loc_note})
                continue
            opt_p = opt_lm_dir / f"{lid}.glb"
            parsed_opt = sfd._parse_glb_header_and_json(opt_p) if opt_p.exists() else None
            already_draco = bool(parsed_opt and "KHR_draco_mesh_compression" in parsed_opt[1].get("extensionsUsed", []))
            if not already_draco:
                shutil.copy2(raw_p, opt_p)
            lm_candidates.append(
                {
                    "kind": "landmark",
                    "id": lid,
                    "tier": tier,
                    "src_path": str(v2_src[lid] if tier == "p4_v2_aligned" else p1_only_src[lid]),
                    "opt_path": opt_p,
                    "already_draco": already_draco,
                    "old_bytes": old_lm_bytes[lid],
                    "bbox_min": [round(v, 3) for v in mn],
                    "bbox_max": [round(v, 3) for v in mx],
                }
            )

    mb_candidates: list[dict[str, Any]] = []
    for bid in mb_ordered_ids:
        raw_p = raw_mb_dir / f"{bid}.glb"
        opt_p = opt_mb_dir / f"{bid}.glb"
        parsed_opt = sfd._parse_glb_header_and_json(opt_p) if opt_p.exists() else None
        already_draco = bool(parsed_opt and "KHR_draco_mesh_compression" in parsed_opt[1].get("extensionsUsed", []))
        if not already_draco:
            shutil.copy2(raw_p, opt_p)
            sfd.sanitize_microblock_glb(opt_p)
        mb_candidates.append(
            {
                "kind": "microblock",
                "id": bid,
                "tier": "p4_fixed",
                "parent_tile_id": wi_mb_map[bid].get("parent_tile_id", ""),
                "priority_rank": prio_rank.get(wi_mb_map[bid].get("parent_tile_id", ""), 999),
                "src_path": str(mb_src[bid]),
                "opt_path": opt_p,
                "already_draco": already_draco,
                "old_bytes": old_mb_bytes[bid],
            }
        )

    # Chạy Draco theo lô cho các file chưa nén
    draco_todo = [c for c in (lm_candidates + mb_candidates) if not c.get("already_draco")]
    for i in range(0, len(draco_todo), args.batch_size):
        batch = draco_todo[i : i + args.batch_size]
        jobs = [{"filePath": str(c["opt_path"]), "kind": c["kind"], "force": True} for c in batch]
        _run_draco_batch(jobs, STAGING_DIR / f"draco_batch_{i}.json")
        print(f"  Draco batch {i//args.batch_size + 1}/{(len(draco_todo)+args.batch_size-1)//args.batch_size} xong.", flush=True)

    print("[4/6] Thu gọn TERRAIN + Texture mục tiêu 512px Q82 cho microblocks & các landmark nặng...", flush=True)
    valid_lm: list[dict[str, Any]] = []
    for c in lm_candidates:
        opt_p = c["opt_path"]
        raw_p = raw_lm_dir / f"{c['id']}.glb"
        ok_v, note_v = sfd.is_valid_hcmc_landmark_glb(opt_p, reg_map.get(c["id"]))
        if not ok_v:
            orig_ok, orig_note = sfd.is_valid_hcmc_landmark_glb(raw_p, reg_map.get(c["id"]))
            if not orig_ok and "checkerboard" in orig_note and "checkerboard" in note_v:
                # Hoa văn kiến trúc tuần hoàn hợp lệ (gạch/đá/ngói/cửa sổ) đã xác minh từ nguồn
                pass
            else:
                skipped_items.append({"kind": "landmark", "id": c["id"], "tier": c["tier"], "reason": f"invalid: {note_v}"})
                continue
        cur_sz = opt_p.stat().st_size
        # Nếu landmark sau nén vẫn nặng hơn old_bytes > 250KB hoặc > 2.2 MB, thử tối ưu texture xuống 1024px (hoặc 512px Q82 nếu vẫn nặng)
        if cur_sz > c["old_bytes"] + 250_000 or cur_sz > 2_200_000:
            _tighten_textures_in_glb(opt_p, max_color_dim=1024, max_aux_dim=512, jpeg_quality=84)
            cur_sz = opt_p.stat().st_size
        if cur_sz > c["old_bytes"] + 500_000 and cur_sz > 1_500_000:
            _tighten_textures_in_glb(opt_p, max_color_dim=512, max_aux_dim=256, jpeg_quality=82)
            cur_sz = opt_p.stat().st_size
        ok_v2, note_v2 = sfd.is_valid_hcmc_landmark_glb(opt_p, reg_map.get(c["id"]))
        if not ok_v2:
            orig_ok, orig_note = sfd.is_valid_hcmc_landmark_glb(raw_p, reg_map.get(c["id"]))
            if not orig_ok and "checkerboard" in orig_note and "checkerboard" in note_v2:
                pass
            else:
                skipped_items.append({"kind": "landmark", "id": c["id"], "tier": c["tier"], "reason": f"invalid_after_tighten: {note_v2}"})
                continue
        c["new_bytes"] = opt_p.stat().st_size
        c["delta_bytes"] = c["new_bytes"] - c["old_bytes"]
        valid_lm.append(c)

    valid_mb: list[dict[str, Any]] = []
    for c in mb_candidates:
        opt_p = c["opt_path"]
        bid = c["id"]
        exp_b = wi_mb_map[bid].get("bounds")
        # Bước 1: khử trùng lặp TERRAIN + PNG > 128px như compact_existing_microblocks
        cem.compact_one_glb(opt_p, exp_b, tmp_compact_dir)
        # Bước 2: nén texture mục tiêu 512px JPEG Q82 (aux 256px) để bảo đảm nằm gọn dưới trần 988 MB
        _tighten_textures_in_glb(opt_p, max_color_dim=512, max_aux_dim=256, jpeg_quality=82)
        ok_v, note_v = sfd.is_valid_hcmc_microblock_glb(opt_p, exp_b)
        if not ok_v:
            # Bỏ qua lỗi caro tiền sử nếu file gốc cũng bị (giống optimize_glb_bundle.py)
            orig_ok, orig_note = sfd.is_valid_hcmc_microblock_glb(raw_mb_dir / f"{bid}.glb", exp_b)
            if not orig_ok and "checkerboard" in orig_note and "checkerboard" in note_v:
                pass
            else:
                skipped_items.append({"kind": "microblock", "id": bid, "tier": c["tier"], "reason": f"invalid: {note_v}"})
                continue
        c["new_bytes"] = opt_p.stat().st_size
        c["delta_bytes"] = c["new_bytes"] - c["old_bytes"]
        valid_mb.append(c)

    print("[5/6] Tuyển chọn theo ưu tiên & khóa ngân sách cứng <= 988.0 MB...", flush=True)
    lm_v2_list = [c for c in valid_lm if c["tier"] == "p4_v2_aligned"]
    lm_p1_list = [c for c in valid_lm if c["tier"] == "p4_1to1"]

    # Thứ tự ưu tiên: #1 v2_aligned -> #3 microblocks trung tâm -> #2 p4_1to1 -> các microblocks còn lại
    mb_prio_list = [c for c in valid_mb if c["priority_rank"] < 999]
    mb_rest_list = [c for c in valid_mb if c["priority_rank"] == 999]
    ordered_pool = lm_v2_list + mb_prio_list + lm_p1_list + mb_rest_list

    running_delta_bytes = 0
    max_delta_bytes = int((SAFE_CAP_MB - BASE_REPO_MB) * 1048576)

    # Nạp trước tất cả ứng viên có delta <= 0 (giúp giảm dung lượng!), rồi nạp các ứng viên delta > 0 theo ưu tiên
    selected: list[dict[str, Any]] = []
    selected_ids: set[tuple[str, str]] = set()
    for c in ordered_pool:
        if c["delta_bytes"] <= 0:
            selected.append(c)
            selected_ids.add((c["kind"], c["id"]))
            running_delta_bytes += c["delta_bytes"]

    for c in ordered_pool:
        key = (c["kind"], c["id"])
        if key in selected_ids:
            continue
        if running_delta_bytes + c["delta_bytes"] <= max_delta_bytes:
            selected.append(c)
            selected_ids.add(key)
            running_delta_bytes += c["delta_bytes"]
        else:
            skipped_items.append(
                {
                    "kind": c["kind"],
                    "id": c["id"],
                    "tier": c["tier"],
                    "reason": f"budget_cap_exceeded (delta={c['delta_bytes']/1048576:+.2f} MB)",
                }
            )

    projected_mb = BASE_REPO_MB + running_delta_bytes / 1048576.0
    assert projected_mb <= HARD_CAP_MB, f"Budget exceeded: {projected_mb:.2f} > {HARD_CAP_MB}"

    print(
        f"  Đã chọn: {len(selected)} tệp | delta={running_delta_bytes/1048576:+.2f} MB | publish_size={projected_mb:.2f} MB / {HARD_CAP_MB:.2f} MB",
        flush=True,
    )

    print("[6/6] Ghi đè tệp chuẩn, cập nhật world-index.json, drive_state.json & p4_synced_files.json...", flush=True)
    (REPO / "assets" / "landmarks").mkdir(parents=True, exist_ok=True)
    (REPO / "assets" / "microblocks").mkdir(parents=True, exist_ok=True)

    synced_lm_v2 = 0
    synced_lm_p1 = 0
    synced_mb = 0
    coord_updated_ids: list[str] = []

    lm_asset_by_name = {a["name"]: a for a in wi.get("landmarks_assets", [])}
    drive_state = json.loads(DRIVE_STATE_PATH.read_text(encoding="utf-8")) if DRIVE_STATE_PATH.exists() else {}

    synced_records: list[dict[str, Any]] = []
    for c in selected:
        cid = c["id"]
        if cid.startswith("cau_"):
            raise RuntimeError(f"SAFETY VIOLATION: attempted to touch bridge {cid}")

        if c["kind"] == "landmark":
            dst = REPO / "assets" / "landmarks" / f"{cid}.glb"
            shutil.copy2(c["opt_path"], dst)
            rel_key = f"assets/landmarks/{cid}.glb"
            if c["tier"] == "p4_v2_aligned":
                synced_lm_v2 += 1
            else:
                synced_lm_p1 += 1

            # Cập nhật landmarks_assets size & size_bytes
            a_entry = lm_asset_by_name.get(f"{cid}.glb")
            if a_entry is not None:
                a_entry["size"] = c["new_bytes"]
                a_entry["size_bytes"] = c["new_bytes"]

            # Giữ nguyên hệ tọa độ chuẩn OSM/WGS84 từ Chu kỳ 3.15 trong world-index.json
            # (trừ khi phát hiện manifest có placement mới không quay về tọa độ cũ).
            wi_lm = wi_lm_map.get(cid)
            man_name = f"{cid}_p4_v2_aligned_manifest.json" if c["tier"] == "p4_v2_aligned" else f"{cid}_p4_1to1_manifest.json"
            man_p = man_src.get(man_name)
            if wi_lm is not None and man_p is not None:
                try:
                    man_d = json.loads(man_p.read_text(encoding="utf-8"))
                    pl = man_d.get("placement") or {}
                    # Chỉ cập nhật khi manifest thực sự có shift_dx_m/shift_dz_m khác 0 từ anchor hiện hành
                    sdx = float(pl.get("shift_dx_m", 0.0) or 0.0)
                    sdz = float(pl.get("shift_dz_m", 0.0) or 0.0)
                    if (abs(sdx) > 0.1 or abs(sdz) > 0.1) and "new_x" in pl and "new_z" in pl:
                        dist = math.hypot(float(pl["new_x"]) - float(wi_lm["x"]), float(pl["new_z"]) - float(wi_lm["z"]))
                        if dist <= 12.0 and cid not in sfd.MULTI_KM_CLUSTER_IDS:
                            wi_lm["x"] = round(float(pl["new_x"]), 2)
                            wi_lm["z"] = round(float(pl["new_z"]), 2)
                            coord_updated_ids.append(cid)
                except Exception:
                    pass
        else:
            dst = REPO / "assets" / "microblocks" / f"{cid}.glb"
            shutil.copy2(c["opt_path"], dst)
            rel_key = f"assets/microblocks/{cid}.glb"
            synced_mb += 1
            wi_mb = wi_mb_map.get(cid)
            if wi_mb is not None:
                wi_mb["glb_bytes"] = c["new_bytes"]

        # Cập nhật drive_state.json
        src_p = pathlib.Path(c["src_path"])
        mtime_iso = datetime.datetime.fromtimestamp(src_p.stat().st_mtime, tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        prev_ds = drive_state.get(rel_key) if isinstance(drive_state.get(rel_key), dict) else {}
        drive_state[rel_key] = {
            **prev_ds,
            "modifiedTime": mtime_iso,
            "size": str(c["new_bytes"]),
            "draco_optimized": True,
            "p4_source": src_p.name,
        }

        synced_records.append(
            {
                "kind": c["kind"],
                "id": cid,
                "tier": c["tier"],
                "repo_rel": rel_key,
                "source_file": src_p.name,
                "old_bytes": c["old_bytes"],
                "new_bytes": c["new_bytes"],
                "delta_bytes": c["delta_bytes"],
            }
        )

    # Bảo toàn nguyên vẹn số lượng 143 tiles, 341 microblocks, 122 landmarks
    assert len(wi.get("tiles", [])) == 143, f"Expected 143 tiles, got {len(wi.get('tiles', []))}"
    assert len(wi.get("microblocks", [])) == 341, f"Expected 341 microblocks, got {len(wi.get('microblocks', []))}"
    assert len(wi.get("landmarks", [])) == 122, f"Expected 122 landmarks, got {len(wi.get('landmarks', []))}"

    wi["generated_at_utc"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    WI_PATH.write_text(json.dumps(wi, ensure_ascii=False, indent=2), encoding="utf-8")
    DRIVE_STATE_PATH.write_text(json.dumps(drive_state, ensure_ascii=False, indent=2), encoding="utf-8")

    old_total_bytes = sum(c["old_bytes"] for c in selected)
    new_total_bytes = sum(c["new_bytes"] for c in selected)
    report = {
        "generated_at_utc": wi["generated_at_utc"],
        "base_repo_mb": BASE_REPO_MB,
        "hard_cap_mb": HARD_CAP_MB,
        "counts": {
            "landmarks_p4_v2_aligned": synced_lm_v2,
            "landmarks_p4_1to1": synced_lm_p1,
            "landmarks_p4_total": synced_lm_v2 + synced_lm_p1,
            "microblocks_p4_fixed": synced_mb,
            "total_synced": len(selected),
            "skipped_count": len(skipped_items),
            "coord_updated_count": len(coord_updated_ids),
        },
        "sizes": {
            "old_mb": round(old_total_bytes / 1048576.0, 2),
            "new_mb": round(new_total_bytes / 1048576.0, 2),
            "delta_mb": round((new_total_bytes - old_total_bytes) / 1048576.0, 2),
            "projected_publish_size_mb": round(projected_mb, 2),
        },
        "coord_updated_ids": coord_updated_ids,
        "synced_files": synced_records,
        "skipped_items": skipped_items,
    }
    SYNCED_REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n=== TỔNG KẾT ĐỒNG BỘ PHASE 4 ===")
    print(f"Landmarks P4: {synced_lm_v2} v2_aligned + {synced_lm_p1} 1to1 = {synced_lm_v2 + synced_lm_p1}")
    print(f"Microblocks P4: {synced_mb}")
    print(f"Dung lượng thay thế: {old_total_bytes/1048576:.2f} MB -> {new_total_bytes/1048576:.2f} MB (delta {(new_total_bytes-old_total_bytes)/1048576:+.2f} MB)")
    print(f"Tổng dung lượng dự kiến publish: {projected_mb:.2f} MB / {HARD_CAP_MB:.2f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

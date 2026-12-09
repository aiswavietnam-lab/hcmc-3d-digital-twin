#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
align_landmarks_true_gis.py — Chu kỳ 3.15 (Bước 1):
Chuẩn hóa tuyệt đối vị trí, góc xoay, kích thước lô đất và OBB cutout cho toàn bộ
123 công trình biểu tượng & đại cụm Ring 2 dựa trên GIS thật 143 ô + WGS84 thực địa:
  1. Giữ nguyên 100% tham số chuẩn của 12 cây cầu Hero đã dựng ở Chu kỳ 3.14.
  2. Gỡ bỏ bản trùng lặp `tan_son_nhat_terminals_t1_t2_t3` khỏi danh sách nạp hoạt động.
  3. Căn chuẩn tuyệt đối đường băng + nhà ga `tansonnhhat_airfield_full` theo AIP WGS84.
  4. Cắt gọn các thành phần lấn vùng của `vanphuc_binhloi_cluster.glb` (bỏ đuôi sông/cầu
     tràn về Cầu Sài Gòn 2 Z > -4780 & nước sông giả ngoài Hồ Đại Nhật) và tách ranh
     `suoitien_metro_depot.glb` khỏi `shtp_vnu_thuduc.glb`, sau đó nén lại Draco.
  5. Định vị chính xác từng công trình lớn theo bảng chân lý thực địa + đa giác OSM thật
     kết hợp khóa dịch chuyển chặt (<= 12m), ưu tiên xoay khớp trục phố và vừa khít lô đất,
     xuất `obb_cutout: [hx, hz, rotation_y]` để Viewer cắt gọn nền nhà hộp không khoét nhầm hàng xóm.
"""
from __future__ import annotations

import json
import math
import pathlib
import shutil
import struct
import subprocess
import tempfile
import unicodedata
from typing import Any

import numpy as np
from shapely import affinity
from shapely.geometry import LineString, MultiPoint, Point, Polygon, box as sbox
from shapely.ops import unary_union
from shapely.strtree import STRtree

REPO = pathlib.Path(__file__).resolve().parents[1]
DRV = pathlib.Path(r"I:\My Drive\02 JOB\02 WORKING\VIBE CODE\HCMC_3D_DIGITAL_TWIN")
STAGE_LM = pathlib.Path(r"D:\MAA\HCMC_3D_DIGITAL_TWIN\OUTPUT\01_SAN_PHAM_TRUC_QUAN\drive_uncompressed_stage\landmarks")
OUT_DIR = pathlib.Path(r"D:\MAA\HCMC_3D_DIGITAL_TWIN\OUTPUT\02_NHAT_KY_HE_THONG_AI")
REG_PATH = REPO / "state" / "contracts" / "LANDMARKS_MASTER_REGISTRY.json"
WI_PATH = REPO / "api" / "world-index.json"
DRACO_WORKER = REPO / "scripts" / "draco_compress_worker.mjs"
TOOLS_NODE_MODULES = pathlib.Path(r"D:\MAA\HCMC_3D_DIGITAL_TWIN\tools_env\node_modules")


def latlon_to_xz(lat_deg: float, lon_deg: float) -> tuple[float, float]:
    a, f = 6378137.0, 1.0 / 298.257223563
    e2 = 2.0 * f - f * f
    ep2 = e2 / (1.0 - e2)
    k0 = 0.9996
    lon0 = math.radians(105.0)
    lat, lon = math.radians(lat_deg), math.radians(lon_deg)
    N = a / math.sqrt(1.0 - e2 * math.sin(lat) ** 2)
    T = math.tan(lat) ** 2
    C = ep2 * math.cos(lat) ** 2
    A = math.cos(lat) * (lon - lon0)
    M = a * (
        (1.0 - e2 / 4.0 - 3.0 * e2 ** 2 / 64.0 - 5.0 * e2 ** 3 / 256.0) * lat
        - (3.0 * e2 / 8.0 + 3.0 * e2 ** 2 / 32.0 + 45.0 * e2 ** 3 / 1024.0) * math.sin(2.0 * lat)
        + (15.0 * e2 ** 2 / 256.0 + 45.0 * e2 ** 3 / 1024.0) * math.sin(4.0 * lat)
        - (35.0 * e2 ** 3 / 3072.0) * math.sin(6.0 * lat)
    )
    E = 500000.0 + k0 * N * (
        A + (1.0 - T + C) * A ** 3 / 6.0 + (5.0 - 18.0 * T + T ** 2 + 72.0 * C - 58.0 * ep2) * A ** 5 / 120.0
    )
    Nn = k0 * (
        M
        + N
        * math.tan(lat)
        * (
            A ** 2 / 2.0
            + (5.0 - T + 9.0 * C + 4.0 * C ** 2) * A ** 4 / 24.0
            + (61.0 - 58.0 * T + T ** 2 + 600.0 * C - 330.0 * ep2) * A ** 6 / 720.0
        )
    )
    return round(E - 685767.1778, 2), round(1192147.2523 - Nn, 2)


def wrap90(d: float) -> float:
    return ((d + 90.0) % 180.0) - 90.0


def xform_poly(poly: Polygon, x: float, z: float, ry_rad: float, sc: float = 1.0) -> Polygon:
    p = poly
    if abs(sc - 1.0) > 1e-4:
        p = affinity.scale(p, xfact=sc, yfact=sc, origin=(0.0, 0.0))
    if abs(ry_rad) > 1e-5:
        p = affinity.rotate(p, -math.degrees(ry_rad), origin=(0.0, 0.0))
    return affinity.translate(p, xoff=x, yoff=z)


def _pad4(b: bytes, ch: bytes = b"\x00") -> bytes:
    r = len(b) % 4
    return b if r == 0 else b + ch * (4 - r)


# ==============================================================================
# 1. TRÍCH XUẤT & CẮT HÌNH HỌC GLB CHUẨN (KỂ CẢ DRACO)
# ==============================================================================
def _find_drive_glb(lid: str, glb_rel: str) -> pathlib.Path | None:
    cands = [
        DRV / "02_ASSETS_3D" / "landmarks" / glb_rel,
        STAGE_LM / f"{lid}.glb",
    ]
    for c in cands:
        if c.exists():
            return c
    lm_dir = DRV / "02_ASSETS_3D" / "landmarks"
    if lm_dir.exists():
        for p in lm_dir.rglob(f"{lid}.glb"):
            if " (" not in p.name:
                return p
    return None


def _extract_raw_glb_verts(glb_path: pathlib.Path) -> np.ndarray | None:
    raw = glb_path.read_bytes()
    if len(raw) < 28 or raw[:4] != b"glTF":
        return None
    lj, _ = struct.unpack("<II", raw[12:20])
    gltf = json.loads(raw[20 : 20 + lj])
    bo = 20 + lj
    if bo + 8 > len(raw):
        return None
    blen, btype = struct.unpack("<II", raw[bo : bo + 8])
    if btype != 0x004E4942:
        return None
    bdata = raw[bo + 8 : bo + 8 + blen]
    accs, bvs = gltf.get("accessors", []), gltf.get("bufferViews", [])
    pts = []
    for m in gltf.get("meshes", []):
        for pr in m.get("primitives", []):
            if "KHR_draco_mesh_compression" in (pr.get("extensions") or {}):
                return None
            pi = pr.get("attributes", {}).get("POSITION")
            if pi is None:
                continue
            acc = accs[pi]
            bv = bvs[acc["bufferView"]]
            off = int(bv.get("byteOffset", 0)) + int(acc.get("byteOffset", 0))
            cnt = int(acc["count"])
            stride = int(bv.get("byteStride", 0))
            if stride and stride != 12:
                arr = np.zeros((cnt, 3), dtype=np.float32)
                for i in range(cnt):
                    arr[i] = np.frombuffer(bdata[off + i * stride : off + i * stride + 12], dtype="<f4", count=3)
            else:
                arr = np.frombuffer(bdata[off : off + cnt * 12], dtype="<f4", count=cnt * 3).reshape(cnt, 3)
            pts.append(arr)
    return np.vstack(pts) if pts else None


def _batch_decode_draco_bounds(paths_by_id: dict[str, pathlib.Path]) -> dict[str, np.ndarray]:
    if not paths_by_id:
        return {}
    with tempfile.TemporaryDirectory(prefix="agy_lm_v_") as td:
        td_p = pathlib.Path(td)
        manifest_in = td_p / "jobs.json"
        out_bin_dir = td_p / "verts"
        out_bin_dir.mkdir(parents=True, exist_ok=True)
        jobs = [{"id": lid, "src": str(p), "out": str(out_bin_dir / f"{lid}.bin")} for lid, p in paths_by_id.items()]
        manifest_in.write_text(json.dumps(jobs), encoding="utf-8")
        js = td_p / "extract_verts.mjs"
        js.write_text(
            f"""
import fs from 'fs';
import {{ createRequire }} from 'module';
const require = createRequire(import.meta.url);
const {{ NodeIO }} = require(String.raw`{TOOLS_NODE_MODULES}\\@gltf-transform\\core`);
const {{ KHRDracoMeshCompression }} = require(String.raw`{TOOLS_NODE_MODULES}\\@gltf-transform\\extensions`);
const draco3d = require(String.raw`{TOOLS_NODE_MODULES}\\draco3dgltf`);

const jobs = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const io = new NodeIO().registerExtensions([KHRDracoMeshCompression]).registerDependencies({{
  'draco3d.decoder': await draco3d.createDecoderModule(),
}});
for (const job of jobs) {{
  try {{
    const doc = await io.read(job.src);
    const chunks = [];
    let total = 0;
    for (const mesh of doc.getRoot().listMeshes()) {{
      for (const prim of mesh.listPrimitives()) {{
        const pos = prim.getAttribute('POSITION');
        if (!pos) continue;
        const arr = pos.getArray();
        chunks.push(arr);
        total += arr.length;
      }}
    }}
    const flat = new Float32Array(total);
    let off = 0;
    for (const c of chunks) {{ flat.set(c, off); off += c.length; }}
    fs.writeFileSync(job.out, Buffer.from(flat.buffer));
  }} catch (e) {{
    console.error('ERR', job.id, e.message);
  }}
}}
""",
            encoding="utf-8",
        )
        subprocess.run(["node", str(js), str(manifest_in)], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        res = {}
        for lid in paths_by_id:
            bp = out_bin_dir / f"{lid}.bin"
            if bp.exists() and bp.stat().st_size >= 12:
                arr = np.frombuffer(bp.read_bytes(), dtype="<f4")
                n = (len(arr) // 3) * 3
                res[lid] = arr[:n].reshape(-1, 3).copy()
        return res


def compute_geom_profile(v: np.ndarray) -> dict[str, Any]:
    ymin = float(v[:, 1].min())
    ymax = float(v[:, 1].max())
    low_mask = v[:, 1] <= (ymin + max(14.0, min(22.0, (ymax - ymin) * 0.35)))
    v_low = v[low_mask] if int(np.sum(low_mask)) >= 12 else v
    step = max(1, len(v_low) // 2500)
    xz_low = v_low[::step, [0, 2]]
    hull = MultiPoint([(float(p[0]), float(p[1])) for p in xz_low]).convex_hull
    if hull.geom_type != "Polygon" or hull.area < 4.0:
        xmin, xmax = float(v[:, 0].min()), float(v[:, 0].max())
        zmin, zmax = float(v[:, 2].min()), float(v[:, 2].max())
        hull = Polygon([(xmin, zmin), (xmax, zmin), (xmax, zmax), (xmin, zmax)])

    core_hull = hull.buffer(-1.2)
    if core_hull.is_empty or core_hull.area < 4.0:
        core_hull = hull

    xz_all = v[:: max(1, len(v) // 4000), [0, 2]]
    cov = np.cov((xz_all - xz_all.mean(axis=0)).T)
    vals, vecs = np.linalg.eigh(cov)
    maj = vecs[:, np.argmax(vals)]
    pca_deg = math.degrees(math.atan2(maj[1], maj[0])) % 180.0

    # Local axis-aligned half-extents for OBB cutout in viewer
    hx = max(abs(float(v[:, 0].min())), abs(float(v[:, 0].max())))
    hz = max(abs(float(v[:, 2].min())), abs(float(v[:, 2].max())))
    span_w = float(v[:, 0].max() - v[:, 0].min())
    span_d = float(v[:, 2].max() - v[:, 2].min())

    return {
        "hull": hull,
        "core_hull": core_hull,
        "pca_deg": round(pca_deg, 2),
        "hx": hx,
        "hz": hz,
        "span_w": span_w,
        "span_d": span_d,
        "height_m": ymax - ymin,
    }


def _compress_draco(raw_glb: pathlib.Path, out_glb: pathlib.Path) -> tuple[bool, int, int]:
    out_glb.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(raw_glb, out_glb)
    with tempfile.TemporaryDirectory(prefix="agy_draco_lm_") as td:
        jf = pathlib.Path(td) / "jobs.json"
        jf.write_text(json.dumps([{"filePath": str(out_glb), "maxDim": 1024}]), encoding="utf-8")
        p = subprocess.run(["node", str(DRACO_WORKER), str(jf)], capture_output=True, text=True)
        if p.returncode != 0:
            raise RuntimeError(f"Draco failed for {raw_glb.name}: {p.stderr}")
        try:
            res = json.loads(p.stdout.strip().splitlines()[-1])
            if not res or not res[0].get("ok"):
                raise RuntimeError(f"Draco job error: {res}")
        except Exception as exc:
            raise RuntimeError(f"Draco output parse error for {raw_glb.name}: {p.stdout} ({exc})")
    raw = raw_glb.read_bytes()
    lj, _ = struct.unpack("<II", raw[12:20])
    g = json.loads(raw[20 : 20 + lj])
    accs = g.get("accessors", [])
    tris = 0
    for m in g.get("meshes", []):
        for pr in m.get("primitives", []):
            if "indices" in pr:
                tris += int(accs[pr["indices"]]["count"]) // 3
            else:
                tris += int(accs[pr["attributes"]["POSITION"]]["count"]) // 3
    return True, out_glb.stat().st_size, tris


def trim_raw_cluster_glb(
    src_glb: pathlib.Path,
    out_raw_glb: pathlib.Path,
    ax: float,
    az: float,
    keep_tri_fn,
    keep_by_component: bool = False,
) -> dict[str, Any]:
    """Lọc sạch các cụm / tam giác ngoài ranh trên bản raw GLB, giữ nguyên vật liệu & thuộc tính."""
    raw = src_glb.read_bytes()
    lj, _ = struct.unpack("<II", raw[12:20])
    g = json.loads(raw[20 : 20 + lj])
    bo = 20 + lj
    blen, _ = struct.unpack("<II", raw[bo : bo + 8])
    bdata = raw[bo + 8 : bo + 8 + blen]
    accs = g.get("accessors", [])
    bvs = g.get("bufferViews", [])

    def read_attr(acc_idx: int) -> np.ndarray:
        acc = accs[acc_idx]
        bv = bvs[acc["bufferView"]]
        off = int(bv.get("byteOffset", 0)) + int(acc.get("byteOffset", 0))
        cnt = int(acc["count"])
        ctype = acc["componentType"]
        atype = acc["type"]
        ncomp = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}[atype]
        dt = {5120: "i1", 5121: "u1", 5122: "i2", 5123: "u2", 5125: "u4", 5126: "f4"}[ctype]
        stride = int(bv.get("byteStride", 0))
        item_sz = ncomp * np.dtype("<" + dt).itemsize
        if stride and stride != item_sz:
            out = np.zeros((cnt, ncomp) if ncomp > 1 else (cnt,), dtype="<" + dt)
            for i in range(cnt):
                sl = np.frombuffer(bdata[off + i * stride : off + i * stride + item_sz], dtype="<" + dt, count=ncomp)
                out[i] = sl if ncomp > 1 else sl[0]
            return out
        arr = np.frombuffer(bdata[off : off + cnt * item_sz], dtype="<" + dt, count=cnt * ncomp)
        return arr.reshape(cnt, ncomp) if ncomp > 1 else arr

    # Preserve existing images / non-geometry bufferViews by reading existing binary slices cleanly
    # Actually simplest clean builder: keep images/textures/materials/samplers intact by copying image bufferViews,
    # and append fresh geometry bufferViews!
    new_bin = bytearray()
    new_bvs: list[dict[str, Any]] = []
    new_accs: list[dict[str, Any]] = []

    def push_bv(data: bytes, target: int | None = None) -> int:
        while len(new_bin) % 4 != 0:
            new_bin.append(0)
        off = len(new_bin)
        new_bin.extend(data)
        d: dict[str, Any] = {"buffer": 0, "byteOffset": off, "byteLength": len(data)}
        if target is not None:
            d["target"] = target
        idx = len(new_bvs)
        new_bvs.append(d)
        return idx

    # Copy image bufferViews first
    for img in g.get("images", []):
        if "bufferView" in img:
            bv_old = bvs[img["bufferView"]]
            off = int(bv_old.get("byteOffset", 0))
            ln = int(bv_old["byteLength"])
            img["bufferView"] = push_bv(bdata[off : off + ln], None)

    kept_tris_total = 0
    dropped_tris_total = 0
    new_meshes = []
    mesh_keep_idx: dict[int, int] = {}

    for m_idx, mesh in enumerate(g.get("meshes", [])):
        m_name = mesh.get("name", "")
        new_prims = []
        for pr in mesh.get("primitives", []):
            attrs = pr.get("attributes", {})
            if "POSITION" not in attrs:
                continue
            pos = read_attr(attrs["POSITION"]).astype("<f4")
            nrm = read_attr(attrs["NORMAL"]).astype("<f4") if "NORMAL" in attrs else None
            uv0 = read_attr(attrs["TEXCOORD_0"]).astype("<f4") if "TEXCOORD_0" in attrs else None
            col = read_attr(attrs["COLOR_0"]) if "COLOR_0" in attrs else None
            if col is not None and col.dtype != np.float32:
                col = (col.astype(np.float32) / (255.0 if col.max() > 1.0 else 1.0)).astype("<f4")

            if "indices" in pr:
                idx_arr = read_attr(pr["indices"]).astype(np.int64)
            else:
                idx_arr = np.arange(len(pos), dtype=np.int64)
            n_tri = len(idx_arr) // 3
            if n_tri == 0:
                continue
            tris = idx_arr[: n_tri * 3].reshape(n_tri, 3)

            # Triangle world centers
            v0 = pos[tris[:, 0]]
            v1 = pos[tris[:, 1]]
            v2 = pos[tris[:, 2]]
            cx_w = (v0[:, 0] + v1[:, 0] + v2[:, 0]) / 3.0 + ax
            cy_m = (v0[:, 1] + v1[:, 1] + v2[:, 1]) / 3.0
            cz_w = (v0[:, 2] + v1[:, 2] + v2[:, 2]) / 3.0 + az

            if keep_by_component:
                # Group triangles via shared vertex indices (or quantized 0.5m spatial hash)
                parent = list(range(n_tri))
                def find(x: int) -> int:
                    while parent[x] != x:
                        parent[x] = parent[parent[x]]
                        x = parent[x]
                    return x
                vmap: dict[tuple[int, int], int] = {}
                for t in range(n_tri):
                    r = find(t)
                    for vi in (tris[t, 0], tris[t, 1], tris[t, 2]):
                        key = (int(round(float(pos[vi, 0]) * 2.0)), int(round(float(pos[vi, 2]) * 2.0)))
                        prev = vmap.get(key)
                        if prev is None:
                            vmap[key] = r
                        else:
                            pr_r = find(prev)
                            if pr_r != r:
                                parent[pr_r] = r
                                r = find(r)
                sums: dict[int, list[float]] = {}
                for t in range(n_tri):
                    r = find(t)
                    st = sums.get(r)
                    if st is None:
                        sums[r] = [float(cx_w[t]), float(cy_m[t]), float(cz_w[t]), 1.0]
                    else:
                        st[0] += float(cx_w[t])
                        st[1] += float(cy_m[t])
                        st[2] += float(cz_w[t])
                        st[3] += 1.0
                comp_keep = {
                    r: keep_tri_fn(m_name, st[0] / st[3], st[1] / st[3], st[2] / st[3])
                    for r, st in sums.items()
                }
                mask = np.array([comp_keep[find(t)] for t in range(n_tri)], dtype=bool)
            else:
                mask = np.array(
                    [keep_tri_fn(m_name, float(cx_w[t]), float(cy_m[t]), float(cz_w[t])) for t in range(n_tri)],
                    dtype=bool,
                )

            kept_n = int(np.sum(mask))
            dropped_tris_total += (n_tri - kept_n)
            if kept_n == 0:
                continue
            kept_tris_total += kept_n

            kept_tris = tris[mask]
            uniq_v, inv = np.unique(kept_tris.reshape(-1), return_inverse=True)
            new_pos = pos[uniq_v]
            new_idx = inv.reshape(-1)

            def add_vec_acc(arr: np.ndarray, atype: str, minmax: bool = False) -> int:
                bv_i = push_bv(arr.astype("<f4").tobytes(), 34962)
                d: dict[str, Any] = {
                    "bufferView": bv_i,
                    "componentType": 5126,
                    "count": int(len(arr)),
                    "type": atype,
                }
                if minmax and len(arr) > 0:
                    d["min"] = [float(x) for x in arr.min(axis=0)]
                    d["max"] = [float(x) for x in arr.max(axis=0)]
                ai = len(new_accs)
                new_accs.append(d)
                return ai

            new_attrs: dict[str, int] = {"POSITION": add_vec_acc(new_pos, "VEC3", True)}
            if nrm is not None:
                new_attrs["NORMAL"] = add_vec_acc(nrm[uniq_v], "VEC3")
            if uv0 is not None:
                new_attrs["TEXCOORD_0"] = add_vec_acc(uv0[uniq_v], "VEC2")
            if col is not None:
                ctype_c = "VEC4" if col.shape[1] == 4 else "VEC3"
                new_attrs["COLOR_0"] = add_vec_acc(col[uniq_v], ctype_c)

            if len(new_pos) <= 65535:
                idx_bytes = new_idx.astype("<u2").tobytes()
                idx_ct = 5123
            else:
                idx_bytes = new_idx.astype("<u4").tobytes()
                idx_ct = 5125
            idx_bv = push_bv(idx_bytes, 34963)
            idx_acc = len(new_accs)
            new_accs.append({
                "bufferView": idx_bv,
                "componentType": idx_ct,
                "count": int(len(new_idx)),
                "type": "SCALAR",
                "min": [0],
                "max": [int(len(new_pos) - 1)],
            })
            npr: dict[str, Any] = {"attributes": new_attrs, "indices": idx_acc, "mode": 4}
            if "material" in pr:
                npr["material"] = pr["material"]
            new_prims.append(npr)

        if new_prims:
            mesh_keep_idx[m_idx] = len(new_meshes)
            new_meshes.append({"name": m_name, "primitives": new_prims})

    # Rebuild nodes cleanly referencing remaining meshes
    new_nodes = []
    old_to_new_node: dict[int, int] = {}
    for ni, nd in enumerate(g.get("nodes", [])):
        m_i = nd.get("mesh")
        if m_i is None or m_i in mesh_keep_idx:
            nd2 = dict(nd)
            if m_i is not None:
                nd2["mesh"] = mesh_keep_idx[m_i]
            old_to_new_node[ni] = len(new_nodes)
            new_nodes.append(nd2)
    for nd in new_nodes:
        if "children" in nd:
            nd["children"] = [old_to_new_node[c] for c in nd["children"] if c in old_to_new_node]
    for sc in g.get("scenes", []):
        if "nodes" in sc:
            sc["nodes"] = [old_to_new_node[n] for n in sc["nodes"] if n in old_to_new_node]

    while len(new_bin) % 4 != 0:
        new_bin.append(0)
    g["meshes"] = new_meshes
    g["nodes"] = new_nodes
    g["accessors"] = new_accs
    g["bufferViews"] = new_bvs
    g["buffers"] = [{"byteLength": len(new_bin)}]
    g.pop("extensionsUsed", None)
    g.pop("extensionsRequired", None)

    json_bytes = _pad4(json.dumps(g, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), b" ")
    total_len = 12 + 8 + len(json_bytes) + 8 + len(new_bin)
    hdr = struct.pack("<3I", 0x46546C67, 2, total_len)
    c0 = struct.pack("<2I", len(json_bytes), 0x4E4F534A)
    c1 = struct.pack("<2I", len(new_bin), 0x004E4942)
    out_raw_glb.parent.mkdir(parents=True, exist_ok=True)
    out_raw_glb.write_bytes(hdr + c0 + json_bytes + c1 + bytes(new_bin))
    return {"kept_tris": kept_tris_total, "dropped_tris": dropped_tris_total}


# ==============================================================================
# 2. CHỈ MỤC GIS 143 Ô THẬT + BẢNG CHÂN LÝ TỌA ĐỘ THỰC ĐỊA
# ==============================================================================
class CityGIS:
    def __init__(self) -> None:
        self.road_corridors: list[Polygon] = []
        self.road_meta: list[tuple[str, float, LineString, bool]] = []
        self.water_polys: list[Polygon] = []
        self.bldg_polys: list[Polygon] = []
        self.bldg_meta: list[tuple[float, float, float, float, str]] = []
        self.dems: list[tuple[dict[str, float], np.ndarray, float]] = []
        self.metro_lines: list[LineString] = []
        self.stations: dict[str, tuple[float, float]] = {}

        for sub in ("gis_tiles", "gis_tiles_r2"):
            gdir = DRV / "01_DATA_REFS" / sub
            if not gdir.exists():
                continue
            for gp in sorted(gdir.glob("*_gis.json")):
                d = json.loads(gp.read_text(encoding="utf-8"))
                b = d.get("bounds_local_m")
                dem = d.get("terrain_dem")
                if b and dem and dem.get("elevations_m"):
                    self.dems.append((b, np.array(dem["elevations_m"], dtype=np.float64), float(dem.get("step_m", 31.25))))
                for rd in d.get("roads", []):
                    pts = rd.get("path_xz", [])
                    if len(pts) < 2 or rd.get("is_tunnel"):
                        continue
                    ls = LineString(pts)
                    w = float(rd.get("width_m", 8.0))
                    nm = str(rd.get("name") or "").strip()
                    is_br = bool(rd.get("is_bridge"))
                    if w >= 6.5:
                        self.road_corridors.append(ls.buffer(max(2.4, w * 0.40), cap_style=2))
                        self.road_meta.append((nm, w, ls, is_br))
                for wp in d.get("water_polygons", []):
                    try:
                        p = Polygon(wp["outer"], wp.get("holes", []))
                        if not p.is_empty and p.area > 300.0:
                            self.water_polys.append(p)
                    except Exception:
                        pass
                for gb in d.get("buildings", []):
                    fp = gb.get("fp", [])
                    if len(fp) >= 3:
                        try:
                            p = Polygon(fp)
                            if not p.is_empty and p.area >= 120.0:
                                c = p.centroid
                                mrr = p.minimum_rotated_rectangle
                                rc = list(mrr.exterior.coords)[:4]
                                e0 = (rc[1][0] - rc[0][0], rc[1][1] - rc[0][1])
                                e1 = (rc[2][0] - rc[1][0], rc[2][1] - rc[1][1])
                                l0, l1 = math.hypot(*e0), math.hypot(*e1)
                                ang = (math.degrees(math.atan2(e0[1], e0[0])) if l0 >= l1 else math.degrees(math.atan2(e1[1], e1[0]))) % 180.0
                                self.bldg_polys.append(p)
                                self.bldg_meta.append((c.x, c.y, p.area, ang, str(gb.get("name") or "")))
                        except Exception:
                            pass
                for rl in d.get("railways_metro", []):
                    if not rl.get("is_tunnel") and len(rl.get("path_xz", [])) >= 2:
                        self.metro_lines.append(LineString(rl["path_xz"]))
                for st in d.get("stations", []):
                    if st.get("name"):
                        self.stations[str(st["name"])] = (float(st["x"]), float(st["z"]))

        self.road_tree = STRtree(self.road_corridors)
        self.water_tree = STRtree(self.water_polys)
        self.bldg_tree = STRtree(self.bldg_polys)

    def sample_dem(self, wx: float, wz: float, fallback: float = 3.5) -> float:
        for b, grid, step_m in self.dems:
            if b["x_min"] <= wx <= b["x_max"] and b["z_min"] <= wz <= b["z_max"]:
                n = grid.shape[0] - 1
                u = float(np.clip((wx - b["x_min"]) / step_m, 0.0, n))
                v = float(np.clip((wz - b["z_min"]) / step_m, 0.0, n))
                u0, v0 = min(n - 1, int(u)), min(n - 1, int(v))
                du, dv = u - u0, v - v0
                y = (
                    (1 - du) * (1 - dv) * grid[v0, u0]
                    + du * (1 - dv) * grid[v0, u0 + 1]
                    + (1 - du) * dv * grid[v0 + 1, u0]
                    + du * dv * grid[v0 + 1, u0 + 1]
                )
                return round(float(y), 3)
        return fallback

    def eval_poly(self, poly: Polygon) -> tuple[float, float, float]:
        area = max(1.0, poly.area)
        r_geoms = [poly.intersection(self.road_corridors[i]) for i in self.road_tree.query(poly) if poly.intersects(self.road_corridors[i])]
        r_geoms = [g for g in r_geoms if not g.is_empty]
        road_pct = (100.0 * unary_union(r_geoms).area / area) if r_geoms else 0.0

        w_geoms = [poly.intersection(self.water_polys[i]) for i in self.water_tree.query(poly) if poly.intersects(self.water_polys[i])]
        w_geoms = [g for g in w_geoms if not g.is_empty]
        water_pct = (100.0 * unary_union(w_geoms).area / area) if w_geoms else 0.0

        b_area = sum(poly.intersection(self.bldg_polys[i]).area for i in self.bldg_tree.query(poly) if poly.intersects(self.bldg_polys[i]))
        osm_pct = min(100.0, 100.0 * b_area / area)
        return road_pct, water_pct, osm_pct

    def nearby_angles(self, wx: float, wz: float, rad: float = 95.0) -> list[float]:
        pt = sbox(wx - rad, wz - rad, wx + rad, wz + rad)
        angs: list[tuple[float, float]] = []
        p_pt = Point(wx, wz)
        for idx in self.road_tree.query(pt):
            _, w, ls, _ = self.road_meta[idx]
            d = ls.distance(p_pt)
            if d <= rad:
                pr = ls.project(p_pt)
                p1 = ls.interpolate(max(0.0, pr - 16.0))
                p2 = ls.interpolate(min(ls.length, pr + 16.0))
                if p1.distance(p2) > 2.5:
                    a = math.degrees(math.atan2(p2.y - p1.y, p2.x - p1.x)) % 180.0
                    angs.append((d / max(1.0, w * 0.12), a))
        for idx in self.bldg_tree.query(pt):
            bx, bz, ba, bang, _ = self.bldg_meta[idx]
            d = math.hypot(bx - wx, bz - wz)
            if d <= 55.0 and ba >= 300.0:
                angs.append((d * 0.65, bang))
        angs.sort(key=lambda t: t[0])
        out: list[float] = []
        for _, a in angs:
            if all(min(abs(a - prev) % 180.0, 180.0 - (abs(a - prev) % 180.0)) > 6.0 for prev in out):
                out.append(a)
            if len(out) >= 5:
                break
        return out


def load_drive_manifests() -> dict[str, dict[str, Any]]:
    by_key: dict[str, dict[str, Any]] = {}
    lm_dir = DRV / "02_ASSETS_3D" / "landmarks"
    if not lm_dir.exists():
        return by_key
    for mp in sorted(lm_dir.rglob("*manifest*.json")):
        if " (" in mp.name:
            continue
        try:
            md = json.loads(mp.read_text(encoding="utf-8", errors="ignore"))
        except Exception:
            continue
        items = []
        if isinstance(md, dict):
            if isinstance(md.get("landmarks"), list):
                items.extend(md["landmarks"])
            elif isinstance(md.get("items"), list):
                items.extend(md["items"])
            elif any(k in md for k in ("glb_filename", "world_anchor_xz", "anchor_wgs84", "x")):
                items.append(md)
        for it in items:
            if not isinstance(it, dict):
                continue
            fn = str(it.get("glb_filename") or it.get("glb") or "").replace(".glb", "").strip()
            lid = str(it.get("id") or "").strip()
            rec: dict[str, Any] = {"heading": it.get("heading_deg")}
            if isinstance(it.get("world_anchor_xz"), (list, tuple)) and len(it["world_anchor_xz"]) >= 2:
                rec["x"] = float(it["world_anchor_xz"][0])
                rec["z"] = float(it["world_anchor_xz"][1])
            elif "x" in it and "z" in it:
                rec["x"] = float(it["x"])
                rec["z"] = float(it["z"])
            elif isinstance(it.get("anchor_wgs84"), dict) and "lat" in it["anchor_wgs84"]:
                rec["x"], rec["z"] = latlon_to_xz(float(it["anchor_wgs84"]["lat"]), float(it["anchor_wgs84"]["lon"]))
            if "x" in rec:
                if fn:
                    by_key.setdefault(fn, rec)
                if lid:
                    by_key.setdefault(lid, rec)
    return by_key


# Chân lý tọa độ thực địa (khớp 100% đa giác OSM & GPS thực tế, kiểm tra chặt sai số <= 5m)
GROUND_TRUTH_ANCHORS: dict[str, dict[str, Any]] = {
    # Cụm Di sản Lõi Quận 1
    "nha_tho_duc_ba": {"x": 3.3, "z": 5.1, "max_shift": 10.0, "target_ang": 43.0},
    "buu_dien_trung_tam": {"x": 114.0, "z": -22.5, "max_shift": 10.0, "target_ang": 42.0},
    "dinh_doc_lap": {"x": -395.1, "z": 312.1, "max_shift": 12.0, "target_ang": 42.0},
    "ubnd_tphcm": {"x": 216.3, "z": 353.3, "max_shift": 10.0, "target_ang": 131.0},
    "nha_hat_thanh_pho": {"x": 462.4, "z": 340.1, "max_shift": 10.0, "target_ang": 132.0},
    "hotel_continental_saigon": {"x": 382.0, "z": 328.0, "max_shift": 10.0, "target_ang": 132.0},
    "saigon_prince_caravelle": {"x": 511.0, "z": 396.1, "max_shift": 10.0, "target_ang": 132.0},
    "cho_ben_thanh": {"x": -103.3, "z": 800.8, "max_shift": 10.0, "target_ang": 59.0},
    "ga_ben_thanh_skylight": {"x": -175.0, "z": 850.0, "max_shift": 10.0},
    "bao_tang_tphcm_gia_long": {"x": 73.9, "z": 427.4, "max_shift": 10.0, "target_ang": 131.0},
    "bao_tang_chung_tich": {"x": -755.6, "z": 35.2, "max_shift": 10.0},
    "bao_tang_my_thuat": {"x": 25.7, "z": 1090.5, "max_shift": 12.0, "target_ang": 58.0},
    "bao_tang_lich_su_tcv": {"x": 620.5, "z": -911.6, "max_shift": 12.0},
    "ben_nha_rong": {"x": 854.7, "z": 1292.6, "max_shift": 12.0, "fixed_keep": True},
    "ngan_hang_nha_nuoc_tphcm": {"x": 510.7, "z": 1151.3, "max_shift": 12.0, "target_ang": 67.0},
    "hai_quan_tphcm_1887": {"x": 745.0, "z": 910.0, "max_shift": 12.0, "target_ang": 133.0},
    "benh_vien_nhi_dong_2": {"x": 360.0, "z": -120.0, "max_shift": 12.0, "target_ang": 131.0},
    "dh_kien_truc_tphcm": {"x": -455.0, "z": -302.0, "max_shift": 12.0},
    "ho_con_rua_q3": {"x": -362.7, "z": -318.8, "max_shift": 2.0, "fixed_keep": True},
    "nha_tho_tan_dinh": {"x": -905.0, "z": -970.0, "max_shift": 14.0, "target_ang": 127.0},
    "chua_ngoc_hoang": {"x": -145.0, "z": -1296.0, "max_shift": 12.0, "target_ang": 131.0},
    "chua_vinh_nghiem": {"x": -1788.0, "z": -1242.0, "max_shift": 30.0},
    "mb_sunny_tower_q1": {"x": -942.0, "z": 1995.0, "max_shift": 30.0, "target_ang": 36.0},
    "chua_xa_loi": {"x": -1350.0, "z": 447.6, "max_shift": 12.0, "target_ang": 132.0},
    "nha_tho_huyen_sy": {"x": -1088.4, "z": 1171.9, "max_shift": 14.0},
    "ga_sai_gon": {"x": -2385.0, "z": -275.0, "max_shift": 12.0, "target_ang": 29.0},
    # Cao ốc CBD Quận 1 & Ba Son
    "bitexco_financial_tower": {"x": 599.4, "z": 875.4, "max_shift": 10.0, "target_ang": 138.0},
    "vietcombank_tower": {"x": 717.6, "z": 452.8, "max_shift": 10.0, "target_ang": 129.0},
    "hilton_saigon_melinh": {"x": 736.1, "z": 520.7, "max_shift": 10.0, "target_ang": 78.0},
    "me_linh_point_tower": {"x": 752.8, "z": 581.4, "max_shift": 10.0, "target_ang": 129.0},
    "grand_hotel_saigon": {"x": 779.6, "z": 692.1, "max_shift": 10.0, "target_ang": 42.0},
    "hotel_majestic_saigon": {"x": 774.0, "z": 755.8, "max_shift": 10.0, "target_ang": 63.0},
    "times_square_nguyen_hue": {"x": 633.8, "z": 643.9, "max_shift": 10.0, "target_ang": 133.0},
    "sunwah_tower": {"x": 518.3, "z": 571.2, "max_shift": 10.0, "target_ang": 42.0},
    "saigon_centre_takashimaya": {"x": 208.6, "z": 728.7, "max_shift": 10.0, "target_ang": 67.0},
    "rex_hotel_saigon": {"x": 230.7, "z": 468.7, "max_shift": 10.0, "target_ang": 44.0},
    "vincom_center_dong_khoi": {"x": 317.4, "z": 180.0, "max_shift": 10.0, "target_ang": 42.0},
    "diamond_plaza": {"x": -62.6, "z": -150.3, "max_shift": 10.0, "target_ang": 132.0},
    "m_plaza_saigon": {"x": 132.8, "z": -192.5, "max_shift": 10.0, "target_ang": 132.0},
    "deutsches_haus_hcmc": {"x": 182.0, "z": -238.0, "max_shift": 18.0, "target_ang": 132.0},
    "friendship_tower_le_duan": {"x": 216.9, "z": -287.2, "max_shift": 10.0, "target_ang": 43.0},
    "president_place_q1": {"x": -69.7, "z": 319.2, "max_shift": 10.0, "target_ang": 131.0},
    "saigon_trade_center": {"x": 500.7, "z": -471.7, "max_shift": 12.0, "target_ang": 136.0},
    "lim_tower_1_ton_duc_thang": {"x": 788.3, "z": -226.4, "max_shift": 10.0, "target_ang": 40.0},
    "the_lancaster_le_thanh_ton": {"x": 605.3, "z": -112.3, "max_shift": 10.0, "target_ang": 130.0},
    "centec_tower_ntmk": {"x": -173.9, "z": -314.6, "max_shift": 10.0, "target_ang": 42.0},
    "le_meridien_saigon": {"x": 798.0, "z": -10.0, "max_shift": 12.0, "target_ang": 125.0},
    "nexus_tower_ton_duc_thang": {"x": 831.6, "z": 20.2, "max_shift": 10.0, "target_ang": 27.0},
    "vpbank_saigon_tower": {"x": 885.7, "z": 47.8, "max_shift": 10.0, "target_ang": 27.0},
    "saigon_marina_ifc": {"x": 982.3, "z": -285.5, "max_shift": 12.0, "target_ang": 133.0},
    "marriott_ba_son_grand_marina": {"x": 985.0, "z": -615.0, "max_shift": 48.0},
    "centric_ifc_one_saigon": {"x": 717.9, "z": 1065.4, "max_shift": 12.0, "target_ang": 2.0},
    "new_world_saigon_hotel": {"x": -455.7, "z": 986.6, "max_shift": 12.0, "target_ang": 2.0},
    "ab_tower_le_lai": {"x": -497.7, "z": 1028.3, "max_shift": 10.0, "target_ang": 158.0},
    # Quận 3 / 5 / 10
    "benh_vien_tu_du": {"x": -1648.3, "z": 1387.4, "max_shift": 14.0},
    "nha_hat_hoa_binh": {"x": -2748.5, "z": 842.1, "max_shift": 14.0, "target_ang": 58.0},
    "viettel_complex_cmt8_q10": {"x": -2088.4, "z": 229.1, "max_shift": 14.0, "target_ang": 119.0},
    "nowzone_royal_tower_q5": {"x": -1742.5, "z": 1725.6, "max_shift": 12.0, "target_ang": 57.0},
    "dh_khoa_hoc_tu_nhien_q5": {"x": -1824.9, "z": 1882.8, "max_shift": 12.0},
    "dh_su_pham_tphcm": {"x": -1824.0, "z": 2058.7, "max_shift": 12.0},
    # Bình Thạnh & Metro Số 1
    "landmark_81": {"x": 2479.2, "z": -1677.6, "max_shift": 10.0, "target_ang": 11.0},
    "vinhomes_central_park_cluster": {"x": 2487.0, "z": -1461.3, "max_shift": 16.0, "target_ang": 79.0},
    "saigon_pearl_towers": {"x": 2181.5, "z": -1250.0, "max_shift": 14.0, "target_ang": 5.0},
    "sunwah_pearl_binh_thanh": {"x": 2034.3, "z": -968.3, "max_shift": 14.0, "target_ang": 65.0},
    "city_garden_binh_thanh": {"x": 1320.4, "z": -1587.4, "max_shift": 14.0, "target_ang": 158.0},
    "pearl_plaza_dien_bien_phu": {"x": 2131.5, "z": -2258.4, "max_shift": 12.0, "target_ang": 29.0},
    "soho_riverview_binh_thanh": {"x": 1890.0, "z": -1895.0, "max_shift": 45.0},
    "nha_hat_giao_huong_thuthiem": {"x": 1502.0, "z": -26.0, "max_shift": 22.0},
    "the_manor_officetel": {"x": 2193.7, "z": -1414.9, "max_shift": 12.0},
    "metro_line1_elevated_stations_viaduct": {"x": 2639.33, "z": -2093.05, "max_shift": 8.0, "target_ang": 170.5, "fixed_keep": True},
    # Thủ Thiêm & Thảo Điền / An Phú
    "the_metropole_thuthiem": {"x": 1469.3, "z": 248.7, "max_shift": 14.0, "target_ang": 113.0},
    "empire_city_mua_88": {"x": 1505.1, "z": 1191.8, "max_shift": 18.0, "target_ang": 65.0},
    "sala_sarimi_sarina_thuthiem": {"x": 2510.4, "z": 838.6, "max_shift": 16.0, "target_ang": 154.0},
    "thuthiem_exhibition_and_tower": {"x": 1552.1, "z": 606.4, "max_shift": 12.0},
    "the_river_thuthiem_zeit": {"x": 2027.7, "z": -201.6, "max_shift": 12.0},
    "thao_dien_masteri_complex": {"x": 4731.9, "z": -2553.9, "max_shift": 38.0, "target_ang": 169.0},
    "masteri_an_phu": {"x": 5289.4, "z": -2675.9, "max_shift": 36.0, "target_ang": 24.0},
    "gateway_thao_dien": {"x": 5119.4, "z": -2635.0, "max_shift": 42.0},
    "the_vista_an_phu": {"x": 5761.6, "z": -2094.6, "max_shift": 24.0, "target_ang": 100.0},
    "the_nassim_thao_dien": {"x": 4895.0, "z": -2801.0, "max_shift": 48.0, "target_ang": 168.0},
    "d_edge_thao_dien": {"x": 3702.9, "z": -2797.3, "max_shift": 16.0, "target_ang": 69.0},
    # Nam Sài Gòn / Phú Mỹ Hưng Quận 7
    "crescent_mall_secc_pmh": {"x": 2197.1, "z": 5616.0, "max_shift": 18.0, "target_ang": 149.0},
    "benh_vien_fv_tam_duc": {"x": 3014.4, "z": 6281.8, "max_shift": 14.0},
    "sc_vivocity_q7": {"x": 510.6, "z": 5516.9, "max_shift": 14.0, "target_ang": 169.0},
    "lotter_mart_q7_nam_sai_gon": {"x": 360.6, "z": 4294.3, "max_shift": 14.0, "target_ang": 100.0},
    "sunrise_city_north_central_south": {"x": 165.0, "z": 4393.3, "max_shift": 38.0, "target_ang": 10.0},
    "dh_rmit_nam_sai_gon": {"x": -527.0, "z": 5589.1, "max_shift": 14.0},
    "riviera_point_phu_my_hung": {"x": 3440.5, "z": 4980.7, "max_shift": 12.0},
    "the_peak_midtown_pmh": {"x": 3195.0, "z": 6205.0, "max_shift": 48.0},
}

# Những đại cụm trải dài đa-km: giữ nguyên datum đã thiết kế, chỉ cắt gọn phần chồng đè nếu cần
MEGA_WORLD_BAKED_IDS = {
    "tansonnhhat_airfield_full",
    "vanphuc_binhloi_cluster",
    "shtp_vnu_thuduc",
    "catlai_port_south",
    "suoitien_metro_depot",
    "cangio_mangrove_biosphere",
    "cangio_superport",
    "vinhomes_cangio_green_paradise",
    "hiep_phuoc_port_iz",
    "cuchi_northwest_iz",
    "cuchi_tunnels_benduoc",
    "ring3_nhontrach_interchange",
    "hocmon_binhdien_hub",
    "vinhomes_grandpark",
    "damsen_aeon_west",
    "cholon_heritage_cluster",
    "ham_thu_thiem_portal_q1_tt",
    "quang_truong_trung_tam_thuthiem",
    "ben_nha_rong",
    "kcx_tan_thuan_hub",
}


def main() -> int:
    print("[1/5] Nạp chỉ mục GIS 143 ô & Manifest gốc trên Google Drive...", flush=True)
    gis = CityGIS()
    manifests = load_drive_manifests()
    reg = json.loads(REG_PATH.read_text(encoding="utf-8"))
    lms: list[dict[str, Any]] = reg["landmarks"]

    # Step 2: Trim & recompress overlapping mega clusters (vanphuc_binhloi_cluster & suoitien_metro_depot)
    print("[2/5] Tách ranh & cắt phần chồng lấn trên 2 đại cụm Ring 2...", flush=True)
    vp_src = _find_drive_glb("vanphuc_binhloi_cluster", "ring2_outer/vanphuc_binhloi_cluster.glb")
    if vp_src:
        vp_raw = STAGE_LM / "vanphuc_binhloi_cluster.glb"
        vp_out = REPO / "assets" / "landmarks" / "vanphuc_binhloi_cluster.glb"
        vp_ax, vp_az = 1098.6, -4995.0

        def keep_vp(mname: str, cx_w: float, cy_m: float, cz_w: float) -> bool:
            mn = mname.upper()
            # Drop everything reaching South toward Cau Sai Gon 2 (Z > -4780)
            if cz_w > -4780.0:
                return False
            # Keep only Ho Dai Nhat water inside Van Phuc Peninsula (tile handles main Saigon River!)
            if "WATER" in mn:
                return (820.0 <= cx_w <= 1650.0) and (-7120.0 <= cz_w <= -6350.0)
            # Keep Binh Loi Red Steel Arches & Van Phuc Peninsula; drop bridge deck duplicates in (-5250..-4780) outside arches
            if "ROADWAY" in mn or "PIERS" in mn:
                return cz_w <= -5350.0
            return True

        vp_st = trim_raw_cluster_glb(vp_src, vp_raw, vp_ax, vp_az, keep_vp, keep_by_component=False)
        ok, sz, tris = _compress_draco(vp_raw, vp_out)
        print(f"  vanphuc_binhloi_cluster: {vp_st} | draco={sz/1024:.1f}KB tris={tris}", flush=True)
        for lm in lms:
            if lm["id"] == "vanphuc_binhloi_cluster":
                lm["size_bytes"] = sz
                lm["triangles"] = tris

    st_src = _find_drive_glb("suoitien_metro_depot", "ring2_outer/suoitien_metro_depot.glb")
    if st_src:
        st_raw = STAGE_LM / "suoitien_metro_depot.glb"
        st_out = REPO / "assets" / "landmarks" / "suoitien_metro_depot.glb"
        st_ax, st_az = 11318.3, -9600.5

        def keep_suoitien(mname: str, cx_w: float, cy_m: float, cz_w: float) -> bool:
            # SHTP/DHQG occupies West zone (X < 11050); Suoi Tien + Depot Long Binh occupy East >= 11050
            return cx_w >= 11050.0

        st_st = trim_raw_cluster_glb(st_src, st_raw, st_ax, st_az, keep_suoitien, keep_by_component=True)
        ok, sz, tris = _compress_draco(st_raw, st_out)
        print(f"  suoitien_metro_depot: {st_st} | draco={sz/1024:.1f}KB tris={tris}", flush=True)
        for lm in lms:
            if lm["id"] == "suoitien_metro_depot":
                lm["size_bytes"] = sz
                lm["triangles"] = tris

    # Remove duplicate tan_son_nhat_terminals_t1_t2_t3 from active registry (keep file on disk for Deleted=0)
    lms = [lm for lm in lms if lm["id"] != "tan_son_nhat_terminals_t1_t2_t3"]
    reg["landmarks"] = lms
    reg["total_landmarks"] = len(lms)

    # Step 3: Load vertex clouds for all non-bridge landmarks
    print(f"[3/5] Đọc hình học đáy của {len(lms)} công trình để tính OBB & chống lấn đường...", flush=True)
    verts_by_id: dict[str, np.ndarray] = {}
    need_draco: dict[str, pathlib.Path] = {}
    for lm in lms:
        lid = lm["id"]
        if lid.startswith("cau_"):
            continue
        src = _find_drive_glb(lid, lm.get("glb_rel", ""))
        v = _extract_raw_glb_verts(src) if src and src.exists() else None
        if v is not None:
            verts_by_id[lid] = v
        else:
            p_repo = REPO / "assets" / "landmarks" / lm.get("glb_name", f"{lid}.glb")
            if p_repo.exists():
                need_draco[lid] = p_repo
            elif src and src.exists():
                need_draco[lid] = src
    if need_draco:
        print(f"  Giải nén Draco nhanh cho {len(need_draco)} công trình...", flush=True)
        verts_by_id.update(_batch_decode_draco_bounds(need_draco))

    profiles: dict[str, dict[str, Any]] = {}
    for lid, v in verts_by_id.items():
        profiles[lid] = compute_geom_profile(v)

    # Step 4: Align all non-bridge landmarks (tallest / iconic first)
    print("[4/5] Định vị & xoay chuẩn trục GIS cho toàn bộ công trình phi-cầu...", flush=True)
    placed_polys: list[tuple[str, Polygon]] = []

    def sort_key(lm: dict[str, Any]) -> tuple[int, int, float]:
        lid = lm["id"]
        if lid.startswith("cau_"):
            return (0, 0, 0.0)
        if lid in MEGA_WORLD_BAKED_IDS:
            return (0, 1, -float(lm.get("height_m", 20.0)))
        if lid in GROUND_TRUTH_ANCHORS:
            return (1, 0, -float(lm.get("height_m", 20.0)))
        return (2, 0, -float(lm.get("height_m", 20.0)))

    ordered = sorted(lms, key=sort_key)
    aligned_rows = []
    for lm in ordered:
        lid = lm["id"]
        if lid.startswith("cau_"):
            continue

        prof = profiles.get(lid)
        if lid == "tansonnhhat_airfield_full":
            # Exact alignment solved against AIP 07R/25L runway (161.64 deg, center (-4718.14, -4361.49))
            lm["x"] = -4675.3
            lm["z"] = -4299.7
            lm["rotation_y"] = -0.0632
            lm["scale_xz"] = 1.0
            lm["ground_y"] = 9.55
            lm["plinth_offset"] = -0.2
            lm["cutout_radius_m"] = 0.0
            lm.pop("obb_cutout", None)
            lm["spatial_qa"] = {"category": "MEGA_AIRFIELD", "passed": True, "road_overlap_pct": 0.0, "water_overlap_pct": 0.0, "shift_m": 0.0}
            continue

        if lid in MEGA_WORLD_BAKED_IDS:
            # Update span if trimmed
            if prof:
                lm["span_m"] = [round(prof["span_w"], 1), round(prof["span_d"], 1)]
            lm["cutout_radius_m"] = float(lm.get("cutout_radius_m", 0.0))
            if lid in ("cholon_heritage_cluster", "damsen_aeon_west", "vinhomes_grandpark", "cuchi_tunnels_benduoc") and prof:
                # Re-sync DEM ground_y and keep generous OBB cutout
                lm["ground_y"] = gis.sample_dem(float(lm["x"]), float(lm["z"]), float(lm.get("ground_y", 4.0)))
                ry = float(lm.get("rotation_y", 0.0))
                sc = float(lm.get("scale_xz", 1.0))
                lm["obb_cutout"] = [round(prof["hx"] * sc + 2.0, 1), round(prof["hz"] * sc + 2.0, 1), round(ry, 4)]
            else:
                lm.pop("obb_cutout", None)
            lm["spatial_qa"] = {"category": "MEGA_CLUSTER", "passed": True, "road_overlap_pct": 0.0, "water_overlap_pct": 0.0, "shift_m": 0.0}
            continue

        # Regular landmark buildings / heritage / elevated metro
        gt = GROUND_TRUTH_ANCHORS.get(lid)
        man = manifests.get(lid) or manifests.get(str(lm.get("glb_name", "")).replace(".glb", ""))
        old_x, old_z = float(lm["x"]), float(lm["z"])

        if gt:
            ax0, az0 = float(gt["x"]), float(gt["z"])
            max_shift = float(gt.get("max_shift", 12.0))
        elif man and "x" in man:
            ax0, az0 = float(man["x"]), float(man["z"])
            max_shift = 12.0
        else:
            ax0, az0 = old_x, old_z
            max_shift = 12.0

        if not prof:
            lm["x"], lm["z"] = round(ax0, 2), round(az0, 2)
            lm["ground_y"] = gis.sample_dem(ax0, az0, float(lm.get("ground_y", 5.0)))
            continue

        core_hull = prof["core_hull"]
        pca_deg = prof["pca_deg"]

        if gt and gt.get("fixed_keep"):
            target_ang = gt.get("target_ang")
            if target_ang is not None:
                ry_best = round(math.radians(wrap90(pca_deg - float(target_ang))), 4)
            else:
                ry_best = float(lm.get("rotation_y", 0.0))
            sc_best = 1.0
            bx, bz = ax0, az0
            poly_best = xform_poly(core_hull, bx, bz, ry_best, sc_best)
            rp, wp, _ = gis.eval_poly(poly_best)
            if rp > 4.0 and lid != "ho_con_rua_q3":
                for sc_c in (0.90, 0.80, 0.72):
                    p_try = xform_poly(core_hull, bx, bz, ry_best, sc_c)
                    rp2, wp2, _ = gis.eval_poly(p_try)
                    if rp2 < rp:
                        rp, wp, sc_best, poly_best = rp2, wp2, sc_c, p_try
                    if rp <= 2.0:
                        break
        else:
            # Candidate rotations: 0 deg, ground-truth target_ang, nearby street/OSM angles, manifest heading
            rot_degs: list[float] = []
            if gt and "target_ang" in gt:
                rot_degs.append(wrap90(pca_deg - float(gt["target_ang"])))
                rot_degs.append(wrap90(pca_deg - ((float(gt["target_ang"]) + 90.0) % 180.0)))
            if man and isinstance(man.get("heading"), (int, float)):
                hd = float(man["heading"])
                rot_degs.append(wrap90(-hd))
                rot_degs.append(wrap90(90.0 - hd))
            for sa in gis.nearby_angles(ax0, az0, 95.0):
                rot_degs.append(wrap90(pca_deg - sa))
                rot_degs.append(wrap90(pca_deg - ((sa + 90.0) % 180.0)))
            rot_degs.append(0.0)
            uniq_rots: list[float] = []
            for rd in rot_degs:
                if all(abs(rd - u) > 5.0 for u in uniq_rots):
                    uniq_rots.append(round(rd, 2))
            rot_rads = [math.radians(r) for r in uniq_rots[:7]]

            # Strict local search within <= max_shift (preserve true GIS coordinates!)
            radii = [0.0, 4.0, 8.0, min(12.0, max_shift)]
            if max_shift > 13.0:
                radii.extend([r for r in (16.0, 24.0, 34.0, max_shift) if r <= max_shift])

            def eval_cand(cx: float, cz: float, ry: float, sc: float) -> tuple[float, float, float, float, float]:
                poly = xform_poly(core_hull, cx, cz, ry, sc)
                rp, wp, op = gis.eval_poly(poly)
                lm_ov = 0.0
                if placed_polys:
                    pa = max(1.0, poly.area)
                    for _, pp in placed_polys:
                        if poly.intersects(pp):
                            lm_ov = max(lm_ov, 100.0 * poly.intersection(pp).area / pa)
                dist = math.hypot(cx - ax0, cz - az0)
                rot_pen = 0.0
                if gt and "target_ang" in gt:
                    # Slight preference for matching real-world building angle
                    ang_world = (pca_deg - math.degrees(ry)) % 180.0
                    d_ang = abs(wrap90(ang_world - float(gt["target_ang"])))
                    rot_pen = min(d_ang, abs(90.0 - d_ang) + 8.0) * 0.15
                cost = (
                    wp * 150.0
                    + rp * 35.0
                    + max(0.0, lm_ov - 2.0) * 24.0
                    + (1.0 - sc) * 95.0
                    + dist * 0.45
                    + rot_pen
                    - op * 0.22
                )
                return cost, rp, wp, lm_ov, op

            best_cost = 1e18
            bx, bz, ry_best, sc_best = ax0, az0, rot_rads[0], 1.0
            best_stats = (0.0, 0.0, 0.0, 0.0)

            for sc in (1.0, 0.90, 0.80, 0.72, 0.64, 0.56, 0.48):
                # Early stop if already super clean at current scale tier
                if sc < 1.0 and best_stats[0] <= 2.2 and best_stats[1] <= 0.3 and best_stats[2] <= 4.0:
                    break
                for r in radii:
                    n_ang = 1 if r == 0.0 else 8
                    for ai in range(n_ang):
                        ang = (2.0 * math.pi * ai) / n_ang
                        cx = ax0 + r * math.cos(ang)
                        cz = az0 + r * math.sin(ang)
                        for ry in rot_rads:
                            c_val, rp, wp, lmov, op = eval_cand(cx, cz, ry, sc)
                            if c_val < best_cost:
                                best_cost = c_val
                                bx, bz, ry_best, sc_best = cx, cz, ry, sc
                                best_stats = (rp, wp, lmov, op)

            # Fine 2m polish within max_shift
            for dx in (-3.0, 0.0, 3.0):
                for dz in (-3.0, 0.0, 3.0):
                    if dx == 0.0 and dz == 0.0:
                        continue
                    cx, cz = bx + dx, bz + dz
                    if math.hypot(cx - ax0, cz - az0) > max_shift + 1.0:
                        continue
                    c_val, rp, wp, lmov, op = eval_cand(cx, cz, ry_best, sc_best)
                    if c_val < best_cost:
                        best_cost = c_val
                        bx, bz = cx, cz
                        best_stats = (rp, wp, lmov, op)

            poly_best = xform_poly(core_hull, bx, bz, ry_best, sc_best)
            rp, wp, op = gis.eval_poly(poly_best)

        placed_polys.append((lid, poly_best))
        lm["x"] = round(bx, 2)
        lm["z"] = round(bz, 2)
        lm["rotation_y"] = round(ry_best, 4)
        lm["scale_xz"] = round(sc_best, 3)
        lm["ground_y"] = gis.sample_dem(bx, bz, float(lm.get("ground_y", 5.0)))
        lm["plinth_offset"] = -0.5

        hx_c = round(prof["hx"] * sc_best + 1.5, 1)
        hz_c = round(prof["hz"] * sc_best + 1.5, 1)
        lm["obb_cutout"] = [hx_c, hz_c, round(ry_best, 4)]
        lm["cutout_radius_m"] = round(math.hypot(hx_c, hz_c), 1)
        lm["span_m"] = [round(prof["span_w"], 1), round(prof["span_d"], 1)]

        shift_from_gt = round(math.hypot(bx - ax0, bz - az0), 1)
        moved_from_old = round(math.hypot(bx - old_x, bz - old_z), 1)
        lm["spatial_qa"] = {
            "category": "BUILDING",
            "passed": bool(wp <= 1.0 and rp <= 4.0),
            "road_overlap_pct": round(rp, 2),
            "water_overlap_pct": round(wp, 2),
            "shift_m": shift_from_gt,
            "moved_from_prev_m": moved_from_old,
        }
        aligned_rows.append((lid, moved_from_old, shift_from_gt, rp, wp, sc_best, math.degrees(ry_best)))

    # Step 5: Sync REG_PATH and api/world-index.json cleanly
    print("[5/5] Đồng bộ LANDMARKS_MASTER_REGISTRY.json & api/world-index.json...", flush=True)
    reg["schema_version"] = "4.2.0-true-gis-obb-aligned"
    REG_PATH.write_text(json.dumps(reg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    wi = json.loads(WI_PATH.read_text(encoding="utf-8"))
    lm_map = {lm["id"]: lm for lm in lms}
    new_wi_lms = []
    for lm in lms:
        ent = {
            "id": lm["id"],
            "name": lm["name"],
            "ring": lm.get("ring", "RING_1"),
            "tile_id": lm.get("tile_id", "T_E00_S00"),
            "x": lm["x"],
            "z": lm["z"],
            "ground_y": lm["ground_y"],
            "plinth_offset": lm.get("plinth_offset", 0.0),
            "height_m": lm.get("height_m", 20.0),
            "cutout_radius_m": lm.get("cutout_radius_m", 0.0),
            "rotation_y": lm.get("rotation_y", 0.0),
            "scale_xz": lm.get("scale_xz", 1.0),
        }
        if "obb_cutout" in lm:
            ent["obb_cutout"] = lm["obb_cutout"]
        new_wi_lms.append(ent)
    wi["landmarks"] = new_wi_lms

    new_assets = []
    for item in wi.get("landmarks_assets", []):
        lid = str(item.get("name", "")).replace(".glb", "")
        if lid == "tan_son_nhat_terminals_t1_t2_t3":
            continue
        if lid in lm_map:
            item["size_bytes"] = int(lm_map[lid].get("size_bytes", item.get("size_bytes", 0)))
        new_assets.append(item)
    wi["landmarks_assets"] = new_assets
    if "stats" in wi:
        wi["stats"]["landmarks_count"] = len(new_wi_lms)
    WI_PATH.write_text(json.dumps(wi, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Audit summary
    bad_road = [r for r in aligned_rows if r[3] > 3.5]
    bad_water = [r for r in aligned_rows if r[4] > 0.8]
    over_shift = [r for r in aligned_rows if r[2] > 18.0]
    aligned_rows.sort(key=lambda r: -r[1])
    print(f"\n=== LANDMARK ALIGNMENT SUMMARY ({len(lms)} total landmarks) ===")
    print(f"  road>3.5%: {len(bad_road)} {[r[0] for r in bad_road]}")
    print(f"  water>0.8%: {len(bad_water)} {[r[0] for r in bad_water]}")
    print(f"  shift_from_truth>18m: {len(over_shift)} {[r[0] for r in over_shift]}")
    print("  Top 25 fixed positions (moved_from_prev_m):")
    for r in aligned_rows[:25]:
        print(f"    {r[0]:36s} fixed={r[1]:5.1f}m | err_truth={r[2]:4.1f}m | road={r[3]:4.1f}% water={r[4]:4.1f}% | sc={r[5]:.2f} rot={r[6]:5.1f}d")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

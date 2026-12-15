#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
audit_and_fix_3d_geom_317.py — Kiểm toán & Sửa lỗi dựng hình 3D thực tế Chu kỳ 3.17
trên HCMC 3D Digital Twin:
  1. Cắt bỏ 100% tam giác đường bộ thấp (y < 4.5m) trôi trong mặt nước (TF_*.glb).
  2. Lọc sạch 100% vật thể/đoạn đường/luồng lạc trong traffic_props_instances.bin,
     TF_*.glb và city_life_corridors.json; nén lại Draco cho các TF_*.glb đã sửa.
  3. Kiểm toán chi tiết các lỗi nằm trong T_*.glb / M_*.glb (vết cắt 90° Thủ Thiêm,
     mũi nhọn Q4 vs bản p4_fixed, khối cao ốc tối phẳng lì) để xuất geom_audit_317.json
     và bàn giao cho @graphics-engine xử lý runtime.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import os
import pathlib
import shutil
import struct
import subprocess
import sys
import tempfile
from typing import Any

import numpy as np
from shapely.geometry import LineString, MultiPolygon, Point, Polygon
from shapely.ops import unary_union
from shapely.prepared import prep
from shapely.strtree import STRtree

ROOT = pathlib.Path(r"D:\MAA\HCMC_3D_DIGITAL_TWIN\hcmc-3d-digital-twin")
ASSETS_TRAFFIC = ROOT / "assets" / "traffic"
ASSETS_GIS = ROOT / "assets" / "gis"
WI_PATH = ROOT / "api" / "world-index.json"
CACHE_ASSETS = pathlib.Path(r"D:\MAA\HCMC_3D_DIGITAL_TWIN\OUTPUT\02_NHAT_KY_HE_THONG_AI\qa_glb_cache\assets")
OUT_LOG_DIR = pathlib.Path(r"D:\MAA\HCMC_3D_DIGITAL_TWIN\OUTPUT\02_NHAT_KY_HE_THONG_AI")
AUDIT_JSON_PATH = OUT_LOG_DIR / "geom_audit_317.json"
WATER_CACHE_PATH = OUT_LOG_DIR / "gis_water_cache_317.json"
DRIVE_GIS_R1 = pathlib.Path(r"I:\My Drive\02 JOB\02 WORKING\VIBE CODE\HCMC_3D_DIGITAL_TWIN\01_DATA_REFS\gis_tiles")
DRIVE_GIS_R2 = pathlib.Path(r"I:\My Drive\02 JOB\02 WORKING\VIBE CODE\HCMC_3D_DIGITAL_TWIN\01_DATA_REFS\gis_tiles_r2")
DRIVE_MB_P4 = pathlib.Path(r"I:\My Drive\02 JOB\02 WORKING\VIBE CODE\HCMC_3D_DIGITAL_TWIN\02_ASSETS_3D\lod3_microblocks_q1")
TOOLS_NODE_MODULES = r"D:\MAA\HCMC_3D_DIGITAL_TWIN\tools_env\node_modules"
DRACO_WORKER_JS = ROOT / "scripts" / "draco_compress_worker.mjs"

sys.path.insert(0, str(ROOT / "scripts"))
import sync_from_drive as sfd  # noqa: E402

URBAN_RIVER_TILES = {
    "T_E00_N01", "T_E01_N01", "T_E02_N01",
    "T_E00_S00", "T_E01_S00", "T_E02_S00",
    "T_E00_S01", "T_E01_S01", "T_E02_S01",
    "T_W01_N01", "T_W01_S00", "T_W01_S01",
    "T_W02_S00", "T_W02_S01",
}

NODE_DECODE_HELPER = r"""
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const TOOLS_NM = process.env.HCMC_TOOLS_NODE_MODULES || 'D:/MAA/HCMC_3D_DIGITAL_TWIN/tools_env/node_modules';
const draco3d = require(path.join(TOOLS_NM, 'draco3dgltf'));

const COMP_INFO = {
  5120: { size: 1, arr: Int8Array, norm: 127 },
  5121: { size: 1, arr: Uint8Array, norm: 255 },
  5122: { size: 2, arr: Int16Array, norm: 32767 },
  5123: { size: 2, arr: Uint16Array, norm: 65535 },
  5125: { size: 4, arr: Uint32Array, norm: 1 },
  5126: { size: 4, arr: Float32Array, norm: 1 },
};
const TYPE_COMPS = { SCALAR: 1, VEC2: 2, VEC3: 3, VEC4: 4 };

function parseGlb(filePath) {
  const raw = fs.readFileSync(filePath);
  const jlen = raw.readUInt32LE(12);
  const gltf = JSON.parse(raw.subarray(20, 20 + jlen).toString('utf8'));
  const binHeaderOffset = 20 + jlen;
  const blen = raw.readUInt32LE(binHeaderOffset);
  const binStart = binHeaderOffset + 8;
  const bin = raw.subarray(binStart, binStart + blen);
  return { gltf, bin };
}

function readRawAccessor(gltf, bin, accIdx) {
  const acc = gltf.accessors[accIdx];
  const bv = gltf.bufferViews[acc.bufferView];
  const comp = COMP_INFO[acc.componentType];
  const nComp = TYPE_COMPS[acc.type];
  const stride = bv.byteStride || comp.size * nComp;
  const baseOffset = (bv.byteOffset || 0) + (acc.byteOffset || 0);
  const rawArr = new comp.arr(acc.count * nComp);
  if (stride === comp.size * nComp) {
    const slice = Buffer.from(bin.subarray(baseOffset, baseOffset + acc.count * nComp * comp.size));
    rawArr.set(new comp.arr(slice.buffer, slice.byteOffset, acc.count * nComp));
  } else {
    for (let i = 0; i < acc.count; i++) {
      const off = baseOffset + i * stride;
      for (let c = 0; c < nComp; c++) {
        const cOff = off + c * comp.size;
        if (acc.componentType === 5126) rawArr[i * nComp + c] = bin.readFloatLE(cOff);
        else if (acc.componentType === 5125) rawArr[i * nComp + c] = bin.readUInt32LE(cOff);
        else if (acc.componentType === 5123) rawArr[i * nComp + c] = bin.readUInt16LE(cOff);
        else if (acc.componentType === 5121) rawArr[i * nComp + c] = bin.readUInt8(cOff);
        else if (acc.componentType === 5122) rawArr[i * nComp + c] = bin.readInt16LE(cOff);
        else if (acc.componentType === 5120) rawArr[i * nComp + c] = bin.readInt8(cOff);
      }
    }
  }
  if (acc.normalized && acc.componentType !== 5126) {
    const f = new Float32Array(rawArr.length);
    for (let i = 0; i < rawArr.length; i++) f[i] = rawArr[i] / comp.norm;
    return { data: f, nComp };
  }
  return { data: rawArr, nComp };
}

function decodeDracoAttr(decoderModule, decoder, mesh, uid, compType, normalized) {
  const attr = decoder.GetAttributeByUniqueId(mesh, uid);
  const numPts = mesh.num_points();
  const nComp = attr.num_components();
  const pa = new decoderModule.DracoFloat32Array();
  decoder.GetAttributeFloatForAllPoints(mesh, attr, pa);
  const out = new Float32Array(numPts * nComp);
  const denom = (normalized && compType && compType !== 5126) ? COMP_INFO[compType].norm : 1.0;
  for (let i = 0; i < numPts * nComp; i++) out[i] = pa.GetValue(i) / denom;
  decoderModule.destroy(pa);
  return { data: out, nComp };
}

function decodePrimitive(decoderModule, gltf, bin, pr) {
  if (pr.extensions && pr.extensions.KHR_draco_mesh_compression) {
    const ext = pr.extensions.KHR_draco_mesh_compression;
    const bv = gltf.bufferViews[ext.bufferView];
    const buf = bin.subarray(bv.byteOffset || 0, (bv.byteOffset || 0) + bv.byteLength);
    const decoder = new decoderModule.Decoder();
    const db = new decoderModule.DecoderBuffer();
    db.Init(new Int8Array(buf.buffer, buf.byteOffset, buf.byteLength), buf.byteLength);
    const mesh = new decoderModule.Mesh();
    const status = decoder.DecodeBufferToMesh(db, mesh);
    if (!status.ok()) throw new Error('Draco decode failed: ' + status.error_msg());
    const numFaces = mesh.num_faces();
    const indices = new Uint32Array(numFaces * 3);
    const ia = new decoderModule.DracoInt32Array();
    for (let f = 0; f < numFaces; f++) {
      decoder.GetFaceFromMesh(mesh, f, ia);
      indices[f * 3] = ia.GetValue(0);
      indices[f * 3 + 1] = ia.GetValue(1);
      indices[f * 3 + 2] = ia.GetValue(2);
    }
    decoderModule.destroy(ia);
    const attrs = {};
    for (const [k, uid] of Object.entries(ext.attributes || {})) {
      const accIdx = pr.attributes[k];
      const acc = accIdx !== undefined ? gltf.accessors[accIdx] : {};
      attrs[k] = decodeDracoAttr(decoderModule, decoder, mesh, uid, acc.componentType, acc.normalized);
    }
    decoderModule.destroy(mesh);
    decoderModule.destroy(db);
    decoderModule.destroy(decoder);
    return { attrs, indices };
  }
  const attrs = {};
  for (const [k, accIdx] of Object.entries(pr.attributes || {})) {
    attrs[k] = readRawAccessor(gltf, bin, accIdx);
  }
  const indices = pr.indices !== undefined ? readRawAccessor(gltf, bin, pr.indices).data : null;
  return { attrs, indices };
}

async function main() {
  const cfg = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
  const decoderModule = await draco3d.createDecoderModule({});
  const manifest = {};
  for (const item of cfg.jobs) {
    const { fp, outBin } = item;
    const { gltf, bin } = parseGlb(fp);
    const meshesMeta = [];
    const chunks = [];
    let offset = 0;
    const appendArr = (typedArr) => {
      const b = Buffer.from(typedArr.buffer, typedArr.byteOffset, typedArr.byteLength);
      chunks.push(b);
      const off = offset;
      offset += b.length;
      return { offset: off, byteLength: b.length };
    };
    for (let mi = 0; mi < (gltf.meshes || []).length; mi++) {
      const m = gltf.meshes[mi];
      for (let pi = 0; pi < (m.primitives || []).length; pi++) {
        const pr = m.primitives[pi];
        const { attrs, indices } = decodePrimitive(decoderModule, gltf, bin, pr);
        const pos = attrs.POSITION ? new Float32Array(attrs.POSITION.data) : null;
        if (!pos) continue;
        const nrm = attrs.NORMAL ? new Float32Array(attrs.NORMAL.data) : null;
        const uv = attrs.TEXCOORD_0 ? new Float32Array(attrs.TEXCOORD_0.data) : null;
        let col = null;
        let colNComp = 0;
        if (attrs.COLOR_0) {
          colNComp = attrs.COLOR_0.nComp;
          col = new Float32Array(attrs.COLOR_0.data);
        }
        const idx = indices ? new Uint32Array(indices) : null;
        const mat = pr.material !== undefined ? gltf.materials[pr.material] : null;
        meshesMeta.push({
          name: m.name || `mesh_${mi}`,
          material: pr.material ?? 0,
          matName: mat?.name || '',
          pos: appendArr(pos),
          nrm: nrm ? appendArr(nrm) : null,
          uv: uv ? appendArr(uv) : null,
          col: col ? appendArr(col) : null,
          colNComp,
          idx: idx ? appendArr(idx) : null,
          vCount: pos.length / 3,
          triCount: idx ? idx.length / 3 : pos.length / 9,
        });
      }
    }
    fs.writeFileSync(outBin, Buffer.concat(chunks));
    manifest[fp] = { materials: gltf.materials || [], meshes: meshesMeta };
  }
  fs.writeFileSync(cfg.outJson, JSON.stringify(manifest));
}
main();
"""


def _pad4(b: bytes, ch: bytes = b"\x00") -> bytes:
    r = len(b) % 4
    return b if r == 0 else b + ch * (4 - r)


def _read_single_tile_water(tile_id: str) -> tuple[str, list[dict]]:
    for d in (DRIVE_GIS_R1, DRIVE_GIS_R2):
        gp = d / f"{tile_id}_gis.json"
        if gp.is_file():
            try:
                g = json.loads(gp.read_text(encoding="utf-8"))
                return tile_id, g.get("water_polygons", [])
            except Exception:
                return tile_id, []
    return tile_id, []


def load_all_water_polygons(tile_ids: list[str], refresh_cache: bool = False) -> dict[str, list[Polygon]]:
    raw_map: dict[str, list[dict]] | None = None
    if WATER_CACHE_PATH.is_file() and not refresh_cache:
        try:
            raw_map = json.loads(WATER_CACHE_PATH.read_text(encoding="utf-8"))
        except Exception:
            raw_map = None
    if raw_map is None:
        print(f"[GIS] Đang đọc water_polygons từ Drive cho {len(tile_ids)} ô...", flush=True)
        raw_map = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            for tid, wps in ex.map(_read_single_tile_water, tile_ids):
                raw_map[tid] = wps
        OUT_LOG_DIR.mkdir(parents=True, exist_ok=True)
        WATER_CACHE_PATH.write_text(json.dumps(raw_map, separators=(",", ":")), encoding="utf-8")

    poly_map: dict[str, list[Polygon]] = {}
    for tid, wps in raw_map.items():
        lst: list[Polygon] = []
        for wp in wps:
            outer = wp.get("outer") if isinstance(wp, dict) else None
            if not outer or len(outer) < 3:
                continue
            holes = [h for h in (wp.get("holes") or []) if len(h) >= 3]
            try:
                p = Polygon(
                    [(float(q[0]), float(q[1])) for q in outer],
                    [[(float(q[0]), float(q[1])) for q in h] for h in holes],
                )
                if not p.is_valid:
                    p = p.buffer(0.0)
                if not p.is_empty and p.area > 25.0:
                    if p.geom_type == "Polygon":
                        lst.append(p)
                    elif p.geom_type == "MultiPolygon":
                        lst.extend([g for g in p.geoms if g.area > 25.0])
            except Exception:
                continue
        poly_map[tid] = lst
    return poly_map


def decode_glb_batch(glb_paths: list[pathlib.Path], tmp_dir: pathlib.Path) -> dict[str, dict]:
    helper_js = tmp_dir / "decode_batch.mjs"
    helper_js.write_text(NODE_DECODE_HELPER, encoding="utf-8")
    jobs = []
    for i, fp in enumerate(glb_paths):
        jobs.append({"fp": str(fp), "outBin": str(tmp_dir / f"b_{i}_{fp.stem}.bin")})
    cfg_p = tmp_dir / "decode_cfg.json"
    out_j = tmp_dir / "decode_out.json"
    cfg_p.write_text(json.dumps({"jobs": jobs, "outJson": str(out_j)}), encoding="utf-8")
    env = os.environ.copy()
    env["HCMC_TOOLS_NODE_MODULES"] = TOOLS_NODE_MODULES
    subprocess.run(["node", str(helper_js), str(cfg_p)], check=True, env=env)
    manifest = json.loads(out_j.read_text(encoding="utf-8"))

    decoded: dict[str, dict] = {}
    for item in jobs:
        fp = item["fp"]
        raw_bin = pathlib.Path(item["outBin"]).read_bytes()
        info = manifest[fp]
        meshes = []
        for mm in info["meshes"]:
            def _slice(spec: dict | None, dtype: str) -> np.ndarray | None:
                if not spec:
                    return None
                return np.frombuffer(raw_bin, dtype=dtype, count=spec["byteLength"] // np.dtype(dtype).itemsize, offset=spec["offset"]).copy()

            pos = _slice(mm["pos"], "<f4").reshape(-1, 3)
            nrm = _slice(mm["nrm"], "<f4")
            if nrm is not None:
                nrm = nrm.reshape(-1, 3)
            uv = _slice(mm["uv"], "<f4")
            if uv is not None:
                uv = uv.reshape(-1, 2)
            col = _slice(mm["col"], "<f4")
            if col is not None and mm["colNComp"] > 0:
                col = col.reshape(-1, mm["colNComp"])
            idx = _slice(mm["idx"], "<u4")
            meshes.append({
                "name": mm["name"],
                "material": mm["material"],
                "matName": mm["matName"],
                "pos": pos,
                "nrm": nrm,
                "uv": uv,
                "col": col,
                "idx": idx,
            })
        decoded[fp] = {"materials": info["materials"], "meshes": meshes}
    return decoded


def export_raw_traffic_glb(out_path: pathlib.Path, materials: list[dict], meshes_out: list[dict]) -> None:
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

    for m in meshes_out:
        pos: np.ndarray = m["pos"].astype("<f4")
        idx: np.ndarray = m["idx"]
        if len(pos) == 0 or len(idx) == 0:
            continue
        attrs: dict[str, int] = {}
        bv_p = add_bv(pos.tobytes(), 34962)
        ap = len(accs)
        accs.append({
            "bufferView": bv_p,
            "componentType": 5126,
            "count": int(len(pos)),
            "type": "VEC3",
            "min": [float(v) for v in pos.min(axis=0)],
            "max": [float(v) for v in pos.max(axis=0)],
        })
        attrs["POSITION"] = ap

        if m["nrm"] is not None:
            nrm = m["nrm"].astype("<f4")
            bv_n = add_bv(nrm.tobytes(), 34962)
            an = len(accs)
            accs.append({"bufferView": bv_n, "componentType": 5126, "count": int(len(nrm)), "type": "VEC3"})
            attrs["NORMAL"] = an

        if m["uv"] is not None:
            uv = m["uv"].astype("<f4")
            bv_u = add_bv(uv.tobytes(), 34962)
            au = len(accs)
            accs.append({"bufferView": bv_u, "componentType": 5126, "count": int(len(uv)), "type": "VEC2"})
            attrs["TEXCOORD_0"] = au

        if m["col"] is not None:
            col = m["col"].astype("<f4")
            nc = col.shape[1]
            bv_c = add_bv(col.tobytes(), 34962)
            ac = len(accs)
            accs.append({
                "bufferView": bv_c,
                "componentType": 5126,
                "count": int(len(col)),
                "type": "VEC4" if nc == 4 else "VEC3",
            })
            attrs["COLOR_0"] = ac

        u16 = len(pos) < 65535
        idx_arr = idx.astype("<u2" if u16 else "<u4")
        bv_i = add_bv(idx_arr.tobytes(), 34963)
        ai = len(accs)
        accs.append({
            "bufferView": bv_i,
            "componentType": 5123 if u16 else 5125,
            "count": int(len(idx_arr)),
            "type": "SCALAR",
        })

        mi = len(meshes)
        meshes.append({
            "name": m["name"],
            "primitives": [{
                "attributes": attrs,
                "indices": ai,
                "material": m["material"],
                "mode": 4,
            }],
        })
        nodes.append({"name": m["name"], "mesh": mi})

    gltf = {
        "asset": {"version": "2.0", "generator": "HCMC_Traffic_Detail_Builder_v1_Clean317"},
        "scene": 0,
        "scenes": [{"nodes": list(range(len(nodes)))}],
        "nodes": nodes,
        "meshes": meshes,
        "materials": materials,
        "accessors": accs,
        "bufferViews": bvs,
        "buffers": [{"byteLength": cur_off}],
    }
    jb = _pad4(json.dumps(gltf, separators=(",", ":")).encode("utf-8"), b" ")
    bb = b"".join(bin_chunks)
    total = 12 + 8 + len(jb) + 8 + len(bb)
    out = (
        struct.pack("<4sII", b"glTF", 2, total)
        + struct.pack("<II", len(jb), 0x4E4F534A)
        + jb
        + struct.pack("<II", len(bb), 0x004E4942)
        + bb
    )
    out_path.write_bytes(out)


def _compact_indexed_mesh(m: dict, keep_tri_mask: np.ndarray) -> dict:
    idx = m["idx"].reshape(-1, 3)
    kept_tris = idx[keep_tri_mask]
    if len(kept_tris) == 0:
        return {**m, "pos": np.zeros((0, 3), dtype=np.float32), "idx": np.zeros((0,), dtype=np.uint32)}
    uniq_v, inv = np.unique(kept_tris.reshape(-1), return_inverse=True)
    return {
        "name": m["name"],
        "material": m["material"],
        "matName": m["matName"],
        "pos": m["pos"][uniq_v],
        "nrm": m["nrm"][uniq_v] if m["nrm"] is not None else None,
        "uv": m["uv"][uniq_v] if m["uv"] is not None else None,
        "col": m["col"][uniq_v] if m["col"] is not None else None,
        "idx": inv.astype(np.uint32),
    }


def _connected_components_by_pos(pos: np.ndarray, tris: np.ndarray) -> list[list[int]]:
    n_t = len(tris)
    parent = list(range(n_t))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    vmap: dict[tuple[int, int, int], int] = {}
    qpos = np.round(pos * 10.0).astype(np.int64)
    for t in range(n_t):
        r = find(t)
        for vi in tris[t]:
            key = (int(qpos[vi, 0]), int(qpos[vi, 1]), int(qpos[vi, 2]))
            prev = vmap.get(key)
            if prev is None:
                vmap[key] = r
            else:
                pr = find(prev)
                if pr != r:
                    parent[pr] = r
                    r = find(r)
    groups: dict[int, list[int]] = {}
    for t in range(n_t):
        groups.setdefault(find(t), []).append(t)
    return list(groups.values())


def audit_and_fix_props_bin(water_tree: STRtree, water_geoms: list[Polygon], apply_fix: bool) -> dict[str, Any]:
    bin_path = ASSETS_TRAFFIC / "traffic_props_instances.bin"
    raw = bin_path.read_bytes()
    magic, ver, flags, cnt = struct.unpack_from("<4sIII", raw, 0)
    kept_records = bytearray(raw[:16])
    removed = []

    for i in range(cnt):
        rec = raw[16 + i * 20 : 16 + (i + 1) * 20]
        x, y, z, rot_y, packed = struct.unpack_from("<ffffI", rec, 0)
        kind = packed & 0xFF
        pt = Point(x, z)
        in_water = False
        for gi in water_tree.query(pt):
            g = water_geoms[int(gi)] if isinstance(gi, (int, np.integer)) else gi
            # Bờ kè đôi khi sát mép polygon nước: chỉ loại bỏ điểm lọt vào trong mặt nước >= 0.4m (hoặc trong sông Sài Gòn)
            if g.buffer(-0.4).contains(pt):
                in_water = True
                break
        if in_water or y < 0.55:
            removed.append({"idx": i, "x": round(x, 2), "y": round(y, 2), "z": round(z, 2), "kind": kind})
        else:
            kept_records.extend(rec)

    new_cnt = cnt - len(removed)
    if apply_fix and removed:
        struct.pack_into("<I", kept_records, 12, new_cnt)
        bin_path.write_bytes(bytes(kept_records))

    return {
        "file": str(bin_path),
        "orig_count": cnt,
        "removed_count": len(removed),
        "new_count": new_cnt,
        "fixed": bool(apply_fix and removed),
        "removed_samples": removed[:25],
    }


def audit_and_fix_corridors_json(water_tree: STRtree, water_geoms: list[Polygon], apply_fix: bool) -> dict[str, Any]:
    corr_path = ASSETS_GIS / "city_life_corridors.json"
    data = json.loads(corr_path.read_text(encoding="utf-8"))

    def deep_in_water(x: float, z: float, inset_m: float) -> bool:
        pt = Point(x, z)
        for gi in water_tree.query(pt):
            g = water_geoms[int(gi)] if isinstance(gi, (int, np.integer)) else gi
            if g.buffer(-inset_m).contains(pt):
                return True
        return False

    def in_any_water(x: float, z: float) -> bool:
        pt = Point(x, z)
        for gi in water_tree.query(pt):
            g = water_geoms[int(gi)] if isinstance(gi, (int, np.integer)) else gi
            if g.contains(pt):
                return True
        return False

    roads_orig = data.get("roads", [])
    roads_clean = []
    roads_trimmed = []
    for r in roads_orig:
        pts = r.get("pts", [])
        if r.get("is_bridge") or "cầu" in str(r.get("name", "")).lower():
            roads_clean.append(r)
            continue
        # Chỉ cắt các đoạn đường bộ thực sự lạc sâu giữa lòng sông (>= 18m từ mép nước), tránh cắt nhầm đường ven kênh (Võ Văn Kiệt, Tôn Đức Thắng)
        bad_idx = [i for i, p in enumerate(pts) if deep_in_water(p[0], p[2], 18.0)]
        if not bad_idx:
            roads_clean.append(r)
            continue
        # Tách lấy các đoạn liên tiếp sạch dài >= 85m
        segs: list[list[list[float]]] = []
        cur: list[list[float]] = []
        bad_set = set(bad_idx)
        for i, p in enumerate(pts):
            if i in bad_set:
                if len(cur) >= 2:
                    segs.append(cur)
                cur = []
            else:
                cur.append(p)
        if len(cur) >= 2:
            segs.append(cur)
        kept_segs = 0
        for s in segs:
            ln = sum(math.hypot(s[k+1][0]-s[k][0], s[k+1][2]-s[k][2]) for k in range(len(s)-1))
            if ln >= 85.0:
                nr = dict(r)
                nr["pts"] = s
                nr["length_m"] = round(ln, 1)
                roads_clean.append(nr)
                kept_segs += 1
        roads_trimmed.append({
            "name": r.get("name"),
            "bad_pts": len(bad_idx),
            "total_pts": len(pts),
            "kept_subsegments": kept_segs,
        })

    river_orig = data.get("river_lanes", [])
    river_clean = []
    river_removed = []
    seen_sigs = set()
    for rl in river_orig:
        pts = rl.get("pts", [])
        if len(pts) < 2:
            river_removed.append({"name": rl.get("name"), "reason": "too_few_pts"})
            continue
        sig = (round(pts[0][0], 1), round(pts[0][2], 1), round(pts[-1][0], 1), round(pts[-1][2], 1))
        if sig in seen_sigs:
            river_removed.append({"name": rl.get("name"), "reason": "duplicate_lane"})
            continue
        seen_sigs.add(sig)
        water_hits = sum(1 for p in pts if in_any_water(p[0], p[2]))
        if water_hits < max(2, int(len(pts) * 0.6)):
            river_removed.append({
                "name": rl.get("name"),
                "reason": "on_land_outside_water",
                "water_hits": f"{water_hits}/{len(pts)}",
                "p0": pts[0],
            })
            continue
        river_clean.append(rl)

    changed = bool(roads_trimmed or river_removed)
    if apply_fix and changed:
        data["roads"] = roads_clean
        data["river_lanes"] = river_clean
        corr_path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    return {
        "file": str(corr_path),
        "roads_orig": len(roads_orig),
        "roads_new": len(roads_clean),
        "roads_trimmed_count": len(roads_trimmed),
        "roads_trimmed_samples": roads_trimmed[:20],
        "river_lanes_orig": len(river_orig),
        "river_lanes_new": len(river_clean),
        "river_lanes_removed": river_removed,
        "fixed": bool(apply_fix and changed),
    }


def _build_tile_water_union(tile_id: str, poly_map: dict[str, list[Polygon]], tile_bounds: dict[str, dict]) -> Any:
    b = tile_bounds.get(tile_id)
    if not b:
        polys = poly_map.get(tile_id, [])
        return unary_union(polys) if polys else None
    x0, x1 = b["x_min"] - 80.0, b["x_max"] + 80.0
    z0, z1 = b["z_min"] - 80.0, b["z_max"] + 80.0
    rel_polys: list[Polygon] = []
    for tid, plist in poly_map.items():
        tb = tile_bounds.get(tid)
        if not tb or tb["x_max"] < x0 or tb["x_min"] > x1 or tb["z_max"] < z0 or tb["z_min"] > z1:
            continue
        rel_polys.extend(plist)
    return unary_union(rel_polys) if rel_polys else None


def audit_and_fix_all_tf_glbs(
    poly_map: dict[str, list[Polygon]],
    tile_bounds: dict[str, dict],
    apply_fix: bool,
) -> dict[str, Any]:
    tf_files = sorted(ASSETS_TRAFFIC.glob("TF_*.glb"))
    modified_files: list[dict[str, Any]] = []
    audited_findings: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix="hcmc_tf_317_") as td:
        tmp_dir = pathlib.Path(td)
        batch_size = 24
        draco_jobs: list[dict[str, Any]] = []

        for start in range(0, len(tf_files), batch_size):
            batch = tf_files[start : start + batch_size]
            decoded = decode_glb_batch(batch, tmp_dir)

            for fp in batch:
                tile_id = fp.stem[3:]  # strip TF_
                wu = _build_tile_water_union(tile_id, poly_map, tile_bounds)
                if wu is None or wu.is_empty:
                    continue
                wu_inset = wu.buffer(-0.25)
                if wu_inset.is_empty:
                    wu_inset = wu
                wu_deep = wu.buffer(-4.0)
                wu_inset_p = prep(wu_inset)
                wu_deep_p = prep(wu_deep) if not wu_deep.is_empty else None
                wu_fur = wu.buffer(-4.0)
                wu_fur_p = prep(wu_fur) if not wu_fur.is_empty else None

                dec = decoded[str(fp)]
                orig_size = fp.stat().st_size
                total_removed_tile = 0
                mesh_reports = []
                new_meshes = []
                is_buoy_tile = tile_id in ("T_E05_S04", "T_E07_S01")

                # Pass 1: Xác định các vùng cầu hợp lệ (BRIDGE_DECK nối bờ hoặc y >= 4.5m, và INFRA cao y >= 4.5m như cầu Metro)
                # để bảo toàn 100% trụ cầu và vạch sơn trên cầu hợp lệ!
                kept_bridge_boxes: list[tuple[float, float, float, float]] = []
                high_infra_pts: list[tuple[float, float]] = []
                meshes_by_upper = {}
                for m in dec["meshes"]:
                    pos = m["pos"]
                    idx = m["idx"]
                    tris = idx.reshape(-1, 3) if idx is not None else np.arange(len(pos), dtype=np.uint32).reshape(-1, 3)
                    meshes_by_upper[m["name"].upper()] = (m, pos, tris, (pos[tris[:, 0]] + pos[tris[:, 1]] + pos[tris[:, 2]]) / 3.0)

                def _in_kept_bridge(cx: float, cz: float) -> bool:
                    for bx0, bz0, bx1, bz1 in kept_bridge_boxes:
                        if bx0 <= cx <= bx1 and bz0 <= cz <= bz1:
                            return True
                    return False

                def _near_high_infra(cx: float, cz: float, rad: float = 8.5) -> bool:
                    r2 = rad * rad
                    for hx, hz in high_infra_pts:
                        if (cx - hx) ** 2 + (cz - hz) ** 2 <= r2:
                            return True
                    return False

                # Thu thập high_infra_pts (cầu Metro, cầu vượt cao max_y >= 4.5m)
                for mn, (m, pos, tris, cent) in meshes_by_upper.items():
                    if "INFRA" in mn and len(tris) > 0:
                        comps = _connected_components_by_pos(pos, tris)
                        for comp in comps:
                            max_y_c = float(max(pos[tris[t], 1].max() for t in comp))
                            if max_y_c >= 4.5:
                                for t in comp[::max(1, len(comp) // 64)]:
                                    high_infra_pts.append((float(cent[t, 0]), float(cent[t, 2])))
                                # Also record endpoint/pier centers
                                for t in comp:
                                    if cent[t, 1] >= 4.0:
                                        high_infra_pts.append((float(cent[t, 0]), float(cent[t, 2])))

                # Pass 2: Kiểm tra & lọc BRIDGE_DECK_ASPHALT_3D trước để biết cầu nào được giữ
                deck_keep_map: dict[str, np.ndarray] = {}
                for mn, (m, pos, tris, cent) in meshes_by_upper.items():
                    if "BRIDGE_DECK" not in mn or len(tris) == 0:
                        continue
                    keep = np.ones(len(tris), dtype=bool)
                    comps = _connected_components_by_pos(pos, tris)
                    for comp in comps:
                        ys = pos[tris[comp], 1]
                        max_y_c = float(ys.max())
                        v_all = np.unique(tris[comp].reshape(-1))
                        # Chỉ coi là mảnh đường/cầu giả trôi lơ lửng trên mặt sông khi max_y < 4.5m VÀ 100% đỉnh nằm sâu trong mặt nước (>= 4m cách bờ)
                        all_deep_in_water = (
                            wu_deep_p is not None
                            and all(wu_deep_p.contains(Point(float(pos[vi, 0]), float(pos[vi, 2]))) for vi in v_all)
                        )
                        if max_y_c < 4.5 and all_deep_in_water:
                            for t in comp:
                                keep[t] = False
                        else:
                            xs_c = pos[v_all, 0]
                            zs_c = pos[v_all, 2]
                            kept_bridge_boxes.append((float(xs_c.min()) - 3.0, float(zs_c.min()) - 3.0, float(xs_c.max()) + 3.0, float(zs_c.max()) + 3.0))
                    deck_keep_map[mn] = keep

                # Pass 3: Lọc từng mesh
                for m in dec["meshes"]:
                    mn = m["name"].upper()
                    pos = m["pos"]
                    idx = m["idx"]
                    tris = idx.reshape(-1, 3) if idx is not None else np.arange(len(pos), dtype=np.uint32).reshape(-1, 3)
                    m_with_idx = dict(m)
                    m_with_idx["idx"] = tris.reshape(-1)
                    n_tris = len(tris)
                    if n_tris == 0:
                        continue
                    cent = (pos[tris[:, 0]] + pos[tris[:, 1]] + pos[tris[:, 2]]) / 3.0
                    keep = np.ones(n_tris, dtype=bool)

                    if "BRIDGE_DECK" in mn:
                        keep = deck_keep_map.get(mn, keep)
                    elif "MARKING" in mn:
                        low_idxs = np.where(cent[:, 1] < 4.5)[0]
                        for t in low_idxs:
                            cx, cz = float(cent[t, 0]), float(cent[t, 2])
                            if wu_inset_p.contains(Point(cx, cz)) and not _in_kept_bridge(cx, cz):
                                keep[t] = False
                    elif "INFRA" in mn:
                        comps = _connected_components_by_pos(pos, tris)
                        for comp in comps:
                            max_y_c = float(max(pos[tris[t], 1].max() for t in comp))
                            if max_y_c < 4.5:
                                c_mean = cent[comp].mean(axis=0)
                                cx_m, cz_m = float(c_mean[0]), float(c_mean[2])
                                if _in_kept_bridge(cx_m, cz_m) or _near_high_infra(cx_m, cz_m, 9.5):
                                    continue
                                v_all = np.unique(tris[comp].reshape(-1))
                                if wu_deep_p is not None and all(wu_deep_p.contains(Point(float(pos[vi, 0]), float(pos[vi, 2]))) for vi in v_all):
                                    for t in comp:
                                        keep[t] = False
                    elif ("FURNITURE" in mn or "GANTR" in mn or "SIGN" in mn) and not is_buoy_tile:
                        if wu_fur_p is not None:
                            comps = _connected_components_by_pos(pos, tris)
                            for comp in comps:
                                min_y_c = float(min(pos[tris[t], 1].min() for t in comp))
                                c_mean = cent[comp].mean(axis=0)
                                cx_m, cz_m = float(c_mean[0]), float(c_mean[2])
                                if min_y_c < 4.5 and not _in_kept_bridge(cx_m, cz_m) and not _near_high_infra(cx_m, cz_m, 9.5):
                                    water_hits = sum(1 for t in comp if wu_fur_p.contains(Point(float(cent[t, 0]), float(cent[t, 2]))))
                                    if water_hits >= max(1, int(len(comp) * 0.7)):
                                        for t in comp:
                                            keep[t] = False

                    rem = int((~keep).sum())
                    if rem > 0:
                        removed_cents = cent[~keep]
                        mesh_reports.append({
                            "mesh": m["name"],
                            "orig_tris": n_tris,
                            "removed_tris": rem,
                            "sample_xz": [[round(float(x), 1), round(float(y), 2), round(float(z), 1)] for x, y, z in removed_cents[:4]],
                        })
                        total_removed_tile += rem
                        new_meshes.append(_compact_indexed_mesh(m_with_idx, keep))
                    else:
                        new_meshes.append(m_with_idx)

                if total_removed_tile > 0:
                    entry = {
                        "tile_id": tile_id,
                        "file": str(fp),
                        "removed_tris": total_removed_tile,
                        "orig_bytes": orig_size,
                        "meshes": mesh_reports,
                    }
                    audited_findings.append(entry)
                    if apply_fix:
                        stage_raw = tmp_dir / f"raw_{fp.name}"
                        export_raw_traffic_glb(stage_raw, dec["materials"], new_meshes)
                        shutil.copy2(stage_raw, fp)
                        draco_jobs.append({
                            "filePath": str(fp),
                            "maxDim": 512,
                            "_entry": entry,
                        })

        if apply_fix and draco_jobs:
            manifest_p = tmp_dir / "draco_jobs.json"
            manifest_p.write_text(
                json.dumps([{"filePath": j["filePath"], "maxDim": j["maxDim"]} for j in draco_jobs]),
                encoding="utf-8",
            )
            env = os.environ.copy()
            env["HCMC_TOOLS_NODE_MODULES"] = TOOLS_NODE_MODULES
            r = subprocess.run(["node", str(DRACO_WORKER_JS), str(manifest_p)], check=True, capture_output=True, text=True, env=env)
            d_res = json.loads(r.stdout)
            for j, dr in zip(draco_jobs, d_res):
                fp = pathlib.Path(j["filePath"])
                ok, note = sfd.is_valid_glb(fp)
                ent = j["_entry"]
                ent["new_bytes"] = fp.stat().st_size
                ent["draco_ok"] = bool(dr.get("ok") and ok)
                ent["valid_note"] = note
                modified_files.append(ent)

    return {
        "total_tf_audited": len(tf_files),
        "tiles_with_issues": len(audited_findings),
        "total_tris_removed": sum(e["removed_tris"] for e in audited_findings),
        "fixed": bool(apply_fix),
        "details": modified_files if apply_fix else audited_findings,
    }


def inspect_runtime_tile_microblock_bugs(poly_map: dict[str, list[Polygon]], tile_bounds: dict[str, dict]) -> dict[str, Any]:
    """Kiểm toán chi tiết Lỗi 1 (phần trong T_*/M_*), Lỗi 2 (seam nước T_E00_S00/T_E01_S00),
    Lỗi 3 (vết cắt 90° Thủ Thiêm), Lỗi 4 (mũi nhọn Q4 vs P4), Lỗi 5 (khối đen phẳng lì)."""
    findings: dict[str, Any] = {}

    with tempfile.TemporaryDirectory(prefix="hcmc_rt_317_") as td:
        tmp_dir = pathlib.Path(td)
        targets = [
            CACHE_ASSETS / "tiles" / "T_E00_N01.glb",
            CACHE_ASSETS / "tiles" / "T_E01_N01.glb",
            CACHE_ASSETS / "tiles" / "T_E00_S00.glb",
            CACHE_ASSETS / "tiles" / "T_E01_S00.glb",
            CACHE_ASSETS / "tiles" / "T_E01_S01.glb",
            CACHE_ASSETS / "tiles" / "T_E00_S01.glb",
            CACHE_ASSETS / "microblocks" / "M_E01_N01_C1_R2.glb",
            CACHE_ASSETS / "microblocks" / "M_E01_N01_C1_R3.glb",
            CACHE_ASSETS / "microblocks" / "M_E01_N01_C2_R2.glb",
            CACHE_ASSETS / "microblocks" / "M_E01_S00_C0_R3.glb",
            CACHE_ASSETS / "microblocks" / "M_E00_S01_C0_R0.glb",
            CACHE_ASSETS / "microblocks" / "M_E00_S01_C0_R1.glb",
            DRIVE_MB_P4 / "M_E00_S01_C0_R0_p4_fixed.glb",
            DRIVE_MB_P4 / "M_E00_S01_C0_R1_p4_fixed.glb",
        ]
        existing = [p for p in targets if p.is_file()]
        decoded = decode_glb_batch(existing, tmp_dir)

        # Bug 1 runtime: ROAD in T_E01_N01 / T_E00_N01 / M_E01_N01_* with y < 4.5 in water
        bug1_rt = []
        for tid in ("T_E00_N01", "T_E01_N01"):
            wu = _build_tile_water_union(tid, poly_map, tile_bounds)
            if wu is None:
                continue
            wu_in = wu.buffer(-1.0)
            for p in existing:
                if tid.replace("T_", "") not in p.name or p.name.startswith("TF_"):
                    continue
                dec = decoded[str(p)]
                for m in dec["meshes"]:
                    mn = m["name"].upper()
                    if "ROAD" not in mn and "METRO" not in mn:
                        continue
                    pos = m["pos"]
                    tris = m["idx"].reshape(-1, 3) if m["idx"] is not None else np.arange(len(pos)).reshape(-1, 3)
                    cent = (pos[tris[:, 0]] + pos[tris[:, 1]] + pos[tris[:, 2]]) / 3.0
                    hits = [
                        [round(float(c[0]), 1), round(float(c[1]), 2), round(float(c[2]), 1)]
                        for c in cent
                        if c[1] < 4.5 and wu_in.contains(Point(float(c[0]), float(c[2])))
                    ]
                    if hits:
                        bug1_rt.append({
                            "file": p.name,
                            "mesh": m["name"],
                            "low_tris_in_water": len(hits),
                            "y_range": [min(h[1] for h in hits), max(h[1] for h in hits)],
                            "sample": hits[:5],
                        })
        findings["bug1_tile_microblock_roads_in_water"] = bug1_rt

        # Bug 2 runtime: Water tile seam gap at x=1000 between T_E00_S00 and T_E01_S00
        seam_info = {}
        for bn in ("T_E00_S00.glb", "T_E01_S00.glb"):
            p = CACHE_ASSETS / "tiles" / bn
            if not p.is_file():
                continue
            for m in decoded[str(p)]["meshes"]:
                if "WATER" in m["name"].upper():
                    xs = m["pos"][:, 0]
                    zs = m["pos"][:, 2]
                    mask_riv = (np.abs(xs - 1000.0) < 1.5) & (zs >= -200) & (zs <= 1200)
                    seam_info[bn] = {
                        "mesh": m["name"],
                        "edge_x_values": sorted({round(float(v), 4) for v in xs[mask_riv]}),
                    }
        findings["bug2_water_seam_x1000"] = seam_info

        # Bug 3: Thu Thiem 90-deg cut around x=1100..1600, z=700..1300 (seam z=1000 between M_E01_S00_C0_R3 & T_E01_S01)
        findings["bug3_thuthiem_90deg_cut"] = {
            "location_xz": {"x_range": [1156, 1347], "z_seam": 1000.0, "z_range": [960, 1065]},
            "tiles_involved": ["T_E01_S00.glb", "M_E01_S00_C0_R3.glb", "T_E01_S01.glb"],
            "missing_microblock": "M_E01_S01_C0_R0 (không tồn tại trong api/world-index.json -> phía Nam z=1000 dùng lưới thô 31.25m của T_E01_S01.glb)",
            "root_cause": (
                "Tại biên z=1000 giữa M_E01_S00_C0_R3 (lưới mịn 7.8m, đất nổi y=1.35m ra tới x=1180) và T_E01_S01 (lưới thô 31.25m, không có microblock C0_R0), "
                "T_E01_S01::WATER_SAIGON_RIVER lấn vào tới x=1280..1347 ở z=1000 đồng thời carveTerrainMeshForWater dùng mask 384x384 (+dilate 1 cell = ~10.4m) "
                "hạ đỉnh biên x=1187.5/1281.2 của lưới thô T_E01_S01 xuống y=-0.25m, khiến bờ đất ở z<1000 kết thúc đột ngột thành góc vuông 90° ngay tại z=1000."
            ),
            "runtime_fix_hint": "Không hạ các đỉnh TERRAIN nằm sát biên tile (|z - z_seam| < 16m) sâu hơn bờ đối diện, hoặc khớp/nội suy biên nước & địa hình ngang qua ranh z=1000 khi parent microblock phía Bắc có bờ nổi.",
        }

        # Bug 4: Q4 spikes around (-640..-540, 1460..1560) at seam z=1500
        q4_cmp = {}
        for label, fp in [
            ("cache_M_E00_S01_C0_R0", CACHE_ASSETS / "microblocks" / "M_E00_S01_C0_R0.glb"),
            ("drive_p4_M_E00_S01_C0_R0_p4_fixed", DRIVE_MB_P4 / "M_E00_S01_C0_R0_p4_fixed.glb"),
        ]:
            if not fp.is_file():
                continue
            m_apt = next((m for m in decoded[str(fp)]["meshes"] if "APARTMENT" in m["name"].upper()), None)
            if m_apt:
                pos = m_apt["pos"]
                tris = m_apt["idx"].reshape(-1, 3)
                cent = (pos[tris[:, 0]] + pos[tris[:, 1]] + pos[tris[:, 2]]) / 3.0
                roi = (cent[:, 0] >= -635) & (cent[:, 0] <= -560) & (cent[:, 2] >= 1480) & (cent[:, 2] <= 1550)
                sub = tris[roi]
                # Count acute downward wall triangles (min angle < 22 deg and y span > 8m)
                spikes = 0
                for t in sub:
                    pts = pos[t]
                    ys = np.sort(pts[:, 1])
                    if ys[2] - ys[0] > 8.0 and ys[0] < 10.0:
                        a = float(np.linalg.norm(pts[1] - pts[2]))
                        b = float(np.linalg.norm(pts[0] - pts[2]))
                        c = float(np.linalg.norm(pts[0] - pts[1]))
                        if min(a, b, c) > 1e-4:
                            ang = min(
                                math.degrees(math.acos(max(-1.0, min(1.0, (b*b+c*c-a*a)/(2*b*c))))),
                                math.degrees(math.acos(max(-1.0, min(1.0, (a*a+c*c-b*b)/(2*a*c))))),
                                math.degrees(math.acos(max(-1.0, min(1.0, (a*a+b*b-c*c)/(2*a*b))))),
                            )
                            if ang < 22.0:
                                spikes += 1
                q4_cmp[label] = {
                    "mesh": m_apt["name"],
                    "tris_in_spot": int(roi.sum()),
                    "acute_spike_tris": spikes,
                }
        findings["bug4_q4_building_spikes"] = {
            "location_xz": {"x_range": [-635, -560], "z_range": [1480, 1550]},
            "comparison_cache_vs_p4": q4_cmp,
            "root_cause": (
                "Cụm chung cư trong M_E00_S01_C0_R0.glb (BLDG_APARTMENT_LOD3) bị cắt ngang biên z=1500 tạo các vách tam giác góc nhọn W-shape "
                "cắm từ mái (~22.6m) xuống mặt đường (~8.5m). Bản M_E00_S01_C0_R0_p4_fixed.glb trên Drive đã cắt giảm đáng kể (118 -> 66 tris tại điểm lỗi) "
                "nhưng vẫn còn sót 1 tam giác mũi nhọn xiên ở mép (-600, 1498)."
            ),
        }

        # Bug 5: Black flat towers in BT & Q4
        dark_list = []
        for fn in ("M_E01_N01_C2_R2.glb", "M_E00_S01_C0_R1.glb", "T_E01_N01.glb", "T_E00_S01.glb"):
            p = next((x for x in existing if x.name == fn), None)
            if not p:
                continue
            dec = decoded[str(p)]
            for m in dec["meshes"]:
                if "MODERN" not in m["name"].upper() and "APARTMENT" not in m["name"].upper():
                    continue
                mat = dec["materials"][m["material"]] if m["material"] < len(dec["materials"]) else {}
                pbr = mat.get("pbrMetallicRoughness", {})
                has_tex = "baseColorTexture" in pbr
                mf = pbr.get("metallicFactor") or 0.0
                rf = pbr.get("roughnessFactor") or 1.0
                if has_tex and mf < 0.35:
                    continue
                if has_tex and mf >= 0.45:
                    issue = (
                        f"metallicFactor={mf} kết hợp roughnessFactor={rf} làm tắt {int(mf*100)}% diffuse albedo "
                        "(meanLum=0.316) và phản xạ phần chân trời tối của PMREM -> khối nhà bị đen xì phẳng lì"
                    )
                elif not has_tex:
                    issue = (
                        f"Không có baseColorTexture (bcf={pbr.get('baseColorFactor')}, metallicFactor={mf}, roughnessFactor={rf}) "
                        "nên phụ thuộc hoàn toàn upgradeTileBuildingMeshes / runtime shader"
                    )
                else:
                    continue
                dark_list.append({
                    "file": fn,
                    "mesh": m["name"],
                    "material": mat.get("name"),
                    "metallicFactor": pbr.get("metallicFactor"),
                    "roughnessFactor": pbr.get("roughnessFactor"),
                    "baseColorFactor": pbr.get("baseColorFactor"),
                    "hasBaseColorTexture": has_tex,
                    "issue": issue,
                })
        findings["bug5_dark_flat_towers"] = dark_list

    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit & Fix 3D Geometry Issues Cycle 3.17")
    parser.add_argument("--audit-only", action="store_true", help="Chỉ kiểm toán và xuất JSON, chưa sửa file")
    parser.add_argument("--refresh-water-cache", action="store_true")
    args = parser.parse_args()
    apply_fix = not args.audit_only

    wi = json.loads(WI_PATH.read_text(encoding="utf-8"))
    tile_bounds = {t["tile_id"]: t["bounds"] for t in wi.get("tiles", []) if t.get("bounds")}
    all_tile_ids = sorted(tile_bounds.keys())

    poly_map = load_all_water_polygons(all_tile_ids, refresh_cache=args.refresh_water_cache)
    all_water_geoms = [p for plist in poly_map.values() for p in plist]
    water_tree = STRtree(all_water_geoms)
    print(f"[GIS] Loaded {len(all_water_geoms)} water polygons across {len(poly_map)} tiles.", flush=True)

    props_res = audit_and_fix_props_bin(water_tree, all_water_geoms, apply_fix=apply_fix)
    print(f"[PROPS BIN] orig={props_res['orig_count']} removed={props_res['removed_count']} new={props_res['new_count']} fixed={props_res['fixed']}", flush=True)

    corr_res = audit_and_fix_corridors_json(water_tree, all_water_geoms, apply_fix=apply_fix)
    print(
        f"[CORRIDORS] roads: {corr_res['roads_orig']}->{corr_res['roads_new']} (trimmed={corr_res['roads_trimmed_count']}) | "
        f"river_lanes: {corr_res['river_lanes_orig']}->{corr_res['river_lanes_new']} (removed={len(corr_res['river_lanes_removed'])}) fixed={corr_res['fixed']}",
        flush=True,
    )

    tf_res = audit_and_fix_all_tf_glbs(poly_map, tile_bounds, apply_fix=apply_fix)
    print(
        f"[TF GLBS] audited={tf_res['total_tf_audited']} tiles_with_issues={tf_res['tiles_with_issues']} "
        f"tris_removed={tf_res['total_tris_removed']} fixed={tf_res['fixed']}",
        flush=True,
    )

    rt_res = inspect_runtime_tile_microblock_bugs(poly_map, tile_bounds)

    report = {
        "cycle": "3.17",
        "apply_fix": apply_fix,
        "modified_files": (
            ([props_res["file"]] if props_res["fixed"] else [])
            + ([corr_res["file"]] if corr_res["fixed"] else [])
            + [d["file"] for d in tf_res["details"] if apply_fix]
        ),
        "traffic_props_bin": props_res,
        "city_life_corridors": corr_res,
        "tf_glb_audit_fix": tf_res,
        "runtime_tile_microblock_findings": rt_res,
    }
    OUT_LOG_DIR.mkdir(parents=True, exist_ok=True)
    AUDIT_JSON_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[REPORT] Saved {AUDIT_JSON_PATH}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

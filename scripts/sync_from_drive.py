#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Đồng bộ tự động dữ liệu 3D HCMC_3D_DIGITAL_TWIN (Chuẩn v5.0 — PBR Studio + LOD3 Hero/Microblocks)
từ Google Drive (ID: 1MZgx6V53Dcy34KvtM-jkvyAp0yVWY5Vn) lên GitHub Pages.

Tính năng chuẩn hóa theo mô hình Đà Lạt:
- Hỗ trợ đa nguồn truy cập Drive:
  1) `gdrive` CLI (mặc định trên Antigravity Cloud VM)
  2) Google Drive API v3 (trên GitHub Actions qua GOOGLE_SERVICE_ACCOUNT_JSON,
     GDRIVE_OAUTH_REFRESH_TOKEN + GDRIVE_CLIENT_ID + GDRIVE_CLIENT_SECRET, hoặc GDRIVE_API_KEY)
  3) Local Google Drive for Desktop mount (--local-drive hoặc ổ I:/G:)
- Bảo vệ tuyệt đối giao diện & engine WebGL trên GitHub (`index.html`, `css/`, `js/`):
  mặc định KHÔNG ghi đè viewer trừ khi truyền `--sync-viewer`.
- Bộ lọc kiểm định GLB 2.0 nghiêm ngặt trước khi đưa vào `assets/`:
  chặn tệp vỡ header, NaN/Inf, thiếu lưới địa hình, lệch hệ tọa độ/datum,
  kéo giãn trục Y quá ngưỡng, sọc texture đen trắng (stride bug) hoặc tệp cũ bị shadow.
- Tự động chuẩn hóa hình học tile mới tải (gỡ đỉnh địa hình thừa ngoài biên, nâng mặt đường
  khỏi vùng âm nước/Z-fighting địa hình) và xây dựng lại `api/world-index.json` khớp 100% file thật.
"""
from __future__ import annotations

import argparse
import base64
import concurrent.futures
import datetime
import io
import json
import math
import os
import pathlib
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS_TILES_DIR = ROOT / "assets" / "tiles"
ASSETS_GIS_DIR = ROOT / "assets" / "gis"
ASSETS_LANDMARKS_DIR = ROOT / "assets" / "landmarks"
ASSETS_MICROBLOCKS_DIR = ROOT / "assets" / "microblocks"
ASSETS_TRAFFIC_DIR = ROOT / "assets" / "traffic"
ASSETS_PBR_DIR = ROOT / "assets" / "pbr"
ASSETS_ARCH_DIR = ROOT / "assets" / "archetypes"
API_DIR = ROOT / "api"
STATE_DIR = ROOT / "state"
CONTRACTS_DIR = STATE_DIR / "contracts"
STATE_FILE = ROOT / "scripts" / "drive_state.json"

# ID thư mục chuẩn duy nhất trên Google Drive (HCMC_3D_DIGITAL_TWIN)
DRIVE_ROOT_ID = "1MZgx6V53Dcy34KvtM-jkvyAp0yVWY5Vn"
DRIVE_FOLDERS = {
    "00_STATE": "1hkPp0vJymmD14Ug1eqHmv_y1UfJ5LXX8",
    "architecture": "1R3RbSQ0jLbSF094RptnB01pY4DDLDvAk",
    "gis_tiles": "1dpprFz67vRuAZtsB-4NT2SUnkilVlOIU",
    "02_ASSETS_3D": "16s8z3GtJ37pJK7TraLy8xN4IB0tulxYy",
    "landmarks": "161B9og2QwRbrwi-FyRzkwsGLM1XcwecH",
    "lod3_microblocks_q1": "106hEAmCh4JcsPQhFI9dEnKCZjYpCW9zF",
    "ring1_tiles": "1wegy-Cfrq5SDLbduiihm8ZIZ9Wr13tJD",
    "ring1_v3_tiles": "1UbMdYkKK98l-VwjtZuEMldvojGq844dZ",
    "ring2_tiles": "1aNDGFdh19JUBqIN-IrzIsNZtCnwP11yc",
    "ring1_layers": "1WFFT03C2sUjuQJxW0_hyiNCxdmVZYAHw",
    "ring2_layers": "1aPHI-PgoNOrS49xuKblM40SnulHq8nh5",
    "saigon_archetypes": "1e2_4jGynzO-BvJ7WerZmZqpScUt1HvkY",
    "gh_pages_web": "1m7iNRIawsJzwmcMlwpxYaniCegzsBLU-",
}

# Các ô Ring 1 đã được bản V3 xử lý triệt để lỗi chân đế âm sâu / cải thiện mật độ
RING1_V3_PREFERRED_TIDS = {
    "T_E00_N01",
    "T_E00_S02",
    "T_E01_S00",
    "T_E01_S02",
    "T_E02_S00",
    "T_E02_S02",
    "T_E02_S03",
    "T_E03_N01",
    "T_E03_S01",
    "T_E03_S02",
    "T_E03_S03",
    "T_W01_S00",
    "T_W01_S01",
}

# Các đại cụm Ring 2 trải dài nhiều km — giữ nguyên datum gốc từ registry thay vì kéo về 1 điểm đơn lẻ
MULTI_KM_CLUSTER_IDS = {
    "tansonnhhat_airfield_full",
    "shtp_vnu_thuduc",
    "vanphuc_binhloi_cluster",
    "catlai_port_south",
    "suoitien_metro_depot",
    "vinhomes_grandpark",
    "cangio_mangrove_biosphere",
    "cangio_superport",
    "cuchi_northwest_iz",
    "cuchi_tunnels_benduoc",
    "hiep_phuoc_port_iz",
    "ring3_nhontrach_interchange",
    "vinhomes_cangio_green_paradise",
}

DUP_RE = re.compile(r" \(\d+\)(\.[^.]+)$")
PHASE4_SUFFIX_RE = re.compile(r"(?:_p4_v2_aligned|_p4_1to1|_p4_fixed|_v\d+)+$")
TILE_ID_RE = re.compile(r"(T_[EW]\d{2}_[NS]\d{2})")
MICROBLOCK_ID_RE = re.compile(r"(M_[EW]\d{2}_[NS]\d{2}_C\d+_R\d+)")

# Bao ve cac ban cat chong chong lan Phase 7 (e71a2f1) va 12 cau GIS Phase 6 (e2b28f0)
PROTECTED_LANDMARK_IDS = {"vanphuc_binhloi_cluster", "suoitien_metro_depot"}
IGNORED_LANDMARK_IDS = {"tan_son_nhat_terminals_t1_t2_t3"}


def is_protected_landmark(lid: str) -> bool:
    return lid in PROTECTED_LANDMARK_IDS or lid.startswith("cau_")


def strip_dup(name: str) -> str:
    return DUP_RE.sub(r"\1", name)


def phase4_suffix_rank(name: str) -> int:
    stem = pathlib.Path(strip_dup(name)).stem
    if stem.endswith("_p4_v2_aligned"):
        return 4
    if stem.endswith("_p4_1to1"):
        return 3
    if stem.endswith("_p4_fixed"):
        return 2
    if re.search(r"_v\d+$", stem):
        return 1
    return 0


def canonical_landmark_id(name: str) -> str:
    stem = pathlib.Path(strip_dup(name)).stem
    return PHASE4_SUFFIX_RE.sub("", stem)


def canonical_microblock_id(name: str) -> str | None:
    m = MICROBLOCK_ID_RE.search(strip_dup(name))
    return m.group(1) if m else None


def _read_glb_xz_bounds(path: pathlib.Path) -> tuple[list[float], list[float]] | None:
    try:
        data = path.read_bytes()
        if len(data) < 28 or data[:4] != b"glTF":
            return None
        clen = struct.unpack("<I", data[12:16])[0]
        gltf = json.loads(data[20 : 20 + clen])
        mins, maxs = [], []
        accessors = gltf.get("accessors", [])
        for mesh in gltf.get("meshes", []):
            for prim in mesh.get("primitives", []):
                pos_idx = prim.get("attributes", {}).get("POSITION")
                if pos_idx is not None and pos_idx < len(accessors):
                    acc = accessors[pos_idx]
                    if "min" in acc and "max" in acc:
                        mins.append(acc["min"])
                        maxs.append(acc["max"])
        if not mins:
            return None
        bmin = [min(float(v[i]) for v in mins) for i in range(3)]
        bmax = [max(float(v[i]) for v in maxs) for i in range(3)]
        return bmin, bmax
    except Exception:
        return None


def sync_phase4_landmark_manifests(manifests_dir: pathlib.Path, reg_path: pathlib.Path, landmarks_dir: pathlib.Path) -> int:
    """Dong bo toa do, rotation_y va scale_xz=1.0 tu manifest Phase 4, chong scale/xoay dup."""
    if not reg_path.exists() or not manifests_dir.exists():
        return 0
    reg = json.loads(reg_path.read_text(encoding="utf-8"))
    landmarks = reg.get("landmarks", [])
    reg_map = {lm.get("id"): lm for lm in landmarks if lm.get("id")}
    contract, contract_r2, contract_r3, _, _, _ = _load_contracts_local()
    tile_specs = _build_merged_tile_specs(contract, contract_r2, contract_r3)
    grid_cache: dict = {}
    updated = 0

    for mf_path in sorted(manifests_dir.glob("*.json")):
        lid = mf_path.stem
        if lid in IGNORED_LANDMARK_IDS or is_protected_landmark(lid) or lid not in reg_map:
            continue
        lm = reg_map[lid]
        glb_path = landmarks_dir / f"{lid}.glb"
        if not glb_path.exists():
            continue
        try:
            d = json.loads(mf_path.read_text(encoding="utf-8"))
        except Exception:
            continue

        bounds = _read_glb_xz_bounds(glb_path)
        sx = round(bounds[1][0] - bounds[0][0], 1) if bounds else float((lm.get("span_m") or [40.0, 40.0])[0])
        sz = round(bounds[1][2] - bounds[0][2], 1) if bounds else float((lm.get("span_m") or [40.0, 40.0])[1])
        schema = d.get("schema") or d.get("schema_version") or d.get("phase") or d.get("batch") or ""

        if lid == "tansonnhhat_airfield_full":
            lm["scale_xz"] = 1.0
            lm["rotation_y"] = -0.0632
            lm["x"] = -4675.3
            lm["z"] = -4299.7
            lm["ground_y"] = 9.55
            lm["plinth_offset"] = -0.2
            lm["span_m"] = [sx, sz]
            lm["size_bytes"] = glb_path.stat().st_size
            updated += 1
            continue

        cur_x = float(lm.get("x", 0.0))
        cur_z = float(lm.get("z", 0.0))
        new_x, new_z = cur_x, cur_z
        new_rot = float(lm.get("rotation_y", 0.0) or 0.0)
        new_scale = 1.0
        new_tile = lm.get("tile_id")
        changed_xz = False

        if schema == "HCMC_P4_B3_PASS2_SPATIAL_ALIGNED_V2":
            aft = d.get("after") or {}
            if "x" in aft and "z" in aft:
                new_x, new_z = round(float(aft["x"]), 2), round(float(aft["z"]), 2)
                changed_xz = (abs(new_x - cur_x) > 0.5 or abs(new_z - cur_z) > 0.5)
            if "rotation_y_rad" in aft:
                new_rot = round(float(aft["rotation_y_rad"]), 4)
        elif schema in ("HCMC_3D_P4_B3_HERO_1TO1_MANIFEST_V1", "HCMC_P4_B3_HERO_1TO1_MANIFEST_V1", "PHASE_4_HERO_1TO1_PRECISION_AUDIT") or lid == "d_edge_thao_dien" or (
            schema == "HCMC_P4_1TO1_HERO_MANIFEST_V1" and isinstance(d.get("after"), dict) and ("rotation_y_rad" in d["after"] or "anchor_xz" in d["after"])
        ):
            aft = d.get("after") or d.get("after_state") or {}
            if "x" in aft and "z" in aft:
                new_x, new_z = round(float(aft["x"]), 2), round(float(aft["z"]), 2)
            elif isinstance(aft.get("anchor_xz"), list) and len(aft["anchor_xz"]) >= 2:
                new_x, new_z = round(float(aft["anchor_xz"][0]), 2), round(float(aft["anchor_xz"][1]), 2)
            elif isinstance(d.get("world_anchor_xz"), list) and len(d["world_anchor_xz"]) >= 2:
                new_x, new_z = round(float(d["world_anchor_xz"][0]), 2), round(float(d["world_anchor_xz"][1]), 2)
            changed_xz = (abs(new_x - cur_x) > 0.5 or abs(new_z - cur_z) > 0.5)

            if "rotation_y_rad" in aft and aft["rotation_y_rad"] is not None:
                new_rot = round(float(aft["rotation_y_rad"]), 4)
            elif "rotation_y_rad" in d and d["rotation_y_rad"] is not None:
                new_rot = round(float(d["rotation_y_rad"]), 4)
            elif "azimuth_deg" in aft and aft["azimuth_deg"] is not None:
                new_rot = round(math.radians(180.0 - float(aft["azimuth_deg"])), 4)

            tid = d.get("tile_id")
            if isinstance(tid, str) and TILE_ID_RE.fullmatch(tid):
                new_tile = tid
            mh = aft.get("height_m") or aft.get("height_above_ground_m") or d.get("height_m")
            if mh:
                lm["height_m"] = round(float(mh), 1)
        elif schema == "4.0.0-p4-1to1-audit":
            # Both scale and rotation were baked directly into GLB vertices
            new_rot = 0.0
            ax_list = d.get("world_anchor_xz")
            road_ov = float((d.get("audit_1to1_after") or {}).get("road_overlap_at_osm_pct", 0.0) or 0.0)
            if isinstance(ax_list, list) and len(ax_list) >= 2:
                ax, az = float(ax_list[0]), float(ax_list[1])
                if math.hypot(ax - cur_x, az - cur_z) <= 20.0 and road_ov <= 0.05:
                    new_x, new_z = round(ax, 2), round(az, 2)
                    changed_xz = (abs(new_x - cur_x) > 0.5 or abs(new_z - cur_z) > 0.5)
        else:
            # Outer hubs & BATCH37/38/40/41 preserve Phase 7 alignment, scale=1.0
            new_scale = float(lm.get("scale_xz", 1.0) or 1.0)

        lm["x"] = new_x
        lm["z"] = new_z
        lm["rotation_y"] = new_rot
        lm["scale_xz"] = new_scale
        lm["span_m"] = [sx, sz]
        if new_tile:
            lm["tile_id"] = new_tile
        if lm.get("cutout_radius_m", 0.0) or "obb_cutout" in lm:
            lm["cutout_radius_m"] = round(math.hypot(sx * 0.5, sz * 0.5) + 1.5, 1)
            lm["obb_cutout"] = [round(sx * 0.5 + 1.5, 1), round(sz * 0.5 + 1.5, 1), round(new_rot, 4)]
        if changed_xz:
            gy = _sample_local_terrain_elevation(new_x, new_z, tile_specs, grid_cache)
            if gy is not None:
                lm["ground_y"] = round(float(gy), 3)
            elif isinstance(d.get("after"), dict) and d["after"].get("ground_y") is not None:
                lm["ground_y"] = round(float(d["after"]["ground_y"]), 3)
        lm["size_bytes"] = glb_path.stat().st_size
        updated += 1

    if updated > 0:
        reg["total_landmarks"] = len(landmarks)
        reg_path.write_text(json.dumps(reg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return updated


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _pad4_bytes(data: bytes, pad_char: bytes = b" ") -> bytes:
    rem = len(data) % 4
    return data if rem == 0 else data + pad_char * (4 - rem)


def _discover_local_drive_root(explicit_root: str = "") -> pathlib.Path | None:
    cands = [
        explicit_root,
        r"I:\My Drive\02 JOB\02 WORKING\VIBE CODE\HCMC_3D_DIGITAL_TWIN",
        r"G:\My Drive\02 JOB\02 WORKING\VIBE CODE\HCMC_3D_DIGITAL_TWIN",
    ]
    for c in cands:
        if c and pathlib.Path(c, "01_DATA_REFS", "architecture", "GRID_CONTRACT.json").exists():
            return pathlib.Path(c)
    return None


class DriveClient:
    """Bộ kết nối Google Drive thống nhất (gdrive CLI -> Drive API v3 -> Local Mount)."""

    def __init__(self, local_drive_root: str = ""):
        self.mode: str | None = None
        self.access_token: str | None = None
        self.api_key: str | None = None
        self.local_root: pathlib.Path | None = None

        if local_drive_root:
            lr = _discover_local_drive_root(local_drive_root)
            if lr is not None:
                self.local_root = lr
                self.mode = "local_mount"
                return

        if shutil.which("gdrive"):
            self.mode = "cli"
            return

        sa_json = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
        if sa_json:
            self.access_token = self._token_from_service_account(json.loads(sa_json))
            self.mode = "api"
            return

        rt = os.environ.get("GDRIVE_OAUTH_REFRESH_TOKEN", "").strip()
        cid = os.environ.get("GDRIVE_CLIENT_ID", "").strip()
        csec = os.environ.get("GDRIVE_CLIENT_SECRET", "").strip()
        if rt and cid and csec:
            self.access_token = self._token_from_refresh(rt, cid, csec)
            self.mode = "api"
            return

        api_key = os.environ.get("GDRIVE_API_KEY", "").strip()
        if api_key:
            self.api_key = api_key
            self.mode = "api"
            return

        lr = _discover_local_drive_root("")
        if lr is not None:
            self.local_root = lr
            self.mode = "local_mount"
            return

        raise RuntimeError(
            "Không tìm thấy `gdrive` CLI, Secret Google Drive, hoặc thư mục HCMC_3D_DIGITAL_TWIN cục bộ."
        )

    def _token_from_service_account(self, sa: dict) -> str:
        now = int(time.time())
        header = _b64url(json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode())
        payload = _b64url(
            json.dumps(
                {
                    "iss": sa["client_email"],
                    "scope": "https://www.googleapis.com/auth/drive.readonly",
                    "aud": sa.get("token_uri", "https://oauth2.googleapis.com/token"),
                    "iat": now,
                    "exp": now + 3600,
                },
                separators=(",", ":"),
            ).encode()
        )
        signing_input = f"{header}.{payload}".encode("ascii")
        with tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False) as tf:
            tf.write(sa["private_key"])
            key_path = tf.name
        try:
            sig = subprocess.check_output(
                ["openssl", "dgst", "-sha256", "-sign", key_path],
                input=signing_input,
            )
        finally:
            try:
                os.unlink(key_path)
            except OSError:
                pass
        assertion = f"{header}.{payload}.{_b64url(sig)}"
        body = urllib.parse.urlencode(
            {
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                "assertion": assertion,
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            sa.get("token_uri", "https://oauth2.googleapis.com/token"),
            data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))["access_token"]

    def _token_from_refresh(self, refresh_token: str, client_id: str, client_secret: str) -> str:
        body = urllib.parse.urlencode(
            {
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            "https://oauth2.googleapis.com/token",
            data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))["access_token"]

    def _api_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.access_token}"} if self.access_token else {}

    def _local_dir_for_fid(self, fid: str) -> pathlib.Path | None:
        if not self.local_root:
            return None
        mapping = {
            DRIVE_FOLDERS["00_STATE"]: self.local_root / "00_STATE",
            DRIVE_FOLDERS["architecture"]: self.local_root / "01_DATA_REFS" / "architecture",
            DRIVE_FOLDERS["gis_tiles"]: self.local_root / "01_DATA_REFS" / "gis_tiles",
            DRIVE_FOLDERS["02_ASSETS_3D"]: self.local_root / "02_ASSETS_3D",
            DRIVE_FOLDERS["landmarks"]: self.local_root / "02_ASSETS_3D" / "landmarks",
            DRIVE_FOLDERS["lod3_microblocks_q1"]: self.local_root / "02_ASSETS_3D" / "lod3_microblocks_q1",
            DRIVE_FOLDERS["ring1_tiles"]: self.local_root / "02_ASSETS_3D" / "ring1_tiles",
            DRIVE_FOLDERS["ring1_v3_tiles"]: self.local_root / "02_ASSETS_3D" / "ring1_v3_tiles",
            DRIVE_FOLDERS["ring2_tiles"]: self.local_root / "02_ASSETS_3D" / "ring2_tiles",
            DRIVE_FOLDERS["saigon_archetypes"]: self.local_root / "02_ASSETS_3D" / "saigon_archetypes",
            DRIVE_FOLDERS["gh_pages_web"]: self.local_root / "04_QA_BUILDS" / "gh_pages_web",
        }
        return mapping.get(fid)

    def list_folder_raw(self, fid: str) -> list[dict[str, Any]]:
        if self.mode == "local_mount":
            d = self._local_dir_for_fid(fid)
            if not d or not d.exists():
                return []
            out = []
            for p in d.iterdir():
                if p.name.startswith(".") or p.name == "desktop.ini":
                    continue
                st = p.stat()
                dt_utc = datetime.datetime.fromtimestamp(st.st_mtime, tz=datetime.timezone.utc)
                mod_iso = dt_utc.strftime("%Y-%m-%dT%H:%M:%S.") + f"{int(dt_utc.microsecond / 1000):03d}Z"
                drive_id = str(p)
                try:
                    with open(f"{p}:user.drive.id", "r", encoding="utf-8", errors="ignore") as f_ads:
                        raw_id = f_ads.read().strip()
                        if raw_id:
                            drive_id = raw_id
                except OSError:
                    pass
                out.append(
                    {
                        "id": drive_id,
                        "local_path": str(p),
                        "name": p.name,
                        "mimeType": "application/vnd.google-apps.folder" if p.is_dir() else "application/octet-stream",
                        "modifiedTime": mod_iso,
                        "size": str(0 if p.is_dir() else st.st_size),
                    }
                )
            return out

        if self.mode == "cli":
            out = subprocess.check_output(["gdrive", "readonly", "ls", fid, "--json"], text=True)
            data = json.loads(out)
            return data.get("files", []) if isinstance(data, dict) else data

        items = []
        page_token = None
        while True:
            params = {
                "q": f"'{fid}' in parents and trashed = false",
                "fields": "nextPageToken,files(id,name,mimeType,modifiedTime,size)",
                "pageSize": "1000",
                "supportsAllDrives": "true",
                "includeItemsFromAllDrives": "true",
            }
            if self.api_key:
                params["key"] = self.api_key
            if page_token:
                params["pageToken"] = page_token
            url = "https://www.googleapis.com/drive/v3/files?" + urllib.parse.urlencode(params)
            req = urllib.request.Request(url, headers=self._api_headers())
            with urllib.request.urlopen(req, timeout=30) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            items.extend(payload.get("files", []))
            page_token = payload.get("nextPageToken")
            if not page_token:
                break
        return items

    def list_files_recursive(self, fid: str, exts: tuple[str, ...], max_depth: int = 2) -> dict[str, dict[str, Any]]:
        """Liệt kê đệ quy các tệp theo đuôi mở rộng, tự khử trùng `(1)/(2)` theo modifiedTime mới nhất."""
        best: dict[str, dict[str, Any]] = {}

        def _walk(cur_fid: str, depth: int) -> None:
            for it in self.list_folder_raw(cur_fid):
                mt = it.get("mimeType", "")
                nm = it.get("name", "")
                if mt == "application/vnd.google-apps.folder":
                    if depth < max_depth:
                        _walk(it["id"], depth + 1)
                    continue
                if nm.startswith("_") or nm == "desktop.ini":
                    continue
                logical = strip_dup(nm)
                if not logical.lower().endswith(exts):
                    continue
                it_copy = dict(it)
                it_copy["logical_name"] = logical
                prev = best.get(logical)
                if prev is None or it_copy.get("modifiedTime", "") > prev.get("modifiedTime", "") or (
                    it_copy.get("modifiedTime", "") == prev.get("modifiedTime", "") and nm == logical
                ):
                    best[logical] = it_copy

        _walk(fid, 0)
        return best

    def download(self, file_ref: str, dest: pathlib.Path) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".tmp")
        try:
            if self.mode == "local_mount":
                shutil.copy2(file_ref, tmp)
            elif self.mode == "cli":
                subprocess.check_call(
                    ["gdrive", "readonly", "download", file_ref, "--out", str(tmp)],
                    stdout=subprocess.DEVNULL,
                )
            else:
                params = {"alt": "media", "supportsAllDrives": "true"}
                if self.api_key:
                    params["key"] = self.api_key
                url = (
                    f"https://www.googleapis.com/drive/v3/files/{urllib.parse.quote(file_ref)}?"
                    + urllib.parse.urlencode(params)
                )
                req = urllib.request.Request(url, headers=self._api_headers())
                with urllib.request.urlopen(req, timeout=180) as resp, tmp.open("wb") as out_f:
                    shutil.copyfileobj(resp, out_f)
            tmp.replace(dest)
        except Exception:
            if tmp.exists():
                tmp.unlink()
            raise


# ==============================================================================
# BỘ LỌC KIỂM ĐỊNH CHẤT LƯỢNG GLB 2.0 (CHẶN LỖI ĐỊA HÌNH / KÉO GIÃN Y / SỌC B&W)
# ==============================================================================


def _parse_glb_header_and_json(path: pathlib.Path) -> tuple[bytes, dict, int] | None:
    if not path.exists() or path.stat().st_size < 28:
        return None
    raw = path.read_bytes()
    magic, version, total_len = struct.unpack_from("<4sII", raw, 0)
    if magic != b"glTF" or version != 2 or total_len > len(raw) + 4:
        return None
    jlen, jtype = struct.unpack_from("<II", raw, 12)
    if jtype != 0x4E4F534A or 20 + jlen > len(raw):
        return None
    try:
        g = json.loads(raw[20 : 20 + jlen].decode("utf-8"))
    except Exception:
        return None
    return raw, g, 28 + jlen


def _has_corrupt_bw_stripe_texture(raw: bytes, g: dict, bo: int) -> bool:
    """
    Phát hiện lỗi sọc texture đen trắng (stride/unpack bug) trong ảnh nhúng GLB.
    Ngưỡng được hiệu chỉnh riêng cho đô thị dày đặc TP.HCM (mái tôn/bê tông xám tự nhiên
    có sat ~15-20, dx ~24-29 nhưng đẳng hướng dx/dy ~1.0; trong khi sọc B&W lỗi có sat < 7
    và độ dị hướng mạnh hoặc biên độ tương phản > 42).
    """
    imgs = g.get("images", [])
    if not imgs:
        return False
    try:
        import numpy as np
        from PIL import Image
    except ImportError:
        return False

    bvs = g.get("bufferViews", [])
    for img in imgs[:4]:
        bv_idx = img.get("bufferView")
        if bv_idx is None or bv_idx >= len(bvs):
            continue
        bv = bvs[bv_idx]
        s = bo + bv.get("byteOffset", 0)
        e = s + bv.get("byteLength", 0)
        if e > len(raw):
            return True
        try:
            im = Image.open(io.BytesIO(raw[s:e])).convert("RGB")
            arr = np.asarray(im.resize((128, 128)), dtype=np.float32)
            dx = float(np.abs(arr[:, 1:] - arr[:, :-1]).mean())
            dy = float(np.abs(arr[1:, :] - arr[:-1, :]).mean())
            sat = float((arr.max(axis=2) - arr.min(axis=2)).mean())
            aniso = max(dx / max(dy, 0.5), dy / max(dx, 0.5))
            if sat < 7.0 and ((dx > 38.0 or dy > 38.0) or (aniso > 3.5 and max(dx, dy) > 14.0)):
                return True
        except Exception:
            return True
    return False


def _is_checkerboard_caro_image(img_bytes: bytes) -> tuple[bool, float]:
    """
    Phát hiện họa tiết bàn cờ caro lặp tuần hoàn (checkerboard/caro pattern) bằng phổ FFT 2D.
    Loại trừ UV atlas 4 ô khác màu (quadrant spread > 28) để tránh báo nhầm, và bắt chính xác
    đỉnh phổ cộng hưởng 2 chiều off-axis (kx, ky in [3..16]) có tỷ số tín hiệu/nhiễu SNR >= 25.
    """
    try:
        from PIL import Image
        import numpy as np
    except ImportError:
        return False, 0.0
    try:
        im = Image.open(io.BytesIO(img_bytes)).convert("RGB").resize((256, 256), Image.Resampling.BILINEAR)
        rgb = np.asarray(im, dtype=np.float64)
        q_means = [
            rgb[:128, :128].mean(axis=(0, 1)),
            rgb[:128, 128:].mean(axis=(0, 1)),
            rgb[128:, :128].mean(axis=(0, 1)),
            rgb[128:, 128:].mean(axis=(0, 1)),
        ]
        q_spread = max(
            float(np.linalg.norm(q_means[i] - q_means[j]))
            for i in range(4)
            for j in range(i + 1, 4)
        )
        if q_spread > 28.0:
            return False, 0.0
        gray = rgb.mean(axis=2)
        gray -= gray.mean()
        std = float(gray.std())
        if std < 2.0:
            return False, 0.0
        gray /= std
        F = np.abs(np.fft.fft2(gray)) ** 2
        total_e = float(F.sum()) + 1e-12
        best_snr = 0.0
        for ky in range(3, 17):
            for kx in range(3, 17):
                e1, e2 = F[ky, kx], F[256 - ky, kx]
                if float((e1 + e2) / total_e) < 0.008:
                    continue
                nb = F[ky - 2 : ky + 3, kx - 2 : kx + 3].copy()
                nb[2, 2] = np.nan
                snr = float(min(e1, e2) / (float(np.nanmedian(nb)) + 1e-9))
                if snr > best_snr:
                    best_snr = snr
        return (best_snr >= 25.0), best_snr
    except Exception:
        return False, 0.0


def _has_checkerboard_roof_or_terrain(raw: bytes, g: dict, bin_offset: int) -> tuple[bool, str]:
    bvs = g.get("bufferViews", [])
    for idx, img in enumerate(g.get("images", [])):
        if "bufferView" not in img:
            continue
        nm = str(img.get("name", f"img_{idx}")).upper()
        # Chỉ kiểm định map mái/địa hình (không kiểm tra mặt đứng cửa sổ, cây cối/sân vườn, đường/nước hay map ORM/Normal)
        if any(
            k in nm
            for k in (
                "WALL", "FACADE", "ATLAS", "WINDOW", "BLDG", "ORM", "NORMAL", "ROUGH", "EMISSIVE",
                "TUBE", "SHOPHOUSE", "VILLA", "COLONIAL", "APARTMENT", "APT_", "HERITAGE", "TOWER",
                "SIGNAGE", "TRIM", "CURTAIN", "GLASS", "BALCONY", "WATER", "RIVER", "ROAD", "SIDEWALK",
                "ASPHALT", "GARDEN", "COURTYARD", "FOLIAGE", "PARK", "TREE", "CANOPY", "CARGO",
            )
        ):
            continue
        bv = bvs[img["bufferView"]]
        s = bin_offset + bv.get("byteOffset", 0)
        e = s + bv["byteLength"]
        if e > len(raw):
            continue
        is_caro, snr = _is_checkerboard_caro_image(raw[s:e])
        if is_caro:
            return True, f"checkerboard/caro pattern in {nm} (FFT SNR={snr:.1f})"
    return False, ""


def audit_shared_pbr_textures() -> list[str]:
    """Kiểm định toàn bộ kho texture mái dùng chung assets/pbr/roof_*_albedo.jpg chống hồi quy map caro."""
    issues: list[str] = []
    if not ASSETS_PBR_DIR.exists():
        return ["missing assets/pbr directory"]
    for p in sorted(ASSETS_PBR_DIR.glob("roof_*_albedo.jpg")):
        is_caro, snr = _is_checkerboard_caro_image(p.read_bytes())
        if is_caro:
            issues.append(f"{p.name}: checkerboard/caro pattern detected (FFT SNR={snr:.1f})")
    return issues


def is_valid_glb(path: pathlib.Path) -> tuple[bool, str]:
    parsed = _parse_glb_header_and_json(path)
    if parsed is None:
        return False, "invalid glTF 2.0 binary header"
    _, g, _ = parsed
    accs = g.get("accessors", [])
    for a in accs:
        for key in ("min", "max"):
            vals = a.get(key)
            if isinstance(vals, list):
                for v in vals:
                    if isinstance(v, (int, float)) and (math.isnan(v) or math.isinf(v)):
                        return False, "NaN/Inf detected in accessor bounds"
    return True, "ok"


def is_valid_hcmc_tile_glb(path: pathlib.Path, expected_bounds: dict | None = None) -> tuple[bool, str]:
    ok, note = is_valid_glb(path)
    if not ok:
        return False, note
    parsed = _parse_glb_header_and_json(path)
    assert parsed is not None
    raw, g, bo = parsed
    accs = g.get("accessors", [])
    meshes = g.get("meshes", [])
    if not meshes:
        return False, "empty tile GLB (0 meshes)"

    has_terrain = False
    terrain_verts = 0
    for m in meshes:
        mn = str(m.get("name", "")).upper()
        for pr in m.get("primitives", []):
            pi = pr.get("attributes", {}).get("POSITION")
            if pi is None or pi >= len(accs):
                continue
            pa = accs[pi]
            lo, hi = pa.get("min"), pa.get("max")
            if not (lo and hi and len(lo) >= 3 and len(hi) >= 3):
                continue
            if "TERRAIN" in mn:
                has_terrain = True
                terrain_verts += int(pa.get("count", 0))
                if lo[1] < -15.0 or hi[1] > 90.0:
                    return False, f"terrain elevation out of HCMC range [{lo[1]:.1f}, {hi[1]:.1f}]"
                if expected_bounds:
                    if (
                        abs(lo[0] - expected_bounds["x_min"]) > 40.0
                        or abs(hi[0] - expected_bounds["x_max"]) > 40.0
                        or abs(lo[2] - expected_bounds["z_min"]) > 40.0
                        or abs(hi[2] - expected_bounds["z_max"]) > 40.0
                    ):
                        return False, f"terrain XZ mismatch vs contract bounds ({lo[0]:.0f}..{hi[0]:.0f}, {lo[2]:.0f}..{hi[2]:.0f})"
            elif "WATER" in mn or "RIVER" in mn:
                if lo[1] < -10.0 or hi[1] > 18.0:
                    return False, f"water elevation out of range [{lo[1]:.1f}, {hi[1]:.1f}]"
            elif "ROAD" in mn or "METRO" in mn:
                if lo[1] < -15.0 or hi[1] > 85.0:
                    return False, f"road elevation out of range [{lo[1]:.1f}, {hi[1]:.1f}]"
            else:
                if lo[1] < -25.0 or hi[1] > 520.0 or (hi[1] - lo[1]) > 490.0:
                    return False, f"stretched/out-of-range building mesh {mn} Y=[{lo[1]:.1f}, {hi[1]:.1f}]"
                if expected_bounds:
                    if (
                        hi[0] < expected_bounds["x_min"] - 250.0
                        or lo[0] > expected_bounds["x_max"] + 250.0
                        or hi[2] < expected_bounds["z_min"] - 250.0
                        or lo[2] > expected_bounds["z_max"] + 250.0
                    ):
                        return False, f"building mesh {mn} outside expected tile bounds"

    if not has_terrain or terrain_verts < 1000:
        return False, f"missing or degenerate terrain surface (verts={terrain_verts})"
    if _has_corrupt_bw_stripe_texture(raw, g, bo):
        return False, "corrupt B&W striped texture detected"
    caro_bad, caro_note = _has_checkerboard_roof_or_terrain(raw, g, bo)
    if caro_bad:
        return False, caro_note
    return True, "ok"


def is_valid_hcmc_microblock_glb(path: pathlib.Path, expected_bounds: dict | None = None) -> tuple[bool, str]:
    ok, note = is_valid_glb(path)
    if not ok:
        return False, note
    parsed = _parse_glb_header_and_json(path)
    assert parsed is not None
    raw, g, bo = parsed
    accs = g.get("accessors", [])
    has_terrain = False
    terrain_verts = 0
    bldg_verts = 0
    for m in g.get("meshes", []):
        mn = str(m.get("name", "")).upper()
        for pr in m.get("primitives", []):
            pi = pr.get("attributes", {}).get("POSITION")
            if pi is None or pi >= len(accs):
                continue
            pa = accs[pi]
            lo, hi = pa.get("min"), pa.get("max")
            if not (lo and hi and len(lo) >= 3 and len(hi) >= 3):
                continue
            if "TERRAIN" in mn:
                has_terrain = True
                terrain_verts += int(pa.get("count", 0))
                if lo[1] < -15.0 or hi[1] > 50.0:
                    return False, f"microblock terrain Y out of Q1 range [{lo[1]:.1f}, {hi[1]:.1f}]"
                if expected_bounds:
                    if (
                        abs(lo[0] - expected_bounds["x_min"]) > 12.0
                        or abs(hi[0] - expected_bounds["x_max"]) > 12.0
                        or abs(lo[2] - expected_bounds["z_min"]) > 12.0
                        or abs(hi[2] - expected_bounds["z_max"]) > 12.0
                    ):
                        return False, f"microblock terrain XZ mismatch ({lo[0]:.1f}..{hi[0]:.1f})"
            elif "WATER" not in mn and "ROAD" not in mn:
                bldg_verts += int(pa.get("count", 0))
                if lo[1] < -20.0 or hi[1] > 350.0 or (hi[1] - lo[1]) > 340.0:
                    return False, f"microblock building stretched Y=[{lo[1]:.1f}, {hi[1]:.1f}]"
    if not has_terrain or terrain_verts < 500 or bldg_verts < 500:
        return False, f"microblock missing terrain/buildings (t={terrain_verts}, b={bldg_verts})"
    if _has_corrupt_bw_stripe_texture(raw, g, bo):
        return False, "corrupt B&W striped texture in microblock"
    caro_bad, caro_note = _has_checkerboard_roof_or_terrain(raw, g, bo)
    if caro_bad:
        return False, caro_note
    return True, "ok"


def is_valid_hcmc_landmark_glb(path: pathlib.Path, reg_entry: dict | None = None) -> tuple[bool, str]:
    ok, note = is_valid_glb(path)
    if not ok:
        return False, note
    parsed = _parse_glb_header_and_json(path)
    assert parsed is not None
    raw, g, bo = parsed
    accs = g.get("accessors", [])
    ymin, ymax = 1e18, -1e18
    verts = 0
    for m in g.get("meshes", []):
        for pr in m.get("primitives", []):
            pi = pr.get("attributes", {}).get("POSITION")
            if pi is None or pi >= len(accs):
                continue
            pa = accs[pi]
            verts += int(pa.get("count", 0))
            if "min" in pa and "max" in pa:
                ymin = min(ymin, float(pa["min"][1]))
                ymax = max(ymax, float(pa["max"][1]))
    if verts < 12 or ymin > 1e17:
        return False, "empty landmark geometry"
    h = ymax - ymin
    if ymin < -30.0 or ymin > 15.0 or h < 1.0 or h > 620.0:
        return False, f"landmark Y out of range ymin={ymin:.1f} height={h:.1f}"
    if reg_entry and float(reg_entry.get("height_m", 0) or 0) > 5.0:
        rh = float(reg_entry["height_m"])
        ratio = h / rh
        if ratio < 0.25 or ratio > 2.6:
            return False, f"landmark height {h:.1f}m mismatches registry {rh:.1f}m (ratio={ratio:.2f})"
    if _has_corrupt_bw_stripe_texture(raw, g, bo):
        return False, "corrupt B&W striped texture in landmark"
    return True, "ok"


# ==============================================================================
# TỰ ĐỘNG CHUẨN HÓA HÌNH HỌC TILE (XÓA ĐỈNH ĐỊA HÌNH THỪA + CHỐNG ĐƯỜNG ÂM NƯỚC)
# ==============================================================================


def sanitize_tile_glb(glb_path: pathlib.Path, expected_bounds: dict) -> dict[str, int]:
    """
    Sửa triệt để 2 lỗi hình học phổ biến trên các ô 2x2km TP.HCM ngay trong binary GLB:
      1) Gỡ bỏ đỉnh địa hình mồ côi / tam giác rác nằm ngoài biên ô (vd: idx=4225 tại x_min-6m
         trên 6 ô Ring 1 và tam giác rác trên T_E00_S01), đảm bảo lưới địa hình đúng biên 0.000m.
      2) Nâng các đỉnh đường ven sông/kênh (ROAD_METRO) bị tụt dưới mực nước sông Sài Gòn (+0.40m)
         hoặc đâm xuống dưới mặt địa hình gây Z-fighting tam giác đen, kẹp sạch >= max(DTM+0.24, 0.72m).
    """
    try:
        import numpy as np
    except ImportError:
        return {"terrain_oob_fixed": 0, "roads_lifted": 0}

    raw = bytearray(glb_path.read_bytes())
    if len(raw) < 28 or raw[:4] != b"glTF":
        return {"terrain_oob_fixed": 0, "roads_lifted": 0}
    jlen = struct.unpack_from("<I", raw, 12)[0]
    g = json.loads(raw[20 : 20 + jlen].decode("utf-8"))
    bo = 28 + jlen
    accs = g.get("accessors", [])
    bvs = g.get("bufferViews", [])

    x0, x1 = float(expected_bounds["x_min"]), float(expected_bounds["x_max"])
    z0, z1 = float(expected_bounds["z_min"]), float(expected_bounds["z_max"])
    step_x = (x1 - x0) / 64.0
    step_z = (z1 - z0) / 64.0

    modified = False
    terrain_oob_fixed = 0
    roads_lifted = 0
    t_grid = np.full((65, 65), np.nan, dtype=np.float64)

    # Pass 1: Đọc & dọn lưới địa hình (TERRAIN)
    for m in g.get("meshes", []):
        mn = str(m.get("name", "")).upper()
        if "TERRAIN" not in mn:
            continue
        for pr in m.get("primitives", []):
            if "KHR_draco_mesh_compression" in (pr.get("extensions") or {}):
                continue
            pi = pr.get("attributes", {}).get("POSITION")
            if pi is None:
                continue
            pa = accs[pi]
            pbv = bvs[pa["bufferView"]]
            poff = bo + pbv.get("byteOffset", 0) + pa.get("byteOffset", 0)
            pos = np.frombuffer(raw, dtype="<f4", count=pa["count"] * 3, offset=poff).reshape(-1, 3).copy()

            oob = (pos[:, 0] < x0 - 0.1) | (pos[:, 0] > x1 + 0.1) | (pos[:, 2] < z0 - 0.1) | (pos[:, 2] > z1 + 0.1)
            in_pts = pos[~oob]
            for vx, vy, vz in in_pts:
                ix = int(round((vx - x0) / step_x))
                iz = int(round((vz - z0) / step_z))
                if 0 <= ix < 65 and 0 <= iz < 65:
                    t_grid[iz, ix] = vy

            if np.any(oob):
                terrain_oob_fixed += int(np.sum(oob))
                # Suy biến các tam giác tham chiếu tới đỉnh OOB và kẹp đỉnh OOB về góc hợp lệ
                if "indices" in pr:
                    ia = accs[pr["indices"]]
                    ibv = bvs[ia["bufferView"]]
                    ioff = bo + ibv.get("byteOffset", 0) + ia.get("byteOffset", 0)
                    dt = "<u4" if ia["componentType"] == 5125 else "<u2"
                    tris = np.frombuffer(raw, dtype=dt, count=ia["count"], offset=ioff).reshape(-1, 3).copy()
                    bad_t = oob[tris[:, 0]] | oob[tris[:, 1]] | oob[tris[:, 2]]
                    if np.any(bad_t):
                        tris[bad_t, 1] = tris[bad_t, 0]
                        tris[bad_t, 2] = tris[bad_t, 0]
                        raw[ioff : ioff + tris.size * (4 if dt == "<u4" else 2)] = tris.tobytes()
                # Kẹp tọa độ đỉnh mồ côi vào mép hợp lệ gần nhất để bbox glTF sạch đúng [x0..x1, z0..z1]
                cx = np.clip(pos[oob, 0], x0, x1)
                cz = np.clip(pos[oob, 2], z0, z1)
                ix_c = np.clip(np.round((cx - x0) / step_x).astype(int), 0, 64)
                iz_c = np.clip(np.round((cz - z0) / step_z).astype(int), 0, 64)
                cy = np.where(np.isnan(t_grid[iz_c, ix_c]), float(np.nanmedian(t_grid)), t_grid[iz_c, ix_c])
                pos[oob, 0] = cx
                pos[oob, 1] = cy
                pos[oob, 2] = cz
                pa["min"] = [float(v) for v in pos.min(axis=0)]
                pa["max"] = [float(v) for v in pos.max(axis=0)]
                raw[poff : poff + pos.size * 4] = pos.tobytes()
                modified = True

    if np.isnan(t_grid).all():
        return {"terrain_oob_fixed": terrain_oob_fixed, "roads_lifted": 0}
    if np.isnan(t_grid).any():
        t_grid = np.nan_to_num(t_grid, nan=float(np.nanmedian(t_grid)))

    def sample_t(xq: np.ndarray, zq: np.ndarray) -> np.ndarray:
        fx = np.clip((xq - x0) / step_x, 0.0, 63.9999)
        fz = np.clip((zq - z0) / step_z, 0.0, 63.9999)
        ix0 = np.floor(fx).astype(int)
        iz0 = np.floor(fz).astype(int)
        tx = fx - ix0
        tz = fz - iz0
        return (1.0 - tz) * ((1.0 - tx) * t_grid[iz0, ix0] + tx * t_grid[iz0, ix0 + 1]) + tz * (
            (1.0 - tx) * t_grid[iz0 + 1, ix0] + tx * t_grid[iz0 + 1, ix0 + 1]
        )

    # Pass 2: Nâng đỉnh đường ROAD_METRO bị chìm dưới mặt nước (+0.40m) hoặc cắt xuyên địa hình
    for m in g.get("meshes", []):
        mn = str(m.get("name", "")).upper()
        if "ROAD" not in mn and "METRO" not in mn:
            continue
        for pr in m.get("primitives", []):
            if "KHR_draco_mesh_compression" in (pr.get("extensions") or {}):
                continue
            pi = pr.get("attributes", {}).get("POSITION")
            if pi is None:
                continue
            pa = accs[pi]
            pbv = bvs[pa["bufferView"]]
            poff = bo + pbv.get("byteOffset", 0) + pa.get("byteOffset", 0)
            pos = np.frombuffer(raw, dtype="<f4", count=pa["count"] * 3, offset=poff).reshape(-1, 3).copy()
            ty = sample_t(pos[:, 0], pos[:, 2])
            # Mực sàn đường tối thiểu: trên địa hình +0.26m và trên mặt nước sông Sài Gòn (+0.74m)
            floor_y = np.maximum(ty + 0.26, 0.74).astype(np.float32)
            need_lift = pos[:, 1] < floor_y - 0.01
            if np.any(need_lift):
                roads_lifted += int(np.sum(need_lift))
                pos[need_lift, 1] = floor_y[need_lift]
                pa["min"] = [float(v) for v in pos.min(axis=0)]
                pa["max"] = [float(v) for v in pos.max(axis=0)]
                raw[poff : poff + pos.size * 4] = pos.tobytes()
                modified = True

    if modified:
        bin_part = bytes(raw[bo:])
        new_j = _pad4_bytes(json.dumps(g, separators=(",", ":")).encode("utf-8"), b" ")
        total_len = 12 + 8 + len(new_j) + 8 + len(bin_part)
        out = (
            struct.pack("<4sII", b"glTF", 2, total_len)
            + struct.pack("<II", len(new_j), 0x4E4F534A)
            + new_j
            + struct.pack("<II", len(bin_part), 0x004E4942)
            + bin_part
        )
        glb_path.write_bytes(out)

    return {"terrain_oob_fixed": terrain_oob_fixed, "roads_lifted": roads_lifted}


def sanitize_microblock_glb(glb_path: pathlib.Path) -> dict[str, int]:
    """
    Sửa triệt để lỗi ngược chiều tam giác (inverted CW winding vs outward vertex normals)
    trên các LOD3 Microblock (vd: BLDG_* bị xuyên thấu trên C0_R1, ROAD_METRO bị backface-cull
    100% trên C1_R0 / C1_R3 / C3_R1). Hoán đổi cặp chỉ số (i1, i2) cho mọi tam giác có
    dot(cross(v1-v0, v2-v0), avg_normal) < 0 mà vẫn giữ nguyên kích thước nhị phân GLB.
    """
    try:
        import numpy as np
    except ImportError:
        return {"flipped_tris": 0}

    raw = bytearray(glb_path.read_bytes())
    if len(raw) < 28 or raw[:4] != b"glTF":
        return {"flipped_tris": 0}
    jlen = struct.unpack_from("<I", raw, 12)[0]
    g = json.loads(raw[20 : 20 + jlen].decode("utf-8"))
    bo = 28 + jlen
    accs = g.get("accessors", [])
    bvs = g.get("bufferViews", [])
    ctype_map = {5121: np.uint8, 5123: np.uint16, 5125: np.uint32}

    flipped_tris = 0
    for m in g.get("meshes", []):
        for pr in m.get("primitives", []):
            if "KHR_draco_mesh_compression" in (pr.get("extensions") or {}):
                continue
            attrs = pr.get("attributes", {})
            if "POSITION" not in attrs or "NORMAL" not in attrs or "indices" not in pr:
                continue
            pa = accs[attrs["POSITION"]]
            na = accs[attrs["NORMAL"]]
            ia = accs[pr["indices"]]
            if pa.get("componentType") != 5126 or na.get("componentType") != 5126:
                continue
            idtype = ctype_map.get(ia.get("componentType"))
            if idtype is None:
                continue

            pbv = bvs[pa["bufferView"]]
            nbv = bvs[na["bufferView"]]
            ibv = bvs[ia["bufferView"]]
            poff = bo + pbv.get("byteOffset", 0) + pa.get("byteOffset", 0)
            noff = bo + nbv.get("byteOffset", 0) + na.get("byteOffset", 0)
            ioff = bo + ibv.get("byteOffset", 0) + ia.get("byteOffset", 0)

            pos = np.frombuffer(raw, dtype="<f4", count=pa["count"] * 3, offset=poff).reshape(-1, 3).astype(np.float64)
            nrm = np.frombuffer(raw, dtype="<f4", count=na["count"] * 3, offset=noff).reshape(-1, 3).astype(np.float64)
            icount = (ia["count"] // 3) * 3
            idx_view = np.frombuffer(raw, dtype=idtype, count=icount, offset=ioff).reshape(-1, 3)

            i0, i1, i2 = idx_view[:, 0], idx_view[:, 1], idx_view[:, 2]
            fn = np.cross(pos[i1] - pos[i0], pos[i2] - pos[i0])
            an = (nrm[i0] + nrm[i1] + nrm[i2]) / 3.0
            dots = np.sum(fn * an, axis=1)
            bad = dots < -1e-7
            n_bad = int(np.sum(bad))
            if n_bad > 0:
                tmp = idx_view[bad, 1].copy()
                idx_view[bad, 1] = idx_view[bad, 2]
                idx_view[bad, 2] = tmp
                flipped_tris += n_bad

    if flipped_tris > 0:
        glb_path.write_bytes(bytes(raw))
    return {"flipped_tris": flipped_tris}


def _sample_local_terrain_elevation(x: float, z: float, tile_specs: dict[str, dict], grid_cache: dict) -> float | None:
    try:
        import numpy as np
    except ImportError:
        return None
    ix = int(round(x / 2000.0))
    iz = int(round(z / 2000.0))
    tid = f"T_{'W' if ix < 0 else 'E'}{abs(ix):02d}_{'N' if iz < 0 else 'S'}{abs(iz):02d}"
    spec = tile_specs.get(tid)
    if not spec:
        return None
    if tid not in grid_cache:
        glb_p = ASSETS_TILES_DIR / f"{tid}.glb"
        if not glb_p.exists():
            grid_cache[tid] = None
            return None
        parsed = _parse_glb_header_and_json(glb_p)
        if parsed is None:
            grid_cache[tid] = None
            return None
        raw, g, bo = parsed
        accs, bvs = g.get("accessors", []), g.get("bufferViews", [])
        b = spec["bounds"]
        x0, x1, z0, z1 = b["x_min"], b["x_max"], b["z_min"], b["z_max"]
        grid = np.full((65, 65), np.nan, dtype=np.float64)
        for m in g.get("meshes", []):
            if "TERRAIN" in str(m.get("name", "")).upper():
                pi = m["primitives"][0]["attributes"]["POSITION"]
                pa = accs[pi]
                bv = bvs[pa["bufferView"]]
                pts = np.frombuffer(
                    raw, dtype="<f4", count=pa["count"] * 3, offset=bo + bv.get("byteOffset", 0) + pa.get("byteOffset", 0)
                ).reshape(-1, 3)
                for vx, vy, vz in pts:
                    if x0 - 0.5 <= vx <= x1 + 0.5 and z0 - 0.5 <= vz <= z1 + 0.5:
                        gix = int(round((vx - x0) / ((x1 - x0) / 64.0)))
                        giz = int(round((vz - z0) / ((z1 - z0) / 64.0)))
                        if 0 <= gix < 65 and 0 <= giz < 65:
                            grid[giz, gix] = vy
                break
        if np.isnan(grid).all():
            grid_cache[tid] = None
            return None
        if np.isnan(grid).any():
            grid = np.nan_to_num(grid, nan=float(np.nanmedian(grid)))
        grid_cache[tid] = (b, grid, float(np.median(grid)))

    entry = grid_cache.get(tid)
    if entry is None:
        return None
    b, grid, _ = entry
    fx = max(0.0, min(63.9999, (x - b["x_min"]) / ((b["x_max"] - b["x_min"]) / 64.0)))
    fz = max(0.0, min(63.9999, (z - b["z_min"]) / ((b["z_max"] - b["z_min"]) / 64.0)))
    ix0, iz0 = int(fx), int(fz)
    tx, tz = fx - ix0, fz - iz0
    return float(
        (1.0 - tz) * ((1.0 - tx) * grid[iz0, ix0] + tx * grid[iz0, ix0 + 1])
        + tz * ((1.0 - tx) * grid[iz0 + 1, ix0] + tx * grid[iz0 + 1, ix0 + 1])
    )


def _read_tile_median_y(glb_p: pathlib.Path) -> float:
    parsed = _parse_glb_header_and_json(glb_p)
    if parsed is None:
        return 3.0
    raw, g, bo = parsed
    accs = g.get("accessors", [])
    for m in g.get("meshes", []):
        if "TERRAIN" in str(m.get("name", "")).upper():
            pi = m["primitives"][0]["attributes"].get("POSITION")
            if pi is not None and "min" in accs[pi] and "max" in accs[pi]:
                lo_y = max(0.0, float(accs[pi]["min"][1]))
                hi_y = float(accs[pi]["max"][1])
                return round(0.5 * (lo_y + hi_y), 2)
    return 3.0


def _load_contracts_local() -> tuple[dict, dict, dict, dict, dict, dict]:
    contract = (
        json.loads((CONTRACTS_DIR / "GRID_CONTRACT.json").read_text(encoding="utf-8"))
        if (CONTRACTS_DIR / "GRID_CONTRACT.json").exists()
        else {}
    )
    contract_r2 = (
        json.loads((CONTRACTS_DIR / "GRID_CONTRACT_R2.json").read_text(encoding="utf-8"))
        if (CONTRACTS_DIR / "GRID_CONTRACT_R2.json").exists()
        else {}
    )
    contract_r3 = (
        json.loads((CONTRACTS_DIR / "GRID_CONTRACT_R3.json").read_text(encoding="utf-8"))
        if (CONTRACTS_DIR / "GRID_CONTRACT_R3.json").exists()
        else {}
    )
    lm_registry = (
        json.loads((CONTRACTS_DIR / "LANDMARKS_MASTER_REGISTRY.json").read_text(encoding="utf-8"))
        if (CONTRACTS_DIR / "LANDMARKS_MASTER_REGISTRY.json").exists()
        else {}
    )
    lod3_contract = (
        json.loads((CONTRACTS_DIR / "LOD3_PBR_HERO_CONTRACT.json").read_text(encoding="utf-8"))
        if (CONTRACTS_DIR / "LOD3_PBR_HERO_CONTRACT.json").exists()
        else {}
    )
    task_board = (
        json.loads((STATE_DIR / "TASK_BOARD.json").read_text(encoding="utf-8"))
        if (STATE_DIR / "TASK_BOARD.json").exists()
        else {}
    )
    return contract, contract_r2, contract_r3, lm_registry, lod3_contract, task_board


def _build_merged_tile_specs(contract: dict, contract_r2: dict, contract_r3: dict) -> dict[str, dict]:
    merged_specs: dict[str, dict] = {}
    seam_r2 = contract_r2.get("seam_authority_ring2", {})
    seam_r3 = contract_r3.get("seam_authority_ring3", {})

    for item in contract.get("ring1_gis_summary", []):
        tid = item["tile_id"]
        cx, cz = item["ix"] * 2000.0, item["iz"] * 2000.0
        merged_specs[tid] = {
            "tile_id": tid,
            "ring": "RING_1",
            "ix": item["ix"],
            "iz": item["iz"],
            "tile_size_m": 2000.0,
            "center_x": cx,
            "center_z": cz,
            "bounds": {"x_min": cx - 1000.0, "x_max": cx + 1000.0, "z_min": cz - 1000.0, "z_max": cz + 1000.0},
            "buildings_gis": item.get("buildings", 0),
            "roads_gis": item.get("roads", 0),
            "water_polys": item.get("water_polys", 0),
        }

    for item in contract_r2.get("ring2_summary", []):
        tid = item["tile_id"]
        if tid in merged_specs:
            continue
        sinfo = seam_r2.get(tid, {})
        b = sinfo.get("bounds_m") or {
            "x_min": item["ix"] * 2000.0 - 1000.0,
            "x_max": item["ix"] * 2000.0 + 1000.0,
            "z_min": item["iz"] * 2000.0 - 1000.0,
            "z_max": item["iz"] * 2000.0 + 1000.0,
        }
        cx, cz = 0.5 * (b["x_min"] + b["x_max"]), 0.5 * (b["z_min"] + b["z_max"])
        merged_specs[tid] = {
            "tile_id": tid,
            "ring": "RING_2",
            "ix": item["ix"],
            "iz": item["iz"],
            "tile_size_m": 2000.0,
            "center_x": cx,
            "center_z": cz,
            "bounds": b,
            "buildings_gis": item.get("buildings", 0),
            "roads_gis": item.get("roads", 0),
            "water_polys": item.get("water_polys", 0),
        }

    for item in contract_r3.get("ring3_summary", []):
        tid = item["tile_id"]
        if tid in merged_specs:
            continue
        sinfo = seam_r3.get(tid, {})
        tsize = float(item.get("tile_size_m") or sinfo.get("tile_size_m") or 4000.0)
        b = item.get("bounds_m") or sinfo.get("bounds_m") or {
            "x_min": item["center_x"] - tsize * 0.5,
            "x_max": item["center_x"] + tsize * 0.5,
            "z_min": item["center_z"] - tsize * 0.5,
            "z_max": item["center_z"] + tsize * 0.5,
        }
        cx, cz = 0.5 * (b["x_min"] + b["x_max"]), 0.5 * (b["z_min"] + b["z_max"])
        merged_specs[tid] = {
            "tile_id": tid,
            "ring": "RING_3",
            "ix": item.get("ix", int(round(cx / 2000.0))),
            "iz": item.get("iz", int(round(cz / 2000.0))),
            "tile_size_m": tsize,
            "center_x": cx,
            "center_z": cz,
            "bounds": b,
            "buildings_gis": item.get("buildings", 0),
            "roads_gis": item.get("roads", 0),
            "water_polys": item.get("water_polys", 0),
        }

    # Fallback nếu chưa tải contracts: đọc danh sách tile từ api/world-index.json hiện có
    if not merged_specs and (API_DIR / "world-index.json").exists():
        old_wi = json.loads((API_DIR / "world-index.json").read_text(encoding="utf-8"))
        for t in old_wi.get("tiles", []):
            merged_specs[t["tile_id"]] = {
                k: t[k]
                for k in ("tile_id", "ring", "ix", "iz", "tile_size_m", "center_x", "center_z", "bounds", "buildings_gis", "roads_gis", "water_polys")
                if k in t
            }
    return merged_specs


def rebuild_world_index() -> dict:
    """Xây dựng lại api/world-index.json sạch khớp 100% với tệp thực tế trên đĩa."""
    contract, contract_r2, contract_r3, lm_registry, lod3_contract, task_board = _load_contracts_local()
    merged_specs = _build_merged_tile_specs(contract, contract_r2, contract_r3)

    tiles_out = []
    ready_count = 0
    ready_r1 = total_r1 = ready_r2 = total_r2 = ready_r3 = total_r3 = 0
    total_area_km2 = 0.0

    for tid in sorted(merged_specs.keys()):
        spec = merged_specs[tid]
        glb_p = ASSETS_TILES_DIR / f"{tid}.glb"
        scat_p = ASSETS_TILES_DIR / f"{tid}_scatter_trees.bin"
        qa_p = ASSETS_TILES_DIR / f"{tid}_qa_gate1.json"
        sat_p = ASSETS_GIS_DIR / f"{tid}_satellite.jpg"
        trf_p = ASSETS_TRAFFIC_DIR / f"TF_{tid}.glb"
        has_trf = trf_p.exists() and trf_p.stat().st_size > 28

        has_glb = glb_p.exists() and glb_p.stat().st_size > 28
        status = "ready" if has_glb else "pending"
        if has_glb:
            ready_count += 1

        rn = spec["ring"]
        if rn == "RING_1":
            total_r1 += 1
            ready_r1 += int(has_glb)
        elif rn == "RING_2":
            total_r2 += 1
            ready_r2 += int(has_glb)
        else:
            total_r3 += 1
            ready_r3 += int(has_glb)

        b = spec["bounds"]
        total_area_km2 += ((b["x_max"] - b["x_min"]) * (b["z_max"] - b["z_min"])) / 1_000_000.0
        qa_obj = None
        if qa_p.exists():
            try:
                qa_obj = json.loads(qa_p.read_text(encoding="utf-8"))
            except Exception:
                pass

        median_y = _read_tile_median_y(glb_p) if has_glb else 3.0
        tiles_out.append(
            {
                **spec,
                "median_y": median_y,
                "glb_url": f"./assets/tiles/{tid}.glb" if has_glb else None,
                "glb_bytes": glb_p.stat().st_size if has_glb else 0,
                "scatter_url": f"./assets/tiles/{tid}_scatter_trees.bin" if scat_p.exists() else None,
                "scatter_bytes": scat_p.stat().st_size if scat_p.exists() else 0,
                "qa_gate1": qa_obj,
                "satellite_url": f"./assets/gis/{tid}_satellite.jpg" if sat_p.exists() else None,
                "traffic_url": f"./assets/traffic/TF_{tid}.glb" if has_trf else None,
                "traffic_bytes": trf_p.stat().st_size if has_trf else 0,
                "status": status,
                "worker_id": None,
            }
        )

    # Microblocks LOD3 Q1 (500x500m) khớp 100% tệp thực tế trong assets/microblocks/
    microblock_specs = {
        b["block_id"]: b
        for b in lod3_contract.get("lod3_cbd_microblocks_T_E00_S00", {}).get("blocks", [])
    }
    microblocks_out = []
    if ASSETS_MICROBLOCKS_DIR.exists():
        for mp in sorted(ASSETS_MICROBLOCKS_DIR.glob("M_*.glb")):
            bid = mp.stem
            mspec = microblock_specs.get(bid)
            if mspec:
                b = mspec["bounds_m"]
                focus = mspec.get("district_focus", bid)
            else:
                # Suy luận bounds 500x500m từ ô cha bất kỳ trong toàn thành phố (hỗ trợ nâng cấp LOD3 dần toàn TP.HCM!)
                m = re.match(r"M_([EW]\d{2}_[NS]\d{2})_C(\d+)_R(\d+)", bid)
                if not m:
                    continue
                parent_tid_inferred = "T_" + m.group(1)
                col, row = int(m.group(2)), int(m.group(3))
                parent_spec = merged_specs.get(parent_tid_inferred)
                if parent_spec and "bounds" in parent_spec:
                    px0 = float(parent_spec["bounds"]["x_min"])
                    pz0 = float(parent_spec["bounds"]["z_min"])
                else:
                    px0, pz0 = -1000.0, -1000.0
                b = {
                    "x_min": px0 + col * 500.0,
                    "x_max": px0 + (col + 1) * 500.0,
                    "z_min": pz0 + row * 500.0,
                    "z_max": pz0 + (row + 1) * 500.0,
                }
                focus = parent_spec.get("district", bid) if parent_spec else bid
            parent_tid = "T_" + "_".join(bid.split("_")[1:3])
            microblocks_out.append(
                {
                    "block_id": bid,
                    "parent_tile_id": parent_tid,
                    "district_focus": focus,
                    "bounds": b,
                    "center_x": 0.5 * (b["x_min"] + b["x_max"]),
                    "center_z": 0.5 * (b["z_min"] + b["z_max"]),
                    "glb_url": f"./assets/microblocks/{mp.name}",
                    "glb_bytes": mp.stat().st_size,
                }
            )

    # Landmarks (gộp Master Registry + căn chỉnh cao độ chuẩn DTM cho công trình bị lệch > 2m)
    lm_assets_map = {
        p.stem: {"name": p.name, "url": f"./assets/landmarks/{p.name}", "size": p.stat().st_size}
        for p in sorted(ASSETS_LANDMARKS_DIR.glob("*.glb"))
        if p.stem not in IGNORED_LANDMARK_IDS
    }
    combined_landmarks = []
    seen_lm = set()
    grid_cache: dict = {}

    sources = [
        (lm_registry.get("landmarks", []), "WAVE_2"),
        (contract.get("landmark_world_anchors_ring1", []), "RING_1"),
        (contract_r2.get("landmark_world_anchors_ring2", []), "RING_2"),
        (contract_r3.get("landmark_world_anchors_ring3", []), "RING_3"),
    ]
    if not any(s[0] for s in sources) and (API_DIR / "world-index.json").exists():
        old_wi = json.loads((API_DIR / "world-index.json").read_text(encoding="utf-8"))
        sources = [(old_wi.get("landmarks", []), "WAVE_2")]

    for src_list, def_ring in sources:
        for lm in src_list:
            lid = lm.get("id")
            if not lid or lid in seen_lm or lid not in lm_assets_map:
                continue
            seen_lm.add(lid)
            x = float(lm["x"])
            z = float(lm["z"])
            gy = float(lm.get("ground_y", 4.0))
            po = float(lm.get("plinth_offset", -0.4))
            is_bridge = lid.startswith("cau_") or "bridge" in lid
            if not is_bridge and lid not in MULTI_KM_CLUSTER_IDS:
                ty = _sample_local_terrain_elevation(x, z, merged_specs, grid_cache)
                if ty is not None and abs(gy - ty) > 2.0:
                    gy = round(ty, 3)

            entry = {
                "id": lid,
                "name": lm.get("name", lid),
                "ring": lm.get("ring", def_ring),
                "tile_id": lm.get("tile_id", "T_E00_S00"),
                "x": x,
                "z": z,
                "ground_y": gy,
                "plinth_offset": po,
                "height_m": float(lm.get("height_m", 35.0)),
                "cutout_radius_m": float(lm.get("cutout_radius_m", 0.0)),
                "rotation_y": float(lm.get("rotation_y", 0.0) or 0.0),
                "scale_xz": float(lm.get("scale_xz", 1.0) or 1.0),
            }
            if isinstance(lm.get("obb_cutout"), list) and len(lm["obb_cutout"]) >= 3:
                entry["obb_cutout"] = lm["obb_cutout"]
            combined_landmarks.append(entry)

    lm_assets = [lm_assets_map[k] for k in sorted(lm_assets_map.keys())]

    r12_tiles = [t for t in tiles_out if t["ring"] in ("RING_1", "RING_2")]
    grid_bounds = {
        "ix_min": min((t["ix"] for t in r12_tiles), default=-5),
        "ix_max": max((t["ix"] for t in r12_tiles), default=7),
        "iz_min": min((t["iz"] for t in r12_tiles), default=-5),
        "iz_max": max((t["iz"] for t in r12_tiles), default=5),
        "world_x_min": min((t["bounds"]["x_min"] for t in tiles_out), default=-11000.0),
        "world_x_max": max((t["bounds"]["x_max"] for t in tiles_out), default=15000.0),
        "world_z_min": min((t["bounds"]["z_min"] for t in tiles_out), default=-11000.0),
        "world_z_max": max((t["bounds"]["z_max"] for t in tiles_out), default=11000.0),
    }

    world_index = {
        "project": "HCMC_3D_DIGITAL_TWIN",
        "viewer_engine_version": "5.0.0-pbr-lod3-verified",
        "generated_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "origin": contract.get("coordinate_reference_system", {}),
        "grid_bounds": grid_bounds,
        "landmarks": combined_landmarks,
        "landmarks_assets": lm_assets,
        "microblocks": microblocks_out,
        "tiles": tiles_out,
        "stats": {
            "total_tiles": len(tiles_out),
            "total_ring1_tiles": total_r1,
            "ready_ring1_tiles": ready_r1,
            "total_ring2_tiles": total_r2,
            "ready_ring2_tiles": ready_r2,
            "total_ring3_tiles": total_r3,
            "ready_ring3_tiles": ready_r3,
            "ready_tiles": ready_count,
            "locked_tiles": 0,
            "total_area_km2": round(total_area_km2, 1),
            "landmarks_count": len(lm_assets),
            "microblocks_count": len(microblocks_out),
            "traffic_tiles_count": sum(1 for t in tiles_out if t.get("traffic_url")),
            "total_tasks": len(task_board.get("tasks", [])),
        },
    }
    API_DIR.mkdir(parents=True, exist_ok=True)
    (API_DIR / "world-index.json").write_text(json.dumps(world_index, ensure_ascii=False, indent=2), encoding="utf-8")
    return world_index


def append_step_summary(lines: list[str]) -> None:
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    parser = argparse.ArgumentParser(description="Đồng bộ & kiểm định tài nguyên 3D TP.HCM từ Google Drive")
    parser.add_argument("--dry-run", action="store_true", help="Chỉ đối chiếu & báo cáo khác biệt, không tải hay ghi đè file")
    parser.add_argument("--init-baseline", action="store_true", help="Ghi nhận trạng thái hiện có trên đĩa vào drive_state.json")
    parser.add_argument("--push", action="store_true", help="Tự động commit & push lên nhánh main sau khi đồng bộ")
    parser.add_argument("--sync-viewer", action="store_true", help="Cho phép đồng bộ HTML/CSS/JS từ Drive (mặc định TẮT để bảo vệ viewer)")
    parser.add_argument("--no-prune", action="store_true", help="Không dọn tệp cũ bị phủ")
    parser.add_argument("--rebuild-index-only", action="store_true", help="Chỉ xây dựng lại api/world-index.json từ thư mục assets cục bộ")
    parser.add_argument("--sanitize-all-tiles", action="store_true", help="Chuẩn hóa hình học (đỉnh địa hình OOB + đường âm nước + winding) toàn bộ ô & microblock")
    parser.add_argument("--audit-pbr", action="store_true", help="Kiểm định phổ FFT 2D chống map caro trên kho texture assets/pbr/")
    parser.add_argument("--local-drive", default="", help="Đường dẫn thư mục HCMC_3D_DIGITAL_TWIN cục bộ (Google Drive for Desktop)")
    parser.add_argument("--folders", default="", help="Chỉ đồng bộ nhóm chỉ định (tiles,landmarks,microblocks,gis,contracts,archetypes)")
    parser.add_argument("--sync-mode", choices=["web_curated", "full"], default="web_curated")
    args = parser.parse_args()

    for d in (
        ASSETS_TILES_DIR,
        ASSETS_GIS_DIR,
        ASSETS_LANDMARKS_DIR,
        ASSETS_MICROBLOCKS_DIR,
        ASSETS_PBR_DIR,
        ASSETS_ARCH_DIR,
        API_DIR,
        STATE_DIR,
        CONTRACTS_DIR,
    ):
        d.mkdir(parents=True, exist_ok=True)

    if args.audit_pbr:
        pbr_issues = audit_shared_pbr_textures()
        if pbr_issues:
            for iss in pbr_issues:
                print(f"[HCMC PBR AUDIT FAIL] {iss}", flush=True)
            return 1
        print("[HCMC PBR AUDIT OK] All shared roof PBR textures passed 2D FFT anti-checkerboard check.", flush=True)
        if not (args.sanitize_all_tiles or args.rebuild_index_only or args.dry_run or args.push):
            return 0

    if args.sanitize_all_tiles:
        contract, contract_r2, contract_r3, _, _, _ = _load_contracts_local()
        specs = _build_merged_tile_specs(contract, contract_r2, contract_r3)
        tot_oob = tot_rd = fixed_tiles = 0
        for p in sorted(ASSETS_TILES_DIR.glob("*.glb")):
            sp = specs.get(p.stem)
            if not sp:
                continue
            res = sanitize_tile_glb(p, sp["bounds"])
            if res["terrain_oob_fixed"] or res["roads_lifted"]:
                fixed_tiles += 1
                tot_oob += res["terrain_oob_fixed"]
                tot_rd += res["roads_lifted"]
        print(
            f"[HCMC SANITIZE] Fixed {fixed_tiles} tiles | terrain OOB verts fixed={tot_oob} | road verts lifted={tot_rd}",
            flush=True,
        )
        fixed_mbs = 0
        tot_flipped = 0
        if ASSETS_MICROBLOCKS_DIR.exists():
            for p in sorted(ASSETS_MICROBLOCKS_DIR.glob("*.glb")):
                mres = sanitize_microblock_glb(p)
                if mres["flipped_tris"]:
                    fixed_mbs += 1
                    tot_flipped += mres["flipped_tris"]
        print(
            f"[HCMC SANITIZE] Fixed {fixed_mbs} microblocks | inverted triangles corrected={tot_flipped}",
            flush=True,
        )

    if args.rebuild_index_only:
        sync_phase4_landmark_manifests(
            ROOT / "state" / "p4_manifests",
            ROOT / "state" / "contracts" / "LANDMARKS_MASTER_REGISTRY.json",
            ASSETS_LANDMARKS_DIR,
        )
        wi = rebuild_world_index()
        s = wi["stats"]
        print(
            f"[HCMC SYNC] Rebuilt api/world-index.json: tiles={s['ready_tiles']}/{s['total_tiles']} "
            f"(R1={s['ready_ring1_tiles']}/{s['total_ring1_tiles']}, R2={s['ready_ring2_tiles']}/{s['total_ring2_tiles']}) "
            f"| landmarks={s['landmarks_count']} | microblocks={s['microblocks_count']}",
            flush=True,
        )
        return 0

    try:
        client = DriveClient(local_drive_root=args.local_drive)
    except RuntimeError as exc:
        print(f"[HCMC SYNC] Bỏ qua: {exc}", flush=True)
        append_step_summary([f"### HCMC 3D Sync — Bỏ qua do thiếu xác thực Drive\n- {exc}"])
        return 1 if os.environ.get("REQUIRE_DRIVE_AUTH") == "1" else 0

    only_groups = {s.strip().lower() for s in args.folders.split(",") if s.strip()}
    old_state = json.loads(STATE_FILE.read_text(encoding="utf-8")) if STATE_FILE.exists() else {}
    new_state = dict(old_state)

    # Quét song song các thư mục chuẩn trên Google Drive
    scan_jobs: dict[str, tuple[str, tuple[str, ...], int]] = {}
    if not only_groups or "contracts" in only_groups:
        scan_jobs["architecture"] = (DRIVE_FOLDERS["architecture"], (".json",), 0)
        scan_jobs["00_STATE"] = (DRIVE_FOLDERS["00_STATE"], (".json",), 0)
    if not only_groups or "tiles" in only_groups:
        scan_jobs["ring1_tiles"] = (DRIVE_FOLDERS["ring1_tiles"], (".glb", ".bin", ".json"), 1)
        scan_jobs["ring1_v3_tiles"] = (DRIVE_FOLDERS["ring1_v3_tiles"], (".glb", ".bin", ".json"), 0)
        scan_jobs["ring2_tiles"] = (DRIVE_FOLDERS["ring2_tiles"], (".glb", ".bin", ".json"), 0)
    if not only_groups or "landmarks" in only_groups:
        scan_jobs["landmarks"] = (DRIVE_FOLDERS["landmarks"], (".glb", ".json"), 2)
    if not only_groups or "microblocks" in only_groups:
        scan_jobs["lod3_microblocks_q1"] = (DRIVE_FOLDERS["lod3_microblocks_q1"], (".glb",), 0)
    if not only_groups or "gis" in only_groups:
        scan_jobs["gis_tiles"] = (DRIVE_FOLDERS["gis_tiles"], (".jpg",), 0)
    if not only_groups or "archetypes" in only_groups:
        scan_jobs["saigon_archetypes"] = (DRIVE_FOLDERS["saigon_archetypes"], (".glb",), 1)

    folder_cache: dict[str, dict[str, dict]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        futs = {
            name: ex.submit(client.list_files_recursive, fid, exts, depth)
            for name, (fid, exts, depth) in scan_jobs.items()
        }
        for name, fut in futs.items():
            folder_cache[name] = fut.result()

    # Tập hợp đích đồng bộ (targets: rel_path -> drive item) + danh sách shadowed
    targets: dict[str, dict] = {}
    shadowed_count = 0

    # 1. Contracts & TASK_BOARD
    for fn, it in folder_cache.get("architecture", {}).items():
        if fn in ("GRID_CONTRACT.json", "GRID_CONTRACT_R2.json", "GRID_CONTRACT_R3.json", "LOD3_PBR_HERO_CONTRACT.json"):
            targets[f"state/contracts/{fn}"] = it
        elif fn == "LANDMARKS_MASTER_REGISTRY.json" and not (ROOT / "state/contracts/LANDMARKS_MASTER_REGISTRY.json").exists():
            targets[f"state/contracts/{fn}"] = it
    if "TASK_BOARD.json" in folder_cache.get("00_STATE", {}):
        targets["state/TASK_BOARD.json"] = folder_cache["00_STATE"]["TASK_BOARD.json"]

    # 2. Ring 1 Tiles (ưu tiên ring1_v3 cho các ô đã kiểm định cải thiện, chống lùi chất lượng) + Ring 2 Tiles
    r1_v3_raw = folder_cache.get("ring1_v3_tiles", {})
    r1_v3_map: dict[str, dict] = {}
    for fn, it in r1_v3_raw.items():
        if fn.endswith("_v3.glb"):
            r1_v3_map[fn.replace("_v3.glb", ".glb")] = it
        elif fn.endswith("_v3_trees.bin"):
            r1_v3_map[fn.replace("_v3_trees.bin", "_scatter_trees.bin")] = it

    for fn, it in folder_cache.get("ring1_tiles", {}).items():
        if not (fn.endswith(".glb") or fn.endswith("_scatter_trees.bin") or fn.endswith("_qa_gate1.json")):
            continue
        m = TILE_ID_RE.search(fn)
        tid = m.group(1) if m else ""
        if tid in RING1_V3_PREFERRED_TIDS and fn in r1_v3_map:
            targets[f"assets/tiles/{fn}"] = r1_v3_map[fn]
            shadowed_count += 1
        else:
            targets[f"assets/tiles/{fn}"] = it
    # Đảm bảo bất kỳ file V3 ưu tiên nào không có trong ring1_tiles vẫn được lấy
    for fn, it in r1_v3_map.items():
        m = TILE_ID_RE.search(fn)
        tid = m.group(1) if m else ""
        if tid in RING1_V3_PREFERRED_TIDS and f"assets/tiles/{fn}" not in targets:
            targets[f"assets/tiles/{fn}"] = it
        elif tid and tid not in RING1_V3_PREFERRED_TIDS:
            shadowed_count += 1

    for fn, it in folder_cache.get("ring2_tiles", {}).items():
        if fn.endswith(".glb") or fn.endswith("_scatter_trees.bin") or fn.endswith("_qa_gate1.json"):
            targets[f"assets/tiles/{fn}"] = it

    # 3. Landmarks (toan bo 122+ cong trinh bieu tuong 3D; chuan hoa hau to P4 va bao ve cau + cum cat Phase 7)
    best_lm_items: dict[str, tuple[tuple[int, str, int], dict[str, Any]]] = {}
    best_lm_manifests: dict[str, tuple[tuple[int, int, str, int], dict[str, Any]]] = {}
    for fn, it in folder_cache.get("landmarks", {}).items():
        low = fn.lower()
        if low.endswith(".glb"):
            lid = canonical_landmark_id(fn)
            if not lid or lid in IGNORED_LANDMARK_IDS or is_protected_landmark(lid):
                continue
            score = (phase4_suffix_rank(fn), it.get("modifiedTime", ""), 1 if it.get("name", fn) == fn else 0)
            prev = best_lm_items.get(lid)
            if prev is None or score > prev[0]:
                best_lm_items[lid] = (score, it)
        elif low.endswith(".json"):
            stem = pathlib.Path(strip_dup(fn)).stem
            m_man = re.match(r"^(.+?)_manifest(?:_v(\d+))?$", stem)
            if not m_man:
                continue
            lid = canonical_landmark_id(m_man.group(1) + ".glb")
            if not lid or lid in IGNORED_LANDMARK_IDS or is_protected_landmark(lid):
                continue
            base_s = m_man.group(1)
            p_rank = 3 if base_s.endswith("_p4_v2_aligned") else (2 if base_s.endswith("_p4_1to1") else (1 if base_s.endswith("_p4_fixed") else 0))
            ver_num = int(m_man.group(2) or 1)
            m_score = (p_rank, ver_num, it.get("modifiedTime", ""), 1 if it.get("name", fn) == fn else 0)
            prev_m = best_lm_manifests.get(lid)
            if prev_m is None or m_score > prev_m[0]:
                best_lm_manifests[lid] = (m_score, it)
    for lid, (_, it) in sorted(best_lm_items.items()):
        targets[f"assets/landmarks/{lid}.glb"] = it
    for lid, (_, it) in sorted(best_lm_manifests.items()):
        if lid in best_lm_items:
            targets[f"state/p4_manifests/{lid}.json"] = it

    # 4. LOD3 Microblocks Quan 1 (500x500m PBR; strip _p4_fixed / _vN)
    best_mb_items: dict[str, tuple[tuple[int, str, int], dict[str, Any]]] = {}
    for fn, it in folder_cache.get("lod3_microblocks_q1", {}).items():
        if not fn.lower().endswith(".glb"):
            continue
        bid = canonical_microblock_id(fn)
        if not bid:
            continue
        score = (phase4_suffix_rank(fn), it.get("modifiedTime", ""), 1 if it.get("name", fn) == fn else 0)
        prev = best_mb_items.get(bid)
        if prev is None or score > prev[0]:
            best_mb_items[bid] = (score, it)
    for bid, (_, it) in sorted(best_mb_items.items()):
        targets[f"assets/microblocks/{bid}.glb"] = it

    # 5. Satellite JPGs
    for fn, it in folder_cache.get("gis_tiles", {}).items():
        if fn.endswith("_satellite.jpg"):
            targets[f"assets/gis/{fn}"] = it

    # 6. Saigon Tropical 3D Tree Prototypes (chỉ đồng bộ prototype dùng bởi viewer)
    if "saigon_trees_lod_prototypes.glb" in folder_cache.get("saigon_archetypes", {}):
        targets["assets/archetypes/saigon_trees_lod_prototypes.glb"] = folder_cache["saigon_archetypes"][
            "saigon_trees_lod_prototypes.glb"
        ]

    # Tính delta thay đổi giữa Drive và local GitHub
    changed: list[tuple[str, dict]] = []
    for rel_path, it in sorted(targets.items()):
        sig = {"id": it["id"], "modifiedTime": it.get("modifiedTime", ""), "size": str(it.get("size", ""))}
        old_sig = old_state.get(rel_path)
        local_file = ROOT / rel_path

        # Khớp nhanh theo dung lượng khi chạy lần đầu chưa có drive_state.json (tránh tải lại hàng trăm file giống hệt!)
        same_size_untracked = (
            old_sig is None
            and local_file.exists()
            and sig["size"].isdigit()
            and int(sig["size"]) > 0
            and local_file.stat().st_size == int(sig["size"])
        )
        # Khi chạy local_mount hoặc tài sản đã được nén Draco tối ưu tại chỗ (draco_optimized):
        # giữ nguyên old_sig (Drive ID thật + modifiedTime) nếu Drive không có bản mới hơn hoặc khác size nguồn Drive.
        preserve_existing = False
        if client.mode == "local_mount" and old_sig is not None and local_file.exists():
            old_sz = str(old_sig.get("size", ""))
            old_mt = str(old_sig.get("modifiedTime", ""))[:19]
            cur_mt = str(sig.get("modifiedTime", ""))[:19]
            if old_sz == sig["size"] and cur_mt <= old_mt:
                preserve_existing = True
            elif old_sig.get("draco_optimized") and old_sz == sig["size"]:
                preserve_existing = True
        elif old_sig is not None and old_sig.get("draco_optimized") and local_file.exists():
            if str(old_sig.get("size", "")) == sig["size"]:
                preserve_existing = True

        if preserve_existing:
            new_state[rel_path] = old_sig
            continue

        new_state[rel_path] = sig
        if args.init_baseline and local_file.exists():
            continue
        if same_size_untracked:
            continue
        if not local_file.exists() or (old_sig is not None and old_sig != sig):
            changed.append((rel_path, it))
        elif old_sig is None and local_file.exists() and sig["size"].isdigit() and local_file.stat().st_size != int(sig["size"]):
            changed.append((rel_path, it))

    print(
        f"[HCMC SYNC] Backend={client.mode} | Active targets={len(targets)} (shadowed/skipped={shadowed_count}) | Changed/new={len(changed)}",
        flush=True,
    )
    for rel_path, it in changed[:35]:
        sz_mb = int(it.get("size") or 0) / 1048576.0
        lp = ROOT / rel_path
        status_tag = "NEW" if not lp.exists() else f"UPD {lp.stat().st_size/1048576.0:.2f}->{sz_mb:.2f}MB"
        print(f"  -> [{status_tag}] {rel_path} ({it.get('modifiedTime', '')[:19]})", flush=True)
    if len(changed) > 35:
        print(f"  ... và {len(changed) - 35} tệp khác", flush=True)

    if args.dry_run:
        return 0

    # Tải trước các file contracts JSON nếu có thay đổi để validator có đủ bounds/registry chính xác!
    contract_changes = [(rp, it) for rp, it in changed if rp.startswith("state/")]
    asset_changes = [(rp, it) for rp, it in changed if not rp.startswith("state/")]

    applied: list[str] = []
    skipped: list[tuple[str, str]] = []

    for rel_path, it in contract_changes:
        dest = ROOT / rel_path
        with tempfile.TemporaryDirectory() as td:
            tmp_path = pathlib.Path(td) / dest.name
            client.download(it.get("local_path") or it["id"], tmp_path)
            json.loads(tmp_path.read_text(encoding="utf-8"))
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(tmp_path), str(dest))
            applied.append(rel_path)

    # Nạp hợp đồng chuẩn để kiểm định GLB
    contract, contract_r2, contract_r3, lm_registry, lod3_contract, _ = _load_contracts_local()
    tile_specs = _build_merged_tile_specs(contract, contract_r2, contract_r3)
    lm_reg_map = {l["id"]: l for l in lm_registry.get("landmarks", []) if l.get("id")}
    mb_bounds_map = {
        b["block_id"]: b["bounds_m"]
        for b in lod3_contract.get("lod3_cbd_microblocks_T_E00_S00", {}).get("blocks", [])
    }

    if asset_changes:
        def _download_and_validate(item: tuple[str, dict]) -> tuple[str, bool, str]:
            rel_path, it = item
            dest = ROOT / rel_path
            dl_ref = it.get("local_path") or it["id"]
            with tempfile.TemporaryDirectory() as td:
                tmp_path = pathlib.Path(td) / dest.name
                try:
                    client.download(dl_ref, tmp_path)
                except Exception as exc:
                    return rel_path, False, f"download failed: {exc}"

                if rel_path.endswith(".glb"):
                    if rel_path.startswith("assets/tiles/"):
                        tid = pathlib.Path(rel_path).stem
                        exp_b = tile_specs.get(tid, {}).get("bounds")
                        ok, note = is_valid_hcmc_tile_glb(tmp_path, exp_b)
                        if not ok:
                            return rel_path, False, note
                        if exp_b:
                            sanitize_tile_glb(tmp_path, exp_b)
                    elif rel_path.startswith("assets/microblocks/"):
                        bid = pathlib.Path(rel_path).stem
                        exp_b = mb_bounds_map.get(bid)
                        if not exp_b:
                            mm = re.match(r"M_([EW]\d{2}_[NS]\d{2})_C(\d+)_R(\d+)", bid)
                            if mm and ("T_" + mm.group(1)) in tile_specs:
                                pb = tile_specs["T_" + mm.group(1)]["bounds"]
                                c_i, r_i = int(mm.group(2)), int(mm.group(3))
                                exp_b = {
                                    "x_min": float(pb["x_min"]) + c_i * 500.0,
                                    "x_max": float(pb["x_min"]) + (c_i + 1) * 500.0,
                                    "z_min": float(pb["z_min"]) + r_i * 500.0,
                                    "z_max": float(pb["z_min"]) + (r_i + 1) * 500.0,
                                }
                        ok, note = is_valid_hcmc_microblock_glb(tmp_path, exp_b)
                        if not ok:
                            return rel_path, False, note
                        sanitize_microblock_glb(tmp_path)
                    elif rel_path.startswith("assets/landmarks/"):
                        lid = pathlib.Path(rel_path).stem
                        ok, note = is_valid_hcmc_landmark_glb(tmp_path, lm_reg_map.get(lid))
                        if not ok:
                            return rel_path, False, note
                    else:
                        ok, note = is_valid_glb(tmp_path)
                        if not ok:
                            return rel_path, False, note
                elif rel_path.endswith(".json"):
                    try:
                        json.loads(tmp_path.read_text(encoding="utf-8"))
                    except Exception as exc:
                        return rel_path, False, f"invalid JSON: {exc}"

                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(tmp_path), str(dest))
                return rel_path, True, "ok"

        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
            for rel_path, ok, note in ex.map(_download_and_validate, asset_changes):
                if ok:
                    applied.append(rel_path)
                else:
                    skipped.append((rel_path, note))
                    if rel_path in old_state:
                        new_state[rel_path] = old_state[rel_path]
                    else:
                        new_state.pop(rel_path, None)
                    print(f"  [WARN] Rejected {rel_path}: {note}", flush=True)

    sync_phase4_landmark_manifests(
        ROOT / "state" / "p4_manifests",
        ROOT / "state" / "contracts" / "LANDMARKS_MASTER_REGISTRY.json",
        ASSETS_LANDMARKS_DIR,
    )
    wi = rebuild_world_index()
    STATE_FILE.write_text(json.dumps(new_state, ensure_ascii=False, indent=2), encoding="utf-8")
    s = wi["stats"]
    print(
        f"[HCMC SYNC] Done: applied={len(applied)} rejected={len(skipped)} | "
        f"tiles={s['ready_tiles']}/{s['total_tiles']} (R1={s['ready_ring1_tiles']}/{s['total_ring1_tiles']}, "
        f"R2={s['ready_ring2_tiles']}/{s['total_ring2_tiles']}) | "
        f"landmarks={s['landmarks_count']} | microblocks={s['microblocks_count']}",
        flush=True,
    )
    append_step_summary(
        [
            f"### HCMC 3D Digital Twin — Drive Sync ({datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d %H:%M UTC')})",
            f"- Backend: `{client.mode}` | Applied: **{len(applied)}** | Rejected by QA gate: **{len(skipped)}** | Shadowed skipped: **{shadowed_count}**",
            f"- World Index: **{s['ready_tiles']}/{s['total_tiles']}** Tiles | **{s['landmarks_count']}** Landmarks | **{s['microblocks_count']}** LOD3 Microblocks",
        ]
    )

    if args.push:
        un = subprocess.run(["git", "-C", str(ROOT), "config", "user.name"], capture_output=True, text=True)
        ue = subprocess.run(["git", "-C", str(ROOT), "config", "user.email"], capture_output=True, text=True)
        if not un.stdout.strip():
            subprocess.run(["git", "-C", str(ROOT), "config", "user.name", "aiswavietnam-lab"], check=True)
        if not ue.stdout.strip():
            subprocess.run(["git", "-C", str(ROOT), "config", "user.email", "ai.swavietnam@gmail.com"], check=True)
        st = subprocess.check_output(["git", "status", "--porcelain"], cwd=str(ROOT), text=True).strip()
        if st:
            subprocess.check_call(["git", "add", "-A"], cwd=str(ROOT))
            ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            subprocess.check_call(
                ["git", "commit", "-m", f"chore(auto-sync): update {len(applied)} HCMC 3D assets from Drive ({ts})"],
                cwd=str(ROOT),
            )
            subprocess.run(["git", "pull", "--rebase", "origin", "main"], cwd=str(ROOT), check=False)
            subprocess.check_call(["git", "push", "origin", "main"], cwd=str(ROOT))
            print("[HCMC SYNC] Pushed updates to GitHub Pages.", flush=True)
        else:
            print("[HCMC SYNC] No changes to push.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

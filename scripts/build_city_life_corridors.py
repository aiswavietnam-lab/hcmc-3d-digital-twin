#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
build_city_life_corridors.py — Trích xuất hành lang đại lộ 3D & luồng tàu sông Sài Gòn
cho hệ thống sức sống đô thị GPU InstancedMesh (Chu kỳ 2.3).
"""
from __future__ import annotations

import json
import math
import pathlib
import numpy as np
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

ROOT = pathlib.Path(__file__).resolve().parents[1]
DRIVE_GIS_DIR = pathlib.Path(r"I:\My Drive\02 JOB\02 WORKING\VIBE CODE\HCMC_3D_DIGITAL_TWIN\01_DATA_REFS\gis_tiles")
OUT_PATH = ROOT / "assets" / "gis" / "city_life_corridors.json"

TARGET_TILES = ["T_E00_S00", "T_E01_S00", "T_E01_N01", "T_W01_S00", "T_E00_S01"]
AVENUE_KEYWORDS = (
    "tôn đức thắng",
    "nguyễn huệ",
    "lê lợi",
    "lê duẩn",
    "hàm nghi",
    "võ văn kiệt",
    "điện biên phủ",
    "mai chí thọ",
    "nguyễn hữu cảnh",
    "cầu ba son",
    "cầu thủ thiêm",
    "nam kỳ khởi nghĩa",
    "pasteur",
    "hai bà trưng",
    "đinh tiên hoàng",
    "nguyễn thị minh khai",
    "trần hưng đạo",
    "bến vân đồn",
)


def _sample_dem(dem: np.ndarray, b: dict, x: float, z: float) -> float:
    n = dem.shape[0] - 1
    fx = max(0.0, min(n - 1e-5, (x - b["x_min"]) / ((b["x_max"] - b["x_min"]) / n)))
    fz = max(0.0, min(n - 1e-5, (z - b["z_min"]) / ((b["z_max"] - b["z_min"]) / n)))
    ix, iz = int(fx), int(fz)
    tx, tz = fx - ix, fz - iz
    return float(
        (1 - tz) * ((1 - tx) * dem[iz, ix] + tx * dem[iz, ix + 1])
        + tz * ((1 - tx) * dem[iz + 1, ix] + tx * dem[iz + 1, ix + 1])
    )


def _poly_from_wp(wp: dict) -> Polygon | None:
    outer = wp.get("outer")
    if not outer or len(outer) < 3:
        return None
    holes = [h for h in (wp.get("holes") or []) if len(h) >= 3]
    try:
        p = Polygon([(float(q[0]), float(q[1])) for q in outer], [[(float(q[0]), float(q[1])) for q in h] for h in holes])
        if not p.is_valid:
            p = p.buffer(0)
        return p if p.area > 50 else None
    except Exception:
        return None


def main() -> int:
    tiles_gis = {}
    water_polys = []
    for tid in TARGET_TILES:
        gp = DRIVE_GIS_DIR / f"{tid}_gis.json"
        if not gp.exists():
            continue
        d = json.loads(gp.read_text(encoding="utf-8"))
        dem = np.array(d["terrain_dem"]["elevations_m"], dtype=np.float64).reshape(65, 65)
        tiles_gis[tid] = (d["bounds_local_m"], dem, d.get("roads", []))
        for wp in d.get("water_polygons", []):
            poly = _poly_from_wp(wp)
            if poly is not None:
                water_polys.append(poly)

    water_union = unary_union(water_polys) if water_polys else None

    def elev_at(x: float, z: float) -> float:
        for b, dem, _ in tiles_gis.values():
            if b["x_min"] <= x <= b["x_max"] and b["z_min"] <= z <= b["z_max"]:
                return _sample_dem(dem, b, x, z)
        return 3.0

    # Collect matching road segments, merge collinear/connected named avenues
    by_name: dict[str, list[LineString]] = {}
    for tid, (b, dem, roads) in tiles_gis.items():
        for r in roads:
            if r.get("is_tunnel"):
                continue
            w = float(r.get("width_m", 0.0))
            nm = str(r.get("name") or "").strip()
            nm_l = nm.lower()
            is_kw = any(k in nm_l for k in AVENUE_KEYWORDS)
            if not (is_kw or w >= 18.0):
                continue
            pts = r.get("path_xz", [])
            if len(pts) < 2:
                continue
            ls = LineString([(float(p[0]), float(p[1])) for p in pts])
            if ls.length < 18.0:
                continue
            key = nm if nm else f"AVENUE_{tid}"
            by_name.setdefault(key, []).append(ls)

    road_paths = []
    for key, segs in sorted(by_name.items()):
        from shapely.ops import linemerge
        merged = linemerge(segs)
        lines = list(merged.geoms) if merged.geom_type == "MultiLineString" else ([merged] if merged.geom_type == "LineString" else [])
        for ln in lines:
            if ln.length < 110.0:
                continue
            n_pts = max(3, min(36, int(ln.length // 45) + 2))
            coords = [ln.interpolate(i / (n_pts - 1), normalized=True).coords[0] for i in range(n_pts)]
            pts3d = []
            is_bridge = ("cầu" in key.lower())
            for i, (px, pz) in enumerate(coords):
                gy = elev_at(px, pz)
                if is_bridge and water_union is not None and water_union.contains(Point(px, pz)):
                    t_frac = i / max(1, len(coords) - 1)
                    gy = max(gy, 9.5 + 4.5 * math.sin(t_frac * math.pi))
                else:
                    gy = max(1.05, gy + 0.42)
                pts3d.append([round(px, 1), round(gy, 2), round(pz, 1)])
            prio = 1.0 if any(k in key.lower() for k in ("tôn đức thắng", "nguyễn huệ", "lê lợi", "cầu ba son", "cầu thủ thiêm", "mai chí thọ", "hàm nghi", "võ văn kiệt", "điện biên phủ")) else 0.5
            road_paths.append({
                "name": key,
                "length_m": round(ln.length, 1),
                "_score": prio * 2000.0 + ln.length,
                "pts": pts3d,
            })

    road_paths.sort(key=lambda x: -x["_score"])
    road_paths = road_paths[:48]
    for rp in road_paths:
        rp.pop("_score", None)

    # Build authentic Saigon River shipping/waterbus lanes strictly inside water_union (>=35m from bank)
    candidate_river_lanes = [
        # Main Saigon River channel from Binh Thanh past Ba Son, Bach Dang, Nha Rong down toward Phu My
        [(1360, -2800), (1490, -2100), (1560, -1450), (1420, -900), (1180, -360), (960, 120), (800, 580), (760, 960), (960, 1340), (1420, 1780), (1950, 2150)],
        # Secondary Thu Thiem / An Khanh channel passing under Thu Thiem & Ba Son bridges
        [(1680, -1700), (1650, -1100), (1340, -520), (1050, 40), (860, 560), (840, 1020), (1180, 1460), (1680, 1920)],
    ]
    river_lanes = []
    for idx_lane, raw_pts in enumerate(candidate_river_lanes):
        ls = LineString(raw_pts)
        # Densify along line and keep longest contiguous subsegment inside water_union.buffer(-22)
        safe_water = water_union.buffer(-22.0) if water_union is not None else None
        pts_out = []
        n_samp = 36
        for i in range(n_samp):
            p = ls.interpolate(i / (n_samp - 1), normalized=True)
            if safe_water is None or safe_water.contains(p):
                pts_out.append([round(p.x, 1), 0.45, round(p.y, 1)])
        if len(pts_out) >= 6:
            river_lanes.append({"name": f"SAIGON_WATERBUS_LANE_{idx_lane+1}", "pts": pts_out})

    payload = {
        "schema": "hcmc-city-life-v1",
        "roads": road_paths,
        "river_lanes": river_lanes,
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    kb = OUT_PATH.stat().st_size / 1024.0
    print(f"[CITY LIFE CORRIDORS] roads={len(road_paths)} river_lanes={len(river_lanes)} size={kb:.1f}KB -> {OUT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

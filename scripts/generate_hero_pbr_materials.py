#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
generate_hero_pbr_materials.py — Sinh bộ 10 vật liệu PBR thực tế độ phân giải 1024×1024
cho 12 cầu biểu tượng, 122 công trình nổi bật và sân bay Tân Sơn Nhất.
Mỗi bộ gồm Albedo (.jpg, sRGB) + Normal (.jpg, OpenGL tangent-space) + Roughness (.jpg, grayscale),
riêng Glass Curtain có thêm Emissive (.jpg) đèn văn phòng ban đêm.
Toàn bộ tuân thủ cổng kiểm định 2D FFT anti-checkerboard trong sync_from_drive.py.
"""
from __future__ import annotations

import math
import pathlib
import sys
import numpy as np
from PIL import Image, ImageDraw

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "assets" / "pbr"
QA_DIR = pathlib.Path(r"D:\MAA\HCMC_3D_DIGITAL_TWIN\OUTPUT\02_NHAT_KY_HE_THONG_AI\qa_local")
SIZE = 1024

sys.path.insert(0, str(ROOT / "scripts"))
import sync_from_drive as sfd  # noqa: E402


def _seamless_fbm(seed: int, size: int = SIZE, octaves: tuple[int, ...] = (2, 4, 8, 16, 32, 64)) -> np.ndarray:
    """Tạo nhiễu fBm tuần hoàn seamless trên lưới [size × size], giá trị chuẩn hóa [0, 1]."""
    rng = np.random.default_rng(seed)
    acc = np.zeros((size, size), dtype=np.float32)
    weight = 0.0
    amp = 1.0
    for freq in octaves:
        grid = rng.random((freq, freq), dtype=np.float32)
        up = np.array(Image.fromarray((grid * 255.0).astype(np.uint8), mode="L").resize((size, size), Image.BICUBIC), dtype=np.float32) / 255.0
        # Đảo nửa chu kỳ lần 2 để triệt mép seamless mượt mà
        shifted = np.roll(np.roll(up, size // 2, axis=0), size // 2, axis=1)
        acc += amp * (0.65 * up + 0.35 * shifted)
        weight += amp
        amp *= 0.56
    acc /= max(weight, 1e-6)
    mn, mx = float(acc.min()), float(acc.max())
    return (acc - mn) / max(1e-6, mx - mn)


def _height_to_normal(height: np.ndarray, strength: float = 3.2) -> np.ndarray:
    """Chuyển bản đồ độ cao seamless -> bản đồ Normal OpenGL (Y up, RGB uint8)."""
    dx = (np.roll(height, -1, axis=1) - np.roll(height, 1, axis=1)) * 0.5 * strength
    dy = (np.roll(height, -1, axis=0) - np.roll(height, 1, axis=0)) * 0.5 * strength
    nz = np.ones_like(height, dtype=np.float32)
    nx = -dx
    ny = -dy
    norm = np.sqrt(nx * nx + ny * ny + nz * nz) + 1e-8
    out = np.stack([
        np.clip((nx / norm) * 0.5 + 0.5, 0.0, 1.0),
        np.clip((ny / norm) * 0.5 + 0.5, 0.0, 1.0),
        np.clip((nz / norm) * 0.5 + 0.5, 0.0, 1.0),
    ], axis=-1)
    return (out * 255.0).astype(np.uint8)


def _save_set(name: str, albedo: np.ndarray, height: np.ndarray, rough: np.ndarray, norm_str: float = 3.2, emissive: np.ndarray | None = None) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    p_alb = OUT_DIR / f"hero_{name}_albedo.jpg"
    p_nrm = OUT_DIR / f"hero_{name}_normal.jpg"
    p_rgh = OUT_DIR / f"hero_{name}_rough.jpg"

    rgb_u8 = np.clip(albedo * 255.0, 0, 255).astype(np.uint8)
    nrm_u8 = _height_to_normal(height, strength=norm_str)
    rgh_u8 = np.clip(rough * 255.0, 0, 255).astype(np.uint8)

    Image.fromarray(rgb_u8, mode="RGB").save(p_alb, format="JPEG", quality=91, subsampling=0, optimize=True)
    Image.fromarray(nrm_u8, mode="RGB").save(p_nrm, format="JPEG", quality=88, subsampling=0, optimize=True)
    Image.fromarray(rgh_u8, mode="L").save(p_rgh, format="JPEG", quality=88, optimize=True)

    is_caro, snr = sfd._is_checkerboard_caro_image(p_alb.read_bytes())
    if is_caro:
        raise RuntimeError(f"hero_{name}_albedo.jpg failed 2D FFT anti-checkerboard check (SNR={snr:.1f})")

    total_kb = (p_alb.stat().st_size + p_nrm.stat().st_size + p_rgh.stat().st_size) / 1024.0
    if emissive is not None:
        p_emi = OUT_DIR / f"hero_{name}_emissive.jpg"
        emi_u8 = np.clip(emissive * 255.0, 0, 255).astype(np.uint8)
        Image.fromarray(emi_u8, mode="RGB").save(p_emi, format="JPEG", quality=88, subsampling=0, optimize=True)
        total_kb += p_emi.stat().st_size / 1024.0
    print(f"[HERO PBR] {name:20s} | fft_snr={snr:5.1f} (PASS) | size={total_kb:6.1f} KB")


def build_all_packs() -> None:
    yy, xx = np.mgrid[0:SIZE, 0:SIZE]

    # 1. bridge_concrete: bê tông kiến trúc trụ cầu & dầm hộp, ván khuôn + khe phân đốt
    n1 = _seamless_fbm(101)
    n2 = _seamless_fbm(102, octaves=(8, 24, 64, 128))
    h_conc = 0.55 * n1 + 0.35 * n2
    # Khe ván khuôn nằm ngang/dọc mượt, lệch pha tự nhiên
    for step_y in (128, 256, 384, 512, 640, 768, 896):
        h_conc[step_y - 2 : step_y + 2, :] -= 0.14
    for step_x in (256, 512, 768):
        h_conc[:, step_x - 1 : step_x + 2] -= 0.10
    base_c = 0.78 + 0.14 * n1 - 0.06 * (1.0 - n2) - np.clip(-h_conc + 0.25, 0, 0.2) * 0.45
    alb_conc = np.stack([base_c * 1.01, base_c * 1.00, base_c * 0.98], axis=-1)
    rgh_conc = np.clip(0.76 + 0.18 * (1.0 - n1) + 0.08 * n2, 0.55, 0.96)
    _save_set("bridge_concrete", alb_conc, h_conc, rgh_conc, norm_str=4.2)

    # 2. bridge_steel: thép kết cấu, dây văng & sơn công nghiệp sáng trung tính
    n_s1 = _seamless_fbm(201, octaves=(2, 5, 19, 43, 97))
    # Xớ kim loại kéo mảnh dọc + khe đinh tán nhẹ
    streak_v = np.tile(_seamless_fbm(202, octaves=(7, 23, 61, 131))[0:1, :], (SIZE, 1))
    streak_h = np.tile(_seamless_fbm(203, octaves=(7, 23, 61, 131))[:, 0:1], (1, SIZE))
    h_st = 0.35 * n_s1 + 0.38 * streak_v + 0.27 * streak_h
    val_st = 0.80 + 0.15 * h_st
    alb_st = np.stack([val_st * 0.97, val_st * 0.99, val_st * 1.02], axis=-1)
    rgh_st = np.clip(0.22 + 0.18 * (1.0 - n_s1) + 0.08 * streak_h, 0.14, 0.48)
    _save_set("bridge_steel", alb_st, h_st, rgh_st, norm_str=3.0)

    # 3. glass_curtain: mặt dựng kính cao ốc dày (lưới 24x20 bất đối xứng + biến thiên phản quang)
    rng_g = np.random.default_rng(301)
    n_sky = _seamless_fbm(302, octaves=(1, 2, 4))
    n_mic = _seamless_fbm(303, octaves=(19, 47, 97))
    cols_g, rows_g = 24, 20
    cw, rh = SIZE / cols_g, SIZE / rows_g
    col_idx = np.floor(xx / cw).astype(np.int32)
    row_idx = np.floor(yy / rh).astype(np.int32)
    u_cell = (xx - col_idx * cw) / cw
    v_cell = (yy - row_idx * rh) / rh
    is_mullion = (u_cell < 0.08) | (u_cell > 0.92) | (v_cell < 0.14) | (v_cell > 0.86)
    is_spandrel = v_cell < 0.24

    pane_var = rng_g.uniform(0.75, 1.15, (rows_g, cols_g))[row_idx, col_idx]
    sky_grad = 0.65 + 0.35 * np.sin((yy / SIZE) * math.pi + n_sky * 1.8)
    glass_r = np.where(is_mullion, 0.42, np.where(is_spandrel, 0.22, 0.34 * pane_var * sky_grad + 0.08 * n_mic))
    glass_g = np.where(is_mullion, 0.45, np.where(is_spandrel, 0.28, 0.48 * pane_var * sky_grad + 0.08 * n_mic))
    glass_b = np.where(is_mullion, 0.48, np.where(is_spandrel, 0.36, 0.62 * pane_var * sky_grad + 0.10 * n_mic))
    alb_gl = np.stack([glass_r, glass_g, glass_b], axis=-1)
    h_gl = np.where(is_mullion, 0.85, np.where(is_spandrel, 0.50, 0.20 + 0.08 * pane_var))
    rgh_gl = np.where(is_mullion, 0.38, np.where(is_spandrel, 0.26, 0.08 + 0.06 * n_mic))

    lit_mask = rng_g.random((rows_g, cols_g))[row_idx, col_idx] > 0.56
    lit_warm = rng_g.uniform(0.55, 1.0, (rows_g, cols_g))[row_idx, col_idx]
    lit_active = (~is_mullion) & (~is_spandrel) & lit_mask
    emi_gl = np.stack([
        np.where(lit_active, 1.00 * lit_warm, 0.02),
        np.where(lit_active, 0.86 * lit_warm, 0.03),
        np.where(lit_active, 0.58 * lit_warm, 0.04),
    ], axis=-1)
    _save_set("glass_curtain", alb_gl, h_gl, rgh_gl, norm_str=4.5, emissive=emi_gl)

    # 4. colonial_stucco: vữa vôi cát Pháp cổ mịn, có độ sần nhẹ & phân tầng mạch phào chỉ
    n_c1 = _seamless_fbm(401, octaves=(2, 4, 17, 37, 79))
    n_c2 = _seamless_fbm(402, octaves=(31, 67, 131))
    h_col = 0.55 * n_c1 + 0.45 * n_c2
    for yr in (256, 512, 768):
        h_col[yr - 5 : yr + 5, :] += 0.18
    val_col = 0.84 + 0.11 * n_c1 - 0.05 * (1.0 - n_c2)
    alb_col = np.stack([val_col * 1.02, val_col * 1.00, val_col * 0.96], axis=-1)
    rgh_col = np.clip(0.80 + 0.15 * n_c2, 0.65, 0.96)
    _save_set("colonial_stucco", alb_col, h_col, rgh_col, norm_str=3.5)

    # 5. granite_plaza: đá granite cắt khối xám ấm tự nhiên cho khối đế & quảng trường cầu đi bộ
    rng_gr = np.random.default_rng(501)
    n_g1 = _seamless_fbm(502, octaves=(2, 7, 29, 73, 149))
    speck = rng_gr.uniform(-0.08, 0.08, (SIZE, SIZE)).astype(np.float32)
    cols_p, rows_p = 20, 20
    pcw, prh = SIZE / cols_p, SIZE / rows_p
    px_i = np.floor(xx / pcw).astype(np.int32)
    py_i = np.floor(yy / prh).astype(np.int32)
    pu = (xx - px_i * pcw) / pcw
    pv = (yy - py_i * prh) / prh
    grout = (pu < 0.04) | (pu > 0.96) | (pv < 0.04) | (pv > 0.96)
    tile_tone = rng_gr.uniform(0.90, 1.06, (rows_p, cols_p))[py_i, px_i]
    val_gr = np.where(grout, 0.58, np.clip((0.76 + 0.14 * n_g1 + speck) * tile_tone, 0.52, 0.95))
    h_gr = np.where(grout, 0.20, 0.72 + 0.18 * n_g1 + 0.5 * speck)
    alb_gr = np.stack([val_gr * 1.01, val_gr * 0.99, val_gr * 0.96], axis=-1)
    rgh_gr = np.where(grout, 0.88, np.clip(0.52 + 0.24 * (1.0 - n_g1), 0.35, 0.85))
    _save_set("granite_plaza", alb_gr, h_gr, rgh_gr, norm_str=4.0)

    # 6. terracotta_roof: ngói sóng Marseille đất nung có gờ rãnh dọc 28 sóng x 20 hàng
    rng_t = np.random.default_rng(601)
    n_t1 = _seamless_fbm(602, octaves=(2, 5, 23, 59))
    cols_t, rows_t = 28, 22
    tcw, trh = SIZE / cols_t, SIZE / rows_t
    tx_i = np.floor(xx / tcw).astype(np.int32)
    ty_i = np.floor(yy / trh).astype(np.int32)
    tu = (xx - tx_i * tcw) / tcw
    tv = (yy - ty_i * trh) / trh
    wave = 0.5 + 0.5 * np.sin(tu * 2.0 * math.pi)
    lip = np.where(tv < 0.12, -0.35, 0.0)
    tile_sh = rng_t.uniform(0.86, 1.12, (rows_t, cols_t))[ty_i, tx_i]
    h_ter = 0.52 * wave + 0.25 * (1.0 - tv) + 0.18 * n_t1 + lip
    red_v = np.clip((0.82 + 0.14 * wave + 0.08 * n_t1) * tile_sh, 0.45, 0.98)
    grn_v = np.clip((0.36 + 0.09 * wave + 0.06 * n_t1) * tile_sh, 0.18, 0.62)
    blu_v = np.clip((0.22 + 0.06 * wave + 0.04 * n_t1) * tile_sh, 0.10, 0.42)
    alb_ter = np.stack([red_v, grn_v, blu_v], axis=-1)
    rgh_ter = np.clip(0.68 + 0.20 * (1.0 - wave), 0.48, 0.92)
    _save_set("terracotta_roof", alb_ter, h_ter, rgh_ter, norm_str=5.2)

    # 7. metal_cladding: tấm nhôm Alucobond / titanium phay xước tinh tế
    n_m1 = _seamless_fbm(701, octaves=(2, 5, 19, 47, 101))
    brushed = np.tile(_seamless_fbm(702, octaves=(17, 53, 127))[0:1, :], (SIZE, 1))
    cols_m, rows_m = 20, 26
    mcw, mrh = SIZE / cols_m, SIZE / rows_m
    mu = (xx % mcw) / mcw
    mv = (yy % mrh) / mrh
    seam = (mu < 0.03) | (mv < 0.04)
    val_m = np.where(seam, 0.58, 0.80 + 0.12 * brushed + 0.06 * n_m1)
    h_m = np.where(seam, 0.25, 0.72 + 0.18 * brushed + 0.10 * n_m1)
    alb_m = np.stack([val_m * 0.97, val_m * 0.99, val_m * 1.02], axis=-1)
    rgh_m = np.where(seam, 0.55, np.clip(0.24 + 0.14 * (1.0 - brushed), 0.16, 0.42))
    _save_set("metal_cladding", alb_m, h_m, rgh_m, norm_str=3.4)

    # 8. airfield_runway: nhựa đường đường băng hàng không tối trung tính có vệt lốp cao su
    n_r1 = _seamless_fbm(801, octaves=(2, 4, 21, 53, 113))
    n_r2 = _seamless_fbm(802, octaves=(37, 89, 179))
    rubber_band = np.exp(-((np.sin((xx / SIZE) * math.pi * 4.0) * 0.5) ** 2) * 3.0) * (0.35 + 0.65 * n_r1)
    val_r = np.clip(0.28 + 0.10 * n_r2 - 0.08 * rubber_band, 0.16, 0.45)
    h_r = 0.55 * n_r2 + 0.35 * n_r1
    alb_r = np.stack([val_r * 0.98, val_r * 0.99, val_r * 1.02], axis=-1)
    rgh_r = np.clip(0.76 + 0.14 * n_r2 - 0.10 * rubber_band, 0.55, 0.94)
    _save_set("airfield_runway", alb_r, h_r, rgh_r, norm_str=3.8)

    # 9. airfield_apron: bê tông tấm ghép sân đỗ máy bay xám dịu (#8c9094) hết lóa trắng
    rng_a = np.random.default_rng(901)
    n_a1 = _seamless_fbm(902, octaves=(2, 4, 19, 53))
    cols_a, rows_a = 18, 18
    acw, arh = SIZE / cols_a, SIZE / rows_a
    ax_i = np.floor(xx / acw).astype(np.int32)
    ay_i = np.floor(yy / arh).astype(np.int32)
    au = (xx - ax_i * acw) / acw
    av = (yy - ay_i * arh) / arh
    joint = (au < 0.03) | (av < 0.03)
    slab_var = rng_a.uniform(0.91, 1.07, (rows_a, cols_a))[ay_i, ax_i]
    val_a = np.where(joint, 0.42, np.clip((0.55 + 0.10 * n_a1) * slab_var, 0.44, 0.68))
    h_a = np.where(joint, 0.22, 0.70 + 0.22 * n_a1)
    alb_a = np.stack([val_a * 0.99, val_a * 1.00, val_a * 1.01], axis=-1)
    rgh_a = np.where(joint, 0.92, np.clip(0.78 + 0.14 * (1.0 - n_a1), 0.62, 0.95))
    _save_set("airfield_apron", alb_a, h_a, rgh_a, norm_str=3.6)

    # 10. limestone_marble: đá vôi / travertine & cẩm thạch cao cấp cho khối đế
    rng_l = np.random.default_rng(1001)
    n_l1 = _seamless_fbm(1002, octaves=(2, 4, 17, 43, 97))
    vein = np.abs(np.sin((xx * 0.018 + yy * 0.008) + n_l1 * 5.2))
    cols_l, rows_l = 16, 20
    lcw, lrh = SIZE / cols_l, SIZE / rows_l
    lx_i = np.floor(xx / lcw).astype(np.int32)
    ly_i = np.floor(yy / lrh).astype(np.int32)
    lu = (xx - lx_i * lcw) / lcw
    lv = (yy - ly_i * lrh) / lrh
    seam_l = (lu < 0.025) | (lv < 0.03)
    block_sh = rng_l.uniform(0.93, 1.05, (rows_l, cols_l))[ly_i, lx_i]
    val_l = np.where(seam_l, 0.64, np.clip((0.80 + 0.10 * n_l1 - 0.06 * (1.0 - vein)) * block_sh, 0.62, 0.96))
    h_l = np.where(seam_l, 0.28, 0.70 + 0.18 * n_l1 + 0.08 * vein)
    alb_l = np.stack([val_l * 1.02, val_l * 1.00, val_l * 0.95], axis=-1)
    rgh_l = np.where(seam_l, 0.80, np.clip(0.32 + 0.22 * (1.0 - vein), 0.22, 0.62))
    _save_set("limestone_marble", alb_l, h_l, rgh_l, norm_str=3.4)


def make_contact_sheet() -> None:
    QA_DIR.mkdir(parents=True, exist_ok=True)
    names = [
        "bridge_concrete", "bridge_steel", "glass_curtain", "colonial_stucco", "granite_plaza",
        "terracotta_roof", "metal_cladding", "airfield_runway", "airfield_apron", "limestone_marble",
    ]
    cw, ch = 256, 256
    sheet = Image.new("RGB", (cw * 5, ch * 4), (24, 28, 34))
    draw = ImageDraw.Draw(sheet)
    for idx, nm in enumerate(names):
        col = idx % 5
        row_pair = idx // 5
        alb = Image.open(OUT_DIR / f"hero_{nm}_albedo.jpg").convert("RGB").resize((cw, ch), Image.BILINEAR)
        nrm = Image.open(OUT_DIR / f"hero_{nm}_normal.jpg").convert("RGB").resize((cw, ch), Image.BILINEAR)
        y_top = row_pair * 2 * ch
        sheet.paste(alb, (col * cw, y_top))
        sheet.paste(nrm, (col * cw, y_top + ch))
        draw.rectangle([col * cw, y_top, col * cw + cw - 1, y_top + 22], fill=(12, 16, 22))
        draw.text((col * cw + 6, y_top + 5), f"{nm} (Albedo)", fill=(245, 245, 248))
        draw.rectangle([col * cw, y_top + ch, col * cw + cw - 1, y_top + ch + 22], fill=(12, 16, 22))
        draw.text((col * cw + 6, y_top + ch + 5), f"{nm} (Normal)", fill=(165, 220, 255))
    out_cs = QA_DIR / "contact_sheet_hero_pbr.jpg"
    sheet.save(out_cs, format="JPEG", quality=92, subsampling=0, optimize=True)
    print(f"[CONTACT SHEET] Saved {out_cs} ({out_cs.stat().st_size/1024:.1f} KB)")


def main() -> int:
    build_all_packs()
    make_contact_sheet()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

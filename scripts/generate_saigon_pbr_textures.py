#!/usr/bin/env python3
"""
generate_saigon_pbr_textures.py — Photorealistic, Zero-Checkerboard Saigon PBR Texture Suite (1024x1024)
Replaces the legacy 8x8 checkerboard roof map and high-contrast cartoon wall grids with seamless,
multi-scale weathered Vietnamese architectural PBR textures (Albedo, Normal, Roughness, Emissive).
"""
from __future__ import annotations

import pathlib
import numpy as np
from PIL import Image

ROOT = pathlib.Path(__file__).resolve().parents[1]
PBR_DIR = ROOT / "assets" / "pbr"
SIZE = 1024


def tileable_fbm(size: int, seed: int, beta: float = 2.0, min_freq: int = 2, max_freq: int = 128) -> np.ndarray:
    """100% seamlessly tileable 2D fractional Brownian motion via spectral FFT filtering."""
    rng = np.random.default_rng(seed)
    white = rng.standard_normal((size, size))
    f = np.fft.rfft2(white)
    fy = np.fft.fftfreq(size) * size
    fx = np.fft.rfftfreq(size) * size
    freq = np.hypot(fx[None, :], fy[:, None])
    mask = (freq >= min_freq) & (freq <= max_freq)
    amp = np.zeros_like(freq)
    amp[mask] = 1.0 / np.power(freq[mask], beta * 0.5)
    out = np.fft.irfft2(f * amp, s=(size, size))
    out -= out.mean()
    std = out.std()
    if std > 1e-8:
        out /= std
    return out.astype(np.float32)


def height_to_normal(height: np.ndarray, strength: float = 2.5) -> np.ndarray:
    """Convert seamless 2D heightfield [0..1] to OpenGL tangent-space normal map [0..255]."""
    gx = (np.roll(height, -1, axis=1) - np.roll(height, 1, axis=1)) * 0.5 * strength
    gy = (np.roll(height, -1, axis=0) - np.roll(height, 1, axis=0)) * 0.5 * strength
    nx = -gx
    ny = gy
    nz = np.ones_like(height)
    inv = 1.0 / np.sqrt(nx * nx + ny * ny + nz * nz + 1e-8)
    rgb = np.stack([(nx * inv * 0.5 + 0.5), (ny * inv * 0.5 + 0.5), (nz * inv * 0.5 + 0.5)], axis=-1)
    return np.clip(rgb * 255.0, 0, 255).astype(np.uint8)


def save_jpg(arr: np.ndarray, path: pathlib.Path, quality: int = 90) -> None:
    if arr.ndim == 2:
        img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), mode="L")
    else:
        img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), mode="RGB")
    img.save(path, format="JPEG", quality=quality, optimize=True)


def save_pbr_set(prefix: str, albedo: np.ndarray, height: np.ndarray, rough: np.ndarray,
                 normal_strength: float = 3.0, emissive: np.ndarray | None = None) -> None:
    save_jpg(albedo, PBR_DIR / f"{prefix}_albedo.jpg", quality=91)
    save_jpg(height_to_normal(height, strength=normal_strength), PBR_DIR / f"{prefix}_normal.jpg", quality=90)
    save_jpg(np.clip(rough * 255.0, 0, 255), PBR_DIR / f"{prefix}_rough.jpg", quality=88)
    if emissive is not None:
        save_jpg(emissive, PBR_DIR / f"{prefix}_emissive.jpg", quality=88)
    print(f"  [OK] Generated PBR set: {prefix}")


# ==============================================================================
# 1. ZERO-CHECKERBOARD ROOF PBR SETS (Concrete Terrace, Clay Tile, Corrugated Tin)
# ==============================================================================

def gen_roof_concrete() -> None:
    """Weathered Saigon reinforced concrete roof terrace / bitumen waterproof membrane."""
    broad = tileable_fbm(SIZE, 101, beta=2.5, min_freq=2, max_freq=28)
    med = tileable_fbm(SIZE, 102, beta=1.9, min_freq=8, max_freq=96)
    fine = tileable_fbm(SIZE, 103, beta=1.1, min_freq=32, max_freq=380)

    # Organic tropical rain staining & mineral concrete patina (ZERO grid squares, ZERO dots!)
    stain = np.clip(0.5 + 0.22 * broad + 0.10 * med, 0.0, 1.0)
    base_val = 158.0 + broad * 15.0 + med * 8.0 + fine * 5.0

    # Subtle weathered warm/cool concrete shift (rain mildew slightly darker & warmer)
    r = base_val + 3.0 - stain * 8.0
    g = base_val + 2.0 - stain * 7.0
    b = base_val + 0.0 - stain * 11.0

    # Very subtle hairline concrete pour seams (thin, irregular spacing, low contrast — NOT caro!)
    y_idx = np.arange(SIZE)
    x_idx = np.arange(SIZE)
    seam_mask = np.zeros((SIZE, SIZE), dtype=np.float32)
    for sy in (180, 560, 890):
        seam_mask[sy:sy + 2, :] = 0.07
    for sx in (310, 740):
        seam_mask[:, sx:sx + 2] = np.maximum(seam_mask[:, sx:sx + 2], 0.06)

    albedo = np.stack([r, g, b], axis=-1) * (1.0 - seam_mask[:, :, None])
    height = 0.5 + 0.14 * broad + 0.12 * med + 0.09 * fine - seam_mask * 1.4
    rough = np.clip(0.84 + 0.07 * med - 0.06 * broad + 0.03 * fine, 0.68, 0.98)

    save_pbr_set("roof_concrete", albedo, height, rough, normal_strength=2.2)
    # Also overwrite legacy roof_saigon_* with clean concrete terrace so nothing ever sees caro!
    save_pbr_set("roof_saigon", albedo, height, rough, normal_strength=2.2)


def gen_roof_terracotta() -> None:
    """Authentic fine Vietnamese clay roof tiles (ngói âm dương / ngói Tây) — zero checkerboard."""
    y = np.linspace(0, 1, SIZE, endpoint=False)[:, None]
    x = np.linspace(0, 1, SIZE, endpoint=False)[None, :]

    courses = 28.0   # 28 overlapping horizontal rows
    cols = 36.0      # 36 vertical clay tile flutes
    row_f = y * courses
    row_i = np.floor(row_f).astype(np.int32)
    row_t = row_f - row_i  # 0 (top/underlap) -> 1 (bottom lip)

    # Stagger alternate rows by half a tile for authentic clay tile bond
    stagger = (row_i % 2) * 0.5
    col_f = (x * cols + stagger) % cols
    col_i = np.floor(col_f).astype(np.int32)
    col_t = col_f - col_i

    # Deterministic per-tile kiln color variation (seamless modulo courses/cols)
    rng = np.random.default_rng(202)
    tile_var = rng.normal(0.0, 1.0, (int(courses), int(cols))).astype(np.float32)
    t_var = tile_var[row_i % int(courses), col_i % int(cols)]

    broad = tileable_fbm(SIZE, 203, beta=2.4, min_freq=2, max_freq=32)
    fine = tileable_fbm(SIZE, 204, beta=1.3, min_freq=24, max_freq=320)

    # Curved tile barrel cross-section + course overlap shadow lip
    barrel = np.sin(col_t * np.pi)  # 0 at valley, 1 at ridge
    lip_shadow = np.clip(row_t * 6.5, 0.48, 1.0) * (1.0 - 0.16 * np.exp(-((1.0 - row_t) * 14.0)))
    valley_ao = 0.78 + 0.22 * barrel

    # Neutral-warm terracotta clay base (tinted nicely per-building by vertex color)
    r = (196.0 + t_var * 13.0 + broad * 12.0 + fine * 5.0) * lip_shadow * valley_ao
    g = (122.0 + t_var * 9.0 + broad * 9.0 + fine * 4.0) * lip_shadow * valley_ao
    b = (92.0 + t_var * 7.0 + broad * 7.0 + fine * 4.0) * lip_shadow * valley_ao

    # Subtle tropical weathering / moss darkening in valleys
    moss = np.clip((broad - 0.65) * 0.45, 0.0, 0.25) * (1.0 - barrel * 0.5)
    r *= (1.0 - moss * 0.45)
    g *= (1.0 - moss * 0.25)
    b *= (1.0 - moss * 0.40)

    albedo = np.stack([r, g, b], axis=-1)
    height = 0.45 * barrel + 0.35 * (1.0 - row_t) + 0.06 * fine + 0.08 * broad
    rough = np.clip(0.82 + 0.08 * (1.0 - barrel) + 0.05 * fine - 0.04 * t_var, 0.65, 0.96)
    save_pbr_set("roof_terracotta", albedo, height, rough, normal_strength=4.8)


def gen_roof_metal() -> None:
    """Authentic Vietnamese corrugated metal roofing sheets (tôn lạnh / tôn sóng)."""
    y = np.linspace(0, 1, SIZE, endpoint=False)[:, None]
    x = np.linspace(0, 1, SIZE, endpoint=False)[None, :]

    # 80 crisp parallel corrugation ribs (realistic ~10cm pitch at 8m world scale)
    ribs = 0.5 + 0.5 * np.cos(2.0 * np.pi * x * 80.0)
    # Subtle horizontal sheet lap seam (3 sheets along length)
    sheet_row = np.floor(y * 3.0).astype(np.int32)
    sheet_t = (y * 3.0) - sheet_row
    lap_ao = np.where(sheet_t < 0.014, 0.84, 1.0).astype(np.float32)

    broad = tileable_fbm(SIZE, 301, beta=2.3, min_freq=2, max_freq=24)
    med = tileable_fbm(SIZE, 302, beta=1.8, min_freq=8, max_freq=80)
    fine = tileable_fbm(SIZE, 303, beta=1.2, min_freq=32, max_freq=300)

    # Neutral bright galvanized/coated base so per-building vertex tint gives green/blue/red/silver tôn
    shade = (0.86 + 0.14 * ribs) * lap_ao
    base = (194.0 + broad * 11.0 + med * 6.0 + fine * 3.5) * shade
    albedo = np.stack([base - 1.5, base, base + 2.5], axis=-1)
    height = 0.45 * ribs + 0.08 * broad + 0.04 * fine - (1.0 - lap_ao) * 1.2
    rough = np.clip(0.46 + 0.12 * (1.0 - ribs) + 0.08 * broad + 0.04 * med, 0.30, 0.78)
    save_pbr_set("roof_metal", albedo, height, rough, normal_strength=3.6)


# ==============================================================================
# 2. REALISTIC SAIGON ARCHITECTURAL FACADE PBR SETS (Non-Repetitive, No Mid-Air Awnings)
# ==============================================================================

def _make_window_pane(h_px: int, w_px: int, rng: np.random.Generator,
                      glass_top: tuple[float, float, float],
                      glass_bot: tuple[float, float, float],
                      lit_prob: float) -> tuple[np.ndarray, np.ndarray, float]:
    """Generate one recessed architectural window pane with sky gradient & subtle interior blinds."""
    yy = np.linspace(0.0, 1.0, h_px)[:, None]
    xx = np.linspace(0.0, 1.0, w_px)[None, :]
    # Subtle sky reflection stronger near top of glass, deeper interior at bottom
    grad = np.power(yy, 0.75)[:, :, None]
    top_c = np.array(glass_top, dtype=np.float32)[None, None, :]
    bot_c = np.array(glass_bot, dtype=np.float32)[None, None, :]
    pane = np.broadcast_to(top_c * (1.0 - grad) + bot_c * grad, (h_px, w_px, 3)).copy()

    # Subtle per-window hue/brightness variation & optional venetian blind/curtain hint
    tint = rng.uniform(0.88, 1.12)
    pane *= tint
    curtain_h = rng.uniform(0.0, 0.48)
    if rng.random() < 0.45:
        c_mask = (yy < curtain_h).astype(np.float32)[:, :, None]
        curtain_col = np.array([rng.uniform(118, 152), rng.uniform(122, 152), rng.uniform(124, 154)], dtype=np.float32)
        pane = pane * (1.0 - 0.38 * c_mask) + curtain_col * (0.38 * c_mask)

    # Soft vignette / shadow around recessed window perimeter
    edge = np.minimum(np.minimum(xx, 1.0 - xx), np.minimum(yy, 1.0 - yy))
    ao = np.clip(edge * 9.0, 0.62, 1.0)[:, :, None]
    pane *= ao

    # Emissive glow (only lit rooms, soft curtain vertical fade — never solid flat yellow!)
    emi = np.zeros((h_px, w_px, 3), dtype=np.float32)
    if rng.random() < lit_prob:
        warm = rng.random() < 0.78
        if warm:
            col = np.array([255.0, rng.uniform(198, 224), rng.uniform(128, 162)], dtype=np.float32)
        else:
            col = np.array([rng.uniform(210, 232), rng.uniform(225, 242), 255.0], dtype=np.float32)
        strength = rng.uniform(0.38, 0.92)
        v_falloff = (0.55 + 0.45 * np.sin(yy * np.pi)) * (0.72 + 0.28 * np.sin(xx * np.pi))
        emi = col[None, None, :] * (strength * v_falloff[:, :, None])
        # Subtle curtain occlusion on lit window
        if rng.random() < 0.4:
            split = rng.uniform(0.25, 0.75)
            emi *= np.where(xx < split, 0.65, 1.0)[:, :, None]
    return pane, emi, 0.16


def gen_facade_apartment() -> None:
    """Modern Saigon mid/high-rise apartment facade with continuous balconies & subtle weathering."""
    rng = np.random.default_rng(401)
    broad = tileable_fbm(SIZE, 402, beta=2.3, min_freq=2, max_freq=24)
    med = tileable_fbm(SIZE, 403, beta=1.7, min_freq=10, max_freq=96)
    fine = tileable_fbm(SIZE, 404, beta=1.1, min_freq=32, max_freq=350)

    # Warm pearl/ivory architectural concrete stucco base
    base = 216.0 + broad * 9.0 + med * 5.0 + fine * 3.5
    albedo = np.stack([base + 3.0, base + 1.0, base - 3.5], axis=-1)
    height = 0.72 + 0.04 * med + 0.03 * fine
    rough = np.clip(0.84 + 0.06 * med + 0.03 * fine, 0.70, 0.96)
    emissive = np.zeros((SIZE, SIZE, 3), dtype=np.float32)

    floors = 7
    bays = 6
    fh = SIZE // floors
    bw = SIZE // bays

    for f in range(floors):
        y0 = f * fh
        y1 = SIZE if f == floors - 1 else (f + 1) * fh
        h = y1 - y0
        # Horizontal floor slab edge + rain-drip shadow underneath slab
        slab_h = max(12, int(h * 0.16))
        albedo[y0:y0 + slab_h, :] *= 0.97
        albedo[y0 + slab_h:y0 + slab_h + 7, :] *= 0.85  # crisp soffit AO shadow
        height[y0:y0 + slab_h, :] = 0.88

        # Recessed balcony & glass bays
        for b in range(bays):
            x0 = b * bw
            x1 = SIZE if b == bays - 1 else (b + 1) * bw
            w = x1 - x0
            col_pad = max(10, int(w * 0.09))
            gx0, gx1 = x0 + col_pad, x1 - col_pad
            gy0 = y0 + slab_h + 4
            gy1 = y1 - 3

            # Recessed sliding glass door + transom
            pane, emi, g_rough = _make_window_pane(
                gy1 - gy0, gx1 - gx0, rng,
                glass_top=(86, 114, 138), glass_bot=(48, 66, 84), lit_prob=0.28
            )
            albedo[gy0:gy1, gx0:gx1] = pane
            emissive[gy0:gy1, gx0:gx1] = emi
            height[gy0:gy1, gx0:gx1] = 0.25
            rough[gy0:gy1, gx0:gx1] = g_rough

            # Thin vertical aluminum mullion
            mx = (gx0 + gx1) // 2
            albedo[gy0:gy1, mx - 1:mx + 2] = [148, 154, 160]
            emissive[gy0:gy1, mx - 1:mx + 2] = 0.0
            height[gy0:gy1, mx - 1:mx + 2] = 0.50

            # Modern frosted-glass balcony balustrade across lower 38% of opening
            rail_h = int((gy1 - gy0) * 0.36)
            ry0 = gy1 - rail_h
            albedo[ry0:gy1, gx0:gx1] = albedo[ry0:gy1, gx0:gx1] * 0.48 + np.array([145, 168, 184], dtype=np.float32) * 0.52
            emissive[ry0:gy1, gx0:gx1] *= 0.35
            height[ry0:gy1, gx0:gx1] = 0.62
            rough[ry0:gy1, gx0:gx1] = 0.28
            # Crisp stainless/aluminum handrail bar
            albedo[ry0:ry0 + 3, gx0:gx1] = [196, 202, 208]
            height[ry0:ry0 + 3, gx0:gx1] = 0.78

            # Subtle AC condenser louver strip on alternating side
            if (b + f) % 2 == 0:
                lx0, lx1 = gx1 - int((gx1 - gx0) * 0.18), gx1
                albedo[gy0 + 4:ry0, lx0:lx1] = [164, 168, 170]
                emissive[gy0 + 4:ry0, lx0:lx1] = 0.0
                for ly in range(gy0 + 6, ry0, 5):
                    albedo[ly:ly + 2, lx0:lx1] *= 0.68
                rough[gy0 + 4:ry0, lx0:lx1] = 0.72
                height[gy0 + 4:ry0, lx0:lx1] = 0.55

    save_pbr_set("facade_apartment", albedo, height, rough, normal_strength=3.0, emissive=emissive)


def gen_facade_tube_house() -> None:
    """Authentic Saigon narrow-lot tube houses (nhà ống) — 4 distinct lots, NO mid-air awnings."""
    rng = np.random.default_rng(501)
    broad = tileable_fbm(SIZE, 502, beta=2.2, min_freq=2, max_freq=28)
    med = tileable_fbm(SIZE, 503, beta=1.7, min_freq=10, max_freq=96)
    fine = tileable_fbm(SIZE, 504, beta=1.1, min_freq=32, max_freq=350)

    albedo = np.zeros((SIZE, SIZE, 3), dtype=np.float32)
    height = np.full((SIZE, SIZE), 0.72, dtype=np.float32) + 0.04 * med + 0.03 * fine
    rough = np.clip(0.86 + 0.06 * med + 0.03 * fine, 0.72, 0.97)
    emissive = np.zeros((SIZE, SIZE, 3), dtype=np.float32)

    # 4 realistic narrow Saigon townhouse paint tones (muted, sun-baked plaster)
    lot_palettes = [
        np.array([218, 211, 198], dtype=np.float32),  # Warm Saigon cream
        np.array([204, 212, 208], dtype=np.float32),  # Soft sage-gray plaster
        np.array([220, 206, 186], dtype=np.float32),  # Muted sand ochre
        np.array([212, 214, 216], dtype=np.float32),  # Clean light concrete
    ]

    bays = 4
    floors = 4
    bw = SIZE // bays
    fh = SIZE // floors

    for b in range(bays):
        x0 = b * bw
        x1 = SIZE if b == bays - 1 else (b + 1) * bw
        w = x1 - x0
        pal = lot_palettes[b]
        noise = (broad[:, x0:x1] * 8.0 + med[:, x0:x1] * 5.0 + fine[:, x0:x1] * 3.5)[:, :, None]
        albedo[:, x0:x1] = pal[None, None, :] + noise
        # Subtle party-wall shadow line between adjacent townhouses
        albedo[:, x0:x0 + 4] *= 0.84
        height[:, x0:x0 + 4] = 0.56

        for f in range(floors):
            y0 = f * fh
            y1 = SIZE if f == floors - 1 else (f + 1) * fh
            h = y1 - y0
            # Floor balcony slab & subtle tropical rain-streak AO beneath it
            albedo[y0:y0 + 18, x0:x1] *= 0.96
            albedo[y0 + 18:y0 + 28, x0:x1] *= 0.84
            height[y0:y0 + 18, x0:x1] = 0.88

            # Centered recessed window + balcony door
            wx0 = x0 + int(w * 0.14)
            wx1 = x1 - int(w * 0.14)
            wy0 = y0 + int(h * 0.16)
            wy1 = y1 - int(h * 0.10)

            # Plaster frame surround
            albedo[wy0 - 5:wy1 + 5, wx0 - 5:wx1 + 5] = np.clip(pal * 1.04, 0, 240)
            pane, emi, g_rough = _make_window_pane(
                wy1 - wy0, wx1 - wx0, rng,
                glass_top=(76, 100, 120), glass_bot=(44, 58, 74), lit_prob=0.26
            )
            albedo[wy0:wy1, wx0:wx1] = pane
            emissive[wy0:wy1, wx0:wx1] = emi
            height[wy0:wy1, wx0:wx1] = 0.24
            rough[wy0:wy1, wx0:wx1] = g_rough

            # Fine cream/dark aluminum window mullions
            mx = (wx0 + wx1) // 2
            my = wy0 + int((wy1 - wy0) * 0.34)
            mull_col = [188, 188, 184] if b % 2 == 0 else [118, 124, 130]
            albedo[wy0:wy1, mx - 2:mx + 2] = mull_col
            albedo[my - 1:my + 2, wx0:wx1] = mull_col
            emissive[wy0:wy1, mx - 2:mx + 2] = 0.0
            emissive[my - 1:my + 2, wx0:wx1] = 0.0

            # Slender Saigon iron balcony balustrade over lower 34%
            ry0 = wy1 - int((wy1 - wy0) * 0.34)
            albedo[ry0:ry0 + 4, wx0 - 6:wx1 + 6] = [92, 96, 100]
            height[ry0:ry0 + 4, wx0 - 6:wx1 + 6] = 0.82
            for rx in range(wx0 - 4, wx1 + 5, 11):
                albedo[ry0:wy1, rx:rx + 2] = [88, 92, 96]
                emissive[ry0:wy1, rx:rx + 2] *= 0.2
                height[ry0:wy1, rx:rx + 2] = 0.76

    save_pbr_set("facade_tube_house", albedo, height, rough, normal_strength=3.2, emissive=emissive)


def gen_facade_shophouse() -> None:
    """Contemporary Saigon urban shophouse / mid-rise commercial facade."""
    rng = np.random.default_rng(601)
    broad = tileable_fbm(SIZE, 602, beta=2.3, min_freq=2, max_freq=24)
    med = tileable_fbm(SIZE, 603, beta=1.7, min_freq=10, max_freq=96)
    fine = tileable_fbm(SIZE, 604, beta=1.1, min_freq=32, max_freq=350)

    base = 212.0 + broad * 8.0 + med * 5.0 + fine * 3.0
    albedo = np.stack([base + 4.0, base + 1.0, base - 5.0], axis=-1)
    height = 0.74 + 0.04 * med + 0.03 * fine
    rough = np.clip(0.82 + 0.06 * med + 0.03 * fine, 0.66, 0.95)
    emissive = np.zeros((SIZE, SIZE, 3), dtype=np.float32)

    bays = 4
    floors = 4
    bw = SIZE // bays
    fh = SIZE // floors

    for f in range(floors):
        y0 = f * fh
        y1 = SIZE if f == floors - 1 else (f + 1) * fh
        h = y1 - y0
        # Stone cornice stringcourse & shadow
        albedo[y0:y0 + 22, :] = np.clip(albedo[y0:y0 + 22, :] * 1.03, 0, 242)
        albedo[y0 + 22:y0 + 30, :] *= 0.84
        height[y0:y0 + 22, :] = 0.90

        for b in range(bays):
            x0 = b * bw
            x1 = SIZE if b == bays - 1 else (b + 1) * bw
            w = x1 - x0
            # Subtle warm-cool variation on last bay
            if b == 3:
                albedo[y0:y1, x0:x1, 0] -= 7.0
                albedo[y0:y1, x0:x1, 2] += 5.0

            wx0 = x0 + int(w * 0.12)
            wx1 = x1 - int(w * 0.12)
            wy0 = y0 + int(h * 0.18)
            wy1 = y1 - int(h * 0.08)

            pane, emi, g_rough = _make_window_pane(
                wy1 - wy0, wx1 - wx0, rng,
                glass_top=(82, 112, 134), glass_bot=(44, 62, 78), lit_prob=0.30
            )
            albedo[wy0:wy1, wx0:wx1] = pane
            emissive[wy0:wy1, wx0:wx1] = emi
            height[wy0:wy1, wx0:wx1] = 0.25
            rough[wy0:wy1, wx0:wx1] = g_rough

            # Clean bronze-gray architectural mullions
            for frac in (0.33, 0.67):
                mx = wx0 + int((wx1 - wx0) * frac)
                albedo[wy0:wy1, mx - 2:mx + 2] = [108, 106, 102]
                emissive[wy0:wy1, mx - 2:mx + 2] = 0.0
            my = wy0 + int((wy1 - wy0) * 0.25)
            albedo[my - 2:my + 2, wx0:wx1] = [108, 106, 102]
            emissive[my - 2:my + 2, wx0:wx1] = 0.0

            # Glass spandrel / railing on bottom 24%
            ry0 = wy1 - int((wy1 - wy0) * 0.24)
            albedo[ry0:wy1, wx0:wx1] = albedo[ry0:wy1, wx0:wx1] * 0.55 + np.array([150, 166, 178], dtype=np.float32) * 0.45
            albedo[ry0:ry0 + 3, wx0:wx1] = [120, 124, 128]
            emissive[ry0:wy1, wx0:wx1] *= 0.35

    save_pbr_set("facade_shophouse", albedo, height, rough, normal_strength=3.0, emissive=emissive)


def gen_facade_villa_colonial() -> None:
    """Authentic Saigon French Colonial / Indochine butter-cream stucco & louvered green shutters."""
    rng = np.random.default_rng(701)
    broad = tileable_fbm(SIZE, 702, beta=2.4, min_freq=2, max_freq=24)
    med = tileable_fbm(SIZE, 703, beta=1.7, min_freq=8, max_freq=88)
    fine = tileable_fbm(SIZE, 704, beta=1.1, min_freq=32, max_freq=350)

    # Saigon heritage limewash ochre-cream
    r = 224.0 + broad * 9.0 + med * 5.0 + fine * 3.5
    g = 205.0 + broad * 8.0 + med * 4.5 + fine * 3.0
    b = 162.0 + broad * 7.0 + med * 4.0 + fine * 3.0
    albedo = np.stack([r, g, b], axis=-1)
    height = 0.74 + 0.04 * med + 0.03 * fine
    rough = np.clip(0.88 + 0.05 * med + 0.03 * fine, 0.74, 0.97)
    emissive = np.zeros((SIZE, SIZE, 3), dtype=np.float32)

    bays = 4
    floors = 3
    bw = SIZE // bays
    fh = SIZE // floors

    for f in range(floors):
        y0 = f * fh
        y1 = SIZE if f == floors - 1 else (f + 1) * fh
        h = y1 - y0
        # Classic ivory molding stringcourse
        albedo[y0:y0 + 18, :] = [235, 229, 212]
        albedo[y0 + 18:y0 + 26, :] *= 0.84
        height[y0:y0 + 18, :] = 0.90

        for b_i in range(bays):
            x0 = b_i * bw
            x1 = SIZE if b_i == bays - 1 else (b_i + 1) * bw
            w = x1 - x0
            wx0, wx1 = x0 + int(w * 0.22), x1 - int(w * 0.22)
            wy0, wy1 = y0 + int(h * 0.18), y1 - int(h * 0.10)

            # Ivory architrave surround & sill
            albedo[wy0 - 10:wy1 + 10, wx0 - 10:wx1 + 10] = [234, 228, 214]
            height[wy0 - 10:wy1 + 10, wx0 - 10:wx1 + 10] = 0.82

            pane, emi, g_rough = _make_window_pane(
                wy1 - wy0, wx1 - wx0, rng,
                glass_top=(68, 86, 94), glass_bot=(40, 52, 58), lit_prob=0.25
            )
            albedo[wy0:wy1, wx0:wx1] = pane
            emissive[wy0:wy1, wx0:wx1] = emi
            height[wy0:wy1, wx0:wx1] = 0.25
            rough[wy0:wy1, wx0:wx1] = g_rough

            # Classic Indochine forest-green wooden louvered shutters flanking window
            sw = int(w * 0.12)
            for sx0, sx1 in ((wx0 - sw, wx0), (wx1, wx1 + sw)):
                sx0c, sx1c = max(x0 + 4, sx0), min(x1 - 4, sx1)
                albedo[wy0:wy1, sx0c:sx1c] = [48, 88, 64]
                height[wy0:wy1, sx0c:sx1c] = 0.80
                rough[wy0:wy1, sx0c:sx1c] = 0.78
                for ly in range(wy0 + 5, wy1 - 5, 7):
                    albedo[ly:ly + 3, sx0c + 2:sx1c - 2] = [34, 66, 48]
                    height[ly:ly + 3, sx0c + 2:sx1c - 2] = 0.68

    save_pbr_set("facade_villa_colonial", albedo, height, rough, normal_strength=3.2, emissive=emissive)


def gen_facade_modern_tower() -> None:
    """Sleek Saigon Grade-A Low-E glass curtain-wall tower with organic sky reflections (no grid noise)."""
    rng = np.random.default_rng(801)
    broad = tileable_fbm(SIZE, 802, beta=2.5, min_freq=2, max_freq=18)
    fine = tileable_fbm(SIZE, 803, beta=1.2, min_freq=24, max_freq=256)

    albedo = np.zeros((SIZE, SIZE, 3), dtype=np.float32)
    height = np.full((SIZE, SIZE), 0.35, dtype=np.float32)
    rough = np.full((SIZE, SIZE), 0.14, dtype=np.float32)
    emissive = np.zeros((SIZE, SIZE, 3), dtype=np.float32)

    floors = 8
    bays = 10
    fh = SIZE // floors
    bw = SIZE // bays

    for f in range(floors):
        y0 = f * fh
        y1 = SIZE if f == floors - 1 else (f + 1) * fh
        h = y1 - y0
        spandrel_h = int(h * 0.24)

        for b in range(bays):
            x0 = b * bw
            x1 = SIZE if b == bays - 1 else (b + 1) * bw
            w = x1 - x0

            # Smooth vertical sky reflection + subtle unit-to-unit architectural glass tilt variation
            tilt = rng.uniform(-9.0, 9.0) + float(broad[y0 + h // 2, x0 + w // 2]) * 7.0
            pane, emi, g_rough = _make_window_pane(
                h - spandrel_h, w, rng,
                glass_top=(84 + tilt, 122 + tilt, 152 + tilt),
                glass_bot=(48 + tilt * 0.6, 78 + tilt * 0.6, 108 + tilt * 0.6),
                lit_prob=0.30
            )
            albedo[y0:y1 - spandrel_h, x0:x1] = pane
            emissive[y0:y1 - spandrel_h, x0:x1] = emi
            rough[y0:y1 - spandrel_h, x0:x1] = g_rough

            # Tinted metallic spandrel glass band hiding floor slab
            sp_c = np.array([34, 54, 72], dtype=np.float32) + tilt * 0.4
            albedo[y1 - spandrel_h:y1, x0:x1] = sp_c
            rough[y1 - spandrel_h:y1, x0:x1] = 0.26
            height[y1 - spandrel_h:y1, x0:x1] = 0.48

            # Fine brushed silver-slate aluminum vertical mullion
            albedo[y0:y1, x0:x0 + 4] = [148, 158, 168]
            emissive[y0:y1, x0:x0 + 4] = 0.0
            height[y0:y1, x0:x0 + 4] = 0.80
            rough[y0:y1, x0:x0 + 4] = 0.36

        # Crisp horizontal transom mullion
        albedo[y0:y0 + 3, :] = [142, 152, 162]
        albedo[y1 - spandrel_h:y1 - spandrel_h + 3, :] = [132, 144, 156]
        emissive[y0:y0 + 3, :] = 0.0
        height[y0:y0 + 3, :] = 0.78

    albedo += fine[:, :, None] * 1.6
    save_pbr_set("facade_modern_tower", albedo, height, rough, normal_strength=2.2, emissive=emissive)


def gen_facade_industrial() -> None:
    """Weathered Saigon industrial / logistics warehouse corrugated steel wall + upper louvers."""
    y = np.linspace(0, 1, SIZE, endpoint=False)[:, None]
    x = np.linspace(0, 1, SIZE, endpoint=False)[None, :]
    ribs = 0.5 + 0.5 * np.cos(2.0 * np.pi * x * 72.0)

    broad = tileable_fbm(SIZE, 901, beta=2.2, min_freq=2, max_freq=24)
    fine = tileable_fbm(SIZE, 902, beta=1.2, min_freq=28, max_freq=320)

    base = (176.0 + broad * 10.0 + fine * 4.0) * (0.88 + 0.12 * ribs)
    albedo = np.stack([base - 2.0, base, base + 4.0], axis=-1)
    height = 0.48 * ribs + 0.08 * broad + 0.04 * fine
    rough = np.clip(0.58 + 0.14 * (1.0 - ribs) + 0.08 * broad, 0.38, 0.86)
    emissive = np.zeros((SIZE, SIZE, 3), dtype=np.float32)

    # Lower concrete plinth wall
    plinth = int(SIZE * 0.76)
    albedo[plinth:, :] = (162.0 + broad[plinth:, :] * 9.0 + fine[plinth:, :] * 5.0)[:, :, None]
    height[plinth:, :] = 0.65
    rough[plinth:, :] = 0.88

    # Upper clerestory ventilation ribbon window
    wy0, wy1 = int(SIZE * 0.14), int(SIZE * 0.28)
    albedo[wy0:wy1, :] = [64, 82, 98]
    height[wy0:wy1, :] = 0.25
    rough[wy0:wy1, :] = 0.22
    emissive[wy0:wy1, :] = [165, 185, 205]
    for mx in range(0, SIZE, 64):
        albedo[wy0:wy1, mx:mx + 6] = [130, 138, 146]
        emissive[wy0:wy1, mx:mx + 6] = 0.0

    save_pbr_set("facade_industrial", albedo, height, rough, normal_strength=3.2, emissive=emissive)


def main() -> int:
    PBR_DIR.mkdir(parents=True, exist_ok=True)
    # Remove stray Windows desktop.ini if present
    ini = PBR_DIR / "desktop.ini"
    if ini.exists():
        ini.unlink()
        print("  [CLEAN] Removed stray assets/pbr/desktop.ini")

    print("[PBR GEN] Generating photorealistic zero-checkerboard Saigon PBR textures...")
    gen_roof_concrete()
    gen_roof_terracotta()
    gen_roof_metal()
    gen_facade_apartment()
    gen_facade_tube_house()
    gen_facade_shophouse()
    gen_facade_villa_colonial()
    gen_facade_modern_tower()
    gen_facade_industrial()
    print("[PBR GEN] Done! All 9 PBR sets written to assets/pbr/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

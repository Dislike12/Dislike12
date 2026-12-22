#!/usr/bin/env python3
"""Build the royal-purple LED dot-matrix portrait and the award crop.

The script is deterministic. It reads the untouched reference photograph at
assets/original-photo-reference/kaif-trophy.webp and never modifies it.

What it does:
  * Portrait: crops the photo to a 2:3 frame, derives luminance and local
    contrast with OpenCV, samples the photo into LED cells, maps each cell to
    a royal-purple / lavender / champagne-gold palette and draws circular LEDs
    with Pillow. No face is reconstructed, replaced or reshaped.
  * Localized tonal balance on the photo, before halftone: photo-derived masks
    isolate the shirt, neck, hands and trophy. Each mask applies channel
    balancing (cuts yellow, cools the tone), a highlight-compression curve and
    a small local-contrast restore on the crop pixels. The corrected photo is
    then sampled into LED cells, so the dot-matrix treatment is applied after
    the correction. The face, hair, beard, backdrop and composition keep the
    exact base pixels.
  * Award: crops the photographed Best Solution trophy, applies a mild
    contrast lift and saves a clean PNG for the achievement card.

Usage:
  python3 profile/scripts/generate_portrait.py
  python3 profile/scripts/generate_portrait.py --only portrait
  python3 profile/scripts/generate_portrait.py --only award
  python3 profile/scripts/generate_portrait.py --preview /tmp/portrait-preview.png
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[2]
THEME = json.loads((ROOT / "profile" / "config" / "theme.json").read_text(encoding="utf-8"))
CFG = THEME["portrait"]

SOURCE = ROOT / CFG["source"]
PORTRAIT_OUT = ROOT / CFG["output"]
AWARD_OUT = ROOT / CFG["awardOutput"]
OUT_W, OUT_H = CFG["size"]
SS = 2  # supersampling factor for smooth LED edges

# Champagne gold -> lavender -> royal purple -> deep indigo, mapped from tone.
# The face is capped at 0.82 (lavender/ivory only); graded regions stay below
# 0.81, so gold is never reached there and gold stops are kept intact.
STOPS = [
    (0.00, (18, 8, 44)),
    (0.10, (34, 16, 72)),
    (0.24, (58, 28, 108)),
    (0.40, (95, 52, 170)),
    (0.56, (133, 86, 208)),
    (0.70, (169, 135, 237)),
    (0.81, (217, 200, 250)),
    (0.89, (232, 189, 98)),
    (1.00, (245, 217, 149)),
]

# Silver-purple trophy palette: keeps the cup, plate and lettering readable
# and stays in lavender / silver tones with a restrained champagne top.
TROPHY_STOPS = [
    (0.00, (18, 8, 44)),
    (0.12, (40, 20, 82)),
    (0.26, (68, 42, 128)),
    (0.42, (104, 74, 172)),
    (0.58, (142, 114, 208)),
    (0.72, (178, 154, 228)),
    (0.84, (208, 192, 238)),
    (0.94, (230, 220, 244)),
    (1.00, (242, 228, 208)),
]

# Dusty-lavender shirt palette: lower saturation than the face palette, so the
# shirt reads as muted lavender fabric with neutral depth instead of neon violet.
SHIRT_STOPS = [
    (0.00, (18, 8, 44)),
    (0.15, (36, 26, 64)),
    (0.30, (64, 52, 98)),
    (0.42, (89, 73, 127)),
    (0.52, (111, 93, 152)),
    (0.62, (132, 115, 173)),
    (0.74, (153, 139, 191)),
    (0.86, (176, 166, 208)),
    (0.96, (196, 190, 222)),
    (1.00, (208, 204, 230)),
]

# Source-composition regions in normalized crop coordinates. They only choose
# LED density/radius; they never change the face or add pixels.
FACE = (0.505, 0.300, 0.170, 0.150)   # cx, cy, rx, ry
HAIR = (0.500, 0.185, 0.215, 0.150)
BODY_POLYGON = np.array(
    [
        (0.02, 1.00), (0.00, 0.74), (0.10, 0.57), (0.27, 0.45),
        (0.46, 0.41), (0.68, 0.42), (0.90, 0.50), (1.00, 0.60),
        (1.00, 1.00),
    ],
    dtype=np.float32,
)

DENSITY = {
    "face": {"cols": 144, "radius": 0.365, "value_scale": 1.0},
    "hair": {"cols": 156, "radius": 0.318, "value_scale": 1.0},
    "body": {"cols": 172, "radius": 0.292, "value_scale": 1.0},
    "background": {"cols": 136, "radius": 0.240, "value_scale": 0.46},
}

# Shirt region: white fabric below the neck. The mask is built from the photo
# (bright, low-saturation pixels) minus two manual polygons in normalized crop
# coordinates that protect the trophy and the base with the holding hand.
SHIRT_RULES = {"gray_min": 0.48, "sat_max": 0.26, "y_min": 0.375, "hole_max": 9000}
SHIRT_EXCLUDE = [
    [(0.134, 0.699), (0.341, 0.694), (0.404, 0.788), (0.330, 0.860), (0.139, 0.861), (0.069, 0.788)],
    [(0.103, 0.852), (0.478, 0.812), (0.532, 0.915), (0.407, 1.000), (0.115, 1.000), (0.084, 0.901)],
]
# Localized grading masks in normalized crop coordinates. They only choose
# where a tonal curve applies; they never add, move or reshape pixels.
# Follows the whole open collar: neck, inner collar rim and the V tip, so no
# bright skin or rim pixels stay outside the neck grade.
NECK_POLY = [(0.420, 0.418), (0.448, 0.404), (0.520, 0.408), (0.588, 0.397),
             (0.618, 0.405), (0.636, 0.440), (0.636, 0.478), (0.614, 0.530),
             (0.585, 0.578), (0.554, 0.616), (0.540, 0.614), (0.512, 0.574),
             (0.478, 0.528), (0.443, 0.476), (0.423, 0.448)]
THUMB_POLY = [(0.745, 0.730), (0.795, 0.730), (0.810, 0.775), (0.855, 0.790),
              (0.888, 0.830), (0.880, 0.900), (0.840, 0.915), (0.780, 0.920),
              (0.710, 0.905), (0.700, 0.860), (0.715, 0.815), (0.735, 0.800)]
HOLD_POLY = [(0.085, 0.900), (0.160, 0.880), (0.390, 0.895), (0.405, 0.950),
             (0.350, 1.000), (0.140, 1.000), (0.080, 0.950)]
TROPHY_POLYS = [
    [(0.190, 0.685), (0.375, 0.678), (0.430, 0.780), (0.360, 0.865),
     (0.190, 0.868), (0.105, 0.780)],
    [(0.130, 0.835), (0.450, 0.800), (0.475, 0.900), (0.410, 0.940),
     (0.160, 0.960), (0.115, 0.875)],
]

# Photo-domain channel balance (R, G, B gain) applied per masked region on the
# crop pixels before halftone. It cuts the yellow cast (lower red/green) and
# cools the tone slightly (blue held) without touching luminance structure.
CHANNEL_GAIN = {
    "shirt": (0.93, 0.90, 1.00),
    "neck": (0.95, 0.94, 1.04),
    "hand": (0.94, 0.93, 1.04),
    "trophy": (0.95, 0.94, 1.04),
}
# Photo-domain tone curves (offset, gain, knee, knee_scale): move a region into
# its target tone band and compress only the top highlights. They act on the
# photo luminance before sampling, so the halftone is drawn from corrected
# tones. The neck curve lifts shadows and keeps midtone detail (darker than the
# shirt, never near black).
TONE_CURVE = {
    "shirt": (0.05, 0.58, 0.52, 0.46),
    "neck": (0.14, 0.56, 0.45, 0.50),
    "hand": (0.14, 0.55, 0.46, 0.45),
    "trophy": (0.10, 0.58, 0.50, 0.42),
}
# Local-contrast restore after compression, split into a fine and a mid scale,
# so fabric folds, seams, collar edges and lettering keep natural variation.
DETAIL_BOOST = {"shirt": 0.55, "neck": 0.34, "hand": 0.26, "trophy": 0.40}
DETAIL_FINE_SIGMA = 5.0
DETAIL_MID_SIGMA = 18.0
# Soft mask edge (crop pixels); keeps neck, collar and shirt transitions smooth.
MASK_BLUR_SIGMA = 2.8

# Shirt cells fill the full LED cell with a muted lavender tone colour and a
# slightly brighter LED dot on top, so folds stay smooth without bright shine.
SHIRT_SHINE = 1.03
SHIRT_DOT = (0.335, 0.040)
SHIRT_GAIN = 0.88
# Hands and trophy fill only part of each cell (cover, colour gain) so their
# halftone dots stay visible while shadows no longer crush to black.
HAND_FILL = (0.62, 0.74)
TROPHY_FILL = (0.82, 0.60)


def palette(values: np.ndarray, stops=STOPS) -> np.ndarray:
    """Map tone (0..1) to LED colours without dithering."""
    positions = np.array([p for p, _ in stops], dtype=np.float32)
    colors = np.array([c for _, c in stops], dtype=np.float32)
    result = np.empty(values.shape + (3,), dtype=np.uint8)
    for channel in range(3):
        result[..., channel] = np.interp(values, positions, colors[:, channel]).round().astype(np.uint8)
    return result


def face_mask(width: int, height: int) -> np.ndarray:
    """Soft weight around the photographed face (not a face edit)."""
    mask = np.zeros((height, width), dtype=np.float32)
    cx, cy, rx, ry = FACE
    cv2.ellipse(
        mask,
        (int(width * cx), int(height * cy)),
        (int(width * rx), int(height * ry)),
        0, 0, 360, 1.0, -1,
    )
    return cv2.GaussianBlur(mask, (0, 0), width * 0.022)


def process_photo(bgr: np.ndarray) -> np.ndarray:
    """Lift local facial contrast and compress highlights; keep identity."""
    gray_u8 = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    gray = gray_u8.astype(np.float32) / 255.0
    clahe = cv2.createCLAHE(clipLimit=2.6, tileGridSize=(10, 10)).apply(gray_u8).astype(np.float32) / 255.0
    fmask = face_mask(gray.shape[1], gray.shape[0])

    # Local contrast matters most on the face; broad lighting stays natural.
    local_weight = 0.22 + 0.56 * fmask
    local = gray * (1.0 - local_weight) + clahe * local_weight
    fine = cv2.GaussianBlur(local, (0, 0), 1.6)
    medium = cv2.GaussianBlur(local, (0, 0), 11.0)
    detail = (local - fine) * 0.34 + (local - medium) * 0.16
    enhanced = np.clip(local + detail * (0.62 + 0.95 * fmask), 0.0, 1.0)

    # A gentle S-curve on the face deepens eyes, brows, moustache and beard so
    # the identity features stay readable at LED sampling density.
    s_curve = enhanced + 0.20 * (enhanced - 0.5) * (1.0 - np.abs(2.0 * enhanced - 1.0))
    enhanced = np.clip(enhanced * (1.0 - fmask) + s_curve * fmask, 0.0, 1.0)

    # Lift deep shadows slightly, compress the brightest shirt highlights so
    # they read as champagne gold instead of clipping to white.
    lifted = np.where(enhanced < 0.55, np.power(enhanced, 0.86), enhanced)
    blended = np.clip(0.72 * lifted + 0.28 * enhanced, 0.0, 1.0)
    return np.clip(np.where(blended > 0.86, 0.86 + (blended - 0.86) * 0.74, blended), 0.0, 1.0)


def sample_cells(luminance: np.ndarray, cols: int) -> np.ndarray:
    """Area sampling that keeps dark strokes and restrains highlights."""
    rows = round(cols * OUT_H / OUT_W)
    sub = 6
    scaled = cv2.resize(luminance, (cols * sub, rows * sub), interpolation=cv2.INTER_AREA)
    cells = scaled.reshape(rows, sub, cols, sub).transpose(0, 2, 1, 3).reshape(rows, cols, sub * sub)
    mean = cells.mean(axis=2)
    high = np.percentile(cells, 82, axis=2)
    grid = 0.88 * mean + 0.12 * high
    # Keep neighbouring face dots from merging into one flat patch after resize.
    base = cv2.GaussianBlur(grid.astype(np.float32), (0, 0), 0.75)
    return np.clip(grid + 0.26 * (grid - base), 0.0, 1.0)


def shirt_mask(crop_bgr: np.ndarray, protect: bool = True) -> np.ndarray:
    """Return a 0/1 mask of the shirt in crop pixel coordinates."""
    h, w = crop_bgr.shape[:2]
    gray = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255.0
    sat = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2HSV).astype(np.float32)[..., 1] / 255.0
    yy = np.arange(h, dtype=np.float32)[:, None] / h
    mask = (
        (gray > SHIRT_RULES["gray_min"])
        & (sat < SHIRT_RULES["sat_max"])
        & (yy > SHIRT_RULES["y_min"])
    ).astype(np.uint8)
    if protect:
        exclude = np.zeros((h, w), dtype=np.uint8)
        polys = [
            np.round(np.array(poly, dtype=np.float32) * [w, h]).astype(np.int32)
            for poly in SHIRT_EXCLUDE
        ]
        cv2.fillPoly(exclude, polys, 1)
        mask[exclude == 1] = 0
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((17, 17), np.uint8))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    if count <= 1:
        return np.zeros((h, w), dtype=np.float32)
    largest = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    keep = (labels == largest).astype(np.uint8)
    # Fill only small holes (fabric creases); keep large gaps such as the hand.
    flood = keep.copy()
    ffmask = np.zeros((h + 2, w + 2), dtype=np.uint8)
    cv2.floodFill(flood, ffmask, (0, 0), 2)
    holes = (flood != 2).astype(np.uint8)
    hcount, hlabels, hstats, _ = cv2.connectedComponentsWithStats(holes)
    for i in range(1, hcount):
        if hstats[i, cv2.CC_STAT_AREA] < SHIRT_RULES["hole_max"]:
            keep[hlabels == i] = 1
    return keep.astype(np.float32)


def curve_tone(tone: np.ndarray, curve: tuple[float, float, float, float]) -> np.ndarray:
    """Apply an offset/gain curve with a soft highlight knee."""
    offset, gain, knee, knee_scale = curve
    t = offset + gain * tone
    return np.clip(np.where(t > knee, knee + (t - knee) * knee_scale, t), 0.0, 1.0)


def mask_on_grid(mask: np.ndarray, cols: int, rows: int) -> np.ndarray:
    """Resize a crop-resolution mask to LED cells as soft 0..1 weights."""
    return np.clip(cv2.resize(mask, (cols, rows), interpolation=cv2.INTER_AREA), 0.0, 1.0)


def region_masks(crop_bgr: np.ndarray) -> dict[str, np.ndarray]:
    """Build localized grading masks (shirt, neck, hands, trophy) from the photo."""
    h, w = crop_bgr.shape[:2]
    # Skin is warm (red above blue); shirt and trophy metal are neutral or cool.
    warm = crop_bgr[..., 2].astype(np.int32) - crop_bgr[..., 0].astype(np.int32)

    def poly(points: list[tuple[float, float]]) -> np.ndarray:
        m = np.zeros((h, w), np.uint8)
        cv2.fillPoly(m, [np.round(np.array(points, np.float32) * [w, h]).astype(np.int32)], 1)
        return m

    # Skin in the collar opening is warm (red above blue); the collar fabric and
    # rim are near-neutral. Split the opening by warmth so skin gets the neck
    # grade and collar fabric stays with the shirt.
    opening = poly(NECK_POLY) > 0
    neck = opening & (warm > 14)
    collar = opening & ~neck
    thumb = (poly(THUMB_POLY) > 0) & (warm > 6)
    hold = (poly(HOLD_POLY) > 0) & (warm > 6)
    hand = (thumb | hold).astype(np.uint8)
    trophy = np.zeros((h, w), np.uint8)
    for points in TROPHY_POLYS:
        trophy |= poly(points)
    trophy = (trophy > 0) & (hand == 0)
    # Shirt includes the collar rim, so no bright rim pixels stay ungraded.
    shirt = ((shirt_mask(crop_bgr, protect=False) > 0.5) | collar) & ~neck & ~trophy & (hand == 0)

    def soft(m: np.ndarray) -> np.ndarray:
        return np.clip(cv2.GaussianBlur(m.astype(np.float32), (0, 0), MASK_BLUR_SIGMA), 0.0, 1.0)

    masks = {
        "shirt": soft(shirt),
        "neck": soft(neck),
        "hand": soft(hand),
        "trophy": soft(trophy),
    }
    # Keep the weights additive so overlapping soft edges cannot double-grade.
    total = sum(masks.values())
    scale = np.maximum(total, 1.0)
    return {name: (m / scale).astype(np.float32) for name, m in masks.items()}


def grade_photo(crop_bgr: np.ndarray, base_lum: np.ndarray, masks: dict[str, np.ndarray]) -> np.ndarray:
    """Apply localized channel balance and tone curves on the photo luminance.

    This runs on crop pixels, before LED sampling. Outside the masks the result
    is identical to base_lum, so face, hair, beard and backdrop are untouched.
    """
    rgb = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
    luma_w = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
    raw_lum = rgb @ luma_w
    balanced = rgb.copy()
    for name, gain in CHANNEL_GAIN.items():
        weight = masks[name][..., None]
        balanced = balanced * (1.0 - weight) + rgb * np.array(gain, np.float32) * weight
    balanced = np.clip(balanced, 0.0, 1.0)
    bal_lum = balanced @ luma_w
    # Carry the channel-balance exposure change onto the enhanced luminance.
    lum = base_lum * (bal_lum / np.maximum(raw_lum, 1e-3))
    lum = np.clip(lum, 0.0, 1.0)
    fine = lum - cv2.GaussianBlur(lum, (0, 0), DETAIL_FINE_SIGMA)
    mid = lum - cv2.GaussianBlur(lum, (0, 0), DETAIL_MID_SIGMA)
    detail = 0.55 * fine + 0.45 * mid
    graded = lum.copy()
    for name, curve in TONE_CURVE.items():
        weight = masks[name]
        graded = graded * (1.0 - weight) + curve_tone(lum, curve) * weight
    boost = np.zeros_like(lum)
    for name, amount in DETAIL_BOOST.items():
        boost += amount * masks[name]
    graded = np.clip(graded + detail * boost, 0.0, 1.0)
    # Keep untouched areas exactly at the base luminance.
    covered = np.clip(sum(masks.values()), 0.0, 1.0)
    return base_lum * (1.0 - covered) + graded * covered


def region_at(x: float, y: float) -> str:
    fcx, fcy, frx, fry = FACE
    if ((x - fcx) / frx) ** 2 + ((y - fcy) / fry) ** 2 <= 1.0:
        return "face"
    hcx, hcy, hrx, hry = HAIR
    if ((x - hcx) / hrx) ** 2 + ((y - hcy) / hry) ** 2 <= 1.0 and y < 0.31:
        return "hair"
    if cv2.pointPolygonTest(BODY_POLYGON, (float(x), float(y)), False) >= 0:
        return "body"
    return "background"


def render(grids: dict[str, np.ndarray], masks: dict[str, np.ndarray] | None = None) -> Image.Image:
    canvas_w, canvas_h = OUT_W * SS, OUT_H * SS
    # Clean composited backdrop: deep royal violet radial gradient.
    yy, xx = np.mgrid[0:canvas_h, 0:canvas_w].astype(np.float32)
    nx = (xx / canvas_w) - 0.5
    ny = (yy / canvas_h) - 0.42
    dist = np.sqrt((nx / 0.72) ** 2 + (ny / 0.62) ** 2)
    glow = np.clip(1.0 - dist, 0.0, 1.0) ** 1.6
    bg = np.empty((canvas_h, canvas_w, 3), dtype=np.uint8)
    # edge #170B36 -> centre #2E1958
    bg[..., 0] = (23 + 23 * glow).astype(np.uint8)
    bg[..., 1] = (11 + 14 * glow).astype(np.uint8)
    bg[..., 2] = (54 + 34 * glow).astype(np.uint8)
    image = Image.fromarray(bg, "RGB")

    body_pack = None
    if masks is not None:
        rows, cols = grids["body"].shape
        w_neck = mask_on_grid(masks["neck"], cols, rows)
        w_shirt = mask_on_grid(masks["shirt"], cols, rows)
        w_hand = mask_on_grid(masks["hand"], cols, rows)
        w_trophy = mask_on_grid(masks["trophy"], cols, rows)
        # Tones are already corrected on the photo before sampling; this pass
        # maps them to the palette (dusty lavenders for the shirt, silver for
        # the trophy) and dot sizes.
        tone = np.clip(grids["body"], 0.0, 1.0)
        base_colors = palette(tone).astype(np.float32)
        shirt_colors = palette(tone, SHIRT_STOPS).astype(np.float32)
        silver = palette(tone, TROPHY_STOPS).astype(np.float32)
        colors = base_colors * (1.0 - w_shirt[..., None]) + shirt_colors * w_shirt[..., None]
        colors = colors * (1.0 - w_trophy[..., None]) + silver * w_trophy[..., None]
        # Dots stay slightly larger in neck, hands and trophy so the LED grid
        # keeps detail there and does not read as crushed shadow.
        dot_factor = 0.292 + 0.025 * tone
        dot_factor = dot_factor * (1.0 - w_hand) + (0.400 + 0.020 * tone) * w_hand
        dot_factor = dot_factor * (1.0 - w_trophy) + (0.370 + 0.020 * tone) * w_trophy
        dot_factor = dot_factor * (1.0 - w_neck) + (0.330 + 0.025 * tone) * w_neck
        fill_weight = np.maximum.reduce([
            w_shirt,
            w_hand * HAND_FILL[0],
            w_trophy * TROPHY_FILL[0],
        ])
        fill_gain = np.where(
            w_shirt >= np.maximum(w_hand, w_trophy), SHIRT_GAIN,
            np.where(w_trophy >= w_hand, TROPHY_FILL[1], HAND_FILL[1]),
        )
        body_pack = {
            "tone": tone, "colors": colors, "dot_factor": dot_factor,
            "w_shirt": w_shirt, "w_neck": w_neck, "w_hand": w_hand,
            "w_trophy": w_trophy,
        }

        # Seamless cell fill under the LED dots: the shirt fills fully, hands
        # and trophy fill partially, so folds stay smooth and dark gaps vanish.
        overlay = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
        odraw = ImageDraw.Draw(overlay)
        pitch = canvas_w / cols
        for row in range(rows):
            top = round(row * pitch)
            bottom = round((row + 1) * pitch)
            y_norm = ((row + 0.5) * pitch) / canvas_h
            for col in range(cols):
                weight = float(fill_weight[row, col])
                if weight <= 0.02:
                    continue
                x_norm = ((col + 0.5) * pitch) / canvas_w
                if region_at(x_norm, y_norm) != "body":
                    continue
                cell = np.clip(colors[row, col] * float(fill_gain[row, col]), 0.0, 255.0)
                odraw.rectangle(
                    (round(col * pitch), top, round((col + 1) * pitch), bottom),
                    fill=(int(cell[0]), int(cell[1]), int(cell[2]), int(round(255 * weight))),
                )
        image = Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")
    draw = ImageDraw.Draw(image)

    for region, grid in grids.items():
        rows, cols = grid.shape
        pitch = canvas_w / cols
        spec = DENSITY[region]
        radius_factor = spec["radius"]
        # Background tone is pulled down so the stage text stays quiet and the
        # person (face, shirt, trophy) carries the portrait.
        tone = np.clip(grid * spec["value_scale"], 0.0, 1.0)
        if region == "face":
            # Keep the face in lavender/ivory tones only.
            tone = np.minimum(tone, 0.82)
        if masks is not None and region == "face":
            w_neck = mask_on_grid(masks["neck"], cols, rows)
            colors = palette(tone)
            dot_factor = (radius_factor + 0.025 * tone) * (1.0 - w_neck) + (0.330 + 0.025 * tone) * w_neck
        elif region == "body" and body_pack is not None:
            tone = body_pack["tone"]
            colors = body_pack["colors"]
            dot_factor = body_pack["dot_factor"]
        else:
            colors = palette(tone)
            dot_factor = radius_factor + 0.025 * tone
        w_shirt_cells = body_pack["w_shirt"] if (region == "body" and body_pack is not None) else None
        w_soft_cells = None
        if region == "body" and body_pack is not None:
            w_soft_cells = np.maximum.reduce([
                body_pack["w_shirt"], body_pack["w_hand"], body_pack["w_trophy"],
            ])
        for row in range(rows):
            cy = (row + 0.5) * pitch
            y_norm = cy / canvas_h
            # Stagger odd rows by half a cell (hex-like dots) so the LED rows do
            # not line up into visible horizontal grid lines.
            row_shift = 0.5 * pitch if row % 2 else 0.0
            for col in range(cols):
                cx = (col + 0.5) * pitch + row_shift
                if region_at(cx / canvas_w, y_norm) != region:
                    continue
                value = float(tone[row, col])
                radius = pitch * float(dot_factor[row, col])
                color_arr = colors[row, col].astype(np.float32)
                if w_shirt_cells is not None:
                    weight = float(w_shirt_cells[row, col])
                    if weight > 0.02:
                        radius = pitch * (
                            (radius_factor + 0.025 * value) * (1.0 - weight)
                            + (SHIRT_DOT[0] + SHIRT_DOT[1] * value) * weight
                        )
                        color_arr = np.minimum(
                            color_arr * (1.0 + (SHIRT_SHINE - 1.0) * weight), 255.0,
                        )
                color = tuple(int(v) for v in color_arr)
                draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=color)
                graded_cell = w_soft_cells is not None and float(w_soft_cells[row, col]) > 0.5
                if float(grid[row, col]) > 0.52 and region != "background" and not graded_cell:
                    hi_r = radius * 0.13
                    highlight = tuple(min(255, int(v * 1.08 + 6)) for v in color)
                    draw.ellipse(
                        (cx - radius * 0.22 - hi_r, cy - radius * 0.22 - hi_r,
                         cx - radius * 0.22 + hi_r, cy - radius * 0.22 + hi_r),
                        fill=highlight,
                    )
    return image.resize((OUT_W, OUT_H), Image.Resampling.LANCZOS)


def build_portrait(output: Path) -> None:
    bgr = cv2.imread(str(SOURCE), cv2.IMREAD_COLOR)
    if bgr is None:
        raise SystemExit(f"Could not read {SOURCE}")
    x0, y0, x1, y1 = CFG["crop"]
    crop = bgr[y0:y1, x0:x1]
    h, w = crop.shape[:2]
    if abs(w / h - 2 / 3) > 0.005:
        raise SystemExit(f"Portrait crop must be 2:3, got {w}x{h}")
    masks = region_masks(crop)
    base_lum = process_photo(crop)
    # Localized tonal correction happens on the photo luminance, before the LED
    # sampling (halftone) is applied.
    luminance = grade_photo(crop, base_lum, masks)
    base_grids = {region: sample_cells(base_lum, spec["cols"]) for region, spec in DENSITY.items()}
    grids = {region: sample_cells(luminance, spec["cols"]) for region, spec in DENSITY.items()}
    # The backdrop is sampled from a strongly blurred copy, so the event text
    # becomes a soft texture and does not compete with the face.
    soft = cv2.GaussianBlur(luminance, (0, 0), 26.0) * 0.62
    soft_base = cv2.GaussianBlur(base_lum, (0, 0), 26.0) * 0.62
    grids["background"] = sample_cells(soft, DENSITY["background"]["cols"])
    base_grids["background"] = sample_cells(soft_base, DENSITY["background"]["cols"])
    output.parent.mkdir(parents=True, exist_ok=True)

    base = render(base_grids)
    fixed = render(grids, masks)

    # Blend the corrected render into the localized regions (shirt, neck,
    # hands, trophy) only, so the face, hair, beard, backdrop and composition
    # keep the exact base pixels.
    grade_mask = np.clip(
        masks["shirt"] + masks["neck"] + masks["hand"] + masks["trophy"], 0.0, 1.0,
    )
    alpha_mask = cv2.resize(grade_mask, (OUT_W, OUT_H), interpolation=cv2.INTER_LINEAR)
    alpha = cv2.GaussianBlur(alpha_mask, (0, 0), 1.6)
    alpha = np.clip(alpha, 0.0, 1.0)[..., None]
    blended = (
        np.asarray(base, dtype=np.float32) * (1.0 - alpha)
        + np.asarray(fixed, dtype=np.float32) * alpha
    )
    blended_u8 = np.clip(blended + 0.5, 0.0, 255.0).astype(np.uint8)

    # The LED image uses a controlled palette; no dither keeps every LED edge
    # clean, retains facial detail and cuts the PNG size by ~75%. The palette
    # comes from the base render plus a small set of shirt shades; shirt pixels
    # snap to the nearest entry and every other pixel keeps the exact base
    # palette index.
    base_q = base.quantize(colors=128, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    base_palette = base_q.getpalette()[: 128 * 3]
    palette_rgb = np.array(base_palette, dtype=np.int32).reshape(128, 3)
    indices = np.array(base_q, dtype=np.uint8)
    shirt_px = alpha[..., 0] > 0.02
    ys = np.where(shirt_px.any(axis=1))[0]
    if ys.size:
        rows_y = slice(int(ys[0]), int(ys[-1]) + 1)
        shirt_rgb = blended_u8[rows_y][shirt_px[rows_y]]
        # Extra shades keep the graded folds, lettering and silver tones smooth.
        sample = Image.fromarray(shirt_rgb.reshape(1, -1, 3), "RGB")
        extra = sample.quantize(colors=128, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
        extra_palette = extra.getpalette()[: 128 * 3]
        extra_rgb = np.array(extra_palette, dtype=np.int32).reshape(128, 3)
        palette_rgb = np.vstack([palette_rgb, extra_rgb])
        rgb = blended_u8[rows_y].astype(np.int32)
        best = np.zeros(rgb.shape[:2], dtype=np.uint8)
        best_dist = np.full(rgb.shape[:2], np.iinfo(np.int64).max, dtype=np.int64)
        for idx, color in enumerate(palette_rgb):
            dist = ((rgb - color) ** 2).sum(axis=2)
            closer = dist < best_dist
            best[closer] = idx
            best_dist[closer] = dist[closer]
        area = shirt_px[rows_y]
        indices[rows_y][area] = best[area]
        full_palette = base_palette + extra_palette
    else:
        full_palette = base_palette
    image = Image.frombytes("P", (OUT_W, OUT_H), indices.tobytes())
    image.putpalette(full_palette)
    image.save(output, optimize=True)
    print(f"Wrote {output.relative_to(ROOT)} ({OUT_W}x{OUT_H}, {output.stat().st_size} bytes)")


def build_award(output: Path) -> None:
    image = Image.open(SOURCE).convert("RGB")
    x0, y0, x1, y1 = CFG["awardCrop"]
    crop = image.crop((x0, y0, x1, y1))
    rgb = np.asarray(crop, dtype=np.float32) / 255.0
    # Mild grade: deepen the blue backdrop, keep trophy lettering crisp.
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    hsv[..., 1] = np.clip(hsv[..., 1] * 1.08 + 0.02, 0.0, 1.0)
    hsv[..., 2] = np.clip(hsv[..., 2] * 0.96 + 0.01, 0.0, 1.0)
    graded = cv2.cvtColor(hsv, cv2.COLOR_HSV2RGB)
    # Upscale smoothly for the card; no content is generated.
    out_w = 840
    out_h = round(out_w * crop.height / crop.width)
    graded_img = Image.fromarray(np.clip(graded * 255, 0, 255).astype(np.uint8), "RGB")
    final = graded_img.resize((out_w, out_h), Image.Resampling.LANCZOS)
    output.parent.mkdir(parents=True, exist_ok=True)
    final.save(output, optimize=True)
    print(f"Wrote {output.relative_to(ROOT)} ({out_w}x{out_h}, {output.stat().st_size} bytes)")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", choices=["portrait", "award"])
    parser.add_argument("--preview", type=Path, help="write a downscaled JPEG preview")
    args = parser.parse_args()

    if args.only in (None, "portrait"):
        build_portrait(PORTRAIT_OUT)
    if args.only in (None, "award"):
        build_award(AWARD_OUT)

    if args.preview:
        src = PORTRAIT_OUT if args.only != "award" else AWARD_OUT
        im = Image.open(src).convert("RGB")
        im.thumbnail((760, 1140), Image.Resampling.LANCZOS)
        args.preview.parent.mkdir(parents=True, exist_ok=True)
        im.save(args.preview, quality=88)
        print(f"Preview: {args.preview}")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Build the royal-purple LED dot-matrix portrait and the award crop.

The script is deterministic. It reads the untouched reference photograph at
assets/original-photo-reference/kaif-trophy.webp and never modifies it.

What it does:
  * Portrait: crops the photo to a 2:3 frame, derives luminance and local
    contrast with OpenCV, samples the photo into LED cells, maps each cell to
    a royal-purple / lavender / champagne-gold palette and draws circular LEDs
    with Pillow. No face is reconstructed, replaced or reshaped.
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


def palette(values: np.ndarray) -> np.ndarray:
    """Map tone (0..1) to LED colours without dithering."""
    positions = np.array([p for p, _ in STOPS], dtype=np.float32)
    colors = np.array([c for _, c in STOPS], dtype=np.float32)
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


def render(grids: dict[str, np.ndarray]) -> Image.Image:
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
            # Keep the face in lavender/ivory tones only; gold stays reserved
            # for the shirt, trophy and card highlights.
            tone = np.minimum(tone, 0.82)
        colors = palette(tone)
        for row in range(rows):
            cy = (row + 0.5) * pitch
            y_norm = cy / canvas_h
            for col in range(cols):
                cx = (col + 0.5) * pitch
                if region_at(cx / canvas_w, y_norm) != region:
                    continue
                value = float(tone[row, col])
                radius = pitch * (radius_factor + 0.025 * value)
                color = tuple(int(v) for v in colors[row, col])
                draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=color)
                if float(grid[row, col]) > 0.52 and region != "background":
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
    luminance = process_photo(crop)
    grids = {region: sample_cells(luminance, spec["cols"]) for region, spec in DENSITY.items()}
    # The backdrop is sampled from a strongly blurred copy, so the event text
    # becomes a soft texture and does not compete with the face.
    soft = cv2.GaussianBlur(luminance, (0, 0), 26.0) * 0.62
    grids["background"] = sample_cells(soft, DENSITY["background"]["cols"])
    output.parent.mkdir(parents=True, exist_ok=True)
    # The LED image uses a controlled palette; 128 colours with no dither keeps
    # every LED edge clean, retains facial detail and cuts the PNG size by ~75%.
    image = render(grids).quantize(colors=128, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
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

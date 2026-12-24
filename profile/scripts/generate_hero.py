#!/usr/bin/env python3
"""Build the animated Ace of Spades hero banner for the Dislike12 profile.

The hero is a self-hosted, finite, cinematic-pacing animation (~16.8s to final
hold, 19.8s with the 3s hold; the card-back appear and 3D flip are unchanged):

  * 0.00-1.20s  card back fades in smoothly and holds (unchanged)
  * 1.20-2.70s  3D card flip around the vertical axis (unchanged)
  * 2.70-5.20s  portrait fades in gradually over 2.5s; sheen sweeps and
                A(spade) indices appear while halftone detail stays intact
  * 5.20-6.70s  hold the fully visible portrait (1.5s, card static from here)
  * 6.70-7.90s  > Hello, I'm types in over 1.2s
  * 7.90-10.40s KAIF dot-matrix lights letter by letter (K, A, I, F; 2.5s)
  * 10.40-10.70s short pause after the complete word
  * 10.70-11.30s full name line reveals
  * 11.30-12.80s tagline reveals (1.5s)
  * 12.80-14.30s achievement badge reveals (1.5s)
  * 14.30-16.80s four skill cards reveal one after another (2.5s total)
  * 16.80-19.80s final composition hold (3.0s); only the KAIF dots carry a
                subtle shimmer (17.2-19.6s), then the last frame is held
                forever (GIF has no loop extension, so browsers play it once
                and keep the frame)

Outputs per theme and size (written to --out-dir, default profile/cards):
  header-dark.gif / header-light.gif                 1024x608  desktop intro
  header-mobile-dark.gif / header-mobile-light.gif  512x928   mobile intro
  header-dark.png / header-light.png                 1280x760  static fallback
  header-mobile-dark.png / header-mobile-light.png   640x1160  static fallback

Frames are rendered from a deterministic HTML/CSS stage with headless Chrome
over the DevTools protocol, then quantised (one shared palette per variant)
and delta-encoded to GIF with Pillow. Rendering uses the processed portrait
assets/kaif-dot-portrait.png; the portrait pipeline is not changed here.

Requirements:
  pip install -r profile/requirements.txt     (adds websocket-client)
  Google Chrome / Chromium (set CHROME_BIN if it is not on PATH)

Usage:
  python3 profile/scripts/generate_hero.py
  python3 profile/scripts/generate_hero.py --variants desktop-dark --out-dir /tmp/hero
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import math
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
THEME = json.loads((ROOT / "profile" / "config" / "theme.json").read_text(encoding="utf-8"))
PORTRAIT_PATH = ROOT / THEME["portrait"]["output"]
FONT_REGULAR = (ROOT / "profile" / "fonts" / "JetBrainsMono-Regular.ttf").read_bytes()
FONT_BOLD = (ROOT / "profile" / "fonts" / "JetBrainsMono-Bold.ttf").read_bytes()

VARIANTS = ("desktop-dark", "desktop-light", "mobile-dark", "mobile-light")

SCHEDULE: list[tuple[float, int]] = []
for _i in range(12):                     # Scene 1: card back appears, 0.00 -> 1.20
    SCHEDULE.append((round(_i * 0.10, 3), 100))

# Scene 2: 3D flip, 1.20 -> 2.70 with ease-in/out sine rotation.
# Adaptive sampling: 100 ms frames near the slow ends (small angle steps),
# 50-70 ms frames in the faster middle (~20 fps). Smooth, no redundant frames.
def _flip_angle_ms(ms: int) -> float:
    raw = min(1.0, max(0.0, (ms / 1000.0 - 1.20) / 1.50))
    return 180.0 * (0.5 - 0.5 * math.cos(math.pi * raw))

_flip_ms = [1200]
while _flip_ms[-1] < 2700:
    _cur = _flip_ms[-1]
    _a0 = _flip_angle_ms(_cur)
    _chosen = None
    for _step in (100, 70, 60, 50):
        _nxt = min(2700, _cur + _step)
        _da = _flip_angle_ms(_nxt) - _a0
        if _step == 100 and _da > 6.0:
            continue
        if _da <= (6.0 if _step >= 100 else 10.2) or _nxt == 2700:
            _chosen = _nxt
            break
    _flip_ms.append(_chosen if _chosen is not None else min(2700, _cur + 50))
for _i in range(len(_flip_ms) - 1):
    SCHEDULE.append((round(_flip_ms[_i] / 1000, 3), _flip_ms[_i + 1] - _flip_ms[_i]))

# Scene 3: portrait reveal, 2.70 -> 5.20 (2.5s, 80ms frames; last 100ms).
for _i in range(31):
    SCHEDULE.append((round(2.70 + _i * 0.08, 3), 100 if _i == 30 else 80))
# Hold the fully visible portrait, 5.20 -> 6.70 (1.5s, card static from here).
for _i in range(15):
    SCHEDULE.append((round(5.20 + _i * 0.10, 3), 100))
# Scene 4: hello line, 6.70 -> 7.90 (1.2s, 80ms frames).
for _i in range(15):
    SCHEDULE.append((round(6.70 + _i * 0.08, 3), 80))
# Scene 5: KAIF letter by letter, 7.90 -> 10.40 (2.5s, 50ms frames).
for _i in range(50):
    SCHEDULE.append((round(7.90 + _i * 0.05, 3), 50))
# Short pause after the complete word, 10.40 -> 10.70 (0.3s).
for _i in range(3):
    SCHEDULE.append((round(10.40 + _i * 0.10, 3), 100))
# Full name line, 10.70 -> 11.30 (0.6s, 50ms frames).
for _i in range(12):
    SCHEDULE.append((round(10.70 + _i * 0.05, 3), 50))
# Tagline, 11.30 -> 12.80 (1.5s, 50ms frames).
for _i in range(30):
    SCHEDULE.append((round(11.30 + _i * 0.05, 3), 50))
# Achievement badge, 12.80 -> 14.30 (1.5s, 50ms frames).
for _i in range(30):
    SCHEDULE.append((round(12.80 + _i * 0.05, 3), 50))
# Skill cards, 14.30 -> 16.80 (2.5s, 50ms frames; sequential, no overlap).
for _i in range(50):
    SCHEDULE.append((round(14.30 + _i * 0.05, 3), 50))
# Final hold + KAIF shimmer, 16.80 -> 19.80 (3.0s, 100ms frames).
for _i in range(30):
    SCHEDULE.append((round(16.80 + _i * 0.10, 3), 100))
SCHEDULE.append((19.80, 2000))           # Held final frame (GIF does not loop)

# 5x7 LED font for the hero name, same glyphs as the existing cards.
PIXEL = {
    "A": [".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
    "F": ["#####", "#....", "#....", "####.", "#....", "#....", "#...."],
    "I": ["#####", "..#..", "..#..", "..#..", "..#..", "..#..", "#####"],
    "K": ["#...#", "#..#.", "#.#..", "##...", "#.#..", "#..#.", "#...#"],
}


def r(v: float) -> float:
    return round(v * 100) / 100


def rgb_hex(hex_color: str) -> str:
    h = hex_color.lstrip("#")
    return f"{int(h[0:2], 16)},{int(h[2:4], 16)},{int(h[4:6], 16)}"


def rng_from(seed: str):
    state = {"a": 2166136261}

    def nxt() -> float:
        a = (state["a"] + 0x6D2B79F5) & 0xFFFFFFFF
        state["a"] = a
        t = a
        t = ((t ^ (t >> 15)) * (t | 1)) & 0xFFFFFFFF
        t ^= (t + (((t ^ (t >> 7)) * (t | 61)) & 0xFFFFFFFF)) & 0xFFFFFFFF
        return ((t ^ (t >> 14)) & 0xFFFFFFFF) / 4294967296

    return nxt


# ------------------------------------------------------------------ layout

def layout_for(variant: str) -> dict:
    size, mode = variant.split("-")
    c = THEME[mode]
    if size == "desktop":
        lay = dict(
            variant=variant, size="desktop", mode=mode,
            W=1280, H=760,
            gif_w=1024, gif_h=608,
            card_x=40, card_y=36, card_w=464, card_h=688, card_scale=1.0,
            perspective=1500,
            nx=544, right=1236,
            hello_y=62, hello_size=19,
            grid_x=544, grid_y=104, cell=16.5, gap=3.3,
            full_y=256, full_size=17, full_ls=3.2,
            kicker_y=290, kicker_size=16,
            badge_x=544, badge_y=328, badge_w=692, badge_h=46, badge_rx=12,
            badge_main=14.5, badge_sub=10.2, badge_icon=22, badge_pad=18,
            grid_top=392, grid_gap=14, card_w_skill=339, skill_h=136, cols=2,
            skill_pad=18, skill_marker=8, skill_index=11.5, skill_icon=34,
            skill_title=17, skill_sub=11.5, skill_title_y=64, skill_sub_y=94,
            skill_icon_y=14,
        )
    else:
        lay = dict(
            variant=variant, size="mobile", mode=mode,
            W=640, H=1160,
            gif_w=512, gif_h=928,
            card_x=125, card_y=26, card_w=390, card_h=578, card_scale=390 / 464,
            perspective=1250,
            nx=0, right=640,
            hello_y=616, hello_size=15,
            grid_x=121.5, grid_y=644, cell=12.2, gap=2.6,
            full_y=760, full_size=13, full_ls=2.4,
            kicker_y=786, kicker_size=13.5,
            badge_x=56, badge_y=816, badge_w=528, badge_h=44, badge_rx=11,
            badge_main=13.5, badge_sub=9.4, badge_icon=18, badge_pad=14,
            grid_top=880, grid_gap=12, card_w_skill=272, skill_h=112, cols=2,
            skill_pad=14, skill_marker=8, skill_index=11, skill_icon=30,
            skill_title=15, skill_sub=10.5, skill_title_y=52, skill_sub_y=78,
            skill_icon_y=11,
        )
    lay["page"] = "#0d1117" if mode == "dark" else "#ffffff"
    lay["tokens"] = c
    lay["center_text"] = size == "mobile"
    return lay


SKILLS = [
    ("01", "Developer Tooling", "CLIs and local-first tools", "terminal"),
    ("02", "AI & ML Systems", "Models and context engines", "neural"),
    ("03", "Cybersecurity & Forensics", "Analysis and defense tools", "shield"),
    ("04", "Product Development", "From idea to shipped release", "layers"),
]

SPADE_PATH = (
    "M16 2C13.2 7.2 4 13.6 4 21.2C4 26 7.6 29.4 11.6 29.4"
    "C13.8 29.4 15.2 28.2 16 26.4C16.8 28.2 18.2 29.4 20.4 29.4"
    "C24.4 29.4 28 26 28 21.2C28 13.6 18.8 7.2 16 2Z"
    "M16 21.6C14.4 25.6 11.6 28.8 9.8 31.8C8.8 33.4 8 34.8 7.2 36.2"
    "C7.9 37 9.2 37.6 10.6 37.6H21.4C22.8 37.6 24.1 37 24.8 36.2"
    "C24 34.8 23.2 33.4 22.2 31.8C20.4 28.8 17.6 25.6 16 21.6Z"
)

TROPHY_PATH = (
    '<path d="M6 2H18V7C18 11.2 15.4 13.8 12 14.4C8.6 13.8 6 11.2 6 7V2Z" fill="currentColor"/>'
    '<path d="M6 4H2.6V6.4C2.6 9.4 4.6 11.2 7.2 11.6" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/>'
    '<path d="M18 4H21.4V6.4C21.4 9.4 19.4 11.2 16.8 11.6" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/>'
    '<rect x="10.6" y="14.2" width="2.8" height="4.4" fill="currentColor"/>'
    '<rect x="7" y="18.6" width="10" height="2.2" rx="1" fill="currentColor"/>'
    '<rect x="5.2" y="20.8" width="13.6" height="2.4" rx="1.1" fill="currentColor"/>'
)

SKILL_ICONS = {
    "terminal": '<rect x="3.4" y="5" width="17.2" height="14" rx="2.8"/><path d="M7.2 10.2L10.2 12.6L7.2 15"/><path d="M12.2 15H16.8"/>',
    "neural": '<circle cx="6" cy="16.5" r="2"/><circle cx="12" cy="7" r="2"/><circle cx="18" cy="15" r="2"/><path d="M6 16.5L12 7M12 7L18 15M6 16.5L18 15"/>',
    "shield": '<path d="M12 3.4L19 6V11.6C19 16 16.2 19.2 12 20.8C7.8 19.2 5 16 5 11.6V6L12 3.4Z"/><path d="M9 11.8L11.2 14L15.2 9.6"/>',
    "layers": '<path d="M12 4L20 8.2L12 12.4L4 8.2L12 4Z"/><path d="M4 12.2L12 16.4L20 12.2"/><path d="M4 16L12 20.2L20 16"/>',
}


def skill_icon_svg(kind: str, px: int, color: str) -> str:
    return (
        f'<svg width="{px}" height="{px}" viewBox="0 0 24 24" fill="none" stroke="{color}" '
        f'stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round">{SKILL_ICONS[kind]}</svg>'
    )


# ------------------------------------------------------------------ card markup

def card_or_defs(prefix: str) -> str:
    filigree = (
        f'<g id="{prefix}Filigree" fill="none" stroke="url(#{prefix}Gold)" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M366 34 C386 23 410 21 426 28 C439 33 444 46 436 53 C429 59 420 53 424 45 C426 41 431 40 435 43" stroke-width="2.2"/>'
        '<path d="M440 26 C450 43 452 63 445 78 C440 90 428 97 419 91 C412 86 414 76 422 74 C428 72 432 78 428 83" stroke-width="2"/>'
        '<path d="M392 26 C394 31 398 35 404 38" stroke-width="1.5"/>'
        '</g>'
        f'<path d="M423 34 C416 37 411 44 410 51 C417 48 423 42 423 34Z" fill="url(#{prefix}Gold)" opacity=".9"/>'
        f'<path d="M444 57 C444 65 438 72 430 75 C433 66 438 61 444 57Z" fill="url(#{prefix}Gold)" opacity=".78"/>'
        f'<circle cx="451" cy="42" r="1.5" fill="{prefix}GoldDot"/>'
        f'<circle cx="437" cy="86" r="1.35" fill="{prefix}GoldDot" opacity=".8"/>'
        f'<circle cx="398" cy="23" r="1.2" fill="{prefix}GoldDot" opacity=".7"/>'
    )
    return (
        f'<defs>'
        f'<linearGradient id="{prefix}Gold" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0" stop-color="#FFF3D2"/><stop offset=".4" stop-color="#F2D28B"/>'
        '<stop offset=".72" stop-color="#D9AC5A"/><stop offset="1" stop-color="#B8862F"/></linearGradient>'
        f'<linearGradient id="{prefix}GoldBright" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0" stop-color="#FFF6DC"/><stop offset=".35" stop-color="#F5D995"/>'
        '<stop offset=".7" stop-color="#E8BD62"/><stop offset="1" stop-color="#C08E3C"/></linearGradient>'
        f'<linearGradient id="{prefix}GoldEdge" x1="0" y1="0" x2="1" y2="0">'
        '<stop offset="0" stop-color="#B8862F"/><stop offset=".5" stop-color="#FFF0C8"/>'
        '<stop offset="1" stop-color="#B8862F"/></linearGradient>'
        f'<path id="{prefix}Spade" d="{SPADE_PATH}"/>'
        f'<g id="{prefix}Star"><path d="M0 -8 C1 -3.2 3.2 -1 8 0 C3.2 1 1 3.2 0 8 C-1 3.2 -3.2 1 -8 0 C-3.2 -1 -1 -3.2 0 -8Z" fill="url(#{prefix}GoldBright)"/></g>'
        f'<g id="{prefix}AceIndex">'
        '<text x="46" y="58" font-family="Georgia, \'Noto Serif\', \'Times New Roman\', serif" font-size="36" '
        f'text-anchor="middle" fill="url(#{prefix}GoldBright)">A</text>'
        f'<use href="#{prefix}Spade" transform="translate(35.2 62.5) scale(.675)" fill="url(#{prefix}GoldBright)"/>'
        '</g>'
        f'<g id="{prefix}FiligreeDef">{filigree}</g>'
        f'<pattern id="{prefix}Lattice" width="30" height="30" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
        '<rect width="30" height="30" fill="none"/>'
        '<path d="M0 0H30V30H0Z" fill="none" stroke="#9A78DC" stroke-opacity=".16" stroke-width="1"/>'
        '<circle cx="15" cy="15" r="1.5" fill="#B79BF0" fill-opacity=".26"/>'
        '<circle cx="0" cy="0" r="1.2" fill="#B79BF0" fill-opacity=".2"/>'
        '</pattern>'
        '</defs>'
    )


def borders_svg(prefix: str, w: int = 464, h: int = 688) -> str:
    return (
        f'<rect x="1.4" y="1.4" width="{w - 2.8}" height="{h - 2.8}" rx="28.6" fill="none" '
        f'stroke="url(#{prefix}Gold)" stroke-width="2.6"/>'
        f'<rect x="8" y="8" width="{w - 16}" height="{h - 16}" rx="23" fill="none" '
        f'stroke="#F5D995" stroke-opacity=".34" stroke-width="1"/>'
    )


def stars_svg(prefix: str) -> str:
    parts = ['<g aria-hidden="true">']
    for cx, cy in ((232, 24), (232, 664), (22, 344), (442, 344)):
        parts.append(f'<circle cx="{cx}" cy="{cy}" r="10.5" fill="#1B0B3B" fill-opacity=".82"/>')
        parts.append(f'<use href="#{prefix}Star" transform="translate({cx} {cy}) scale(.82)"/>')
    parts.append('</g>')
    return "".join(parts)


def front_face_html(layout: dict) -> str:
    c = layout["tokens"]
    return (
        f'<div class="card-base" style="width:464px;height:688px;">'
        f'<img class="portrait-img" alt="" src="{PORTRAIT_URI}" style="position:absolute;left:8px;top:8px;width:448px;height:672px;border-radius:22px;object-fit:cover;display:block;">'
        f'<svg class="ornament" viewBox="0 0 464 688" width="464" height="688" style="position:absolute;left:0;top:0;">'
        f'{card_or_defs("f")}'
        f'{borders_svg("f")}'
        f'<g id="frontIndices" opacity="0">'
        f'<use href="#fAceIndex" opacity=".96"/>'
        f'<use href="#fAceIndex" transform="rotate(180 232 344)" opacity=".8"/>'
        f'</g>'
        f'<use href="#fFiligreeDef" opacity=".86"/>'
        f'<use href="#fFiligreeDef" transform="rotate(180 232 344)" opacity=".58"/>'
        f'{stars_svg("f")}'
        f'</svg>'
        f'<div class="sheen" id="sheen"></div>'
        f'</div>'
        f'<div class="shade" id="frontShade"></div>'
    )


def back_face_html(layout: dict) -> str:
    p = "b"
    ornaments = (
        f'<rect x="10" y="10" width="444" height="668" rx="23" fill="url(#{p}Lattice)"/>'
        f'<rect x="1.4" y="1.4" width="461.2" height="685.2" rx="28.6" fill="none" stroke="url(#{p}Gold)" stroke-width="2.6"/>'
        f'<rect x="18" y="18" width="428" height="652" rx="20" fill="none" stroke="url(#{p}Gold)" stroke-opacity=".62" stroke-width="1.4"/>'
        f'<rect x="25" y="25" width="414" height="638" rx="16" fill="none" stroke="#F5D995" stroke-opacity=".24" stroke-width="1"/>'
        f'<use href="#{p}FiligreeDef"/><use href="#{p}FiligreeDef" transform="rotate(90 232 344)"/>'
        f'<use href="#{p}FiligreeDef" transform="rotate(180 232 344)"/><use href="#{p}FiligreeDef" transform="rotate(270 232 344)"/>'
        # top and bottom ornament dividers
        f'<path d="M142 94H208M256 94H322M142 604H208M256 604H322" stroke="url(#{p}Gold)" stroke-width="1.3" stroke-opacity=".55" stroke-linecap="round"/>'
        f'<use href="#{p}Star" transform="translate(232 94) scale(.8)"/>'
        f'<use href="#{p}Star" transform="translate(232 604) scale(.8)"/>'
        f'<rect x="134" y="90" width="7.5" height="7.5" rx="1" transform="rotate(45 137.75 93.75)" fill="{layout["tokens"]["gold"]}"/>'
        f'<rect x="322.5" y="90" width="7.5" height="7.5" rx="1" transform="rotate(45 326.25 93.75)" fill="{layout["tokens"]["gold"]}"/>'
        f'<rect x="134" y="600" width="7.5" height="7.5" rx="1" transform="rotate(45 137.75 603.75)" fill="{layout["tokens"]["gold"]}"/>'
        f'<rect x="322.5" y="600" width="7.5" height="7.5" rx="1" transform="rotate(45 326.25 603.75)" fill="{layout["tokens"]["gold"]}"/>'
        # central medallion
        f'<circle cx="232" cy="344" r="148" fill="#1A0B3A" fill-opacity=".55" stroke="url(#{p}Gold)" stroke-opacity=".5" stroke-width="1.3"/>'
        f'<circle cx="232" cy="344" r="138" fill="none" stroke="url(#{p}Gold)" stroke-width="1.9"/>'
        f'<circle cx="232" cy="344" r="129" fill="none" stroke="#F5D995" stroke-opacity=".38" stroke-width="1.1" stroke-dasharray="2 7" stroke-linecap="round"/>'
        f'<text x="232" y="283" font-family="Georgia, \'Noto Serif\', \'Times New Roman\', serif" font-size="74" text-anchor="middle" fill="url(#{p}GoldBright)">A</text>'
        f'<use href="#{p}Spade" transform="translate(166.4 292) scale(4.1)" fill="url(#{p}GoldBright)"/>'
        f'<text x="232" y="526" font-family="\'JetBrains Mono\', monospace" font-size="10" letter-spacing="5.2" text-anchor="middle" fill="#E8BD62" opacity=".72">ACE OF SPADES</text>'
        # small diamonds on horizontal axis outside medallion
        f'<g fill="{layout["tokens"]["gold"]}" opacity=".7">'
        '<rect x="54" y="340" width="8" height="8" rx="1.2" transform="rotate(45 58 344)"/>'
        '<rect x="402" y="340" width="8" height="8" rx="1.2" transform="rotate(45 406 344)"/>'
        '</g>'
        f'{stars_svg(p)}'
    )
    return (
        f'<div class="card-base" style="width:464px;height:688px;">'
        f'<div class="back-bg"></div>'
        f'<svg class="ornament" viewBox="0 0 464 688" width="464" height="688" style="position:absolute;left:0;top:0;">'
        f'{card_or_defs(p)}{ornaments}</svg>'
        f'</div>'
        f'<div class="shade" id="backShade"></div>'
    )


# ------------------------------------------------------------------ name grid

def name_grid_html(layout: dict) -> str:
    c = layout["tokens"]
    mode = layout["mode"]
    dark = mode == "dark"
    cell = layout["cell"]
    gap = layout["gap"]
    step = cell + gap
    x0 = layout["grid_x"]
    y0 = layout["grid_y"]
    name = "KAIF"
    letters = [PIXEL[ch] for ch in name]
    cols = len(letters) * 5 + (len(letters) - 1)
    letter_at: set[tuple[int, int]] = set()
    for li, glyph in enumerate(letters):
        for row in range(7):
            for col in range(5):
                if glyph[row][col] == "#":
                    letter_at.add((li * 6 + col, row))
    pad = 2
    total_cols = cols + pad * 2
    width = total_cols * step - gap
    height = 7 * step - gap
    dust_hi = c["levels"][1]
    dust_lo = c["levels"][0]
    rnd = rng_from("Dislike12-name")
    parts = [f'<div id="nameGrid" class="name-grid" style="left:{r(x0)}px;top:{r(y0)}px;width:{r(width)}px;height:{r(height)}px;">']
    for gx in range(-pad, cols + pad):
        for row in range(7):
            x = (gx + pad) * step
            y = row * step
            col_idx = gx + pad
            is_letter = (gx, row) in letter_at
            if is_letter:
                parts.append(
                    f'<div class="dot letter" data-col="{col_idx}" data-row="{row}" '
                    f'style="left:{r(x)}px;top:{r(y)}px;width:{r(cell)}px;height:{r(cell)}px;'
                    f'border-radius:{r(cell * 0.24)}px;"></div>'
                )
            else:
                roll = rnd()
                fill = dust_hi if roll < 0.34 else dust_lo
                parts.append(
                    f'<div class="dot dust" data-col="{col_idx}" data-row="{row}" '
                    f'style="left:{r(x)}px;top:{r(y)}px;width:{r(cell)}px;height:{r(cell)}px;'
                    f'border-radius:{r(cell * 0.24)}px;background:{fill};opacity:0;"></div>'
                )
    parts.append("</div>")
    return "".join(parts)


# ------------------------------------------------------------------ stage

STAGE_CSS = """
*{box-sizing:border-box;}
html,body{margin:0;padding:0;background:var(--page);overflow:hidden;}
body{font-family:'JetBrains Mono', ui-monospace, 'Courier New', monospace; -webkit-font-smoothing:antialiased; text-rendering:geometricPrecision;}
.stage{position:relative;width:var(--W);height:var(--H);background:var(--page);overflow:hidden;}
.surface{position:absolute;inset:0;border-radius:26px;overflow:hidden;background:linear-gradient(135deg,var(--bg1) 0%,var(--bg2) 52%,var(--bg3) 100%);border:2px solid var(--frameStroke);}
.glow{position:absolute;inset:0;pointer-events:none;}
.g-purple{background:radial-gradient(circle at 76% 16%, var(--glowP1), var(--glowP2) 42%, transparent 72%);}
.g-gold{background:radial-gradient(circle at 12% 92%, var(--glowG), transparent 62%);}
.brackets{position:absolute;inset:0;pointer-events:none;}
.card-shadow{position:absolute;pointer-events:none;background:radial-gradient(ellipse at 50% 52%, rgba(8,3,20,.72) 0%, rgba(8,3,20,.4) 42%, rgba(8,3,20,0) 72%);filter:blur(8px);}
.card-scene{position:absolute;perspective:var(--persp);perspective-origin:50% 50%;}
.card3d{position:absolute;inset:0;transform-style:preserve-3d;will-change:transform;}
.face{position:absolute;inset:0;border-radius:calc(30px * var(--cs));overflow:hidden;backface-visibility:hidden;-webkit-backface-visibility:hidden;background:#1A0B3A;}
.face.back{transform:rotateY(0deg);}
.face.front{transform:rotateY(180deg);}
.card-base{position:absolute;left:0;top:0;transform-origin:top left;transform:scale(var(--cs));overflow:hidden;border-radius:30px;}
.back-bg{position:absolute;inset:0;background:linear-gradient(140deg,#28144F 0%,#1A0B3A 52%,#26124D 100%);}
.ornament{display:block;pointer-events:none;}
.portrait-img{display:block;}
.shade{position:absolute;inset:0;background:#0B0518;opacity:0;pointer-events:none;}
.sheen{position:absolute;top:-90px;left:-160px;width:120px;height:880px;background:linear-gradient(90deg, rgba(255,244,214,0) 0%, rgba(255,244,214,.24) 35%, rgba(255,255,255,.48) 50%, rgba(255,244,214,.24) 65%, rgba(255,244,214,0) 100%);transform:skewX(-18deg) translateX(-120px);opacity:0;pointer-events:none;}
.card-edge{position:absolute;top:calc(8px * var(--cs));height:calc(100% - 16px * var(--cs));width:calc(10px * var(--cs));left:50%;margin-left:calc(-5px * var(--cs));border-radius:calc(4px * var(--cs));background:linear-gradient(180deg,#7E5514 0%,#F2D28B 18%,#C99A45 48%,#F2D28B 78%,#7E5514 100%);backface-visibility:visible;}
.card-edge.right{transform:translateX(calc(var(--cw)/2 - 1px)) rotateY(90deg);}
.card-edge.left{transform:translateX(calc(-1 * var(--cw)/2 + 1px)) rotateY(90deg);}
.name-grid{position:absolute;}
.dot{position:absolute;transform-origin:center center;}
.hello{position:absolute;white-space:nowrap;line-height:24px;font-weight:400;letter-spacing:0;color:var(--text);}
.hello .prompt{color:var(--gold);font-weight:700;}
.hello .cursor{display:inline-block;width:9px;height:18px;margin-left:3px;vertical-align:-3px;background:var(--gold);border-radius:1px;}
.fullname{position:absolute;white-space:nowrap;line-height:21px;color:var(--muted);font-weight:400;}
.kicker{position:absolute;white-space:nowrap;line-height:20px;font-weight:700;color:var(--goldText);}
.badge{position:absolute;display:flex;align-items:center;background:var(--card);border:1.8px solid var(--goldBorder);}
.badge .bicon{display:flex;align-items:center;justify-content:center;color:var(--gold);flex:none;}
.badge .bmain{font-weight:700;color:var(--goldText);white-space:nowrap;}
.badge .bsub{margin-left:auto;color:var(--muted);white-space:nowrap;}
.skill{position:absolute;background:var(--card);border:1.6px solid var(--borderSoft);overflow:hidden;}
.skill .marker{position:absolute;border-radius:2px;background:var(--gold);}
.skill .num{position:absolute;font-weight:700;color:var(--goldText);white-space:nowrap;}
.skill .iconbox{position:absolute;border:1.4px solid var(--goldBorder);display:flex;align-items:center;justify-content:center;color:var(--gold);}
.skill .title{position:absolute;font-weight:700;color:var(--text);white-space:nowrap;}
.skill .sub{position:absolute;color:var(--muted);white-space:nowrap;}
.skill .underline{position:absolute;height:2px;border-radius:1px;background:linear-gradient(90deg,var(--gold), rgba(232,189,98,0));opacity:.75;}
"""

STAGE_JS = r"""
(function(){
  const CFG = JSON.parse(document.getElementById('hero-config').textContent);
  const clamp01 = x => x < 0 ? 0 : (x > 1 ? 1 : x);
  const lerp = (a,b,t) => a + (b-a)*t;
  const eoc = x => { x = clamp01(x); return 1 - Math.pow(1-x, 3); };
  const eios = x => { x = clamp01(x); return 0.5 - 0.5 * Math.cos(Math.PI * x); };
  const smooth = x => { x = clamp01(x); return x*x*(3-2*x); };
  const css = arr => 'rgb(' + Math.round(arr[0]) + ',' + Math.round(arr[1]) + ',' + Math.round(arr[2]) + ')';
  const mix = (a,b,t) => [lerp(a[0],b[0],t), lerp(a[1],b[1],t), lerp(a[2],b[2],t)];

  const card3d = document.getElementById('card3d');
  const cardScene = document.getElementById('cardScene');
  const shadow = document.getElementById('cardShadow');
  const sheen = document.getElementById('sheen');
  const frontIndices = document.getElementById('frontIndices');
  const backShade = document.getElementById('backShade');
  const frontShade = document.getElementById('frontShade');
  const hello = document.getElementById('hello');
  const helloTxt = document.getElementById('helloTxt');
  const cursor = document.getElementById('helloCursor');
  const dots = Array.from(document.querySelectorAll('.dot'));
  const dust = dots.filter(d => d.dataset.type !== 'letter' && d.classList.contains('dust'));
  const letters = dots.filter(d => d.classList.contains('letter'));
  const elFull = document.getElementById('fullName');
  const elKicker = document.getElementById('kicker');
  const elBadge = document.getElementById('badge');
  const elSkills = [0,1,2,3].map(i => document.getElementById('skill' + i));

  const helloFull = " Hello, I'm";

  function reveal(el, t, start, dur, rise, scaleFrom) {
    if (!el) return;
    const p = eoc((t - start) / dur);
    el.style.opacity = p;
    const s = scaleFrom ? lerp(scaleFrom, 1, p) : 1;
    el.style.transform = 'translateY(' + ((1-p)*rise).toFixed(2) + 'px) scale(' + s.toFixed(4) + ')';
  }

  function renderAt(t) {
    // ---------------- left card ----------------
    // Scene 1 (0.0-1.2s): smooth fade-in, gentle scale, no bounce.
    const appearRaw = clamp01(t / 1.05);
    const alpha = 0.08 + 0.92 * eios(appearRaw);
    const sc = 0.94 + 0.06 * eoc(appearRaw);
    const yOff = 10 * (1 - eoc(appearRaw));
    // Scene 2 (1.2-2.7s): smooth ease-in/out rotation, no abrupt acceleration.
    const flipRaw = clamp01((t - 1.20) / 1.50);
    const flipP = eios(flipRaw);
    const angle = 180 * flipP;
    const rad = angle * Math.PI / 180;
    const cosAbs = Math.abs(Math.cos(rad));
    card3d.style.transform = 'translateY(' + yOff.toFixed(2) + 'px) scale(' + sc.toFixed(4) + ') rotateY(' + angle.toFixed(2) + 'deg)';
    // Face shading uses overlay divs inside each face (not a filter on card3d,
    // because a CSS filter would flatten transform-style: preserve-3d and stop
    // the front face from appearing during the second half of the flip).
    let backShadeOp = 0;
    let frontShadeOp = 0;
    const shadeFromBrightness = b => clamp01((1 - b) / 0.94);
    if (t > 1.20 && t <= 2.70) {
      const cb = Math.pow(cosAbs, 0.65);
      backShadeOp = shadeFromBrightness(0.68 + 0.32 * cb);
      frontShadeOp = shadeFromBrightness(0.68 + 0.16 * cb);
    } else if (t > 2.70 && t < 5.20) {
      // Scene 3 (2.7-5.2s): portrait fades in gradually over 2.5s.
      frontShadeOp = shadeFromBrightness(0.84 + 0.16 * eios(clamp01((t - 2.70) / 2.50)));
    }
    backShade.style.opacity = backShadeOp.toFixed(3);
    frontShade.style.opacity = frontShadeOp.toFixed(3);
    backShade.style.display = backShadeOp > 0.001 ? 'block' : 'none';
    frontShade.style.display = frontShadeOp > 0.001 ? 'block' : 'none';
    cardScene.style.opacity = clamp01(alpha);
    shadow.style.opacity = (clamp01(alpha) * CFG.shadowMax).toFixed(3);
    shadow.style.transform = 'scaleX(' + (0.55 + 0.45 * cosAbs).toFixed(3) + ')';

    // Scene 3: slow sheen sweep and A(spade) indices fade in during the 2.5s
    // portrait reveal (all card motion finishes by 5.20s).
    const q = clamp01((t - 2.95) / 1.85);
    const sheenOp = Math.sin(Math.PI * q) * 0.82;
    sheen.style.opacity = sheenOp.toFixed(3);
    sheen.style.transform = 'skewX(-18deg) translateX(' + lerp(-80, 600, eios(q)).toFixed(2) + 'px)';
    const idxP = eios(clamp01((t - 3.00) / 1.60));
    frontIndices.setAttribute('opacity', idxP.toFixed(3));

    // ---------------- right side ----------------
    // 1. > Hello, I'm (types in over 1.2s after the 1.5s portrait hold)
    const helloP = clamp01((t - 6.70) / 1.20);
    const nChars = Math.floor(helloP * helloFull.length + 1e-6);
    helloTxt.textContent = helloFull.slice(0, nChars);
    hello.style.opacity = (t >= 6.70 ? 1 : 0);
    cursor.style.opacity = (t >= 6.70 && t < 7.90) ? 1 : 0;

    // 2. KAIF dot-matrix: letters light one by one over 2.5s (7.90-10.40s).
    // K starts at 7.90, then A, I, F every 0.625s; each letter takes 0.60s
    // including its dot stagger, so letters do not overlap.
    for (const d of dust) {
      const col = +d.dataset.col, row = +d.dataset.row;
      const delay = 7.90 + (col / 26) * 2.10 + row * 0.008;
      const p = eios(clamp01((t - delay) / 0.34));
      d.style.opacity = p.toFixed(3);
      d.style.transform = 'scale(' + (0.5 + 0.5 * p).toFixed(3) + ')';
    }
    let cyclePos = -99;
    let shimmer = 0;
    if (t >= 17.2 && t < 19.6) {
      shimmer = 1;
      const cycle = ((t - 17.2) / 0.8) % 1;
      cyclePos = cycle * (CFG.nameCols + 14) - 7;
    }
    for (const d of letters) {
      const col = +d.dataset.col, row = +d.dataset.row;
      const li = Math.floor((col - 2) / 6);
      const localCol = (col - 2) % 6;
      const delay = 7.90 + li * 0.625 + row * 0.020 + localCol * 0.015;
      const p = clamp01((t - delay) / 0.42);
      const show = eoc(p);
      let flash = p > 0 && p < 1 ? Math.sin(Math.PI * p) * 0.85 : 0;
      let glow = 0;
      if (shimmer) {
        const axis = col + row * 0.55;
        const dist = axis - cyclePos;
        glow = Math.exp(-(dist * dist) / 15);
      }
      const level = Math.max(flash, glow * 0.85);
      const color = mix(CFG.goldRgb, CFG.hotRgb, level);
      d.style.background = css(color);
      d.style.opacity = show.toFixed(3);
      const s = (0.45 + 0.55 * (p >= 1 ? 1 : eoc(p))) * (1 + 0.085 * glow);
      d.style.transform = 'scale(' + s.toFixed(3) + ')';
    }

    // 3-5. full name, tagline and achievement badge (10.70-14.30s, sequential)
    reveal(elFull, t, 10.70, 0.60, 9);
    reveal(elKicker, t, 11.30, 1.50, 9);
    reveal(elBadge, t, 12.80, 1.50, 10, 0.99);
    // 6. four skill cards (14.30-16.80s, 2.5s total; sequential, no overlap)
    const starts = [14.30, 14.95, 15.60, 16.25];
    for (let i = 0; i < elSkills.length; i++) {
      reveal(elSkills[i], t, starts[i], 0.55, 12);
    }
  }

  window.renderAt = renderAt;
  const params = new URLSearchParams(location.search);
  const t0 = parseFloat(params.get('t') || '19.8');
  renderAt(t0);
  window.ready = document.fonts.ready.then(() => { renderAt(t0); return true; });
})();
"""


def variable_css(layout: dict) -> str:
    c = layout["tokens"]
    dark = layout["mode"] == "dark"
    bg1, bg2, bg3 = ("#2E1856", "#211044", "#1B0C3C") if dark else ("#FCF8FF", "#F4EBFD", "#EADDFA")
    glow_p1 = "rgba(116,70,200,.42)" if dark else "rgba(110,63,194,.24)"
    glow_p2 = "rgba(116,70,200,.12)" if dark else "rgba(110,63,194,.08)"
    glow_g = "rgba(232,189,98,.14)" if dark else "rgba(176,124,31,.16)"
    frame_stroke = c["border"] if dark else c["goldBorder"]
    return (
        ":root{"
        f"--W:{layout['W']}px;--H:{layout['H']}px;--cs:{r(layout['card_scale'])};--cw:{layout['card_w']}px;--persp:{layout['perspective']}px;"
        f"--page:{layout['page']};--bg1:{bg1};--bg2:{bg2};--bg3:{bg3};--frameStroke:{frame_stroke};"
        f"--glowP1:{glow_p1};--glowP2:{glow_p2};--glowG:{glow_g};"
        f"--text:{c['text']};--textSecondary:{c['textSecondary']};--muted:{c['muted']};--card:{c['card']};"
        f"--borderSoft:{c['borderSoft']};--gold:{c['gold']};--goldText:{c['goldText']};--goldBorder:{c['goldBorder']};"
        "}"
    )


def build_stage_html(layout: dict) -> str:
    c = layout["tokens"]
    dark = layout["mode"] == "dark"
    center = layout["center_text"]
    W, H = layout["W"], layout["H"]

    font_face = (
        "@font-face{font-family:'JetBrains Mono';font-style:normal;font-weight:400;"
        f"src:url(data:font/ttf;base64,{FONT_REGULAR_B64}) format('truetype');}}"
        "@font-face{font-family:'JetBrains Mono';font-style:normal;font-weight:700;"
        f"src:url(data:font/ttf;base64,{FONT_BOLD_B64}) format('truetype');}}"
    )

    brackets = (
        f'<svg class="brackets" viewBox="0 0 {W} {H}" width="{W}" height="{H}">'
        f'<path d="M24 62V38Q24 24 38 24H62" fill="none" stroke="{c["gold"]}" stroke-width="2.4" stroke-linecap="round" opacity=".85"/>'
        f'<path d="M{W-24} {H-62}V{H-38}Q{W-24} {H-24} {W-38} {H-24}H{W-62}" fill="none" stroke="{c["gold"]}" stroke-width="2.4" stroke-linecap="round" opacity=".85"/>'
        '</svg>'
    )

    # card scene elements
    card_scene = (
        f'<div class="card-shadow" id="cardShadow" style="left:{layout["card_x"]-10}px;top:{layout["card_y"]+18}px;'
        f'width:{layout["card_w"]+20}px;height:{layout["card_h"]+36}px;opacity:0;"></div>'
        f'<div class="card-scene" id="cardScene" style="left:{layout["card_x"]}px;top:{layout["card_y"]}px;'
        f'width:{layout["card_w"]}px;height:{layout["card_h"]}px;">'
        f'<div class="card3d" id="card3d">'
        f'<div class="face back">{back_face_html(layout)}</div>'
        f'<div class="face front">{front_face_html(layout)}</div>'
        f'<div class="card-edge right"></div><div class="card-edge left"></div>'
        f'</div></div>'
    )

    # hello
    if center:
        hello_style = f'left:0;top:{layout["hello_y"]}px;width:{W}px;text-align:center;font-size:{layout["hello_size"]}px;'
    else:
        hello_style = f'left:{layout["nx"]}px;top:{layout["hello_y"]}px;font-size:{layout["hello_size"]}px;'
    hello = (
        f'<div class="hello" id="hello" style="{hello_style}opacity:0;">'
        '<span class="prompt">&gt;</span><span id="helloTxt"></span><span class="cursor" id="helloCursor" style="opacity:0;"></span></div>'
    )

    dots = name_grid_html(layout)

    # fullname / kicker
    def text_style(y: int, size: float, ls: float) -> str:
        if center:
            return f'left:0;top:{y}px;width:{W}px;text-align:center;font-size:{size}px;letter-spacing:{ls}px;'
        return f'left:{layout["nx"]}px;top:{y}px;font-size:{size}px;letter-spacing:{ls}px;'

    full = f'<div class="fullname" id="fullName" style="{text_style(layout["full_y"], layout["full_size"], layout["full_ls"])}opacity:0;">MOHD KAIF SHAIKH</div>'
    kicker = f'<div class="kicker" id="kicker" style="{text_style(layout["kicker_y"], layout["kicker_size"], 1.0 if not center else 0.7)}opacity:0;">Developer · Builder · Problem Solver</div>'

    # badge
    bx, by, bw, bh = layout["badge_x"], layout["badge_y"], layout["badge_w"], layout["badge_h"]
    badge = (
        f'<div class="badge" id="badge" style="left:{bx}px;top:{by}px;width:{bw}px;height:{bh}px;border-radius:{layout["badge_rx"]}px;'
        f'padding:0 {layout["badge_pad"]}px;gap:{12 if not center else 9}px;opacity:0;">'
        f'<span class="bicon" style="width:{layout["badge_icon"]+4}px;height:{layout["badge_icon"]+4}px;">'
        f'<svg width="{layout["badge_icon"]}" height="{layout["badge_icon"]}" viewBox="0 0 24 24">{TROPHY_PATH}</svg></span>'
        f'<span class="bmain" style="font-size:{layout["badge_main"]}px;letter-spacing:{0.7 if not center else 0.35}px;">National Hackathon Winner</span>'
        f'<span class="bsub" style="font-size:{layout["badge_sub"]}px;">Best Solution · InnovateYou Techathon</span>'
        f'</div>'
    )

    # skill cards
    cols = layout["cols"]
    cw = layout["card_w_skill"]
    ch = layout["skill_h"]
    skills_html = []
    for i, (num, title, sub, icon) in enumerate(SKILLS):
        col = i % cols
        row = i // cols
        if center:
            left = (W - (cols * cw + (cols - 1) * layout["grid_gap"])) / 2 + col * (cw + layout["grid_gap"])
            top = layout["grid_top"] + row * (ch + layout["grid_gap"])
        else:
            left = layout["nx"] + col * (cw + layout["grid_gap"])
            top = layout["grid_top"] + row * (ch + layout["grid_gap"])
        icon_y = layout["skill_icon_y"]
        pad = layout["skill_pad"]
        skills_html.append(
            f'<div class="skill" id="skill{i}" style="left:{r(left)}px;top:{top}px;width:{cw}px;height:{ch}px;border-radius:16px;opacity:0;">'
            f'<span class="marker" style="left:{pad}px;top:{pad+2}px;width:{layout["skill_marker"]}px;height:{layout["skill_marker"]}px;"></span>'
            f'<span class="num" style="left:{pad+layout["skill_marker"]+8}px;top:{pad-1}px;font-size:{layout["skill_index"]}px;letter-spacing:1.1px;">{num}</span>'
            f'<span class="iconbox" style="right:{pad-2}px;top:{icon_y}px;width:{layout["skill_icon"]}px;height:{layout["skill_icon"]}px;border-radius:9px;">'
            f'{skill_icon_svg(icon, round(layout["skill_icon"]*0.62), c["gold"])}</span>'
            f'<span class="title" style="left:{pad}px;top:{layout["skill_title_y"]}px;font-size:{layout["skill_title"]}px;">{title}</span>'
            f'<span class="sub" style="left:{pad}px;top:{layout["skill_sub_y"]}px;font-size:{layout["skill_sub"]}px;">{sub}</span>'
            f'<span class="underline" style="left:{pad}px;top:{ch-14}px;width:{26 if not center else 22}px;"></span>'
            f'</div>'
        )

    cfg = dict(
        nameCols=23 + 4,
        goldRgb=([232, 189, 98] if dark else [176, 124, 31]),
        hotRgb=([255, 243, 210] if dark else [217, 154, 43]),
        shadowMax=(0.55 if dark else 0.34),
    )

    return (
        "<!doctype html><html><head><meta charset='utf-8'><title>hero</title><style>"
        + font_face + variable_css(layout) + STAGE_CSS +
        "</style></head><body>"
        f'<div class="stage">'
        f'<div class="surface">'
        f'<div class="glow g-purple"></div><div class="glow g-gold"></div>'
        f'{brackets}'
        f'{card_scene}'
        f'{hello}{dots}{full}{kicker}{badge}{"".join(skills_html)}'
        f'</div></div>'
        f"<script type='application/json' id='hero-config'>{json.dumps(cfg)}</script>"
        f"<script>{STAGE_JS}</script>"
        "</body></html>"
    )


# ------------------------------------------------------------------ chrome / CDP

def find_chrome() -> str:
    candidates = [Path(p) for p in [
        __import__("os").environ.get("CHROME_BIN", ""),
        "/usr/bin/google-chrome", "/usr/bin/google-chrome-stable", "/usr/bin/chromium",
        "/usr/bin/chromium-browser", "/snap/bin/chromium",
    ] if p]
    for p in candidates:
        if p.exists():
            return str(p)
    found = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
    if not found:
        raise RuntimeError("Google Chrome / Chromium not found. Set CHROME_BIN.")
    return found


class Chrome:
    def __init__(self, width: int, height: int):
        import websocket
        self._ws_mod = websocket
        self.proc = None
        self.profile = tempfile.mkdtemp(prefix="hero-chrome-")
        port = self._free_port()
        self.port = port
        chrome = find_chrome()
        self.proc = subprocess.Popen(
            [
                chrome, "--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars",
                "--allow-file-access-from-files", "--force-device-scale-factor=1", "--disable-lcd-text",
                "--force-color-profile=srgb", "--font-render-hinting=none", "--no-first-run",
                "--no-default-browser-check", "--disable-extensions", "--disable-background-networking",
                f"--remote-debugging-port={port}", f"--user-data-dir={self.profile}",
                f"--window-size={width},{height}", "about:blank",
            ],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        tabs = None
        for _ in range(120):
            try:
                tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=1))
                if tabs:
                    break
            except Exception:
                time.sleep(0.1)
        if not tabs:
            raise RuntimeError("Chrome DevTools endpoint did not start")
        page = [t for t in tabs if t.get("type") == "page"][0]
        self.ws = websocket.create_connection(page["webSocketDebuggerUrl"], timeout=30)
        self.ws.settimeout(30)
        self.mid = 0
        self.cmd("Page.enable")
        self.size(width, height)

    @staticmethod
    def _free_port() -> int:
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        p = s.getsockname()[1]
        s.close()
        return p

    def cmd(self, method: str, params: dict | None = None) -> dict:
        self.mid += 1
        self.ws.send(json.dumps({"id": self.mid, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == self.mid:
                if "error" in msg:
                    raise RuntimeError(msg["error"])
                return msg.get("result", {})

    def size(self, width: int, height: int) -> None:
        self.cmd("Emulation.setDeviceMetricsOverride", {
            "width": width, "height": height, "deviceScaleFactor": 1, "mobile": False,
        })

    def open(self, url: str) -> None:
        self.cmd("Page.navigate", {"url": url})
        for _ in range(100):
            time.sleep(0.05)
            res = self.cmd("Runtime.evaluate", {
                "expression": "document.readyState === 'complete' && typeof window.renderAt === 'function'",
                "returnByValue": True,
            })
            if res.get("result", {}).get("value"):
                break
        self.cmd("Runtime.evaluate", {"expression": "window.ready", "awaitPromise": True, "returnByValue": True})

    def frame(self, t: float) -> Image.Image:
        expr = (
            "(async()=>{window.renderAt(" + repr(float(t)) + ");"
            "await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r(true))));return true;})()"
        )
        self.cmd("Runtime.evaluate", {"expression": expr, "awaitPromise": True, "returnByValue": True})
        shot = self.cmd("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": False})
        return Image.open(io.BytesIO(base64.b64decode(shot["data"]))).convert("RGB")

    def close(self) -> None:
        try:
            self.ws.close()
        except Exception:
            pass
        if self.proc:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except Exception:
                self.proc.kill()
        shutil.rmtree(self.profile, ignore_errors=True)


# ------------------------------------------------------------------ gif encoding

def encode_gif(frames: list[Image.Image], delays: list[int], out_path: Path) -> None:
    """Encode a finite, non-looping GIF with one shared adaptive palette."""
    # Palette sample: 16 frames spread across the whole intro plus the final frame.
    picks = sorted({round(i * (len(frames) - 1) / 15) for i in range(16)} | {len(frames) - 1})
    thumbs = []
    for idx in picks:
        im = frames[idx]
        thumbs.append(im.resize((max(1, im.width // 3), max(1, im.height // 3)), Image.Resampling.LANCZOS))
    sample_w = max(t.width for t in thumbs)
    sample_h = sum(t.height for t in thumbs)
    montage = Image.new("RGB", (sample_w, sample_h))
    y = 0
    for t in thumbs:
        montage.paste(t, (0, y))
        y += t.height
    palette_img = montage.quantize(colors=255, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    qframes = [im.quantize(palette=palette_img, dither=Image.Dither.NONE) for im in frames]
    qframes[0].save(
        out_path,
        save_all=True,
        append_images=qframes[1:],
        duration=delays,
        optimize=True,
        disposal=1,
        comment=b"Dislike12 Ace of Spades intro",
    )


# ------------------------------------------------------------------ preview

def make_contact_sheet(frames: list[Image.Image], schedule: list[tuple[float, int]], times: list[float], out_path: Path) -> None:
    by_t = {t: i for i, (t, _) in enumerate(schedule)}
    tiles = []
    for t in times:
        idx = by_t.get(round(t, 3))
        if idx is None:
            idx = min(range(len(schedule)), key=lambda i: abs(schedule[i][0] - t))
        im = frames[idx].copy()
        im.thumbnail((420, 420), Image.Resampling.LANCZOS)
        canvas = Image.new("RGB", (im.width, im.height + 22), (16, 12, 24))
        canvas.paste(im, (0, 22))
        d = ImageDraw.Draw(canvas)
        d.text((6, 4), f"t={schedule[idx][0]:.2f}s", fill=(245, 217, 149))
        tiles.append(canvas)
    cols = 4
    tw = max(t.width for t in tiles)
    th = max(t.height for t in tiles)
    rows = math.ceil(len(tiles) / cols)
    sheet = Image.new("RGB", (cols * tw, rows * th), (10, 8, 16))
    for i, tile in enumerate(tiles):
        sheet.paste(tile, ((i % cols) * tw, (i // cols) * th))
    sheet.save(out_path, optimize=True)


# ------------------------------------------------------------------ build

FONT_REGULAR_B64 = base64.b64encode(FONT_REGULAR).decode("ascii")
FONT_BOLD_B64 = base64.b64encode(FONT_BOLD).decode("ascii")
PORTRAIT_URI = "data:image/png;base64," + base64.b64encode(PORTRAIT_PATH.read_bytes()).decode("ascii")


def output_names(variant: str) -> tuple[str, str]:
    size, mode = variant.split("-")
    prefix = "header-mobile" if size == "mobile" else "header"
    return f"{prefix}-{mode}.gif", f"{prefix}-{mode}.png"


def build_variant(variant: str, out_dir: Path, preview_dir: Path | None, keep_frames: Path | None) -> dict:
    lay = layout_for(variant)
    W, H = lay["W"], lay["H"]
    gif_w, gif_h = lay["gif_w"], lay["gif_h"]
    html = build_stage_html(lay)
    tmp = Path(tempfile.mkdtemp(prefix=f"hero-{variant}-"))
    html_path = tmp / "stage.html"
    html_path.write_text(html, encoding="utf-8")

    chrome = Chrome(W, H)
    try:
        chrome.open(html_path.as_uri())
        native_frames: list[Image.Image] = []
        for t, _ in SCHEDULE:
            native_frames.append(chrome.frame(t))
    finally:
        chrome.close()

    # Static fallback PNG from the final stable frame at native stage size.
    gif_name, png_name = output_names(variant)
    out_dir.mkdir(parents=True, exist_ok=True)
    final_native = native_frames[-1]
    final_native.save(out_dir / png_name, optimize=True)

    # GIF frames: scaled to the output size.
    if (gif_w, gif_h) != (W, H):
        frames = [im.resize((gif_w, gif_h), Image.Resampling.LANCZOS) for im in native_frames]
    else:
        frames = native_frames
    delays = [d for _, d in SCHEDULE]
    encode_gif(frames, delays, out_dir / gif_name)

    info = {
        "variant": variant,
        "gif": gif_name,
        "png": png_name,
        "size": [gif_w, gif_h],
        "frames": len(frames),
        "gif_bytes": (out_dir / gif_name).stat().st_size,
        "png_bytes": (out_dir / png_name).stat().st_size,
    }

    if preview_dir is not None or keep_frames is not None:
        if preview_dir is not None:
            preview_dir.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(out_dir / png_name, preview_dir / f"{variant}-final.png")
            shutil.copyfile(out_dir / gif_name, preview_dir / f"{variant}-intro.gif")
            times = [0.20, 0.65, 1.10, 1.20, 1.60, 1.98, 2.40, 2.70, 3.40, 4.10, 4.80, 5.20, 5.95, 6.70, 7.30, 7.90, 8.30, 8.90, 9.50, 10.10, 10.40, 10.70, 11.30, 12.00, 12.80, 13.50, 14.30, 15.00, 15.70, 16.30, 16.80, 17.80, 18.80, 19.80]
            make_contact_sheet(native_frames, SCHEDULE, times, preview_dir / f"{variant}-contact.png")
        if keep_frames is not None:
            keep_frames.mkdir(parents=True, exist_ok=True)
            for t, _ in SCHEDULE:
                idx = [s[0] for s in SCHEDULE].index(t)
                native_frames[idx].save(keep_frames / f"t{int(round(t*1000)):05d}.png")
    shutil.rmtree(tmp, ignore_errors=True)
    return info


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--variants", default=",".join(VARIANTS), help="comma list: " + ", ".join(VARIANTS))
    parser.add_argument("--out-dir", type=Path, default=ROOT / "profile" / "cards")
    parser.add_argument("--preview-dir", type=Path, default=None)
    parser.add_argument("--keep-frames", type=Path, default=None)
    args = parser.parse_args()
    variants = [v.strip() for v in args.variants.split(",") if v.strip()]
    for v in variants:
        if v not in VARIANTS:
            print(f"unknown variant: {v}", file=sys.stderr)
            return 2
    for v in variants:
        start = time.time()
        info = build_variant(v, args.out_dir, args.preview_dir, args.keep_frames)
        print(
            f"{info['variant']}: {info['gif']} {info['size'][0]}x{info['size'][1]} "
            f"{info['frames']} frames {info['gif_bytes']/1024:.0f} KiB | {info['png']} "
            f"{info['png_bytes']/1024:.0f} KiB ({time.time()-start:.1f}s)"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())

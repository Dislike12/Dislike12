#!/usr/bin/env python3
"""Generate every royal-purple profile card in dark and light mode, plus README.md.

Architecture follows the reference profile design: each card is a pure SVG with
per-card subsetted JetBrains Mono embedded as base64, CSS keyframe motion that
honours prefers-reduced-motion, and a matching light/dark pair. README.md uses
<picture> elements with prefers-color-scheme sources.

The animated Ace of Spades hero banner is built here as pure SVG/CSS for
desktop and mobile in dark and light mode (header-*.svg), with static PNG
fallbacks (header-*.png). Shared card faces, layout and skill metadata come
from generate_hero.py. The legacy GIF renders remain in profile/cards/ as an
archive of the finite intro and are not referenced by the README.

Data comes from profile/data/github.json (written by generate_stats.py).
Theme tokens come from profile/config/theme.json.
Content comes from profile/config/profile.json.

Usage:
  python3 profile/scripts/generate_cards.py
  python3 profile/scripts/generate_cards.py --preview-dir /tmp/dislike12-preview
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import math
import sys
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parents[2]
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import generate_hero as hero  # shared hero layout, card faces and skill metadata
PROFILE_DIR = ROOT / "profile"
THEME = json.loads((PROFILE_DIR / "config" / "theme.json").read_text(encoding="utf-8"))
PROFILE = json.loads((PROFILE_DIR / "config" / "profile.json").read_text(encoding="utf-8"))
ICONS = json.loads((PROFILE_DIR / "config" / "icons.json").read_text(encoding="utf-8"))
DATA = json.loads((PROFILE_DIR / "data" / "github.json").read_text(encoding="utf-8"))

CARDS_DIR = PROFILE_DIR / "cards"
README_PATH = ROOT / "README.md"
PORTRAIT_PATH = ROOT / THEME["portrait"]["output"]
AWARD_PATH = ROOT / THEME["portrait"]["awardOutput"]
FONT_REGULAR = (PROFILE_DIR / "fonts" / "JetBrainsMono-Regular.ttf").read_bytes()
FONT_BOLD = (PROFILE_DIR / "fonts" / "JetBrainsMono-Bold.ttf").read_bytes()

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


# ------------------------------------------------------------------ helpers

def r(n: float) -> float:
    return round(n * 100) / 100


def esc(value) -> str:
    return (
        str(value)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


def wrap_text(text: str, max_chars: int, max_lines: int) -> list[str]:
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        if not current:
            current = word
        elif len(current) + 1 + len(word) <= max_chars:
            current += " " + word
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    if len(lines) > max_lines:
        kept = lines[:max_lines]
        kept[-1] = kept[-1].rsplit(" ", 1)[0] + "..."
        return kept
    return lines


def hash_hex(text: str) -> str:
    h1 = 0x811C9DC5
    h2 = 5381
    for ch in text:
        h1 = ((h1 ^ ord(ch)) * 0x01000193) & 0xFFFFFFFF
        h2 = ((h2 << 5) + h2 + ord(ch)) & 0xFFFFFFFF
    return f"{(h1 ^ h2) & 0xFFFFFFFF:08x}"[:7]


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


# ------------------------------------------------------------------ fonts

_font_cache: dict[str, str] = {}


def font_css_for(charset: set[str]) -> str:
    text = "".join(sorted(charset)) + " "
    cached = _font_cache.get(text)
    if cached:
        return cached

    def make(data: bytes) -> bytes:
        font = TTFont(io.BytesIO(data))
        opts = subset.Options()
        opts.layout_features = ["*"]
        sub = subset.Subsetter(options=opts)
        sub.populate(text=text)
        sub.subset(font)
        buf = io.BytesIO()
        font.save(buf)
        return buf.getvalue()

    regular = base64.b64encode(make(FONT_REGULAR)).decode("ascii")
    bold = base64.b64encode(make(FONT_BOLD)).decode("ascii")
    css = (
        "@font-face{font-family:'JetBrains Mono';font-style:normal;font-weight:400;"
        f"src:url(data:font/ttf;base64,{regular}) format('truetype')}}"
        "@font-face{font-family:'JetBrains Mono';font-style:normal;font-weight:700;"
        f"src:url(data:font/ttf;base64,{bold}) format('truetype')}}"
        "text{font-family:'JetBrains Mono',ui-monospace,'Courier New',monospace;white-space:pre}"
    )
    _font_cache[text] = css
    return css


# ------------------------------------------------------------------ card

class Card:
    def __init__(self, w: int, h: int, mode: str, radius: int | None = None):
        self.w = w
        self.h = h
        self.mode = mode
        self.c = THEME[mode]
        self.radius = radius if radius is not None else THEME["radii"]["card"]
        self.body: list[str] = []
        self.defs: list[str] = []
        self.css: list[str] = []
        self.chars: set[str] = set(" inut0123456789")
        self.frame_fill: str | None = None
        self.frame_stroke: str | None = None

    def add(self, svg: str) -> None:
        self.body.append(svg)

    def track(self, text: str) -> None:
        self.chars.update(str(text))

    def text(
        self,
        x: float,
        y: float,
        string: str,
        *,
        size: float = 16,
        weight: int = 400,
        fill: str | None = None,
        anchor: str = "start",
        cls: str = "",
        style: str = "",
        ls: float = 0,
        opacity: float = 1,
        raw: bool = False,
    ) -> str:
        self.track(string)
        attrs = [
            f'x="{r(x)}"',
            f'y="{r(y)}"',
            f'font-size="{size}"',
            f'font-weight="{weight}"' if weight != 400 else "",
            f'fill="{fill or self.c["text"]}"',
            f'text-anchor="{anchor}"' if anchor != "start" else "",
            f'letter-spacing="{ls}"' if ls else "",
            f'class="{cls}"' if cls else "",
            f'style="{style}"' if style else "",
            f'opacity="{opacity}"' if opacity != 1 else "",
        ]
        attr_str = " ".join(a for a in attrs if a)
        inner = string if raw else esc(string)
        return f"<text {attr_str}>{inner}</text>"

    def frame(self) -> str:
        fill = self.frame_fill or self.c["bg"]
        stroke = self.frame_stroke or self.c["border"]
        return (
            f'<rect x="1" y="1" width="{self.w - 2}" height="{self.h - 2}" rx="{self.radius}" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="2"/>'
        )

    def finish(self, label: str) -> str:
        style = font_css_for(self.chars) + "\n" + "\n".join(self.css)
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.w}" height="{self.h}" '
            f'viewBox="0 0 {self.w} {self.h}" role="img" aria-label="{esc(label)}">'
            f'<title>{esc(label)}</title>'
            f'<defs><style><![CDATA[{style}]]></style>{"".join(self.defs)}</defs>'
            f"{self.frame()}{''.join(self.body)}</svg>"
        )


def motion(T: float, extra: str = "") -> str:
    css = "@media (prefers-reduced-motion: no-preference){"
    css += ".pop,.flip,.drop,.hot,.nl,.bfill{transform-box:fill-box;transform-origin:center}"
    css += "@keyframes pop{0%{opacity:0;transform:scale(.2)}4%{opacity:1;transform:scale(1.14)}6%{opacity:1;transform:scale(1)}96%{opacity:1;transform:scale(1)}98%{opacity:0;transform:scale(.2)}100%{opacity:0;transform:scale(.2)}}"
    css += "@keyframes rise{0%{opacity:0;transform:translateY(10px)}5%{opacity:1;transform:translateY(0)}96%{opacity:1;transform:translateY(0)}98%{opacity:0;transform:translateY(-6px)}100%{opacity:0;transform:translateY(-6px)}}"
    css += "@keyframes drop{0%{opacity:0;transform:translateY(-46px)}4%{opacity:1;transform:translateY(5px)}6%{opacity:1;transform:translateY(0)}96%{opacity:1;transform:translateY(0)}98%{opacity:0;transform:translateY(-30px)}100%{opacity:0;transform:translateY(-30px)}}"
    css += "@keyframes flip{0%{opacity:0;transform:scaleX(.05) scaleY(.7)}5%{opacity:1;transform:scaleX(1.1) scaleY(1.04)}7%{opacity:1;transform:scaleX(1) scaleY(1)}96%{opacity:1;transform:scaleX(1) scaleY(1)}98%{opacity:0;transform:scaleX(.05) scaleY(.7)}100%{opacity:0;transform:scaleX(.05) scaleY(.7)}}"
    css += ".pop{animation:pop " + str(T) + "s linear infinite both}"
    css += ".rise{animation:rise " + str(T) + "s linear infinite both}"
    css += ".drop{animation:drop " + str(T) + "s linear infinite both}"
    css += ".flip{animation:flip " + str(T) + "s linear infinite both}"
    css += extra
    css += "}"
    return css


# ------------------------------------------------------------------ icons

def logo(spec: str, cx: float, cy: float, size: float, fill: str, line_fill: str) -> str:
    icon = ICONS.get(spec) if not spec.startswith("line:") else None
    if icon:
        s = size / 24.0
        return (
            f'<path d="{icon["path"]}" fill="{fill}" '
            f'transform="translate({r(cx - size / 2)} {r(cy - size / 2)}) scale({r(s)})"/>'
        )
    marks = {"line:in": "in", "line:ut": "ut"}
    mark = marks.get(spec, "?")
    half = size / 2
    return (
        f'<rect x="{r(cx - half)}" y="{r(cy - half)}" width="{r(size)}" height="{r(size)}" rx="{r(size * 0.22)}" '
        f'fill="none" stroke="{line_fill}" stroke-width="{r(size * 0.07)}"/>'
        f'<text x="{r(cx)}" y="{r(cy + size * 0.14)}" font-size="{r(size * 0.42)}" font-weight="700" '
        f'fill="{line_fill}" text-anchor="middle">{esc(mark)}</text>'
    )


# 5x7 LED font for the hero name
PIXEL = {
    "A": [".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
    "B": ["####.", "#...#", "#...#", "####.", "#...#", "#...#", "####."],
    "C": [".####", "#....", "#....", "#....", "#....", "#....", ".####"],
    "D": ["####.", "#...#", "#...#", "#...#", "#...#", "#...#", "####."],
    "E": ["#####", "#....", "#....", "####.", "#....", "#....", "#####"],
    "F": ["#####", "#....", "#....", "####.", "#....", "#....", "#...."],
    "G": [".####", "#....", "#....", "#.###", "#...#", "#...#", ".####"],
    "H": ["#...#", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
    "I": ["#####", "..#..", "..#..", "..#..", "..#..", "..#..", "#####"],
    "J": ["..###", "....#", "....#", "....#", "....#", "#...#", ".###."],
    "K": ["#...#", "#..#.", "#.#..", "##...", "#.#..", "#..#.", "#...#"],
    "L": ["#....", "#....", "#....", "#....", "#....", "#....", "#####"],
    "M": ["#...#", "##.##", "#.#.#", "#.#.#", "#...#", "#...#", "#...#"],
    "N": ["#...#", "##..#", "#.#.#", "#.#.#", "#..##", "#...#", "#...#"],
    "O": [".###.", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
    "P": ["####.", "#...#", "#...#", "####.", "#....", "#....", "#...."],
    "Q": [".###.", "#...#", "#...#", "#...#", "#.#.#", "#..#.", ".##.#"],
    "R": ["####.", "#...#", "#...#", "####.", "#.#..", "#..#.", "#...#"],
    "S": [".####", "#....", "#....", ".###.", "....#", "....#", "####."],
    "T": ["#####", "..#..", "..#..", "..#..", "..#..", "..#..", "..#.."],
    "U": ["#...#", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
    "V": ["#...#", "#...#", "#...#", "#...#", "#...#", ".#.#.", "..#.."],
    "W": ["#...#", "#...#", "#...#", "#.#.#", "#.#.#", "#.#.#", ".#.#."],
    "X": ["#...#", "#...#", ".#.#.", "..#..", ".#.#.", "#...#", "#...#"],
    "Y": ["#...#", "#...#", ".#.#.", "..#..", "..#..", "..#..", "..#.."],
    "Z": ["#####", "....#", "...#.", "..#..", ".#...", "#....", "#####"],
    "0": [".###.", "#...#", "#..##", "#.#.#", "##..#", "#...#", ".###."],
    "1": ["..#..", ".##..", "..#..", "..#..", "..#..", "..#..", ".###."],
    "2": [".###.", "#...#", "....#", "...#.", "..#..", ".#...", "#####"],
    "3": ["####.", "....#", "....#", ".###.", "....#", "....#", "####."],
    "4": ["...#.", "..##.", ".#.#.", "#..#.", "#####", "...#.", "...#."],
    "5": ["#####", "#....", "####.", "....#", "....#", "#...#", ".###."],
    "6": [".###.", "#....", "#....", "####.", "#...#", "#...#", ".###."],
    "7": ["#####", "....#", "...#.", "..#..", ".#...", ".#...", ".#..."],
    "8": [".###.", "#...#", "#...#", ".###.", "#...#", "#...#", ".###."],
    "9": [".###.", "#...#", "#...#", ".####", "....#", "....#", ".###."],
    " ": [".....", ".....", ".....", ".....", ".....", ".....", "....."],
    "-": [".....", ".....", ".....", "#####", ".....", ".....", "....."],
}


def name_grid(card: Card, nx0: float, ny0: float, n_cell: float, n_gap: float, T: float) -> tuple[float, float]:
    c = card.c
    L = c["levels"]
    name = PROFILE["shortName"].upper()[:8]
    letters = [PIXEL.get(ch, PIXEL[" "]) for ch in name]
    cols = len(letters) * 5 + (len(letters) - 1)
    pad = 2
    step = n_cell + n_gap
    name_w = (cols + pad * 2) * step - n_gap
    name_h = 7 * step - n_gap

    hot = c["goldSoft"] if card.mode == "dark" else c["gold"]
    dim = c["gold"] if card.mode == "dark" else c["goldSoft"]
    dust_hi = L[1]
    dust_lo = L[0]

    css = "@media (prefers-reduced-motion: no-preference){"
    css += (
        "@keyframes nl{0%,8%{fill:" + dim + ";opacity:.6;transform:scale(.72)}"
        "12%{fill:" + hot + ";opacity:1;transform:scale(1.4)}"
        "16%,96%{fill:" + hot + ";opacity:1;transform:scale(1)}"
        "98%,100%{fill:" + dim + ";opacity:.6;transform:scale(.72)}}"
    )
    css += ".nl{animation:nl " + str(T) + "s linear infinite both}"
    css += (
        "@keyframes sweep{0%,30%{opacity:0;transform:translateX(0)}33%{opacity:.55}"
        "49%{transform:translateX(" + str(r(name_w + 40)) + "px);opacity:.45}"
        "52%,100%{opacity:0;transform:translateX(" + str(r(name_w + 40)) + "px)}}"
    )
    css += ".sweep{animation:sweep " + str(T) + "s linear infinite both}"
    css += "}"
    card.css.append(css)

    letter_at = {}
    for li, glyph in enumerate(letters):
        for row in range(7):
            for col in range(5):
                if glyph[row][col] == "#":
                    letter_at[f"{li * 6 + col},{row}"] = True

    rnd = rng_from(PROFILE["username"] + "-name")
    parts: list[str] = []
    for gx in range(-pad, cols + pad):
        for row in range(7):
            x = nx0 + (gx + pad) * step
            y = ny0 + row * step
            if f"{gx},{row}" in letter_at:
                delay = r(0.8 + (gx + pad) * 0.05)
                parts.append(
                    f'<rect class="nl" x="{r(x)}" y="{r(y)}" width="{r(n_cell)}" height="{r(n_cell)}" '
                    f'rx="{r(n_cell * 0.22)}" fill="{hot}" style="animation-delay:{delay}s"/>'
                )
            else:
                roll = rnd()
                fill = dust_hi if roll < 0.32 else dust_lo
                delay = r(0.1 + (gx + pad) * 0.03 + row * 0.012)
                parts.append(
                    f'<rect class="pop" x="{r(x)}" y="{r(y)}" width="{r(n_cell)}" height="{r(n_cell)}" '
                    f'rx="{r(n_cell * 0.22)}" fill="{fill}" style="animation-delay:{delay}s"/>'
                )
    card.defs.append(
        '<linearGradient id="sweepGrad" x1="0" y1="0" x2="1" y2="0">'
        '<stop offset="0" stop-color="#ffffff" stop-opacity="0"/>'
        '<stop offset=".5" stop-color="#ffffff" stop-opacity=".8"/>'
        '<stop offset="1" stop-color="#ffffff" stop-opacity="0"/></linearGradient>'
    )
    card.add("".join(parts))
    card.add(
        f'<rect class="sweep" x="{r(nx0 - 55)}" y="{r(ny0 - 12)}" width="110" height="{r(name_h + 24)}" '
        f'rx="10" fill="url(#sweepGrad)" opacity="0"/>'
    )
    return name_w, name_h


def trophy_glyph(cx: float, cy: float, size: float, fill: str, stroke: str) -> str:
    """Small hand-built trophy mark (cup, handles, stem, base)."""
    s = size / 24.0
    return (
        f'<g transform="translate({r(cx - 12 * s)} {r(cy - 12 * s)}) scale({r(s)})">'
        f'<path d="M6 2H18V7C18 11.2 15.4 13.8 12 14.4C8.6 13.8 6 11.2 6 7V2Z" fill="{fill}"/>'
        f'<path d="M6 4H2.6V6.4C2.6 9.4 4.6 11.2 7.2 11.6" fill="none" stroke="{stroke}" stroke-width="1.9" stroke-linecap="round"/>'
        f'<path d="M18 4H21.4V6.4C21.4 9.4 19.4 11.2 16.8 11.6" fill="none" stroke="{stroke}" stroke-width="1.9" stroke-linecap="round"/>'
        f'<rect x="10.6" y="14.2" width="2.8" height="4.4" fill="{fill}"/>'
        f'<rect x="7" y="18.6" width="10" height="2.2" rx="1" fill="{fill}"/>'
        f'<rect x="5.2" y="20.8" width="13.6" height="2.4" rx="1.1" fill="{fill}"/>'
        f'</g>'
    )


def spade_mark(cx: float, cy: float, size: float, fill: str) -> str:
    """Symmetrical playing-card spade silhouette centred on (cx, cy).

    Drawn in a 32 x 40 box: pointed top, two rounded lobes and a flared stem.
    The height equals `size`.
    """
    s = size / 40.0
    return (
        f'<g transform="translate({r(cx - 16 * s)} {r(cy - 20 * s)}) scale({r(s)})">'
        f'<path d="M16 2C13.2 7.2 4 13.6 4 21.2C4 26 7.6 29.4 11.6 29.4'
        f'C13.8 29.4 15.2 28.2 16 26.4C16.8 28.2 18.2 29.4 20.4 29.4'
        f'C24.4 29.4 28 26 28 21.2C28 13.6 18.8 7.2 16 2Z" fill="{fill}"/>'
        f'<path d="M16 21.6C14.4 25.6 11.6 28.8 9.8 31.8C8.8 33.4 8 34.8 7.2 36.2'
        f'C7.9 37 9.2 37.6 10.6 37.6H21.4C22.8 37.6 24.1 37 24.8 36.2'
        f'C24 34.8 23.2 33.4 22.2 31.8C20.4 28.8 17.6 25.6 16 21.6Z" fill="{fill}"/>'
        f'</g>'
    )


def playing_card_corners(card: Card, x: float, y: float, w: float, h: float) -> str:
    """Ace of Spades corner indices: top-left A + spade, bottom-right rotated 180 degrees.

    Dimensions scale with the portrait frame so desktop and mobile frames stay
    proportionate. The indices are unboxed and align to the inner gold border,
    using a champagne-gold serif A and spade inside the rounded portrait clip.
    The lower-right copy sits at reduced opacity so it does not compete with
    the trophy or the person's hand.
    """
    c = card.c
    scale = w / 448.0
    if card.mode == "dark":
        g0, g1, g2 = "#FFF2CC", "#F5D995", "#D9B166"
    else:
        g0, g1, g2 = "#D8B062", "#B07C1F", "#8A5D10"
    card.defs.append(
        '<linearGradient id="cornerGold" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0" stop-color="{g0}"/><stop offset=".5" stop-color="{g1}"/>'
        f'<stop offset="1" stop-color="{g2}"/></linearGradient>'
    )
    gold = "url(#cornerGold)"

    letter_size = r(33 * scale)
    spade_size = r(23.5 * scale)
    gap = r(4.5 * scale)
    inset = r(6 * scale)
    margin = r(10 * scale)

    cap_h = letter_size * 0.70
    bx = x + inset + margin
    by = y + inset + margin
    cx = bx + max(letter_size * 0.40, spade_size * 0.20)
    letter_base = by + cap_h
    spade_cy = letter_base + gap + spade_size / 2

    index = (
        f'<text x="{r(cx)}" y="{r(letter_base)}" font-size="{letter_size}" font-weight="400" '
        f'fill="{gold}" text-anchor="middle" '
        f'style="font-family:Georgia, &apos;Times New Roman&apos;, Times, serif">A</text>'
        f'{spade_mark(cx, spade_cy, spade_size, gold)}'
    )
    px = x + w / 2
    py = y + h / 2
    return (
        f'<g clip-path="url(#portraitClip)" aria-hidden="true">'
        f'<g opacity=".92">{index}</g>'
        f'<g transform="rotate(180 {r(px)} {r(py)})" opacity=".76">{index}</g>'
        f'</g>'
    )


def portrait_frame(card: Card, x: float, y: float, w: float, h: float, photo_uri: str) -> str:
    c = card.c
    pad = 8
    card.defs.append(
        f'<clipPath id="portraitClip"><rect x="{x}" y="{y}" width="{w}" height="{h}" rx="22"/></clipPath>'
    )
    inner = 6
    return (
        f'<g class="rise" style="animation-delay:.1s">'
        f'<rect x="{x - pad}" y="{y - pad}" width="{w + pad * 2}" height="{h + pad * 2}" rx="30" '
        f'fill="{c["card"]}" stroke="{c["goldBorder"]}" stroke-width="2.2"/>'
        f'<rect x="{x - 3}" y="{y - 3}" width="{w + 6}" height="{h + 6}" rx="25" fill="none" '
        f'stroke="{c["border"]}" stroke-width="1.2"/>'
        f'<image href="{photo_uri}" x="{x}" y="{y}" width="{w}" height="{h}" '
        f'preserveAspectRatio="xMidYMid meet" clip-path="url(#portraitClip)"/>'
        f'<rect x="{x + inner}" y="{y + inner}" width="{w - inner * 2}" height="{h - inner * 2}" '
        f'rx="{22 - inner}" fill="none" stroke="{c["gold"]}" stroke-opacity=".55" stroke-width="1.2"/>'
        f'{playing_card_corners(card, x, y, w, h)}'
        f'<rect class="pop" x="{x - pad}" y="{y - pad}" width="18" height="18" rx="5" fill="{c["gold"]}" style="animation-delay:.2s"/>'
        f'<rect class="pop" x="{x + w + pad - 18}" y="{y + h + pad - 18}" width="18" height="18" rx="5" fill="{c["gold"]}" style="animation-delay:.3s"/>'
        f'</g>'
    )


# ------------------------------------------------------------------ SVG hero (header cards)

def hero_baseline(top: float, size: float, line_height: float | None = None) -> float:
    """Approximate the CSS text baseline for an absolutely positioned line."""
    if line_height is not None:
        return top + line_height / 2 + 0.36 * size
    return top + 1.02 * size


def sec(value: float) -> str:
    return f"{value:.3f}s"


def eios(value: float) -> float:
    value = min(1.0, max(0.0, value))
    return 0.5 - 0.5 * math.cos(math.pi * value)


def hero_name_grid(card: Card, layout: dict, nx0: float, ny0: float) -> tuple[float, float]:
    """KAIF LED matrix: staggered left-to-right reveal, persistent dots, periodic sweep."""
    c = card.c
    dark = card.mode == "dark"
    cell = layout["cell"]
    gap = layout["gap"]
    step = cell + gap
    name = PROFILE["shortName"].upper()[:8]
    letters = [PIXEL.get(ch, PIXEL[" "]) for ch in name]
    cols = len(letters) * 5 + (len(letters) - 1)
    pad = 2
    width = (cols + pad * 2) * step - gap
    height = 7 * step - gap

    active = "#E4D8FF" if dark else "#4F2790"
    hot = "#F5D995" if dark else "#B07C1F"
    dim = "#5B3F86" if dark else "#D2BCEF"
    dust_hi = c["levels"][1]
    dust_lo = c["levels"][0]

    if dark:
        sweep_stops = (
            '<stop offset="0" stop-color="#FFF3D2" stop-opacity="0"/>'
            '<stop offset=".25" stop-color="#F5D995" stop-opacity=".28"/>'
            '<stop offset=".5" stop-color="#FFF6DC" stop-opacity=".72"/>'
            '<stop offset=".75" stop-color="#F5D995" stop-opacity=".28"/>'
            '<stop offset="1" stop-color="#FFF3D2" stop-opacity="0"/>'
        )
    else:
        sweep_stops = (
            '<stop offset="0" stop-color="#F2D28B" stop-opacity="0"/>'
            '<stop offset=".25" stop-color="#E8BD62" stop-opacity=".2"/>'
            '<stop offset=".5" stop-color="#D9AC5A" stop-opacity=".52"/>'
            '<stop offset=".75" stop-color="#E8BD62" stop-opacity=".2"/>'
            '<stop offset="1" stop-color="#F2D28B" stop-opacity="0"/>'
        )
    card.defs.append(
        '<linearGradient id="sweepGrad" x1="0" y1="0" x2="1" y2="0">' + sweep_stops + "</linearGradient>"
    )

    letter_at: set[tuple[int, int]] = set()
    for li, glyph in enumerate(letters):
        for row in range(7):
            for col in range(5):
                if glyph[row][col] == "#":
                    letter_at.add((li * 6 + col, row))

    css = (
        ".nl,.dust{transform-box:fill-box;transform-origin:center}"
        f".nl{{fill:{active}}}"
        ".sweep{opacity:0}"
        "@media (prefers-reduced-motion: no-preference){"
        "@keyframes heroNameShow{0%{opacity:0}100%{opacity:1}}"
        "#heroName{animation:heroNameShow .01s linear 4.9s both}"
        "@keyframes nlIn{0%{fill:" + dim + ";opacity:.55;transform:scale(.72)}"
        "55%{fill:" + hot + ";opacity:1;transform:scale(1.28)}"
        "100%{fill:" + active + ";opacity:1;transform:scale(1)}}"
        "@keyframes nlGlow{0%,14%{fill:" + active + ";opacity:1;transform:scale(1)}"
        "18%{fill:" + hot + ";opacity:1;transform:scale(1.06)}"
        "22%,100%{fill:" + active + ";opacity:1;transform:scale(1)}}"
        ".nl{animation-name:nlIn,nlGlow;animation-duration:.28s,12s;"
        "animation-timing-function:cubic-bezier(.25,.6,.3,1),ease-in-out;"
        "animation-delay:var(--d),var(--p);animation-fill-mode:both,none;"
        "animation-iteration-count:1,infinite}"
        "@keyframes dustIn{0%{opacity:0;transform:scale(.5)}100%{opacity:1;transform:scale(1)}}"
        ".dust{animation-name:dustIn;animation-duration:.22s;"
        "animation-timing-function:cubic-bezier(.25,.6,.3,1);"
        "animation-delay:var(--dd);animation-fill-mode:both}"
        "@keyframes sweep{0%,30%{opacity:0;transform:translateX(0)}"
        "33%{opacity:.55}49%{opacity:.45;transform:translateX(" + str(r(width + 40)) + "px)}"
        "52%,100%{opacity:0;transform:translateX(" + str(r(width + 40)) + "px)}}"
        ".sweep{animation:sweep 12s linear 2.7s infinite both}"
        "}"
    )
    card.css.append(css)

    rnd = rng_from(PROFILE["username"] + "-name")
    parts = [f'<g id="heroName">']
    for gx in range(-pad, cols + pad):
        for row in range(7):
            x = nx0 + (gx + pad) * step
            y = ny0 + row * step
            col_idx = gx + pad
            if (gx, row) in letter_at:
                delay = 4.9 + col_idx * 0.033 + row * 0.004
                pulse = 6.5 + col_idx * 0.01
                parts.append(
                    f'<rect class="nl" x="{r(x)}" y="{r(y)}" width="{r(cell)}" height="{r(cell)}" '
                    f'rx="{r(cell * 0.24)}" style="--d:{sec(delay)};--p:{sec(pulse)}"/>'
                )
            else:
                roll = rnd()
                fill = dust_hi if roll < 0.34 else dust_lo
                delay = 4.9 + col_idx * 0.018 + row * 0.008
                parts.append(
                    f'<rect class="dust" x="{r(x)}" y="{r(y)}" width="{r(cell)}" height="{r(cell)}" '
                    f'rx="{r(cell * 0.24)}" fill="{fill}" style="--dd:{sec(delay)}"/>'
                )
    parts.append(
        f'<rect class="sweep" x="{r(nx0 - 55)}" y="{r(ny0 - 12)}" width="110" height="{r(height + 24)}" '
        f'rx="10" fill="url(#sweepGrad)"/>'
    )
    parts.append("</g>")
    card.add("".join(parts))
    return width, height


def hero_faces(card: Card, layout: dict, photo_uri: str) -> str:
    c = card.c
    for prefix in ("f", "b"):
        block = hero.card_or_defs(prefix)
        card.defs.append(block.removeprefix("<defs>").removesuffix("</defs>"))

    card.track("ACE OF SPADES A")
    card.defs.extend([
        '<linearGradient id="cardBackBg" x1="0" y1="0" x2=".78" y2=".66">'
        '<stop offset="0" stop-color="#28144F"/><stop offset=".52" stop-color="#1A0B3A"/>'
        '<stop offset="1" stop-color="#26124D"/></linearGradient>',
        '<linearGradient id="cardEdgeGrad" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0" stop-color="#7E5514"/><stop offset=".18" stop-color="#F2D28B"/>'
        '<stop offset=".48" stop-color="#C99A45"/><stop offset=".78" stop-color="#F2D28B"/>'
        '<stop offset="1" stop-color="#7E5514"/></linearGradient>',
        '<linearGradient id="sheenGrad" x1="0" y1="0" x2="1" y2="0">'
        '<stop offset="0" stop-color="#FFF4D6" stop-opacity="0"/>'
        '<stop offset=".35" stop-color="#FFF4D6" stop-opacity=".24"/>'
        '<stop offset=".5" stop-color="#FFFFFF" stop-opacity=".48"/>'
        '<stop offset=".65" stop-color="#FFF4D6" stop-opacity=".24"/>'
        '<stop offset="1" stop-color="#FFF4D6" stop-opacity="0"/></linearGradient>',
        '<radialGradient id="cardShadowGrad" cx=".5" cy=".52" r=".72">'
        '<stop offset="0" stop-color="#080314" stop-opacity=".72"/>'
        '<stop offset=".583" stop-color="#080314" stop-opacity=".4"/>'
        '<stop offset="1" stop-color="#080314" stop-opacity="0"/></radialGradient>',
        '<clipPath id="cardClip"><rect x="0" y="0" width="464" height="688" rx="30"/></clipPath>',
        '<clipPath id="portraitClip"><rect x="8" y="8" width="448" height="672" rx="22"/></clipPath>',
        f'<linearGradient id="skillUnderline" x1="0" y1="0" x2="1" y2="0">'
        f'<stop offset="0" stop-color="{c["gold"]}" stop-opacity="1"/>'
        f'<stop offset="1" stop-color="{c["gold"]}" stop-opacity="0"/></linearGradient>',
    ])

    back = (
        '<g id="heroFaceBack" class="hero-face hero-back">'
        '<rect x="0" y="0" width="464" height="688" rx="30" fill="url(#cardBackBg)"/>'
        '<g clip-path="url(#cardClip)">'
        '<rect x="10" y="10" width="444" height="668" rx="23" fill="url(#bLattice)"/>'
        '<rect x="1.4" y="1.4" width="461.2" height="685.2" rx="28.6" fill="none" stroke="url(#bGold)" stroke-width="2.6"/>'
        '<rect x="18" y="18" width="428" height="652" rx="20" fill="none" stroke="url(#bGold)" stroke-opacity=".62" stroke-width="1.4"/>'
        '<rect x="25" y="25" width="414" height="638" rx="16" fill="none" stroke="#F5D995" stroke-opacity=".24" stroke-width="1"/>'
        '<use href="#bFiligreeDef"/><use href="#bFiligreeDef" transform="rotate(90 232 344)"/>'
        '<use href="#bFiligreeDef" transform="rotate(180 232 344)"/><use href="#bFiligreeDef" transform="rotate(270 232 344)"/>'
        '<path d="M142 94H208M256 94H322M142 604H208M256 604H322" stroke="url(#bGold)" stroke-width="1.3" stroke-opacity=".55" stroke-linecap="round"/>'
        '<use href="#bStar" transform="translate(232 94) scale(.8)"/>'
        '<use href="#bStar" transform="translate(232 604) scale(.8)"/>'
        f'<rect x="134" y="90" width="7.5" height="7.5" rx="1" transform="rotate(45 137.75 93.75)" fill="{c["gold"]}"/>'
        f'<rect x="322.5" y="90" width="7.5" height="7.5" rx="1" transform="rotate(45 326.25 93.75)" fill="{c["gold"]}"/>'
        f'<rect x="134" y="600" width="7.5" height="7.5" rx="1" transform="rotate(45 137.75 603.75)" fill="{c["gold"]}"/>'
        f'<rect x="322.5" y="600" width="7.5" height="7.5" rx="1" transform="rotate(45 326.25 603.75)" fill="{c["gold"]}"/>'
        '<circle cx="232" cy="344" r="148" fill="#1A0B3A" fill-opacity=".55" stroke="url(#bGold)" stroke-opacity=".5" stroke-width="1.3"/>'
        '<circle cx="232" cy="344" r="138" fill="none" stroke="url(#bGold)" stroke-width="1.9"/>'
        '<circle cx="232" cy="344" r="129" fill="none" stroke="#F5D995" stroke-opacity=".38" stroke-width="1.1" stroke-dasharray="2 7" stroke-linecap="round"/>'
        '<text x="232" y="283" font-family="Georgia, &apos;Noto Serif&apos;, &apos;Times New Roman&apos;, serif" font-size="74" text-anchor="middle" fill="url(#bGoldBright)">A</text>'
        '<use href="#bSpade" transform="translate(166.4 292) scale(4.1)" fill="url(#bGoldBright)"/>'
        '<text x="232" y="526" font-family="&apos;JetBrains Mono&apos;, monospace" font-size="10" letter-spacing="5.2" text-anchor="middle" fill="#E8BD62" opacity=".72">ACE OF SPADES</text>'
        f'<g fill="{c["gold"]}" opacity=".7">'
        '<rect x="54" y="340" width="8" height="8" rx="1.2" transform="rotate(45 58 344)"/>'
        '<rect x="402" y="340" width="8" height="8" rx="1.2" transform="rotate(45 406 344)"/></g>'
        + hero.stars_svg("b")
        + '<rect id="heroBackShade" class="hero-shade" x="0" y="0" width="464" height="688" fill="#0B0518"/>'
        '</g></g>'
    )

    front = (
        '<g id="heroFaceFront" class="hero-face hero-front">'
        '<rect x="0" y="0" width="464" height="688" rx="30" fill="#1A0B3A"/>'
        '<g clip-path="url(#cardClip)">'
        f'<image href="{photo_uri}" x="8" y="8" width="448" height="672" preserveAspectRatio="xMidYMid slice" clip-path="url(#portraitClip)"/>'
        + hero.borders_svg("f")
        + '<g id="heroFrontIndices" class="hero-indices">'
        '<use href="#fAceIndex" opacity=".96"/>'
        '<use href="#fAceIndex" transform="rotate(180 232 344)" opacity=".8"/></g>'
        '<use href="#fFiligreeDef" opacity=".86"/>'
        '<use href="#fFiligreeDef" transform="rotate(180 232 344)" opacity=".58"/>'
        + hero.stars_svg("f")
        + '<rect class="hero-sheen" x="-160" y="-90" width="120" height="880" fill="url(#sheenGrad)"/>'
        '<rect id="heroFrontShade" class="hero-shade" x="0" y="0" width="464" height="688" fill="#0B0518"/>'
        '</g></g>'
    )
    edge = (
        '<g id="heroEdge" class="hero-edge">'
        '<rect x="227" y="8" width="10" height="672" rx="4" fill="url(#cardEdgeGrad)"/></g>'
    )
    return back + front + edge


def hero_flip_css(card: Card, layout: dict) -> str:
    persp = layout["perspective"]
    dark = card.mode == "dark"
    shadow_max = 0.55 if dark else 0.34

    back_stops: list[str] = []
    for i in range(11):
        p = i * 0.05
        ang = 180 * eios(p)
        back_stops.append(f"{r(p * 100)}%{{opacity:1;transform:perspective({persp}px) rotateY({r(ang)}deg)}}")
    back_stops.append(f"50.01%{{opacity:0;transform:perspective({persp}px) rotateY(90deg)}}")
    back_stops.append(f"100%{{opacity:0;transform:perspective({persp}px) rotateY(90deg)}}")

    front_stops: list[str] = [
        f"0%,50%{{opacity:0;transform:perspective({persp}px) rotateY(-90deg)}}",
        f"50.01%{{opacity:1;transform:perspective({persp}px) rotateY(-90deg)}}",
    ]
    for i in range(11, 21):
        p = i * 0.05
        ang = -180 * (1 - eios(p))
        front_stops.append(f"{r(p * 100)}%{{opacity:1;transform:perspective({persp}px) rotateY({r(ang)}deg)}}")

    back_shade_stops: list[str] = []
    for i in range(11):
        p = i * 0.05
        ang = math.pi * eios(p)
        cb = abs(math.cos(ang)) ** 0.65
        shade = max(0.0, min(1.0, (1 - (0.68 + 0.32 * cb)) / 0.94))
        back_shade_stops.append(f"{r(p * 100)}%{{opacity:{r(shade)}}}")
    back_shade_stops.append(f"50.01%,100%{{opacity:.34}}")

    def front_shade_at(t: float) -> float:
        if t <= 1.95:
            p = min(1.0, max(0.0, (t - 1.20) / 1.50))
            cb = abs(math.cos(math.pi * eios(p))) ** 0.65
            return max(0.0, min(1.0, (1 - (0.68 + 0.16 * cb)) / 0.94))
        if t <= 2.70:
            p = min(1.0, max(0.0, (t - 1.20) / 1.50))
            cb = abs(math.cos(math.pi * eios(p))) ** 0.65
            return max(0.0, min(1.0, (1 - (0.68 + 0.16 * cb)) / 0.94))
        if t < 3.90:
            return 0.16 * (1 - eios((t - 2.70) / 1.20)) / 0.94
        return 0.0

    front_times = [0.0, 1.20, 1.95]
    front_times += [round(1.95 + i * 0.075, 4) for i in range(1, 11)]
    front_times += [round(2.80 + i * 0.10, 4) for i in range(11)]
    front_times.append(3.90)
    front_shade_stops = []
    for t in sorted(set(front_times)):
        front_shade_stops.append(f"{r(t / 3.90 * 100)}%{{opacity:{r(front_shade_at(t))}}}")

    sheen_stops: list[str] = []
    for i in range(11):
        q = i * 0.1
        op = math.sin(math.pi * q) * 0.82
        x = -80 + (600 - (-80)) * eios(q)
        sheen_stops.append(f"{r(q * 100)}%{{opacity:{r(op)};transform:translateX({r(x)}px) skewX(-18deg)}}")

    shadow_stops: list[str] = []
    for i in range(11):
        p = i * 0.1
        cb = abs(math.cos(math.pi * eios(p)))
        shadow_stops.append(f"{r(p * 100)}%{{transform:scaleX({r(0.55 + 0.45 * cb)})}}")

    css = "@media (prefers-reduced-motion: no-preference){"
    css += (
        "#heroFaceBack,#heroFaceFront,.hero-sheen,#heroShadowScale,#heroCardStage,"
        ".hero-rise,.hero-badge,.hero-skill{transform-box:fill-box;transform-origin:center}"
    )
    css += "@keyframes heroFadeIn{0%{opacity:.08}100%{opacity:1}}"
    css += "#heroCardWrap{animation:heroFadeIn 1.05s cubic-bezier(.37,0,.63,1) 0s both}"
    css += "@keyframes heroCardIn{0%{transform:translateY(10px) scale(.94)}100%{transform:translateY(0) scale(1)}}"
    css += "#heroCardStage{animation:heroCardIn 1.05s cubic-bezier(.215,.61,.355,1) 0s both}"
    css += "@keyframes heroBackFlip{" + "".join(back_stops) + "}"
    css += "#heroFaceBack{animation:heroBackFlip 1.5s linear 1.2s both}"
    css += "@keyframes heroFrontFlip{" + "".join(front_stops) + "}"
    css += "#heroFaceFront{animation:heroFrontFlip 1.5s linear 1.2s both}"
    css += "@keyframes heroEdge{0%,44%{opacity:0}49%{opacity:1}51%{opacity:1}56%,100%{opacity:0}}"
    css += "#heroEdge{animation:heroEdge 1.5s linear 1.2s both}"
    css += "@keyframes heroBackShade{" + "".join(back_shade_stops) + "}"
    css += "#heroBackShade{animation:heroBackShade 1.5s linear 1.2s both}"
    css += "@keyframes heroFrontShade{" + "".join(front_shade_stops) + "}"
    css += "#heroFrontShade{animation:heroFrontShade 3.9s linear 0s both}"
    css += "@keyframes heroIndices{0%{opacity:0}100%{opacity:1}}"
    css += "#heroFrontIndices{animation:heroIndices .7s cubic-bezier(.37,0,.63,1) 2.9s both}"
    css += "@keyframes heroSheen{" + "".join(sheen_stops) + "}"
    css += ".hero-sheen{animation:heroSheen .8s linear 2.85s both}"
    css += "@keyframes heroShadowFlip{" + "".join(shadow_stops) + "}"
    css += "#heroShadowScale{animation:heroShadowFlip 1.5s linear 1.2s both}"
    css += "@keyframes heroPrompt{0%{opacity:0}100%{opacity:1}}"
    css += ".hero-prompt{animation:heroPrompt .01s linear 4.4s both}"
    css += "@keyframes heroCharIn{0%{opacity:0}100%{opacity:1}}"
    css += ".hero-char{animation:heroCharIn .02s linear var(--d) both}"
    css += "@keyframes heroCursorShow{0%,96%{opacity:1}100%{opacity:0}}"
    css += ".hero-cursor{animation:heroCursorShow .5s linear 4.4s forwards}"
    css += "@keyframes heroCursorMove{0%{transform:translateX(0)}100%{transform:translateX(var(--mx))}}"
    css += ".hero-cursor-move{animation:heroCursorMove .5s steps(11,end) 4.4s forwards}"
    css += "@keyframes heroRise{0%{opacity:0;transform:translateY(var(--y,9px))}100%{opacity:1;transform:translateY(0)}}"
    css += ".hero-rise{animation:heroRise var(--u,.5s) cubic-bezier(.215,.61,.355,1) var(--d,0s) both}"
    css += "@keyframes heroBadgeIn{0%{opacity:0;transform:translateY(10px) scale(.99)}100%{opacity:1;transform:translateY(0) scale(1)}}"
    css += ".hero-badge{animation:heroBadgeIn .7s cubic-bezier(.215,.61,.355,1) 7.05s both}"
    css += ".hero-skill{animation:heroRise .3s cubic-bezier(.215,.61,.355,1) var(--d) both}"
    css += "}"
    return css


def build_header_svg(mode: str, photo_uri: str, size: str) -> str:
    layout = hero.layout_for(f"{size}-{mode}")
    c = layout["tokens"]
    dark = mode == "dark"
    center = layout["center_text"]
    W, H = layout["W"], layout["H"]
    card = Card(W, H, mode)
    header_defs(card, ".76", ".16")
    hero_surface(card)

    shadow_max = 0.55 if dark else 0.34
    card.add(
        '<g id="heroCardWrap">'
        f'<g transform="translate({layout["card_x"]} {layout["card_y"]})">'
        f'<g id="heroShadowScale"><rect x="-10" y="18" width="{layout["card_w"] + 20}" height="{layout["card_h"] + 36}" '
        f'fill="url(#cardShadowGrad)" opacity="{shadow_max}"/></g></g>'
        f'<g transform="translate({layout["card_x"]} {layout["card_y"]})">'
        f'<g id="heroCardStage"><g transform="scale({r(layout["card_scale"])})">'
        + hero_faces(card, layout, photo_uri)
        + '</g></g></g></g>'
    )

    # > Hello, I'm and cursor
    char_w = layout["hello_size"] * 0.6
    hello_x = layout["nx"] if not center else (W - 12 * char_w) / 2
    hello_base = hero_baseline(layout["hello_y"], layout["hello_size"], 24)
    hello_parts = [
        card.text(hello_x, hello_base, ">", size=layout["hello_size"], weight=700, fill=c["gold"], cls="hero-prompt")
    ]
    full_hello = " Hello, I'm"
    for k, ch in enumerate(full_hello):
        if ch == " ":
            continue
        delay = 4.4 + (k + 1) * 0.5 / len(full_hello)
        hello_parts.append(
            card.text(
                hello_x + (k + 1) * char_w, hello_base, ch,
                size=layout["hello_size"], fill=c["text"], cls="hero-char", style=f"--d:{sec(delay)}",
            )
        )
    hello_parts.append(
        f'<g class="hero-cursor"><rect class="hero-cursor-move" x="{r(hello_x + char_w + 3)}" '
        f'y="{r(hello_base - 15)}" width="9" height="18" rx="1" fill="{c["gold"]}" '
        f'style="--mx:{r(len(full_hello) * char_w)}px"/></g>'
    )
    card.add("".join(hello_parts))

    # KAIF LED matrix
    hero_name_grid(card, layout, layout["grid_x"], layout["grid_y"])

    # Full name and developer tagline
    def line_block(
        y: float, size_px: float, text: str, fill: str, *, weight: int = 400,
        ls: float = 0, delay: float = 0.0, dur: float = 0.5, rise: float = 9,
        line_height: float | None = None, cls: str = "hero-rise",
    ) -> str:
        x = W / 2 if center else layout["nx"]
        anchor = "middle" if center else "start"
        baseline = hero_baseline(y, size_px, line_height)
        txt = card.text(x, baseline, text, size=size_px, weight=weight, fill=fill, anchor=anchor, ls=ls)
        return f'<g class="{cls}" style="--d:{sec(delay)};--u:{sec(dur)};--y:{r(rise)}px">{txt}</g>'

    card.add(line_block(layout["full_y"], layout["full_size"], PROFILE["fullName"], c["muted"],
                        ls=layout["full_ls"], delay=6.10, dur=0.35, rise=9, line_height=21))
    card.add(line_block(layout["kicker_y"], layout["kicker_size"], PROFILE["kicker"], c["goldText"],
                        weight=700, ls=1.0 if not center else 0.7, delay=6.45, dur=0.60, rise=9, line_height=20))

    # National Hackathon Winner badge
    bx, by, bw, bh = layout["badge_x"], layout["badge_y"], layout["badge_w"], layout["badge_h"]
    pad = layout["badge_pad"]
    gap = 12 if not center else 9
    icon = layout["badge_icon"]
    icon_box = icon + 4
    icon_x = bx + pad + icon_box / 2
    icon_y = by + bh / 2
    scale_icon = icon / 24
    tro = hero.TROPHY_PATH.replace("currentColor", c["gold"])
    main_text = "National Hackathon Winner"
    sub_text = "Best Solution · InnovateYou Techathon"
    badge_parts = [
        '<g class="hero-badge">',
        f'<rect x="{r(bx + 0.9)}" y="{r(by + 0.9)}" width="{r(bw - 1.8)}" height="{r(bh - 1.8)}" '
        f'rx="{layout["badge_rx"]}" fill="{c["card"]}" stroke="{c["goldBorder"]}" stroke-width="1.8"/>',
        f'<g transform="translate({r(icon_x - 12 * scale_icon)} {r(icon_y - 12 * scale_icon)}) scale({r(scale_icon)})">{tro}</g>',
        card.text(
            bx + pad + icon_box + gap, by + bh / 2 + 0.36 * layout["badge_main"],
            main_text, size=layout["badge_main"], weight=700, fill=c["goldText"],
            ls=0.7 if not center else 0.35,
        ),
        card.text(
            bx + bw - pad, by + bh / 2 + 0.36 * layout["badge_sub"],
            sub_text, size=layout["badge_sub"], fill=c["muted"], anchor="end",
        ),
        "</g>",
    ]
    card.add("".join(badge_parts))

    # Four skill cards: same positions and staggered 7.75/8.05/8.35/8.65 timeline.
    cols = layout["cols"]
    cw = layout["card_w_skill"]
    ch = layout["skill_h"]
    sgap = layout["grid_gap"]
    spad = layout["skill_pad"]
    marker = layout["skill_marker"]
    starts = [7.75, 8.05, 8.35, 8.65]
    for i, (num, title, sub, kind) in enumerate(hero.SKILLS):
        col = i % cols
        row = i // cols
        if center:
            left = (W - (cols * cw + (cols - 1) * sgap)) / 2 + col * (cw + sgap)
            top = layout["grid_top"] + row * (ch + sgap)
        else:
            left = layout["nx"] + col * (cw + sgap)
            top = layout["grid_top"] + row * (ch + sgap)
        ib_inset = 0.7
        ib_x = left + cw - spad + 2 - layout["skill_icon"]
        ib_y = top + layout["skill_icon_y"]
        ib_size = layout["skill_icon"]
        icx = ib_x + ib_size / 2
        icy = ib_y + ib_size / 2
        ic_px = round(ib_size * 0.62)
        ic_scale = ic_px / 24
        icon_svg = hero.SKILL_ICONS[kind]
        skill_parts = [
            f'<g class="hero-skill" style="--d:{sec(starts[i])};--y:12px">',
            f'<rect x="{r(left + 0.8)}" y="{r(top + 0.8)}" width="{r(cw - 1.6)}" height="{r(ch - 1.6)}" '
            f'rx="16" fill="{c["card"]}" stroke="{c["borderSoft"]}" stroke-width="1.6"/>',
            f'<rect x="{r(left + spad)}" y="{r(top + spad + 2)}" width="{marker}" height="{marker}" rx="2" fill="{c["gold"]}"/>',
            card.text(
                left + spad + marker + 8, top + spad - 1 + 1.02 * layout["skill_index"], num,
                size=layout["skill_index"], weight=700, fill=c["goldText"], ls=1.1,
            ),
            f'<rect x="{r(ib_x + ib_inset)}" y="{r(ib_y + ib_inset)}" width="{r(ib_size - 2 * ib_inset)}" '
            f'height="{r(ib_size - 2 * ib_inset)}" rx="9" fill="none" stroke="{c["goldBorder"]}" stroke-width="1.4"/>',
            f'<g transform="translate({r(icx - 12 * ic_scale)} {r(icy - 12 * ic_scale)}) scale({r(ic_scale)})" '
            f'fill="none" stroke="{c["gold"]}" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round">{icon_svg}</g>',
            card.text(left + spad, top + layout["skill_title_y"] + 1.02 * layout["skill_title"], title,
                      size=layout["skill_title"], weight=700, fill=c["text"]),
            card.text(left + spad, top + layout["skill_sub_y"] + 1.02 * layout["skill_sub"], sub,
                      size=layout["skill_sub"], fill=c["muted"]),
            f'<rect x="{r(left + spad)}" y="{r(top + ch - 14)}" width="{26 if not center else 22}" height="2" '
            f'rx="1" fill="url(#skillUnderline)" opacity=".75"/>',
            "</g>",
        ]
        card.add("".join(skill_parts))

    base_css = (
        ".hero-back{opacity:0}.hero-front{opacity:1}"
        ".hero-shade,.hero-edge,.hero-sheen,.hero-cursor{opacity:0}"
    )
    card.css.append(base_css)
    card.css.append(hero_flip_css(card, layout))
    label = (
        "Mohd Kaif Shaikh - Ace of Spades portrait card intro and KAIF LED name animation"
        if not center else
        "Mohd Kaif Shaikh - mobile Ace of Spades portrait card intro and KAIF LED name animation"
    )
    return card.finish(label)


def header_card(mode: str, photo_uri: str) -> str:
    return build_header_svg(mode, photo_uri, "desktop")


def header_mobile_card(mode: str, photo_uri: str) -> str:
    return build_header_svg(mode, photo_uri, "mobile")


# ------------------------------------------------------------------ header surface

def header_defs(card: Card, radial_cx: str, radial_cy: str) -> None:
    c = card.c
    dark = card.mode == "dark"
    if dark:
        card.defs.append(
            '<linearGradient id="heroBg" x1="0" y1="0" x2="1" y2="1">'
            '<stop offset="0" stop-color="#2E1856"/>'
            '<stop offset=".52" stop-color="#211044"/>'
            '<stop offset="1" stop-color="#1B0C3C"/></linearGradient>'
        )
    else:
        card.defs.append(
            '<linearGradient id="heroBg" x1="0" y1="0" x2="1" y2="1">'
            '<stop offset="0" stop-color="#FCF8FF"/>'
            '<stop offset=".52" stop-color="#F4EBFD"/>'
            '<stop offset="1" stop-color="#EADDFA"/></linearGradient>'
        )
    # Match the stage CSS radial-gradient(circle at ..., farthest-corner) glows.
    w, h = float(card.w), float(card.h)
    pcx, pcy = float(radial_cx) * w, float(radial_cy) * h
    pr = max(math.hypot(pcx - x, pcy - y) for x in (0.0, w) for y in (0.0, h)) * 0.72
    gcx, gcy = 0.12 * w, 0.92 * h
    gr = max(math.hypot(gcx - x, gcy - y) for x in (0.0, w) for y in (0.0, h)) * 0.62
    accent = c["accentStrong"] if dark else c["accent"]
    p1 = ".42" if dark else ".24"
    p2 = ".12" if dark else ".08"
    card.defs.append(
        f'<radialGradient id="heroGlow" gradientUnits="userSpaceOnUse" cx="{r(pcx)}" cy="{r(pcy)}" r="{r(pr)}">'
        f'<stop offset="0" stop-color="{accent}" stop-opacity="{p1}"/>'
        f'<stop offset=".583" stop-color="{accent}" stop-opacity="{p2}"/>'
        f'<stop offset="1" stop-color="{accent}" stop-opacity="0"/></radialGradient>'
    )
    card.defs.append(
        f'<radialGradient id="goldGlow" gradientUnits="userSpaceOnUse" cx="{r(gcx)}" cy="{r(gcy)}" r="{r(gr)}">'
        f'<stop offset="0" stop-color="{c["gold"]}" stop-opacity="{".14" if dark else ".16"}"/>'
        f'<stop offset="1" stop-color="{c["gold"]}" stop-opacity="0"/></radialGradient>'
    )


def hero_surface(card: Card) -> None:
    """Gradient surface plus subtle gold corner brackets."""
    c = card.c
    card.frame_fill = "url(#heroBg)"
    card.frame_stroke = c["goldBorder"] if card.mode == "light" else c["border"]
    rad = card.radius - 1
    card.add(
        f'<rect x="2" y="2" width="{card.w - 4}" height="{card.h - 4}" rx="{rad}" fill="url(#heroGlow)"/>'
        f'<rect x="2" y="2" width="{card.w - 4}" height="{card.h - 4}" rx="{rad}" fill="url(#goldGlow)"/>'
    )
    g = c["gold"]
    card.add(
        f'<path d="M34 {card.h - 2}V34H{22 + 12}" fill="none" stroke="none"/>'
        f'<path d="M24 62V38Q24 24 38 24H62" fill="none" stroke="{g}" stroke-width="2.4" stroke-linecap="round" opacity=".85"/>'
        f'<path d="M{card.w - 24} {card.h - 62}V{card.h - 38}Q{card.w - 24} {card.h - 24} {card.w - 38} {card.h - 24}H{card.w - 62}" '
        f'fill="none" stroke="{g}" stroke-width="2.4" stroke-linecap="round" opacity=".85"/>'
    )


# Legacy pre-intro header generators are kept for reference only; the README
# hero uses build_header_svg() through header_card()/header_mobile_card().
def _legacy_header_card(mode: str, photo_uri: str) -> str:
    c = THEME[mode]
    T = 12
    card = Card(1280, 760, mode)
    card.css.append(motion(T))
    header_defs(card, ".76", ".16")
    hero_surface(card)
    card.add(portrait_frame(card, 48, 44, 448, 672, photo_uri))

    nx = 536
    card.add(card.text(nx, 98, "// whoami", size=16, fill=c["muted"], ls=0.5, cls="rise", style="animation-delay:.1s"))
    card.add(card.text(1232, 98, "~/profile/README.md", size=12, fill=c["muted"], anchor="end", cls="rise", style="animation-delay:.15s"))
    name_grid(card, nx, 126, 14, 3, T)
    card.add(card.text(nx, 282, PROFILE["fullName"], size=16, fill=c["muted"], ls=3.2, cls="rise", style="animation-delay:1.05s"))
    card.add(card.text(nx, 334, PROFILE["kicker"], size=14.5, weight=700, fill=c["goldText"], ls=2.0, cls="rise", style="animation-delay:1.2s"))

    for i, line in enumerate(wrap_text(PROFILE["role"], 38, 2)):
        card.add(card.text(nx, 392 + i * 40, line, size=30, weight=700, fill=c["text"], cls="rise", style=f"animation-delay:{r(1.35 + i * 0.12)}s"))

    # Gold award pill
    pill_text = PROFILE["awardBadge"]
    pill_w = r(len(pill_text) * 8.5 + 78)
    card.add(
        f'<g class="rise" style="animation-delay:1.75s">'
        f'<rect x="{nx}" y="472" width="{pill_w}" height="42" rx="21" fill="{c["card"]}" stroke="{c["goldBorder"]}" stroke-width="1.8"/>'
        f'{trophy_glyph(nx + 28, 493, 22, c["gold"], c["gold"])}'
        f'{card.text(nx + 50, 498, pill_text, size=13, weight=700, fill=c["goldText"], ls=1.0)}'
        f'</g>'
    )

    # Divider with gold fade
    card.defs.append(
        f'<linearGradient id="heroLine" x1="0" y1="0" x2="1" y2="0">'
        f'<stop offset="0" stop-color="{c["gold"]}" stop-opacity=".9"/>'
        f'<stop offset=".7" stop-color="{c["border"]}" stop-opacity=".6"/>'
        f'<stop offset="1" stop-color="{c["border"]}" stop-opacity="0"/></linearGradient>'
    )
    card.add(f'<rect x="{nx}" y="546" width="696" height="2" rx="1" fill="url(#heroLine)"/>')

    card.add(f'<rect x="{nx}" y="576" width="12" height="12" rx="3" fill="{c["gold"]}" class="pop" style="animation-delay:1.9s"/>')
    card.add(card.text(nx + 22, 588, PROFILE["location"], size=16, fill=c["textSecondary"], ls=2.4, cls="rise", style="animation-delay:1.95s"))
    card.add(card.text(nx + 252, 588, "·", size=16, fill=c["muted"], cls="rise", style="animation-delay:1.95s"))
    card.add(card.text(nx + 274, 588, PROFILE["handle"], size=16, fill=c["textSecondary"], cls="rise", style="animation-delay:1.95s"))
    for i, line in enumerate(wrap_text(PROFILE["tagline"], 47, 2)):
        card.add(card.text(nx, 656 + i * 26, line, size=15.5, fill=c["textSecondary"], cls="rise", style=f"animation-delay:{r(2.1 + i * 0.1)}s"))

    return card.finish("Mohd Kaif Shaikh - royal purple LED dot-matrix portrait, developer introduction and Best Solution award")


def _legacy_header_mobile_card(mode: str, photo_uri: str) -> str:
    c = THEME[mode]
    T = 12
    card = Card(640, 1040, mode)
    card.css.append(motion(T))
    header_defs(card, ".5", ".14")
    hero_surface(card)
    card.add(portrait_frame(card, 140, 36, 360, 540, photo_uri))

    card.add(card.text(320, 622, "// whoami", size=14, fill=c["muted"], ls=0.5, anchor="middle", cls="rise", style="animation-delay:.1s"))
    name_grid(card, 140.3, 642, 11, 2.4, T)
    card.add(card.text(320, 766, PROFILE["fullName"], size=13, fill=c["muted"], ls=2.4, anchor="middle", cls="rise", style="animation-delay:1.05s"))
    card.add(card.text(320, 802, PROFILE["kicker"], size=12, weight=700, fill=c["goldText"], ls=1.1, anchor="middle", cls="rise", style="animation-delay:1.2s"))
    for i, line in enumerate(wrap_text(PROFILE["role"], 34, 2)):
        card.add(card.text(320, 840 + i * 32, line, size=21, weight=700, fill=c["text"], anchor="middle", cls="rise", style=f"animation-delay:{r(1.35 + i * 0.12)}s"))

    pill_text = PROFILE["awardBadge"]
    pill_w = r(len(pill_text) * 7.8 + 70)
    px = r((640 - pill_w) / 2)
    card.add(
        f'<g class="rise" style="animation-delay:1.75s">'
        f'<rect x="{px}" y="896" width="{pill_w}" height="38" rx="19" fill="{c["card"]}" stroke="{c["goldBorder"]}" stroke-width="1.6"/>'
        f'{trophy_glyph(px + 25, 915, 20, c["gold"], c["gold"])}'
        f'{card.text(px + 45, 920, pill_text, size=11.5, weight=700, fill=c["goldText"], ls=0.8)}'
        f'</g>'
    )
    card.add(f'<rect x="206" y="958" width="12" height="12" rx="3" fill="{c["gold"]}" class="pop" style="animation-delay:1.9s"/>')
    card.add(card.text(228, 970, PROFILE["location"], size=14, fill=c["textSecondary"], ls=2.2, cls="rise", style="animation-delay:1.95s"))
    card.add(card.text(424, 970, PROFILE["handle"], size=14, fill=c["textSecondary"], cls="rise", style="animation-delay:1.95s"))
    card.add(card.text(320, 1006, PROFILE["tagline"], size=12, fill=c["muted"], anchor="middle", cls="rise", style="animation-delay:2.1s"))

    return card.finish("Mohd Kaif Shaikh - mobile royal purple LED portrait and introduction")


# ------------------------------------------------------------------ about

def about_card(mode: str) -> str:
    c = THEME[mode]
    T = 12
    card = Card(1280, 380, mode)
    card.css.append(motion(T))
    card.add(card.text(44, 48, "// about", size=15, fill=c["muted"], ls=0.5))
    card.add(card.text(1236, 48, "about.md", size=12, fill=c["muted"], anchor="end"))

    for i, line in enumerate(wrap_text(PROFILE["tagline"], 88, 2)):
        card.add(card.text(44, 100 + i * 30, line, size=21, weight=700, fill=c["text"], cls="rise", style=f"animation-delay:{r(0.15 + i * 0.1)}s"))
    card.add(card.text(44, 142, PROFILE["aboutSub"], size=14.5, fill=c["muted"], cls="rise", style="animation-delay:.35s"))

    pad = 44
    gap = 16
    top = 170
    tile_w = (1280 - 2 * pad - 3 * gap) / 4
    tile_h = 182
    for i, item in enumerate(PROFILE["focus"][:4]):
        x = pad + i * (tile_w + gap)
        y = top
        delay = r(0.4 + i * 0.12)
        lines = wrap_text(item["text"], 32, 3)
        parts = [
            f'<g class="rise" style="animation-delay:{delay}s">',
            f'<rect x="{r(x)}" y="{y}" width="{r(tile_w)}" height="{tile_h}" rx="16" fill="{c["card"]}" stroke="{c["borderSoft"]}" stroke-width="1.6"/>',
            f'<rect x="{r(x + 18)}" y="{y + 18}" width="10" height="10" rx="2.5" fill="{c["gold"]}"/>',
            card.text(x + 36, y + 28, f"0{i + 1}", size=13, weight=700, fill=c["goldText"], ls=1.2),
            f'<rect x="{r(x + 18)}" y="{y + 44}" width="{r(tile_w - 36)}" height="1.5" fill="{c["borderSoft"]}"/>',
            card.text(x + 18, y + 78, item["title"], size=16.5, weight=700, fill=c["text"]),
        ]
        for j, line in enumerate(lines):
            parts.append(card.text(x + 18, y + 108 + j * 19, line, size=12.5, fill=c["textSecondary"]))
        parts.append("</g>")
        card.add("".join(parts))

    return card.finish("About Mohd Kaif: developer tooling, code intelligence, compilers and emulators, learning software")


# ------------------------------------------------------------------ stack

def stack_card(mode: str) -> str:
    c = THEME[mode]
    T = 12
    card = Card(1280, 380, mode)
    card.css.append(motion(T))
    card.add(card.text(44, 50, "// stack", size=15, fill=c["muted"], ls=0.5))
    card.add(card.text(1236, 50, "languages · build & test", size=12, fill=c["muted"], anchor="end"))

    items = PROFILE["stack"][:12]
    cols = 6
    gap = 16
    pad = 40
    tile_w = (1280 - 2 * pad - (cols - 1) * gap) / cols
    tile_h = 132
    top = 78
    for i, item in enumerate(items):
        col = i % cols
        row = i // cols
        x = pad + col * (tile_w + gap)
        y = top + row * (tile_h + gap)
        card.add(
            f'<g class="flip" style="animation-delay:{r(0.25 + i * 0.07)}s">'
            f'<rect x="{r(x)}" y="{r(y)}" width="{r(tile_w)}" height="{tile_h}" rx="16" fill="{c["card"]}" stroke="{c["borderSoft"]}" stroke-width="1.6"/>'
            f'<rect x="{r(x + 16)}" y="{r(y + 14)}" width="8" height="8" rx="2" fill="{c["gold"]}" opacity=".9"/>'
            f'{logo(item["icon"], x + tile_w / 2, y + 52, 42, c["text"], c["goldText"])}'
            f'{card.text(x + tile_w / 2, y + 100, item["name"], size=12.5 if len(item["name"]) > 12 else 14, weight=700, fill=c["text"], anchor="middle")}'
            f'{card.text(x + tile_w / 2, y + 118, item["caption"], size=10, fill=c["muted"], anchor="middle")}'
            f'</g>'
        )
    return card.finish("Tools: " + ", ".join(item["name"] for item in items))


# ------------------------------------------------------------------ stats

def stats_card(mode: str) -> str:
    c = THEME[mode]
    T = 12
    card = Card(630, 390, mode)
    card.css.append(motion(T))
    card.add(card.text(34, 44, "// stats", size=15, fill=c["muted"], ls=0.5))
    start, end = DATA["scope"]["dateRange"]
    card.add(card.text(596, 44, f"{start}..{end}", size=10.5, fill=c["muted"], anchor="end"))

    s = DATA["stats"]
    items = [
        (["Total", "Contributions"], s["totalContributions"]),
        (["Pull", "Requests"], s["prs"]),
        (["Issues"], s["issues"]),
        (["Stars"], s["stars"]),
        (["Public", "Repositories"], s["repos"]),
    ]
    max_val = max(1, *(v for _, v in items))
    max_blocks = 7
    block = 22
    b_gap = 3
    b_step = block + b_gap
    base_y = 300

    pad = 24
    inner_w = 630 - 2 * pad
    col_gap = 20
    col_w = (inner_w - 4 * col_gap) / 5
    col_step = col_w + col_gap
    x0 = pad
    label_start_y = base_y + 36
    label_line_h = 18

    for i, (label_lines, value) in enumerate(items):
        cx = r(x0 + i * col_step + col_w / 2)
        blocks = max(1, round(1 + (max_blocks - 1) * (math.log1p(value) / math.log1p(max_val)))) if value > 0 else 0
        parts: list[str] = []
        for b in range(blocks):
            y = base_y - (b + 1) * b_step + b_gap
            if b == blocks - 1:
                fill = c["gold"]
            else:
                fill = c["accent"] if b % 2 == 0 else c["accentStrong"]
            delay = r(0.3 + i * 0.2 + b * 0.09)
            parts.append(
                f'<rect class="drop" x="{r(cx - block / 2)}" y="{r(y)}" width="{block}" height="{block}" '
                f'rx="5" fill="{fill}" style="animation-delay:{delay}s"/>'
            )
        top_bar_y = base_y - blocks * b_step + b_gap if blocks > 0 else base_y
        num_y = top_bar_y - 26
        parts.append(card.text(cx, num_y, str(value), size=26, weight=700, fill=c["text"], anchor="middle", cls="rise", style=f"animation-delay:{r(0.3 + i * 0.2 + blocks * 0.09)}s"))
        for line_idx, line in enumerate(label_lines):
            parts.append(card.text(cx, label_start_y + line_idx * label_line_h, line, size=12, fill=c["muted"], anchor="middle", cls="rise", style=f"animation-delay:{r(0.45 + i * 0.2 + line_idx * 0.1)}s"))
        card.add("".join(parts))

    return card.finish(
        f"GitHub stats: {s['totalContributions']} total contributions, {s['prs']} pull requests, "
        f"{s['issues']} issues, {s['stars']} stars and {s['repos']} public repositories"
    )


# ------------------------------------------------------------------ languages

def prepare_languages() -> list[dict]:
    items = [lang for lang in DATA["languages"] if lang["size"] > 0]
    top = items[:5]
    rest = sum(lang["size"] for lang in items[5:])
    merged = [{"name": lang["name"], "size": lang["size"]} for lang in top]
    if rest > 0:
        merged.append({"name": "Other", "size": rest})
    total = sum(lang["size"] for lang in merged) or 1
    raw = [lang["size"] / total * 100 for lang in merged]
    cells = [math.floor(v) for v in raw]
    remain = 100 - sum(cells)
    order = sorted(range(len(raw)), key=lambda i: raw[i] - math.floor(raw[i]), reverse=True)
    for k in range(min(remain, len(order))):
        cells[order[k]] += 1
    return [
        {"name": lang["name"], "pct": raw[i], "cells": cells[i], "pctText": f"{round(raw[i], 1):.1f}"}
        for i, lang in enumerate(merged)
    ]


def languages_card(mode: str) -> str:
    c = THEME[mode]
    T = 12
    card = Card(630, 390, mode)
    card.css.append(motion(T))
    card.add(card.text(34, 44, "// languages", size=15, fill=c["muted"], ls=0.5))
    card.add(card.text(596, 44, "by code size", size=11, fill=c["muted"], anchor="end"))

    langs = prepare_languages()
    palette = (
        ["#E8BD62", "#A987ED", "#7446C8", "#D9C8FA", "#B5A2CE", "#76559D"]
        if mode == "dark"
        else ["#B07C1F", "#6E3FC2", "#5B2FA8", "#A987ED", "#6B578B", "#CDB9E6"]
    )
    gx, gy, g_step, g_cell = 36, 88, 25, 22
    cell_colors: list[str] = []
    for i, lang in enumerate(langs):
        cell_colors.extend([palette[min(i, len(palette) - 1)]] * lang["cells"])
    while len(cell_colors) < 100:
        cell_colors.append(c["levels"][0])
    for idx in range(100):
        col = idx % 10
        row = idx // 10
        delay = r(0.3 + (col * 1.5 + row) * 0.07)
        card.add(
            f'<rect class="pop" x="{gx + col * g_step}" y="{gy + row * g_step}" width="{g_cell}" height="{g_cell}" '
            f'rx="4" fill="{cell_colors[idx]}" style="animation-delay:{delay}s"/>'
        )

    lx = 318
    ly = 106
    for i, lang in enumerate(langs[:6]):
        y = ly + i * 43
        name = lang["name"][:12] + "." if len(lang["name"]) > 13 else lang["name"]
        card.add(
            f'<g class="rise" style="animation-delay:{r(1.5 + i * 0.12)}s">'
            f'<rect x="{lx}" y="{y - 14}" width="16" height="16" rx="4" fill="{palette[min(i, len(palette) - 1)]}"/>'
            f'{card.text(lx + 26, y, name, size=15, weight=700, fill=c["text"])}'
            f'{card.text(596, y, lang["pctText"] + "%", size=15, fill=c["muted"], anchor="end")}'
            f'</g>'
        )
    card.add(card.text(gx, 364, "each square = 1% of code", size=11, fill=c["muted"]))
    return card.finish("Most used languages by code size: " + ", ".join(f"{l['name']} {l['pctText']}%" for l in langs))


# ------------------------------------------------------------------ contribution graph

def compute_streaks(days: list[dict]) -> dict:
    ordered = sorted(days, key=lambda d: d["date"])
    longest = {"length": 0, "start": None, "end": None}
    run = {"length": 0, "start": None, "end": None}
    for day in ordered:
        if day["count"] > 0:
            if run["length"] == 0:
                run = {"length": 0, "start": day["date"], "end": day["date"]}
            run["length"] += 1
            run["end"] = day["date"]
            if run["length"] > longest["length"]:
                longest = dict(run)
        else:
            run = {"length": 0, "start": None, "end": None}

    current = {"length": 0, "start": None, "end": None}
    i = len(ordered) - 1
    if i >= 0 and ordered[i]["count"] == 0:
        i -= 1
    while i >= 0 and ordered[i]["count"] > 0:
        current["length"] += 1
        if current["end"] is None:
            current["end"] = ordered[i]["date"]
        current["start"] = ordered[i]["date"]
        i -= 1
    return {"total": sum(d["count"] for d in ordered), "longest": longest, "current": current}


def day_level_fn(days: list[dict]):
    nonzero = sorted(d["count"] for d in days if d["count"] > 0)
    if not nonzero:
        return lambda count: 0

    def q(p: float) -> int:
        return nonzero[min(len(nonzero) - 1, int(len(nonzero) * p))]

    t = [q(0.25), q(0.5), q(0.75)]

    def level(count: int) -> int:
        if count <= 0:
            return 0
        if count <= t[0]:
            return 1
        if count <= t[1]:
            return 2
        if count <= t[2]:
            return 3
        return 4

    return level


def streak_card(mode: str) -> str:
    c = THEME[mode]
    T = 14
    L = c["levels"]
    card = Card(1280, 380, mode)
    card.css.append(motion(T))
    card.add(card.text(44, 46, "// contribution graph", size=15, fill=c["muted"], ls=0.5))
    start, end = DATA["scope"]["dateRange"]
    card.add(card.text(1236, 46, f"{start}..{end}", size=11, fill=c["muted"], anchor="end"))

    days = DATA["contributions"]["days"]
    streaks = compute_streaks(days)
    level_of = day_level_fn(days)

    weeks: list[list[dict | None]] = []
    max_week = 0
    for day in days:
        wk = day.get("week", 0)
        max_week = max(max_week, wk)
        while len(weeks) <= wk:
            weeks.append([None] * 7)
        weeks[wk][day.get("weekday", 0)] = day

    gx, gy, step, cell = 96, 100, 14, 11.6
    wd_labels = ["", "Mon", "", "Wed", "", "Fri", ""]
    for row, label in enumerate(wd_labels):
        if label:
            card.add(card.text(gx - 10, gy + row * step + cell - 1, label, size=11, fill=c["muted"], anchor="end"))

    last_month = -1
    for wk in range(max_week + 1):
        col = weeks[wk] if wk < len(weeks) else [None] * 7
        first = next((d for d in col if d), None)
        if first:
            month = int(first["date"][5:7]) - 1
            if month != last_month:
                last_month = month
                card.add(card.text(gx + wk * step, gy - 12, MONTHS[month], size=11, fill=c["muted"]))
        for row in range(7):
            day = col[row] if row < len(col) else None
            x = gx + wk * step
            y = gy + row * step
            if not day:
                card.add(f'<rect x="{x}" y="{y}" width="{cell}" height="{cell}" rx="2.4" fill="{L[0]}" opacity="0"/>')
                continue
            lvl = level_of(day["count"])
            delay = r(0.15 + (wk * 0.7 + row) * 0.026)
            card.add(f'<rect class="pop" x="{x}" y="{y}" width="{cell}" height="{cell}" rx="2.4" fill="{L[lvl]}" style="animation-delay:{delay}s"/>')

    legend_y = 252
    lx = gx
    card.add(card.text(lx, legend_y, "less", size=11, fill=c["muted"]))
    lx += 34
    for i in range(5):
        card.add(f'<rect x="{lx + i * 16}" y="{legend_y - 11}" width="11.6" height="11.6" rx="2.4" fill="{L[i]}"/>')
    card.add(card.text(lx + 5 * 16 + 4, legend_y, "more", size=11, fill=c["muted"]))

    px = 880
    panels = [
        ("TOTAL CONTRIBUTIONS (ALL TYPES)", str(DATA["contributions"]["total"]), f"{start} to {end}"),
        ("CURRENT STREAK", f"{streaks['current']['length']} {'day' if streaks['current']['length'] == 1 else 'days'}", f"{streaks['current']['start']} to {streaks['current']['end']}" if streaks["current"]["length"] else "no active streak"),
        ("LONGEST STREAK", f"{streaks['longest']['length']} {'day' if streaks['longest']['length'] == 1 else 'days'}", f"{streaks['longest']['start']} to {streaks['longest']['end']}" if streaks["longest"]["length"] else "no streak yet"),
    ]
    for i, (label, value, sub) in enumerate(panels):
        y = 100 + i * 86
        card.add(
            f'<g class="rise" style="animation-delay:{r(0.5 + i * 0.25)}s">'
            f'<rect x="{px}" y="{y - 11}" width="9" height="9" rx="2" fill="{c["gold"]}"/>'
            f'{card.text(px + 18, y, label, size=12, fill=c["muted"], ls=1.5)}'
            f'{card.text(px, y + 40, value, size=34, weight=700, fill=c["text"] if i else c["goldText"])}'
            f'{card.text(px, y + 62, sub, size=13, fill=c["muted"])}'
            f'</g>'
        )

    return card.finish(
        f"Contribution graph: {streaks['total']} total contributions from {start} to {end}, "
        f"current streak {streaks['current']['length']} days, longest streak {streaks['longest']['length']} days"
    )


# ------------------------------------------------------------------ projects

def projects_heading_card(mode: str) -> str:
    c = THEME[mode]
    T = 12
    card = Card(1280, 86, mode, radius=22)
    card.css.append(motion(T))
    heading = "// featured projects"
    card.track(heading)
    card.add(card.text(44, 54, f'<tspan fill="{c["goldText"]}">//</tspan><tspan fill="{c["text"]}"> featured projects</tspan>', size=23, weight=700, raw=True))
    card.add(card.text(44 + len(heading) * 13.8 + 20, 54, "04 repos", size=12, fill=c["muted"]))
    rnd = rng_from("projects-heading-kaif")
    for i in range(20):
        roll = rnd()
        fill = c["gold"] if roll < 0.16 else c["levels"][1 + int(roll * 3) % 3]
        card.add(
            f'<rect class="pop" x="{r(986 + i * 12.5)}" y="34" width="9.5" height="9.5" rx="2.4" '
            f'fill="{fill}" style="animation-delay:{r(0.15 + i * 0.04)}s"/>'
        )
    return card.finish("Featured projects")


def project_glyph(kind: str, cx: float, cy: float, size: float, fill: str, stroke: str, card: Card) -> str:
    s = size / 24.0
    if kind == "graph":
        return (
            f'<g transform="translate({r(cx - 12 * s)} {r(cy - 12 * s)}) scale({r(s)})">'
            f'<path d="M5 18L12 5L19 17M5 18L12 14L19 17M12 5V14" fill="none" stroke="{stroke}" stroke-width="1.6" stroke-linejoin="round"/>'
            f'<circle cx="12" cy="5" r="2.6" fill="{fill}"/>'
            f'<circle cx="5" cy="18" r="2.4" fill="{stroke}"/>'
            f'<circle cx="19" cy="17" r="2.4" fill="{stroke}"/>'
            f'<circle cx="12" cy="14" r="2.2" fill="{fill}"/>'
            f'</g>'
        )
    if kind == "cpu":
        pins = "".join(
            f'<rect x="{x}" y="3" width="1.8" height="4.4" rx=".6" fill="{stroke}"/>'
            for x in (6.5, 10, 13.5, 17)
        )
        pins += "".join(
            f'<rect x="{x}" y="16.6" width="1.8" height="4.4" rx=".6" fill="{stroke}"/>'
            for x in (6.5, 10, 13.5, 17)
        )
        pins += "".join(
            f'<rect x="3" y="{y}" width="4.4" height="1.8" rx=".6" fill="{stroke}"/>'
            for y in (6.5, 10, 13.5)
        )
        pins += "".join(
            f'<rect x="16.6" y="{y}" width="4.4" height="1.8" rx=".6" fill="{stroke}"/>'
            for y in (6.5, 10, 13.5)
        )
        return (
            f'<g transform="translate({r(cx - 12 * s)} {r(cy - 12 * s)}) scale({r(s)})">'
            f'{pins}<rect x="6.4" y="6.4" width="11.2" height="11.2" rx="2.4" fill="none" stroke="{stroke}" stroke-width="1.7"/>'
            f'<rect x="9.6" y="9.6" width="4.8" height="4.8" rx="1" fill="{fill}"/>'
            f'</g>'
        )
    if kind == "terminal":
        return (
            f'<g transform="translate({r(cx - 12 * s)} {r(cy - 12 * s)}) scale({r(s)})">'
            f'<rect x="3.4" y="5" width="17.2" height="14" rx="2.6" fill="none" stroke="{stroke}" stroke-width="1.7"/>'
            f'<path d="M7.2 10.2L10.2 12.6L7.2 15" fill="none" stroke="{fill}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>'
            f'<path d="M12.2 15H16.8" fill="none" stroke="{fill}" stroke-width="1.8" stroke-linecap="round"/>'
            f'</g>'
        )
    # check
    return (
        f'<g transform="translate({r(cx - 12 * s)} {r(cy - 12 * s)}) scale({r(s)})">'
        f'<rect x="5" y="4.4" width="14" height="16" rx="2.6" fill="none" stroke="{stroke}" stroke-width="1.7"/>'
        f'<rect x="8.6" y="2.8" width="6.8" height="3.4" rx="1.2" fill="{fill}"/>'
        f'<path d="M8.2 12.6L10.8 15.2L15.8 9.8" fill="none" stroke="{fill}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/>'
        f'</g>'
    )


def project_card(mode: str, project: dict, index: int) -> str:
    c = THEME[mode]
    T = 12
    card = Card(630, 218, mode)
    card.css.append(motion(T))
    name = project["name"]

    card.add(
        f'<g class="rise" style="animation-delay:.15s">'
        f'<rect x="32" y="22" width="42" height="42" rx="11" fill="{c["card"]}" stroke="{c["goldBorder"]}" stroke-width="1.6"/>'
        f'{project_glyph(project["glyph"], 53, 43, 28, c["gold"], c["gold"], card)}'
        f'{card.text(88, 50, name, size=22, weight=700, fill=c["text"])}'
        f'{card.text(596, 50, f"{index + 1:02d}", size=14, fill=c["muted"], anchor="end")}'
        f'</g>'
    )
    card.add(f'<rect x="34" y="78" width="562" height="2" rx="1" fill="{c["borderSoft"]}"/>')

    for i, line in enumerate(wrap_text(project["description"], 64, 3)):
        card.add(card.text(34, 108 + i * 23, line, size=14.5, fill=c["textSecondary"], cls="rise", style=f"animation-delay:{r(0.3 + i * 0.12)}s"))

    tags = project["tags"][:3]
    tx = 34 + 20 + len(project["language"]) * 8.5 + 18
    tag_parts: list[str] = []
    for tag in tags:
        w = round(len(tag) * 7.2 + 22)
        if tx + w > 596:
            break
        tag_parts.append(
            f'<rect x="{r(tx)}" y="177" width="{w}" height="26" rx="6" fill="{c["card"]}" stroke="{c["borderSoft"]}" stroke-width="1.4"/>'
            f'{card.text(tx + w / 2, 194, tag, size=12, weight=700, fill=c["textSecondary"], anchor="middle")}'
        )
        tx += w + 8
    card.add(
        f'<g class="rise" style="animation-delay:.85s">'
        f'<circle cx="40" cy="190" r="6" fill="{c["gold"]}"/>'
        f'{card.text(54, 195, project["language"], size=14, weight=700, fill=c["text"])}'
        f'{"".join(tag_parts)}'
        f'</g>'
    )
    return card.finish(f"{name}: {project['description']}")


# ------------------------------------------------------------------ award

def award_card(mode: str, award_uri: str) -> str:
    c = THEME[mode]
    T = 12
    card = Card(1280, 360, mode)
    card.css.append(motion(T))
    card.frame_stroke = c["goldBorder"]
    card.defs.append(
        '<linearGradient id="awardSheen" x1="0" y1="0" x2="1" y2="1">'
        f'<stop offset="0" stop-color="{c["gold"]}" stop-opacity=".14"/>'
        f'<stop offset=".5" stop-color="{c["gold"]}" stop-opacity="0"/>'
        f'<stop offset="1" stop-color="{c["accent"]}" stop-opacity=".10"/></linearGradient>'
    )
    card.add(f'<rect x="2" y="2" width="{card.w - 4}" height="{card.h - 4}" rx="{card.radius - 1}" fill="url(#awardSheen)"/>')
    card.add(card.text(44, 46, "// achievement", size=15, fill=c["muted"], ls=0.5))
    card.add(card.text(1236, 46, "gold award", size=12, fill=c["goldText"], anchor="end", ls=1.4, weight=700))

    # Award photo crop in a gold frame
    fx, fy, fw, fh = 36, 68, 314, 262
    ix, iy, iw, ih = 44, 76, 298, 246
    card.defs.append(f'<clipPath id="awardClip"><rect x="{ix}" y="{iy}" width="{iw}" height="{ih}" rx="16"/></clipPath>')
    card.add(
        f'<g class="rise" style="animation-delay:.15s">'
        f'<rect x="{fx}" y="{fy}" width="{fw}" height="{fh}" rx="22" fill="{c["card"]}" stroke="{c["goldBorder"]}" stroke-width="2"/>'
        f'<image href="{award_uri}" x="{ix}" y="{iy}" width="{iw}" height="{ih}" preserveAspectRatio="xMidYMid slice" clip-path="url(#awardClip)"/>'
        f'<rect x="{ix}" y="{iy}" width="{iw}" height="{ih}" rx="16" fill="none" stroke="{c["border"]}" stroke-width="1.2"/>'
        f'<rect class="pop" x="{fx}" y="{fy}" width="16" height="16" rx="4.5" fill="{c["gold"]}" style="animation-delay:.35s"/>'
        f'<rect class="pop" x="{fx + fw - 16}" y="{fy + fh - 16}" width="16" height="16" rx="4.5" fill="{c["gold"]}" style="animation-delay:.45s"/>'
        f'</g>'
    )

    # Gold trophy emblem on the right
    card.defs.append(
        f'<linearGradient id="trophyGold" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0" stop-color="{c["goldSoft"]}"/>'
        f'<stop offset="1" stop-color="{c["gold"]}"/></linearGradient>'
    )
    card.add(
        f'<g class="rise" style="animation-delay:.3s">'
        f'<circle cx="1150" cy="180" r="64" fill="{c["card"]}" stroke="{c["goldBorder"]}" stroke-width="1.8"/>'
        f'<circle cx="1150" cy="180" r="54" fill="none" stroke="{c["gold"]}" stroke-width="1.2" stroke-dasharray="3 6" opacity=".8"/>'
        f'{trophy_glyph(1150, 178, 70, "url(#trophyGold)", c["gold"])}'
        f'</g>'
    )
    # small star sparkles around the emblem (decorative, no ranking meaning)
    for sx, sy, ss, delay in [(1066, 136, 6, 0.4), (1232, 150, 5, 0.55), (1212, 246, 7, 0.7), (1082, 240, 4, 0.85)]:
        card.add(
            f'<rect class="pop" x="{sx}" y="{sy}" width="{ss}" height="{ss}" rx="1.4" fill="{c["gold"]}" opacity=".85" style="animation-delay:{delay}s"/>'
        )

    tx = 392
    parts = [
        f'<g class="rise" style="animation-delay:.25s">',
        card.text(tx, 112, "RECOGNITION", size=12, weight=700, fill=c["muted"], ls=2.4),
        card.text(tx, 172, PROFILE["award"]["title"], size=46, weight=700, fill=c["goldText"]),
        card.text(tx, 214, PROFILE["award"]["event"], size=24, weight=700, fill=c["text"]),
        f'<rect x="{tx}" y="236" width="740" height="2" rx="1" fill="{c["goldBorder"]}" opacity=".55"/>',
        card.text(tx, 272, PROFILE["award"]["line1"], size=16.5, fill=c["textSecondary"]),
        card.text(tx, 298, PROFILE["award"]["line2"], size=14.5, fill=c["muted"]),
        "</g>",
    ]
    card.add("".join(parts))
    return card.finish("Best Solution award at InnovateYou Techathon, shown with the photographed trophy")


# ------------------------------------------------------------------ links

def link_card(mode: str, link: dict) -> str:
    c = THEME[mode]
    T = 10
    card = Card(300, 108, mode)
    card.css.append(motion(T))
    card.add(
        f'<g class="rise" style="animation-delay:.15s">'
        f'<rect x="24" y="36" width="36" height="36" rx="10" fill="{c["card"]}" stroke="{c["goldBorder"]}" stroke-width="1.5"/>'
        f'{logo(link["icon"], 42, 54, 22, c["goldText"], c["goldText"])}'
        f'</g>'
    )
    card.add(card.text(72, 48, link["name"], size=18, weight=700, fill=c["text"], cls="rise", style="animation-delay:.3s"))
    card.add(card.text(72, 72, link["sub"], size=10.5 if len(link["sub"]) > 18 else 11.5, fill=c["muted"], cls="rise", style="animation-delay:.42s"))
    return card.finish(f"{link['name']}: {link['sub']}")


# ------------------------------------------------------------------ footer

def footer_card(mode: str) -> str:
    c = THEME[mode]
    T = 12
    card = Card(1280, 178, mode)
    card.css.append(motion(T))
    card.add(
        f'<text x="48" y="56" font-size="22" font-weight="700">'
        f'<tspan fill="{c["goldText"]}">$</tspan>'
        f'<tspan fill="{c["text"]}"> git push origin main</tspan></text>'
    )
    card.track("$ git push origin main")
    count = 58
    cell = 14
    gap = 5
    step = cell + gap
    bx, by = 48, 82
    for i in range(count):
        card.add(
            f'<rect x="{bx + i * step}" y="{by}" width="{cell}" height="{cell}" rx="3" '
            f'fill="{c["card"]}" stroke="{c["borderSoft"]}" stroke-width="1"/>'
        )
    for i in range(count):
        delay = r(0.2 + (i / count) * 2.0)
        if i % 6 == 5:
            fill = c["gold"]
        else:
            fill = c["accent"] if i % 2 == 0 else c["accentStrong"]
        card.add(
            f'<rect class="pop" x="{bx + i * step}" y="{by}" width="{cell}" height="{cell}" rx="3" '
            f'fill="{fill}" style="animation-delay:{delay}s"/>'
        )
    card.add(
        f'<g class="rise" style="animation-delay:2.5s">'
        f'<rect x="48" y="128" width="12" height="12" rx="3" fill="{c["gold"]}"/>'
        f'{card.text(68, 139, "Everything up-to-date", size=19, weight=700, fill=c["text"])}'
        f'{card.text(1232, 139, "Dislike12/Dislike12 · main", size=13, fill=c["muted"], anchor="end")}'
        f'</g>'
    )
    return card.finish("git push origin main - Everything up-to-date")


# ------------------------------------------------------------------ README

def picture(name: str, width: str, alt: str) -> str:
    return (
        "<picture>\n"
        f'  <source media="(prefers-color-scheme: dark)" srcset="profile/cards/{name}-dark.svg">\n'
        f'  <img src="profile/cards/{name}-light.svg" width="{width}" alt="{esc(alt)}">\n'
        "</picture>"
    )


def build_readme(alts: dict[str, str]) -> str:
    # Animated Ace of Spades hero: pure SVG/CSS intro with LED name reveal and
    # recurring sweep; static PNG fallbacks for prefers-reduced-motion.
    hero = (
        "<picture>\n"
        '  <source media="(max-width: 720px) and (prefers-reduced-motion: reduce) and (prefers-color-scheme: dark)" srcset="profile/cards/header-mobile-dark.png">\n'
        '  <source media="(max-width: 720px) and (prefers-reduced-motion: reduce)" srcset="profile/cards/header-mobile-light.png">\n'
        '  <source media="(max-width: 720px) and (prefers-color-scheme: dark)" srcset="profile/cards/header-mobile-dark.svg">\n'
        '  <source media="(max-width: 720px)" srcset="profile/cards/header-mobile-light.svg">\n'
        '  <source media="(prefers-reduced-motion: reduce) and (prefers-color-scheme: dark)" srcset="profile/cards/header-dark.png">\n'
        '  <source media="(prefers-reduced-motion: reduce)" srcset="profile/cards/header-light.png">\n'
        '  <source media="(prefers-color-scheme: dark)" srcset="profile/cards/header-dark.svg">\n'
        f'  <img src="profile/cards/header-light.svg" width="100%" alt="{esc(alts["header"])}">\n'
        "</picture>"
    )

    def pair(left: str, right: str) -> str:
        return f'<p align="center">\n{left}\n{right}\n</p>'

    def project_block(i: int, project: dict) -> str:
        return (
            f'<a href="{esc(project["url"])}">\n'
            + picture(f"project-{i + 1}", "49%", alts[f"project-{i + 1}"])
            + "\n</a>"
        )

    def link_block(i: int, link: dict) -> str:
        return (
            f'<a href="{esc(link["url"])}">\n'
            + picture(f"link-{i + 1}", "32%", alts[f"link-{i + 1}"])
            + "\n</a>"
        )

    projects = PROFILE["projects"]
    links = PROFILE["links"]
    sections = [
        "<!-- Royal Purple profile README. Cards are self-hosted SVG in profile/cards/ with light and dark variants. The Ace of Spades hero intro (header-*.svg, header-*.png) is built by profile/scripts/generate_cards.py; the other cards and this README are also built by profile/scripts/generate_cards.py. -->",
        hero,
        picture("about", "100%", alts["about"]),
        picture("stack", "100%", alts["stack"]),
        pair(picture("stats", "49%", alts["stats"]), picture("languages", "49%", alts["languages"])),
        picture("streak", "100%", alts["streak"]),
        picture("award", "100%", alts["award"]),
        picture("projects-heading", "100%", alts["projects-heading"]),
        pair(project_block(0, projects[0]), project_block(1, projects[1])),
        pair(project_block(2, projects[2]), project_block(3, projects[3])),
        '<p align="center">\n' + "\n".join(link_block(i, link) for i, link in enumerate(links)) + "\n</p>",
        picture("footer", "100%", alts["footer"]),
    ]
    return "\n\n".join(sections) + "\n"


# ------------------------------------------------------------------ preview

def write_preview(directory: Path, names: list[str], alts: dict[str, str]) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    blocks = []
    for name in names:
        blocks.append(
            f'<section data-name="{name}">'
            f'<h2>{name}</h2>'
            f'<div class="pair">'
            f'<figure class="dark"><img src="{(CARDS_DIR / f"{name}-dark.svg").as_uri()}" alt="{esc(alts[name])}"></figure>'
            f'<figure class="light"><img src="{(CARDS_DIR / f"{name}-light.svg").as_uri()}" alt="{esc(alts[name])}"></figure>'
            f"</div></section>"
        )
    html = (
        "<!doctype html><html><head><meta charset='utf-8'><title>Dislike12 cards preview</title>"
        "<style>body{margin:0;background:#3b3b3b;font-family:monospace}"
        "section{padding:18px 22px;border-bottom:1px solid #555}h2{color:#ddd;font-size:13px;margin:0 0 10px}"
        ".pair{display:flex;gap:16px;align-items:flex-start}figure{margin:0;padding:10px;border-radius:14px;max-width:49%}"
        "figure img{width:100%;display:block}figure.dark{background:#0d1117}figure.light{background:#ffffff}"
        "@media(max-width:1000px){.pair{flex-direction:column}figure{max-width:100%;width:100%}}"
        "</style></head><body>"
        + "".join(blocks)
        + "</body></html>"
    )
    (directory / "index.html").write_text(html, encoding="utf-8")


# ------------------------------------------------------------------ main

def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--preview-dir", type=Path, help="write an HTML preview of all cards")
    args = parser.parse_args()

    portrait_uri = "data:image/png;base64," + base64.b64encode(PORTRAIT_PATH.read_bytes()).decode("ascii")
    award_uri = "data:image/png;base64," + base64.b64encode(AWARD_PATH.read_bytes()).decode("ascii")
    projects = PROFILE["projects"]
    links = PROFILE["links"]

    alts = {
        "header": "Mohd Kaif Shaikh - Ace of Spades portrait card intro, royal purple and gold developer profile banner",
        "header-mobile": "Mohd Kaif Shaikh - mobile Ace of Spades portrait card intro and developer profile banner",
        "about": "About Mohd Kaif: developer tooling, code intelligence, compilers and emulators, learning software",
        "stack": "Tools: " + ", ".join(item["name"] for item in PROFILE["stack"]),
        "stats": "GitHub stats: total contributions, pull requests, issues, stars and public repositories",
        "languages": "Most used languages by code size",
        "streak": "Contribution graph with total contributions, current streak and longest streak",
        "award": "Best Solution award at InnovateYou Techathon, shown with the photographed trophy",
        "projects-heading": "Featured projects",
        "footer": "git push origin main - Everything up-to-date",
    }
    for i, project in enumerate(projects):
        alts[f"project-{i + 1}"] = f"{project['name']}: {project['description']}"
    for i, link in enumerate(links):
        alts[f"link-{i + 1}"] = f"{link['name']}: {link['sub']}"

    # header / header-mobile are pure SVG/CSS hero cards; static PNG fallbacks are kept.
    builders = [
        ("header", lambda m: header_card(m, portrait_uri)),
        ("header-mobile", lambda m: header_mobile_card(m, portrait_uri)),
        ("about", about_card),
        ("stack", stack_card),
        ("stats", stats_card),
        ("languages", languages_card),
        ("streak", streak_card),
        ("award", lambda m: award_card(m, award_uri)),
        ("projects-heading", projects_heading_card),
    ]
    for i, project in enumerate(projects):
        builders.append((f"project-{i + 1}", lambda m, p=project, idx=i: project_card(m, p, idx)))
    for i, link in enumerate(links):
        builders.append((f"link-{i + 1}", lambda m, l=link: link_card(m, l)))
    builders.append(("footer", footer_card))

    CARDS_DIR.mkdir(parents=True, exist_ok=True)
    names: list[str] = []
    for name, build in builders:
        for mode in ("light", "dark"):
            svg = build(mode)
            (CARDS_DIR / f"{name}-{mode}.svg").write_text(svg, encoding="utf-8")
        names.append(name)

    README_PATH.write_text(build_readme(alts), encoding="utf-8")
    if args.preview_dir:
        write_preview(args.preview_dir, names, alts)
    print(f"Rendered {len(builders)} cards x 2 modes -> {(CARDS_DIR).relative_to(ROOT)}/ plus README.md")


if __name__ == "__main__":
    main()

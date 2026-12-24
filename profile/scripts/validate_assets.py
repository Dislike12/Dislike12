#!/usr/bin/env python3
"""Validate the Dislike12 profile README assets.

Checks:
  1. Required files exist (both themes for every card, portrait, award, data).
  2. Every SVG parses as XML and has matching width/height across themes.
  3. SVG images are embedded data URIs and contain no external references.
  4. README local paths resolve and required sections are present in order.
  5. Statistics agree: total contributions is identical in data, stats card and
     contribution graph card; language percentages are consistent.
  6. No secrets or tokens are present in tracked text files.
  7. The Ace of Spades hero SVGs are pure SVG/CSS intros: the approved card
     flip/portrait timeline, KAIF LED dots reveal left-to-right and stay lit,
     the light sweep crosses the full name only after the reveal and repeats
     every 12s, IDs are unique, no scripts are embedded, and reduced-motion
     renders the static final composition (PNG fallback checked too).
  8. Optional --check-links verifies external URLs (network).

Usage:
  python3 profile/scripts/validate_assets.py
  python3 profile/scripts/validate_assets.py --check-links
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
CARDS = ROOT / "profile" / "cards"
README = ROOT / "README.md"
DATA = ROOT / "profile" / "data" / "github.json"

REQUIRED_CARDS = [
    "about", "stack", "stats", "languages", "streak",
    "award", "projects-heading", "project-1", "project-2", "project-3", "project-4",
    "link-1", "link-2", "link-3", "footer",
]

# Animated hero outputs built by generate_cards.py: SVG intro + static PNG fallback.
HERO_SIZE = {"header": (1280, 760), "header-mobile": (640, 1160)}
HEADER_NAME_CELLS = {
    "header": dict(cell=16.5, gap=3.3, pad=2, name="KAIF"),
    "header-mobile": dict(cell=12.2, gap=2.6, pad=2, name="KAIF"),
}
HEADER_PIXEL = {
    "K": ["#...#", "#..#.", "#.#..", "##...", "#.#..", "#..#.", "#...#"],
    "A": [".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
    "I": ["#####", "..#..", "..#..", "..#..", "..#..", "..#..", "#####"],
    "F": ["#####", "#....", "#....", "####.", "#....", "#....", "#...."],
}

errors: list[str] = []
notes: list[str] = []


def fail(message: str) -> None:
    errors.append(message)


def check_files() -> None:
    for rel in [
        "assets/original-photo-reference/kaif-trophy.webp",
        "assets/kaif-dot-portrait.png",
        "assets/award/best-solution-award.png",
        "profile/config/theme.json",
        "profile/config/profile.json",
        "profile/config/icons.json",
        "profile/data/github.json",
        "profile/scripts/generate_portrait.py",
        "profile/scripts/generate_stats.py",
        "profile/scripts/generate_cards.py",
        "profile/scripts/generate_hero.py",
        "profile/scripts/validate_assets.py",
        README.relative_to(ROOT).as_posix(),
    ]:
        if not (ROOT / rel).exists():
            fail(f"missing file: {rel}")
    for name in REQUIRED_CARDS:
        for mode in ("dark", "light"):
            path = CARDS / f"{name}-{mode}.svg"
            if not path.exists():
                fail(f"missing card: {path.relative_to(ROOT)}")
    for stem in HERO_SIZE:
        for mode in ("dark", "light"):
            for ext in ("svg", "png"):
                path = CARDS / f"{stem}-{mode}.{ext}"
                if not path.exists():
                    fail(f"missing hero asset: {path.relative_to(ROOT)}")


def check_svgs() -> None:
    sizes: dict[str, dict[str, tuple[str, str]]] = {}
    ns = "{http://www.w3.org/2000/svg}"
    for svg in sorted(CARDS.glob("*.svg")):
        try:
            tree = ET.parse(svg)
        except ET.ParseError as exc:
            fail(f"invalid SVG {svg.name}: {exc}")
            continue
        root = tree.getroot()
        if root.tag != f"{ns}svg":
            fail(f"{svg.name}: root is not <svg>")
        if not root.get("viewBox"):
            fail(f"{svg.name}: missing viewBox")
        if root.find(f"{ns}title") is None:
            fail(f"{svg.name}: missing <title>")
        text = svg.read_text(encoding="utf-8")
        if re.search(r'(href|srcset?)\s*=\s*["\']https?://', text):
            fail(f"{svg.name}: contains an external URL reference")
        if "<script" in text.lower():
            fail(f"{svg.name}: contains a <script> element")
        ids = re.findall(r'\bid="([^"]+)"', text)
        duplicate_ids = sorted({item for item in ids if ids.count(item) > 1})
        if duplicate_ids:
            fail(f"{svg.name}: duplicate SVG ids: {', '.join(duplicate_ids)}")
        if "SAMPLE DATA" in text or "lorem" in text.lower():
            fail(f"{svg.name}: contains placeholder data")
        if svg.stat().st_size > 9 * 1024 * 1024:
            fail(f"{svg.name}: too large ({svg.stat().st_size} bytes)")
        stem = svg.stem.rsplit("-", 1)[0]
        mode = svg.stem.rsplit("-", 1)[1]
        sizes.setdefault(stem, {})[mode] = (root.get("width", ""), root.get("height", ""))
        imgs = root.findall(f".//{ns}image")
        for img in imgs:
            href = img.get("href") or img.get("{http://www.w3.org/1999/xlink}href") or ""
            if not href.startswith("data:image/"):
                fail(f"{svg.name}: <image> is not an embedded data URI")
    for stem, modes in sizes.items():
        if set(modes) != {"dark", "light"}:
            fail(f"{stem}: expected dark and light variants")
            continue
        if modes["dark"] != modes["light"]:
            fail(f"{stem}: dark/light dimensions differ ({modes['dark']} vs {modes['light']})")
        dark = (CARDS / f"{stem}-dark.svg").read_text(encoding="utf-8")
        light = (CARDS / f"{stem}-light.svg").read_text(encoding="utf-8")
        if dark == light:
            fail(f"{stem}: dark and light files are identical")
    notes.append(f"SVG checked: {len(list(CARDS.glob('*.svg')))} cards, {len(sizes)} component pairs")


def check_readme() -> None:
    text = README.read_text(encoding="utf-8")
    refs: list[str] = []
    for match in re.finditer(r'(?:src|srcset)="([^"]+)"', text):
        refs.append(match.group(1))
    for ref in refs:
        if ref.startswith(("http://", "https://", "data:")):
            continue
        if not (ROOT / ref).exists():
            fail(f"README references missing local file: {ref}")

    order = re.findall(r"profile/cards/([a-z0-9-]+)-(?:dark|light)\.(?:svg|gif|png)", text)
    for name in ["header-mobile", "header", "about", "stack", "stats", "languages", "streak",
                 "award", "projects-heading", "project-1", "project-2", "project-3", "project-4",
                 "link-1", "link-2", "link-3", "footer"]:
        if name not in order:
            fail(f"README does not reference {name}")

    # every picture must include both themes for the default image
    pictures = re.findall(r"<picture>(.*?)</picture>", text, flags=re.S)
    for block in pictures:
        if "prefers-color-scheme: dark" not in block:
            fail("README <picture> without dark theme source")
        if "<img " not in block or "alt=" not in block:
            fail("README <picture> without img/alt")
    if re.search(r"profile/cards/header[^\"']*\.gif", text):
        fail("README still references legacy hero GIFs instead of SVG headers")
    for name in ("header-dark.svg", "header-light.svg", "header-mobile-dark.svg", "header-mobile-light.svg"):
        if name not in text:
            fail(f"README does not reference {name}")
    if not re.search(r'media="\(prefers-reduced-motion: reduce\)" srcset="profile/cards/header-light\.png"', text):
        fail("README missing reduced-motion light PNG fallback for the hero")
    notes.append(f"README checked: {len(refs)} local references, {len(pictures)} picture blocks")


def _expected_name_geometry(stem: str) -> tuple[int, float, int]:
    spec = HEADER_NAME_CELLS[stem]
    name = spec["name"]
    letters = [HEADER_PIXEL[ch] for ch in name]
    cols = len(letters) * 5 + (len(letters) - 1)
    active = sum(row.count("#") for glyph in letters for row in glyph)
    step = spec["cell"] + spec["gap"]
    width = (cols + spec["pad"] * 2) * step - spec["gap"]
    total_cells = (cols + spec["pad"] * 2) * 7
    return active, width, total_cells - active


def check_hero() -> None:
    for stem, size in HERO_SIZE.items():
        active_dots, name_width, dust_dots = _expected_name_geometry(stem)
        travel = round(name_width + 40, 2)
        for mode in ("dark", "light"):
            svg_path = CARDS / f"{stem}-{mode}.svg"
            png_path = CARDS / f"{stem}-{mode}.png"
            if not svg_path.exists() or not png_path.exists():
                continue
            text = svg_path.read_text(encoding="utf-8")
            root = ET.fromstring(text)
            if (root.get("width"), root.get("height")) != (str(size[0]), str(size[1])):
                fail(f"{svg_path.name}: expected size {size}, got {(root.get('width'), root.get('height'))}")
            png = Image.open(png_path)
            if png.size != size:
                fail(f"{png_path.name}: expected static size {size}, got {png.size}")
            if png_path.stat().st_size > 1_500_000:
                fail(f"{png_path.name}: static fallback too large ({png_path.stat().st_size} bytes)")

            required_css = [
                "@media (prefers-reduced-motion: no-preference){",
                "#heroCardWrap{animation:heroFadeIn 1.05s cubic-bezier(.37,0,.63,1) 0s both}",
                "#heroFaceBack{animation:heroBackFlip 1.5s linear 1.2s both}",
                "#heroFaceFront{animation:heroFrontFlip 1.5s linear 1.2s both}",
                "#heroFrontShade{animation:heroFrontShade 3.9s linear 0s both}",
                "#heroFrontIndices{animation:heroIndices .7s cubic-bezier(.37,0,.63,1) 2.9s both}",
                ".hero-sheen{animation:heroSheen .8s linear 2.85s both}",
                "#heroName{animation:heroNameShow .01s linear 4.9s both}",
                ".sweep{animation:sweep 12s linear 2.7s infinite both}",
                ".hero-badge{animation:heroBadgeIn .7s cubic-bezier(.215,.61,.355,1) 7.05s both}",
            ]
            for needle in required_css:
                if needle not in text:
                    fail(f"{svg_path.name}: missing required hero CSS: {needle[:64]}")
            for needle in (
                "--d:6.100s;--u:0.350s",
                "--d:6.450s;--u:0.600s",
                "--d:7.750s;--y:12px",
                "--d:8.050s;--y:12px",
                "--d:8.350s;--y:12px",
                "--d:8.650s;--y:12px",
            ):
                if needle not in text:
                    fail(f"{svg_path.name}: hero sequence timing changed (missing {needle})")
            if ".hero-front{opacity:1}" not in text or ".hero-back{opacity:0}" not in text:
                fail(f"{svg_path.name}: reduced-motion final face state is missing")
            if re.search(r"<script", text, flags=re.I):
                fail(f"{svg_path.name}: script-dependent hero animation is not allowed")

            # LED name: correct geometry, left-to-right stagger, persistent final state.
            n_active = len(re.findall(r'class="nl"', text))
            n_dust = len(re.findall(r'class="dust"', text))
            if n_active != active_dots:
                fail(f"{svg_path.name}: expected {active_dots} active LED dots, found {n_active}")
            if n_dust != dust_dots:
                fail(f"{svg_path.name}: expected {dust_dots} unlit background dots, found {n_dust}")
            delays = [float(v) for v in re.findall(r'class="nl"[^>]*--d:([0-9.]+)s', text)]
            if len(delays) != active_dots:
                fail(f"{svg_path.name}: LED dots are missing staggered delays")
            elif not delays or min(delays) < 4.9 or max(delays) + 0.28 > 6.1:
                fail(f"{svg_path.name}: LED reveal timing is outside the KAIF reveal stage ({min(delays) if delays else 0}-{max(delays) + 0.28 if delays else 0:.2f}s)")
            if len(set(round(d, 5) for d in delays)) < 10:
                fail(f"{svg_path.name}: LED reveal is not staggered by horizontal column")
            if not re.search(r"\.nl\{fill:#[0-9A-Fa-f]{6}\}", text):
                fail(f"{svg_path.name}: LED dots lack a persistent base fill for reduced motion")
            nl_in = re.search(r"@keyframes nlIn\{([^}]*\}[^}]*\}[^}]*\})", text)
            if not nl_in or "opacity:1" not in nl_in.group(1):
                fail(f"{svg_path.name}: nlIn must end in a visible LED state")
            nl_glow = re.search(r"@keyframes nlGlow\{([^}]*\}[^}]*\}[^}]*\})", text)
            if not nl_glow or "opacity:0" in nl_glow.group(1):
                fail(f"{svg_path.name}: nlGlow must keep the name visible (no opacity:0)")
            if "@keyframes nlGlow" in text and "opacity:1" not in nl_glow.group(1):
                fail(f"{svg_path.name}: nlGlow must keep the LED dots illuminated")
            if not re.search(r"\.nl\{animation-name:nlIn,nlGlow;animation-duration:\.28s,12s;", text):
                fail(f"{svg_path.name}: LED animations must be finite reveal + 12s subtle glow")

            # Sweep: transparent edges, brighter centre, full-name travel after reveal, 12s loop.
            sweep_grad = re.search(r'<linearGradient id="sweepGrad".*?</linearGradient>', text, flags=re.S)
            if not sweep_grad:
                fail(f"{svg_path.name}: missing sweepGrad")
            else:
                stops = re.findall(r'<stop offset="([0-9.]+)" stop-color="#[0-9A-Fa-f]{6}" stop-opacity="([0-9.]+)"/>', sweep_grad.group(0))
                if len(stops) < 3 or stops[0][0] != "0" or stops[-1][0] != "1" or stops[0][1] != "0" or stops[-1][1] != "0":
                    fail(f"{svg_path.name}: sweepGrad must have transparent edges")
                mid = [float(op) for _, op in stops[1:-1]]
                if not mid or max(mid) <= max(float(stops[0][1]), float(stops[-1][1])):
                    fail(f"{svg_path.name}: sweepGrad needs a brighter centre highlight")
            sweep_key = re.search(r"@keyframes sweep\{(.*?)\}\}", text)
            if not sweep_key:
                fail(f"{svg_path.name}: missing sweep keyframes")
            else:
                travels = re.findall(r"translateX\(([0-9.]+)px\)", sweep_key.group(1))
                if not travels or any(abs(float(v) - travel) > 0.02 for v in travels):
                    fail(f"{svg_path.name}: sweep travel {travels} does not cover the complete name ({travel}px)")
                if "30%{opacity:0" not in sweep_key.group(1) or "52%,100%{opacity:0" not in sweep_key.group(1):
                    fail(f"{svg_path.name}: sweep must fade in/out smoothly")
            sweep_start = 2.7 + 0.30 * 12.0
            if delays and sweep_start < max(delays) + 0.28:
                fail(f"{svg_path.name}: sweep starts before the LED name is readable ({sweep_start:.2f}s)")
        notes.append(f"Hero {stem}: SVG intro verified ({active_dots} LEDs, sweep travel {travel}px, 12s loop)")

    for stem, size in HERO_SIZE.items():
        for mode in ("dark", "light"):
            png_path = CARDS / f"{stem}-{mode}.png"
            if png_path.exists():
                png = Image.open(png_path)
                if png.size != size:
                    fail(f"{png_path.name}: expected static size {size}, got {png.size}")
    notes.append("Hero SVG pair checked: desktop/mobile dark/light, static PNG fallbacks")



def check_stats() -> None:
    data = json.loads(DATA.read_text(encoding="utf-8"))
    total = data["stats"]["totalContributions"]
    if total != data["contributions"]["total"]:
        fail("total contributions differ between stats and contributions blocks")
    days = data["contributions"]["days"]
    if not days:
        fail("no contribution days in data")
    calendar_total = sum(d["count"] for d in days)
    if calendar_total != total:
        fail(f"calendar day sum {calendar_total} != totalContributions {total}")

    stats_svg = (CARDS / "stats-dark.svg").read_text(encoding="utf-8")
    streak_svg = (CARDS / "streak-dark.svg").read_text(encoding="utf-8")
    stats_light = (CARDS / "stats-light.svg").read_text(encoding="utf-8")
    streak_light = (CARDS / "streak-light.svg").read_text(encoding="utf-8")
    for name, svg in [("stats-dark", stats_svg), ("stats-light", stats_light), ("streak-dark", streak_svg), ("streak-light", streak_light)]:
        if f">{total}<" not in svg:
            fail(f"{name}: total contributions {total} not found in card text")
    for value in [data["stats"]["prs"], data["stats"]["issues"], data["stats"]["stars"], data["stats"]["repos"]]:
        if f">{value}<" not in stats_svg:
            fail(f"stats-dark: value {value} not found")
    # card labels must not call the total "commits"
    for svg in (stats_svg, streak_svg):
        if re.search(r">[^<]*commits[^<]*<", svg, flags=re.I):
            fail("stat label incorrectly says commits")

    langs = [lang for lang in data["languages"] if lang["size"] > 0]
    total_size = sum(lang["size"] for lang in langs) or 1
    pct_sum = sum(round(lang["size"] / total_size * 100, 1) for lang in langs)
    if abs(pct_sum - 100) > 0.6:
        fail(f"language percentages sum to {pct_sum}, expected ~100")
    notes.append(
        f"Stats checked: totalContributions={total}, PRs={data['stats']['prs']}, issues={data['stats']['issues']}, "
        f"stars={data['stats']['stars']}, repos={data['stats']['repos']}, languages={len(langs)}, "
        f"range={data['scope']['dateRange'][0]}..{data['scope']['dateRange'][1]}"
    )


def check_links(check_links: bool) -> None:
    text = README.read_text(encoding="utf-8")
    urls = sorted(set(re.findall(r'href="(https?://[^"]+)"', text)))
    for url in urls:
        if not url.startswith(("https://github.com/Dislike12", "https://linkedin.com/in/mohd-kaif-shaikh-912868324")):
            fail(f"unexpected external link: {url}")
    if check_links:
        for url in urls:
            try:
                req = urllib.request.Request(url, method="GET", headers={"User-Agent": "Mozilla/5.0 profile-validator"})
                with urllib.request.urlopen(req, timeout=20) as resp:
                    code = resp.status
                if code >= 400:
                    fail(f"link returned {code}: {url}")
                notes.append(f"link ok ({code}): {url}")
            except urllib.error.HTTPError as exc:
                if exc.code in (403, 429, 999):
                    notes.append(f"link reachable but blocked ({exc.code}): {url}")
                else:
                    fail(f"link failed ({exc.code}): {url}")
            except Exception as exc:
                fail(f"link failed ({exc}): {url}")
    mailto = re.findall(r'href="mailto:([^"]+)"', text)
    if mailto != ["skaif2323@gmail.com"]:
        fail(f"unexpected mailto links: {mailto}")
    notes.append(f"Links checked: {len(urls)} external URLs, mailto={mailto}")


def check_secrets() -> None:
    patterns = [r"gho_[A-Za-z0-9]{20,}", r"ghp_[A-Za-z0-9]{20,}", r"github_pat_[A-Za-z0-9_]{20,}", r"sk-[A-Za-z0-9]{20,}"]
    skip_dirs = {".git", ".cloud-attachments", "node_modules", ".freebuff"}
    for path in ROOT.rglob("*"):
        if not path.is_file() or any(part in skip_dirs for part in path.parts):
            continue
        if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".ttf"}:
            continue
        if path.stat().st_size > 2_000_000:
            continue
        content = path.read_text(encoding="utf-8", errors="ignore")
        for pattern in patterns:
            if re.search(pattern, content):
                fail(f"possible secret in {path.relative_to(ROOT)}")
    if (ROOT / ".env").exists():
        fail(".env file must not be committed")
    notes.append("Secret scan clean")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check-links", action="store_true")
    args = parser.parse_args()

    check_files()
    check_svgs()
    check_readme()
    check_hero()
    check_stats()
    check_links(args.check_links)
    check_secrets()

    for note in notes:
        print("OK   " + note)
    if errors:
        print(f"\nFAILED with {len(errors)} issue(s):")
        for error in errors:
            print("FAIL " + error)
        return 1
    print("\nAll checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

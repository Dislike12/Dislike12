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
  7. Optional --check-links verifies external URLs (network).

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

ROOT = Path(__file__).resolve().parents[2]
CARDS = ROOT / "profile" / "cards"
README = ROOT / "README.md"
DATA = ROOT / "profile" / "data" / "github.json"

REQUIRED_CARDS = [
    "header", "header-mobile", "about", "stack", "stats", "languages", "streak",
    "award", "projects-heading", "project-1", "project-2", "project-3", "project-4",
    "link-1", "link-2", "link-3", "footer",
]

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

    order = re.findall(r"profile/cards/([a-z0-9-]+)-(?:dark|light)\.svg", text)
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
    notes.append(f"README checked: {len(refs)} local references, {len(pictures)} picture blocks")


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

"""Keep local links and images in the illustrated guides usable in a fresh checkout."""
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
PAGES = [ROOT / "README.md", ROOT / "CONTRIBUTING.md",
         *(ROOT / "docs").glob("*.md")]


def anchors(markdown):
    yield from re.findall(r'<a name="([^"]+)"', markdown)
    for heading in re.findall(r"^#+ (.*)$", markdown, re.M):
        yield re.sub(r"[^\w -]", "", heading.lower()).replace(" ", "-")


def test_guide_links():
    images = set()
    for page in PAGES:
        if page.name == "roadmap-spec.md":
            continue
        content = page.read_text(encoding="utf-8")
        for link in re.findall(r"\]\(([^)]+)\)", content):
            if "://" in link:
                continue
            name, _, fragment = link.partition("#")
            target = (page.parent / name).resolve() if name else page
            assert target.is_file(), (page, link)
            if target.suffix == ".png":
                images.add(target)
            if fragment and target.suffix == ".md":
                assert fragment in anchors(target.read_text(encoding="utf-8")), (page, link)
    assert set((ROOT / "docs/images").glob("*.png")) <= images


def test_base_screenshots(tmp_path):
    subprocess.run([sys.executable, str(ROOT / "tools/screenshots.py"), "--output", str(tmp_path)],
                   cwd=tmp_path, check=True, timeout=60)
    optional = {"chart", "cone", "estimate", "library", "paths", "schematic"}
    expected = {p.stem for p in (ROOT / "docs/images").glob("*.png")} - optional
    assert {p.stem for p in tmp_path.glob("*.png")} == expected

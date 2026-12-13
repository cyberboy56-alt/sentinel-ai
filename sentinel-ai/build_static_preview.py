"""Assemble the simulated SOC dashboard for static hosting providers."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
FRONTEND_DIR = PROJECT_ROOT / "frontend"
SAMPLE_VIDEO = PROJECT_ROOT / "sample_videos" / "demo_intrusion_preview.mp4"
SITE_DIR = PROJECT_ROOT / "site"
STATIC_DIR = SITE_DIR / "static"


def build_static_preview() -> None:
    """Copy the frontend and replace backend-only assets with the demo script."""
    STATIC_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(FRONTEND_DIR / "index.html", SITE_DIR / "index.html")
    shutil.copyfile(FRONTEND_DIR / "style.css", STATIC_DIR / "style.css")
    shutil.copyfile(FRONTEND_DIR / "pages-demo.js", STATIC_DIR / "app.js")
    sample_video_dir = SITE_DIR / "sample_videos"
    sample_video_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(SAMPLE_VIDEO, sample_video_dir / SAMPLE_VIDEO.name)

    index_path = SITE_DIR / "index.html"
    html = index_path.read_text(encoding="utf-8")
    html = html.replace('href="/static/style.css"', 'href="./static/style.css"')
    html = html.replace('src="/static/app.js"', 'src="./static/app.js"')
    html = re.sub(r'\s+src="/video_feed"', "", html)
    index_path.write_text(html, encoding="utf-8")


if __name__ == "__main__":
    build_static_preview()

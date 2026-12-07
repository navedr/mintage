import struct
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ICONS = ROOT / "web" / "public" / "assets" / "icons-v1"


def png_size(path: Path) -> tuple[int, int]:
    head = path.read_bytes()[:24]
    assert head[:8] == b"\x89PNG\r\n\x1a\n", path
    return struct.unpack(">II", head[16:24])


@pytest.mark.parametrize("name,size", [
    ("pwa-192x192.png", 192), ("pwa-512x512.png", 512), ("maskable-icon-512x512.png", 512),
    ("apple-touch-icon-180x180.png", 180)])
def test_icons_are_committed(name, size):
    assert png_size(ICONS / name) == (size, size)


def test_index_html_links_the_manifest_and_icons():
    html = (ROOT / "web" / "index.html").read_text()
    for needle in ('rel="manifest" href="%BASE_URL%manifest.webmanifest"',
                   'rel="apple-touch-icon" '
                   'href="%BASE_URL%assets/icons-v1/apple-touch-icon-180x180.png"',
                   '<meta name="theme-color" content="#f4f7f2"',
                   '<meta name="apple-mobile-web-app-capable" content="yes"'):
        assert needle in html, needle

"""Packaging guard: everything vite copies from web/public must ship in the wheel."""

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _glob_to_regex(pattern: str) -> re.Pattern[str]:
    """Translate a setuptools package-data glob (``*``, ``**``) to a regex."""
    out = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out) + r"\Z")


def test_every_public_file_is_in_package_data():
    config = tomllib.loads((ROOT / "pyproject.toml").read_text())
    globs = config["tool"]["setuptools"]["package-data"]["mintage"]
    patterns = [_glob_to_regex(g) for g in globs]

    public = ROOT / "web" / "public"
    files = [p for p in public.rglob("*") if p.is_file()]
    assert files, "web/public is empty; the test would prove nothing"

    missing = [
        rel
        for rel in (f"web_dist/{p.relative_to(public).as_posix()}" for p in files)
        if not any(rx.match(rel) for rx in patterns)
    ]
    assert not missing, f"not covered by package-data globs {globs}: {missing}"

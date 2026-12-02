"""PDF text extraction in a short-lived child process.

A crafted PDF can make a parser spin or eat memory. The child limits its own address space,
the parent kills it after TIMEOUT_SECONDS, and only text comes back (JSON on stdout), so the
worst a hostile file can do is fail its own extraction.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

MAX_PAGES = 30
TIMEOUT_SECONDS = 10.0
MEMORY_BYTES = 512 * 1024 * 1024
MAX_TEXT_CHARS = 1_000_000
_MAX_STDOUT_BYTES = MAX_TEXT_CHARS * 4 + 1024  # JSON-escaped UTF-8 can expand


def extract_pdf_text(data: bytes, *, argv: list[str] | None = None,
                     timeout: float = TIMEOUT_SECONDS) -> str | None:
    """The PDF's text (first MAX_PAGES pages), or None if it can't be read in time."""
    argv = argv or [sys.executable, "-I", "-m", "mintage.gmail.pdf_extract", str(MAX_PAGES)]
    try:
        proc = subprocess.run(argv, input=data, stdout=subprocess.PIPE,  # noqa: S603
                              stderr=subprocess.DEVNULL, timeout=timeout,
                              check=False,
                              env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")})
    except (subprocess.TimeoutExpired, OSError):
        return None
    if proc.returncode != 0 or len(proc.stdout) > _MAX_STDOUT_BYTES:
        return None
    try:
        out = json.loads(proc.stdout)
    except ValueError:
        return None
    text = out.get("text") if isinstance(out, dict) else None
    return text if isinstance(text, str) else None


def _limit_memory() -> None:
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (MEMORY_BYTES, MEMORY_BYTES))
    except (ImportError, ValueError, OSError):
        # macOS refuses RLIMIT_AS; Linux (the image) applies it.
        pass


def _main(max_pages: int, max_chars: int = MAX_TEXT_CHARS) -> int:
    _limit_memory()
    import io

    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(sys.stdin.buffer.read()))
    chunks: list[str] = []
    total = 0
    for page in reader.pages[:max_pages]:
        chunk = (page.extract_text() or "").strip()
        if chunk:
            chunks.append(chunk)
            total += len(chunk) + 2
        if total >= max_chars:
            break
    json.dump({"text": "\n\n".join(chunks)[:max_chars]}, sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(_main(int(sys.argv[1]) if len(sys.argv) > 1 else MAX_PAGES,
                   int(sys.argv[2]) if len(sys.argv) > 2 else MAX_TEXT_CHARS))

import sys

from mintage.gmail import pdf_extract


def tiny_pdf(*pages: str) -> bytes:
    """A valid PDF with one line of Helvetica text per page."""
    n = len(pages)
    font_obj = 3 + 2 * n
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(n))
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode()]
    for i, text in enumerate(pages):
        stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents "
                    f"{4 + 2 * i} 0 R /Resources << /Font << /F1 {font_obj} 0 R >> >> >>"
                    .encode())
        objs.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1,
                                                                             xref)
    return bytes(out)


def test_extracts_text():
    assert pdf_extract.extract_pdf_text(tiny_pdf("Invoice total 42")) == "Invoice total 42"


def test_page_cap():
    argv = [sys.executable, "-I", "-m", "mintage.gmail.pdf_extract", "1"]
    assert pdf_extract.extract_pdf_text(tiny_pdf("first", "second"), argv=argv) == "first"


def test_garbage_returns_none():
    assert pdf_extract.extract_pdf_text(b"not a pdf at all") is None


def test_hanging_extractor_is_killed():
    argv = [sys.executable, "-c", "import time; time.sleep(30)"]
    assert pdf_extract.extract_pdf_text(b"x", argv=argv, timeout=1) is None


def test_child_text_is_capped():
    argv = [sys.executable, "-I", "-m", "mintage.gmail.pdf_extract", "5", "6"]
    assert pdf_extract.extract_pdf_text(tiny_pdf("abcdefghij", "second"), argv=argv) == "abcdef"


def test_oversized_child_output_rejected():
    code = "import sys; sys.stdout.write('{\"text\": \"' + 'a' * 5_000_000 + '\"}')"
    argv = [sys.executable, "-c", code]
    assert pdf_extract.extract_pdf_text(b"x", argv=argv) is None


def test_child_does_not_inherit_secrets(monkeypatch):
    monkeypatch.setenv("MINTAGE_SECRET_FOR_TEST", "hunter2")
    code = "import os, json; print(json.dumps({'text': ','.join(os.environ)}))"
    out = pdf_extract.extract_pdf_text(b"x", argv=[sys.executable, "-I", "-c", code])
    assert out is not None
    assert "MINTAGE_SECRET_FOR_TEST" not in out

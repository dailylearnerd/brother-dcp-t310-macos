"""Check document preparation, encrypted release, and the scanner adapter."""

import base64
import os
import runpy
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from cryptography.exceptions import InvalidTag
from pypdf import PdfReader
from reportlab.pdfgen.canvas import Canvas


def make_pdf(path, count, palette=(595, 842)):
    canvas = Canvas(str(path), pagesize=palette)
    for page in range(1, count + 1):
        canvas.drawString(100, 600, f"Sheet {page}")
        canvas.showPage()
    canvas.save()


def texts(path):
    return [page.extract_text() for page in PdfReader(path).pages]


def check_layout(directory, original):
    def layout(label, *args, source=original):
        target = directory / f"{label}.pdf"
        subprocess.run([sys.executable, "tools/prepare-print.py", source, target, *args],
                       capture_output=True, text=True, check=True)
        return target

    output = texts(layout("nup", "--layout", "n-up", "--n-up", "4", "--watermark", "COPY"))
    assert len(output) == 2 and all("COPY" in page for page in output)
    assert "Sheet 1" in output[0] and "Sheet 4" in output[0]
    assert "Sheet 5" in output[1] and "Sheet 8" in output[1]

    booklet = layout("booklet", "--layout", "booklet")
    output = texts(booklet)
    assert len(output) == 4
    for page, order in zip(output, [(8, 1), (2, 7), (6, 3), (4, 5)]):
        assert page.index(f"Sheet {order[0]}") < page.index(f"Sheet {order[1]}")
    sheet = PdfReader(booklet).pages[0].mediabox
    assert sheet.width > sheet.height
    backs = texts(layout("backs", "--layout", "booklet", "--side", "back", "--reverse"))
    assert backs == [output[3], output[1]]
    assert len(texts(layout("fronts", "--side", "front"))) == 4

    poster = directory / "large.pdf"
    make_pdf(poster, 1, (950, 1300))
    tiles = PdfReader(layout("tiles", "--layout", "poster", source=poster)).pages
    assert len(tiles) == 4 and all(abs(float(page.mediabox.width) - 595.28) < 0.01 for page in tiles)
    print("PASS: N-up, watermark on each sheet, booklet order, manual sides, and large-page tiling")


def make_command(path, body):
    path.write_text("#!/usr/bin/env python3\n" + body)
    path.chmod(0o755)


def check_held(directory, original):
    functions = runpy.run_path("tools/held-print.py")
    hold, release = functions["hold"], functions["release"]
    spool = directory / "held"
    capture = directory / "submitted.pdf"
    executable = directory / "lp"
    make_command(executable, """import os, sys
from pathlib import Path
payload = sys.stdin.buffer.read()
if os.getenv("BR310_TEST_FAIL"):
    sys.exit(1)
Path(os.environ["BR310_TEST_PRINT"]).write_bytes(payload)
""")
    env = {"PATH": str(directory) + os.pathsep + os.environ["PATH"], "BR310_TEST_PRINT": str(capture)}
    with patch.dict(os.environ, env):
        identifier = hold(spool, original, "384256")
        held = spool / f"{identifier}.held"
        assert original.read_bytes() not in held.read_bytes()
        assert held.stat().st_mode & 0o077 == 0
        try:
            release(spool, identifier, "TEST", "384257")
            raise AssertionError("Wrong PIN was accepted")
        except InvalidTag:
            assert held.is_file() and not capture.exists()
        original_ciphertext = held.read_bytes()
        held.write_bytes(original_ciphertext[:-1] + bytes([original_ciphertext[-1] ^ 1]))
        try:
            release(spool, identifier, "TEST", "384256")
            raise AssertionError("Damaged encrypted job was accepted")
        except InvalidTag:
            assert not capture.exists()
        held.write_bytes(original_ciphertext)
        with patch.dict(os.environ, {"BR310_TEST_FAIL": "1"}):
            try:
                release(spool, identifier, "TEST", "384256")
                raise AssertionError("A failed CUPS submission was reported as successful")
            except ValueError as error:
                assert "CUPS submission failed" in str(error)
        assert (spool / f"{identifier}.sending").is_file()
        try:
            release(spool, identifier, "TEST", "384256")
            raise AssertionError("Unconfirmed retry was accepted")
        except ValueError as error:
            assert "retry-confirmed" in str(error) and not capture.exists()
        release(spool, identifier, "TEST", "384256", retry=True)
        assert capture.read_bytes() == original.read_bytes()
        assert not (spool / f"{identifier}.sending").exists()
    print("PASS: encrypted PIN hold, rejection before submission, and confirmed retry")


def check_scan(directory):
    image = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+j3xQAAAAASUVORK5CYII="
    )
    mock = directory / "scanimage"
    make_command(mock, f"""import sys
if "-L" in sys.argv:
    print("device 'test:flatbed' is a SANE scanner")
elif "--device-name" in sys.argv and "test:flatbed" in sys.argv:
    sys.stdout.buffer.write({image!r})
else:
    sys.exit(1)
""")
    environment = dict(os.environ, PATH=str(directory) + os.pathsep + os.environ["PATH"])
    listed = subprocess.check_output([sys.executable, "tools/scan.py", "list"], env=environment)
    assert b"test:flatbed" in listed
    output = directory / "scan.png"
    subprocess.run([sys.executable, "tools/scan.py", "save", "test:flatbed", output], env=environment, check=True)
    assert output.read_bytes() == image
    print("PASS: SANE enumeration and PNG output using a test backend")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run tool tests with Python assertions enabled.")
    with tempfile.TemporaryDirectory() as folder:
        directory = Path(folder)
        source = directory / "numbered.pdf"
        make_pdf(source, 8)
        check_layout(directory, source)
        check_held(directory, source)
        check_scan(directory)

"""Exercise direct USB acquisition and export with a simulated DCP-T310."""

import io
import re
import runpy
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image
from pypdf import PdfReader
from usb import util


ROOT = Path(__file__).resolve().parents[1]
WIDTH, HEIGHT = 16, 32


def record(header, pixels):
    return bytes([header]) + b"\x02\x00ab" + len(pixels).to_bytes(2, "little") + pixels


class Interface(list):
    bInterfaceNumber, bAlternateSetting, bInterfaceClass = 1, 0, 255


class Scanner:
    bus, address = 3, 5

    def __init__(self, blocks, ready=b"\x05\x10\x01\x02\x00"):
        self.blocks = iter(blocks)
        self.ready = ready
        self.log = []

    def get_active_configuration(self):
        return [Interface(SimpleNamespace(bEndpointAddress=address, bmAttributes=2) for address in (0x84, 0x03))]

    def ctrl_transfer(self, kind, request, channel, index, count, timeout):
        assert (kind, channel, index, count) == (0xC0, 2, 0, 5) and timeout > 0
        self.log.append(request)
        return self.ready

    def write(self, endpoint, data, timeout):
        assert endpoint == 0x03 and timeout > 0
        self.log.append(data)
        return len(data)

    def read(self, endpoint, length, timeout):
        assert endpoint == 0x84 and timeout > 0
        return next(self.blocks, b"")


def main():
    driver = runpy.run_path(str(ROOT / "tools/br310-usb-scan.py"))
    acquire = driver["acquire"]
    scanner_id = "usb:04f9:040f:3:5"
    pixels = WIDTH * HEIGHT
    data = b"\x80" + record(0x04, bytes([128]) * pixels) + record(0x08, bytes([140]) * pixels)
    data += record(0x0C, bytes([128]) * pixels) + b"\x80"
    fixture = Scanner([data[:4], data[4:239], data[239:]])
    clock = iter(range(1000))
    fake_time = SimpleNamespace(monotonic=lambda: next(clock), sleep=lambda _duration: None)
    with patch.dict(acquire.__globals__, attached_devices=lambda: [fixture], time=fake_time,
                    scan_window=lambda *_args: (WIDTH, HEIGHT)), \
            patch.object(util, "claim_interface") as claim, patch.object(util, "release_interface") as release, \
            patch.object(util, "dispose_resources") as dispose:
        assert driver["devices"]()[0]["id"] == scanner_id
        image = acquire(scanner_id, "A4", 300, lambda: False)
        assert image.mode == "RGB" and image.size == (WIDTH, HEIGHT) and image.getpixel((0, 0)) == (140, 140, 140)
        assert fixture.log[0] == 1 and fixture.log[2] == 2
        assert b"R=300,300\nM=CGRAY\n" in fixture.log[1] and b"A=0,0,16,32\n" in fixture.log[1]
        claim.assert_called_once_with(fixture, 1)
        release.assert_called_once_with(fixture, 1)
        dispose.assert_called_once_with(fixture)

        fixture = Scanner([data])
        canceled = iter((False, True))
        try:
            acquire(scanner_id, "A4", 300, lambda: next(canceled))
            raise AssertionError("Canceled scan returned an image")
        except driver["ScanError"]:
            assert fixture.log[-2:] == [b"\x1bR", 2]
        release.assert_called_with(fixture, 1)

        fixture = Scanner([data], ready=b"\x00" * 5)
        try:
            acquire(scanner_id, "A4", 300, lambda: False)
            raise AssertionError("Unknown handshake was accepted")
        except driver["ScanError"]:
            assert fixture.log == [1, 2]

    raster = driver["Raster"](WIDTH, HEIGHT)
    raster.feed(data[:-11])
    try:
        raster.image()
        raise AssertionError("An incomplete block produced an image")
    except driver["ScanError"]:
        pass

    app = runpy.run_path(str(ROOT / "console/app.py"))
    mock_driver = {"devices": lambda: [{"id": scanner_id, "label": "DCP-T310", "direct": True}],
                   "acquire": lambda *_arguments: image}
    make_app = app["create_app"]
    with tempfile.TemporaryDirectory() as directory, patch.dict(make_app.__globals__, tool=lambda _name: mock_driver):
        client = make_app(18243, spool=Path(directory)).test_client()
        local = {"base_url": "http://127.0.0.1:18243"}
        token = re.search(r'name="console-token" content="([^"]+)"', client.get("/", **local).text)[1]
        headers = {"X-Console-Token": token}
        scanners = client.get("/api/scanners", headers=headers, **local).get_json()["devices"]
        assert len(scanners) == 1 and scanners[0]["direct"]
        for output in ("png", "pdf"):
            with client.post("/api/scanners", headers=headers, **local, json={
                "device": scanner_id, "dpi": 300, "paper": "A4", "mode": "gray", "format": output,
            }) as response:
                assert response.status_code == 200 and f"hasil-scan.{output}" in response.headers["Content-Disposition"]
                document = io.BytesIO(response.data)
                if output == "png":
                    scan = Image.open(document)
                    assert scan.mode == "L" and scan.size == (WIDTH, HEIGHT)
                else:
                    assert len(PdfReader(document).pages) == 1
    print("PASS: DCP-T310 USB handshake, split color raster, cancellation, and PNG/PDF export")


if __name__ == "__main__":
    main()

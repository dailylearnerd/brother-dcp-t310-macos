"""Exercise the CUPS filter with raster pages rendered from its PPD settings."""

import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path


PAGE_START = b"\x1b|\x02\x00\x0c"
JOB_END = b"\x1b@\x1b%-12345X@PJL EOJ\r\n\x1b%-12345X\r\n"
JPEG_DIMENSIONS = (4822, 6877)


def check_jpeg(jpeg, dimensions):
    assert jpeg.startswith(b"\xff\xd8") and jpeg.endswith(b"\xff\xd9")
    markers = []
    offset = 2
    while offset < len(jpeg):
        assert jpeg[offset] == 0xFF
        marker, length = struct.unpack_from(">BH", jpeg, offset + 1)
        assert 2 <= length <= len(jpeg) - offset - 2
        payload = jpeg[offset + 4:offset + 2 + length]
        markers.append(marker)
        if marker == 0xE0:
            assert payload[:5] == b"JFIF\0"
            assert payload[7:12] == struct.pack(">BHH", 1, 600, 600)
        elif marker == 0xDD:
            assert payload == b"\0\0"
        elif marker == 0xC0:
            assert payload[0] == 8
            assert struct.unpack_from(">HH", payload, 1) == dimensions[::-1]
            assert payload[5:] == b"\x03\x01\x21\x00\x02\x11\x01\x03\x11\x01"
        elif marker == 0xDA:
            assert markers == [0xE0, 0xFE, 0xDB, 0xDB, 0xDD, 0xC0, 0xC4, 0xDA]
            return
        offset += 2 + length
    raise AssertionError("JPEG scan is missing")


def read_job(output, color, quality=2, dimensions=JPEG_DIMENSIONS, paper=b"A4"):
    commands, raster = output.split(b"@PJL ENTER LANGUAGE=BRJPC\r\n", 1)
    render_mode = b"COLOR" if color else b"GRAYSCALE"
    assert b"@PJL SET RENDERMODE=" + render_mode + b"\r\n" in commands
    if paper:
        assert b"@PJL SET PAPER=" + paper + b"\r\n" in commands
    else:
        assert b"@PJL SET PAPER=" not in commands
    assert b"@PJL SET COPIES=1\r\n" in commands
    prefix = b"\0" * 4608 + PAGE_START + b"\x1b@"
    assert raster.startswith(prefix)
    page_header = (
        PAGE_START + b"4Y\0R" + bytes([quality, quality]) + b"q\x02\x02p"
        + struct.pack("<HH", *dimensions)
        + (b"I1" if color else b"I0")
        + b"D\xffN\x04\0N\x05\0T\x01s" + bytes([{b"A4": 1, b"LETTER": 0, None: 20}[paper]])
        + b"SF\0F\0F\0F\0h\0y\0Y\0\0X\0\0"
    )
    offset = len(prefix)
    pages = []
    while raster.startswith(page_header, offset):
        offset += len(page_header)
        jpeg = bytearray()
        while not raster.startswith(b"G\0\0\xff", offset):
            command, size, mode = struct.unpack_from("<cHB", raster, offset)
            assert command == b"G" and mode == 0 and 1 <= size <= 769
            offset += 4
            jpeg.extend(raster[offset:offset + size])
            offset += size
        offset += 4
        check_jpeg(jpeg, dimensions)
        pages.append(bytes(jpeg))
    assert raster[offset:] == JOB_END
    return pages


DOT_HISTOGRAMS = [
    [sum(((byte >> shift) & 3) == state for shift in (0, 2, 4, 6)) for state in (1, 2, 3)]
    for byte in range(256)
]


def read_draft(output, color, letter=False):
    """Decode the model's band records independently of the C++ encoder."""
    _, raster = output.split(b"@PJL ENTER LANGUAGE=BRHBP\r\n", 1)
    frame = b"\x1b|\x01\0\x11"
    assert raster.startswith(frame + b"\x1b@" + frame + b"4Y")
    header = raster[12:127]
    assert header[30] == header[114] == ord("1" if color else "0")
    assert header[48] == (0 if letter else 1)
    width, cells = (1248, 4960) if letter else (1216, 4832)
    planes = (2, 3, 1, 0) if color else (0,)
    slot_count = 210 if color else 209
    offset, feed_position, bands, ink_dots = 127, 0, 0, 0
    while raster[offset] != 0x0C:
        if raster[offset] == ord("F"):
            step, = struct.unpack_from("<H", raster, offset + 1)
            assert 0 < step <= 32767
            feed_position += step
            offset += 3
            continue
        if color:
            assert raster[offset:offset + 2] == b"D\0"
            offset += 2
        assert raster[offset:offset + 5] == b"ivT2\x01"
        offset += 5
        expected = {}
        for plane in planes:
            histogram = []
            for level in range(4):
                tag, channel, state, count = struct.unpack_from("<cBBI", raster, offset)
                assert (tag, channel, state) == (b"g", plane, level)
                histogram.append(count)
                offset += 7
            pass_index = bands % 3
            active = ((204, 206, 209) if plane == 0 else (204, 207, 210))[pass_index] if color else 209
            assert sum(histogram) == active * cells
            expected[plane] = histogram[1:]
        actual = {plane: [0, 0, 0] for plane in planes}
        for _ in range(slot_count):
            for plane in planes:
                tag = raster[offset]
                offset += 1
                if tag == ord("Z"):
                    continue
                assert tag == ord("G")
                size, = struct.unpack_from("<H", raster, offset)
                offset += 2
                end = offset + size
                column = 0
                while offset < end:
                    count = raster[offset] >> 5
                    column += raster[offset] & 31
                    offset += 1
                    assert offset + count <= end
                    for byte in raster[offset:offset + count]:
                        if column < cells // 4:
                            for state, dots in enumerate(DOT_HISTOGRAMS[byte]):
                                actual[plane][state] += dots
                        column += 1
                    offset += count
                assert column == width
        assert actual == expected
        ink_dots += sum(a + b + 2 * c for a, b, c in actual.values())
        bands += 1
    assert bands > 0 and (bands % 3 == 0 if color else bands > 0)
    assert feed_position == ((270400 if color else 275120) if letter else (286960 if color else 291680))
    assert raster[offset:] == b"\x0c\x1b@\x1b%-12345X"
    return ink_dots


def check_filter(binary, fixture, ppd):
    arguments = [binary, "1", "test", "A4 test", "1", ""]

    def make_fixture(mode):
        return subprocess.check_output([fixture, ppd, mode])

    output = subprocess.run(arguments, input=make_fixture("color"), capture_output=True, check=True)
    normal = read_job(output.stdout, color=True)
    assert len(normal) == 1
    assert output.stderr == b"PAGE: 1 1\n"
    print("PASS: default Normal quality using the PPD and filter standard input")

    output = subprocess.run(arguments, input=make_fixture("photo"), capture_output=True, check=True)
    assert len(read_job(output.stdout, color=True, quality=3)) == 1
    print("PASS: Photo quality selected in the PPD")

    output = subprocess.run(arguments, input=make_fixture("watermarked"), capture_output=True, check=True)
    marked = read_job(output.stdout, color=True)
    assert len(marked) == 1 and normal[0] != marked[0]
    print("PASS: native Watermark option alters the rendered page")

    for mode, dimensions, paper in (
        ("letter", (4962, 6462), b"LETTER"),
        ("photo-paper", (2262, 3462), None),
        ("landscape", JPEG_DIMENSIONS, b"A4"),
    ):
        output = subprocess.run(arguments, input=make_fixture(mode), capture_output=True, check=True)
        assert len(read_job(output.stdout, color=True, quality=3 if paper is None else 2,
                            dimensions=dimensions, paper=paper)) == 1
        print(f"PASS: {mode} uses the documented BRJPC dimensions and paper code")

    with tempfile.TemporaryDirectory() as directory:
        raster_path = Path(directory) / "full-grayscale.ras"
        raster_path.write_bytes(make_fixture("full-grayscale"))
        output = subprocess.run(arguments + [raster_path], capture_output=True, check=True)
    assert len(read_job(output.stdout, color=False)) == 1
    assert output.stderr == b"PAGE: 1 1\n"
    print("PASS: full-sheet grayscale raster using the filter filename argument")

    copies = arguments[:4] + ["2", ""]
    output = subprocess.run(copies, input=make_fixture("two-pages"), capture_output=True, check=True)
    pages = read_job(output.stdout, color=True)
    assert len(pages) == 2 and pages[0] != pages[1]
    assert output.stderr == b"PAGE: 1 1\nPAGE: 2 1\n"
    print("PASS: CUPS-rendered pages are transmitted once even when the job requests two copies")

    draft_dots = {}
    for mode in ("draft-color", "draft-gray", "draft-letter", "draft-ink-save"):
        output = subprocess.run(arguments, input=make_fixture(mode), capture_output=True, check=True)
        draft_dots[mode] = read_draft(output.stdout, color=mode != "draft-gray", letter=mode == "draft-letter")
        assert draft_dots[mode] > 0
        print(f"PASS: {mode} band geometry, decoding, and histogram counts")
    assert draft_dots["draft-ink-save"] < draft_dots["draft-color"]
    print("PASS: Ink Save emits fewer dots for the same page")

    for mode, message in (
        ("truncated", b"complete raster page"),
        ("draft-truncated", b"complete Draft raster page"),
        ("wrong-dpi", b"600 x 600 dpi"),
        ("hardware-copies", b"CUPS renderer generate copies"),
    ):
        output = subprocess.run(arguments, input=make_fixture(mode), capture_output=True)
        assert output.returncode == 1 and not output.stdout and message in output.stderr
        print(f"PASS: {mode} rejected before emitting print data")

    with tempfile.TemporaryDirectory() as directory:
        environment = dict(os.environ, BR310_CMYK_PROFILE=str(Path(directory) / "missing.icc"))
        output = subprocess.run(arguments, input=make_fixture("draft-icc"), capture_output=True, env=environment)
    assert output.returncode == 1 and not output.stdout and b"CMYK output profile" in output.stderr
    print("PASS: missing CMYK profile rejected before emitting print data")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run the filter checks with Python assertions enabled.")
    check_filter(*sys.argv[1:])

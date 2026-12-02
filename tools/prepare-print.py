#!/usr/bin/env python3
"""Prepare a PDF for the DCP-T310 without changing its source document."""

import argparse
import copy
import io
import math
import os
import tempfile
from pathlib import Path

from pypdf import PageObject, PdfReader, PdfWriter, Transformation
from pypdf.errors import PyPdfError
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas


POINTS_PER_MM = 72 / 25.4
PAPERS = {"A4": (595.28, 841.89), "Letter": (612, 792), "4x6": (288, 432)}
GRIDS = {2: (1, 2), 4: (2, 2), 6: (2, 3), 9: (3, 3), 16: (4, 4)}


def upright(page):
    result = copy.copy(page)
    if result.rotation:
        result.transfer_rotation_to_content()
    box = result.cropbox
    width, height = float(box.width), float(box.height)
    if not all(math.isfinite(value) and value > 0 for value in (width, height)):
        raise ValueError("Each input page must have a finite, nonempty crop box.")
    return result, float(box.left), float(box.bottom), width, height


def fit(target, source, x, y, width, height):
    page, left, bottom, w, h = upright(source)
    scale = min(width / w, height / h)
    transform = Transformation().translate(-left, -bottom).scale(scale)
    transform = transform.translate(x + (width - w * scale) / 2, y + (height - h * scale) / 2)
    target.merge_transformed_page(page, transform)


def grid_sheet(pages, indices, sheet, grid, margin):
    width, height = sheet
    columns, rows = grid
    result = PageObject.create_blank_page(width=width, height=height)
    cell_width = (width - margin * (columns + 1)) / columns
    cell_height = (height - margin * (rows + 1)) / rows
    if min(cell_width, cell_height) <= 0:
        raise ValueError("The margins leave no room for this page grid.")
    for slot, index in enumerate(indices):
        if index < len(pages):
            column, row = slot % columns, slot // columns
            fit(result, pages[index], margin + column * (cell_width + margin),
                height - (row + 1) * (cell_height + margin), cell_width, cell_height)
    return result


def poster_sheets(source, sheet, margin, overlap, scale):
    page, left, bottom, width, height = upright(source)
    width, height = width * scale, height * scale
    if not math.isfinite(width) or not math.isfinite(height):
        raise ValueError("The scaled poster dimensions must be finite.")
    tile_width, tile_height = sheet[0] - margin * 2, sheet[1] - margin * 2
    step_x, step_y = tile_width - overlap, tile_height - overlap
    if min(step_x, step_y) <= 0:
        raise ValueError("The overlap must be smaller than the printable tile.")
    columns = max(1, math.ceil((width - overlap) / step_x))
    rows = max(1, math.ceil((height - overlap) / step_y))
    for row in range(rows):
        for column in range(columns):
            viewport = PageObject.create_blank_page(width=tile_width, height=tile_height)
            transform = Transformation().translate(-left, -bottom).scale(scale)
            transform = transform.translate(-column * step_x, tile_height - height + row * step_y)
            viewport.merge_transformed_page(page, transform)
            target = PageObject.create_blank_page(width=sheet[0], height=sheet[1])
            target.merge_translated_page(viewport, margin, margin)
            yield target


def make_sheets(pages, args):
    sheet = PAPERS[args.paper]
    margin = args.margin_mm * POINTS_PER_MM
    if args.layout == "poster":
        for page in pages:
            yield from poster_sheets(page, sheet, margin, args.overlap_mm * POINTS_PER_MM, args.scale / 100)
    elif args.layout == "booklet":
        total = math.ceil(len(pages) / 4) * 4
        for offset in range(0, total // 2, 2):
            yield grid_sheet(pages, (total - 1 - offset, offset), sheet[::-1], (2, 1), margin)
            yield grid_sheet(pages, (offset + 1, total - 2 - offset), sheet[::-1], (2, 1), margin)
    else:
        step = args.n_up if args.layout == "n-up" else 1
        grid = GRIDS[step] if step > 1 else (1, 1)
        for start in range(0, len(pages), step):
            yield grid_sheet(pages, range(start, min(start + step, len(pages))), sheet, grid, margin)


def watermark(page, label):
    buffer = io.BytesIO()
    width, height = float(page.mediabox.width), float(page.mediabox.height)
    overlay = Canvas(buffer, pagesize=(width, height))
    overlay.setFillColorRGB(0.25, 0.25, 0.25, alpha=0.28)
    overlay.translate(width / 2, height / 2)
    overlay.rotate(30)
    size = min(44, width * 0.8 / max(1, stringWidth(label, "Helvetica-Bold", 1)))
    overlay.setFont("Helvetica-Bold", size)
    overlay.drawCentredString(0, -size / 4, label)
    overlay.save()
    buffer.seek(0)
    page.merge_page(PdfReader(buffer).pages[0])


def prepare(args):
    if not all(math.isfinite(value) and value >= 0 for value in (args.margin_mm, args.overlap_mm)):
        raise ValueError("The margin and overlap must be finite and nonnegative.")
    if not math.isfinite(args.scale) or args.scale <= 0:
        raise ValueError("The poster scale must be positive.")
    if args.layout == "booklet" and args.paper == "4x6":
        raise ValueError("Use A4 or Letter for booklets.")

    reader = PdfReader(args.source)
    sheets = make_sheets(reader.pages, args)
    if args.side != "both":
        parity = 0 if args.side == "front" else 1
        sheets = (sheet for index, sheet in enumerate(sheets) if index % 2 == parity)
    if args.reverse:
        sheets = reversed(tuple(sheets))

    writer = PdfWriter()
    for sheet in sheets:
        if args.watermark:
            watermark(sheet, args.watermark)
        writer.add_page(sheet)
    if not len(writer.pages):
        raise ValueError("There are no pages to write for the selected side.")

    with tempfile.NamedTemporaryFile(dir=args.output.parent, prefix=".br310-") as temporary:
        writer.write(temporary)
        temporary.flush()
        os.link(temporary.name, args.output)
    return len(writer.pages)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--layout", choices=("fit", "n-up", "booklet", "poster"), default="fit")
    parser.add_argument("--paper", choices=PAPERS, default="A4")
    parser.add_argument("--n-up", type=int, choices=GRIDS, default=2)
    parser.add_argument("--margin-mm", type=float, default=6)
    parser.add_argument("--overlap-mm", type=float, default=6)
    parser.add_argument("--scale", type=float, default=100, help="Poster scale in percent.")
    parser.add_argument("--side", choices=("both", "front", "back"), default="both")
    parser.add_argument("--reverse", action="store_true", help="Reverse sheet order for manual feeding.")
    parser.add_argument("--watermark", help="Text to overlay on every output sheet.")
    args = parser.parse_args()
    try:
        count = prepare(args)
    except (OSError, ValueError, PyPdfError) as error:
        parser.exit(1, f"prepare-print: {error}\n")
    print(f"Wrote {count} sheet side(s) to {args.output}")


if __name__ == "__main__":
    main()

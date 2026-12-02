#!/usr/bin/env python3
"""Run the DCP-T310 control console on the local computer."""

import argparse
import json
import math
import os
import re
import runpy
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import webbrowser
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace

from cryptography.exceptions import InvalidTag
from flask import Flask, jsonify, render_template, request, send_file
from PIL import Image
from pypdf.errors import PyPdfError
from reportlab.pdfgen.canvas import Canvas
from werkzeug.exceptions import HTTPException
from werkzeug.serving import make_server


ROOT = Path(__file__).resolve().parent.parent
INSTALL = Path("/Library/Printers/DCP-T310-BRJPC")
MODEL = "brother dcp-t310 (brjpc)"
QUEUE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,126}\Z")
OPTIONS = {
    "PageSize": ("A4", "Letter", "4x6"),
    "cupsPrintQuality": ("Draft", "Normal", "High"),
    "ColorModel": ("RGB", "Gray"),
    "BR310Ink": ("Standard", "Save"),
    "BR310Profile": ("Builtin", "InstalledICC"),
    "BR310Watermark": ("None", "Draft", "Confidential"),
}
FINISHED = {"completed", "canceled", "aborted"}


class ConsoleError(ValueError):
    def __init__(self, message, code=400):
        super().__init__(message)
        self.code = code


@lru_cache
def tool(name):
    return runpy.run_path(str(ROOT / "tools" / name))


def run(*args, timeout=12):
    command = os.fspath(args[0])
    try:
        return subprocess.run(
            args, text=True, encoding="utf-8", errors="replace", check=True,
            capture_output=True, env=dict(os.environ, LC_ALL="C"), timeout=timeout,
        ).stdout.strip()
    except FileNotFoundError as error:
        raise ConsoleError(f"Program {Path(command).name} belum tersedia.", 503) from error
    except subprocess.TimeoutExpired as error:
        raise ConsoleError("Waktu respons habis. Periksa Print Center sebelum mengulang pengiriman.", 504) from error
    except subprocess.CalledProcessError as error:
        detail = (error.stderr or error.stdout or "").strip()
        raise ConsoleError(detail[:600] or "Perintah gagal dijalankan.", 409) from error


def queues(binary):
    return [
        entry for entry in json.loads(run(binary, "--queues"))
        if entry["model"].casefold() == MODEL and QUEUE_NAME.fullmatch(entry["name"])
    ]


def require_queue(binary, value):
    if not isinstance(value, str) or value not in {entry["name"] for entry in queues(binary)}:
        raise ConsoleError("Pilih antrean Brother DCP-T310 yang terpasang dengan PPD proyek.")
    return value


def queue_options(binary, queue):
    options = json.loads(run(binary, "--options", queue))
    output = {}
    for key, values in OPTIONS.items():
        option = options.get(key, {})
        choices = [value for value in option.get("choices", []) if value in values]
        if choices:
            selected = option.get("selected")
            output[key] = {"choices": choices, "selected": selected if selected in choices else choices[0]}
    return output


def print_options(values, available):
    selected = {}
    for name, info in available.items():
        value = values.get(name, info["selected"])
        if value not in info["choices"]:
            raise ConsoleError(f"Opsi {name} tidak tersedia pada antrean ini.")
        selected[name] = value

    draft = selected.get("cupsPrintQuality") == "Draft"
    if draft and selected.get("PageSize") == "4x6":
        raise ConsoleError("Pilih Normal atau Photo untuk kertas 4 × 6 inci.")
    if not draft and selected.get("BR310Ink") == "Save":
        raise ConsoleError("Ink Save tersedia pada kualitas Draft.")
    if selected.get("BR310Profile") == "InstalledICC" and (not draft or selected.get("ColorModel") != "RGB"):
        raise ConsoleError("Profil ICC memakai kualitas Draft dan mode Warna.")
    return selected


def lp_args(options):
    return [part for name, value in options.items() for part in ("-o", f"{name}={value}")]


def integer(value, minimum, maximum, label):
    if isinstance(value, bool) or not isinstance(value, (str, int)) or not str(value).isascii() or not str(value).isdecimal():
        raise ConsoleError(f"{label} harus berupa bilangan bulat.")
    parsed = int(value)
    if not minimum <= parsed <= maximum:
        raise ConsoleError(f"{label} harus antara {minimum} dan {maximum}.")
    return parsed


def json_form():
    values = request.get_json()
    if not isinstance(values, dict):
        raise ConsoleError("Permintaan tidak valid.")
    return values


def uploaded_pdf():
    document = request.files.get("pdf")
    if not document or not document.filename:
        raise ConsoleError("Pilih satu file PDF.")
    if b"%PDF-" not in document.stream.read(1024):
        raise ConsoleError("File yang dipilih harus berupa PDF.")
    document.stream.seek(0)
    return document


def save_pdf(destination):
    document = uploaded_pdf()
    document.save(destination)
    title = Path(document.filename.replace("\\", "/")).name[:160]
    return title if title and not title.startswith("-") else "Dokumen PDF"


def current_held(spool):
    with tool("held-print.py")["spool_lock"](spool):
        return [
            {"id": path.stem, "uncertain": path.suffix == ".sending"}
            for path in sorted(spool.iterdir())
            if path.suffix in (".held", ".sending") and re.fullmatch(r"[a-f0-9]{32}", path.stem)
        ]


def sane_scanners():
    executable = shutil.which("scanimage")
    scanners = []
    if executable:
        for line in run(executable, "-f", "%d\t%v %m%n", timeout=30).splitlines():
            identifier, separator, label = line.partition("\t")
            if separator and identifier:
                scanners.append({"id": identifier, "label": label, "direct": False})
    return scanners


def scanner_options():
    try:
        driver = tool("br310-usb-scan.py")
        scanners = driver["devices"]()
        error = ""
    except (ImportError, RuntimeError, OSError) as failure:
        scanners = []
        error = str(failure)
    if not scanners:
        try:
            scanners = sane_scanners()
        except ConsoleError as failure:
            error = error or str(failure)
    return {"devices": scanners, "usb_error": error}


def test_sheet(path):
    writer = Canvas(str(path), pagesize=(595.28, 841.89))
    writer.setFont("Helvetica-Bold", 24)
    writer.drawString(44, 772, "Brother DCP-T310")
    writer.setFont("Helvetica", 12)
    writer.drawString(44, 750, "Halaman uji kualitas cetak")
    for index, (name, color) in enumerate(zip(("Sian", "Magenta", "Kuning", "Hitam"),
                                             ((0, .73, .86), (.91, .08, .48), (1, .81, 0), (0, 0, 0)))):
        x = 44 + 128 * index
        writer.setFillColorRGB(*color)
        writer.rect(x, 616, 114, 89, stroke=0, fill=1)
        writer.setFillColorRGB(0, 0, 0)
        writer.drawString(x, 596, name)
    for index in range(32):
        shade = index / 31
        writer.setFillGray(shade)
        writer.rect(44 + index * 15.8, 514, 15.8, 34, stroke=0, fill=1)
    for index, width in enumerate((.25, .5, .75, 1.5)):
        writer.setLineWidth(width)
        writer.line(44, 450 - index * 18, 550, 450 - index * 18)
    writer.save()


def create_app(port, binary=None, spool=None):
    app = Flask(__name__, root_path=str(ROOT / "console"))
    app.config.update(MAX_CONTENT_LENGTH=128 * 1024 * 1024, TRUSTED_HOSTS=["127.0.0.1"], MAX_FORM_PARTS=40)
    token = secrets.token_urlsafe(32)
    origin = f"http://127.0.0.1:{port}"
    if binary is None:
        binary = ROOT / "build" / "br310-status"
        if not binary.is_file():
            binary = INSTALL / "br310-status"
    spool = spool if spool is not None else tool("held-print.py")["default_spool"]()
    scan_lock = threading.Lock()
    scan_cancel = threading.Event()
    app.extensions["br310_scan_lock"] = scan_lock
    app.extensions["br310_scan_cancel"] = scan_cancel

    @app.before_request
    def local_only():
        if request.host != f"127.0.0.1:{port}":
            raise ConsoleError("Buka alamat lokal panel yang ditampilkan di Terminal.", 403)
        if request.path.startswith("/api/"):
            supplied_token = request.headers.get("X-Console-Token", "")
            if not supplied_token.isascii() or not secrets.compare_digest(supplied_token, token):
                raise ConsoleError("Buka ulang panel untuk menyegarkan sesi.", 403)
            supplied_origin = request.headers.get("Origin")
            if supplied_origin and supplied_origin != origin:
                raise ConsoleError("Permintaan hanya diterima dari panel lokal.", 403)

    @app.after_request
    def private_headers(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
        )
        return response

    @app.errorhandler(ConsoleError)
    def console_error(error):
        return jsonify(error=str(error)), error.code

    @app.errorhandler(InvalidTag)
    def invalid_pin(_error):
        return jsonify(error="PIN salah atau file job rusak."), 400

    @app.errorhandler(OSError)
    @app.errorhandler(ValueError)
    @app.errorhandler(PyPdfError)
    def invalid_input(error):
        return jsonify(error=str(error)[:600]), 400

    @app.errorhandler(HTTPException)
    def http_error(error):
        message = "Ukuran unggahan maksimal 128 MB." if error.code == 413 else error.description
        return jsonify(error=message), error.code

    @app.get("/")
    def index():
        return render_template("index.html", token=token)

    @app.get("/api/state")
    def state():
        entries = queues(binary)
        names = {entry["name"] for entry in entries}
        queue = request.args.get("queue")
        if queue not in names:
            queue = entries[0]["name"] if entries else None
        if not queue:
            return jsonify(queues=entries, selected=None, options={}, status=None, jobs=[])
        jobs = json.loads(run(binary, "--jobs", queue))
        return jsonify(queues=entries, selected=queue, options=queue_options(binary, queue),
                       status=json.loads(run(binary, queue, "--json")), jobs=jobs)

    @app.post("/api/queue")
    def queue_action():
        values = json_form()
        queue = require_queue(binary, values.get("queue"))
        action = values.get("action")
        command = {"pause": "cupsdisable", "resume": "cupsenable"}.get(action) if isinstance(action, str) else None
        if not command:
            raise ConsoleError("Aksi antrean tidak dikenal.")
        run(command, queue)
        return jsonify(message="Antrean diperbarui.")

    @app.post("/api/job")
    def job_action():
        values = json_form()
        queue = require_queue(binary, values.get("queue"))
        identifier = integer(values.get("id"), 1, 2**31 - 1, "ID job")
        jobs = json.loads(run(binary, "--jobs", queue))
        job = next((entry for entry in jobs if entry["id"] == identifier), None)
        if job is None:
            raise ConsoleError("Job ini sudah tidak tercatat pada antrean.", 404)
        target = f"{queue}-{identifier}"
        action = values.get("action")
        status = job["state"]
        if action == "cancel" and status not in FINISHED:
            run("cancel", target)
        elif action == "priority" and status in {"pending", "pending-held"}:
            priority = integer(values.get("priority"), 1, 100, "Prioritas")
            run("lp", "-i", target, "-q", str(priority))
        elif (
            (action == "hold" and status == "pending")
            or (action == "resume" and status == "pending-held")
            or (action == "restart" and status in FINISHED)
        ):
            run("lp", "-i", target, "-H", action)
        else:
            raise ConsoleError("Aksi ini tidak tersedia pada status job saat ini.", 409)
        return jsonify(message="Job diperbarui.")

    @app.post("/api/defaults")
    def defaults():
        values = json_form()
        queue = require_queue(binary, values.get("queue"))
        options = print_options(values, queue_options(binary, queue))
        if not options:
            raise ConsoleError("Antrean ini tidak menyediakan pilihan driver.")
        run("lpoptions", "-p", queue, *lp_args(options))
        saved = queue_options(binary, queue)
        if any(saved.get(name, {}).get("selected") != value for name, value in options.items()):
            raise ConsoleError("CUPS belum menyimpan pilihan akun ini. Periksa izin pengaturan cetak.", 409)
        return jsonify(message="Default cetak akun ini disimpan.")

    @app.post("/api/quota")
    def quota():
        values = json_form()
        queue = require_queue(binary, values.get("queue"))
        pages = integer(values.get("pages"), 0, 2**31 - 1, "Batas halaman")
        hours = integer(values.get("hours"), 1, (2**31 - 1) // 3600, "Periode dalam jam")
        run("lpadmin", "-p", queue, "-o", f"job-page-limit={pages}", "-o", f"job-quota-period={hours * 3600}")
        return jsonify(message="Kuota halaman antrean diperbarui.")

    @app.post("/api/document")
    def document():
        form = request.form
        action = form.get("action", "")
        if action not in {"print", "download"}:
            raise ConsoleError("Pilih cetak atau unduh PDF.")
        queue = None
        if action == "print":
            queue = require_queue(binary, form.get("queue"))
            options = print_options(form, queue_options(binary, queue))
        else:
            options = {key: form[key] for key, choices in OPTIONS.items() if form.get(key) in choices}
        layout = form.get("layout", "fit")
        side = form.get("side", "both")
        if layout not in {"fit", "n-up", "booklet", "poster"} or side not in {"both", "front", "back"}:
            raise ConsoleError("Tata letak atau sisi cetak tidak valid.")
        n_up = integer(form.get("n_up", "2"), 2, 16, "N-up") if layout == "n-up" else 2
        if n_up not in {2, 4, 6, 9, 16}:
            raise ConsoleError("Pilih jumlah halaman N-up yang tersedia.")
        scale = float(form.get("scale", "100")) if layout == "poster" else 100
        if not math.isfinite(scale) or scale <= 0:
            raise ConsoleError("Gunakan skala poster yang positif.")
        label = form.get("label", "").strip()
        if len(label) > 100:
            raise ConsoleError("Watermark khusus maksimal 100 karakter.")
        if action == "download" and not label and options.get("BR310Watermark") in {"Draft", "Confidential"}:
            label = options["BR310Watermark"].upper()
        if label and "BR310Watermark" in options:
            options["BR310Watermark"] = "None"
        with tempfile.TemporaryDirectory(prefix="br310-print-") as folder:
            source = Path(folder) / "source.pdf"
            ready = Path(folder) / "ready.pdf"
            title = save_pdf(source)
            tool("prepare-print.py")["prepare"](SimpleNamespace(
                source=source, output=ready, paper=options.get("PageSize", "A4"), layout=layout, side=side,
                n_up=n_up, margin_mm=6, overlap_mm=6, scale=scale, reverse=form.get("reverse") == "on",
                watermark=label,
            ))
            if action == "download":
                return send_file(ready, as_attachment=True, download_name="siap-cetak.pdf")
            copies = integer(form.get("copies", "1"), 1, 9999, "Salinan")
            hold_args = ["-H", "hold"] if form.get("hold") == "on" else []
            return jsonify(message=run("lp", "-d", queue, "-n", str(copies), "-t", title,
                                       *hold_args, *lp_args(options), ready))

    @app.get("/api/held")
    def held():
        return jsonify(jobs=current_held(spool))

    @app.post("/api/held")
    def hold():
        document = uploaded_pdf()
        identifier = tool("held-print.py")["hold_pdf"](spool, document.stream, request.form.get("pin", ""))
        return jsonify(id=identifier, message="PDF tersimpan dengan PIN.")

    @app.post("/api/held/action")
    def held_action():
        values = json_form()
        identifier = values.get("id")
        if not isinstance(identifier, str) or not re.fullmatch(r"[a-f0-9]{32}", identifier):
            raise ConsoleError("ID job PIN tidak valid.")
        actions = tool("held-print.py")
        action = values.get("action")
        if action == "release":
            queue = require_queue(binary, values.get("queue"))
            pin = values.get("pin", "")
            if not isinstance(pin, str):
                raise ConsoleError("PIN harus berupa teks angka.")
            actions["release"](spool, identifier, queue, pin, retry=values.get("retry") is True)
            return jsonify(message="PDF dikirim ke CUPS.")
        if action == "discard":
            with actions["spool_lock"](spool):
                for suffix in (".held", ".sending"):
                    (spool / (identifier + suffix)).unlink(missing_ok=True)
            return jsonify(message="Salinan tertahan dihapus.")
        raise ConsoleError("Aksi job PIN tidak dikenal.")

    @app.post("/api/test-sheet")
    def print_test():
        values = json_form()
        queue = require_queue(binary, values.get("queue"))
        available = queue_options(binary, queue)
        options = {
            name: value for name, value in {
                "PageSize": "A4", "ColorModel": "RGB", "BR310Watermark": "None",
                "BR310Ink": "Standard", "BR310Profile": "Builtin",
            }.items() if name in available and value in available[name]["choices"]
        }
        quality = values.get("quality")
        if "cupsPrintQuality" in available and not quality:
            choices = available["cupsPrintQuality"]["choices"]
            quality = "Normal" if "Normal" in choices else available["cupsPrintQuality"]["selected"]
        if quality:
            if quality not in available.get("cupsPrintQuality", {}).get("choices", []):
                raise ConsoleError("Kualitas cetak uji tidak tersedia pada antrean ini.")
            options["cupsPrintQuality"] = quality
        with tempfile.TemporaryDirectory(prefix="br310-test-") as folder:
            page = Path(folder) / "uji-cetak.pdf"
            test_sheet(page)
            return jsonify(message=run("lp", "-d", queue, "-n", "1", "-t", "Uji cetak DCP-T310",
                                       *lp_args(options), page))

    @app.get("/api/usb")
    def usb():
        return jsonify(message=run(binary, "--usb"))

    @app.get("/api/scanners")
    def scanners():
        return jsonify(scanner_options())

    @app.post("/api/scanners")
    def scan():
        values = json_form()
        device = values.get("device")
        if not isinstance(device, str) or not device:
            raise ConsoleError("Pilih pemindai yang terdeteksi.")
        dpi = integer(values.get("dpi", "300"), 1, 19200, "Resolusi")
        mode = values.get("mode", "color")
        paper = values.get("paper", "A4")
        output = values.get("format", "png")
        if output not in ("png", "pdf") or mode not in ("color", "gray") or not isinstance(paper, str):
            raise ConsoleError("Pilih ukuran, warna, dan format pemindaian yang tersedia.")
        if not scan_lock.acquire(blocking=False):
            raise ConsoleError("Satu pemindaian sedang berlangsung.", 409)
        scan_cancel.clear()
        try:
            with tempfile.TemporaryDirectory(prefix="br310-scan-") as folder:
                path = Path(folder) / "scan.png"
                if device.startswith("usb:04f9:040f:"):
                    try:
                        driver = tool("br310-usb-scan.py")
                        image = driver["acquire"](device, paper, dpi, scan_cancel.is_set)
                    except (RuntimeError, OSError, ImportError) as error:
                        raise ConsoleError(str(error), 409) from error
                    if mode == "gray":
                        image = image.convert("L")
                    image.save(path, dpi=(dpi, dpi))
                else:
                    if not any(scanner["id"] == device for scanner in sane_scanners()):
                        raise ConsoleError("Pilih pemindai yang terdeteksi.")
                    try:
                        tool("scan.py")["save_scan"](device, path, dpi, None)
                    except subprocess.CalledProcessError as error:
                        raise ConsoleError("Backend SANE tidak dapat mengambil gambar.", 409) from error
                if output == "pdf":
                    pdf = Path(folder) / "scan.pdf"
                    with Image.open(path) as scanned:
                        scanned.convert("RGB").save(pdf, resolution=dpi)
                    path = pdf
                return send_file(path, as_attachment=True, download_name=f"hasil-scan.{output}")
        finally:
            scan_lock.release()

    @app.post("/api/scanners/cancel")
    def cancel_scan():
        scan_cancel.set()
        return jsonify(message="Menghentikan pemindaian…")

    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--open", action="store_true", help="Open the console in your browser.")
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("Use a local port between 1024 and 65535.")
    app = create_app(args.port)
    server = make_server("127.0.0.1", args.port, app, threaded=True)
    address = f"http://127.0.0.1:{args.port}/"
    print(f"Pusat Cetak DCP-T310 · {address}", flush=True)
    if args.open:
        threading.Thread(target=webbrowser.open, args=(address,), daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Use a scanner exposed by SANE or open the macOS scanner interface."""

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def save_scan(device, output, dpi, mode):
    arguments = ["scanimage", "--device-name", device, "--format=png", "--resolution", str(dpi)]
    if mode:
        arguments.extend(["--mode", mode])
    with tempfile.NamedTemporaryFile(dir=output.parent, prefix=".br310-scan-") as temporary:
        subprocess.run(arguments, stdout=temporary, check=True)
        temporary.seek(0)
        if temporary.read(8) != b"\x89PNG\r\n\x1a\n":
            raise ValueError("The scanner backend did not return a PNG image.")
        os.link(temporary.name, output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    command = parser.add_subparsers(dest="command", required=True)
    command.add_parser("list", help="List devices recognized by the installed SANE backends.")
    command.add_parser("image-capture", help="Open Apple's Image Capture on macOS.")
    save = command.add_parser("save", help="Acquire one PNG from a listed SANE device.")
    save.add_argument("device")
    save.add_argument("output", type=Path)
    save.add_argument("--dpi", type=int, default=300)
    save.add_argument("--mode", help="A color mode advertised by that SANE device.")
    args = parser.parse_args()
    try:
        if args.command == "image-capture":
            if sys.platform != "darwin":
                raise ValueError("Image Capture is provided by macOS.")
            subprocess.run(["open", "-a", "Image Capture"], check=True)
        elif args.command == "list":
            subprocess.run(["scanimage", "-L"], check=True)
        else:
            if args.dpi <= 0:
                raise ValueError("Use a positive scan resolution advertised by the device.")
            save_scan(args.device, args.output, args.dpi, args.mode)
    except FileNotFoundError as error:
        if error.filename == "scanimage":
            parser.exit(1, "scan: install SANE and a scanner backend that recognizes the device.\n")
        parser.exit(1, f"scan: {error}\n")
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"scan: {error}\n")


if __name__ == "__main__":
    main()

"""Assemble and archive the Apple Silicon application bundle."""

import argparse
import hashlib
import plistlib
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
TITLE = "Pusat Cetak DCP-T310"
RUNTIME = "cpython-3.12.16+20261201-aarch64-apple-darwin-install_only_stripped.tar.gz"
RUNTIME_URL = "https://github.com/astral-sh/python-build-standalone/releases/download/20261201/" + RUNTIME
RUNTIME_SHA256 = "36a3944fac60849b70a557f7b3ae6bbe71ffd8776a903b836e9517067de83f65"


def require_arm64(path, kind=2):
    with path.open("rb") as stream:
        magic, cpu, _, file_type = struct.unpack("<4I", stream.read(16))
    if (magic, cpu, file_type) != (0xFEEDFACF, 0x0100000C, kind):
        raise ValueError(f"Unexpected arm64 Mach-O type: {path}")


def verify_runtime(path):
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != RUNTIME_SHA256:
            raise ValueError("The macOS runtime archive failed SHA-256 verification.")


def runtime_archive(cache):
    archive = cache / RUNTIME
    if archive.is_file():
        verify_runtime(archive)
        return archive
    with tempfile.TemporaryDirectory(dir=cache) as staging:
        downloaded = Path(staging) / RUNTIME
        with urllib.request.urlopen(RUNTIME_URL, timeout=60) as response, downloaded.open("wb") as file:
            shutil.copyfileobj(response, file)
        verify_runtime(downloaded)
        downloaded.replace(archive)
    return archive


def build(contents, args, archive):
    executables = contents / "MacOS"
    executables.mkdir(parents=True)
    resources = contents / "Resources"
    resources.mkdir()
    shutil.copy2(args.launcher, executables / "PusatCetak")
    shutil.copy2(args.status, resources / "br310-status")
    shutil.copy2(args.webkit_blocks, resources / "webkit-blocks.dylib")
    for filename in ("launch.py", "PusatCetak.icns", "LICENSE-libusb.txt"):
        shutil.copy2(ROOT / "macos" / filename, resources)
    for folder in ("console", "tools"):
        shutil.copytree(ROOT / folder, resources / "project" / folder, ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("README.md", "docs/usb-scan.md"):
        shutil.copy2(ROOT / name, resources / Path(name).name)

    with tarfile.open(archive) as source:
        source.extractall(resources, filter="data")
    python = resources / "python"
    require_arm64(python / "bin/python3.12")
    target = python / "lib/python3.12/site-packages"
    requirements = ROOT / "macos/requirements.txt"
    subprocess.run([
        sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-cache-dir",
        "--no-compile", "--only-binary=:all:", "--platform", "macosx_12_0_arm64",
        "--platform", "macosx_10_13_universal2", "--python-version", "312", "--abi", "cp312",
        "--implementation", "cp", "--target", str(target), "-r", str(requirements),
    ], check=True)

    # The bundled runtime has no package manager or Python entry points that the app needs to expose.
    for package in ("pip", "ensurepip"):
        for folder in (python / "lib/python3.12", target):
            for path in folder.glob(package + "*"):
                if path.is_dir():
                    shutil.rmtree(path)
    for executable in (python / "bin").iterdir():
        if executable.name != "python3.12":
            executable.unlink()
    with (contents / "Info.plist").open("wb") as file:
        plistlib.dump({
            "CFBundleName": TITLE,
            "CFBundleDisplayName": TITLE,
            "CFBundleIdentifier": "io.github.dailylearnerd.dcpt310",
            "CFBundleExecutable": "PusatCetak",
            "CFBundleIconFile": "PusatCetak.icns",
            "CFBundleInfoDictionaryVersion": "6.0",
            "CFBundlePackageType": "APPL",
            "CFBundleShortVersionString": "0.4.0",
            "CFBundleVersion": "4",
            "LSApplicationCategoryType": "public.app-category.productivity",
            "LSMinimumSystemVersion": "12.0",
            "NSHighResolutionCapable": True,
            "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
        }, file)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--launcher", required=True, type=Path)
    parser.add_argument("--status", required=True, type=Path)
    parser.add_argument("--webkit-blocks", required=True, type=Path)
    parser.add_argument("--runtime", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / "build")
    args = parser.parse_args()
    require_arm64(args.launcher)
    require_arm64(args.status)
    require_arm64(args.webkit_blocks, kind=6)
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    cache = output / "macos-assets"
    cache.mkdir(exist_ok=True)
    archive = args.runtime or runtime_archive(cache)
    if args.runtime:
        verify_runtime(archive)
    with tempfile.TemporaryDirectory(dir=output, prefix=".macos-") as staging:
        folder = Path(staging)
        bundle = folder / (TITLE + ".app")
        build(bundle / "Contents", args, archive)
        zip_path = folder / (TITLE + "-arm64.zip")
        if sys.platform == "darwin":
            subprocess.run(["codesign", "--force", "--deep", "--sign", "-", bundle], check=True)
            subprocess.run(["codesign", "--verify", "--deep", "--strict", bundle], check=True)
            subprocess.run(["ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", bundle, zip_path], check=True)
        else:
            subprocess.run(["zip", "-qry", zip_path, bundle.name], cwd=folder, check=True)
        destination = output / bundle.name
        if destination.is_dir() and not destination.is_symlink():
            shutil.rmtree(destination)
        bundle.replace(destination)
        zip_path.replace(output / zip_path.name)
    print(output / zip_path.name)


if __name__ == "__main__":
    main()

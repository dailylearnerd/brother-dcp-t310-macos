"""Acquire one flatbed image over the DCP-T310's dedicated scan interface."""

import time
from contextlib import suppress

import libusb_package
import usb.core
import usb.util
from PIL import Image


VENDOR, PRODUCT = 0x04F9, 0x040F
INTERFACE, BULK_IN, BULK_OUT = 1, 0x84, 0x03
SESSION_READY = b"\x05\x10\x01\x02\x00"
RESOLUTIONS = (150, 300, 600)
# Usable scan area is at most 213.9 × 295 mm on the flatbed.
AREAS = {"A4": (210, 295), "Letter": (213.9, 279.4), "A5": (148, 210)}
CHANNELS = {0x04: "Cr", 0x08: "Y", 0x0C: "Cb", 0x10: "RGB", 0x14: "BGR"}


class ScanError(RuntimeError):
    pass


def attached_devices():
    backend = libusb_package.get_libusb1_backend()
    if backend is None:
        raise ScanError("Pustaka USB pemindai tidak dapat dimuat.")
    return usb.core.find(find_all=True, idVendor=VENDOR, idProduct=PRODUCT, backend=backend)


def device_id(device):
    return f"usb:04f9:040f:{device.bus}:{device.address}"


def devices():
    return [{"id": device_id(device), "label": "Brother DCP-T310 (USB langsung)", "direct": True}
            for device in attached_devices()]


def scan_window(paper, dpi):
    if dpi not in RESOLUTIONS or paper not in AREAS:
        raise ScanError("Pilih 150, 300, atau 600 dpi dan ukuran A4, Letter, atau A5.")
    width_mm, height_mm = AREAS[paper]
    width = int(width_mm * dpi / 25.4) // 16 * 16
    return width, int(height_mm * dpi / 25.4)


def scan_command(dpi, width, height):
    return (
        f"\x1bX\nR={dpi},{dpi}\nM=CGRAY\nC=NONE\nB=50\nN=50\n"
        f"A=0,0,{width},{height}\nD=SIN\n"
    ).encode("ascii") + b"\x80"


class Raster:
    def __init__(self, width, height):
        self.width = width
        self.height = height
        self.pending = bytearray()
        self.planes = {name: bytearray() for name in CHANNELS.values()}

    def feed(self, block):
        self.pending.extend(block)
        index = 0
        while index < len(self.pending):
            header = self.pending[index]
            if header >= 0x80:
                index += 1
                continue
            if index + 3 > len(self.pending):
                break
            length_at = index + 3 + int.from_bytes(self.pending[index + 1:index + 3], "little")
            if length_at + 2 > len(self.pending):
                break
            payload_at = length_at + 2
            payload_end = payload_at + int.from_bytes(self.pending[length_at:payload_at], "little")
            if payload_end > len(self.pending):
                break
            channel = CHANNELS.get(header & 0x1C)
            if channel and payload_end > payload_at:
                if (header & 0x03) == 2:
                    raise ScanError("Pemindai mengirim raster terkompresi yang belum didukung.")
                pixels = self.planes[channel]
                pixels.extend(self.pending[payload_at:payload_end])
                stride = self.width * (3 if channel in ("RGB", "BGR") else 1)
                if len(pixels) > stride * (self.height + 16):
                    raise ScanError("Ukuran raster dari pemindai melebihi area yang diminta.")
            index = payload_end
        del self.pending[:index]

    def has_pixels(self):
        return any(self.planes.values())

    def image(self):
        if self.pending:
            raise ScanError("Pemindai mengakhiri transfer di tengah paket gambar.")
        packed = "RGB" if self.planes["RGB"] else "BGR" if self.planes["BGR"] else None
        channels = (packed,) if packed else ("Y", "Cb", "Cr")
        stride = self.width * (3 if packed else 1)
        sizes = {len(self.planes[channel]) for channel in channels}
        expected = min(sizes)
        rows = min(expected // stride, self.height)
        # Scanner firmware may round the bottom of the scan window to a stripe.
        if not rows or rows < self.height - 16 or len(sizes) != 1 or expected % stride:
            raise ScanError("Gambar yang diterima belum lengkap. Pindai ulang untuk menyimpan halaman penuh.")
        size = (self.width, rows)
        if packed:
            pixels = self.planes[packed]
            return Image.frombytes("RGB", size, bytes(pixels[:rows * stride]), "raw", packed)
        planes = [Image.frombytes("L", size, bytes(self.planes[channel][:rows * stride])) for channel in channels]
        return Image.merge("YCbCr", planes).convert("RGB")


def read_raster(device, width, height, canceled):
    raster = Raster(width, height)
    started = last_data = time.monotonic()
    while time.monotonic() - started < 240:
        if canceled():
            raise ScanError("Pemindaian dibatalkan.")
        try:
            block = device.read(BULK_IN, 128 * 1024, timeout=1000)
        except usb.core.USBTimeoutError:
            block = b""
        if block:
            raster.feed(block)
            last_data = time.monotonic()
            continue
        idle = time.monotonic() - last_data
        if raster.has_pixels() and idle >= 4:
            return raster.image()
        if not raster.has_pixels() and idle >= 22:
            raise ScanError("Pemindai belum mengirim gambar. Periksa status di LCD printer.")
        time.sleep(0.025)
    raise ScanError("Waktu baca pemindai habis sebelum gambar lengkap diterima.")


def acquire(identifier, paper, dpi, canceled):
    width, height = scan_window(paper, dpi)
    device = next((device for device in attached_devices() if device_id(device) == identifier), None)
    if device is None:
        raise ScanError("DCP-T310 belum terhubung lewat USB. Nyalakan printer dan pilih Cari pemindai.")
    claimed = opened = started = False
    try:
        active = device.get_active_configuration()
        interface = usb.util.find_descriptor(active, bInterfaceNumber=INTERFACE, bAlternateSetting=0)
        endpoints = set()
        if interface is not None and interface.bInterfaceClass != 7:
            endpoints = {ep.bEndpointAddress for ep in interface
                         if usb.util.endpoint_type(ep.bmAttributes) == usb.util.ENDPOINT_TYPE_BULK}
        if not {BULK_IN, BULK_OUT}.issubset(endpoints):
            raise ScanError("Jalur USB pemindai DCP-T310 belum tersedia.")

        usb.util.claim_interface(device, INTERFACE)
        claimed = True
        response = bytes(device.ctrl_transfer(0xC0, 1, 2, 0, 5, timeout=3500))
        opened = True
        if response != SESSION_READY:
            raise ScanError("Pemindai USB belum siap. Periksa LCD printer dan coba lagi setelah printer siap.")
        if canceled():
            raise ScanError("Pemindaian dibatalkan.")
        command = scan_command(dpi, width, height)
        started = True
        if device.write(BULK_OUT, command, timeout=3500) != len(command):
            raise ScanError("Perintah pemindaian tidak terkirim lengkap.")
        image = read_raster(device, width, height, canceled)
        started = False
        return image
    except usb.core.USBError as error:
        raise ScanError(f"Gagal membuka atau membaca pemindai USB. Periksa kabel dan LCD. ({error})") from error
    finally:
        if started:
            with suppress(usb.core.USBError):
                device.write(BULK_OUT, b"\x1bR", timeout=1500)
        if opened:
            with suppress(usb.core.USBError):
                device.ctrl_transfer(0xC0, 2, 2, 0, 5, timeout=1500)
        if claimed:
            with suppress(usb.core.USBError):
                usb.util.release_interface(device, INTERFACE)
        with suppress(usb.core.USBError):
            usb.util.dispose_resources(device)

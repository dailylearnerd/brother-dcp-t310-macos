# Pemindaian USB Brother DCP-T310

Nyalakan DCP-T310 dan sambungkan ke Mac. Letakkan satu halaman menghadap ke
bawah di sudut kiri atas kaca. Dari **Pindai**, pilih **Brother DCP-T310
(USB langsung)**, area kaca, resolusi, dan format. Mulai dengan 300 dpi
untuk dokumen biasa. Jendela simpan muncul ketika gambar sudah diterima.

- A4, Letter, dan A5 tersedia. Lebar piksel dibulatkan ke kelipatan 16 sesuai
  format transfer. Area yang dipindai dibatasi oleh bidang efektif kaca
  hingga 213,9 × 295 mm. [Panduan Brother, hlm. 226](https://support.brother.com/g/s/id/htmldoc/mfc/cv_dcp310/idn/manual/index.html)
- Gambar RGB atau grayscale dapat disimpan sebagai PNG atau PDF satu halaman.
  Resolusi yang tersedia untuk USB langsung adalah 150, 300, dan 600 dpi.
- `brscan4` 0.4.11 mencatat identitas USB `04f9:040f` serta endpoint IN `0x84`
  dan OUT `0x03` di `models4/ext_20.ini`. Implementasi memeriksa interface
  pemindai `1` beserta endpointnya, membuka sesi, meminta raster, dan
  melepaskan sesi ketika selesai atau dibatalkan. Interface untuk antrean
  cetak tetap dikelola CUPS. [Referensi paket Linux](https://github.com/LHunti/ha-brother-scanner/tree/main/brother_scanner)
- Pembingkaian raster BRSCAN4 mengikuti referensi keluarga Brother. Verifikasi
  mencakup penggabungan paket dan kanal, pembatalan, serta hasil PNG dan PDF
  pada perangkat simulasi. Pengujian mekanik dan kualitas gambar memerlukan
  unit DCP-T310. [Referensi protokol BRSCAN4](https://github.com/tvminh19/brother-dcp-l2520d-scanner/blob/b872c16f951b45d2ff485966342ba7252c2e5fdb/scanner.py)

Paket `.app` memuat `libusb` sebagai pustaka dinamis di dalam `libusb_package`.
Salinan sumber pustaka tersedia dari upstream. [libusb 1.0.30](https://github.com/libusb/libusb/tree/v1.0.30) · [Lisensi](https://github.com/libusb/libusb/blob/v1.0.30/COPYING)

## Lisensi referensi pembingkaian raster

MIT License

Copyright (c) 2026 tvminh19

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

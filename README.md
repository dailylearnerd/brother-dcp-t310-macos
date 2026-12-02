# Driver komunitas Brother DCP-T310 untuk macOS

Driver CUPS untuk Brother DCP-T310 yang terhubung lewat USB ke Mac Apple Silicon.
Antrean **Brother DCP-T310 (BRJPC)** menerima job dari dialog Print macOS.
Filter mendukung A4, Letter, foto 4 × 6 inci dengan margin, warna dan grayscale,
serta beberapa halaman dan salinan yang disusun CUPS.

**Normal** dan **Photo** memakai BRJPC 600 dpi. **Draft** untuk A4 dan Letter
memakai BRHBP dengan pemisahan tinta CMYK dan halftoning di komputer.
Pengujian awal di Mac M4 dengan macOS 27.2.1 berhasil menambahkan printer dan
mencetak lewat USB. Mode dan ukuran tambahan versi ini masih perlu diuji
di printer fisik.

## Build dan pasang di Mac

Siapkan Command Line Tools untuk Xcode, Homebrew, dan Python 3. Jalankan dari
folder repo.

```sh
brew install jpeg-turbo little-cms2 libusb
make test && make install
```

Build macOS menghasilkan filter `arm64` dan alat status CUPS/USB.
`make test` bisa dijalankan tanpa printer. `make install` memeriksa arsitektur
dan tanda tangan lokal sebelum menyalin program dan PPD ke `/Library/Printers`.

1. Sambungkan dan nyalakan DCP-T310 lewat USB.
2. Buka **System Settings → Printers & Scanners → Add Printer**, lalu pilih perangkat USB Brother.
3. Di **Use → Select Software**, pilih **Brother DCP-T310 (BRJPC)**. Kamu juga bisa memilih **Use → Other…** lalu membuka file `ppd/Brother-DCP-T310-BRJPC.ppd` dari folder proyek. PPD menunjuk ke filter yang dipasang oleh `make install`. Klik **Add**.
4. Buka dokumen A4 portrait di Preview. Cetak satu salinan lewat **⌘P**, lalu periksa teks, margin, dan warna pada kertas. Ulangi dari aplikasi yang ingin kamu pakai.

Jika sudah punya antrean dari versi awal, pasang versi terbaru dan tambahkan
antrean kedua dengan PPD baru untuk mengakses **Draft**, **Letter**, **Photo
4 × 6**, **Ink Save**, **CMYK Color Profile**, dan **Watermark**. Pada antrean
baru, coba satu halaman A4 **Normal** lebih dulu, lalu bandingkan halaman yang
sama dalam mode **Draft**.

## Pusat Cetak DCP-T310

**Pusat Cetak DCP-T310.app** membuka panel berbahasa Indonesia dalam jendela Mac
dan memakai antrean CUPS yang sama dengan dialog **⌘P**. Paket Apple Silicon
membawa runtime, pustaka USB, dan alat statusnya. Untuk mencetak dari aplikasi Mac,
pasang PPD dan filter melalui langkah instalasi driver di atas.

Sambungkan DCP-T310 lewat USB, buka **Pindai**, lalu pilih **Mulai pindai**.
Aplikasi mengakses pemindai langsung dan menyimpan hasil sebagai PNG atau PDF.
Alur ini dapat digunakan tanpa memasang Brother iPrint&Scan, ICA, atau SANE.
Implementasi USB telah diuji dengan perangkat simulasi dan masih memerlukan
uji pada DCP-T310 fisik. [Rincian pemindaian USB](docs/usb-scan.md)

Untuk membuat `.app` dari sumber pada Mac Apple Silicon, jalankan `make app`
dengan Python 3.12 atau lebih baru dan dependensi build di atas. Hasilnya ada
di `build/Pusat Cetak DCP-T310.app` dan `build/Pusat Cetak DCP-T310-arm64.zip`.
Build lokal menggunakan tanda tangan ad hoc. Jika macOS meminta persetujuan
untuk build yang kamu unduh, buka **System Settings → Privacy & Security → Open Anyway**
setelah mencoba membukanya.

### Menjalankan panel dari sumber

Dari folder proyek, jalankan perintah berikut.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-tools.txt
make console
```

Panel terbuka di `http://127.0.0.1:8765/`. Pilih antrean dari daftar. Gunakan
**Antrean** untuk status, job, jeda dan prioritas, **Cetak PDF** untuk
tata letak dan pengaturan driver, **Job PIN** untuk PDF terenkripsi di Mac,
**Pindai** untuk menangkap gambar, atau **Perangkat** untuk halaman uji dan
panduan pesan LCD.
Hentikan panel dengan `Ctrl+C` di Terminal. Pencetakan lewat **⌘P** tetap
tersedia saat panel ditutup.

## Panduan fitur

Panduan berikut mencakup ICC, booklet, N-up, poster, duplex manual, watermark,
antrean CUPS, kuota, PIN di Mac, pemantauan status, integrasi scanner, dan
kemampuan perangkat yang masih memerlukan verifikasi. [Panduan penggunaan](docs/workflows.md)

Untuk melepas prototipe, hapus antreannya dari **Printers & Scanners**, lalu
hapus file instalasinya.

```sh
sudo rm -f /Library/Printers/DCP-T310-BRJPC/rastertobr310
sudo rm -f /Library/Printers/DCP-T310-BRJPC/br310-status
sudo rm -f /Library/Printers/PPDs/Contents/Resources/Brother-DCP-T310-BRJPC.ppd
```

## Uji di Linux

Pada Debian, dependensi build dan uji dapat dipasang dengan perintah berikut.

```sh
sudo apt install build-essential libcups2-dev libcupsimage2-dev libjpeg-dev liblcms2-dev libusb-1.0-0-dev cups-client python3
make test
make check-ppd
```

Uji membaca PPD dengan pustaka CUPS, mengirim raster dengan pilihan yang sama ke
filter, lalu memeriksa job BRJPC, pita BRHBP, dan jumlah titik tinta. Uji cetak
dari dialog macOS sampai ke kertas memerlukan Mac dan printer fisik.

## Referensi

- Format BRJPC, ukuran raster, dan eksperimen cetak pada DCP-T310. [Dokumentasi BRJPC](https://github.com/msshhp/esp32-brother-printserver/blob/main/docs/BRJPC.md)
- Tata letak pita, pemisahan tinta, dan halftoning Draft pada DCP-T310. [Dokumentasi BRHBP](https://github.com/msshhp/esp32-brother-printserver/blob/main/docs/BRHBP.md)
- Contoh integrasi filter CUPS di macOS pada Brother DCP-T420W. [Catatan kompatibilitas macOS](https://github.com/hwisu/DCP-T420W/blob/main/TECHY_README.md#macos-compatibility)
- Spesifikasi, media, pemeliharaan, dan pesan LCD Brother. [Panduan Pengguna Online](https://support.brother.com/g/s/id/htmldoc/mfc/cv_dcp310/idn/manual/index.html#GUID-47F1B460-CBDF-4AEF-AF25-32BD1B6A56CA_98) · [Panduan Referensi dan manual lainnya](https://support.brother.com/g/b/manualtop.aspx?c=id&lang=en&prod=dcpt310_all)

## Lisensi

Kode proyek yang hak ciptanya dimiliki pengelola dilisensikan untuk tujuan
nonkomersial sesuai ketentuan PolyForm Noncommercial 1.0.0. [Teks lisensi](LICENSE)

Komponen pihak ketiga mengikuti lisensinya masing-masing.
[Pemberitahuan libusb](macos/LICENSE-libusb.txt) · [Pemberitahuan referensi pemindaian](docs/usb-scan.md#lisensi-referensi-pembingkaian-raster)

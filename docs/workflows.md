# Panduan DCP-T310

## Render, tinta, dan ukuran

| Pilihan cetak | Pemrosesan |
| --- | --- |
| Normal dan Photo | Raster 600 × 600 dpi diubah menjadi JPEG BRJPC. Pilihan Photo mengirim mode fotografi Brother. |
| Draft | Raster 300 × 300 dpi dipisah menjadi kanal CMYK. Halftoning menyusun titik tinta BRHBP pada grid 1200 × 300 dpi. |
| Ink Save | Dalam Draft, driver mengurangi jumlah titik. Kecepatan dan densitas cetak tetap perlu diukur di kertas. |
| Watermark | Pilihan Draft dan Confidential membubuhkan teks pada setiap sisi yang dirender oleh filter. |
| Media | A4 dan Letter punya margin sekitar 3 mm. Foto 4 × 6 inci memakai BRJPC Photo dengan margin. |

Untuk kalibrasi warna, gunakan profil ICC keluaran CMYK yang diukur untuk
printer, tinta, dan kertas yang dipakai. Setelah profil dipasang, pilih **Draft**,
**Color**, dan **CMYK Color Profile → Installed CMYK ICC (Draft)** pada antrean
yang memakai PPD terbaru.

```sh
sudo install -d -o root -g wheel -m 0755 /Library/Printers/DCP-T310-BRJPC/Profiles
sudo install -o root -g wheel -m 0644 profil-printer.icc /Library/Printers/DCP-T310-BRJPC/Profiles/Plain-CMYK.icc
```

## Tata letak PDF

Siapkan alat pendamping sekali di folder proyek. Perintah ini juga mendukung
alat PIN di bagian berikutnya.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-tools.txt
make test-tools
```

`fit` memuat PDF berukuran F4, A3+, atau ukuran kustom ke ukuran keluaran yang
dipilih. `poster` membagi dokumen menjadi lembar bertumpang tindih. Dari
dialog Print macOS, **Layout → Pages per Sheet** juga bisa menangani N-up.

```sh
python tools/prepare-print.py masukan.pdf siap-a4.pdf
python tools/prepare-print.py masukan.pdf empat-per-lembar.pdf --layout n-up --n-up 4
python tools/prepare-print.py poster.pdf ubin.pdf --layout poster --overlap-mm 6
python tools/prepare-print.py masukan.pdf bertanda.pdf --watermark 'SALINAN'
```

Untuk booklet duplex manual, cetak sisi depan, lalu masukkan kembali kertas
dan cetak sisi belakang. Gunakan satu lembar bertanda untuk menentukan arah
dan urutan pengumpanan. Tambahkan `--reverse` saat membuat PDF belakang jika
urutan tumpukan terbalik.

```sh
python tools/prepare-print.py buklet.pdf depan.pdf --layout booklet --side front
python tools/prepare-print.py buklet.pdf belakang.pdf --layout booklet --side back
```

Untuk dokumen biasa, hilangkan `--layout booklet` agar sisi depan dan belakang
berasal dari halaman ganjil dan genap.

## Antrean CUPS

macOS menyimpan job di spool CUPS. Filter membaca raster per halaman dan
mengalirkan hasilnya ke backend USB. Gunakan **Print Center** untuk menjeda
antrean, melanjutkan, atau membatalkan job. Gunakan nama antrean yang ditampilkan
oleh `lpstat -p`, misalnya `Brother_DCP_T310`.

```sh
lpstat -p
QUEUE=Brother_DCP_T310
lp -d "$QUEUE" -n 2 -q 60 -H hold dokumen.pdf
lpstat -o "$QUEUE"
```

Ganti nilai `JOB` dengan ID yang dikembalikan oleh `lp`. Prioritas CUPS berada
dalam rentang 1–100. Untuk job gagal yang datanya masih disimpan oleh server,
`lp -i "$JOB" -H restart` mengulang job. Pengiriman ulang PDF menjadi pilihan
ketika spool job sudah dibersihkan.

```sh
JOB=Brother_DCP_T310-17
lp -i "$JOB" -q 80
lp -i "$JOB" -H resume
cancel "$JOB"
```

Administrator CUPS dapat menetapkan kuota per pengguna pada satu antrean.
Contoh ini memberi setiap pengguna batas 40 halaman per 86.400 detik.

```sh
sudo lpadmin -p "$QUEUE" -o job-quota-period=86400 -o job-page-limit=40
```

## Pelepasan dengan PIN di komputer

`hold` menyimpan PDF terenkripsi di direktori pribadi pengguna. `release`
memverifikasi PIN dan isi file, lalu mengirim PDF ke spool CUPS. PIN dimasukkan
di Terminal. CUPS menangani akses dan antrean sesudah penerimaan job.

```sh
python tools/held-print.py hold dokumen.pdf
python tools/held-print.py list
python tools/held-print.py release ID_JOB --queue "$QUEUE"
```

Jika pengiriman terputus, status job meminta pemeriksaan di Print Center.
Gunakan `--retry-confirmed` setelah memastikan CUPS belum menerima job
sebelumnya. `discard ID_JOB` menghapus salinan lokal yang tertahan.

## Status USB dan antrean

```sh
/Library/Printers/DCP-T310-BRJPC/br310-status "$QUEUE" --watch
/Library/Printers/DCP-T310-BRJPC/br310-status --usb
```

Pemantauan CUPS membaca status antrean, jumlah job, alasan gangguan, dan level
tinta yang dilaporkan backend. Perintah USB secara langsung meminta status
kelas printer DCP-T310 `04f9:040f` untuk kertas habis, kondisi selected, dan
bit kesalahan umum. Jalankan di antara job cetak apabila macOS memberikan
akses eksklusif ke CUPS.

## Scanner dan pemeliharaan

Di **Pindai** pada Pusat Cetak, pilih **Brother DCP-T310 (USB langsung)**,
ukuran, dan resolusi. Hasilnya bisa disimpan sebagai PNG atau PDF satu halaman.
Jika perangkat USB belum terdeteksi, panel dapat menampilkan scanner yang
dilaporkan `scanimage` dari SANE jika tersedia. Dari Terminal, gunakan nama
perangkat hasil `list`. [Rincian pemindaian USB](usb-scan.md)

```sh
python3 tools/scan.py list
python3 tools/scan.py save 'NAMA_PERANGKAT_DARI_LIST' hasil.png --dpi 300
```

Menu **Perangkat** menyediakan halaman uji A4 dari CUPS. Untuk mencetak pola
nosel bawaan, gunakan **Menu → Maintenance → ImproveQuality → Check Quality**
di perangkat. Panduan di panel browser juga mencakup tiga tingkat pembersihan,
alignment, koreksi pengumpanan, slot manual, dan fotokopi. **Pesan LCD**
menjelaskan cara menangani kode yang kamu pilih setelah membacanya di printer.
Untuk tinta, manual meminta pemeriksaan langsung melalui jendela tangki.

## Kemampuan DCP-T310 menurut manual Brother

Nomor halaman di bawah mengikuti nomor yang tercetak di kedua PDF.
[Panduan Pengguna Online](https://support.brother.com/g/s/id/htmldoc/mfc/cv_dcp310/idn/manual/index.html) · [Panduan Referensi](https://support.brother.com/g/b/manualtop.aspx?c=id&lang=en&prod=dcpt310_all)

| Bagian | DCP-T310 dan cakupan proyek |
| --- | --- |
| Media dan margin | Manual online hlm. 41, 51, 224 dan 227 mencantumkan margin lembar biasa 3 mm, lebar cetak A4 hingga 204 mm atau 210 mm untuk borderless, dan media seperti Legal, Folio 215,9 × 330,2 mm di wilayah tertentu, A5, A6, foto dan amplop. PPD proyek menawarkan A4, Letter, dan foto 4 × 6 inci dengan margin. Mode fisik lain, termasuk borderless, memerlukan kode media dan raster yang terverifikasi. PDF F4, A3+, dan ukuran kustom bisa dipaskan atau dibagi ke lembar yang tersedia. |
| Jalur kertas dan duplex | Manual online hlm. 33–36, 224, dan 227 mendeskripsikan baki utama hingga 150 lembar kertas 80 gsm dan slot satu lembar yang dipilih otomatis saat diisi. Duplex otomatis tercantum untuk MFC-T910DW. Pada DCP-T310, gunakan sisi depan dan belakang PDF secara terpisah. |
| Warna dan resolusi | Manual online hlm. 226 mencantumkan 1200 × 6000 dpi untuk DCP-T310 di Windows. Proyek menerapkan BRJPC 600 dpi untuk Normal dan Photo serta BRHBP 300 dpi dengan grid titik 1200 × 300 untuk Draft. Ink Save dan profil ICC CMYK terukur tersedia pada Draft. Kontrol jenis media, lintasan dua arah, dan jeda pengeringan dari komputer memerlukan data protokol tambahan. |
| Perawatan dan status | Manual online hlm. 61–66, 87–91, 140–143, 147, 151, 161–162, 165, 171–173 mendokumentasikan pesan LCD, pemeliharaan dan pengisian tinta. **ReduceSmudging** dan **Slow Drying** di LCD berlaku untuk operasi dari mesin seperti fotokopi. Brother mendokumentasikan pembersihan jarak jauh dan status melalui utilitas Brother lama di Mac. Proyek membaca atribut CUPS dan status kelas USB. Untuk tindakan firmware, panduan menuntun pengguna lewat LCD. |
| Pemindaian dan fotokopi | Manual online hlm. 58 dan 224–227 mendeskripsikan pemindai kaca berwarna, batas dokumen 215,9 × 297 mm, serta pemindaian optik hingga 1200 × 2400 dpi. Panduan Referensi hlm. 10–12 mendokumentasikan tombol fotokopi dan alur Scan to PC dengan Brother iPrint&Scan di Mac. Pusat Cetak memakai jalur USB sendiri untuk scan dari komputer pada 150, 300, atau 600 dpi. |
| Akses dan antrean | Spool, prioritas, penundaan dan kuota ditangani CUPS. PIN memverifikasi PDF terenkripsi di Mac sebelum CUPS menerima job. DCP-T310 terhubung melalui USB dan penahanan PIN berlangsung di komputer. |

Referensi untuk pemeriksaan kemampuan perangkat dan antrean.

- Paket Linux DCP-T310 dan nama filter vendor. [Paket Brother](https://support.brother.com/g/b/downloadtop.aspx?c=id&lang=en&prod=dcpt310_all) · [Referensi paket CUPS](https://github.com/ToTyRepository/cups-brother-dcpt310)
- Format dan kode mode cetak yang digunakan driver ini. [BRJPC](https://github.com/msshhp/esp32-brother-printserver/blob/main/docs/BRJPC.md) · [BRHBP](https://github.com/msshhp/esp32-brother-printserver/blob/main/docs/BRHBP.md)
- Opsi pengiriman, prioritas, penundaan, dan kuota CUPS. [lp](https://github.com/OpenPrinting/cups/blob/v2.4.10/man/lp.1) · [lpadmin](https://github.com/OpenPrinting/cups/blob/v2.4.10/man/lpadmin.8)

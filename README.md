# KlikStudio - Booking Foto (Streamlit)

Aplikasi administrasi studio foto: data pelanggan, paket, slot jadwal, booking, nota antrean,
hak akses per peran, jejak aktivitas, dasbor & laporan per periode (unduh CSV), serta menu
Uji & Demo untuk memeriksa aplikasi dan menyiapkan alur demo UAS.

## Cara menjalankan (VS Code)
1. Buka folder ini di VS Code, lalu buka terminal.
2. (Opsional) buat virtual env:  python -m venv venv  ->  venv\Scripts\activate  (Windows) / source venv/bin/activate (Mac/Linux)
3. pip install -r requirements.txt
4. streamlit run app.py

Saat dijalankan lokal, database SQLite (`klikstudio_app.db`) dibuat otomatis. Akun pertama yang
diajukan lewat **Ajukan Akun** (database kosong) otomatis menjadi **Owner**; permintaan akun
berikutnya berstatus *Menunggu* sampai disetujui Owner. Slot dan data contoh dibuat otomatis saat
sudah ada akun aktif.

## Peran & hak akses (P12)
- **Owner**: hanya Dasbor & Laporan dan Akses & Jejak — menyetujui pendaftar baru, mengubah peran,
  menghapus akun, dan memantau jejak. Owner tidak membuat transaksi.
- **Kepala**: semua menu operasional (Kelola Studio, Data Pelanggan, Booking, Nota Antrean,
  Dasbor & Laporan, Akses & Jejak, Uji & Demo) termasuk membatalkan/mengoreksi transaksi.
- **Petugas**: Beranda, Booking, dan Nota Antrean saja — tidak bisa membatalkan transaksi,
  mengubah data master, atau membuka laporan/akun.

Pendaftaran mandiri (**Ajukan Akun**) hanya berupa permintaan; akun aktif setelah Owner menyetujui
dan memilih peran (Kepala/Petugas). Owner bisa membuat akun langsung, Kepala hanya bisa membuat
akun Petugas. Menu sidebar menyesuaikan peran secara otomatis; aksi di luar izin ditolak oleh
lapisan database dan dicatat sebagai "Akses ditolak" di **Jejak Aktivitas** (waktu UTC). Setiap
pembuatan/konfirmasi/pembatalan booking, perubahan data master, perubahan akun, dan perubahan sandi
juga tercatat. Setiap pengguna bisa mengubah username, nama tampilan, dan sandinya sendiri lewat
menu **Profil & sandi** di sidebar (username tanpa spasi, mis. `owner_klikstudio`).

## Dasbor & laporan (P13)
Menu **Dasbor & Laporan** menampilkan indikator periode terpilih (total booking, pendapatan booking
Selesai, potensi booking Dikonfirmasi, pembatalan), rekap per paket, tabel transaksi, dan unduhan CSV
(dipisah `;`, UTF-8 BOM agar rapi di Excel). Pendapatan = Σ harga booking berstatus Selesai, sehingga
ringkasan selalu cocok dengan baris transaksi.

## Tes & uji folder bersih (P14)
```bash
python -m unittest discover -s tests -v
```
Mencakup aturan slot/booking/status, hash sandi, izin per peran, jejak audit, rekap laporan, migrasi
database lama, smoke test UI, serta penyiapan data demo. Untuk uji instalasi bersih: salin proyek ke
folder baru tanpa `.db`, jalankan `pip install -r requirements.txt`, lalu `streamlit run app.py`.

Di aplikasi, buka menu **Uji & Demo → Uji Aplikasi** lalu klik *Jalankan Uji Sekarang*. Pemeriksaan
(koneksi database, hash sandi, matriks izin, nota, konsistensi slot, rekap laporan, jejak) tampil
sebagai Lolos/Peringatan/Gagal dan dapat dicatat ke Jejak Aktivitas sebagai bukti hasil uji.

## Deploy dengan Supabase
Untuk penggunaan online, aplikasi memakai PostgreSQL Supabase agar data tersimpan di luar server Streamlit. Tambahkan nilai berikut di Streamlit Cloud pada **App settings → Secrets** (jangan commit nilai rahasia ke GitHub):

```toml
APP_ENV = "production"
DATABASE_URL = "postgresql://..."
ADMIN_USERNAME = "owner_klikstudio"
ADMIN_PASSWORD = "password_admin_minimal_8_karakter"
ADMIN_NAME = "Ziyada"
```

Salin connection string PostgreSQL dari pengaturan database Supabase. Setelah rahasia tersebut
tersedia, aplikasi membuat tabel dan akun awal dari `ADMIN_USERNAME`/`ADMIN_PASSWORD` sebagai
**Owner** (nama tampilan dari `ADMIN_NAME`, opsional). Pendaftaran mandiri di server hanya berupa
permintaan yang harus disetujui Owner, dan data contoh tidak dimasukkan. Database lama (peran
Admin/Kasir) dimigrasikan otomatis: Admin → Kepala, Kasir → Petugas, dan satu akun ditetapkan
menjadi Owner.

## Alur demo UAS (P15)
Menu **Uji & Demo → Siapkan Demo** menampilkan checklist kesiapan demo (akun, paket, slot, booking,
nota, pendapatan, jejak, permintaan akun) dan tombol *Siapkan / Lengkapi Data Demo* yang mengisi
paket, slot, serta tiga booking contoh (Menunggu, Dikonfirmasi, Selesai) secara aman dan idempoten —
tidak menggandakan data bila ditekan ulang. Setelah checklist hijau, jalankan alur demo:

1. Ajukan akun baru dari halaman login, lalu login sebagai Owner dan setujui permintaan itu.
2. Login sebagai Kepala untuk operasional harian.
3. Data master: tambah pelanggan dan paket foto di menu masing-masing.
4. Transaksi: buat slot, lalu catat booking (Simpan & Konfirmasi → nota antrean terbit).
5. Laporan: buka Dasbor & Laporan sebagai Owner/Kepala, pilih periode, unduh CSV.
6. Hak akses: login sebagai Petugas untuk menunjukkan menu terbatas dan penolakan pembatalan
   transaksi, lalu cek Jejak Aktivitas sebagai Owner.
7. Uji: buka Uji & Demo → Uji Aplikasi sebagai Kepala, jalankan uji, lalu catat hasilnya.

## Struktur
- app.py        : tampilan (Streamlit)
- database.py   : database SQLite/PostgreSQL + aturan bisnis (slot, bentrok jadwal, status, nota, izin, audit)
- tests/        : tes aturan bisnis dan smoke test UI
- assets/       : logo KlikStudio (opsional; logo cadangan dipakai jika file tidak tersedia)
- .streamlit/config.toml : tema terang

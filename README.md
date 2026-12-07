# KlikStudio - Booking Foto (Streamlit)

## Cara menjalankan (VS Code)
1. Buka folder ini di VS Code, lalu buka terminal.
2. (Opsional) buat virtual env:  python -m venv venv  ->  venv\Scripts\activate  (Windows) / source venv/bin/activate (Mac/Linux)
3. pip install -r requirements.txt
4. streamlit run app.py

Saat dijalankan lokal, database SQLite (`klikstudio_app.db`) dibuat otomatis. Akun admin lokal pertama dibuat melalui Sign Up.

## Deploy dengan Supabase
Untuk penggunaan online, aplikasi memakai PostgreSQL Supabase agar data tersimpan di luar server Streamlit. Tambahkan nilai berikut di Streamlit Cloud pada **App settings → Secrets** (jangan commit nilai rahasia ke GitHub):

```toml
APP_ENV = "production"
DATABASE_URL = "postgresql://..."
ADMIN_USERNAME = "username_admin"
ADMIN_PASSWORD = "password_admin_minimal_8_karakter"
```

Salin connection string PostgreSQL dari pengaturan database Supabase. Setelah rahasia tersebut tersedia, aplikasi membuat tabel dan akun admin awal secara otomatis. Pendaftaran admin dinonaktifkan saat menggunakan PostgreSQL dan data contoh tidak dimasukkan.

## Struktur
- app.py        : tampilan (Streamlit)
- database.py   : database SQLite + aturan bisnis (slot, bentrok jadwal, status, nota)
- assets/       : logo KlikStudio (opsional; logo cadangan dipakai jika file tidak tersedia)
- .streamlit/config.toml : tema terang

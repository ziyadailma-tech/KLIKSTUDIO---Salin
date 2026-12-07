# -*- coding: utf-8 -*-
"""
KlikStudio - lapisan database & aturan bisnis (SQLite lokal / PostgreSQL hosted).

Berisi 6 entitas sesuai ERD: ADMIN, PELANGGAN, PAKET_FOTO, JADWAL_STUDIO,
BOOKING, dan NOTA_ANTREAN (+ tabel kecil PENGATURAN untuk jam operasional).
File ini TIDAK memakai Streamlit, jadi aturan bisnis bisa diuji terpisah.
"""
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

import psycopg

DB_PATH = Path(__file__).parent / "klikstudio_app.db"
PASSWORD_ITERATIONS = 260_000
DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
INTEGRITY_ERRORS = (sqlite3.IntegrityError, psycopg.IntegrityError)

# ------------------------------------------------------------------ konstanta
STATUS_BOOKING = ["Menunggu", "Dikonfirmasi", "Selesai", "Dibatalkan"]
STATUS_AKTIF = ("Menunggu", "Dikonfirmasi")          # status yang menahan slot
TRANSISI = {                                          # perubahan status yang boleh
    "Menunggu": ["Dikonfirmasi", "Dibatalkan"],
    "Dikonfirmasi": ["Selesai", "Dibatalkan"],
    "Selesai": [],
    "Dibatalkan": [],
}
BULAN = ["Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli",
         "Agustus", "September", "Oktober", "November", "Desember"]
HARI = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"]

PERAN_LIST = ["Owner", "Kepala", "Petugas"]
IZIN_PERAN = {
    "Owner": {"laporan", "akun"},
    "Kepala": {"beranda", "studio", "pelanggan", "booking", "koreksi", "nota", "laporan", "akun", "uji"},
    "Petugas": {"beranda", "booking", "nota"},
}
# Peran yang boleh diberikan tiap aktor saat membuat/mengubah akun.
PERAN_DIBERIKAN = {"Owner": {"Kepala", "Petugas"}, "Kepala": {"Petugas"}}
LABEL_IZIN = {
    "beranda": "Beranda & ringkasan operasional",
    "studio": "Kelola studio (slot & paket)",
    "pelanggan": "Kelola data pelanggan",
    "booking": "Catat & konfirmasi booking",
    "koreksi": "Batalkan / koreksi transaksi",
    "nota": "Lihat & unduh nota",
    "laporan": "Dasbor & laporan",
    "akun": "Kelola akun, persetujuan & jejak",
    "uji": "Uji aplikasi & siapkan demo",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS admin (
    id_admin       INTEGER PRIMARY KEY AUTOINCREMENT,
    username       TEXT NOT NULL UNIQUE,
    password_admin TEXT NOT NULL,
    nama           TEXT,
    role           TEXT NOT NULL DEFAULT 'Petugas',
    status_akun    TEXT NOT NULL DEFAULT 'Menunggu'
                   CHECK (status_akun IN ('Aktif','Menunggu'))
);
CREATE TABLE IF NOT EXISTS pelanggan (
    id_pelanggan   INTEGER PRIMARY KEY AUTOINCREMENT,
    nama_pelanggan TEXT NOT NULL,
    no_telepon     TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS paket_foto (
    id_paket     INTEGER PRIMARY KEY AUTOINCREMENT,
    nama_paket   TEXT NOT NULL,
    durasi_sesi  INTEGER NOT NULL CHECK (durasi_sesi > 0),
    harga        INTEGER NOT NULL CHECK (harga >= 0)
);
CREATE TABLE IF NOT EXISTS jadwal_studio (
    id_jadwal     INTEGER PRIMARY KEY AUTOINCREMENT,
    tanggal       TEXT NOT NULL,
    jam_mulai     TEXT NOT NULL,
    jam_selesai   TEXT NOT NULL,
    status_jadwal TEXT NOT NULL DEFAULT 'Tersedia'
                  CHECK (status_jadwal IN ('Tersedia','Terpesan','Nonaktif')),
    id_admin      INTEGER REFERENCES admin(id_admin)
);
CREATE TABLE IF NOT EXISTS booking (
    id_booking     INTEGER PRIMARY KEY AUTOINCREMENT,
    id_admin       INTEGER NOT NULL REFERENCES admin(id_admin),
    id_pelanggan   INTEGER NOT NULL REFERENCES pelanggan(id_pelanggan),
    id_paket       INTEGER NOT NULL REFERENCES paket_foto(id_paket),
    id_jadwal      INTEGER NOT NULL REFERENCES jadwal_studio(id_jadwal),
    status_booking TEXT NOT NULL DEFAULT 'Menunggu'
                   CHECK (status_booking IN ('Menunggu','Dikonfirmasi','Selesai','Dibatalkan')),
    dibuat_pada    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS nota_antrean (
    id_nota         INTEGER PRIMARY KEY AUTOINCREMENT,
    id_booking      INTEGER NOT NULL UNIQUE REFERENCES booking(id_booking),
    nomor_antrean   INTEGER NOT NULL,
    tanggal_antrean TEXT NOT NULL,
    waktu_terbit    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (tanggal_antrean, nomor_antrean)
);
CREATE TABLE IF NOT EXISTS pengaturan (
    kunci TEXT PRIMARY KEY,
    nilai TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log (
    id_log   INTEGER PRIMARY KEY AUTOINCREMENT,
    waktu    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    id_admin INTEGER,
    username TEXT NOT NULL,
    peran    TEXT NOT NULL,
    aksi     TEXT NOT NULL,
    detail   TEXT
);
"""

BOOKING_SQL = """
SELECT b.id_booking, b.status_booking, b.id_pelanggan, b.id_paket, b.id_jadwal,
       p.nama_pelanggan, p.no_telepon,
       f.nama_paket, f.durasi_sesi, f.harga,
       j.tanggal, j.jam_mulai, j.jam_selesai,
       n.id_nota, n.nomor_antrean, n.tanggal_antrean, n.waktu_terbit
FROM booking b
JOIN pelanggan p     ON p.id_pelanggan = b.id_pelanggan
JOIN paket_foto f    ON f.id_paket     = b.id_paket
JOIN jadwal_studio j ON j.id_jadwal    = b.id_jadwal
LEFT JOIN nota_antrean n ON n.id_booking = b.id_booking
"""


# ------------------------------------------------------------------ util
def to_min(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def to_hhmm(menit: int) -> str:
    return f"{menit // 60:02d}:{menit % 60:02d}"


def fmt_jam(hhmm: str) -> str:
    """'10:00' -> '10.00' (gaya penulisan di presentasi)."""
    return hhmm.replace(":", ".")


def overlap(a1: int, a2: int, b1: int, b2: int) -> bool:
    """Dua rentang bertabrakan jika jam mulai salah satunya < jam selesai yang lain."""
    return a1 < b2 and b1 < a2


def rupiah(n) -> str:
    return "Rp " + f"{int(n):,}".replace(",", ".")


def tgl_id(iso: str) -> str:
    d = datetime.strptime(iso, "%Y-%m-%d").date()
    return f"{d.day} {BULAN[d.month - 1]} {d.year}"


def hari_tgl_id(d: date) -> str:
    return f"{HARI[d.weekday()]}, {d.day} {BULAN[d.month - 1]} {d.year}"


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                                 bytes.fromhex(salt), PASSWORD_ITERATIONS)
    return f"pbkdf2_sha256${PASSWORD_ITERATIONS}${salt}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algoritma, iterasi, salt, expected = stored.split("$", 3)
        if algoritma != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                                     bytes.fromhex(salt), int(iterasi))
        return hmac.compare_digest(digest.hex(), expected)
    except (AttributeError, TypeError, ValueError):
        return False


def autentikasi_admin(username: str, password: str):
    username = (username or "").strip()
    admin = one("SELECT id_admin, username, nama, password_admin, role, status_akun FROM admin "
                "WHERE username=? COLLATE NOCASE", (username,))
    if not admin or not verify_password(password or "", admin["password_admin"]):
        return None
    return {"id_admin": admin["id_admin"], "username": admin["username"],
            "nama": admin["nama"], "peran": admin["role"] or "Petugas",
            "status_akun": admin["status_akun"] or "Aktif"}


def daftar_admin(username: str, password: str, nama: str = ""):
    """Pendaftaran mandiri: akun pertama menjadi Owner; selain itu berstatus Menunggu."""
    username = (username or "").strip()
    password = password or ""
    nama = (nama or "").strip()[:60]
    if not 3 <= len(username) <= 32 or not re.fullmatch(r"[A-Za-z0-9_]+", username):
        return False, "Username harus 3-32 karakter dan hanya boleh berisi huruf, angka, atau underscore."
    if not 8 <= len(password) <= 128:
        return False, "Password harus 8-128 karakter."
    with db() as con:
        if con.execute("SELECT 1 FROM admin WHERE username=? COLLATE NOCASE", (username,)).fetchone():
            return False, "Username sudah terdaftar. Silakan gunakan username lain."
        jumlah = con.execute("SELECT COUNT(*) FROM admin").fetchone()[0]
        peran, status = ("Owner", "Aktif") if jumlah == 0 else ("Petugas", "Menunggu")
        try:
            con.execute("INSERT INTO admin (username, password_admin, nama, role, status_akun) "
                        "VALUES (?,?,?,?,?)",
                        (username, hash_password(password), nama or None, peran, status))
        except INTEGRITY_ERRORS:
            return False, "Username sudah terdaftar. Silakan gunakan username lain."
        catat_jejak(con, {"username": username, "peran": "-"}, "Pendaftaran akun",
                    f"peran {peran} · status {status}")
    if status == "Aktif":
        return True, "Akun Owner pertama dibuat. Silakan Sign In."
    return True, "Permintaan akun terkirim. Owner harus menyetujui sebelum akun bisa dipakai."


def norm_phone(raw: str) -> str:
    """Ambil angka saja; awalan 62 / +62 diubah menjadi 0."""
    digits = re.sub(r"\D", "", raw or "")
    if digits.startswith("62"):
        digits = "0" + digits[2:]
    return digits


# ------------------------------------------------------------------ koneksi
class _HybridRow(dict):
    def __init__(self, names, values):
        super().__init__(zip(names, values))
        self._values = values

    def __getitem__(self, key):
        if isinstance(key, int):
            return self._values[key]
        return super().__getitem__(key)


def _hybrid_row_factory(cursor):
    names = [column.name for column in cursor.description]
    return lambda values: _HybridRow(names, values)


def _prepare_postgres_sql(sql):
    sql = sql.replace(
        "username=? COLLATE NOCASE",
        "LOWER(username)=LOWER(?)",
    )
    sql = sql.replace(
        "p.nama_pelanggan LIKE ?",
        "p.nama_pelanggan ILIKE ?",
    )
    sql = sql.replace(
        "ORDER BY p.nama_pelanggan COLLATE NOCASE",
        "ORDER BY LOWER(p.nama_pelanggan)",
    )
    sql = sql.replace(
        "INSERT OR REPLACE INTO pengaturan (kunci, nilai) VALUES (?,?)",
        "INSERT INTO pengaturan (kunci, nilai) VALUES (?,?) "
        "ON CONFLICT (kunci) DO UPDATE SET nilai=EXCLUDED.nilai",
    )
    return sql.replace("?", "%s")


class _PostgresConnection:
    def __init__(self, connection):
        self._connection = connection

    def execute(self, sql, params=()):
        return self._connection.execute(_prepare_postgres_sql(sql), params)

    def executemany(self, sql, params):
        return self._connection.executemany(_prepare_postgres_sql(sql), params)

    def executescript(self, script):
        for statement in script.split(";"):
            if statement.strip():
                self.execute(statement)

    def __getattr__(self, name):
        return getattr(self._connection, name)


def is_postgres() -> bool:
    return bool(DATABASE_URL)


@contextmanager
def db():
    if is_postgres():
        raw_con = psycopg.connect(DATABASE_URL, row_factory=_hybrid_row_factory)
        con = _PostgresConnection(raw_con)
    else:
        con = sqlite3.connect(DB_PATH)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
    try:
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def rows(sql, params=()):
    with db() as con:
        return [dict(r) for r in con.execute(sql, params).fetchall()]


def one(sql, params=()):
    r = rows(sql, params)
    return r[0] if r else None


# ------------------------------------------------------------------ izin & jejak
def boleh(peran: str, izin: str) -> bool:
    return izin in IZIN_PERAN.get((peran or "").strip(), set())


def catat_jejak(con, aktor, aksi: str, detail: str = ""):
    if not aktor:
        return
    con.execute("INSERT INTO audit_log (id_admin, username, peran, aksi, detail) VALUES (?,?,?,?,?)",
                (aktor.get("id_admin"), aktor.get("username") or "-",
                 aktor.get("peran") or "-", aksi, detail))


def catat_uji(aktor, ringkasan: str):
    with db() as con:
        catat_jejak(con, aktor, "Uji aplikasi dijalankan", ringkasan)


def _izin_ditolak(aktor, izin: str, aksi: str) -> str:
    peran = (aktor or {}).get("peran") or "-"
    msg = f"Ditolak: peran {peran} tidak punya izin {izin}."
    with db() as con:
        catat_jejak(con, aktor, "Akses ditolak", f"{aksi} · {msg}")
    return msg


def _kolom_tabel(con, tabel: str) -> set:
    if is_postgres():
        return {r[0] for r in con.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name=?",
            (tabel,)).fetchall()}
    return {r[1] for r in con.execute(f"PRAGMA table_info({tabel})").fetchall()}


def list_akun():
    return rows("SELECT id_admin, username, nama, role, status_akun FROM admin ORDER BY role, username")


def _validasi_akun_baru(con, username: str, password: str):
    username = (username or "").strip()
    password = password or ""
    if not 3 <= len(username) <= 32 or not re.fullmatch(r"[A-Za-z0-9_]+", username):
        return None, "Username harus 3-32 karakter dan hanya boleh berisi huruf, angka, atau underscore."
    if not 8 <= len(password) <= 128:
        return None, "Password harus 8-128 karakter."
    if con.execute("SELECT 1 FROM admin WHERE username=? COLLATE NOCASE", (username,)).fetchone():
        return None, "Username sudah terdaftar. Silakan gunakan username lain."
    return username, None


def simpan_akun(username: str, password: str, peran: str, aktor=None, nama: str = ""):
    if aktor is not None and not boleh(aktor.get("peran"), "akun"):
        return False, _izin_ditolak(aktor, "akun", "Tambah akun")
    if peran not in PERAN_LIST or peran == "Owner":
        return False, "Peran yang bisa dibuat: Petugas atau Kepala."
    if aktor is not None and peran not in PERAN_DIBERIKAN.get(aktor.get("peran"), set()):
        return False, f"Peran {aktor.get('peran')} tidak boleh membuat akun {peran}. Persetujuan Owner diperlukan."
    nama = (nama or "").strip()[:60]
    with db() as con:
        username, err = _validasi_akun_baru(con, username, password)
        if err:
            return False, err
        try:
            con.execute("INSERT INTO admin (username, password_admin, nama, role, status_akun) "
                        "VALUES (?,?,?,?,'Aktif')",
                        (username, hash_password(password), nama or None, peran))
        except INTEGRITY_ERRORS:
            return False, "Username sudah terdaftar. Silakan gunakan username lain."
        catat_jejak(con, aktor, "Akun dibuat", f"{username} · peran {peran}")
    return True, f"Akun {username} dibuat aktif dengan peran {peran}."


def setujui_akun(id_admin: int, peran: str, aktor=None):
    if aktor is not None and (aktor.get("peran") != "Owner" or not boleh(aktor.get("peran"), "akun")):
        return False, _izin_ditolak(aktor, "akun Owner", "Setujui akun")
    if peran not in ("Kepala", "Petugas"):
        return False, "Peran persetujuan harus Kepala atau Petugas."
    with db() as con:
        a = con.execute("SELECT username, status_akun FROM admin WHERE id_admin=?", (id_admin,)).fetchone()
        if not a:
            return False, "Akun tidak ditemukan."
        if (a["status_akun"] or "Aktif") != "Menunggu":
            return False, "Akun ini tidak sedang menunggu persetujuan."
        con.execute("UPDATE admin SET role=?, status_akun='Aktif' WHERE id_admin=?", (peran, id_admin))
        catat_jejak(con, aktor, "Akun disetujui", f"{a['username']} · peran {peran}")
    return True, f"Akun {a['username']} disetujui sebagai {peran}."


def tolak_akun(id_admin: int, aktor=None):
    if aktor is not None and (aktor.get("peran") != "Owner" or not boleh(aktor.get("peran"), "akun")):
        return False, _izin_ditolak(aktor, "akun Owner", "Tolak akun")
    with db() as con:
        a = con.execute("SELECT username, status_akun FROM admin WHERE id_admin=?", (id_admin,)).fetchone()
        if not a:
            return False, "Akun tidak ditemukan."
        if (a["status_akun"] or "Aktif") != "Menunggu":
            return False, "Hanya akun yang menunggu persetujuan yang bisa ditolak."
        con.execute("DELETE FROM admin WHERE id_admin=?", (id_admin,))
        catat_jejak(con, aktor, "Permintaan akun ditolak", a["username"])
    return True, f"Permintaan akun {a['username']} ditolak dan dihapus."


def ubah_peran(id_admin: int, peran: str, aktor=None):
    if aktor is not None and (aktor.get("peran") != "Owner" or not boleh(aktor.get("peran"), "akun")):
        return False, _izin_ditolak(aktor, "akun Owner", "Ubah peran")
    if peran not in ("Kepala", "Petugas"):
        return False, "Peran harus Kepala atau Petugas."
    if aktor and id_admin == aktor.get("id_admin"):
        return False, "Peran akun sendiri tidak bisa diubah."
    with db() as con:
        a = con.execute("SELECT username, role FROM admin WHERE id_admin=?", (id_admin,)).fetchone()
        if not a:
            return False, "Akun tidak ditemukan."
        if a["role"] == "Owner":
            return False, "Peran Owner tidak bisa diubah dari menu ini."
        if a["role"] == peran:
            return False, f"Akun sudah berperan {peran}."
        con.execute("UPDATE admin SET role=? WHERE id_admin=?", (peran, id_admin))
        catat_jejak(con, aktor, "Peran diubah", f"{a['username']}: {a['role']} → {peran}")
    return True, f"Peran {a['username']} sekarang {peran}."


def hapus_akun(id_admin: int, aktor=None):
    if aktor is not None and (aktor.get("peran") != "Owner" or not boleh(aktor.get("peran"), "akun")):
        return False, _izin_ditolak(aktor, "akun Owner", "Hapus akun")
    if aktor and id_admin == aktor.get("id_admin"):
        return False, "Akun sendiri tidak bisa dihapus."
    with db() as con:
        a = con.execute("SELECT username, role FROM admin WHERE id_admin=?", (id_admin,)).fetchone()
        if not a:
            return False, "Akun tidak ditemukan."
        if a["role"] == "Owner":
            return False, "Akun Owner tidak bisa dihapus."
        if con.execute("SELECT 1 FROM booking WHERE id_admin=?", (id_admin,)).fetchone():
            return False, "Akun punya riwayat booking; ubah perannya saja agar jejak transaksi tetap utuh."
        con.execute("DELETE FROM admin WHERE id_admin=?", (id_admin,))
        catat_jejak(con, aktor, "Akun dihapus", f"{a['username']} · {a['role']}")
    return True, f"Akun {a['username']} dihapus."


def ganti_sandi(aktor, sandi_lama: str, sandi_baru: str):
    if not aktor or not aktor.get("id_admin"):
        return False, "Sesi tidak valid. Silakan login ulang."
    sandi_baru = sandi_baru or ""
    if not 8 <= len(sandi_baru) <= 128:
        return False, "Sandi baru harus 8-128 karakter."
    with db() as con:
        a = con.execute("SELECT username, password_admin FROM admin WHERE id_admin=?",
                        (aktor["id_admin"],)).fetchone()
        if not a or not verify_password(sandi_lama or "", a["password_admin"]):
            return False, "Sandi lama salah."
        con.execute("UPDATE admin SET password_admin=? WHERE id_admin=?",
                    (hash_password(sandi_baru), aktor["id_admin"]))
        catat_jejak(con, aktor, "Sandi diubah", a["username"])
    return True, "Sandi berhasil diganti."


def ubah_profil(aktor, username: str, nama: str):
    """Ubah username & nama tampilan akun sendiri. Mengembalikan sesi terbaru."""
    if not aktor or not aktor.get("id_admin"):
        return False, "Sesi tidak valid. Silakan login ulang.", None
    username = (username or "").strip()
    nama = (nama or "").strip()[:60]
    if not 3 <= len(username) <= 32 or not re.fullmatch(r"[A-Za-z0-9_]+", username):
        return False, "Username harus 3-32 karakter dan hanya boleh berisi huruf, angka, atau underscore.", None
    with db() as con:
        bentrok = con.execute("SELECT 1 FROM admin WHERE username=? COLLATE NOCASE AND id_admin<>?",
                              (username, aktor["id_admin"])).fetchone()
        if bentrok:
            return False, "Username sudah dipakai akun lain.", None
        con.execute("UPDATE admin SET username=?, nama=? WHERE id_admin=?",
                    (username, nama or None, aktor["id_admin"]))
        baru = dict(aktor)
        baru.update({"username": username, "nama": nama or None})
        catat_jejak(con, baru, "Profil diubah", f"{username} · nama {nama or '-'}")
    return True, "Profil diperbarui.", baru


def list_jejak(batas: int = 200):
    return rows("SELECT * FROM audit_log ORDER BY id_log DESC LIMIT ?", (int(batas),))


# ------------------------------------------------------------------ pengaturan
DEFAULT_SETTINGS = {"buka": "09:00", "tutup": "17:00", "durasi": "60", "jeda": "15"}


def get_settings() -> dict:
    data = {r["kunci"]: r["nilai"] for r in rows("SELECT * FROM pengaturan")}
    cfg = {**DEFAULT_SETTINGS, **data}
    return {"buka": cfg["buka"], "tutup": cfg["tutup"],
            "durasi": int(cfg["durasi"]), "jeda": int(cfg["jeda"])}


def save_settings(buka: str, tutup: str, durasi: int, jeda: int):
    with db() as con:
        for k, v in {"buka": buka, "tutup": tutup, "durasi": durasi, "jeda": jeda}.items():
            con.execute("INSERT OR REPLACE INTO pengaturan (kunci, nilai) VALUES (?,?)", (k, str(v)))


def _id_admin_untuk(con, aktor=None):
    if aktor and aktor.get("id_admin"):
        return int(aktor["id_admin"])
    r = con.execute("SELECT id_admin FROM admin ORDER BY id_admin LIMIT 1").fetchone()
    return r[0] if r else None


# ------------------------------------------------------------------ slot
def buat_slot(con, tanggal: str, buka: int, tutup: int, durasi: int, jeda: int, id_admin: int):
    """Bentuk slot dari jam operasional. Slot yang beririsan dengan slot lama dilewati."""
    ada = [(to_min(r["jam_mulai"]), to_min(r["jam_selesai"])) for r in con.execute(
        "SELECT jam_mulai, jam_selesai FROM jadwal_studio WHERE tanggal=?", (tanggal,))]
    dibuat = dilewati = 0
    mulai = buka
    while durasi > 0 and mulai + durasi <= tutup:
        selesai = mulai + durasi
        if any(overlap(mulai, selesai, a, b) for a, b in ada):
            dilewati += 1
        else:
            con.execute("INSERT INTO jadwal_studio (tanggal, jam_mulai, jam_selesai, id_admin) "
                        "VALUES (?,?,?,?)", (tanggal, to_hhmm(mulai), to_hhmm(selesai), id_admin))
            ada.append((mulai, selesai))
            dibuat += 1
        mulai = selesai + jeda
    return dibuat, dilewati


def buat_slot_rentang(tgl_awal: date, tgl_akhir: date, buka: str, tutup: str, durasi: int, jeda: int, aktor=None):
    if aktor is not None and not boleh(aktor.get("peran"), "studio"):
        return False, _izin_ditolak(aktor, "studio", "Buat slot otomatis"), 0, 0
    if to_min(tutup) <= to_min(buka):
        return False, "Jam tutup harus lebih besar dari jam buka.", 0, 0
    if (tgl_akhir - tgl_awal).days > 62:
        return False, "Rentang tanggal maksimal 63 hari.", 0, 0
    total_dibuat = total_lewat = 0
    with db() as con:
        id_admin = _id_admin_untuk(con, aktor)
        if not id_admin:
            return False, "Belum ada akun admin. Daftarkan akun dulu.", 0, 0
        d = tgl_awal
        while d <= tgl_akhir:
            a, b = buat_slot(con, d.isoformat(), to_min(buka), to_min(tutup), durasi, jeda, id_admin)
            total_dibuat += a
            total_lewat += b
            d += timedelta(days=1)
        catat_jejak(con, aktor, "Slot dibuat",
                    f"{total_dibuat} slot · {tgl_awal.isoformat()} s/d {tgl_akhir.isoformat()}")
    save_settings(buka, tutup, durasi, jeda)
    return True, "ok", total_dibuat, total_lewat


def tambah_slot_manual(tanggal: str, mulai: str, selesai: str, aktor=None):
    if aktor is not None and not boleh(aktor.get("peran"), "studio"):
        return False, _izin_ditolak(aktor, "studio", "Tambah slot manual")
    if to_min(selesai) <= to_min(mulai):
        return False, "Jam selesai harus lebih besar dari jam mulai."
    with db() as con:
        for r in con.execute("SELECT jam_mulai, jam_selesai FROM jadwal_studio WHERE tanggal=?", (tanggal,)):
            if overlap(to_min(mulai), to_min(selesai), to_min(r["jam_mulai"]), to_min(r["jam_selesai"])):
                return False, (f"Ditolak: bertabrakan dengan slot {fmt_jam(r['jam_mulai'])}-"
                               f"{fmt_jam(r['jam_selesai'])} pada tanggal yang sama.")
        id_admin = _id_admin_untuk(con, aktor)
        if not id_admin:
            return False, "Belum ada akun admin. Daftarkan akun dulu."
        con.execute("INSERT INTO jadwal_studio (tanggal, jam_mulai, jam_selesai, id_admin) VALUES (?,?,?,?)",
                    (tanggal, mulai, selesai, id_admin))
        catat_jejak(con, aktor, "Slot manual ditambah", f"{tanggal} {mulai}-{selesai}")
    return True, "Slot manual ditambahkan."


def toggle_slot(id_jadwal: int, aktor=None):
    if aktor is not None and not boleh(aktor.get("peran"), "studio"):
        return False, _izin_ditolak(aktor, "studio", "Ubah status slot")
    with db() as con:
        s = con.execute("SELECT status_jadwal FROM jadwal_studio WHERE id_jadwal=?", (id_jadwal,)).fetchone()
        if not s:
            return False, "Slot tidak ditemukan."
        if s[0] == "Terpesan":
            return False, "Slot sedang terpesan. Batalkan booking-nya dulu."
        baru = "Nonaktif" if s[0] == "Tersedia" else "Tersedia"
        con.execute("UPDATE jadwal_studio SET status_jadwal=? WHERE id_jadwal=?", (baru, id_jadwal))
        catat_jejak(con, aktor, "Status slot diubah", f"slot #{id_jadwal} → {baru}")
    return True, f"Slot sekarang berstatus {baru}."


def hapus_slot(id_jadwal: int, aktor=None):
    if aktor is not None and not boleh(aktor.get("peran"), "studio"):
        return False, _izin_ditolak(aktor, "studio", "Hapus slot")
    with db() as con:
        if con.execute("SELECT 1 FROM booking WHERE id_jadwal=?", (id_jadwal,)).fetchone():
            return False, "Slot punya riwayat booking, tidak bisa dihapus. Nonaktifkan saja."
        con.execute("DELETE FROM jadwal_studio WHERE id_jadwal=?", (id_jadwal,))
        catat_jejak(con, aktor, "Slot dihapus", f"slot #{id_jadwal}")
    return True, "Slot dihapus."


def set_tanggal(tanggal: str, buka: bool, aktor=None):
    """Buka / tutup satu tanggal sekaligus (slot terpesan tidak disentuh)."""
    if aktor is not None and not boleh(aktor.get("peran"), "studio"):
        _izin_ditolak(aktor, "studio", "Buka/tutup tanggal")
        return 0
    dari, ke = ("Nonaktif", "Tersedia") if buka else ("Tersedia", "Nonaktif")
    with db() as con:
        cur = con.execute("UPDATE jadwal_studio SET status_jadwal=? WHERE tanggal=? AND status_jadwal=?",
                          (ke, tanggal, dari))
        catat_jejak(con, aktor, "Tanggal dibuka" if buka else "Tanggal ditutup",
                    f"{tanggal} · {cur.rowcount} slot")
    return cur.rowcount


def bentrok(con, id_jadwal: int, abaikan_booking: int = None) -> bool:
    """True bila slot beririsan dengan booking aktif lain pada tanggal yang sama."""
    s = con.execute("SELECT tanggal, jam_mulai, jam_selesai FROM jadwal_studio WHERE id_jadwal=?",
                    (id_jadwal,)).fetchone()
    q = ("SELECT 1 FROM booking b JOIN jadwal_studio j ON j.id_jadwal=b.id_jadwal "
         "WHERE j.tanggal=? AND b.status_booking IN ('Menunggu','Dikonfirmasi') "
         "AND j.jam_mulai < ? AND ? < j.jam_selesai AND b.id_jadwal != ?")
    params = [s["tanggal"], s["jam_selesai"], s["jam_mulai"], id_jadwal]
    if abaikan_booking:
        q += " AND b.id_booking != ?"
        params.append(abaikan_booking)
    return con.execute(q, params).fetchone() is not None


def slot_tersedia(tanggal: str, durasi_paket: int):
    """Slot Tersedia yang cukup untuk durasi paket dan tidak bentrok dengan booking lain."""
    hasil = []
    with db() as con:
        for s in con.execute("SELECT * FROM jadwal_studio WHERE tanggal=? AND status_jadwal='Tersedia' "
                             "ORDER BY jam_mulai", (tanggal,)).fetchall():
            durasi_slot = to_min(s["jam_selesai"]) - to_min(s["jam_mulai"])
            if durasi_slot >= durasi_paket and not bentrok(con, s["id_jadwal"]):
                hasil.append(dict(s))
    return hasil


def tanggal_berikut_tersedia(dari: str, durasi_paket: int, maks_hari: int = 30):
    d = datetime.strptime(dari, "%Y-%m-%d").date()
    for i in range(1, maks_hari + 1):
        t = (d + timedelta(days=i)).isoformat()
        if slot_tersedia(t, durasi_paket):
            return t
    return None


# ------------------------------------------------------------------ pelanggan
def cari_pelanggan(telepon: str):
    return one("SELECT * FROM pelanggan WHERE no_telepon=?", (telepon,)) if telepon else None


def _pelanggan_upsert(con, nama: str, telepon: str) -> int:
    r = con.execute("SELECT id_pelanggan, nama_pelanggan FROM pelanggan WHERE no_telepon=?",
                    (telepon,)).fetchone()
    if r:
        if nama and nama != r["nama_pelanggan"]:
            con.execute("UPDATE pelanggan SET nama_pelanggan=? WHERE id_pelanggan=?",
                        (nama, r["id_pelanggan"]))
        return r["id_pelanggan"]
    return con.execute("INSERT INTO pelanggan (nama_pelanggan, no_telepon) VALUES (?,?) "
                       "RETURNING id_pelanggan", (nama, telepon)).fetchone()[0]


def _validasi_pelanggan(nama: str, telepon: str):
    if not nama.strip():
        return "Nama pelanggan wajib diisi."
    if len(telepon) < 9 or len(telepon) > 15:
        return "Nomor telepon tidak valid (9-15 angka)."
    return None


def list_pelanggan(cari: str = ""):
    sql = """SELECT p.id_pelanggan, p.nama_pelanggan, p.no_telepon,
                    COUNT(b.id_booking) AS jml_booking
             FROM pelanggan p LEFT JOIN booking b ON b.id_pelanggan = p.id_pelanggan"""
    params = ()
    if cari:
        sql += " WHERE p.nama_pelanggan LIKE ? OR p.no_telepon LIKE ?"
        params = (f"%{cari}%", f"%{cari}%")
    return rows(sql + " GROUP BY p.id_pelanggan ORDER BY p.nama_pelanggan COLLATE NOCASE", params)


def simpan_pelanggan(nama: str, telepon: str, id_pelanggan: int = None, aktor=None):
    if aktor is not None and not boleh(aktor.get("peran"), "pelanggan"):
        return False, _izin_ditolak(aktor, "pelanggan", "Simpan pelanggan")
    nama, telepon = (nama or "").strip(), norm_phone(telepon)
    err = _validasi_pelanggan(nama, telepon)
    if err:
        return False, err
    with db() as con:
        pemakai = con.execute("SELECT id_pelanggan FROM pelanggan WHERE no_telepon=?",
                              (telepon,)).fetchone()
        if pemakai and pemakai["id_pelanggan"] != id_pelanggan:
            return False, "Nomor telepon sudah dipakai pelanggan lain."
        if id_pelanggan:
            if not con.execute("SELECT 1 FROM pelanggan WHERE id_pelanggan=?",
                               (id_pelanggan,)).fetchone():
                return False, "Pelanggan tidak ditemukan."
            con.execute("UPDATE pelanggan SET nama_pelanggan=?, no_telepon=? WHERE id_pelanggan=?",
                        (nama, telepon, id_pelanggan))
            catat_jejak(con, aktor, "Pelanggan diubah", f"{nama} · {telepon}")
            return True, "Data pelanggan diperbarui."
        con.execute("INSERT INTO pelanggan (nama_pelanggan, no_telepon) VALUES (?,?)",
                    (nama, telepon))
        catat_jejak(con, aktor, "Pelanggan ditambah", f"{nama} · {telepon}")
    return True, "Pelanggan ditambahkan."


def hapus_pelanggan(id_pelanggan: int, aktor=None):
    if aktor is not None and not boleh(aktor.get("peran"), "pelanggan"):
        return False, _izin_ditolak(aktor, "pelanggan", "Hapus pelanggan")
    with db() as con:
        if con.execute("SELECT 1 FROM booking WHERE id_pelanggan=?", (id_pelanggan,)).fetchone():
            return False, "Pelanggan punya riwayat booking, tidak bisa dihapus."
        p = con.execute("SELECT nama_pelanggan FROM pelanggan WHERE id_pelanggan=?",
                        (id_pelanggan,)).fetchone()
        if not p:
            return False, "Pelanggan tidak ditemukan."
        con.execute("DELETE FROM pelanggan WHERE id_pelanggan=?", (id_pelanggan,))
        catat_jejak(con, aktor, "Pelanggan dihapus", p[0])
    return True, "Pelanggan dihapus."


# ------------------------------------------------------------------ nota
def terbitkan_nota(con, id_booking: int) -> int:
    ada = con.execute("SELECT id_nota FROM nota_antrean WHERE id_booking=?", (id_booking,)).fetchone()
    if ada:
        return ada[0]
    tgl = con.execute("SELECT j.tanggal FROM booking b JOIN jadwal_studio j ON j.id_jadwal=b.id_jadwal "
                      "WHERE b.id_booking=?", (id_booking,)).fetchone()[0]
    # nomor dimulai dari 1 pada setiap TANGGAL BOOKING (bukan tanggal tombol ditekan)
    nomor = con.execute("SELECT COALESCE(MAX(nomor_antrean),0)+1 FROM nota_antrean WHERE tanggal_antrean=?",
                        (tgl,)).fetchone()[0]
    return con.execute("INSERT INTO nota_antrean (id_booking, nomor_antrean, tanggal_antrean) "
                       "VALUES (?,?,?) RETURNING id_nota", (id_booking, nomor, tgl)).fetchone()[0]


def nota_txt(b: dict) -> str:
    garis = "=" * 34
    return "\n".join([
        garis, "          KLIK STUDIO", "      Nota Antrean Digital", garis,
        f"Nomor Antrean : {int(b['nomor_antrean']):03d}",
        f"Tanggal       : {tgl_id(b['tanggal'])}",
        f"Jam           : {fmt_jam(b['jam_mulai'])} - {fmt_jam(b['jam_selesai'])}",
        f"Nama          : {b['nama_pelanggan']}",
        f"Telepon       : {b['no_telepon']}",
        f"Paket         : {b['nama_paket']} ({b['durasi_sesi']} menit)",
        f"Harga         : {rupiah(b['harga'])}",
        f"ID Booking    : {b['id_booking']}",
        f"Status        : {b['status_booking']}",
        f"Diterbitkan   : {b['waktu_terbit']}",
        garis, "Terima kasih sudah memilih KlikStudio!", garis,
    ])


# ------------------------------------------------------------------ booking
def simpan_booking(nama: str, telepon: str, id_paket: int, id_jadwal: int, konfirmasi: bool, aktor=None):
    if aktor is not None and not boleh(aktor.get("peran"), "booking"):
        return False, _izin_ditolak(aktor, "booking", "Simpan booking"), None
    nama = (nama or "").strip()
    telepon = norm_phone(telepon)
    err = _validasi_pelanggan(nama, telepon)
    if err:
        return False, err, None
    with db() as con:
        slot = con.execute("SELECT * FROM jadwal_studio WHERE id_jadwal=?", (id_jadwal,)).fetchone()
        paket = con.execute("SELECT * FROM paket_foto WHERE id_paket=?", (id_paket,)).fetchone()
        if not slot or not paket:
            return False, "Slot atau paket tidak ditemukan.", None
        if slot["status_jadwal"] != "Tersedia":
            return False, "Ditolak: slot sudah tidak tersedia.", None
        if to_min(slot["jam_selesai"]) - to_min(slot["jam_mulai"]) < paket["durasi_sesi"]:
            return False, f"Ditolak: slot belum cukup untuk durasi {paket['durasi_sesi']} menit.", None
        if bentrok(con, id_jadwal):
            return False, "Ditolak: jadwal bertabrakan dengan booking lain.", None
        id_pel = _pelanggan_upsert(con, nama, telepon)
        id_admin = _id_admin_untuk(con, aktor)
        if not id_admin:
            return False, "Belum ada akun admin. Daftarkan akun dulu.", None
        id_b = con.execute("INSERT INTO booking (id_admin, id_pelanggan, id_paket, id_jadwal, status_booking) "
                           "VALUES (?,?,?,?, 'Menunggu') RETURNING id_booking",
                           (id_admin, id_pel, id_paket, id_jadwal)).fetchone()[0]
        con.execute("UPDATE jadwal_studio SET status_jadwal='Terpesan' WHERE id_jadwal=?", (id_jadwal,))
        if konfirmasi:
            terbitkan_nota(con, id_b)
            con.execute("UPDATE booking SET status_booking='Dikonfirmasi' WHERE id_booking=?", (id_b,))
        catat_jejak(con, aktor, "Booking dibuat",
                    f"#{id_b} {nama} · {paket['nama_paket']} · {slot['tanggal']} "
                    f"{fmt_jam(slot['jam_mulai'])}-{fmt_jam(slot['jam_selesai'])} · "
                    f"{'Dikonfirmasi' if konfirmasi else 'Menunggu'}")
    msg = "Booking disimpan & dikonfirmasi. Nota antrean terbit." if konfirmasi \
        else "Booking disimpan dengan status Menunggu (belum ada nota)."
    return True, msg, id_b


def ubah_status(id_booking: int, baru: str, aktor=None):
    if aktor is not None and not boleh(aktor.get("peran"), "booking"):
        return False, _izin_ditolak(aktor, "booking", "Ubah status booking")
    if aktor is not None and baru == "Dibatalkan" and not boleh(aktor.get("peran"), "koreksi"):
        return False, _izin_ditolak(aktor, "koreksi", "Batalkan booking")
    with db() as con:
        b = con.execute("SELECT * FROM booking WHERE id_booking=?", (id_booking,)).fetchone()
        if not b:
            return False, "Booking tidak ditemukan."
        lama = b["status_booking"]
        if baru == lama:
            return False, f"Booking sudah berstatus {lama}."
        if baru not in TRANSISI[lama]:
            if lama == "Menunggu" and baru == "Selesai":
                return False, "Ditolak sistem: booking Menunggu tidak boleh langsung Selesai. Konfirmasi dulu."
            if not TRANSISI[lama]:
                return False, f"Ditolak sistem: booking {lama} sudah final dan tidak bisa diubah."
            return False, f"Ditolak sistem: {lama} tidak bisa langsung menjadi {baru}."
        if baru == "Dikonfirmasi":
            terbitkan_nota(con, id_booking)
        if baru == "Dibatalkan":                      # pembatalan melepas slot
            con.execute("UPDATE jadwal_studio SET status_jadwal='Tersedia' WHERE id_jadwal=?", (b["id_jadwal"],))
        con.execute("UPDATE booking SET status_booking=? WHERE id_booking=?", (baru, id_booking))
        nama = con.execute("SELECT nama_pelanggan FROM pelanggan WHERE id_pelanggan=?",
                           (b["id_pelanggan"],)).fetchone()[0]
        catat_jejak(con, aktor,
                    {"Dikonfirmasi": "Booking dikonfirmasi",
                     "Selesai": "Booking selesai",
                     "Dibatalkan": "Booking dibatalkan"}[baru],
                    f"#{id_booking} {nama} · {lama} → {baru}")
    pesan = {"Dikonfirmasi": "Booking dikonfirmasi, nota antrean diterbitkan.",
             "Selesai": "Booking ditandai Selesai.",
             "Dibatalkan": "Booking dibatalkan, slot dilepas dan bisa dipesan kembali."}
    return True, pesan[baru]


def edit_booking(id_booking: int, nama: str, telepon: str, id_paket: int, aktor=None):
    if aktor is not None and not boleh(aktor.get("peran"), "koreksi"):
        return False, _izin_ditolak(aktor, "koreksi", "Ubah booking")
    nama, telepon = (nama or "").strip(), norm_phone(telepon)
    err = _validasi_pelanggan(nama, telepon)
    if err:
        return False, err
    with db() as con:
        b = con.execute(BOOKING_SQL + " WHERE b.id_booking=?", (id_booking,)).fetchone()
        if not b or b["status_booking"] not in STATUS_AKTIF:
            return False, "Hanya booking Menunggu / Dikonfirmasi yang bisa diedit."
        paket = con.execute("SELECT * FROM paket_foto WHERE id_paket=?", (id_paket,)).fetchone()
        if to_min(b["jam_selesai"]) - to_min(b["jam_mulai"]) < paket["durasi_sesi"]:
            return False, "Ditolak: slot booking ini tidak cukup untuk durasi paket yang dipilih."
        id_pel = _pelanggan_upsert(con, nama, telepon)
        con.execute("UPDATE booking SET id_pelanggan=?, id_paket=? WHERE id_booking=?",
                    (id_pel, id_paket, id_booking))
        catat_jejak(con, aktor, "Booking diubah", f"#{id_booking} {nama} · paket #{id_paket}")
    return True, "Perubahan booking disimpan."


def hapus_booking(id_booking: int, aktor=None):
    if aktor is not None and not boleh(aktor.get("peran"), "koreksi"):
        return False, _izin_ditolak(aktor, "koreksi", "Hapus booking")
    with db() as con:
        b = con.execute("SELECT b.id_jadwal, p.nama_pelanggan FROM booking b "
                        "JOIN pelanggan p ON p.id_pelanggan=b.id_pelanggan "
                        "WHERE b.id_booking=?", (id_booking,)).fetchone()
        if not b:
            return False, "Booking tidak ditemukan."
        con.execute("DELETE FROM nota_antrean WHERE id_booking=?", (id_booking,))
        con.execute("DELETE FROM booking WHERE id_booking=?", (id_booking,))
        con.execute("UPDATE jadwal_studio SET status_jadwal='Tersedia' WHERE id_jadwal=? "
                    "AND status_jadwal='Terpesan'", (b["id_jadwal"],))
        catat_jejak(con, aktor, "Booking dihapus", f"#{id_booking} {b['nama_pelanggan']}")
    return True, "Booking dihapus dan slot dilepas."


def get_booking(id_booking: int):
    return one(BOOKING_SQL + " WHERE b.id_booking=?", (id_booking,))


def list_booking(where: str = "", params=()):
    return rows(BOOKING_SQL + (" WHERE " + where if where else "") + " ORDER BY j.tanggal DESC, j.jam_mulai", params)


def rekap_periode(awal: str, akhir: str) -> dict:
    """Ringkasan transaksi per periode; pendapatan = total harga booking berstatus Selesai."""
    data = list_booking("j.tanggal BETWEEN ? AND ?", (awal, akhir))
    status = {s: 0 for s in STATUS_BOOKING}
    per_paket = {}
    for b in data:
        status[b["status_booking"]] = status.get(b["status_booking"], 0) + 1
        p = per_paket.setdefault(b["nama_paket"], {"jumlah": 0, "pendapatan": 0})
        p["jumlah"] += 1
        if b["status_booking"] == "Selesai":
            p["pendapatan"] += b["harga"]
    return {
        "rows": data,
        "status": status,
        "total": len(data),
        "pendapatan": sum(b["harga"] for b in data if b["status_booking"] == "Selesai"),
        "potensi": sum(b["harga"] for b in data if b["status_booking"] == "Dikonfirmasi"),
        "pelanggan_unik": len({b["id_pelanggan"] for b in data}),
        "per_paket": sorted(per_paket.items(), key=lambda kv: (-kv[1]["jumlah"], kv[0])),
    }


# ------------------------------------------------------------------ uji & demo (P14–P15)
def cek_kesehatan() -> list:
    """Pemeriksaan integritas cepat untuk halaman Uji Aplikasi."""
    hasil = []

    def tambah(nama: str, lolos: bool, detail: str, peringatan: bool = False):
        hasil.append({"nama": nama,
                      "status": "Lolos" if lolos else ("Peringatan" if peringatan else "Gagal"),
                      "detail": detail})

    try:
        with db() as con:
            con.execute("SELECT 1").fetchone()
    except Exception as exc:
        tambah("Koneksi database", False, f"{type(exc).__name__}: {exc}")
        return hasil
    tambah("Koneksi database", True, "PostgreSQL (Supabase)" if is_postgres() else "SQLite (lokal)")

    jumlah_owner = one("SELECT COUNT(*) c FROM admin WHERE role='Owner'")["c"]
    jumlah_kepala = one("SELECT COUNT(*) c FROM admin WHERE role='Kepala'")["c"]
    jumlah_menunggu = one("SELECT COUNT(*) c FROM admin WHERE status_akun='Menunggu'")["c"]
    tambah("Akun Owner tersedia", jumlah_owner >= 1,
           f"{jumlah_owner} Owner · {jumlah_kepala} Kepala")
    tambah("Akun Kepala tersedia", jumlah_kepala >= 1,
           f"{jumlah_kepala} akun Kepala (buat/ setujui agar operasional lengkap)", peringatan=True)

    akun = rows("SELECT username, password_admin FROM admin")
    hash_ok = bool(akun) and all(str(a["password_admin"]).startswith("pbkdf2_sha256$") for a in akun)
    tambah("Sandi tersimpan sebagai hash", hash_ok,
           "pbkdf2_sha256 untuk semua akun" if hash_ok else "Ada sandi yang belum memakai hash")

    izin_ok = (boleh("Kepala", "koreksi") and boleh("Kepala", "uji") and boleh("Kepala", "akun")
               and boleh("Owner", "akun") and boleh("Owner", "laporan")
               and not boleh("Owner", "koreksi") and not boleh("Owner", "booking")
               and boleh("Petugas", "booking") and boleh("Petugas", "nota")
               and not boleh("Petugas", "koreksi") and not boleh("Petugas", "laporan")
               and not boleh("Petugas", "akun"))
    tambah("Matriks izin per peran", izin_ok,
           "Owner baca & persetujuan · Kepala operasional penuh · Petugas catat transaksi")

    tambah("Permintaan akun diproses", jumlah_menunggu == 0,
           f"{jumlah_menunggu} akun menunggu persetujuan Owner", peringatan=True)

    tanpa_nota = one("SELECT COUNT(*) c FROM booking WHERE status_booking IN ('Dikonfirmasi','Selesai') "
                     "AND id_booking NOT IN (SELECT id_booking FROM nota_antrean)")["c"]
    tambah("Nota untuk booking terkonfirmasi", tanpa_nota == 0, f"{tanpa_nota} booking tanpa nota")

    slot_lepas = one("SELECT COUNT(*) c FROM booking b JOIN jadwal_studio j ON j.id_jadwal=b.id_jadwal "
                     "WHERE b.status_booking IN ('Menunggu','Dikonfirmasi','Selesai') "
                     "AND j.status_jadwal!='Terpesan'")["c"]
    tambah("Slot booking aktif terkunci", slot_lepas == 0,
           f"{slot_lepas} booking aktif tanpa slot Terpesan")

    r = rekap_periode("0000-01-01", "9999-12-31")
    hitung = sum(b["harga"] for b in r["rows"] if b["status_booking"] == "Selesai")
    tambah("Rekap laporan konsisten", r["pendapatan"] == hitung,
           f"Pendapatan Selesai {rupiah(hitung)} dari {r['total']} transaksi")

    jumlah_jejak = one("SELECT COUNT(*) c FROM audit_log")["c"]
    tambah("Jejak aktivitas tercatat", jumlah_jejak > 0, f"{jumlah_jejak} baris", peringatan=True)
    return hasil


DEMO_PELANGGAN = [
    ("Ayu Lestari", "081234567811", "Paket Couple", "Selesai"),
    ("Bagas Saputra", "081234567812", "Paket Solo", "Dikonfirmasi"),
    ("Citra Dewi", "081234567813", "Paket Family", "Menunggu"),
]


def siapkan_demo(aktor=None):
    """Lengkapi data contoh agar alur demo UAS berjalan dari awal. Aman dijalankan berulang."""
    if aktor is not None and not boleh(aktor.get("peran"), "uji"):
        return False, _izin_ditolak(aktor, "uji", "Siapkan data demo"), []
    if not one("SELECT 1 FROM admin LIMIT 1"):
        return False, "Belum ada akun admin. Daftarkan akun dulu.", []

    rincian = []
    if not one("SELECT 1 FROM paket_foto LIMIT 1"):
        for nama_paket, durasi, harga in [("Paket Solo", 30, 150000), ("Paket Couple", 60, 300000),
                                          ("Paket Family", 60, 450000)]:
            simpan_paket(nama_paket, durasi, harga, aktor=aktor)
        rincian.append("Paket foto dasar dibuat: Solo, Couple, Family.")

    cfg = get_settings()
    akhir = date.today() + timedelta(days=2)
    ok, msg, jumlah_slot, _ = buat_slot_rentang(date.today(), akhir, cfg["buka"], cfg["tutup"],
                                                cfg["durasi"], cfg["jeda"], aktor=aktor)
    if not ok:
        return False, msg, rincian
    if jumlah_slot:
        rincian.append(f"{jumlah_slot} slot dibuat ({tgl_id(date.today().isoformat())} – "
                       f"{tgl_id(akhir.isoformat())}).")
    else:
        rincian.append("Slot jadwal sudah tersedia (tidak ada duplikasi).")

    paket = {p["nama_paket"]: p for p in rows("SELECT * FROM paket_foto")}
    dibuat = 0
    for nama, telepon, nama_paket, target in DEMO_PELANGGAN:
        if one("SELECT 1 FROM pelanggan p JOIN booking b ON b.id_pelanggan=p.id_pelanggan "
               "WHERE p.no_telepon=?", (telepon,)):
            rincian.append(f"{nama}: sudah punya booking, dilewati.")
            continue
        f = paket.get(nama_paket)
        if not f:
            rincian.append(f"{nama}: {nama_paket} tidak ada, dilewati.")
            continue
        slot = None
        for i in range(7):
            tersedia = slot_tersedia((date.today() + timedelta(days=i)).isoformat(), f["durasi_sesi"])
            if tersedia:
                slot = tersedia[0]
                break
        if not slot:
            rincian.append(f"{nama}: belum ada slot yang cocok, dilewati.")
            continue
        ok_b, msg_b, idb = simpan_booking(nama, telepon, f["id_paket"], slot["id_jadwal"],
                                          target != "Menunggu", aktor=aktor)
        if not ok_b:
            rincian.append(f"{nama}: {msg_b}")
            continue
        if target == "Selesai":
            ok_s, msg_s = ubah_status(idb, "Selesai", aktor=aktor)
            if not ok_s:
                rincian.append(f"{nama}: {msg_s}")
                continue
        dibuat += 1
        rincian.append(f"{nama} · {nama_paket} · {target} · {tgl_id(slot['tanggal'])} "
                       f"{fmt_jam(slot['jam_mulai'])}")

    with db() as con:
        catat_jejak(con, aktor, "Data demo disiapkan", f"{dibuat} booking baru · {jumlah_slot} slot baru")
    return True, (f"Data demo siap: {dibuat} booking baru, {jumlah_slot} slot baru. "
                  "Alur demo bisa dijalankan dari awal."), rincian


# ------------------------------------------------------------------ paket foto
def simpan_paket(nama: str, durasi: int, harga: int, id_paket: int = None, aktor=None):
    if aktor is not None and not boleh(aktor.get("peran"), "studio"):
        return False, _izin_ditolak(aktor, "studio", "Simpan paket")
    nama = (nama or "").strip()
    if not nama:
        return False, "Nama paket wajib diisi."
    with db() as con:
        if id_paket:
            con.execute("UPDATE paket_foto SET nama_paket=?, durasi_sesi=?, harga=? WHERE id_paket=?",
                        (nama, durasi, harga, id_paket))
            catat_jejak(con, aktor, "Paket diubah", f"{nama} · {durasi} mnt · {rupiah(harga)}")
            return True, "Paket diperbarui."
        con.execute("INSERT INTO paket_foto (nama_paket, durasi_sesi, harga) VALUES (?,?,?)",
                    (nama, durasi, harga))
        catat_jejak(con, aktor, "Paket ditambah", f"{nama} · {durasi} mnt · {rupiah(harga)}")
    return True, "Paket ditambahkan."


def hapus_paket(id_paket: int, aktor=None):
    if aktor is not None and not boleh(aktor.get("peran"), "studio"):
        return False, _izin_ditolak(aktor, "studio", "Hapus paket")
    with db() as con:
        if con.execute("SELECT 1 FROM booking WHERE id_paket=?", (id_paket,)).fetchone():
            return False, "Paket sudah dipakai di booking, tidak bisa dihapus."
        p = con.execute("SELECT nama_paket FROM paket_foto WHERE id_paket=?", (id_paket,)).fetchone()
        if not p:
            return False, "Paket tidak ditemukan."
        con.execute("DELETE FROM paket_foto WHERE id_paket=?", (id_paket,))
        catat_jejak(con, aktor, "Paket dihapus", p[0])
    return True, "Paket dihapus."


# ------------------------------------------------------------------ inisialisasi
def init_db(seed_contoh: bool = True):
    with db() as con:
        schema = SCHEMA
        if is_postgres():
            schema = schema.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "SERIAL PRIMARY KEY")
            schema = schema.replace(
                "DEFAULT CURRENT_TIMESTAMP",
                "DEFAULT (CURRENT_TIMESTAMP::text)",
            )
        con.executescript(schema)
        if "role" not in _kolom_tabel(con, "admin"):
            con.execute("ALTER TABLE admin ADD COLUMN role TEXT NOT NULL DEFAULT 'Kepala'")
        if "status_akun" not in _kolom_tabel(con, "admin"):
            con.execute("ALTER TABLE admin ADD COLUMN status_akun TEXT NOT NULL DEFAULT 'Aktif'")
        con.execute("UPDATE admin SET role='Kepala' WHERE role='Admin'")
        con.execute("UPDATE admin SET role='Petugas' WHERE role='Kasir'")
        con.execute("UPDATE admin SET role='Petugas' WHERE role NOT IN ('Owner','Kepala','Petugas')")
        con.execute("UPDATE admin SET status_akun='Aktif' WHERE status_akun IS NULL OR status_akun=''")
        if (not con.execute("SELECT 1 FROM admin WHERE role='Owner' LIMIT 1").fetchone()
                and con.execute("SELECT COUNT(*) FROM admin").fetchone()[0] > 0):
            akun_env = os.environ.get("ADMIN_USERNAME", "").strip()
            kandidat = con.execute("SELECT id_admin FROM admin WHERE LOWER(username)=LOWER(?)",
                                   (akun_env,)).fetchone() if akun_env else None
            if not kandidat:
                kandidat = con.execute("SELECT id_admin FROM admin ORDER BY id_admin LIMIT 1").fetchone()
            con.execute("UPDATE admin SET role='Owner', status_akun='Aktif' WHERE id_admin=?",
                        (kandidat[0],))
            con.execute("INSERT INTO audit_log (username, peran, aksi, detail) "
                        "VALUES ('sistem','-','Owner awal ditetapkan','migrasi peran')")
        if con.execute("SELECT COUNT(*) FROM admin").fetchone()[0] == 0:
            if is_postgres():
                username = os.environ.get("ADMIN_USERNAME", "").strip()
                password = os.environ.get("ADMIN_PASSWORD", "")
                if not 3 <= len(username) <= 32 or not re.fullmatch(r"[A-Za-z0-9_]+", username):
                    raise RuntimeError("Set ADMIN_USERNAME in Streamlit secrets (3-32 letters, numbers, or underscores).")
                if not 8 <= len(password) <= 128:
                    raise RuntimeError("Set ADMIN_PASSWORD in Streamlit secrets (8-128 characters).")
                con.execute("INSERT INTO admin (username, password_admin, nama, role, status_akun) "
                            "VALUES (?,?,?,?,?)",
                            (username, hash_password(password),
                             os.environ.get("ADMIN_NAME", "").strip() or "Owner KlikStudio",
                             "Owner", "Aktif"))
        if con.execute("SELECT COUNT(*) FROM paket_foto").fetchone()[0] == 0:
            con.executemany("INSERT INTO paket_foto (nama_paket, durasi_sesi, harga) VALUES (?,?,?)",
                            [("Paket Solo", 30, 150000), ("Paket Couple", 60, 300000),
                             ("Paket Family", 60, 450000)])
        if seed_contoh and con.execute("SELECT COUNT(*) FROM jadwal_studio").fetchone()[0] == 0:
            id_seed = _id_admin_untuk(con)
            if id_seed:
                cfg = DEFAULT_SETTINGS
                hari_ini = date.today()
                for i in range(7):
                    buat_slot(con, (hari_ini + timedelta(days=i)).isoformat(), to_min(cfg["buka"]),
                              to_min(cfg["tutup"]), int(cfg["durasi"]), int(cfg["jeda"]), id_seed)
    if seed_contoh and not rows("SELECT 1 FROM booking LIMIT 1"):
        _seed_contoh()


def _seed_contoh():
    """Data contoh seperti di presentasi: Rina (Couple) & Dimas (Solo) masih Menunggu."""
    t = date.today().isoformat()
    slots = rows("SELECT * FROM jadwal_studio WHERE tanggal=? ORDER BY jam_mulai", (t,))
    paket = {p["nama_paket"]: p["id_paket"] for p in rows("SELECT * FROM paket_foto")}
    if len(slots) >= 4:
        simpan_booking("Rina Wulandari", "081234567801", paket["Paket Couple"], slots[1]["id_jadwal"], False)
        simpan_booking("Dimas Prakoso", "081234567802", paket["Paket Solo"], slots[2]["id_jadwal"], False)
        simpan_booking("Salsa Amelia", "081234567803", paket["Paket Family"], slots[0]["id_jadwal"], True)

# -*- coding: utf-8 -*-
"""Tes aturan bisnis KlikStudio (P14). Jalankan dari root proyek:

    python -m unittest discover -s tests -v
"""
import sqlite3
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import database as dbx


class KlikStudioDatabaseTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        dbx.DATABASE_URL = ""
        dbx.DB_PATH = Path(self.tmp.name) / "uji.db"
        dbx.init_db(seed_contoh=False)

        ok, msg = dbx.daftar_admin("owner_uji", "rahasia123")
        self.assertTrue(ok, msg)
        self.owner = dbx.autentikasi_admin("owner_uji", "rahasia123")
        self.assertIsNotNone(self.owner)
        self.assertEqual(self.owner["peran"], "Owner")
        self.assertEqual(self.owner["status_akun"], "Aktif")

        ok, msg = dbx.daftar_admin("kepala_uji", "rahasia123")
        self.assertTrue(ok, msg)
        pending = dbx.autentikasi_admin("kepala_uji", "rahasia123")
        self.assertEqual(pending["status_akun"], "Menunggu")
        ok, msg = dbx.setujui_akun(pending["id_admin"], "Kepala", aktor=self.owner)
        self.assertTrue(ok, msg)
        self.admin = dbx.autentikasi_admin("kepala_uji", "rahasia123")
        self.assertIsNotNone(self.admin)
        self.assertEqual(self.admin["peran"], "Kepala")
        self.assertEqual(self.admin["status_akun"], "Aktif")

        ok, msg = dbx.simpan_akun("petugas_uji", "rahasia123", "Petugas", aktor=self.admin)
        self.assertTrue(ok, msg)
        self.kasir = dbx.autentikasi_admin("petugas_uji", "rahasia123")
        self.assertIsNotNone(self.kasir)
        self.assertEqual(self.kasir["peran"], "Petugas")

    def _paket(self):
        return dbx.rows("SELECT * FROM paket_foto ORDER BY durasi_sesi")[0]

    def _slots(self):
        ok, msg, n, _ = dbx.buat_slot_rentang(date(2026, 12, 10), date(2026, 12, 10),
                                              "09:00", "12:00", 60, 0, aktor=self.admin)
        self.assertTrue(ok, msg)
        self.assertEqual(n, 3)
        return dbx.slot_tersedia("2026-12-10", 30)

    def test_password_dihash_dan_login_menolak_sandi_salah(self):
        row = dbx.one("SELECT password_admin FROM admin WHERE username=?", ("owner_uji",))
        self.assertTrue(row["password_admin"].startswith("pbkdf2_sha256$"))
        self.assertNotIn("rahasia123", row["password_admin"])
        self.assertIsNone(dbx.autentikasi_admin("owner_uji", "sandi_salah"))

    def test_slot_otomatis_dan_slot_manual_bertabrakan(self):
        slots = self._slots()
        self.assertEqual([s["jam_mulai"] for s in slots], ["09:00", "10:00", "11:00"])
        ok, msg = dbx.tambah_slot_manual("2026-12-10", "09:30", "10:30", aktor=self.admin)
        self.assertFalse(ok)
        self.assertIn("bertabrakan", msg)

    def test_alur_booking_nota_dan_aturan_status(self):
        slots = self._slots()
        paket = self._paket()
        ok, msg, idb = dbx.simpan_booking("Rina", "081234567801", paket["id_paket"],
                                          slots[0]["id_jadwal"], False, aktor=self.admin)
        self.assertTrue(ok, msg)

        b = dbx.get_booking(idb)
        self.assertEqual(b["status_booking"], "Menunggu")
        self.assertIsNone(b["nomor_antrean"])
        sisa = [s["id_jadwal"] for s in dbx.slot_tersedia("2026-12-10", paket["durasi_sesi"])]
        self.assertNotIn(slots[0]["id_jadwal"], sisa)

        ok, msg = dbx.ubah_status(idb, "Selesai", aktor=self.admin)
        self.assertFalse(ok)
        self.assertIn("Konfirmasi dulu", msg)

        ok, msg = dbx.ubah_status(idb, "Dikonfirmasi", aktor=self.admin)
        self.assertTrue(ok, msg)
        self.assertEqual(dbx.get_booking(idb)["nomor_antrean"], 1)

        ok, msg = dbx.ubah_status(idb, "Selesai", aktor=self.admin)
        self.assertTrue(ok, msg)
        self.assertEqual(dbx.get_booking(idb)["status_booking"], "Selesai")

        ok, msg = dbx.ubah_status(idb, "Dibatalkan", aktor=self.admin)
        self.assertFalse(ok)
        self.assertIn("final", msg)

    def test_pembatalan_melepas_slot(self):
        slots = self._slots()
        paket = self._paket()
        ok, msg, idb = dbx.simpan_booking("Dimas", "081234567802", paket["id_paket"],
                                          slots[1]["id_jadwal"], True, aktor=self.kasir)
        self.assertTrue(ok, msg)
        ok, msg = dbx.ubah_status(idb, "Dibatalkan", aktor=self.admin)
        self.assertTrue(ok, msg)
        sisa = [s["id_jadwal"] for s in dbx.slot_tersedia("2026-12-10", paket["durasi_sesi"])]
        self.assertIn(slots[1]["id_jadwal"], sisa)

    def test_kasir_ditolak_aksi_admin_dan_tercatat_di_jejak(self):
        ok, msg = dbx.simpan_paket("Paket Uji", 45, 100000, aktor=self.kasir)
        self.assertFalse(ok)
        self.assertIn("Ditolak", msg)
        ok, msg = dbx.simpan_pelanggan("Budi", "081234567899", aktor=self.kasir)
        self.assertFalse(ok)
        ok, msg = dbx.simpan_akun("akun_lagi", "rahasia123", "Petugas", aktor=self.kasir)
        self.assertFalse(ok)

        jejak = dbx.list_jejak(50)
        self.assertTrue(any(j["aksi"] == "Akses ditolak" and j["username"] == "petugas_uji"
                            for j in jejak))

        slots = self._slots()
        paket = self._paket()
        ok, msg, _ = dbx.simpan_booking("Sari", "081234567803", paket["id_paket"],
                                        slots[2]["id_jadwal"], True, aktor=self.kasir)
        self.assertTrue(ok, msg)
        jejak = dbx.list_jejak(50)
        self.assertTrue(any(j["aksi"] == "Booking dibuat" and j["username"] == "petugas_uji"
                            for j in jejak))

    def test_petugas_tidak_boleh_membatalkan_hanya_kepala(self):
        slots = self._slots()
        paket = self._paket()
        ok, msg, idb = dbx.simpan_booking("Tina", "081234567804", paket["id_paket"],
                                          slots[0]["id_jadwal"], True, aktor=self.kasir)
        self.assertTrue(ok, msg)

        ok, msg = dbx.ubah_status(idb, "Dibatalkan", aktor=self.kasir)
        self.assertFalse(ok)
        self.assertIn("Ditolak", msg)
        self.assertEqual(dbx.get_booking(idb)["status_booking"], "Dikonfirmasi")
        sisa = [s["id_jadwal"] for s in dbx.slot_tersedia("2026-12-10", paket["durasi_sesi"])]
        self.assertNotIn(slots[0]["id_jadwal"], sisa)

        ok, msg = dbx.ubah_status(idb, "Dibatalkan", aktor=self.admin)
        self.assertTrue(ok, msg)
        self.assertEqual(dbx.get_booking(idb)["status_booking"], "Dibatalkan")

    def test_pendaftar_menunggu_persetujuan_owner(self):
        ok, msg = dbx.daftar_admin("calon_kepala", "rahasia123", nama="Calon Kepala")
        self.assertTrue(ok, msg)
        calon = dbx.autentikasi_admin("calon_kepala", "rahasia123")
        self.assertEqual(calon["status_akun"], "Menunggu")
        self.assertEqual(calon["peran"], "Petugas")
        self.assertEqual(calon["nama"], "Calon Kepala")

        ok, msg = dbx.setujui_akun(calon["id_admin"], "Kepala", aktor=self.admin)
        self.assertFalse(ok)
        self.assertIn("Ditolak", msg)

        ok, msg = dbx.setujui_akun(calon["id_admin"], "Kepala", aktor=self.owner)
        self.assertTrue(ok, msg)
        aktif = dbx.autentikasi_admin("calon_kepala", "rahasia123")
        self.assertEqual(aktif["status_akun"], "Aktif")
        self.assertEqual(aktif["peran"], "Kepala")

        ok, msg = dbx.daftar_admin("calon_ditolak", "rahasia123")
        self.assertTrue(ok, msg)
        ditolak = dbx.autentikasi_admin("calon_ditolak", "rahasia123")
        ok, msg = dbx.tolak_akun(ditolak["id_admin"], aktor=self.owner)
        self.assertTrue(ok, msg)
        self.assertIsNone(dbx.autentikasi_admin("calon_ditolak", "rahasia123"))

    def test_ubah_profil_username_dan_nama(self):
        ok, msg, baru = dbx.ubah_profil(self.kasir, "petugas_ubah", "Ziyada")
        self.assertTrue(ok, msg)
        self.assertEqual(baru["username"], "petugas_ubah")
        self.assertEqual(baru["nama"], "Ziyada")
        self.assertIsNone(dbx.autentikasi_admin("petugas_uji", "rahasia123"))
        self.assertIsNotNone(dbx.autentikasi_admin("petugas_ubah", "rahasia123"))

        ok, msg, _ = dbx.ubah_profil(self.kasir, "owner_uji", "Bentrok")
        self.assertFalse(ok)
        self.assertIn("dipakai", msg)

        ok, msg, _ = dbx.ubah_profil(self.kasir, "nama ada spasi", "X")
        self.assertFalse(ok)

        ok, msg, _ = dbx.ubah_profil(None, "tanpa_sesi", "X")
        self.assertFalse(ok)

    def test_ganti_sandi_dan_kelola_akun_owner(self):
        ok, msg = dbx.ganti_sandi(self.kasir, "sandi_salah", "sandibaru123")
        self.assertFalse(ok)
        ok, msg = dbx.ganti_sandi(self.kasir, "rahasia123", "sandibaru123")
        self.assertTrue(ok, msg)
        self.assertIsNone(dbx.autentikasi_admin("petugas_uji", "rahasia123"))
        self.assertIsNotNone(dbx.autentikasi_admin("petugas_uji", "sandibaru123"))

        ok, msg = dbx.ubah_peran(self.kasir["id_admin"], "Kepala", aktor=self.kasir)
        self.assertFalse(ok)
        ok, msg = dbx.ubah_peran(self.kasir["id_admin"], "Kepala", aktor=self.owner)
        self.assertTrue(ok, msg)
        self.assertEqual(dbx.autentikasi_admin("petugas_uji", "sandibaru123")["peran"], "Kepala")

        ok, msg = dbx.hapus_akun(self.owner["id_admin"], aktor=self.owner)
        self.assertFalse(ok)
        ok, msg = dbx.simpan_akun("petugas_baru", "rahasia123", "Petugas", aktor=self.owner)
        self.assertTrue(ok, msg)
        baru = dbx.autentikasi_admin("petugas_baru", "rahasia123")
        ok, msg = dbx.hapus_akun(baru["id_admin"], aktor=self.admin)
        self.assertFalse(ok)
        ok, msg = dbx.hapus_akun(baru["id_admin"], aktor=self.owner)
        self.assertTrue(ok, msg)
        self.assertIsNone(dbx.autentikasi_admin("petugas_baru", "rahasia123"))

        slots = self._slots()
        paket = self._paket()
        dbx.simpan_booking("Joko", "081234567805", paket["id_paket"],
                           slots[0]["id_jadwal"], True, aktor=self.kasir)
        ok, msg = dbx.hapus_akun(self.kasir["id_admin"], aktor=self.owner)
        self.assertFalse(ok)
        self.assertIn("booking", msg)

    def test_rekap_periode_cocok_dengan_transaksi(self):
        slots = self._slots()
        paket = self._paket()
        dbx.simpan_booking("Rina", "081234567801", paket["id_paket"],
                           slots[0]["id_jadwal"], True, aktor=self.admin)
        dbx.simpan_booking("Dimas", "081234567802", paket["id_paket"],
                           slots[1]["id_jadwal"], False, aktor=self.admin)

        rina = next(b for b in dbx.list_booking("j.tanggal='2026-12-10'")
                    if b["nama_pelanggan"] == "Rina")
        ok, msg = dbx.ubah_status(rina["id_booking"], "Selesai", aktor=self.admin)
        self.assertTrue(ok, msg)

        r = dbx.rekap_periode("2026-12-10", "2026-12-10")
        self.assertEqual(r["total"], 2)
        self.assertEqual(r["status"]["Selesai"], 1)
        self.assertEqual(r["status"]["Menunggu"], 1)
        self.assertEqual(r["pendapatan"], rina["harga"])
        self.assertEqual(r["pendapatan"],
                         sum(b["harga"] for b in r["rows"] if b["status_booking"] == "Selesai"))
        self.assertEqual(r["per_paket"][0][0], paket["nama_paket"])
        self.assertEqual(r["pelanggan_unik"], 2)

    def test_database_lama_mendapat_kolom_peran(self):
        legacy = Path(self.tmp.name) / "lama.db"
        con = sqlite3.connect(legacy)
        con.execute("CREATE TABLE admin (id_admin INTEGER PRIMARY KEY AUTOINCREMENT, "
                    "username TEXT NOT NULL UNIQUE, password_admin TEXT NOT NULL, nama TEXT)")
        con.execute("INSERT INTO admin (username, password_admin) VALUES ('lama','x')")
        con.commit()
        con.close()

        dbx.DB_PATH = legacy
        dbx.init_db(seed_contoh=False)
        akun = dbx.rows("SELECT username, role, status_akun FROM admin")
        self.assertEqual(akun, [{"username": "lama", "role": "Owner", "status_akun": "Aktif"}])

    def test_siapkan_demo_lengkap_idempoten_dan_kasir_ditolak(self):
        ok, msg, _ = dbx.siapkan_demo(aktor=self.kasir)
        self.assertFalse(ok)
        self.assertIn("Ditolak", msg)
        self.assertEqual(dbx.one("SELECT COUNT(*) c FROM booking")["c"], 0)

        ok, msg, _ = dbx.siapkan_demo(aktor=self.admin)
        self.assertTrue(ok, msg)
        self.assertEqual(dbx.one("SELECT COUNT(*) c FROM booking")["c"], 3)
        self.assertEqual(dbx.one("SELECT COUNT(*) c FROM nota_antrean")["c"], 2)
        self.assertEqual(dbx.one("SELECT COUNT(*) c FROM booking WHERE status_booking='Selesai'")["c"], 1)
        self.assertGreater(dbx.rekap_periode("0000-01-01", "9999-12-31")["pendapatan"], 0)

        ok, msg, _ = dbx.siapkan_demo(aktor=self.admin)
        self.assertTrue(ok, msg)
        self.assertEqual(dbx.one("SELECT COUNT(*) c FROM booking")["c"], 3)

    def test_cek_kesehatan_tanpa_gagal_setelah_demo(self):
        dbx.siapkan_demo(aktor=self.admin)
        hasil = dbx.cek_kesehatan()
        self.assertTrue(hasil)
        self.assertEqual([h for h in hasil if h["status"] == "Gagal"], [])

        dbx.catat_uji(self.admin, "uji otomatis")
        self.assertEqual(dbx.list_jejak(5)[0]["aksi"], "Uji aplikasi dijalankan")


if __name__ == "__main__":
    unittest.main()

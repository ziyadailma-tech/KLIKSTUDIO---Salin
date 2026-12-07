# -*- coding: utf-8 -*-
"""Smoke test UI Streamlit (P14): login tampil, menu per peran, halaman P12/P13 terbuka.

    python -m unittest discover -s tests -v
"""
import sys
import unittest
from pathlib import Path

from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

ADMIN = {"id_admin": 9001, "username": "uji_kepala", "nama": "Kepala Uji", "peran": "Kepala",
         "status_akun": "Aktif"}
KASIR = {"id_admin": 9002, "username": "uji_petugas", "nama": "Petugas Uji", "peran": "Petugas",
         "status_akun": "Aktif"}
OWNER = {"id_admin": 9003, "username": "uji_owner", "nama": "Owner Uji", "peran": "Owner",
         "status_akun": "Aktif"}


class KlikStudioAppTest(unittest.TestCase):
    def _app(self, admin=None):
        at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=120)
        if admin is not None:
            at.session_state["admin"] = admin
            at.session_state["menu"] = admin.get("_menu", "")
        at.run()
        self.assertFalse(at.exception, at.exception)
        return at

    def test_halaman_login_tampil(self):
        at = self._app()
        self.assertGreaterEqual(len(at.text_input), 2)
        teks = " ".join(m.value for m in at.markdown)
        self.assertIn("Akses Aplikasi", teks)

    def test_owner_hanya_melihat_laporan_dan_akses(self):
        at = self._app(OWNER)
        opsi = list(at.radio[0].options)
        self.assertEqual(opsi, ["📊  Dasbor & Laporan", "🔐  Akses & Jejak"])

        for menu, penanda in [("📊  Dasbor & Laporan", "Dasbor &amp; Laporan"),
                              ("🔐  Akses & Jejak", "Persetujuan pendaftar baru")]:
            at.session_state["menu"] = menu
            at.run()
            self.assertFalse(at.exception, at.exception)
            teks = " ".join(m.value for m in at.markdown)
            self.assertIn(penanda, teks)

    def test_kepala_melihat_semua_menu_dan_halaman_baru(self):
        at = self._app(ADMIN)
        opsi = list(at.radio[0].options)
        self.assertEqual(len(opsi), 8)
        self.assertIn("📊  Dasbor & Laporan", opsi)
        self.assertIn("🔐  Akses & Jejak", opsi)
        self.assertIn("🧪  Uji & Demo", opsi)

        for menu, penanda in [("📊  Dasbor & Laporan", "Dasbor &amp; Laporan"),
                              ("🔐  Akses & Jejak", "Tambah akun langsung"),
                              ("🧪  Uji & Demo", "Uji Aplikasi")]:
            at.session_state["menu"] = menu
            at.run()
            self.assertFalse(at.exception, at.exception)
            teks = " ".join(m.value for m in at.markdown)
            self.assertIn(penanda, teks)

    def test_petugas_hanya_melihat_menu_operasional(self):
        at = self._app(KASIR)
        opsi = list(at.radio[0].options)
        self.assertEqual(opsi, ["🏠  Beranda", "📝  Booking", "🎟️  Nota Antrean"])

        at.session_state["menu"] = "📝  Booking"
        at.run()
        self.assertFalse(at.exception, at.exception)
        teks = " ".join(m.value for m in at.markdown)
        self.assertIn("Catat pemesanan pelanggan", teks)


if __name__ == "__main__":
    unittest.main()

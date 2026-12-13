"""Uji otomatis HRM: kontrak API, aturan penugasan, KPI, penggajian, kirim ulang, rekrutmen, reset.

Jalankan dari folder Program HRM:  python -m unittest -v
Keuangan diganti mock_keuangan yang dipanggil lewat test client (tanpa jaringan).
"""
import json
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

import requests
from werkzeug.security import generate_password_hash

import auth_web
import klien
import mock_keuangan
from app import create_app

FOLDER = Path(__file__).resolve().parents[1]
SEED = FOLDER / "seed" / "hrm.json"
BASE_KEUANGAN = "http://keuangan.test"
SECRET = {"crm": "s-crm", "scm": "s-scm", "keuangan": "s-keu", "demo": "s-demo"}


class _Resp:
    def __init__(self, r):
        self.status_code = r.status_code
        self._data = self.content = r.get_data()

    def json(self):
        return json.loads(self._data)


class TransporTes:
    """Pengganti requests.request: meneruskan panggilan ke mock Keuangan, atau gagal bila 'mati'."""

    def __init__(self, app_keuangan):
        self.client = app_keuangan.test_client()
        self.mati = False

    def __call__(self, method, url, json=None, headers=None, timeout=None):
        if self.mati or not url.startswith(BASE_KEUANGAN):
            raise requests.ConnectionError("Connection refused")
        return _Resp(self.client.open(url[len(BASE_KEUANGAN):], method=method, json=json, headers=headers))


class UjiHRM(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        cfg = json.loads((FOLDER / "config.contoh.json").read_text(encoding="utf-8"))
        cfg.update(database=str(Path(self.tmp) / "hrm.db"), seed=str(SEED), tanggal_hari_ini="2026-12-31", jam_sekarang="08:00",
                   client_secrets=SECRET, secret_key_flask="uji",
                   akun_web={"username": "admin", "password_hash": generate_password_hash("sandi-uji-123")})
        cfg["sistem_lain"]["keuangan"].update(base_url=BASE_KEUANGAN, client_secret="s-hrm-di-keuangan")
        self.app = create_app(cfg)
        auth_web.reset_percobaan()
        self.c = self.app.test_client()
        self.c.post("/login", data={"username": "admin", "password": "sandi-uji-123"})
        self.mock = mock_keuangan.create_app("s-hrm-di-keuangan")
        self.transpor = TransporTes(self.mock)
        self._asli = klien._kirim
        klien._kirim = self.transpor
        klien.reset_cache()

    def tearDown(self):
        klien._kirim = self._asli
        klien.reset_cache()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def token(self, client):
        r = self.c.post("/oauth/token", json={"client_id": client, "client_secret": SECRET[client]})
        self.assertEqual(r.status_code, 200, r.get_json())
        return {"Authorization": "Bearer " + r.get_json()["access_token"]}

    def tugas(self, dari, divisi, ref, tenggat="2026-12-20", client=None):
        return self.c.post("/v1/tugas", headers=self.token(client or dari),
                           json={"ref": ref, "dari": dari, "divisi": divisi, "tenggat": tenggat, "judul": f"Tugas {ref}"})

    def form(self, url, **data):
        return self.c.post(url, data=data)

    def semua_skor(self, skor, periode="2026-12"):
        with self.app.app_context():
            from db import get_db
            ids = [r[0] for r in get_db().execute("SELECT karyawan_id FROM karyawan")]
        return self.form(f"/kpi/{periode}/nilai-atasan", **{f"skor_{i}": str(skor) for i in ids})

    def query(self, sql, *args):
        with self.app.app_context():
            from db import get_db
            return get_db().execute(sql, args).fetchall()

    def test_token_dan_health(self):
        self.assertEqual(self.c.get("/v1/health").status_code, 200)
        r = self.c.post("/oauth/token", json={"client_id": "crm", "client_secret": "salah"})
        self.assertEqual(r.status_code, 401)
        self.assertIn("error", r.get_json())
        self.assertEqual(self.c.get("/v1/karyawan").status_code, 401)
        body = self.c.post("/oauth/token", json={"client_id": "crm", "client_secret": "s-crm"}).get_json()
        self.assertEqual(body["token_type"], "Bearer")
        self.assertEqual(body["expires_in"], 900)

    def test_karyawan(self):
        h = self.token("crm")
        r = self.c.get("/v1/karyawan?divisi=LIS", headers=h)
        self.assertEqual([k["karyawan_id"] for k in r.get_json()], ["EMP-010", "EMP-011", "EMP-012"])
        self.assertNotIn("gaji_pokok", r.get_json()[0])
        self.assertEqual(len(self.c.get("/v1/karyawan?divisi=SUP&status=aktif", headers=h).get_json()), 4)
        self.assertEqual(self.c.get("/v1/karyawan?divisi=XYZ", headers=h).status_code, 400)
        self.assertEqual(self.c.get("/v1/karyawan/EMP-011", headers=h).get_json()["nama"], "Dimas Pratama")
        self.assertEqual(self.c.get("/v1/karyawan/EMP-999", headers=h).status_code, 404)

    def test_pembagian_tugas(self):
        r = self.tugas("scm", "LIS", "LIC-003-2026-12")
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.get_json(), {"tugas_id": "TSK-0001", "karyawan_id": "EMP-011",
                                        "nama_karyawan": "Dimas Pratama", "status": "baru"})
        # Jihan (Licensing Manager) tidak pernah ditunjuk, Kartika sedang cuti
        self.assertEqual(self.tugas("scm", "LIS", "LIC-004-2026-12").get_json()["karyawan_id"], "EMP-011")
        self.assertEqual(self.tugas("scm", "LIS", "LIC-006-2026-12").get_json()["karyawan_id"], "EMP-011")
        self.assertEqual(self.tugas("crm", "SUP", "TIK-0004").get_json()["karyawan_id"], "EMP-013")

        dup = self.tugas("scm", "LIS", "LIC-003-2026-12")
        self.assertEqual(dup.status_code, 409)
        self.assertEqual(dup.get_json()["tugas_id"], "TSK-0001")
        self.assertEqual(self.tugas("crm", "LIS", "X-1", client="scm").status_code, 400)  # dari != token
        self.assertEqual(self.tugas("scm", "ABC", "X-2").status_code, 400)
        self.assertEqual(self.tugas("scm", "LIS", "X-3", tenggat="20-12-2026").status_code, 400)

        for kid in ("EMP-021", "EMP-022"):
            self.form("/cuti", karyawan_id=kid, jenis="cuti", tanggal_mulai="2026-12-31", tanggal_selesai="2027-01-05")
        tanpa = self.c.post("/v1/tugas", headers=self.token("scm"),
                            json={"ref": "X-4", "dari": "scm", "divisi": "HR", "tenggat": "2026-12-20", "judul": "x"})
        self.assertEqual(tanpa.status_code, 400)

        self.form("/cuti", karyawan_id="EMP-011", jenis="cuti", tanggal_mulai="2026-12-31", tanggal_selesai="2027-01-05")
        hanya_manager = self.tugas("scm", "LIS", "X-5")
        self.assertEqual(hanya_manager.status_code, 400)
        self.assertIn("selain manager", hanya_manager.get_json()["error"])

        g = self.c.get("/v1/tugas/TSK-0001", headers=self.token("scm")).get_json()
        self.assertEqual((g["ref"], g["divisi"], g["status"]), ("LIC-003-2026-12", "LIS", "baru"))
        self.assertEqual(self.c.get("/v1/tugas/TSK-9999", headers=self.token("scm")).status_code, 404)

    def test_status_tugas_hanya_maju(self):
        self.tugas("crm", "SUP", "R1")
        self.form("/tugas/TSK-0001/status")
        self.form("/tugas/TSK-0001/status")
        row = self.query("SELECT status, waktu_selesai FROM tugas")[0]
        self.assertEqual(row["status"], "selesai")
        self.assertTrue(row["waktu_selesai"].startswith("2026-12-31"))

    def test_tugas_scm_tidak_dimajukan_dari_web(self):
        self.tugas("scm", "LIS", "NEG-0001")
        self.form("/tugas/TSK-0001/status")
        self.assertIn("diperbarui otomatis oleh SCM", self._flash())
        self.assertEqual(self.query("SELECT status FROM tugas")[0][0], "baru")
        halaman = self.c.get("/tugas").get_data(as_text=True)
        self.assertIn("Diperbarui SCM", halaman)
        self.assertNotIn("Mulai kerjakan", halaman)

    def ubah_status(self, tugas_id, client="scm", **body):
        return self.c.put(f"/v1/tugas/{tugas_id}/status", json=body, headers=self.token(client))

    def test_status_tugas_lewat_api(self):
        self.tugas("scm", "LIS", "NEG-0001")
        self.assertEqual(self.ubah_status("TSK-0001", client="crm", status="dikerjakan").status_code, 401)
        for salah in ({"status": "batal"}, {"status": "dikerjakan", "hasil": "berhasil"},
                      {"status": "selesai", "hasil": "sukses"}, {"status": "selesai", "catatan": "x" * 501},
                      {"status": "selesai", "catatan": 5}, {}):
            self.assertEqual(self.ubah_status("TSK-0001", **salah).status_code, 400, salah)
        self.assertEqual(self.c.put("/v1/tugas/TSK-0001/status", data="x", headers=self.token("scm")).status_code, 400)
        self.assertEqual(self.ubah_status("TSK-9999", status="dikerjakan").status_code, 404)

        r = self.ubah_status("TSK-0001", status="dikerjakan")
        self.assertEqual((r.status_code, r.get_json()["status"]), (200, "dikerjakan"))
        ulang = self.ubah_status("TSK-0001", status="dikerjakan")
        self.assertEqual((ulang.status_code, ulang.get_json()["status"]), (409, "dikerjakan"))

        r = self.ubah_status("TSK-0001", status="selesai", hasil="berhasil", catatan="Kontrak baru LIC-008")
        j = r.get_json()
        self.assertEqual((r.status_code, j["status"], j["hasil"], j["catatan"]),
                         (200, "selesai", "berhasil", "Kontrak baru LIC-008"))
        self.assertTrue(j["waktu_selesai"].startswith("2026-12-31"))
        self.assertEqual(self.ubah_status("TSK-0001", status="selesai", hasil="gagal").status_code, 409)
        self.assertEqual(self.ubah_status("TSK-0001", status="dikerjakan").status_code, 409)
        self.assertEqual(self.c.get("/v1/tugas/TSK-0001", headers=self.token("scm")).get_json()["hasil"], "berhasil")

        # Dari baru boleh langsung selesai (misalnya negosiasi dibatalkan sebelum dimulai)
        self.tugas("scm", "LIS", "NEG-0002")
        r = self.ubah_status("TSK-0002", status="selesai", hasil="dibatalkan", catatan="Pemasok menarik penawaran")
        self.assertEqual((r.status_code, r.get_json()["hasil"]), (200, "dibatalkan"))
        halaman = self.c.get("/tugas").get_data(as_text=True)
        self.assertIn("dibatalkan", halaman)
        self.assertIn("Pemasok menarik penawaran", halaman)
        log = self.query("SELECT metode, endpoint, status_code FROM log_api WHERE metode = 'PUT' ORDER BY log_id DESC")[0]
        self.assertEqual(tuple(log), ("PUT", "/v1/tugas/TSK-0002/status", 200))

    def test_database_lama_mendapat_kolom_baru(self):
        import sqlite3
        lama = Path(self.tmp) / "lama.db"
        conn = sqlite3.connect(lama)
        conn.execute("""CREATE TABLE tugas (tugas_id TEXT PRIMARY KEY, ref TEXT NOT NULL, dari TEXT NOT NULL,
                        divisi_id TEXT NOT NULL, karyawan_id TEXT NOT NULL, judul TEXT NOT NULL, tenggat TEXT NOT NULL,
                        status TEXT NOT NULL, dibuat_pada TEXT NOT NULL, diubah_pada TEXT NOT NULL, waktu_selesai TEXT,
                        UNIQUE (dari, ref))""")
        conn.commit()
        conn.close()
        cfg = dict(self.app.config["HRM"], database=str(lama))
        app = create_app(cfg)
        with app.app_context():
            from db import get_db
            kolom = {r["name"] for r in get_db().execute("PRAGMA table_info(tugas)")}
        self.assertTrue({"hasil", "catatan"} <= kolom)

    def test_gaji_tanpa_bonus_sama_dengan_seed(self):
        self.form("/penggajian/2026-12/hitung")
        self.assertIn("Hitung KPI dulu", self._flash())
        self.semua_skor(1)  # A = 20, K = 100 -> nilai 60 -> cukup, bonus 0
        self.form("/kpi/2026-12/hitung")
        kartika = self.query("SELECT kategori FROM penilaian_kinerja WHERE karyawan_id = 'EMP-010'")[0]
        self.assertEqual(kartika["kategori"], "tidak_dinilai")
        self.form("/penggajian/2026-12/hitung")
        p = self.query("SELECT * FROM penggajian")[0]
        self.assertEqual((p["jumlah"], p["jumlah_karyawan"], p["status"]), (312180000, 22, "menunggu_bayar"))
        isi = json.loads(self.query("SELECT isi_pesan FROM antrean_kirim")[0][0])
        self.assertEqual({r["divisi"]: r["jumlah"] for r in isi["rincian_divisi"]}["LIS"], 44550000)
        self.assertEqual(sum(r["jumlah"] for r in isi["rincian_divisi"]), isi["jumlah"])

    def test_kpi_dengan_tugas_dan_alpa(self):
        self.tugas("scm", "LIS", "R1", tenggat="2026-12-31")          # Dimas, nanti selesai tepat waktu
        self.tugas("scm", "LIS", "R2", tenggat="2026-12-20")          # Dimas, dibatalkan -> tidak dihitung
        self.tugas("crm", "SUP", "T1", tenggat="2026-12-20")          # Lukman, terbuka & lewat tenggat
        self.ubah_status("TSK-0001", status="selesai", hasil="berhasil")
        self.ubah_status("TSK-0002", status="selesai", hasil="dibatalkan")
        # Aturan "tanpa check-in = alpa" berlaku mulai 28 Des; semua check-in 28-30 Des,
        # kecuali Dimas: 29 tidak check-in (alpa), 30 sakit (dicatat HR)
        self.app.config["HRM"]["absensi"]["presensi_mulai"] = "2026-12-28"
        self.presensi_semua(["2026-12-28", "2026-12-29", "2026-12-30"], kecuali={("EMP-011", "2026-12-29"), ("EMP-011", "2026-12-30")})
        self.form("/cuti", karyawan_id="EMP-011", jenis="sakit", tanggal_mulai="2026-12-30", alasan="Demam")
        self.semua_skor(4)
        self.form("/kpi/2026-12/hitung")
        d = self.query("SELECT * FROM penilaian_kinerja WHERE karyawan_id = 'EMP-011'")[0]
        # 22 hari kerja sampai 30 Des (31 Des belum check-in, belum dihitung), 1 sakit -> efektif 21,
        # 1 alpa -> K = 20/21*100 = 95,24; T = 100; A = 80
        self.assertAlmostEqual(d["nilai_k"], 95.24, places=2)
        self.assertEqual((d["tugas_dinilai"], d["nilai_t"], d["nilai_a"]), (1, 100, 80))
        self.assertAlmostEqual(d["nilai_akhir"], 92.57, places=2)
        self.assertEqual((d["kategori"], d["bonus"]), ("sangat_baik", 1150000))
        j = self.query("SELECT * FROM penilaian_kinerja WHERE karyawan_id = 'EMP-013'")[0]
        self.assertEqual(j["nilai_t"], 0)        # 0.4*0 + 0.3*100 + 0.3*80 = 54 -> kurang
        self.assertEqual((j["kategori"], j["bonus"]), ("kurang", 0))
        b = self.query("SELECT * FROM penilaian_kinerja WHERE karyawan_id = 'EMP-002'")[0]
        self.assertEqual((b["nilai_akhir"], b["kategori"], b["bonus"]), (90, "sangat_baik", 1600000))

    def presensi_semua(self, tanggal, kecuali=(), jam="08:30"):
        with self.app.app_context():
            from db import get_db
            for (kid,) in get_db().execute("SELECT karyawan_id FROM karyawan"):
                for t in tanggal:
                    if (kid, t) not in kecuali:
                        get_db().execute("INSERT INTO presensi VALUES (?, ?, ?, '17:00', 'portal')", (kid, t, jam))

    # ----- Portal Absen -----

    def karyawan(self, kid="EMP-001", password=None):
        c = self.app.test_client()
        c.post("/absen/masuk", data={"username": kid, "password": password or kid.lower().replace("-", "")})
        return c

    def atur(self, **nilai):
        self.app.config["HRM"].update(nilai)

    def status_hari(self, kid, tanggal):
        with self.app.app_context():
            from datetime import date
            from db import get_db
            from layanan import presensi
            k = get_db().execute("SELECT * FROM karyawan WHERE karyawan_id = ?", (kid,)).fetchone()
            d = date.fromisoformat(tanggal)
            return presensi.status_harian(get_db(), k, d, d)[0]

    def test_login_portal_absen(self):
        tamu = self.app.test_client()
        self.assertIn("/absen/masuk", tamu.get("/absen").headers["Location"])
        self.assertIn("salah", tamu.post("/absen/masuk", data={"username": "EMP-001", "password": "emp002"},
                                         follow_redirects=True).get_data(as_text=True))
        arif = self.karyawan("emp-001")  # huruf kecil tetap diterima
        self.assertIn("Check-in", arif.get("/absen").get_data(as_text=True))
        self.assertIn("/login", arif.get("/tugas").headers["Location"])  # bukan halaman HR
        # Kartika sedang cuti: ditolak
        self.assertIn("tercatat cuti hari ini", self.app.test_client().post("/absen/masuk", data={"username": "EMP-010", "password": "emp010"},
                                                                   follow_redirects=True).get_data(as_text=True))
        # HR dan karyawan bisa login bersamaan; keluar dari salah satu tidak mengeluarkan yang lain
        arif.post("/login", data={"username": "admin", "password": "sandi-uji-123"})
        self.assertEqual((arif.get("/tugas").status_code, arif.get("/absen").status_code), (200, 200))
        arif.post("/logout")
        self.assertEqual((arif.get("/tugas").status_code, arif.get("/absen").status_code), (302, 200))

    def test_check_in_check_out(self):
        arif = self.karyawan("EMP-001")
        self.atur(jam_sekarang="05:59")
        arif.post("/absen/check-in")
        self.atur(jam_sekarang="08:47")
        arif.post("/absen/check-out")  # belum check-in
        self.assertEqual(self.query("SELECT COUNT(*) FROM presensi")[0][0], 0)
        arif.post("/absen/check-in")
        self.atur(jam_sekarang="09:30")
        arif.post("/absen/check-in")  # kedua kali ditolak
        self.assertEqual(self.status_hari("EMP-001", "2026-12-31")["status"], "hadir")
        self.karyawan("EMP-002").post("/absen/check-in")
        self.assertEqual(self.status_hari("EMP-002", "2026-12-31")["status"], "terlambat")
        self.atur(jam_sekarang="17:05")
        arif.post("/absen/check-out")
        arif.post("/absen/check-out")
        self.assertEqual(tuple(self.query("SELECT jam_masuk, jam_pulang FROM presensi WHERE karyawan_id = 'EMP-001'")[0]),
                         ("08:47", "17:05"))
        # Lewat 12:00: check-in ditutup dan yang belum check-in langsung alpa
        self.assertEqual(self.status_hari("EMP-003", "2026-12-31")["status"], "alpa")
        self.karyawan("EMP-003").post("/absen/check-in")
        self.assertEqual(self.query("SELECT COUNT(*) FROM presensi WHERE karyawan_id = 'EMP-003'")[0][0], 0)
        self.atur(jam_sekarang="11:00")
        self.assertEqual(self.status_hari("EMP-003", "2026-12-31")["status"], "belum_absen")
        halaman = self.c.get("/absensi").get_data(as_text=True)
        self.assertIn("Kehadiran hari ini", halaman)
        self.assertIn("08:47", halaman)
        # Sabtu: hari libur
        self.atur(tanggal_hari_ini="2027-01-02")
        self.karyawan("EMP-004").post("/absen/check-in")
        self.assertEqual(self.query("SELECT COUNT(*) FROM presensi WHERE karyawan_id = 'EMP-004'")[0][0], 0)

    def test_tidak_check_out_dan_alpa_hari_lalu(self):
        self.app.config["HRM"]["absensi"]["presensi_mulai"] = "2026-12-29"
        with self.app.app_context():
            from db import get_db
            get_db().execute("INSERT INTO presensi VALUES ('EMP-001', '2026-12-29', '08:10', NULL, 'portal')")
        self.assertEqual(self.status_hari("EMP-001", "2026-12-29")["status"], "hadir")
        self.assertEqual(self.status_hari("EMP-001", "2026-12-30")["status"], "alpa")
        self.assertEqual(self.status_hari("EMP-001", "2026-12-28")["status"], "hadir")  # sebelum presensi_mulai
        with self.app.app_context():
            from layanan import presensi
            arif = [r for r in presensi.rekap("2026-12") if r["k"]["karyawan_id"] == "EMP-001"][0]
        self.assertEqual((arif["alpa"], arif["tidak_checkout"]), (1, 1))

    def test_izin_sakit_cuti_satu_form(self):
        self.app.config["HRM"]["absensi"]["presensi_mulai"] = "2026-12-21"
        self.assertEqual(self.status_hari("EMP-003", "2026-12-24")["status"], "alpa")
        for salah in ({"jenis": "alpa"}, {"jenis": "hadir"}, {"alasan": ""}, {"tanggal_selesai": "2026-12-20"}):
            self.form("/cuti", **{"karyawan_id": "EMP-003", "jenis": "sakit", "tanggal_mulai": "2026-12-24",
                                  "alasan": "Demam", **salah})
        self.assertEqual(self.query("SELECT COUNT(*) FROM cuti WHERE karyawan_id = 'EMP-003'")[0][0], 0)
        # Surat dokter menyusul: sakit untuk tanggal lalu, satu catatan untuk satu rentang
        self.form("/cuti", karyawan_id="EMP-003", jenis="sakit", tanggal_mulai="2026-12-24",
                  tanggal_selesai="2026-12-28", alasan="Demam, surat dokter")
        self.assertEqual(self.query("SELECT jenis, sumber FROM cuti WHERE karyawan_id = 'EMP-003'")[0][:], ("sakit", "hr"))
        self.assertEqual(self.status_hari("EMP-003", "2026-12-24")["status"], "sakit")
        self.assertEqual(self.status_hari("EMP-003", "2026-12-26")["status"], "libur")
        # Tanggal yang sudah tercatat tidak bisa dicatat lagi
        self.form("/cuti", karyawan_id="EMP-003", jenis="izin", tanggal_mulai="2026-12-28", alasan="x")
        self.assertIn("sudah tercatat sakit", self._flash())
        # Cuti tidak wajib beralasan
        self.form("/cuti", karyawan_id="EMP-004", jenis="cuti", tanggal_mulai="2027-01-04", tanggal_selesai="2027-01-05")
        self.assertEqual(self.query("SELECT jenis FROM cuti WHERE karyawan_id = 'EMP-004'")[0][0], "cuti")
        # Izin hari ini: status cuti (SCM melihat cuti), tidak bisa check-in, tidak diberi tugas; besok aktif lagi
        self.form("/cuti", karyawan_id="EMP-011", jenis="izin", tanggal_mulai="2026-12-31", alasan="Urusan keluarga")
        self.c.get("/karyawan")
        self.assertEqual(self.c.get("/v1/karyawan/EMP-011", headers=self.token("scm")).get_json()["status"], "cuti")
        self.assertIn("tercatat izin hari ini", self.app.test_client().post(
            "/absen/masuk", data={"username": "EMP-011", "password": "emp011"}, follow_redirects=True).get_data(as_text=True))
        self.assertEqual(self.tugas("scm", "LIS", "R1").status_code, 400)  # Kartika cuti, Dimas izin, Jihan manager
        self.assertEqual(self.status_hari("EMP-011", "2026-12-31")["status"], "izin")
        # Salah input bisa dihapus; status kembali aktif bila tidak ada catatan lain hari ini
        cid = self.query("SELECT cuti_id FROM cuti WHERE karyawan_id = 'EMP-011'")[0][0]
        self.form(f"/cuti/{cid}/hapus")
        self.assertEqual(self.query("SELECT status FROM karyawan WHERE karyawan_id = 'EMP-011'")[0][0], "aktif")
        cid = self.query("SELECT cuti_id FROM cuti WHERE karyawan_id = 'EMP-003'")[0][0]
        self.form(f"/cuti/{cid}/hapus")
        self.assertEqual(self.status_hari("EMP-003", "2026-12-24")["status"], "alpa")
        # Catatan dari data awal tidak bisa dihapus dari sini
        cid = self.query("SELECT cuti_id FROM cuti WHERE karyawan_id = 'EMP-010'")[0][0]
        self.form(f"/cuti/{cid}/hapus")
        self.assertIn("tidak bisa dihapus", self._flash())
        halaman = self.c.get("/absensi").get_data(as_text=True)
        self.assertIn("Catat izin / sakit / cuti", halaman)
        self.assertIn("Izin, sakit, dan cuti", halaman)

    def test_cuti_berakhir_otomatis(self):
        # Cuti dari pengajuan SCM (sakit) dan cuti catatan HR: berakhir otomatis setelah tanggal selesai
        self.assertEqual(self.ajukan_cuti(id_pegawai="EMP-011", jenis_cuti="sakit", tanggal_mulai="2026-12-31",
                                          tanggal_selesai="2027-01-01").status_code, 201)
        self.form("/pengajuan-cuti/CUT-0001/setujui")
        self.form("/cuti", karyawan_id="EMP-014", tanggal_mulai="2026-12-31", tanggal_selesai="2026-12-31")
        self.c.get("/karyawan")
        status = lambda kid: self.query("SELECT status FROM karyawan WHERE karyawan_id = ?", kid)[0][0]
        self.assertEqual((status("EMP-011"), status("EMP-014"), status("EMP-010")), ("cuti", "cuti", "cuti"))
        self.assertEqual(self.status_hari("EMP-011", "2026-12-31")["status"], "sakit")  # di rekap tercatat sakit
        self.assertEqual(self.query("SELECT jenis, sumber FROM cuti WHERE karyawan_id = 'EMP-011'")[0][:], ("sakit", "pengajuan"))
        self.atur(tanggal_hari_ini="2027-01-04")
        self.c.get("/karyawan")
        # Semua berakhir otomatis, termasuk Kartika (cuti dari data awal sampai 31 Des)
        self.assertEqual((status("EMP-011"), status("EMP-014"), status("EMP-010")), ("aktif", "aktif", "aktif"))
        self.karyawan("EMP-011").post("/absen/check-in")
        self.assertEqual(self.query("SELECT COUNT(*) FROM presensi WHERE karyawan_id = 'EMP-011'")[0][0], 1)

    def test_pemetaan_jenis_scm(self):
        # SCM 'penting' -> izin di HRM; catatan HR 'sakit' -> riwayat SCM 'sakit'
        self.assertEqual(self.ajukan_cuti(id_pegawai="EMP-011", jenis_cuti="penting", tanggal_mulai="2027-01-04",
                                          tanggal_selesai="2027-01-04").status_code, 201)
        self.form("/pengajuan-cuti/CUT-0001/setujui")
        self.assertEqual(self.query("SELECT jenis FROM cuti WHERE karyawan_id = 'EMP-011'")[0][0], "izin")
        self.form("/cuti", karyawan_id="EMP-012", jenis="sakit", tanggal_mulai="2026-12-30", alasan="Flu")
        r = self.c.get("/v1/cuti?id_pegawai=EMP-012", headers=self.token("scm")).get_json()["cuti"]
        self.assertEqual([(c["jenis_cuti"], c["status"], c["sumber"]) for c in r], [("sakit", "disetujui", "hrm")])

    def test_isi_contoh_presensi(self):
        with self.app.app_context():
            from db import get_db
            get_db().execute("INSERT INTO presensi VALUES ('EMP-001', '2026-12-01', '07:55', NULL, 'portal')")
        self.form("/absensi/isi-contoh")
        self.assertIn("Contoh presensi diisi", self._flash())
        pertama = [tuple(r) for r in self.query("SELECT * FROM presensi ORDER BY karyawan_id, tanggal")]
        self.form("/absensi/isi-contoh")
        self.assertEqual([tuple(r) for r in self.query("SELECT * FROM presensi ORDER BY karyawan_id, tanggal")], pertama)
        self.assertIn(("EMP-001", "2026-12-01", "07:55", None, "portal"), pertama)  # check-in asli tidak ditimpa
        self.assertEqual(self.query("SELECT COUNT(*) FROM presensi WHERE karyawan_id = 'EMP-010'")[0][0], 0)  # cuti
        self.assertGreater(self.query("SELECT COUNT(*) FROM presensi WHERE jam_masuk > '09:00'")[0][0], 0)
        self.semua_skor(3)
        self.form("/kpi/2026-12/hitung")
        nilai_k = {r[0] for r in self.query("SELECT nilai_k FROM penilaian_kinerja WHERE dinilai = 1")}
        self.assertGreater(len(nilai_k), 3)  # nilai kehadiran kini berbeda-beda
        self.form("/reset")
        self.assertEqual(self.query("SELECT COUNT(*) FROM presensi")[0][0], 0)

    def test_database_lama_absensi_dan_cuti(self):
        lama = Path(self.tmp) / "lama4.db"
        shutil.copy(self.app.config["HRM"]["database"], lama)
        conn = sqlite3.connect(lama)
        conn.execute("DROP TABLE presensi")
        conn.execute("UPDATE cuti SET sumber = NULL")
        conn.commit()
        conn.close()
        app = create_app(dict(self.app.config["HRM"], database=str(lama)))
        with app.app_context():
            from db import get_db
            self.assertEqual(get_db().execute("SELECT sumber FROM cuti WHERE karyawan_id = 'EMP-010'").fetchone()[0], "seed")
            self.assertEqual(get_db().execute("SELECT COUNT(*) FROM presensi").fetchone()[0], 0)

    def test_halaman_portal_tampil(self):
        self.assertEqual(self.karyawan("EMP-001").get("/absen").status_code, 200)
        self.assertEqual(self.app.test_client().get("/absen/masuk").status_code, 200)

    def test_hitung_kpi_ulang_membatalkan_gaji_belum_dikirim(self):
        self.semua_skor(1)
        self.form("/kpi/2026-12/hitung")
        self.form("/penggajian/2026-12/hitung")
        self.semua_skor(5)
        self.form("/kpi/2026-12/hitung")
        self.assertEqual(self.query("SELECT COUNT(*) FROM penggajian")[0][0], 0)
        self.form("/penggajian/2026-12/hitung")
        self.assertGreater(self.query("SELECT jumlah FROM penggajian")[0][0], 312180000)

    def siap_kirim(self):
        self.semua_skor(1)
        self.form("/kpi/2026-12/hitung")
        self.form("/penggajian/2026-12/hitung")

    def status_kirim(self):
        return self.query("SELECT status_kirim, kesalahan_terakhir FROM antrean_kirim")[0]

    def test_kirim_bayar_dan_idempoten(self):
        self.siap_kirim()
        self.form("/penggajian/2026-12/kirim")
        self.assertEqual(self.status_kirim()["status_kirim"], "terkirim")
        self.form("/penggajian/2026-12/hitung")  # ditolak: isi sudah dikunci
        self.assertIn("dikunci", self._flash())
        self.form("/kpi/2026-12/hitung")
        self.assertIn("dikunci", self._flash())

        put = {"status": "dibayar", "dibayar_pada": "2026-12-25"}
        self.assertEqual(self.c.put("/v1/penggajian/GAJI-2026-12/status", json=put, headers=self.token("scm")).status_code, 401)
        h = self.token("keuangan")
        r1 = self.c.put("/v1/penggajian/GAJI-2026-12/status", json=put, headers=h)
        r2 = self.c.put("/v1/penggajian/GAJI-2026-12/status", json=put, headers=h)
        self.assertEqual((r1.status_code, r2.status_code), (200, 200))
        self.assertEqual(r1.get_json(), r2.get_json())
        self.assertEqual(r1.get_json()["status"], "dibayar")
        self.assertEqual(self.c.put("/v1/penggajian/GAJI-2026-11/status", json=put, headers=h).status_code, 404)
        self.assertEqual(self.c.put("/v1/penggajian/GAJI-2026-12/status", json={"status": "x"}, headers=h).status_code, 400)

        self.form("/penggajian/2026-12/cek-beban")
        self.assertIn("Cocok", self._flash())

    def test_unduh_pdf_dari_keuangan(self):
        self.siap_kirim()
        r = self.c.get("/penggajian/2026-12/pdf")
        self.assertEqual(r.status_code, 302)
        self.assertIn("belum terkirim", self._flash())
        self.assertIn("Unduh voucher gaji (PDF)", self.c.get("/penggajian?periode=2026-12").get_data(as_text=True))

        self.form("/penggajian/2026-12/kirim")
        r = self.c.get("/penggajian/2026-12/pdf")
        self.assertEqual((r.status_code, r.mimetype), (200, "application/pdf"))
        self.assertTrue(r.data.startswith(b"%PDF"))
        self.assertIn(b"Voucher utang gaji", r.data)
        self.assertIn("GAJI-2026-12.pdf", r.headers["Content-Disposition"])
        log = self.query("SELECT metode, endpoint, status_code FROM log_api WHERE arah = 'keluar' ORDER BY log_id DESC")[0]
        self.assertEqual(tuple(log), ("GET", "/v1/penggajian/GAJI-2026-12/pdf", 200))

        self.c.put("/v1/penggajian/GAJI-2026-12/status", json={"status": "dibayar", "dibayar_pada": "2026-12-25"},
                   headers=self.token("keuangan"))
        self.assertIn("Unduh bukti bayar (PDF)", self.c.get("/penggajian?periode=2026-12").get_data(as_text=True))

        self.transpor.mati = True
        r = self.c.get("/penggajian/2026-12/pdf")
        self.assertEqual(r.status_code, 302)
        self.assertIn("tidak dapat dihubungi", self._flash())

    def test_rincian_pegawai_dikirim_ke_keuangan(self):
        self.semua_skor(5)  # K = 100, A = 100 -> sangat baik, bonus 10%
        self.form("/kpi/2026-12/hitung")
        self.form("/penggajian/2026-12/hitung")
        self.form("/penggajian/2026-12/kirim")
        self.assertEqual(self.status_kirim()["status_kirim"], "terkirim")  # lolos validasi mock Keuangan

        isi = json.loads(self.query("SELECT isi_pesan FROM antrean_kirim")[0][0])
        rp = isi["rincian_pegawai"]
        self.assertEqual(len(rp), isi["jumlah_karyawan"])
        self.assertEqual(len({r["id_pegawai"] for r in rp}), len(rp))
        self.assertEqual(sum(r["total"] for r in rp), isi["jumlah"])
        for r in rp:
            self.assertEqual(r["gaji_pokok"] + r["tunjangan"] - r["potongan"], r["total"])

        arif = next(r for r in rp if r["id_pegawai"] == "EMP-001")
        self.assertEqual((arif["nama"], arif["divisi"], arif["gaji_pokok"]), ("Arif Setiawan", "ENG", 25000000))
        self.assertEqual(arif["bonus_kpi"], 2500000)
        self.assertEqual(arif["tunjangan"], 2500000 + 2500000)
        self.assertEqual(arif["total"], 25000000 + 2500000 + 2500000)
        kartika = next(r for r in rp if r["id_pegawai"] == "EMP-010")  # cuti sebulan penuh: tidak dinilai
        self.assertEqual(kartika["bonus_kpi"], 0)

    def test_keuangan_mati_lalu_kirim_ulang(self):
        self.siap_kirim()
        self.transpor.mati = True
        self.form("/penggajian/2026-12/kirim")
        s = self.status_kirim()
        self.assertEqual(s["status_kirim"], "gagal")
        self.assertIn("502", s["kesalahan_terakhir"])
        self.assertEqual(self.query("SELECT status FROM penggajian")[0][0], "menunggu_bayar")
        self.transpor.mati = False
        self.form("/penggajian/2026-12/kirim-ulang")
        self.assertEqual(self.status_kirim()["status_kirim"], "terkirim")
        log = self.query("SELECT endpoint, status_code FROM log_api WHERE arah = 'keluar' ORDER BY log_id")
        # Saat mati, permintaan token sudah gagal (502); setelah hidup: token 200 lalu penggajian 201.
        self.assertEqual([(r["endpoint"], r["status_code"]) for r in log],
                         [("/oauth/token", 502), ("/oauth/token", 200), ("/v1/penggajian", 201)])

    def test_kirim_ulang_mendapat_409(self):
        self.siap_kirim()
        self.form("/penggajian/2026-12/kirim")
        with self.app.app_context():  # simulasikan respons pertama hilang di jalan
            from db import get_db
            get_db().execute("UPDATE antrean_kirim SET status_kirim = 'gagal'")
        self.form("/penggajian/2026-12/kirim-ulang")
        self.assertEqual(self.status_kirim()["status_kirim"], "terkirim")
        self.assertIn("409", self._flash())

    def test_token_kedaluwarsa_diminta_ulang(self):
        self.siap_kirim()
        klien._token_cache["keuangan"] = ("token-basi", 9e12)  # 401 dari Keuangan -> minta token baru
        self.form("/penggajian/2026-12/kirim")
        self.assertEqual(self.status_kirim()["status_kirim"], "terkirim")

    def test_jabatan_harus_dari_daftar_divisi(self):
        # Lowongan: jabatan ketik bebas atau milik divisi lain ditolak.
        self.form("/lowongan", divisi_id="LIS", jabatan="Manajer Lisensi", kuota="1", gaji_pokok="9000000")
        self.assertIn("tidak tersedia untuk divisi LIS", self._flash())
        self.form("/lowongan", divisi_id="LIS", jabatan="Support Agent", kuota="1", gaji_pokok="9000000")
        self.assertIn("tidak tersedia", self._flash())
        self.assertEqual(self.query("SELECT COUNT(*) FROM lowongan")[0][0], 0)
        # Tambah karyawan juga diperiksa.
        self.form("/karyawan", nama="X", divisi_id="ENG", jabatan="Kurator Musik", email="x@contoh.id",
                  tanggal_masuk="2026-12-01", gaji_pokok="8000000", tunjangan="0")
        self.assertIn("tidak tersedia untuk divisi ENG", self._flash())
        # Data lama di luar daftar tetap bisa disimpan selama divisi dan jabatannya tidak diganti.
        with self.app.app_context():
            from db import get_db
            get_db().execute("UPDATE karyawan SET jabatan = 'Backend Dev' WHERE karyawan_id = 'EMP-002'")
        k = self.query("SELECT * FROM karyawan WHERE karyawan_id = 'EMP-002'")[0]
        isian = dict(nama=k["nama"], divisi_id="ENG", jabatan="Backend Dev", email=k["email"],
                     tanggal_masuk=k["tanggal_masuk"], gaji_pokok=str(k["gaji_pokok"]), tunjangan=str(k["tunjangan"]), status="aktif")
        self.form("/karyawan/EMP-002/ubah", nama="Bagas W", **{x: y for x, y in isian.items() if x != "nama"})
        self.assertEqual(self.query("SELECT nama FROM karyawan WHERE karyawan_id = 'EMP-002'")[0][0], "Bagas W")
        self.form("/karyawan/EMP-002/ubah", nama="Bagas W", **{**{x: y for x, y in isian.items() if x != "nama"}, "divisi_id": "SUP"})
        self.assertIn("tidak tersedia untuk divisi SUP", self._flash())
        # Form menampilkan pilihan per divisi, bukan isian bebas.
        halaman = self.c.get("/rekrutmen").get_data(as_text=True)
        self.assertRegex(halaman, r'<option value="Licensing Manager" data-divisi="LIS"\s*>')
        self.assertNotIn('<input name="jabatan"', halaman)
        self.assertIn("Backend Dev (lama)", self.c.get("/karyawan/EMP-002/ubah").get_data(as_text=True))

    def lamar(self, nama, email, lowongan="LOW-001", **lain):
        tamu = self.app.test_client()  # halaman Karir tanpa login
        return tamu.post(f"/karir/{lowongan}", data={"nama": nama, "email": email, "telepon": "081234567890", **lain})

    def test_rekrutmen_dari_karir_sampai_karyawan(self):
        self.form("/lowongan", divisi_id="SUP", jabatan="Support Agent", kuota="1", gaji_pokok="0")
        self.assertIn("lebih dari 0", self._flash())
        self.form("/lowongan", divisi_id="SUP", jabatan="Support Agent", kuota="1", gaji_pokok="7.000.000",
                  deskripsi="Menjawab keluhan pelanggan")
        tamu = self.app.test_client()
        daftar = tamu.get("/karir").get_data(as_text=True)
        self.assertIn("Support Agent", daftar)
        self.assertIn("Menjawab keluhan pelanggan", daftar)
        self.assertNotIn("7.000.000", daftar)  # gaji tidak ditampilkan ke publik
        # Lamaran: validasi, lalu berhasil dengan nomor lamaran
        self.assertIn("Format email", self.lamar("Rani", "rani-bukan-email").get_data(as_text=True))
        self.assertIn("Link CV", self.lamar("Rani", "rani@contoh.id", link_cv="javascript:alert(1)").get_data(as_text=True))
        r = self.lamar("Rani", "Rani@Contoh.id", link_cv="https://drive.contoh/cv-rani")
        self.assertEqual(r.status_code, 302)
        self.assertIn("APL-0001", tamu.get(r.headers["Location"]).get_data(as_text=True))
        self.assertIn("sudah pernah melamar", self.lamar("Rani lagi", "rani@contoh.id").get_data(as_text=True))
        self.lamar("Budi", "budi@contoh.id")
        self.lamar("Sari", "sari@contoh.id")
        p = self.query("SELECT * FROM pelamar WHERE pelamar_id = 'APL-0001'")[0]
        self.assertEqual((p["email"], p["sumber"], p["tahap"], p["link_cv"]),
                         ("rani@contoh.id", "karir", "melamar", "https://drive.contoh/cv-rani"))
        halaman = self.c.get("/rekrutmen").get_data(as_text=True)
        self.assertIn("Lihat CV", halaman)
        self.assertIn("<th>Keputusan</th>", halaman)
        self.assertNotIn("Tambah pelamar", halaman)
        # Terima harus lewat interview dulu
        self.form("/pelamar/APL-0001/tahap", aksi="terima")
        self.assertIn("interview dulu", self._flash())
        self.form("/pelamar/APL-0001/tahap", aksi="interview")
        self.assertIn("anggap email pemberitahuan dikirim ke rani@contoh.id", self._flash())
        self.form("/pelamar/APL-0002/tahap", aksi="tolak")
        self.form("/pelamar/APL-0002/tahap", aksi="interview")
        self.assertIn("sudah ditolak", self._flash())
        # Terima -> langsung karyawan dengan gaji lowongan, tunjangan 10%, masuk hari ini
        self.form("/pelamar/APL-0001/tahap", aksi="terima")
        self.assertIn("menjadi karyawan EMP-023", self._flash())
        k = self.query("SELECT * FROM karyawan WHERE karyawan_id = 'EMP-023'")[0]
        self.assertEqual((k["nama"], k["divisi_id"], k["jabatan"], k["email"], k["status"], k["tanggal_masuk"],
                          k["gaji_pokok"], k["tunjangan"]),
                         ("Rani", "SUP", "Support Agent", "rani@contoh.id", "aktif", "2026-12-31", 7000000, 700000))
        # Kuota 1 terpenuhi: lowongan tutup, Sari (masih menunggu) otomatis ditolak, Karir tidak menerima lagi
        self.assertEqual(self.query("SELECT status FROM lowongan")[0][0], "tutup")
        sari = self.query("SELECT tahap, catatan FROM pelamar WHERE pelamar_id = 'APL-0003'")[0]
        self.assertEqual(tuple(sari), ("ditolak", "Kuota terpenuhi"))
        self.assertNotIn("Support Agent", tamu.get("/karir").get_data(as_text=True))
        self.assertNotIn("<th>Keputusan</th>", self.c.get("/rekrutmen").get_data(as_text=True))  # tidak ada yang menunggu
        self.assertEqual(self.lamar("Dodi", "dodi@contoh.id").status_code, 404)
        # Karyawan baru ikut digaji penuh tapi tidak dinilai di bulan pertama.
        self.semua_skor(1)
        self.form("/kpi/2026-12/hitung")
        self.assertEqual(self.query("SELECT kategori FROM penilaian_kinerja WHERE karyawan_id = 'EMP-023'")[0][0], "tidak_dinilai")
        self.form("/penggajian/2026-12/hitung")
        self.assertEqual(self.query("SELECT jumlah FROM penggajian")[0][0], 312180000 + 7700000)

    def test_lowongan_lama_tanpa_gaji_dan_database_lama(self):
        # Lowongan dari versi sebelumnya (tanpa gaji) memakai gaji terendah karyawan berjabatan sama
        with self.app.app_context():
            from db import get_db
            get_db().execute("""INSERT INTO lowongan (lowongan_id, divisi_id, jabatan, kuota, status, dibuat_pada)
                                VALUES ('LOW-001', 'SUP', 'Support Agent', 2, 'buka', '2026-12-01')""")
            get_db().execute("""INSERT INTO pelamar (pelamar_id, lowongan_id, nama, email, tahap, dibuat_pada)
                                VALUES ('APL-0001', 'LOW-001', 'Lama', 'lama@contoh.id', 'seleksi', '2026-12-01')""")
        self.assertIn("2 posisi tersedia", self.app.test_client().get("/karir").get_data(as_text=True))
        self.form("/pelamar/APL-0001/tahap", aksi="interview")
        self.form("/pelamar/APL-0001/tahap", aksi="terima")
        self.assertIn("1 posisi tersedia", self.app.test_client().get("/karir/LOW-001").get_data(as_text=True))
        k = self.query("SELECT gaji_pokok, tunjangan FROM karyawan WHERE karyawan_id = 'EMP-023'")[0]
        self.assertEqual(tuple(k), (6800000, 680000))
        self.assertEqual(self.query("SELECT status FROM lowongan")[0][0], "buka")  # kuota 2, baru terisi 1
        # Database lama tanpa kolom baru ditambah kolomnya otomatis
        lama = Path(self.tmp) / "lama3.db"
        conn = sqlite3.connect(lama)
        conn.execute("""CREATE TABLE lowongan (lowongan_id TEXT PRIMARY KEY, divisi_id TEXT NOT NULL, jabatan TEXT NOT NULL,
                        kuota INTEGER NOT NULL, status TEXT NOT NULL, dibuat_pada TEXT NOT NULL)""")
        conn.execute("""CREATE TABLE pelamar (pelamar_id TEXT PRIMARY KEY, lowongan_id TEXT NOT NULL, nama TEXT NOT NULL,
                        email TEXT NOT NULL, telepon TEXT, tahap TEXT NOT NULL, karyawan_id TEXT, dibuat_pada TEXT NOT NULL)""")
        conn.commit()
        conn.close()
        app = create_app(dict(self.app.config["HRM"], database=str(lama)))
        with app.app_context():
            from db import get_db
            self.assertTrue({"gaji_pokok", "deskripsi"} <= {r["name"] for r in get_db().execute("PRAGMA table_info(lowongan)")})
            self.assertTrue({"link_cv", "sumber", "catatan"} <= {r["name"] for r in get_db().execute("PRAGMA table_info(pelamar)")})

    def ubah_status_karyawan(self, kid, status):
        k = self.query("SELECT * FROM karyawan WHERE karyawan_id = ?", kid)[0]
        self.form(f"/karyawan/{kid}/ubah", nama=k["nama"], divisi_id=k["divisi_id"], jabatan=k["jabatan"], email=k["email"],
                  tanggal_masuk=k["tanggal_masuk"], gaji_pokok=str(k["gaji_pokok"]), tunjangan=str(k["tunjangan"]), status=status)
        return self._flash()

    def test_status_manual_hanya_keluar(self):
        status = lambda kid: self.query("SELECT status FROM karyawan WHERE karyawan_id = ?", kid)[0][0]
        # Aktif/cuti tidak bisa diubah manual: mengikuti catatan izin/sakit/cuti
        self.assertIn("mengikuti catatan izin, sakit, dan cuti", self.ubah_status_karyawan("EMP-010", "aktif"))
        self.assertIn("mengikuti catatan izin, sakit, dan cuti", self.ubah_status_karyawan("EMP-015", "cuti"))
        self.assertEqual((status("EMP-010"), status("EMP-015")), ("cuti", "aktif"))
        self.assertEqual(self.query("SELECT tanggal_selesai FROM cuti WHERE karyawan_id = 'EMP-010'")[0][0], "2026-12-31")
        # Halaman Ubah hanya menawarkan status sekarang dan keluar
        halaman = self.c.get("/karyawan/EMP-015/ubah").get_data(as_text=True)
        self.assertIn("<option selected>aktif</option><option >keluar</option>", halaman)
        self.assertNotIn(">cuti</option>", halaman)
        # Keluar mengisi tanggal keluar dan bersifat final
        self.ubah_status_karyawan("EMP-015", "keluar")
        self.assertEqual(self.query("SELECT status, tanggal_keluar FROM karyawan WHERE karyawan_id = 'EMP-015'")[0][:],
                         ("keluar", "2026-12-31"))
        self.assertIn("keluar", self.ubah_status_karyawan("EMP-015", "aktif"))
        # Tombol Mulai/Akhiri cuti sudah tidak ada
        self.assertEqual(self.c.post("/karyawan/EMP-014/mulai-cuti").status_code, 404)
        self.assertEqual(self.c.post("/karyawan/EMP-010/status", data={"status": "aktif"}).status_code, 404)
        self.assertNotIn("Status karyawan", self.c.get("/absensi").get_data(as_text=True))

    def test_cuti_hari_ini_langsung_berlaku(self):
        # Catat cuti mulai hari ini lewat form: status langsung cuti
        self.form("/cuti", karyawan_id="EMP-014", jenis="cuti", tanggal_mulai="2026-12-31", tanggal_selesai="2027-01-07")
        self.c.get("/absensi")
        self.assertEqual(self.query("SELECT status FROM karyawan WHERE karyawan_id = 'EMP-014'")[0][0], "cuti")
        # Mega tidak lagi ditunjuk untuk tugas SUP
        self.assertNotEqual(self.tugas("crm", "SUP", "T-1").get_json()["karyawan_id"], "EMP-014")
        # KPI menghitung hari cuti dari catatan itu: Mega cuti 31 Des, sisa 22 hari kerja efektif
        self.semua_skor(3)
        self.form("/kpi/2026-12/hitung")
        catatan = self.query("SELECT catatan FROM penilaian_kinerja WHERE karyawan_id = 'EMP-014'")[0][0]
        self.assertTrue(catatan.startswith("22 hari kerja efektif"), catatan)

    def test_cuti_terjadwal_mulai_otomatis(self):
        self.form("/cuti", karyawan_id="EMP-011", tanggal_mulai="2027-01-04", tanggal_selesai="2027-01-05")
        self.c.get("/karyawan")
        self.assertEqual(self.query("SELECT status FROM karyawan WHERE karyawan_id = 'EMP-011'")[0][0], "aktif")
        # Cuti yang tanggalnya sudah tiba: status ikut cuti otomatis
        self.form("/cuti", karyawan_id="EMP-011", tanggal_mulai="2026-12-31", tanggal_selesai="2027-01-02")
        self.c.get("/karyawan")
        self.assertEqual(self.query("SELECT status FROM karyawan WHERE karyawan_id = 'EMP-011'")[0][0], "cuti")
        self.assertEqual(self.tugas("scm", "LIS", "R1").status_code, 400)  # Kartika & Dimas cuti, Jihan manager
        # Setelah tanggal selesai (cuti 4-5 Jan juga sudah lewat) kembali aktif
        self.atur(tanggal_hari_ini="2027-01-06")
        self.c.get("/karyawan")
        self.assertEqual(self.query("SELECT status FROM karyawan WHERE karyawan_id = 'EMP-011'")[0][0], "aktif")

    def ajukan_cuti(self, client="scm", **ubah):
        body = {"sumber": "SCM", "id_pegawai": "EMP-011", "jenis_cuti": "tahunan", "tanggal_mulai": "2027-01-11",
                "tanggal_selesai": "2027-01-13", "alasan": "Liburan keluarga", **ubah}
        return self.c.post("/v1/cuti", json=body, headers=self.token(client))

    def test_pengajuan_cuti_lewat_api(self):
        r = self.ajukan_cuti()
        self.assertEqual(r.status_code, 201, r.get_json())
        j = r.get_json()
        self.assertEqual((j["id_cuti"], j["id_pegawai"], j["nama"], j["status"], j["sumber"]),
                         ("CUT-0001", "EMP-011", "Dimas Pratama", "diajukan", "scm"))
        dobel = self.ajukan_cuti()
        self.assertEqual((dobel.status_code, dobel.get_json()["id_cuti"]), (409, "CUT-0001"))
        self.assertEqual(self.ajukan_cuti(tanggal_mulai="2027-01-13", tanggal_selesai="2027-01-15").status_code, 409)
        self.assertEqual(self.ajukan_cuti(client="demo").status_code, 401)  # hanya sistem lain
        for salah in ({"jenis_cuti": "liburan"}, {"tanggal_selesai": "2027-01-01"}, {"tanggal_mulai": "2026-12-30"},
                      {"tanggal_mulai": "11-01-2027"}, {"jenis_cuti": ""}):
            self.assertEqual(self.ajukan_cuti(**salah).status_code, 400, salah)
        self.assertEqual(self.ajukan_cuti(id_pegawai="EMP-999").status_code, 404)
        self.assertEqual(self.c.post("/v1/cuti", data="x", headers=self.token("scm")).status_code, 400)
        # Kartika sudah tercatat cuti sampai 31 Des (dari seed)
        kartika = self.ajukan_cuti(id_pegawai="EMP-010", tanggal_mulai="2026-12-31", tanggal_selesai="2027-01-02")
        self.assertEqual(kartika.status_code, 400)
        self.assertIn("sudah tercatat cuti", kartika.get_json()["error"])

        h = self.token("scm")
        riwayat = self.c.get("/v1/cuti?id_pegawai=EMP-011", headers=h).get_json()
        self.assertEqual([(c["id_cuti"], c["status"]) for c in riwayat["cuti"]], [("CUT-0001", "diajukan")])
        dari_hr = self.c.get("/v1/cuti?id_pegawai=EMP-010", headers=h).get_json()["cuti"]
        self.assertEqual([(c["id_cuti"][:4], c["status"], c["sumber"]) for c in dari_hr], [("HRM-", "disetujui", "hrm")])
        self.assertEqual(self.c.get("/v1/cuti", headers=h).status_code, 400)
        self.assertEqual(self.c.get("/v1/cuti?id_pegawai=EMP-999", headers=h).status_code, 404)
        self.assertEqual(self.c.get("/v1/cuti?id_pegawai=EMP-011", headers=self.token("demo")).status_code, 401)

    def test_pengajuan_cuti_dari_crm_dan_keuangan(self):
        for client, kid, id_cuti in (("crm", "EMP-011", "CUT-0001"), ("keuangan", "EMP-012", "CUT-0002")):
            r = self.ajukan_cuti(client=client, id_pegawai=kid)
            self.assertEqual(r.status_code, 201, r.get_json())
            self.assertEqual((r.get_json()["id_cuti"], r.get_json()["sumber"]), (id_cuti, client))
            riwayat = self.c.get(f"/v1/cuti?id_pegawai={kid}", headers=self.token(client)).get_json()["cuti"]
            self.assertEqual([c["id_cuti"] for c in riwayat], [id_cuti])
        # Tanggal yang bentrok ditolak dari sistem mana pun
        self.assertEqual(self.ajukan_cuti(client="scm", id_pegawai="EMP-011").status_code, 409)
        halaman = self.c.get("/absensi").get_data(as_text=True)
        self.assertIn('<span class="chip keuangan">KEUANGAN</span>', halaman)

    def test_persetujuan_cuti_di_hrm(self):
        self.assertEqual(self.ajukan_cuti(id_pegawai="EMP-012", tanggal_mulai="2026-12-31", tanggal_selesai="2027-01-02").status_code, 201)
        self.assertEqual(self.ajukan_cuti(id_pegawai="EMP-011").status_code, 201)
        self.assertEqual(self.ajukan_cuti(id_pegawai="EMP-013").status_code, 201)
        self.assertIn("CUT-0001", self.c.get("/absensi").get_data(as_text=True))

        # Mulai hari ini: cuti tercatat dan status langsung cuti
        self.form("/pengajuan-cuti/CUT-0001/setujui", catatan_hr="Sudah koordinasi")
        self.assertIn("status menjadi cuti", self._flash())
        self.assertEqual(self.query("SELECT status FROM karyawan WHERE karyawan_id = 'EMP-012'")[0][0], "cuti")
        c = self.query("SELECT * FROM cuti WHERE karyawan_id = 'EMP-012'")[0]
        self.assertEqual((c["tanggal_mulai"], c["tanggal_selesai"]), ("2026-12-31", "2027-01-02"))
        self.assertIn("CUT-0001", c["keterangan"])
        r = self.c.get("/v1/cuti?id_pegawai=EMP-012", headers=self.token("scm")).get_json()["cuti"]
        self.assertEqual([(x["id_cuti"], x["status"], x["catatan_hr"]) for x in r], [("CUT-0001", "disetujui", "Sudah koordinasi")])
        # Tugas LIS ke Dimas (manager tidak ditunjuk)
        self.assertEqual(self.tugas("scm", "LIS", "R1").get_json()["karyawan_id"], "EMP-011")

        # Cuti di masa depan: tercatat, status belum berubah
        self.form("/pengajuan-cuti/CUT-0002/setujui")
        self.assertEqual(self.query("SELECT status FROM karyawan WHERE karyawan_id = 'EMP-011'")[0][0], "aktif")
        self.assertEqual(self.query("SELECT COUNT(*) FROM cuti WHERE karyawan_id = 'EMP-011'")[0][0], 1)

        self.form("/pengajuan-cuti/CUT-0003/tolak", catatan_hr="Tim sedang kurang orang")
        self.assertEqual(self.query("SELECT status, catatan_hr FROM pengajuan_cuti WHERE id_cuti = 'CUT-0003'")[0][:],
                         ("ditolak", "Tim sedang kurang orang"))
        self.form("/pengajuan-cuti/CUT-0003/setujui")
        self.assertIn("sudah ditolak", self._flash())
        self.assertEqual(self.ajukan_cuti(id_pegawai="EMP-013").status_code, 201)  # yang ditolak tidak menghalangi


        self.form("/reset")
        self.assertEqual(self.query("SELECT COUNT(*) FROM pengajuan_cuti")[0][0], 0)

    def test_reset_demo(self):
        self.tugas("scm", "LIS", "R1")
        self.form("/lowongan", divisi_id="SUP", jabatan="Support Agent", kuota="1", gaji_pokok="7000000")
        h_demo = self.token("demo")
        self.assertEqual(self.c.post("/v1/demo/reset", headers=self.token("crm")).status_code, 401)
        self.assertEqual(self.c.post("/v1/demo/reset", headers=h_demo).status_code, 200)
        self.assertEqual(self.query("SELECT COUNT(*) FROM tugas")[0][0], 0)
        self.assertEqual(self.query("SELECT COUNT(*) FROM karyawan")[0][0], 22)
        self.assertEqual(self.tugas("scm", "LIS", "R1").get_json()["tugas_id"], "TSK-0001")
        self.assertEqual(self.c.get("/v1/karyawan/EMP-001", headers=h_demo).status_code, 200)  # token tetap berlaku

    def test_halaman_web_tampil(self):
        self.tugas("scm", "LIS", "R1")
        self.siap_kirim()
        for url in ("/tugas", "/karyawan", "/karyawan/EMP-001/ubah", "/absensi", "/kpi", "/penggajian",
                    "/rekrutmen", "/log-api", "/karir"):
            self.assertEqual(self.c.get(url).status_code, 200, url)
        self.assertEqual(self.c.get("/").status_code, 302)
        self.assertEqual(self.c.get("/status-koneksi").get_json(), {"crm": False, "scm": False, "keuangan": True})

    def test_login_wajib_untuk_halaman_web(self):
        tamu = self.app.test_client()
        r = tamu.get("/penggajian?periode=2026-12")
        self.assertEqual(r.status_code, 302)
        self.assertIn("/login?next=/penggajian", r.headers["Location"].replace("%3F", "?").replace("%3D", "="))
        self.assertEqual(tamu.post("/reset").status_code, 302)                 # aksi juga dilindungi
        self.assertEqual(tamu.get("/log-api").status_code, 401)
        self.assertEqual(tamu.get("/login").status_code, 200)
        # API untuk sistem lain tidak butuh login, tetap memakai token
        self.assertEqual(tamu.get("/v1/health").status_code, 200)
        h = {"Authorization": "Bearer " + tamu.post("/oauth/token", json={"client_id": "crm", "client_secret": "s-crm"}).get_json()["access_token"]}
        self.assertEqual(tamu.get("/v1/karyawan/EMP-001", headers=h).status_code, 200)

    def test_login_benar_salah_dan_keluar(self):
        tamu = self.app.test_client()
        r = tamu.post("/login", data={"username": "admin", "password": "salah"})
        self.assertEqual(r.status_code, 200)
        self.assertIn("salah", r.get_data(as_text=True))
        r = tamu.post("/login", data={"username": "admin", "password": "sandi-uji-123", "next": "/kpi"})
        self.assertEqual((r.status_code, r.headers["Location"]), (302, "/kpi"))
        self.assertEqual(tamu.get("/kpi").status_code, 200)
        r = tamu.post("/login", data={"username": "admin", "password": "sandi-uji-123", "next": "//situs-lain.contoh"})
        self.assertEqual(r.status_code, 302)  # sudah login -> ke Tugas, bukan ke situs luar
        self.assertNotIn("situs-lain", r.headers["Location"])
        tamu.post("/logout")
        self.assertEqual(tamu.get("/kpi").status_code, 302)

    def test_login_dikunci_setelah_5_kali_gagal(self):
        tamu = self.app.test_client()
        for _ in range(5):
            tamu.post("/login", data={"username": "admin", "password": "salah"})
        r = tamu.post("/login", data={"username": "admin", "password": "sandi-uji-123"})
        self.assertEqual(r.status_code, 200)
        self.assertIn("Terlalu banyak percobaan", r.get_data(as_text=True))

    def _flash(self):
        with self.c.session_transaction() as s:
            pesan = " ".join(p for _, p in s.get("_flashes", []))
            s.pop("_flashes", None)
        return pesan


if __name__ == "__main__":
    unittest.main()

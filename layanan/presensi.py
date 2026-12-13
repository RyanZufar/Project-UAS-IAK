"""Presensi: check-in / check-out dari Portal Absen, izin/sakit dari HR, dan status harian untuk KPI.

Pembagian peran:
  - karyawan hanya check-in dan check-out (Portal Absen /absen);
  - HR hanya mencatat izin dan sakit (dengan alasan);
  - sistem menentukan hadir, terlambat, dan alpa.

Status setiap hari ditentukan dengan urutan berikut (aturan pertama yang cocok dipakai):
  1. Sabtu/Minggu -> libur; sebelum tanggal masuk atau sesudah tanggal keluar -> di luar masa kerja
  2. ada catatan cuti -> cuti (cuti hasil pengajuan berjenis sakit/izin -> sakit/izin)
  3. ada catatan izin/sakit dari HR -> izin / sakit
  4. check-in sampai jam batas masuk (09:00) -> hadir
  5. check-in sesudah jam batas masuk -> terlambat
  6. hari sudah lewat, atau hari ini sudah lewat jam tutup (12:00), tanpa check-in -> alpa
     (hanya mulai tanggal presensi_mulai; hari sebelumnya dianggap hadir karena portal belum ada)
  7. hari ini sebelum jam tutup, belum check-in -> belum absen
  8. hari yang belum terjadi -> belum
Status dihitung dari data setiap kali dibutuhkan, tidak disimpan.
"""
import hashlib
from datetime import date, timedelta

import waktu
from db import cfg, get_db, transaksi
from layanan import GagalLayanan
from layanan.karyawan import ambil_karyawan

JENIS_HR = ("izin", "sakit")
KOLOM_REKAP = ("hadir", "terlambat", "alpa", "izin", "sakit", "cuti")
_BAWAAN = {"jam_buka_absen": "06:00", "jam_batas_masuk": "09:00", "jam_tutup_absen": "12:00", "presensi_mulai": None}
BATAS_RENTANG = 31


def pengaturan():
    return {**_BAWAAN, **(cfg().get("absensi") or {})}


def presensi_mulai(conn=None):
    dari_config = waktu.tanggal_valid(pengaturan().get("presensi_mulai") or "")
    if dari_config:
        return dari_config
    conn = conn or get_db()
    row = conn.execute("SELECT nilai FROM pengaturan WHERE kunci = 'presensi_mulai'").fetchone()
    return (waktu.tanggal_valid(row["nilai"]) if row else None) or waktu.hari_ini()


def hari_kerja(tanggal):
    return tanggal.weekday() < 5


def _status_masuk(jam_masuk):
    return "hadir" if jam_masuk <= pengaturan()["jam_batas_masuk"] else "terlambat"


def status_harian(conn, k, awal, akhir):
    """Daftar status per tanggal (awal..akhir inklusif) untuk satu baris karyawan."""
    atur = pengaturan()
    hari, jam = waktu.hari_ini(), waktu.jam_sekarang()
    mulai = presensi_mulai(conn)
    masuk = date.fromisoformat(k["tanggal_masuk"])
    keluar = date.fromisoformat(k["tanggal_keluar"]) if k["tanggal_keluar"] else None
    rentang = (k["karyawan_id"], awal.isoformat(), akhir.isoformat())
    catatan = {r["tanggal"]: r for r in conn.execute(
        "SELECT * FROM absensi WHERE karyawan_id = ? AND tanggal BETWEEN ? AND ?", rentang)}
    presensi = {r["tanggal"]: r for r in conn.execute(
        "SELECT * FROM presensi WHERE karyawan_id = ? AND tanggal BETWEEN ? AND ?", rentang)}
    cuti = conn.execute(
        """SELECT c.tanggal_mulai, c.tanggal_selesai, p.jenis_cuti FROM cuti c
             LEFT JOIN pengajuan_cuti p ON p.cuti_id = c.cuti_id
            WHERE c.karyawan_id = ? AND c.tanggal_selesai >= ? AND c.tanggal_mulai <= ?""", rentang).fetchall()

    hasil, d = [], awal
    while d <= akhir:
        t = d.isoformat()
        p = presensi.get(t)
        b = {"tanggal": t, "jam_masuk": p["jam_masuk"] if p else None, "jam_pulang": p["jam_pulang"] if p else None,
             "tidak_checkout": bool(p and not p["jam_pulang"] and d < hari), "catatan": None}
        c = next((x for x in cuti if x["tanggal_mulai"] <= t <= x["tanggal_selesai"]), None)
        if not hari_kerja(d):
            b["status"] = "libur"
        elif d < masuk or (keluar and d > keluar):
            b["status"] = "di_luar"
        elif c:
            b["status"] = c["jenis_cuti"] if c["jenis_cuti"] in JENIS_HR else "cuti"
        elif t in catatan:
            b.update(status=catatan[t]["keterangan"], catatan=catatan[t]["alasan"])
        elif p:
            b["status"] = _status_masuk(p["jam_masuk"])
        elif d < hari or (d == hari and jam > atur["jam_tutup_absen"]):
            b["status"] = "alpa" if d >= mulai else "hadir"
            b["catatan"] = None if d >= mulai else "sebelum Portal Absen dipakai"
        elif d == hari:
            b["status"] = "belum_absen"
        else:
            b["status"] = "belum"
        hasil.append(b)
        d += timedelta(days=1)
    return hasil


def hitung(daftar):
    jumlah = {s: 0 for s in KOLOM_REKAP}
    for b in daftar:
        if b["status"] in jumlah:
            jumlah[b["status"]] += 1
    jumlah["tidak_checkout"] = sum(1 for b in daftar if b["tidak_checkout"])
    return jumlah


def _karyawan_periode(conn, awal, akhir):
    return conn.execute(
        """SELECT k.* FROM karyawan k JOIN divisi d USING (divisi_id)
            WHERE k.tanggal_masuk <= ? AND (k.tanggal_keluar IS NULL OR k.tanggal_keluar >= ?)
            ORDER BY d.urutan, k.karyawan_id""", (akhir.isoformat(), awal.isoformat())).fetchall()


def rekap(periode):
    """Rekap per karyawan sampai hari ini (hari mendatang belum dihitung)."""
    conn = get_db()
    awal, akhir = waktu.batas_periode(periode)
    batas = min(akhir, waktu.hari_ini())
    return [{"k": k, **hitung(status_harian(conn, k, awal, batas) if batas >= awal else [])}
            for k in _karyawan_periode(conn, awal, akhir)]


def kehadiran_hari_ini():
    conn = get_db()
    hari = waktu.hari_ini()
    return [{"k": k, **status_harian(conn, k, hari, hari)[0]} for k in conn.execute(
        """SELECT k.* FROM karyawan k JOIN divisi d USING (divisi_id)
            WHERE k.status != 'keluar' ORDER BY d.urutan, k.karyawan_id""")]


# ----- Portal Absen -----

def status_saya(karyawan_id):
    conn = get_db()
    hari = waktu.hari_ini()
    return status_harian(conn, ambil_karyawan(conn, karyawan_id), hari, hari)[0]


def check_in(karyawan_id):
    conn = get_db()
    atur = pengaturan()
    hari, jam = waktu.hari_ini(), waktu.jam_sekarang()
    with transaksi(conn):
        k = ambil_karyawan(conn, karyawan_id)
        if k["status"] != "aktif":
            raise GagalLayanan(f"Kamu berstatus {k['status']}, jadi tidak bisa absen")
        b = status_harian(conn, k, hari, hari)[0]
        if b["status"] == "libur":
            raise GagalLayanan("Hari ini hari libur")
        if b["jam_masuk"]:
            raise GagalLayanan(f"Kamu sudah check-in jam {b['jam_masuk']}")
        if b["status"] in ("cuti", "izin", "sakit"):
            raise GagalLayanan(f"Hari ini kamu tercatat {b['status']}")
        if jam < atur["jam_buka_absen"]:
            raise GagalLayanan(f"Check-in baru dibuka jam {atur['jam_buka_absen']}")
        if jam > atur["jam_tutup_absen"]:
            raise GagalLayanan(f"Batas check-in hari ini sudah lewat ({atur['jam_tutup_absen']})")
        conn.execute("INSERT INTO presensi (karyawan_id, tanggal, jam_masuk, sumber) VALUES (?, ?, ?, 'portal')",
                     (karyawan_id, hari.isoformat(), jam))
    return _status_masuk(jam), jam


def check_out(karyawan_id):
    conn = get_db()
    hari, jam = waktu.hari_ini().isoformat(), waktu.jam_sekarang()
    with transaksi(conn):
        p = conn.execute("SELECT * FROM presensi WHERE karyawan_id = ? AND tanggal = ?", (karyawan_id, hari)).fetchone()
        if not p:
            raise GagalLayanan("Check-in dulu sebelum check-out")
        if p["jam_pulang"]:
            raise GagalLayanan(f"Kamu sudah check-out jam {p['jam_pulang']}")
        conn.execute("UPDATE presensi SET jam_pulang = ? WHERE karyawan_id = ? AND tanggal = ?", (jam, karyawan_id, hari))
    return jam


# ----- Izin / sakit oleh HR -----

def catat_izin_sakit(form):
    """Satu catatan per hari kerja di rentang tanggal (Sabtu/Minggu dilewati). Boleh tanggal lalu
    (surat dokter menyusul) maupun tanggal ke depan."""
    conn = get_db()
    kid = (form.get("karyawan_id") or "").strip()
    jenis = (form.get("jenis") or "").strip()
    mulai = waktu.tanggal_valid((form.get("tanggal_mulai") or "").strip())
    selesai = waktu.tanggal_valid((form.get("tanggal_selesai") or "").strip()) or mulai
    alasan = (form.get("alasan") or "").strip()
    k = ambil_karyawan(conn, kid)
    if k["status"] == "keluar":
        raise GagalLayanan(f"{k['nama']} sudah keluar")
    if jenis not in JENIS_HR:
        raise GagalLayanan("Jenis harus izin atau sakit")
    if not mulai:
        raise GagalLayanan("Tanggal mulai harus berformat YYYY-MM-DD")
    if selesai < mulai:
        raise GagalLayanan("Tanggal selesai tidak boleh mendahului tanggal mulai")
    if (selesai - mulai).days >= BATAS_RENTANG:
        raise GagalLayanan(f"Rentang izin/sakit paling lama {BATAS_RENTANG} hari")
    if not alasan:
        raise GagalLayanan("Alasan wajib diisi")
    hari = [d for d in (mulai + timedelta(days=i) for i in range((selesai - mulai).days + 1)) if hari_kerja(d)]
    if not hari:
        raise GagalLayanan("Rentang tanggal itu hanya berisi Sabtu/Minggu")
    with transaksi(conn):
        for d in hari:
            conn.execute("""INSERT INTO absensi (karyawan_id, tanggal, keterangan, alasan, dicatat_pada) VALUES (?, ?, ?, ?, ?)
                            ON CONFLICT (karyawan_id, tanggal) DO UPDATE SET keterangan = excluded.keterangan,
                                alasan = excluded.alasan, dicatat_pada = excluded.dicatat_pada""",
                         (kid, d.isoformat(), jenis, alasan, waktu.sekarang()))
    return k["nama"], jenis, len(hari)


def hapus_izin_sakit(absensi_id):
    conn = get_db()
    with transaksi(conn):
        a = conn.execute("""SELECT a.*, k.nama FROM absensi a JOIN karyawan k USING (karyawan_id)
                             WHERE a.absensi_id = ?""", (absensi_id,)).fetchone()
        if not a:
            raise GagalLayanan("Catatan tidak ditemukan", 404)
        conn.execute("DELETE FROM absensi WHERE absensi_id = ?", (absensi_id,))
    return a["nama"], a["keterangan"], a["tanggal"]


def daftar_izin_sakit(periode):
    awal, akhir = waktu.batas_periode(periode)
    return get_db().execute(
        """SELECT a.*, k.nama FROM absensi a JOIN karyawan k USING (karyawan_id)
           WHERE a.tanggal BETWEEN ? AND ? ORDER BY a.tanggal DESC, a.karyawan_id""",
        (awal.isoformat(), akhir.isoformat())).fetchall()


# ----- Contoh data untuk demo -----

def _acak(*bagian):
    return int(hashlib.sha1("|".join(bagian).encode()).hexdigest(), 16)


def _geser(jam, menit):
    j, m = map(int, jam.split(":"))
    total = max(0, min(23 * 60 + 59, j * 60 + m + menit))
    return f"{total // 60:02d}:{total % 60:02d}"


def isi_contoh():
    """Mengisi contoh check-in/out untuk hari kerja yang sudah lewat di bulan berjalan: sekitar 85% hadir,
    10% terlambat, 5% tanpa check-in (alpa); sebagian kecil tanpa check-out. Hasilnya selalu sama,
    dan check-in asli, izin/sakit, serta cuti tidak ditimpa. Aturan alpa ikut berlaku mulai awal bulan."""
    conn = get_db()
    hari = waktu.hari_ini()
    awal, akhir = hari.replace(day=1), hari - timedelta(days=1)
    if akhir < awal:
        raise GagalLayanan("Belum ada hari yang lewat di bulan ini")
    batas = pengaturan()["jam_batas_masuk"]
    jumlah = {"hadir": 0, "terlambat": 0, "alpa": 0}
    with transaksi(conn):
        conn.execute("DELETE FROM presensi WHERE sumber = 'contoh' AND tanggal BETWEEN ? AND ?",
                     (awal.isoformat(), akhir.isoformat()))
        conn.execute("""INSERT INTO pengaturan (kunci, nilai) VALUES ('presensi_mulai', ?)
                        ON CONFLICT (kunci) DO UPDATE SET nilai = MIN(nilai, excluded.nilai)""", (awal.isoformat(),))
        for k in _karyawan_periode(conn, awal, akhir):
            for b in status_harian(conn, k, awal, akhir):
                if b["status"] not in ("alpa", "hadir") or b["jam_masuk"]:
                    continue  # libur, cuti, izin/sakit, di luar masa kerja, atau sudah check-in sendiri
                n = _acak(k["karyawan_id"], b["tanggal"]) % 100
                if n < 5:
                    jumlah["alpa"] += 1
                    continue
                if n < 15:
                    masuk, status = _geser(batas, 5 + n * 6), "terlambat"
                else:
                    masuk, status = _geser(batas, -10 - n % 70), "hadir"
                pulang = None if n % 37 == 0 else _geser(masuk, 8 * 60 + 30 + n % 40)
                conn.execute("""INSERT INTO presensi (karyawan_id, tanggal, jam_masuk, jam_pulang, sumber)
                                VALUES (?, ?, ?, ?, 'contoh')""", (k["karyawan_id"], b["tanggal"], masuk, pulang))
                jumlah[status] += 1
    return jumlah

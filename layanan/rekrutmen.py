"""Rekrutmen: lowongan, lamaran dari halaman Karir, tahap pelamar, dan penerimaan menjadi karyawan.

Alur: HR membuat lowongan (dengan gaji pokok) -> orang luar melamar di /karir -> HR memilih
Interview atau Tolak -> setelah wawancara, Terima atau Tolak -> Terima langsung membuat karyawan.
Kuota penuh menutup lowongan dan menolak pelamar lain yang masih menunggu.
"""
import re

import waktu
from db import get_db, id_berikutnya, transaksi
from layanan import GagalLayanan
from layanan.karyawan import buat_karyawan, cek_jabatan, uang

MENUNGGU = ("melamar", "seleksi", "wawancara")  # 'seleksi' hanya ada di data lama; diperlakukan seperti melamar
PERSEN_TUNJANGAN = 10  # mengikuti pola data karyawan: tunjangan = 10% gaji pokok
BATAS_DESKRIPSI = 1000
_RE_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_RE_TELEPON = re.compile(r"^\+?[0-9 ()-]{6,20}$")


def saran_gaji():
    """{jabatan: gaji pokok terendah karyawan berjabatan sama}, untuk mengisi awal form lowongan."""
    return {r["jabatan"]: r["gaji"] for r in get_db().execute(
        "SELECT jabatan, MIN(gaji_pokok) AS gaji FROM karyawan GROUP BY jabatan")}


def buat_lowongan(form):
    conn = get_db()
    divisi = (form.get("divisi_id") or "").strip()
    jabatan = (form.get("jabatan") or "").strip()
    kuota = (form.get("kuota") or "").strip()
    deskripsi = (form.get("deskripsi") or "").strip()
    if not conn.execute("SELECT 1 FROM divisi WHERE divisi_id = ?", (divisi,)).fetchone():
        raise GagalLayanan(f"Divisi '{divisi}' tidak dikenal")
    if not jabatan:
        raise GagalLayanan("Jabatan wajib diisi")
    cek_jabatan(divisi, jabatan)
    if not kuota.isdigit() or int(kuota) < 1:
        raise GagalLayanan("Kuota harus bilangan bulat minimal 1")
    gaji = uang(form.get("gaji_pokok") or "", "gaji pokok", boleh_nol=False)
    if len(deskripsi) > BATAS_DESKRIPSI:
        raise GagalLayanan(f"Deskripsi paling panjang {BATAS_DESKRIPSI} karakter")
    with transaksi(conn):
        lid = id_berikutnya(conn, "lowongan", "lowongan_id", "LOW-", 3)
        conn.execute("""INSERT INTO lowongan (lowongan_id, divisi_id, jabatan, kuota, status, dibuat_pada, gaji_pokok, deskripsi)
                        VALUES (?, ?, ?, ?, 'buka', ?, ?, ?)""",
                     (lid, divisi, jabatan, int(kuota), waktu.sekarang(), gaji, deskripsi or None))
    return lid


# ----- Halaman Karir (publik) -----

# Posisi yang masih tersedia = kuota dikurangi pelamar yang sudah diterima menjadi karyawan.
_SISA = "(l.kuota - (SELECT COUNT(*) FROM pelamar p WHERE p.lowongan_id = l.lowongan_id AND p.karyawan_id IS NOT NULL)) AS sisa"

def lowongan_buka():
    return get_db().execute(
        f"""SELECT l.*, d.nama AS nama_divisi, {_SISA} FROM lowongan l JOIN divisi d USING (divisi_id)
            WHERE l.status = 'buka' ORDER BY l.lowongan_id DESC""").fetchall()


def ambil_lowongan_buka(lowongan_id):
    low = get_db().execute(
        f"""SELECT l.*, d.nama AS nama_divisi, {_SISA} FROM lowongan l JOIN divisi d USING (divisi_id)
            WHERE l.lowongan_id = ?""", (lowongan_id,)).fetchone()
    if not low or low["status"] != "buka":
        raise GagalLayanan("Lowongan ini tidak ditemukan atau sudah ditutup", 404)
    return low


def lamar(lowongan_id, form):
    """Lamaran dari halaman Karir. Satu email hanya sekali per lowongan."""
    nama = (form.get("nama") or "").strip()
    email = (form.get("email") or "").strip().lower()
    telepon = (form.get("telepon") or "").strip()
    link_cv = (form.get("link_cv") or "").strip()
    if not nama or not email or not telepon:
        raise GagalLayanan("Nama, email, dan telepon wajib diisi")
    if len(nama) > 100:
        raise GagalLayanan("Nama paling panjang 100 karakter")
    if len(email) > 120 or not _RE_EMAIL.match(email):
        raise GagalLayanan("Format email tidak valid")
    if not _RE_TELEPON.match(telepon):
        raise GagalLayanan("Nomor telepon hanya boleh berisi angka, spasi, +, -, dan tanda kurung (6–20 karakter)")
    if link_cv and (len(link_cv) > 300 or not link_cv.lower().startswith(("http://", "https://"))):
        raise GagalLayanan("Link CV harus diawali http:// atau https://")
    conn = get_db()
    with transaksi(conn):
        low = conn.execute("SELECT status FROM lowongan WHERE lowongan_id = ?", (lowongan_id,)).fetchone()
        if not low or low["status"] != "buka":
            raise GagalLayanan("Lowongan ini sudah ditutup", 404)
        if conn.execute("SELECT 1 FROM pelamar WHERE lowongan_id = ? AND lower(email) = ?", (lowongan_id, email)).fetchone():
            raise GagalLayanan("Email ini sudah pernah melamar di lowongan ini")
        pid = id_berikutnya(conn, "pelamar", "pelamar_id", "APL-", 4)
        conn.execute("""INSERT INTO pelamar (pelamar_id, lowongan_id, nama, email, telepon, tahap, dibuat_pada, link_cv, sumber)
                        VALUES (?, ?, ?, ?, ?, 'melamar', ?, ?, 'karir')""",
                     (pid, lowongan_id, nama, email, telepon, waktu.sekarang(), link_cv or None))
    return pid


# ----- Keputusan HR -----

def ubah_tahap(pelamar_id, aksi):
    """aksi 'interview' (melamar -> wawancara), 'terima' (wawancara -> diterima dan langsung menjadi
    karyawan), atau 'tolak' (dari tahap mana pun yang belum final).
    Mengembalikan dict: nama, email, tahap, karyawan_id, tutup (lowongan ditutup), ditolak_otomatis."""
    conn = get_db()
    with transaksi(conn):
        p = _ambil_pelamar(conn, pelamar_id)
        if p["tahap"] not in MENUNGGU:
            raise GagalLayanan(f"Pelamar {p['nama']} sudah {p['tahap']}; tahapnya tidak bisa diubah")
        hasil = {"nama": p["nama"], "email": p["email"], "karyawan_id": None, "tutup": False, "ditolak_otomatis": 0}
        if aksi == "interview":
            if p["tahap"] == "wawancara":
                raise GagalLayanan(f"{p['nama']} sudah di tahap wawancara")
            baru = "wawancara"
        elif aksi == "terima":
            if p["tahap"] != "wawancara":
                raise GagalLayanan(f"{p['nama']} harus diinterview dulu sebelum diterima")
            baru = "diterima"
            hasil.update(_terima(conn, p))
        elif aksi == "tolak":
            baru = "ditolak"
        else:
            raise GagalLayanan("Aksi tidak dikenal")
        conn.execute("UPDATE pelamar SET tahap = ? WHERE pelamar_id = ?", (baru, pelamar_id))
    hasil["tahap"] = baru
    return hasil


def _terima(conn, p):
    """Membuat karyawan dari pelamar dengan gaji lowongan, lalu menutup lowongan bila kuota penuh."""
    low = conn.execute("SELECT * FROM lowongan WHERE lowongan_id = ?", (p["lowongan_id"],)).fetchone()
    terisi = _terisi(conn, low["lowongan_id"])
    if low["status"] != "buka" or terisi >= low["kuota"]:
        raise GagalLayanan(f"Kuota lowongan {low['lowongan_id']} sudah terpenuhi")
    gaji = low["gaji_pokok"] or saran_gaji().get(low["jabatan"])
    if not gaji:
        raise GagalLayanan(f"Gaji pokok lowongan {low['lowongan_id']} belum ditentukan")
    data = {"divisi_id": low["divisi_id"], "nama": p["nama"], "jabatan": low["jabatan"], "email": p["email"],
            "tanggal_masuk": waktu.hari_ini().isoformat(), "gaji_pokok": gaji,
            "tunjangan": gaji * PERSEN_TUNJANGAN // 100}
    kid = buat_karyawan(conn, data, "aktif")
    conn.execute("UPDATE pelamar SET karyawan_id = ? WHERE pelamar_id = ?", (kid, p["pelamar_id"]))
    hasil = {"karyawan_id": kid, "tutup": terisi + 1 >= low["kuota"], "ditolak_otomatis": 0}
    if hasil["tutup"]:
        conn.execute("UPDATE lowongan SET status = 'tutup' WHERE lowongan_id = ?", (low["lowongan_id"],))
        hasil["ditolak_otomatis"] = conn.execute(
            f"""UPDATE pelamar SET tahap = 'ditolak', catatan = 'Kuota terpenuhi'
                 WHERE lowongan_id = ? AND pelamar_id != ? AND tahap IN ({",".join("?" * len(MENUNGGU))})""",
            (low["lowongan_id"], p["pelamar_id"], *MENUNGGU)).rowcount
    return hasil


def daftar_lowongan():
    conn = get_db()
    hasil = []
    for low in conn.execute("""SELECT l.*, d.nama AS nama_divisi FROM lowongan l JOIN divisi d USING (divisi_id)
                                ORDER BY l.lowongan_id DESC"""):
        pelamar = conn.execute("SELECT * FROM pelamar WHERE lowongan_id = ? ORDER BY pelamar_id",
                               (low["lowongan_id"],)).fetchall()
        hasil.append({"l": low, "pelamar": pelamar, "terisi": _terisi(conn, low["lowongan_id"])})
    return hasil


def _terisi(conn, lowongan_id):
    return conn.execute("SELECT COUNT(*) FROM pelamar WHERE lowongan_id = ? AND karyawan_id IS NOT NULL",
                        (lowongan_id,)).fetchone()[0]


def _ambil_pelamar(conn, pelamar_id):
    p = conn.execute("SELECT * FROM pelamar WHERE pelamar_id = ?", (pelamar_id,)).fetchone()
    if not p:
        raise GagalLayanan(f"Pelamar {pelamar_id} tidak ditemukan", 404)
    return p

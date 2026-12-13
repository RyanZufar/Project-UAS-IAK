"""Rekrutmen: lowongan, pelamar, tahap seleksi, dan menjadikan pelamar karyawan."""
import waktu
from db import get_db, id_berikutnya, transaksi
from layanan import GagalLayanan
from layanan.karyawan import buat_karyawan, cek_jabatan, uang

TAHAP_BERIKUT = {"melamar": "seleksi", "seleksi": "wawancara", "wawancara": "diterima"}


def buat_lowongan(form):
    conn = get_db()
    divisi = (form.get("divisi_id") or "").strip()
    jabatan = (form.get("jabatan") or "").strip()
    kuota = (form.get("kuota") or "").strip()
    if not conn.execute("SELECT 1 FROM divisi WHERE divisi_id = ?", (divisi,)).fetchone():
        raise GagalLayanan(f"Divisi '{divisi}' tidak dikenal")
    if not jabatan:
        raise GagalLayanan("Jabatan wajib diisi")
    cek_jabatan(divisi, jabatan)
    if not kuota.isdigit() or int(kuota) < 1:
        raise GagalLayanan("Kuota harus bilangan bulat minimal 1")
    with transaksi(conn):
        lid = id_berikutnya(conn, "lowongan", "lowongan_id", "LOW-", 3)
        conn.execute("INSERT INTO lowongan (lowongan_id, divisi_id, jabatan, kuota, status, dibuat_pada) VALUES (?, ?, ?, ?, 'buka', ?)",
                     (lid, divisi, jabatan, int(kuota), waktu.sekarang()))
    return lid


def tambah_pelamar(form):
    conn = get_db()
    lid = (form.get("lowongan_id") or "").strip()
    nama = (form.get("nama") or "").strip()
    email = (form.get("email") or "").strip()
    if not nama or not email:
        raise GagalLayanan("Nama dan email pelamar wajib diisi")
    with transaksi(conn):
        low = conn.execute("SELECT status FROM lowongan WHERE lowongan_id = ?", (lid,)).fetchone()
        if not low:
            raise GagalLayanan(f"Lowongan {lid} tidak ditemukan", 404)
        if low["status"] != "buka":
            raise GagalLayanan(f"Lowongan {lid} sudah tutup dan tidak menerima pelamar baru")
        pid = id_berikutnya(conn, "pelamar", "pelamar_id", "APL-", 4)
        conn.execute("""INSERT INTO pelamar (pelamar_id, lowongan_id, nama, email, telepon, tahap, dibuat_pada)
                        VALUES (?, ?, ?, ?, ?, 'melamar', ?)""",
                     (pid, lid, nama, email, (form.get("telepon") or "").strip() or None, waktu.sekarang()))
    return pid


def ubah_tahap(pelamar_id, aksi):
    """aksi 'maju' memajukan satu tahap; aksi 'tolak' menolak dari tahap mana pun (final)."""
    conn = get_db()
    with transaksi(conn):
        p = _ambil_pelamar(conn, pelamar_id)
        if p["tahap"] in ("diterima", "ditolak"):
            raise GagalLayanan(f"Pelamar {p['nama']} sudah {p['tahap']}; tahapnya tidak bisa diubah")
        if aksi == "tolak":
            baru = "ditolak"
        elif aksi == "maju":
            baru = TAHAP_BERIKUT[p["tahap"]]
        else:
            raise GagalLayanan("Aksi tidak dikenal")
        conn.execute("UPDATE pelamar SET tahap = ? WHERE pelamar_id = ?", (baru, pelamar_id))
    return p["nama"], baru


def jadikan_karyawan(pelamar_id, form):
    conn = get_db()
    with transaksi(conn):
        p = _ambil_pelamar(conn, pelamar_id)
        if p["tahap"] != "diterima":
            raise GagalLayanan("Hanya pelamar berstatus diterima yang bisa dijadikan karyawan")
        if p["karyawan_id"]:
            raise GagalLayanan(f"{p['nama']} sudah menjadi karyawan {p['karyawan_id']}")
        low = conn.execute("SELECT * FROM lowongan WHERE lowongan_id = ?", (p["lowongan_id"],)).fetchone()
        terisi = _terisi(conn, low["lowongan_id"])
        if low["status"] != "buka" or terisi >= low["kuota"]:
            raise GagalLayanan(f"Kuota lowongan {low['lowongan_id']} sudah terpenuhi")
        tanggal_masuk = (form.get("tanggal_masuk") or "").strip() or waktu.hari_ini().isoformat()
        if not waktu.tanggal_valid(tanggal_masuk):
            raise GagalLayanan("Tanggal masuk harus berformat YYYY-MM-DD")
        data = {"divisi_id": low["divisi_id"], "nama": p["nama"],
                "jabatan": (form.get("jabatan") or "").strip() or low["jabatan"],
                "email": (form.get("email") or "").strip() or p["email"],
                "tanggal_masuk": tanggal_masuk,
                "gaji_pokok": uang(form.get("gaji_pokok") or "", "gaji pokok", boleh_nol=False),
                "tunjangan": uang(form.get("tunjangan") or "", "tunjangan")}
        if data["jabatan"] != low["jabatan"]:
            cek_jabatan(low["divisi_id"], data["jabatan"])
        kid = buat_karyawan(conn, data, "aktif")
        conn.execute("UPDATE pelamar SET karyawan_id = ? WHERE pelamar_id = ?", (kid, pelamar_id))
        tutup = terisi + 1 >= low["kuota"]
        if tutup:
            conn.execute("UPDATE lowongan SET status = 'tutup' WHERE lowongan_id = ?", (low["lowongan_id"],))
    return kid, tutup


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

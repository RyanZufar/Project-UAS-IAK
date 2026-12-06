"""Penerimaan dan pembagian tugas dari CRM (divisi SUP) dan SCM (divisi LIS)."""
import waktu
from db import cfg, get_db, id_berikutnya, transaksi
from layanan import GagalLayanan

FIELD_WAJIB = ("ref", "dari", "divisi", "tenggat", "judul")
URUTAN_STATUS = {"baru": "dikerjakan", "dikerjakan": "selesai"}


def buat_tugas(data, client_id):
    """POST /v1/tugas. Memilih karyawan aktif dengan tugas terbuka paling sedikit;
    kalau seri, karyawan_id terkecil (aturan GD bagian 5)."""
    kurang = [f for f in FIELD_WAJIB if not isinstance(data.get(f), str) or not data[f].strip()]
    if kurang:
        raise GagalLayanan(f"Field wajib belum lengkap atau bukan teks: {', '.join(kurang)}")
    ref, dari, divisi, judul, tenggat = (data[k].strip() for k in ("ref", "dari", "divisi", "judul", "tenggat"))
    if not waktu.tanggal_valid(tenggat):
        raise GagalLayanan("tenggat harus berformat YYYY-MM-DD")
    if cfg().get("cek_dari_sesuai_token", True) and dari != client_id:
        raise GagalLayanan(f"Field dari ('{dari}') tidak sesuai dengan identitas token ('{client_id}')")

    conn = get_db()
    if not conn.execute("SELECT 1 FROM divisi WHERE divisi_id = ?", (divisi,)).fetchone():
        raise GagalLayanan(f"Divisi '{divisi}' tidak dikenal")

    with transaksi(conn):
        lama = conn.execute("SELECT tugas_id FROM tugas WHERE dari = ? AND ref = ?", (dari, ref)).fetchone()
        if lama:
            raise GagalLayanan(f"Tugas dengan ref {ref} dari {dari} sudah tercatat sebagai {lama['tugas_id']}",
                               409, tugas_id=lama["tugas_id"])
        calon = conn.execute(
            """SELECT k.karyawan_id, k.nama,
                      (SELECT COUNT(*) FROM tugas t
                        WHERE t.karyawan_id = k.karyawan_id AND t.status IN ('baru', 'dikerjakan')) AS terbuka
                 FROM karyawan k
                WHERE k.divisi_id = ? AND k.status = 'aktif'
                ORDER BY terbuka ASC, k.karyawan_id ASC
                LIMIT 1""", (divisi,)).fetchone()
        if not calon:
            raise GagalLayanan(f"Divisi {divisi} tidak memiliki karyawan aktif; tugas tidak dibuat")
        tugas_id = id_berikutnya(conn, "tugas", "tugas_id", "TSK-", 4)
        sekarang = waktu.sekarang()
        conn.execute(
            """INSERT INTO tugas (tugas_id, ref, dari, divisi_id, karyawan_id, judul, tenggat, status,
                                  dibuat_pada, diubah_pada) VALUES (?, ?, ?, ?, ?, ?, ?, 'baru', ?, ?)""",
            (tugas_id, ref, dari, divisi, calon["karyawan_id"], judul, tenggat, sekarang, sekarang))
    return {"tugas_id": tugas_id, "karyawan_id": calon["karyawan_id"],
            "nama_karyawan": calon["nama"], "status": "baru"}


def ambil_tugas(tugas_id):
    row = get_db().execute(
        """SELECT t.tugas_id, t.ref, t.dari, t.divisi_id AS divisi, t.judul, t.tenggat, t.status,
                  t.karyawan_id, k.nama AS nama_karyawan
             FROM tugas t JOIN karyawan k USING (karyawan_id) WHERE t.tugas_id = ?""", (tugas_id,)).fetchone()
    if not row:
        raise GagalLayanan(f"Tugas {tugas_id} tidak ditemukan", 404)
    return dict(row)


def daftar_tugas():
    return get_db().execute(
        """SELECT t.*, k.nama AS nama_karyawan FROM tugas t JOIN karyawan k USING (karyawan_id)
           ORDER BY t.tugas_id DESC""").fetchall()


def majukan_status(tugas_id):
    """Status hanya maju: baru -> dikerjakan -> selesai; waktu_selesai dicatat otomatis (T13)."""
    conn = get_db()
    with transaksi(conn):
        row = conn.execute("SELECT status FROM tugas WHERE tugas_id = ?", (tugas_id,)).fetchone()
        if not row:
            raise GagalLayanan(f"Tugas {tugas_id} tidak ditemukan", 404)
        baru = URUTAN_STATUS.get(row["status"])
        if not baru:
            raise GagalLayanan(f"Tugas {tugas_id} sudah selesai")
        sekarang = waktu.sekarang()
        conn.execute("UPDATE tugas SET status = ?, diubah_pada = ?, waktu_selesai = ? WHERE tugas_id = ?",
                     (baru, sekarang, sekarang if baru == "selesai" else None, tugas_id))
    return baru

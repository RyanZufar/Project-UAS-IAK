"""Penerimaan dan pembagian tugas dari CRM (divisi SUP) dan SCM (divisi LIS)."""
import waktu
from db import cfg, get_db, id_berikutnya, transaksi
from layanan import GagalLayanan

FIELD_WAJIB = ("ref", "dari", "divisi", "tenggat", "judul")
URUTAN_STATUS = {"baru": "dikerjakan", "dikerjakan": "selesai"}
TINGKAT = {"baru": 0, "dikerjakan": 1, "selesai": 2}
HASIL = ("berhasil", "gagal", "dibatalkan")


def buat_tugas(data, client_id):
    """POST /v1/tugas. Memilih karyawan aktif dengan tugas terbuka paling sedikit;
    kalau seri, karyawan_id terkecil (aturan GD bagian 5). Jabatan Manager tidak ikut dipilih
    karena manager yang menyetujui hasil kerja di sistem asal."""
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

    hari = waktu.hari_ini().isoformat()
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
                WHERE k.divisi_id = ? AND k.status = 'aktif' AND k.jabatan NOT LIKE '%manager%'
                  AND NOT EXISTS (SELECT 1 FROM cuti c WHERE c.karyawan_id = k.karyawan_id
                                     AND c.tanggal_mulai <= ? AND c.tanggal_selesai >= ?)
                  AND NOT EXISTS (SELECT 1 FROM absensi a WHERE a.karyawan_id = k.karyawan_id
                                     AND a.tanggal = ? AND a.keterangan IN ('izin', 'sakit'))
                ORDER BY terbuka ASC, k.karyawan_id ASC
                LIMIT 1""", (divisi, hari, hari, hari)).fetchone()
        if not calon:
            raise GagalLayanan(f"Divisi {divisi} tidak memiliki karyawan aktif selain manager; tugas tidak dibuat")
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
                  t.karyawan_id, k.nama AS nama_karyawan, t.waktu_selesai, t.hasil, t.catatan
             FROM tugas t JOIN karyawan k USING (karyawan_id) WHERE t.tugas_id = ?""", (tugas_id,)).fetchone()
    if not row:
        raise GagalLayanan(f"Tugas {tugas_id} tidak ditemukan", 404)
    return dict(row)


def status_dari_pengirim():
    """Sistem yang memajukan status tugasnya sendiri lewat PUT /v1/tugas/{id}/status."""
    return set(cfg().get("status_tugas_dari_pengirim", ["scm"]))


def daftar_tugas():
    return get_db().execute(
        """SELECT t.*, k.nama AS nama_karyawan FROM tugas t JOIN karyawan k USING (karyawan_id)
           ORDER BY t.tugas_id DESC""").fetchall()


def majukan_status(tugas_id):
    """Status hanya maju: baru -> dikerjakan -> selesai; waktu_selesai dicatat otomatis."""
    conn = get_db()
    with transaksi(conn):
        row = conn.execute("SELECT dari, status FROM tugas WHERE tugas_id = ?", (tugas_id,)).fetchone()
        if not row:
            raise GagalLayanan(f"Tugas {tugas_id} tidak ditemukan", 404)
        if row["dari"] in status_dari_pengirim():
            raise GagalLayanan(f"Status {tugas_id} diperbarui otomatis oleh {row['dari'].upper()}")
        baru = URUTAN_STATUS.get(row["status"])
        if not baru:
            raise GagalLayanan(f"Tugas {tugas_id} sudah selesai")
        sekarang = waktu.sekarang()
        conn.execute("UPDATE tugas SET status = ?, diubah_pada = ?, waktu_selesai = ? WHERE tugas_id = ?",
                     (baru, sekarang, sekarang if baru == "selesai" else None, tugas_id))
    return baru


def ubah_status_api(tugas_id, data, client_id):
    """PUT /v1/tugas/{id}/status dari sistem pembuat tugas. Status hanya maju dan boleh langsung
    ke selesai; status yang sama atau mundur dijawab 409 supaya pengiriman ulang aman."""
    status, hasil, catatan = data.get("status"), data.get("hasil"), data.get("catatan")
    if status not in ("dikerjakan", "selesai"):
        raise GagalLayanan("status harus dikerjakan atau selesai")
    if hasil is not None and status != "selesai":
        raise GagalLayanan("hasil hanya diisi bersama status selesai")
    if hasil is not None and hasil not in HASIL:
        raise GagalLayanan("hasil harus berhasil, gagal, atau dibatalkan")
    if catatan is not None and (not isinstance(catatan, str) or len(catatan) > 500):
        raise GagalLayanan("catatan harus teks, paling panjang 500 karakter")
    catatan = (catatan or "").strip() or None

    conn = get_db()
    with transaksi(conn):
        row = conn.execute("SELECT dari, status FROM tugas WHERE tugas_id = ?", (tugas_id,)).fetchone()
        if not row:
            raise GagalLayanan(f"Tugas {tugas_id} tidak ditemukan", 404)
        if cfg().get("cek_dari_sesuai_token", True) and row["dari"] != client_id:
            raise GagalLayanan(f"Tugas {tugas_id} dibuat oleh {row['dari']}; client '{client_id}' tidak berhak mengubahnya", 401)
        if TINGKAT[status] <= TINGKAT[row["status"]]:
            raise GagalLayanan(f"Tugas {tugas_id} sudah berstatus {row['status']}", 409, status=row["status"])
        sekarang = waktu.sekarang()
        if status == "selesai":
            conn.execute("""UPDATE tugas SET status = 'selesai', diubah_pada = ?, waktu_selesai = ?, hasil = ?,
                                   catatan = COALESCE(?, catatan) WHERE tugas_id = ?""",
                         (sekarang, sekarang, hasil, catatan, tugas_id))
        else:
            conn.execute("UPDATE tugas SET status = ?, diubah_pada = ?, catatan = COALESCE(?, catatan) WHERE tugas_id = ?",
                         (status, sekarang, catatan, tugas_id))
    return ambil_tugas(tugas_id)

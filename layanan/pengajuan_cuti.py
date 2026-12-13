"""Pengajuan cuti dari sistem lain (SCM, CRM, Keuangan): diajukan lewat API, diputuskan petugas HR di tampilan HRM.

Pengajuan yang disetujui menjadi catatan cuti biasa, sehingga pembagian tugas dan KPI ikut membacanya.
"""
import waktu
from db import get_db, id_berikutnya, transaksi
from layanan import GagalLayanan
from layanan.karyawan import ambil_karyawan, cuti_berjalan

JENIS_CUTI = {"tahunan": "Cuti tahunan", "sakit": "Sakit", "penting": "Keperluan penting",
              "melahirkan": "Melahirkan", "lainnya": "Lainnya"}
STATUS_AKTIF = ("diajukan", "disetujui")
# Jenis pengajuan SCM -> jenis catatan di HRM (izin / sakit / cuti). Jenis lain dicatat sebagai cuti.
JENIS_KE_HRM = {"sakit": "sakit", "penting": "izin"}
# Kebalikannya untuk riwayat GET /v1/cuti atas catatan yang dibuat HR langsung.
JENIS_KE_SCM = {"sakit": "sakit", "izin": "penting", "cuti": "lainnya"}


def _baris_publik(r):
    return {"id_cuti": r["id_cuti"], "id_pegawai": r["karyawan_id"], "jenis_cuti": r["jenis_cuti"],
            "tanggal_mulai": r["tanggal_mulai"], "tanggal_selesai": r["tanggal_selesai"], "alasan": r["alasan"],
            "status": r["status"], "sumber": r["sumber"], "catatan_hr": r["catatan_hr"],
            "diajukan_pada": r["diajukan_pada"], "diputuskan_pada": r["diputuskan_pada"]}


def _teks(data, field):
    nilai = data.get(field)
    return nilai.strip() if isinstance(nilai, str) else ""


def ajukan(data, client_id):
    """POST /v1/cuti. Pengajuan yang bertabrakan dengan pengajuan lain yang masih berlaku dijawab 409."""
    kurang = [f for f in ("id_pegawai", "jenis_cuti", "tanggal_mulai", "tanggal_selesai") if not _teks(data, f)]
    if kurang:
        raise GagalLayanan(f"Field wajib belum lengkap atau bukan teks: {', '.join(kurang)}")
    jenis = _teks(data, "jenis_cuti").lower()
    if jenis not in JENIS_CUTI:
        raise GagalLayanan(f"jenis_cuti harus salah satu dari: {', '.join(JENIS_CUTI)}")
    mulai, selesai = waktu.tanggal_valid(_teks(data, "tanggal_mulai")), waktu.tanggal_valid(_teks(data, "tanggal_selesai"))
    if not mulai or not selesai:
        raise GagalLayanan("tanggal_mulai dan tanggal_selesai harus berformat YYYY-MM-DD")
    if selesai < mulai:
        raise GagalLayanan("tanggal_selesai tidak boleh mendahului tanggal_mulai")
    if mulai < waktu.hari_ini():
        raise GagalLayanan("tanggal_mulai tidak boleh sebelum hari ini")
    mulai, selesai = mulai.isoformat(), selesai.isoformat()

    conn = get_db()
    with transaksi(conn):
        k = ambil_karyawan(conn, _teks(data, "id_pegawai"))
        if k["status"] == "keluar":
            raise GagalLayanan(f"{k['nama']} sudah keluar, jadi tidak bisa mengajukan cuti")
        bentrok = conn.execute(
            """SELECT id_cuti, status FROM pengajuan_cuti WHERE karyawan_id = ? AND status IN ('diajukan', 'disetujui')
                AND tanggal_mulai <= ? AND tanggal_selesai >= ? ORDER BY id_cuti LIMIT 1""",
            (k["karyawan_id"], selesai, mulai)).fetchone()
        if bentrok:
            raise GagalLayanan(f"Tanggal cuti bertabrakan dengan pengajuan {bentrok['id_cuti']} ({bentrok['status']})",
                               409, id_cuti=bentrok["id_cuti"])
        tercatat = conn.execute(
            """SELECT tanggal_mulai, tanggal_selesai FROM cuti WHERE karyawan_id = ? AND tanggal_mulai <= ?
                AND tanggal_selesai >= ? LIMIT 1""", (k["karyawan_id"], selesai, mulai)).fetchone()
        if tercatat:
            raise GagalLayanan(f"{k['nama']} sudah tercatat cuti {tercatat['tanggal_mulai']} sampai "
                               f"{tercatat['tanggal_selesai']}")
        id_cuti = id_berikutnya(conn, "pengajuan_cuti", "id_cuti", "CUT-", 4)
        conn.execute(
            """INSERT INTO pengajuan_cuti (id_cuti, karyawan_id, jenis_cuti, tanggal_mulai, tanggal_selesai, alasan,
                                           sumber, status, diajukan_pada) VALUES (?, ?, ?, ?, ?, ?, ?, 'diajukan', ?)""",
            (id_cuti, k["karyawan_id"], jenis, mulai, selesai, _teks(data, "alasan") or None, client_id, waktu.sekarang()))
        baris = conn.execute("SELECT * FROM pengajuan_cuti WHERE id_cuti = ?", (id_cuti,)).fetchone()
    return {**_baris_publik(baris), "nama": k["nama"]}


def riwayat(id_pegawai):
    """GET /v1/cuti?id_pegawai=. Berisi pengajuan lewat API dan cuti yang dicatat langsung oleh HR."""
    if not id_pegawai or not id_pegawai.strip():
        raise GagalLayanan("Parameter id_pegawai wajib diisi, contoh /v1/cuti?id_pegawai=EMP-011")
    conn = get_db()
    k = ambil_karyawan(conn, id_pegawai.strip())
    daftar = [_baris_publik(r) for r in conn.execute(
        "SELECT * FROM pengajuan_cuti WHERE karyawan_id = ? ORDER BY tanggal_mulai DESC, id_cuti DESC",
        (k["karyawan_id"],))]
    for r in conn.execute(
            """SELECT * FROM cuti c WHERE karyawan_id = ? AND NOT EXISTS
                   (SELECT 1 FROM pengajuan_cuti p WHERE p.cuti_id = c.cuti_id) ORDER BY tanggal_mulai DESC""",
            (k["karyawan_id"],)):
        daftar.append({"id_cuti": f"HRM-{r['cuti_id']}", "id_pegawai": k["karyawan_id"],
                       "jenis_cuti": JENIS_KE_SCM.get(r["jenis"] or "cuti", "lainnya"),
                       "tanggal_mulai": r["tanggal_mulai"], "tanggal_selesai": r["tanggal_selesai"],
                       "alasan": r["keterangan"], "status": "disetujui", "sumber": "hrm", "catatan_hr": "Dicatat langsung oleh HR",
                       "diajukan_pada": None, "diputuskan_pada": None})
    daftar.sort(key=lambda c: c["tanggal_mulai"], reverse=True)
    return {"id_pegawai": k["karyawan_id"], "nama": k["nama"], "status_karyawan": k["status"], "cuti": daftar}


def _ambil_diajukan(conn, id_cuti):
    p = conn.execute("""SELECT p.*, k.nama, k.status AS status_karyawan FROM pengajuan_cuti p
                        JOIN karyawan k USING (karyawan_id) WHERE p.id_cuti = ?""", (id_cuti,)).fetchone()
    if not p:
        raise GagalLayanan(f"Pengajuan cuti {id_cuti} tidak ditemukan", 404)
    if p["status"] != "diajukan":
        raise GagalLayanan(f"Pengajuan {id_cuti} sudah {p['status']}")
    return p


def setujui(id_cuti, form):
    """Mencatat cuti sesuai pengajuan. Bila cutinya sudah berjalan hari ini, status karyawan langsung cuti."""
    conn = get_db()
    hari = waktu.hari_ini().isoformat()
    with transaksi(conn):
        p = _ambil_diajukan(conn, id_cuti)
        if p["status_karyawan"] == "keluar":
            raise GagalLayanan(f"{p['nama']} sudah keluar; tolak pengajuan ini")
        if p["tanggal_selesai"] < hari:
            raise GagalLayanan(f"Rentang cuti {id_cuti} sudah lewat; tolak pengajuan ini")
        tercatat = conn.execute(
            """SELECT tanggal_mulai, tanggal_selesai FROM cuti WHERE karyawan_id = ? AND tanggal_mulai <= ?
                AND tanggal_selesai >= ? LIMIT 1""", (p["karyawan_id"], p["tanggal_selesai"], p["tanggal_mulai"])).fetchone()
        if tercatat:
            raise GagalLayanan(f"{p['nama']} sudah tercatat cuti {tercatat['tanggal_mulai']} sampai "
                               f"{tercatat['tanggal_selesai']}; tolak pengajuan ini atau ubah catatan cutinya")
        keterangan = f"{JENIS_CUTI[p['jenis_cuti']]} ({id_cuti})" + (f": {p['alasan']}" if p["alasan"] else "")
        cur = conn.execute("""INSERT INTO cuti (karyawan_id, tanggal_mulai, tanggal_selesai, keterangan, sumber, jenis)
                              VALUES (?, ?, ?, ?, 'pengajuan', ?)""",
                           (p["karyawan_id"], p["tanggal_mulai"], p["tanggal_selesai"], keterangan,
                            JENIS_KE_HRM.get(p["jenis_cuti"], "cuti")))
        conn.execute("""UPDATE pengajuan_cuti SET status = 'disetujui', diputuskan_pada = ?, catatan_hr = ?, cuti_id = ?
                        WHERE id_cuti = ?""",
                     (waktu.sekarang(), (form.get("catatan_hr") or "").strip() or None, cur.lastrowid, id_cuti))
        mulai_sekarang = p["status_karyawan"] == "aktif" and cuti_berjalan(conn, p["karyawan_id"], hari) is not None
        if mulai_sekarang:
            conn.execute("UPDATE karyawan SET status = 'cuti' WHERE karyawan_id = ?", (p["karyawan_id"],))
    return p["nama"], mulai_sekarang


def tolak(id_cuti, form):
    conn = get_db()
    with transaksi(conn):
        p = _ambil_diajukan(conn, id_cuti)
        conn.execute("UPDATE pengajuan_cuti SET status = 'ditolak', diputuskan_pada = ?, catatan_hr = ? WHERE id_cuti = ?",
                     (waktu.sekarang(), (form.get("catatan_hr") or "").strip() or None, id_cuti))
    return p["nama"]


def daftar_pengajuan(batas_selesai=10):
    """Untuk tampilan HRM: semua yang masih diajukan, ditambah keputusan terakhir."""
    conn = get_db()
    sql = """SELECT p.*, k.nama, k.divisi_id FROM pengajuan_cuti p JOIN karyawan k USING (karyawan_id)"""
    menunggu = conn.execute(sql + " WHERE p.status = 'diajukan' ORDER BY p.tanggal_mulai, p.id_cuti").fetchall()
    diputuskan = conn.execute(sql + " WHERE p.status != 'diajukan' ORDER BY p.diputuskan_pada DESC LIMIT ?",
                              (batas_selesai,)).fetchall()
    return menunggu, diputuskan

"""Karyawan, divisi, absensi, dan cuti."""
import json
from pathlib import Path

import waktu
from db import get_db, id_berikutnya, transaksi
from layanan import GagalLayanan

STATUS_KARYAWAN = ("aktif", "cuti", "keluar")
KOLOM_PUBLIK = "k.karyawan_id, k.nama, k.divisi_id AS divisi, k.jabatan, k.status, k.email"


def daftar_publik(divisi=None, status=None):
    conn = get_db()
    syarat, nilai = [], []
    if divisi:
        if not _divisi_ada(conn, divisi):
            raise GagalLayanan(f"Divisi '{divisi}' tidak dikenal")
        syarat.append("k.divisi_id = ?")
        nilai.append(divisi)
    if status:
        if status not in STATUS_KARYAWAN:
            raise GagalLayanan(f"Status '{status}' tidak dikenal (aktif, cuti, keluar)")
        syarat.append("k.status = ?")
        nilai.append(status)
    where = f"WHERE {' AND '.join(syarat)}" if syarat else ""
    rows = conn.execute(f"SELECT {KOLOM_PUBLIK} FROM karyawan k {where} ORDER BY k.karyawan_id", nilai)
    return [dict(r) for r in rows]


def detail_publik(karyawan_id):
    row = get_db().execute(f"SELECT {KOLOM_PUBLIK} FROM karyawan k WHERE k.karyawan_id = ?",
                           (karyawan_id,)).fetchone()
    if not row:
        raise GagalLayanan(f"Karyawan {karyawan_id} tidak ditemukan", 404)
    return dict(row)


def daftar_divisi():
    return get_db().execute("SELECT * FROM divisi ORDER BY urutan").fetchall()


FILE_JABATAN = Path(__file__).resolve().parent.parent / "jabatan.json"


def daftar_jabatan():
    """Pilihan jabatan per divisi: {"ENG": ["Engineering Manager", ...], ...}. Disimpan di
    jabatan.json milik HRM (bukan di seed) supaya tetap ada apa pun seed yang dipakai config.json."""
    with open(FILE_JABATAN, encoding="utf-8") as f:
        return {k: v for k, v in json.load(f).items() if not k.startswith("_")}


def cek_jabatan(divisi_id, jabatan, lama=None):
    """Jabatan harus salah satu pilihan divisinya. Pengecualian: data lama (divisi dan jabatan
    tidak diubah) tetap boleh disimpan walau jabatannya di luar daftar."""
    if lama is not None and (divisi_id, jabatan) == (lama["divisi_id"], lama["jabatan"]):
        return
    pilihan = daftar_jabatan().get(divisi_id, [])
    if jabatan not in pilihan:
        raise GagalLayanan(f"Jabatan '{jabatan}' tidak tersedia untuk divisi {divisi_id}. "
                           f"Pilihan: {', '.join(pilihan) or '-'}")


def daftar_karyawan(divisi=None):
    sql = """SELECT k.*, d.nama AS nama_divisi FROM karyawan k JOIN divisi d USING (divisi_id)"""
    if divisi:
        return get_db().execute(sql + " WHERE k.divisi_id = ? ORDER BY k.karyawan_id", (divisi,)).fetchall()
    return get_db().execute(sql + " ORDER BY d.urutan, k.karyawan_id").fetchall()


def ambil_karyawan(conn, karyawan_id):
    row = conn.execute("SELECT * FROM karyawan WHERE karyawan_id = ?", (karyawan_id,)).fetchone()
    if not row:
        raise GagalLayanan(f"Karyawan {karyawan_id} tidak ditemukan", 404)
    return row


def validasi_data_karyawan(conn, form, lama=None):
    """Memeriksa isian formulir karyawan. Uang harus bilangan bulat rupiah, tidak negatif."""
    data = {k: (form.get(k) or "").strip() for k in
            ("nama", "divisi_id", "jabatan", "email", "tanggal_masuk", "gaji_pokok", "tunjangan")}
    kosong = [k for k in ("nama", "divisi_id", "jabatan", "email", "tanggal_masuk") if not data[k]]
    if kosong:
        raise GagalLayanan(f"Isian wajib belum lengkap: {', '.join(kosong)}")
    if not _divisi_ada(conn, data["divisi_id"]):
        raise GagalLayanan(f"Divisi '{data['divisi_id']}' tidak dikenal")
    cek_jabatan(data["divisi_id"], data["jabatan"], lama)
    if not waktu.tanggal_valid(data["tanggal_masuk"]):
        raise GagalLayanan("Tanggal masuk harus berformat YYYY-MM-DD")
    for k in ("gaji_pokok", "tunjangan"):
        data[k] = uang(data[k], k.replace("_", " "), boleh_nol=(k != "gaji_pokok"))
    return data


def uang(teks, nama, boleh_nol=True):
    """Rupiah bulat. Gaji pokok tidak boleh 0 karena Keuangan menolak gaji_pokok 0 di rincian_pegawai."""
    teks = str(teks).replace(".", "").replace(",", "").strip()
    if not teks.isdigit():
        raise GagalLayanan(f"{nama.capitalize()} harus bilangan bulat rupiah dan tidak negatif")
    if not boleh_nol and int(teks) == 0:
        raise GagalLayanan(f"{nama.capitalize()} harus lebih dari 0")
    return int(teks)


def tambah_karyawan(form):
    """Karyawan baru selalu berstatus aktif. Status cuti mengikuti catatan izin/sakit/cuti."""
    conn = get_db()
    data = validasi_data_karyawan(conn, form)
    with transaksi(conn):
        kid = buat_karyawan(conn, data, "aktif")
    return kid


def buat_karyawan(conn, data, status="aktif"):
    kid = id_berikutnya(conn, "karyawan", "karyawan_id", "EMP-", 3)
    conn.execute(
        """INSERT INTO karyawan (karyawan_id, divisi_id, nama, jabatan, tanggal_masuk, email, status,
                                 gaji_pokok, tunjangan) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (kid, data["divisi_id"], data["nama"], data["jabatan"], data["tanggal_masuk"], data["email"],
         status, data["gaji_pokok"], data["tunjangan"]))
    return kid


def ubah_karyawan(karyawan_id, form):
    conn = get_db()
    data = validasi_data_karyawan(conn, form, ambil_karyawan(conn, karyawan_id))
    with transaksi(conn):
        lama = ambil_karyawan(conn, karyawan_id)
        status_baru = form.get("status") or lama["status"]
        if status_baru not in STATUS_KARYAWAN:
            raise GagalLayanan("Status harus aktif, cuti, atau keluar")
        conn.execute(
            """UPDATE karyawan SET nama = ?, divisi_id = ?, jabatan = ?, email = ?, tanggal_masuk = ?,
                   gaji_pokok = ?, tunjangan = ? WHERE karyawan_id = ?""",
            (data["nama"], data["divisi_id"], data["jabatan"], data["email"], data["tanggal_masuk"],
             data["gaji_pokok"], data["tunjangan"], karyawan_id))
        _ganti_status(conn, lama, status_baru)


def _ganti_status(conn, lama, baru):
    """Status aktif/cuti mengikuti catatan izin/sakit/cuti secara otomatis (mulai_cuti_terjadwal dan
    akhiri_cuti_otomatis). Yang diubah manual hanya keluar, dan keluar bersifat final."""
    if lama["status"] == baru:
        return
    if lama["status"] == "keluar":
        raise GagalLayanan(f"{lama['nama']} sudah berstatus keluar dan tidak dapat diaktifkan kembali")
    if baru != "keluar":
        raise GagalLayanan(f"Status aktif/cuti {lama['nama']} mengikuti catatan izin, sakit, dan cuti. "
                           "Catat lewat form Izin / sakit / cuti di halaman Absensi & Cuti.")
    conn.execute("UPDATE karyawan SET status = 'keluar', tanggal_keluar = ? WHERE karyawan_id = ?",
                 (waktu.hari_ini().isoformat(), lama["karyawan_id"]))


def akhiri_cuti_otomatis(conn=None):
    """Karyawan berstatus cuti yang catatan cutinya sudah lewat tanggal selesai otomatis kembali aktif."""
    conn = conn or get_db()
    hari = waktu.hari_ini().isoformat()
    syarat = """status = 'cuti'
        AND NOT EXISTS (SELECT 1 FROM cuti c WHERE c.karyawan_id = karyawan.karyawan_id
                            AND c.tanggal_mulai <= ? AND c.tanggal_selesai >= ?)
        AND EXISTS (SELECT 1 FROM cuti c WHERE c.karyawan_id = karyawan.karyawan_id AND c.tanggal_selesai < ?)"""
    args = (hari, hari, hari)
    if not conn.execute(f"SELECT 1 FROM karyawan WHERE {syarat} LIMIT 1", args).fetchone():
        return 0
    with transaksi(conn):
        return conn.execute(f"UPDATE karyawan SET status = 'aktif' WHERE {syarat}", args).rowcount


def mulai_cuti_terjadwal(conn=None):
    """Karyawan aktif yang catatan cutinya sudah mulai (hari ini masuk rentang cuti) otomatis berstatus cuti.
    Berakhirnya diurus akhiri_cuti_otomatis."""
    conn = conn or get_db()
    hari = waktu.hari_ini().isoformat()
    syarat = """status = 'aktif' AND EXISTS (SELECT 1 FROM cuti c WHERE c.karyawan_id = karyawan.karyawan_id
                                             AND c.tanggal_mulai <= ? AND c.tanggal_selesai >= ?)"""
    if not conn.execute(f"SELECT 1 FROM karyawan WHERE {syarat} LIMIT 1", (hari, hari)).fetchone():
        return 0
    with transaksi(conn):
        return conn.execute(f"UPDATE karyawan SET status = 'cuti' WHERE {syarat}", (hari, hari)).rowcount


def cuti_berjalan(conn, karyawan_id, tanggal):
    """Catatan cuti yang mencakup tanggal tersebut, atau None."""
    return conn.execute(
        """SELECT * FROM cuti WHERE karyawan_id = ? AND tanggal_mulai <= ? AND tanggal_selesai >= ?
            ORDER BY tanggal_selesai DESC LIMIT 1""", (karyawan_id, tanggal, tanggal)).fetchone()


JENIS_TIDAK_MASUK = ("sakit", "izin", "cuti")


def catat_cuti(form):
    """Catat izin, sakit, atau cuti oleh HR (satu form). Selama rentangnya berjalan status karyawan cuti
    (tidak masuk kerja) dan setelah tanggal selesai otomatis aktif kembali. Boleh untuk tanggal lalu
    (mis. surat dokter menyusul) maupun ke depan. Alasan wajib untuk izin dan sakit."""
    conn = get_db()
    kid = (form.get("karyawan_id") or "").strip()
    jenis = (form.get("jenis") or "cuti").strip()
    mulai = waktu.tanggal_valid((form.get("tanggal_mulai") or "").strip())
    selesai = waktu.tanggal_valid((form.get("tanggal_selesai") or "").strip()) or mulai
    alasan = (form.get("alasan") or form.get("keterangan") or "").strip()
    k = ambil_karyawan(conn, kid)
    if k["status"] == "keluar":
        raise GagalLayanan(f"{k['nama']} sudah keluar")
    if jenis not in JENIS_TIDAK_MASUK:
        raise GagalLayanan("Jenis harus sakit, izin, atau cuti")
    if not mulai:
        raise GagalLayanan("Tanggal mulai harus berformat YYYY-MM-DD")
    if selesai < mulai:
        raise GagalLayanan("Tanggal selesai tidak boleh mendahului tanggal mulai")
    if jenis != "cuti" and not alasan:
        raise GagalLayanan(f"Alasan {jenis} wajib diisi")
    with transaksi(conn):
        bentrok = conn.execute(
            """SELECT jenis, tanggal_mulai, tanggal_selesai FROM cuti WHERE karyawan_id = ?
                AND tanggal_mulai <= ? AND tanggal_selesai >= ? LIMIT 1""",
            (kid, selesai.isoformat(), mulai.isoformat())).fetchone()
        if bentrok:
            raise GagalLayanan(f"{k['nama']} sudah tercatat {bentrok['jenis'] or 'cuti'} {bentrok['tanggal_mulai']} "
                               f"sampai {bentrok['tanggal_selesai']}")
        conn.execute("""INSERT INTO cuti (karyawan_id, tanggal_mulai, tanggal_selesai, keterangan, sumber, jenis)
                        VALUES (?, ?, ?, ?, 'hr', ?)""", (kid, mulai.isoformat(), selesai.isoformat(), alasan or None, jenis))
    return k["nama"], jenis, mulai.isoformat(), selesai.isoformat()


def hapus_cuti(cuti_id):
    """Menghapus catatan izin/sakit/cuti yang dibuat HR (salah input). Catatan dari pengajuan SCM dan dari
    data awal tidak dihapus di sini. Bila tidak ada lagi catatan yang mencakup hari ini, status kembali aktif."""
    conn = get_db()
    hari = waktu.hari_ini().isoformat()
    with transaksi(conn):
        c = conn.execute("SELECT c.*, k.nama, k.status FROM cuti c JOIN karyawan k USING (karyawan_id) WHERE c.cuti_id = ?",
                         (cuti_id,)).fetchone()
        if not c:
            raise GagalLayanan("Catatan tidak ditemukan", 404)
        if c["sumber"] in ("seed", "pengajuan"):
            raise GagalLayanan("Catatan dari data awal atau dari pengajuan SCM tidak bisa dihapus di sini")
        conn.execute("DELETE FROM cuti WHERE cuti_id = ?", (cuti_id,))
        if c["status"] == "cuti" and not cuti_berjalan(conn, c["karyawan_id"], hari):
            conn.execute("UPDATE karyawan SET status = 'aktif' WHERE karyawan_id = ?", (c["karyawan_id"],))
    return c["nama"], c["jenis"] or "cuti", c["tanggal_mulai"], c["tanggal_selesai"]


def daftar_cuti(periode):
    awal, akhir = waktu.batas_periode(periode)
    return get_db().execute(
        """SELECT c.*, k.nama, p.id_cuti AS id_pengajuan FROM cuti c JOIN karyawan k USING (karyawan_id)
             LEFT JOIN pengajuan_cuti p ON p.cuti_id = c.cuti_id
           WHERE c.tanggal_selesai >= ? AND c.tanggal_mulai <= ? ORDER BY c.tanggal_mulai DESC, c.cuti_id DESC""",
        (awal.isoformat(), akhir.isoformat())).fetchall()


def _divisi_ada(conn, divisi_id):
    return conn.execute("SELECT 1 FROM divisi WHERE divisi_id = ?", (divisi_id,)).fetchone() is not None

"""Basis data SQLite milik HRM: skema, koneksi, transaksi, data awal (seed), dan reset."""
import json
import sqlite3
from contextlib import contextmanager

from flask import current_app, g

import waktu

SKEMA = """
CREATE TABLE IF NOT EXISTS divisi (
    divisi_id TEXT PRIMARY KEY,
    nama      TEXT NOT NULL,
    urutan    INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS karyawan (
    karyawan_id    TEXT PRIMARY KEY,
    divisi_id      TEXT NOT NULL REFERENCES divisi(divisi_id),
    nama           TEXT NOT NULL,
    jabatan        TEXT NOT NULL,
    tanggal_masuk  TEXT NOT NULL,
    tanggal_keluar TEXT,
    email          TEXT NOT NULL,
    status         TEXT NOT NULL CHECK (status IN ('aktif', 'cuti', 'keluar')),
    gaji_pokok     INTEGER NOT NULL CHECK (gaji_pokok >= 0),
    tunjangan      INTEGER NOT NULL CHECK (tunjangan >= 0)
);

CREATE TABLE IF NOT EXISTS absensi (
    absensi_id  INTEGER PRIMARY KEY AUTOINCREMENT,
    karyawan_id TEXT NOT NULL REFERENCES karyawan(karyawan_id),
    tanggal     TEXT NOT NULL,
    keterangan  TEXT NOT NULL CHECK (keterangan IN ('hadir', 'izin', 'sakit', 'alpa')),
    UNIQUE (karyawan_id, tanggal)
);

-- Check-in / check-out dari Portal Absen (sumber 'portal') atau tombol Isi contoh presensi (sumber 'contoh').
CREATE TABLE IF NOT EXISTS presensi (
    karyawan_id TEXT NOT NULL REFERENCES karyawan(karyawan_id),
    tanggal     TEXT NOT NULL,
    jam_masuk   TEXT NOT NULL,
    jam_pulang  TEXT,
    sumber      TEXT NOT NULL DEFAULT 'portal',
    PRIMARY KEY (karyawan_id, tanggal)
);

CREATE TABLE IF NOT EXISTS pengaturan (
    kunci TEXT PRIMARY KEY,
    nilai TEXT
);

CREATE TABLE IF NOT EXISTS cuti (
    cuti_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    karyawan_id     TEXT NOT NULL REFERENCES karyawan(karyawan_id),
    tanggal_mulai   TEXT NOT NULL,
    tanggal_selesai TEXT NOT NULL,
    keterangan      TEXT,
    CHECK (tanggal_selesai >= tanggal_mulai)
);

CREATE TABLE IF NOT EXISTS pengajuan_cuti (
    id_cuti          TEXT PRIMARY KEY,
    karyawan_id      TEXT NOT NULL REFERENCES karyawan(karyawan_id),
    jenis_cuti       TEXT NOT NULL,
    tanggal_mulai    TEXT NOT NULL,
    tanggal_selesai  TEXT NOT NULL,
    alasan           TEXT,
    sumber           TEXT NOT NULL,
    status           TEXT NOT NULL CHECK (status IN ('diajukan', 'disetujui', 'ditolak')),
    catatan_hr       TEXT,
    diajukan_pada    TEXT NOT NULL,
    diputuskan_pada  TEXT,
    cuti_id          INTEGER REFERENCES cuti(cuti_id) ON DELETE SET NULL,
    CHECK (tanggal_selesai >= tanggal_mulai)
);

CREATE TABLE IF NOT EXISTS tugas (
    tugas_id      TEXT PRIMARY KEY,
    ref           TEXT NOT NULL,
    dari          TEXT NOT NULL,
    divisi_id     TEXT NOT NULL REFERENCES divisi(divisi_id),
    karyawan_id   TEXT NOT NULL REFERENCES karyawan(karyawan_id),
    judul         TEXT NOT NULL,
    tenggat       TEXT NOT NULL,
    status        TEXT NOT NULL CHECK (status IN ('baru', 'dikerjakan', 'selesai')),
    dibuat_pada   TEXT NOT NULL,
    diubah_pada   TEXT NOT NULL,
    waktu_selesai TEXT,
    hasil         TEXT CHECK (hasil IN ('berhasil', 'gagal', 'dibatalkan')),
    catatan       TEXT,
    UNIQUE (dari, ref)
);

CREATE TABLE IF NOT EXISTS nilai_atasan (
    karyawan_id TEXT NOT NULL REFERENCES karyawan(karyawan_id),
    periode     TEXT NOT NULL,
    skor        INTEGER NOT NULL CHECK (skor BETWEEN 1 AND 5),
    PRIMARY KEY (karyawan_id, periode)
);

CREATE TABLE IF NOT EXISTS penilaian_kinerja (
    karyawan_id   TEXT NOT NULL REFERENCES karyawan(karyawan_id),
    periode       TEXT NOT NULL,
    dinilai       INTEGER NOT NULL,
    tugas_dinilai INTEGER NOT NULL DEFAULT 0,
    nilai_t       REAL,
    nilai_k       REAL,
    nilai_a       REAL,
    nilai_akhir   REAL,
    kategori      TEXT NOT NULL,
    persen_bonus  INTEGER NOT NULL DEFAULT 0,
    bonus         INTEGER NOT NULL DEFAULT 0,
    catatan       TEXT,
    dihitung_pada TEXT,
    PRIMARY KEY (karyawan_id, periode)
);

CREATE TABLE IF NOT EXISTS penggajian (
    penggajian_id   TEXT PRIMARY KEY,
    periode         TEXT NOT NULL UNIQUE,
    jumlah_karyawan INTEGER NOT NULL,
    jumlah          INTEGER NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ('menunggu_bayar', 'dibayar')),
    dibayar_pada    TEXT,
    dihitung_pada   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS detail_penggajian (
    penggajian_id TEXT NOT NULL REFERENCES penggajian(penggajian_id) ON DELETE CASCADE,
    karyawan_id   TEXT NOT NULL,
    nama          TEXT NOT NULL,
    divisi_id     TEXT NOT NULL,
    gaji_pokok    INTEGER NOT NULL,
    tunjangan     INTEGER NOT NULL,
    bonus_kpi     INTEGER NOT NULL,
    total         INTEGER NOT NULL,
    PRIMARY KEY (penggajian_id, karyawan_id)
);

CREATE TABLE IF NOT EXISTS antrean_kirim (
    antrean_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    penggajian_id      TEXT NOT NULL UNIQUE REFERENCES penggajian(penggajian_id) ON DELETE CASCADE,
    tujuan             TEXT NOT NULL,
    isi_pesan          TEXT NOT NULL,
    status_kirim       TEXT NOT NULL CHECK (status_kirim IN ('belum_dikirim', 'terkirim', 'gagal')),
    kesalahan_terakhir TEXT,
    jumlah_percobaan   INTEGER NOT NULL DEFAULT 0,
    diperbarui_pada    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS lowongan (
    lowongan_id TEXT PRIMARY KEY,
    divisi_id   TEXT NOT NULL REFERENCES divisi(divisi_id),
    jabatan     TEXT NOT NULL,
    kuota       INTEGER NOT NULL CHECK (kuota >= 1),
    status      TEXT NOT NULL CHECK (status IN ('buka', 'tutup')),
    dibuat_pada TEXT NOT NULL,
    gaji_pokok  INTEGER,
    deskripsi   TEXT
);

CREATE TABLE IF NOT EXISTS pelamar (
    pelamar_id  TEXT PRIMARY KEY,
    lowongan_id TEXT NOT NULL REFERENCES lowongan(lowongan_id),
    nama        TEXT NOT NULL,
    email       TEXT NOT NULL,
    telepon     TEXT,
    tahap       TEXT NOT NULL CHECK (tahap IN ('melamar', 'seleksi', 'wawancara', 'diterima', 'ditolak')),
    karyawan_id TEXT,
    dibuat_pada TEXT NOT NULL,
    link_cv     TEXT,
    sumber      TEXT,
    catatan     TEXT
);

CREATE TABLE IF NOT EXISTS log_api (
    log_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    waktu       TEXT NOT NULL,
    arah        TEXT NOT NULL CHECK (arah IN ('masuk', 'keluar')),
    pihak       TEXT NOT NULL,
    metode      TEXT NOT NULL,
    endpoint    TEXT NOT NULL,
    ref         TEXT,
    status_code INTEGER NOT NULL,
    keterangan  TEXT
);

CREATE TABLE IF NOT EXISTS token (
    token       TEXT PRIMARY KEY,
    client_id   TEXT NOT NULL,
    kedaluwarsa REAL NOT NULL
);
"""

# Urutan hapus saat reset (anak dulu baru induk). Tabel token sengaja tidak dihapus.
TABEL_TRANSAKSI = (
    "pelamar", "lowongan", "detail_penggajian", "antrean_kirim", "penggajian",
    "penilaian_kinerja", "nilai_atasan", "tugas", "absensi", "presensi", "pengajuan_cuti", "cuti", "log_api",
    "karyawan", "divisi",
)


def cfg():
    return current_app.config["HRM"]


def buka(path):
    conn = sqlite3.connect(path, timeout=10, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    return conn


def get_db():
    if "db" not in g:
        g.db = buka(cfg()["database"])
    return g.db


def tutup(_err=None):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


@contextmanager
def transaksi(conn=None):
    """Satu transaksi lokal. BEGIN IMMEDIATE mengunci penulisan sehingga permintaan yang datang
    bersamaan (misalnya dua POST /v1/tugas) diproses bergantian, bukan tercampur."""
    conn = conn or get_db()
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def init_app(app):
    app.teardown_appcontext(tutup)
    with app.app_context():
        conn = get_db()
        conn.executescript(SKEMA)
        _tambah_kolom_baru(conn)
        if conn.execute("SELECT COUNT(*) FROM karyawan").fetchone()[0] == 0:
            with transaksi(conn):
                muat_seed(conn)
        # Hari pertama aturan "tidak check-in = alpa" berlaku. Hari sebelumnya dianggap hadir,
        # karena Portal Absen belum ada (pengaman supaya KPI tidak jatuh).
        conn.execute("INSERT OR IGNORE INTO pengaturan (kunci, nilai) VALUES ('presensi_mulai', ?)",
                     (waktu.hari_ini().isoformat(),))


def _tambah_kolom_baru(conn):
    """Database yang dibuat sebelum kolom ini ada ditambah kolomnya tanpa menghapus data."""
    ada = {r["name"] for r in conn.execute("PRAGMA table_info(tugas)")}
    if "hasil" not in ada:
        conn.execute("ALTER TABLE tugas ADD COLUMN hasil TEXT CHECK (hasil IN ('berhasil', 'gagal', 'dibatalkan'))")
    if "catatan" not in ada:
        conn.execute("ALTER TABLE tugas ADD COLUMN catatan TEXT")
    for tabel, kolom in (("lowongan", ("gaji_pokok INTEGER", "deskripsi TEXT")),
                         ("pelamar", ("link_cv TEXT", "sumber TEXT", "catatan TEXT")),
                         ("absensi", ("alasan TEXT", "dicatat_pada TEXT")),
                         ("cuti", ("sumber TEXT", "jenis TEXT")),
                         ("penilaian_kinerja", ("dihitung_pada TEXT",))):
        ada = {r["name"] for r in conn.execute(f"PRAGMA table_info({tabel})")}
        for k in kolom:
            if k.split()[0] not in ada:
                conn.execute(f"ALTER TABLE {tabel} ADD COLUMN {k}")
    # Tabel kpi_periode digabung ke penilaian_kinerja: waktu hitungnya dipindahkan dulu, baru tabelnya dibuang.
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'kpi_periode'").fetchone():
        with transaksi(conn):
            conn.execute("""UPDATE penilaian_kinerja SET dihitung_pada =
                                (SELECT k.dihitung_pada FROM kpi_periode k WHERE k.periode = penilaian_kinerja.periode)""")
            conn.execute("DROP TABLE kpi_periode")
    # Penanda catatan cuti dari data awal (tidak bisa dihapus dari daftar izin/sakit/cuti).
    conn.execute("UPDATE cuti SET sumber = 'seed' WHERE sumber IS NULL AND keterangan = 'Cuti (dari data awal)'")
    # Jenis catatan cuti (izin / sakit / cuti). Data lama: ikuti jenis pengajuan SCM bila ada, selain itu cuti.
    conn.execute("""UPDATE cuti SET jenis = COALESCE(
                        (SELECT CASE p.jenis_cuti WHEN 'sakit' THEN 'sakit' WHEN 'penting' THEN 'izin' ELSE 'cuti' END
                           FROM pengajuan_cuti p WHERE p.cuti_id = cuti.cuti_id), 'cuti')
                     WHERE jenis IS NULL""")


def muat_seed(conn):
    """Memuat data master dari seed. Karyawan berstatus cuti mendapat catatan cuti sepanjang
    periode demo karena seed tidak menyimpan tanggal cuti."""
    with open(cfg()["seed"], encoding="utf-8") as f:
        seed = json.load(f)
    for i, d in enumerate(seed["divisi"]):
        conn.execute("INSERT INTO divisi (divisi_id, nama, urutan) VALUES (?, ?, ?)",
                     (d["divisi_id"], d["nama"], i))
    for k in seed["karyawan"]:
        conn.execute(
            """INSERT INTO karyawan (karyawan_id, divisi_id, nama, jabatan, tanggal_masuk, email,
                                     status, gaji_pokok, tunjangan)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (k["karyawan_id"], k["divisi_id"], k["nama"], k["jabatan"], k["tanggal_masuk"],
             k["email"], k["status"], k["gaji_pokok"], k["tunjangan"]))
    awal, akhir = waktu.batas_periode(cfg()["periode_demo"])
    for k in seed["karyawan"]:
        if k["status"] == "cuti":
            conn.execute(
                "INSERT INTO cuti (karyawan_id, tanggal_mulai, tanggal_selesai, keterangan, sumber, jenis) VALUES (?, ?, ?, ?, 'seed', 'cuti')",
                (k["karyawan_id"], awal.isoformat(), akhir.isoformat(), "Cuti (dari data awal)"))


def reset_data(conn=None):
    """Menghapus semua data transaksi, memuat ulang seed, dan otomatis mengembalikan nomor urut
    (ID baru dihitung dari ID terbesar yang ada, jadi tugas berikutnya kembali TSK-0001)."""
    conn = conn or get_db()
    with transaksi(conn):
        for tabel in TABEL_TRANSAKSI:
            conn.execute(f"DELETE FROM {tabel}")
        conn.execute("DELETE FROM sqlite_sequence WHERE name IN ('absensi', 'cuti', 'antrean_kirim', 'log_api')")
        muat_seed(conn)


def id_berikutnya(conn, tabel, kolom, awalan, digit):
    """ID berikutnya = nomor terbesar + 1, misalnya TSK-0001, EMP-023, LOW-001."""
    terbesar = 0
    for (nilai,) in conn.execute(f"SELECT {kolom} FROM {tabel} WHERE {kolom} LIKE ?", (awalan + "%",)):
        akhiran = nilai[len(awalan):]
        if akhiran.isdigit():
            terbesar = max(terbesar, int(akhiran))
    return f"{awalan}{terbesar + 1:0{digit}d}"

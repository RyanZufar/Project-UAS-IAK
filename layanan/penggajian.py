"""Penggajian: hitung gaji, kirim ke Keuangan, kirim ulang, dan terima status pembayaran.

Dua status dipisah:
  - status bisnis   : menunggu_bayar -> dibayar (hanya diubah oleh PUT dari Keuangan)
  - status pengiriman: belum_dikirim -> terkirim / gagal (hasil POST ke Keuangan)
"""
import json

import klien
import waktu
from db import get_db, transaksi
from layanan import GagalLayanan
from layanan.kpi import karyawan_digaji


def _data(conn, periode):
    return conn.execute(
        """SELECT p.*, a.status_kirim, a.kesalahan_terakhir, a.jumlah_percobaan, a.isi_pesan,
                  a.diperbarui_pada AS kirim_diperbarui
             FROM penggajian p LEFT JOIN antrean_kirim a USING (penggajian_id) WHERE p.periode = ?""",
        (periode,)).fetchone()


def hitung_gaji(periode):
    if not waktu.periode_valid(periode):
        raise GagalLayanan("Periode harus berformat YYYY-MM")
    conn = get_db()
    with transaksi(conn):
        ada = _data(conn, periode)
        if ada and ada["status_kirim"] != "belum_dikirim":
            raise GagalLayanan(f"Penggajian {ada['penggajian_id']} sudah pernah dikirim ke Keuangan, jadi isinya "
                               "dikunci dan tidak bisa dihitung ulang.")
        if not conn.execute("SELECT 1 FROM penilaian_kinerja WHERE periode = ? LIMIT 1", (periode,)).fetchone():
            raise GagalLayanan(f"KPI periode {periode} belum dihitung. Hitung KPI dulu.")
        daftar = karyawan_digaji(conn, periode)
        if not daftar:
            raise GagalLayanan(f"Tidak ada karyawan yang digaji pada periode {periode}")
        bonus = {r["karyawan_id"]: r["bonus"] for r in
                 conn.execute("SELECT karyawan_id, bonus FROM penilaian_kinerja WHERE periode = ?", (periode,))}

        detail, per_divisi = [], {}
        for k in daftar:
            b = bonus.get(k["karyawan_id"], 0)
            total = k["gaji_pokok"] + k["tunjangan"] + b
            detail.append((k["karyawan_id"], k["nama"], k["divisi_id"], k["gaji_pokok"], k["tunjangan"], b, total))
            per_divisi[k["divisi_id"]] = per_divisi.get(k["divisi_id"], 0) + total
        penggajian_id = f"GAJI-{periode}"
        isi = {"ref": penggajian_id, "periode": periode, "jumlah_karyawan": len(detail),
               "jumlah": sum(d[-1] for d in detail),
               "rincian_divisi": [{"divisi": d, "jumlah": j} for d, j in per_divisi.items()],
               # Keuangan memeriksa total = gaji_pokok + tunjangan - potongan, jadi bonus KPI masuk ke tunjangan.
               "rincian_pegawai": [{"id_pegawai": kid, "nama": nama, "divisi": div, "gaji_pokok": pokok,
                                    "tunjangan": tunj + bonus_kpi, "potongan": 0, "bonus_kpi": bonus_kpi,
                                    "total": total}
                                   for kid, nama, div, pokok, tunj, bonus_kpi, total in detail]}
        sekarang = waktu.sekarang()
        teks_isi = json.dumps(isi, ensure_ascii=False)

        if ada:
            conn.execute("DELETE FROM detail_penggajian WHERE penggajian_id = ?", (penggajian_id,))
            conn.execute("UPDATE penggajian SET jumlah_karyawan = ?, jumlah = ?, dihitung_pada = ? WHERE penggajian_id = ?",
                         (isi["jumlah_karyawan"], isi["jumlah"], sekarang, penggajian_id))
            conn.execute("UPDATE antrean_kirim SET isi_pesan = ?, diperbarui_pada = ? WHERE penggajian_id = ?",
                         (teks_isi, sekarang, penggajian_id))
        else:
            conn.execute("""INSERT INTO penggajian (penggajian_id, periode, jumlah_karyawan, jumlah, status, dihitung_pada)
                            VALUES (?, ?, ?, ?, 'menunggu_bayar', ?)""",
                         (penggajian_id, periode, isi["jumlah_karyawan"], isi["jumlah"], sekarang))
            conn.execute("""INSERT INTO antrean_kirim (penggajian_id, tujuan, isi_pesan, status_kirim, diperbarui_pada)
                            VALUES (?, 'keuangan', ?, 'belum_dikirim', ?)""", (penggajian_id, teks_isi, sekarang))
        conn.executemany(
            """INSERT INTO detail_penggajian (penggajian_id, karyawan_id, nama, divisi_id, gaji_pokok, tunjangan,
                                              bonus_kpi, total) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            [(penggajian_id, *d) for d in detail])
    return isi


def kirim(periode, ulang=False):
    """Kirim ke Keuangan (ulang=False) atau Kirim ulang (ulang=True). Mengembalikan (berhasil, pesan)."""
    conn = get_db()
    with transaksi(conn):
        row = _data(conn, periode)
        if not row:
            raise GagalLayanan(f"Gaji periode {periode} belum dihitung. Tekan Hitung gaji dulu.")
        if row["status_kirim"] == "terkirim":
            raise GagalLayanan(f"{row['penggajian_id']} sudah terkirim ke Keuangan")
        if ulang and row["status_kirim"] != "gagal":
            raise GagalLayanan("Kirim ulang hanya untuk pengiriman yang gagal")
        if not ulang and row["status_kirim"] != "belum_dikirim":
            raise GagalLayanan("Pengiriman sebelumnya gagal; gunakan tombol Kirim ulang")
        # Tandai sudah ada upaya kirim sebelum memanggil Keuangan, supaya isi pesan langsung terkunci
        # walau server mati di tengah jalan.
        conn.execute("""UPDATE antrean_kirim SET status_kirim = 'gagal', jumlah_percobaan = jumlah_percobaan + 1,
                            kesalahan_terakhir = 'Pengiriman terputus sebelum ada jawaban dari Keuangan',
                            diperbarui_pada = ? WHERE penggajian_id = ?""", (waktu.sekarang(), row["penggajian_id"]))
    isi = json.loads(row["isi_pesan"])  # ref dan isi selalu sama untuk kirim ulang

    hasil = klien.panggil("keuangan", "POST", "/v1/penggajian", json=isi, ref=isi["ref"])

    pid = row["penggajian_id"]
    if hasil.kode == 201:
        berhasil, kesalahan = True, None
        pesan = f"{pid} terkirim ke Keuangan (201). Status bisnis tetap menunggu_bayar sampai Keuangan membayar."
    elif hasil.kode == 409:
        berhasil, kesalahan = True, None
        pesan = f"Keuangan menjawab 409: {pid} sudah tercatat di sana. Status pengiriman dianggap terkirim."
    elif hasil.kode == 401:
        berhasil, kesalahan = False, f"Keuangan menolak token HRM (401): {hasil.pesan or 'token ditolak'}"
        pesan = kesalahan + ". Periksa client_secret Keuangan di config.json, lalu Kirim ulang."
    elif hasil.kode == 502:
        berhasil, kesalahan = False, f"502: {hasil.pesan}"
        pesan = f"Keuangan tidak dapat dihubungi ({kesalahan}). Data tetap tersimpan; tekan Kirim ulang setelah Keuangan hidup."
    else:
        berhasil, kesalahan = False, f"Keuangan menjawab {hasil.kode}: {hasil.pesan or 'tanpa pesan'}"
        pesan = kesalahan + ". Pengiriman tidak diulang otomatis."

    with transaksi(conn):
        dibayar = conn.execute("SELECT status FROM penggajian WHERE penggajian_id = ?", (pid,)).fetchone()["status"] == "dibayar"
        status_kirim = "terkirim" if berhasil or dibayar else "gagal"  # status dibayar tidak diturunkan
        conn.execute("""UPDATE antrean_kirim SET status_kirim = ?, kesalahan_terakhir = ?, diperbarui_pada = ?
                         WHERE penggajian_id = ?""",
                     (status_kirim, None if status_kirim == "terkirim" else kesalahan, waktu.sekarang(), pid))
    return berhasil, pesan


def terima_status_bayar(penggajian_id, data):
    """PUT /v1/penggajian/{id}/status dari Keuangan. Idempoten: dikirim dua kali hasilnya sama."""
    conn = get_db()
    with transaksi(conn):
        row = conn.execute("SELECT * FROM penggajian WHERE penggajian_id = ?", (penggajian_id,)).fetchone()
        if not row:
            raise GagalLayanan(f"Penggajian {penggajian_id} tidak ditemukan", 404)
        if data.get("status") != "dibayar":
            raise GagalLayanan("status hanya boleh bernilai 'dibayar'")
        if not waktu.tanggal_valid(data.get("dibayar_pada")):
            raise GagalLayanan("dibayar_pada harus berformat YYYY-MM-DD")
        if row["status"] != "dibayar":
            conn.execute("UPDATE penggajian SET status = 'dibayar', dibayar_pada = ? WHERE penggajian_id = ?",
                         (data["dibayar_pada"], penggajian_id))
        # Kalau Keuangan sudah membayar, berarti datanya sudah sampai.
        conn.execute("""UPDATE antrean_kirim SET status_kirim = 'terkirim', kesalahan_terakhir = NULL, diperbarui_pada = ?
                         WHERE penggajian_id = ? AND status_kirim != 'terkirim'""", (waktu.sekarang(), penggajian_id))
        row = conn.execute("SELECT * FROM penggajian WHERE penggajian_id = ?", (penggajian_id,)).fetchone()
    return {"penggajian_id": row["penggajian_id"], "periode": row["periode"], "status": row["status"],
            "dibayar_pada": row["dibayar_pada"]}


def cek_beban_gaji(periode):
    """Mencocokkan beban gaji di laba rugi Keuangan dengan total HRM. Mengembalikan (cocok, pesan)."""
    row = _data(get_db(), periode)
    if not row:
        raise GagalLayanan(f"Gaji periode {periode} belum dihitung")
    hasil = klien.panggil("keuangan", "GET", f"/v1/laporan/laba-rugi?periode={periode}")
    if hasil.kode != 200 or not isinstance(hasil.body, dict):
        raise GagalLayanan(f"Gagal membaca laba rugi Keuangan ({hasil.kode}): {hasil.pesan or 'tanpa pesan'}", 502)
    beban = (hasil.body.get("beban") or {}).get("gaji")
    if beban == row["jumlah"]:
        return True, f"Cocok: beban gaji di Keuangan Rp{beban:,} sama dengan total HRM.".replace(",", ".")
    return False, (f"Belum cocok: beban gaji di Keuangan {beban!r}, total HRM Rp{row['jumlah']:,}.".replace(",", ".")
                   + " Wajar bila gaji belum dikirim atau belum dicatat Keuangan.")


def unduh_pdf(periode):
    """PDF penggajian dari Keuangan: voucher utang gaji sebelum dibayar, bukti pembayaran sesudahnya."""
    row = _data(get_db(), periode)
    if not row:
        raise GagalLayanan(f"Gaji periode {periode} belum dihitung")
    if row["status_kirim"] != "terkirim":
        raise GagalLayanan(f"{row['penggajian_id']} belum terkirim ke Keuangan, jadi PDF-nya belum ada")
    isi, kesalahan = klien.unduh("keuangan", f"/v1/penggajian/{row['penggajian_id']}/pdf")
    if kesalahan:
        raise GagalLayanan(f"PDF {row['penggajian_id']} tidak bisa diunduh. {kesalahan}", 502)
    return isi, f"{row['penggajian_id']}.pdf"


def data_penggajian(periode):
    conn = get_db()
    row = _data(conn, periode)
    if not row:
        return None
    detail = conn.execute(
        """SELECT dp.* FROM detail_penggajian dp JOIN divisi d USING (divisi_id)
            WHERE dp.penggajian_id = ? ORDER BY d.urutan, dp.karyawan_id""", (row["penggajian_id"],)).fetchall()
    isi = json.loads(row["isi_pesan"])
    return {"p": row, "detail": detail, "isi": isi, "isi_teks": json.dumps(isi, ensure_ascii=False, indent=2)}

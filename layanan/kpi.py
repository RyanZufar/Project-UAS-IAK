"""Penilaian kinerja (KPI) per karyawan per periode.

Komponen (skala 0-100):
  T = tugas selesai tepat tenggat / tugas yang bisa dinilai x 100              (T5)
  K = (hari kerja efektif - alpa) / hari kerja efektif x 100                  (T1-T3, T22)
  A = skor atasan 1-5 x 20                                                     (T7)
Nilai akhir: 40% T + 30% K + 30% A bila punya tugas, selain itu 50% K + 50% A (T6).
Bonus: >= 90 -> 10% gaji pokok, 75-89 -> 5%, di bawahnya 0, tanpa potongan.
"""
from datetime import date

import waktu
from db import get_db, transaksi
from layanan import GagalLayanan

LABEL_KATEGORI = {"sangat_baik": "Sangat baik", "baik": "Baik", "cukup": "Cukup",
                  "kurang": "Kurang", "tidak_dinilai": "Tidak dinilai"}


def karyawan_digaji(conn, periode):
    """Karyawan yang digaji (dan dinilai) pada periode: sudah masuk sebelum akhir periode dan belum
    keluar sebelum awal periode. Karyawan keluar tetap digaji di bulan terakhirnya (T10)."""
    awal, akhir = waktu.batas_periode(periode)
    return conn.execute(
        """SELECT k.*, d.urutan FROM karyawan k JOIN divisi d USING (divisi_id)
            WHERE k.tanggal_masuk <= ? AND (k.tanggal_keluar IS NULL OR k.tanggal_keluar >= ?)
            ORDER BY d.urutan, k.karyawan_id""", (akhir.isoformat(), awal.isoformat())).fetchall()


def penggajian_terkunci(conn, periode):
    row = conn.execute(
        """SELECT a.status_kirim FROM penggajian p JOIN antrean_kirim a USING (penggajian_id)
            WHERE p.periode = ?""", (periode,)).fetchone()
    return row is not None and row["status_kirim"] != "belum_dikirim"


def kategori(nilai):
    if nilai >= 90:
        return "sangat_baik", 10
    if nilai >= 75:
        return "baik", 5
    if nilai >= 60:
        return "cukup", 0
    return "kurang", 0


def simpan_nilai_atasan(periode, form):
    _cek_periode(periode)
    conn = get_db()
    with transaksi(conn):
        if penggajian_terkunci(conn, periode):
            raise GagalLayanan(f"Gaji periode {periode} sudah dikirim; KPI periode ini dikunci")
        jumlah = 0
        for k in karyawan_digaji(conn, periode):
            teks = form.get(f"skor_{k['karyawan_id']}")
            if teks is None:
                continue
            if teks not in ("1", "2", "3", "4", "5"):
                raise GagalLayanan(f"Skor atasan {k['nama']} harus 1 sampai 5")
            conn.execute("""INSERT INTO nilai_atasan (karyawan_id, periode, skor) VALUES (?, ?, ?)
                            ON CONFLICT (karyawan_id, periode) DO UPDATE SET skor = excluded.skor""",
                         (k["karyawan_id"], periode, int(teks)))
            jumlah += 1
    return jumlah


def hitung_kpi(periode):
    _cek_periode(periode)
    conn = get_db()
    hari_ini = waktu.hari_ini()
    with transaksi(conn):
        if penggajian_terkunci(conn, periode):
            raise GagalLayanan(f"Gaji periode {periode} sudah dikirim ke Keuangan; KPI periode ini dikunci")
        daftar = karyawan_digaji(conn, periode)
        if not daftar:
            raise GagalLayanan(f"Tidak ada karyawan pada periode {periode}")
        skor = {r["karyawan_id"]: r["skor"] for r in
                conn.execute("SELECT karyawan_id, skor FROM nilai_atasan WHERE periode = ?", (periode,))}
        hasil = [_nilai_dasar(conn, k, periode, hari_ini) for k in daftar]
        belum = [k["nama"] for k, h in zip(daftar, hasil) if h["dinilai"] and k["karyawan_id"] not in skor]
        if belum:
            contoh = ", ".join(belum[:3]) + ("…" if len(belum) > 3 else "")
            raise GagalLayanan(f"Nilai atasan periode {periode} belum disimpan untuk {len(belum)} karyawan "
                               f"({contoh}). Simpan nilai atasan dulu.")

        conn.execute("DELETE FROM penilaian_kinerja WHERE periode = ?", (periode,))
        total_bonus = dinilai = 0
        for k, h in zip(daftar, hasil):
            if h["dinilai"]:
                h["nilai_a"] = skor[k["karyawan_id"]] * 20
                if h["tugas_dinilai"]:
                    nilai = 0.4 * h["nilai_t"] + 0.3 * h["nilai_k"] + 0.3 * h["nilai_a"]
                else:
                    nilai = 0.5 * h["nilai_k"] + 0.5 * h["nilai_a"]
                kat, persen = kategori(nilai)  # dibandingkan sebelum dibulatkan (T8)
                h.update(nilai_akhir=round(nilai, 2), kategori=kat, persen_bonus=persen,
                         bonus=k["gaji_pokok"] * persen // 100)
                dinilai += 1
                total_bonus += h["bonus"]
            conn.execute(
                """INSERT INTO penilaian_kinerja (karyawan_id, periode, dinilai, tugas_dinilai, nilai_t, nilai_k,
                       nilai_a, nilai_akhir, kategori, persen_bonus, bonus, catatan)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (k["karyawan_id"], periode, int(h["dinilai"]), h["tugas_dinilai"], _bulat(h.get("nilai_t")),
                 _bulat(h.get("nilai_k")), h.get("nilai_a"), h.get("nilai_akhir"), h.get("kategori", "tidak_dinilai"),
                 h.get("persen_bonus", 0), h.get("bonus", 0), h.get("catatan")))
        conn.execute("""INSERT INTO kpi_periode (periode, dihitung_pada) VALUES (?, ?)
                        ON CONFLICT (periode) DO UPDATE SET dihitung_pada = excluded.dihitung_pada""",
                     (periode, waktu.sekarang()))
        # T9: hasil Hitung gaji yang belum dikirim dibatalkan supaya tidak memakai bonus lama.
        dibatalkan = conn.execute(
            """DELETE FROM penggajian WHERE periode = ? AND penggajian_id IN
                   (SELECT penggajian_id FROM antrean_kirim WHERE status_kirim = 'belum_dikirim')""",
            (periode,)).rowcount
    return {"dinilai": dinilai, "tidak_dinilai": len(daftar) - dinilai, "total_bonus": total_bonus,
            "gaji_dibatalkan": bool(dibatalkan)}


def _nilai_dasar(conn, k, periode, hari_ini):
    """Menghitung T dan K satu karyawan, atau menandainya tidak dinilai."""
    awal, akhir = waktu.batas_periode(periode)
    masuk = date.fromisoformat(k["tanggal_masuk"])
    if awal <= masuk <= akhir:
        return _tidak_dinilai("Masuk di periode ini (belum dinilai di bulan pertama)")
    batas = min(akhir, hari_ini)  # T22: hari yang belum terjadi tidak dihitung
    if k["tanggal_keluar"]:
        batas = min(batas, date.fromisoformat(k["tanggal_keluar"]))
    hari = set(waktu.hari_kerja(awal, batas))
    if not hari:
        return _tidak_dinilai("Belum ada hari kerja yang berlalu di periode ini")

    rentang_cuti = [(date.fromisoformat(r["tanggal_mulai"]), date.fromisoformat(r["tanggal_selesai"]))
                    for r in conn.execute(
                        """SELECT tanggal_mulai, tanggal_selesai FROM cuti
                            WHERE karyawan_id = ? AND tanggal_selesai >= ? AND tanggal_mulai <= ?""",
                        (k["karyawan_id"], awal.isoformat(), batas.isoformat()))]
    hari_cuti = {h for h in hari if any(m <= h <= s for m, s in rentang_cuti)}
    absen = {date.fromisoformat(r["tanggal"]): r["keterangan"] for r in conn.execute(
        "SELECT tanggal, keterangan FROM absensi WHERE karyawan_id = ? AND tanggal BETWEEN ? AND ?",
        (k["karyawan_id"], awal.isoformat(), batas.isoformat()))}
    sisa = hari - hari_cuti  # cuti didahulukan bila bertabrakan dengan catatan absensi
    izin_sakit = sum(1 for h in sisa if absen.get(h) in ("izin", "sakit"))
    efektif = len(sisa) - izin_sakit
    if efektif <= 0:
        return _tidak_dinilai("Cuti, izin, atau sakit sepanjang hari kerja periode ini")
    alpa = sum(1 for h in sisa if absen.get(h) == "alpa")
    nilai_k = (efektif - alpa) / efektif * 100

    dinilai_t = tepat = 0
    for t in conn.execute("SELECT status, tenggat, waktu_selesai FROM tugas WHERE karyawan_id = ? AND substr(dibuat_pada, 1, 7) = ?",
                          (k["karyawan_id"], periode)):
        if t["status"] == "selesai" or date.fromisoformat(t["tenggat"]) < hari_ini:
            dinilai_t += 1
            if t["status"] == "selesai" and t["waktu_selesai"][:10] <= t["tenggat"]:
                tepat += 1
    catatan = f"{efektif} hari kerja efektif, {alpa} alpa"
    return {"dinilai": True, "tugas_dinilai": dinilai_t, "nilai_k": nilai_k,
            "nilai_t": (tepat / dinilai_t * 100) if dinilai_t else None,
            "catatan": catatan + (f"; {tepat} dari {dinilai_t} tugas tepat waktu" if dinilai_t else "; tanpa tugas yang dinilai")}


def hasil_kpi(periode):
    conn = get_db()
    return {
        "dihitung_pada": (conn.execute("SELECT dihitung_pada FROM kpi_periode WHERE periode = ?", (periode,)).fetchone() or [None])[0],
        "baris": conn.execute(
            """SELECT p.*, k.nama, k.divisi_id, k.gaji_pokok FROM penilaian_kinerja p JOIN karyawan k USING (karyawan_id)
               JOIN divisi d USING (divisi_id) WHERE p.periode = ? ORDER BY d.urutan, k.karyawan_id""", (periode,)).fetchall(),
        "terkunci": penggajian_terkunci(conn, periode),
    }


def daftar_untuk_nilai_atasan(periode):
    conn = get_db()
    skor = {r["karyawan_id"]: r["skor"] for r in
            conn.execute("SELECT karyawan_id, skor FROM nilai_atasan WHERE periode = ?", (periode,))}
    return [(k, skor.get(k["karyawan_id"])) for k in karyawan_digaji(conn, periode)]


def _tidak_dinilai(alasan):
    return {"dinilai": False, "tugas_dinilai": 0, "kategori": "tidak_dinilai", "catatan": alasan}


def _bulat(x):
    return None if x is None else round(x, 2)


def _cek_periode(periode):
    if not waktu.periode_valid(periode):
        raise GagalLayanan("Periode harus berformat YYYY-MM")

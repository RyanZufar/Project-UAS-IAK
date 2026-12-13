"""Tampilan web HRM. Tombol memanggil server HRM sendiri; server HRM yang memanggil sistem lain
dengan token. Halaman tampilan tidak memerlukan token (GD bagian 9)."""
import io

from flask import (Blueprint, current_app, flash, jsonify, redirect, render_template, request, send_file, session,
                   url_for)

import auth_web
import klien
import log_api
from db import get_db, reset_data
from layanan import GagalLayanan
from layanan import karyawan as svc_karyawan
from layanan import kpi as svc_kpi
from layanan import pengajuan_cuti as svc_pengajuan
from layanan import penggajian as svc_gaji
from layanan import presensi as svc_presensi
from layanan import rekrutmen as svc_rekrutmen
from layanan import tugas as svc_tugas
from waktu import hari_ini, periode_valid

bp = Blueprint("web", __name__)

MENU = [("web.rekrutmen", "Rekrutmen"), ("web.karyawan", "Karyawan"), ("web.absensi", "Absensi & Cuti"),
        ("web.tugas", "Tugas"), ("web.kpi", "KPI"), ("web.penggajian", "Penggajian")]


@bp.app_context_processor
def _konteks():
    return {"menu": MENU, "label_kategori": svc_kpi.LABEL_KATEGORI}


@bp.app_template_filter("rupiah")
def rupiah(n):
    return "-" if n is None else "Rp" + f"{int(n):,}".replace(",", ".")


@bp.app_template_filter("angka")
def _angka(x):
    return "-" if x is None else f"{x:.2f}".replace(".", ",")


def _periode():
    return request.values.get("periode") or current_app.config["HRM"]["periode_demo"]


def _periode_ok(periode):
    if periode_valid(periode):
        return True
    flash("Periode harus berformat YYYY-MM", "gagal")
    return False


def _jalankan(fungsi, sukses=None):
    """Menjalankan aksi; pesan berhasil atau penolakan ditampilkan sebagai notifikasi.
    Mengembalikan hasil fungsi, atau None bila ditolak."""
    try:
        hasil = fungsi()
    except GagalLayanan as e:
        flash(e.pesan, "gagal")
        return None
    if sukses:
        flash(sukses(hasil) if callable(sukses) else sukses, "sukses")
    return hasil


@bp.before_request
def _wajib_login():
    if request.endpoint == "web.login" or session.get("pengguna"):
        return None
    if request.endpoint in ("web.status_koneksi", "web.log"):
        return jsonify({"error": "Belum login"}), 401
    tujuan = request.full_path.rstrip("?") if request.method == "GET" else None
    return redirect(url_for("web.login", next=tujuan))


def _tujuan_aman(tujuan):
    """Hanya izinkan alamat di dalam HRM sendiri sebagai tujuan setelah login."""
    if tujuan and tujuan.startswith("/") and not tujuan.startswith("//") and "\\" not in tujuan:
        return tujuan
    return url_for("web.tugas")


@bp.route("/login", methods=["GET", "POST"])
def login():
    if session.get("pengguna"):
        return redirect(url_for("web.tugas"))
    tujuan = request.values.get("next") or ""
    username = ""
    if request.method == "POST":
        alamat = request.remote_addr or "-"
        username = (request.form.get("username") or "").strip()
        sisa = auth_web.sisa_kunci(alamat)
        if sisa:
            flash(f"Terlalu banyak percobaan gagal. Coba lagi dalam {sisa} detik.", "gagal")
        elif auth_web.cocok(alamat, username, request.form.get("password") or ""):
            karyawan = session.get("karyawan_id")
            session.clear()  # sesi baru setiap login; sesi Portal Absen di browser yang sama tetap dipertahankan
            if karyawan:
                session["karyawan_id"] = karyawan
            session.permanent = True
            session["pengguna"] = username
            return redirect(_tujuan_aman(tujuan))
        else:
            sisa = auth_web.sisa_kunci(alamat)
            flash("Username atau password salah." + (f" Login dikunci {sisa} detik." if sisa else ""), "gagal")
    return render_template("login.html", tujuan=tujuan, username=username)


@bp.post("/logout")
def logout():
    session.pop("pengguna", None)
    flash("Kamu sudah keluar.", "sukses")
    return redirect(url_for("web.login"))


@bp.get("/")
def beranda():
    return redirect(url_for("web.tugas"))


@bp.get("/rekrutmen")
def rekrutmen():
    return render_template("rekrutmen.html", lowongan=svc_rekrutmen.daftar_lowongan(),
                           divisi=svc_karyawan.daftar_divisi(), jabatan=svc_karyawan.daftar_jabatan(),
                           saran_gaji=svc_rekrutmen.saran_gaji(), persen_tunjangan=svc_rekrutmen.PERSEN_TUNJANGAN)


@bp.post("/lowongan")
def buat_lowongan():
    _jalankan(lambda: svc_rekrutmen.buat_lowongan(request.form), lambda lid: f"Lowongan {lid} dibuat")
    return redirect(url_for("web.rekrutmen"))


def _pesan_tahap(h):
    email = f"(anggap email pemberitahuan dikirim ke {h['email']})"
    if h["tahap"] == "wawancara":
        return f"{h['nama']} dipanggil interview {email}"
    if h["tahap"] == "ditolak":
        return f"{h['nama']} ditolak {email}"
    pesan = f"{h['nama']} diterima dan menjadi karyawan {h['karyawan_id']} {email}"
    if h["tutup"]:
        pesan += ". Kuota terpenuhi, lowongan ditutup"
        if h["ditolak_otomatis"]:
            pesan += f" dan {h['ditolak_otomatis']} pelamar lain otomatis ditolak"
    return pesan


@bp.post("/pelamar/<pelamar_id>/tahap")
def ubah_tahap(pelamar_id):
    _jalankan(lambda: svc_rekrutmen.ubah_tahap(pelamar_id, request.form.get("aksi")), _pesan_tahap)
    return redirect(url_for("web.rekrutmen"))


@bp.get("/karyawan")
def karyawan():
    divisi = request.args.get("divisi") or None
    return render_template("karyawan.html", karyawan=svc_karyawan.daftar_karyawan(divisi),
                           divisi=svc_karyawan.daftar_divisi(), divisi_pilih=divisi,
                           jabatan=svc_karyawan.daftar_jabatan())


@bp.post("/karyawan")
def tambah_karyawan():
    _jalankan(lambda: svc_karyawan.tambah_karyawan(request.form), lambda kid: f"Karyawan {kid} ditambahkan")
    return redirect(url_for("web.karyawan"))


@bp.get("/karyawan/<karyawan_id>/ubah")
def ubah_karyawan_form(karyawan_id):
    k = _jalankan(lambda: svc_karyawan.ambil_karyawan(get_db(), karyawan_id))
    if k is None:
        return redirect(url_for("web.karyawan"))
    return render_template("karyawan_ubah.html", k=k, divisi=svc_karyawan.daftar_divisi(),
                           jabatan=svc_karyawan.daftar_jabatan())


@bp.post("/karyawan/<karyawan_id>/ubah")
def ubah_karyawan(karyawan_id):
    ok = _jalankan(lambda: svc_karyawan.ubah_karyawan(karyawan_id, request.form) or True, f"Data {karyawan_id} disimpan")
    if not ok:
        return redirect(url_for("web.ubah_karyawan_form", karyawan_id=karyawan_id))
    return redirect(url_for("web.karyawan"))


@bp.post("/karyawan/<karyawan_id>/mulai-cuti")
def mulai_cuti(karyawan_id):
    _jalankan(lambda: svc_karyawan.mulai_cuti(karyawan_id, request.form),
              lambda h: f"{h[0]} mulai cuti {h[1]} sampai {h[2]}. Tanggal cuti tercatat dan status menjadi cuti.")
    return redirect(url_for("web.absensi"))


@bp.post("/karyawan/<karyawan_id>/status")
def ganti_status(karyawan_id):
    status = request.form.get("status")
    _jalankan(lambda: svc_karyawan.ganti_status(karyawan_id, status), f"Status {karyawan_id} menjadi {status}")
    return redirect(url_for("web.absensi"))


@bp.get("/absensi")
def absensi():
    periode = _periode()
    if not _periode_ok(periode):
        return redirect(url_for("web.absensi"))
    return render_template("absensi.html", periode=periode, karyawan=svc_karyawan.daftar_karyawan(),
                           izin_sakit=svc_presensi.daftar_izin_sakit(periode), cuti=svc_karyawan.daftar_cuti(periode),
                           rekap=svc_presensi.rekap(periode), hadir_hari_ini=svc_presensi.kehadiran_hari_ini(),
                           atur=svc_presensi.pengaturan(), presensi_mulai=svc_presensi.presensi_mulai().isoformat(),
                           cuti_hari_ini=svc_karyawan.cuti_hari_ini(), hari_ini=hari_ini().isoformat(),
                           pengajuan=svc_pengajuan.daftar_pengajuan(), jenis_cuti=svc_pengajuan.JENIS_CUTI)


@bp.post("/absensi")
def catat_izin_sakit():
    _jalankan(lambda: svc_presensi.catat_izin_sakit(request.form),
              lambda h: f"{h[1].capitalize()} {h[0]} dicatat untuk {h[2]} hari kerja")
    periode = (request.form.get("tanggal_mulai") or "")[:7]
    return redirect(url_for("web.absensi", periode=periode if periode_valid(periode) else None))


@bp.post("/absensi/<int:absensi_id>/hapus")
def hapus_izin_sakit(absensi_id):
    _jalankan(lambda: svc_presensi.hapus_izin_sakit(absensi_id), lambda h: f"Catatan {h[1]} {h[0]} tanggal {h[2]} dihapus")
    return redirect(url_for("web.absensi", periode=request.form.get("periode") or None))


@bp.post("/absensi/isi-contoh")
def isi_contoh_presensi():
    _jalankan(svc_presensi.isi_contoh, lambda j: f"Contoh presensi diisi: {j['hadir']} hadir, {j['terlambat']} terlambat, "
                                                f"{j['alpa']} tanpa check-in (alpa), bulan berjalan sampai kemarin")
    return redirect(url_for("web.absensi"))


@bp.post("/cuti")
def catat_cuti():
    _jalankan(lambda: svc_karyawan.catat_cuti(request.form), lambda nama: f"Cuti {nama} dicatat")
    return redirect(url_for("web.absensi"))


@bp.post("/pengajuan-cuti/<id_cuti>/setujui")
def setujui_cuti(id_cuti):
    def pesan(hasil):
        nama, mulai_sekarang = hasil
        return f"Pengajuan {id_cuti} ({nama}) disetujui" + ("; status menjadi cuti mulai hari ini" if mulai_sekarang else "")
    _jalankan(lambda: svc_pengajuan.setujui(id_cuti, request.form), pesan)
    return redirect(url_for("web.absensi"))


@bp.post("/pengajuan-cuti/<id_cuti>/tolak")
def tolak_cuti(id_cuti):
    _jalankan(lambda: svc_pengajuan.tolak(id_cuti, request.form), lambda nama: f"Pengajuan {id_cuti} ({nama}) ditolak")
    return redirect(url_for("web.absensi"))


@bp.get("/tugas")
def tugas():
    return render_template("tugas.html", tugas=svc_tugas.daftar_tugas(), otomatis=svc_tugas.status_dari_pengirim())


@bp.post("/tugas/<tugas_id>/status")
def majukan_tugas(tugas_id):
    _jalankan(lambda: svc_tugas.majukan_status(tugas_id), lambda s: f"Status {tugas_id} menjadi {s}")
    return redirect(url_for("web.tugas"))


@bp.get("/kpi")
def kpi():
    periode = _periode()
    if not _periode_ok(periode):
        return redirect(url_for("web.kpi"))
    return render_template("kpi.html", periode=periode, hasil=svc_kpi.hasil_kpi(periode),
                           nilai=svc_kpi.daftar_untuk_nilai_atasan(periode))


@bp.post("/kpi/<periode>/nilai-atasan")
def simpan_nilai_atasan(periode):
    _jalankan(lambda: svc_kpi.simpan_nilai_atasan(periode, request.form),
              lambda n: f"Nilai atasan {n} karyawan untuk periode {periode} disimpan")
    return redirect(url_for("web.kpi", periode=periode))


@bp.post("/kpi/<periode>/hitung")
def hitung_kpi(periode):
    def pesan(h):
        teks = (f"KPI {periode} dihitung: {h['dinilai']} karyawan dinilai, {h['tidak_dinilai']} tidak dinilai, "
                f"total bonus {rupiah(h['total_bonus'])}.")
        return teks + (" Hasil Hitung gaji yang belum dikirim dibatalkan; tekan Hitung gaji lagi." if h["gaji_dibatalkan"] else "")
    _jalankan(lambda: svc_kpi.hitung_kpi(periode), pesan)
    return redirect(url_for("web.kpi", periode=periode))


@bp.get("/penggajian")
def penggajian():
    periode = _periode()
    if not _periode_ok(periode):
        return redirect(url_for("web.penggajian"))
    return render_template("penggajian.html", periode=periode, data=svc_gaji.data_penggajian(periode),
                           kpi_dihitung=svc_kpi.hasil_kpi(periode)["dihitung_pada"])


@bp.post("/penggajian/<periode>/hitung")
def hitung_gaji(periode):
    _jalankan(lambda: svc_gaji.hitung_gaji(periode),
              lambda isi: f"Gaji {periode} dihitung: {isi['jumlah_karyawan']} karyawan, total {rupiah(isi['jumlah'])}")
    return redirect(url_for("web.penggajian", periode=periode))


def _hasil_berpesan(fungsi, periode):
    hasil = _jalankan(fungsi)
    if hasil:
        flash(hasil[1], "sukses" if hasil[0] else "gagal")
    return redirect(url_for("web.penggajian", periode=periode))


@bp.post("/penggajian/<periode>/kirim")
def kirim_gaji(periode):
    return _hasil_berpesan(lambda: svc_gaji.kirim(periode, ulang=False), periode)


@bp.post("/penggajian/<periode>/kirim-ulang")
def kirim_ulang_gaji(periode):
    return _hasil_berpesan(lambda: svc_gaji.kirim(periode, ulang=True), periode)


@bp.post("/penggajian/<periode>/cek-beban")
def cek_beban(periode):
    return _hasil_berpesan(lambda: svc_gaji.cek_beban_gaji(periode), periode)


@bp.get("/penggajian/<periode>/pdf")
def unduh_pdf_gaji(periode):
    hasil = _jalankan(lambda: svc_gaji.unduh_pdf(periode))
    if not hasil:
        return redirect(url_for("web.penggajian", periode=periode))
    isi, nama = hasil
    return send_file(io.BytesIO(isi), mimetype="application/pdf", as_attachment=True, download_name=nama)


@bp.get("/status-koneksi")
def status_koneksi():
    return jsonify(klien.status_koneksi())


@bp.get("/log-api")
def log():
    return jsonify(log_api.terbaru(50))


@bp.post("/reset")
def reset():
    reset_data()
    flash("Data demo HRM direset: transaksi dihapus dan data awal dimuat ulang.", "sukses")
    return redirect(url_for("web.tugas"))

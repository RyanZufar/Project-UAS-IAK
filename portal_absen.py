"""Portal Absen (/absen): karyawan hanya check-in dan check-out.

Dijalankan oleh server HRM yang sama, dengan login terpisah dari login HR: sesi HR disimpan di kunci
"pengguna" dan sesi karyawan di kunci "karyawan_id", sehingga keduanya bisa aktif di satu browser.
Username = ID karyawan (EMP-001), password = ID huruf kecil tanpa tanda strip (emp001).
ID karyawan selalu diambil dari sesi, tidak pernah dari isian form. Jam selalu dari server.
"""
import hmac

from flask import Blueprint, flash, redirect, render_template, request, session, url_for

import auth_web
import waktu
from db import get_db
from layanan import GagalLayanan
from layanan import presensi as svc_presensi

bp = Blueprint("absen", __name__, url_prefix="/absen")
HARI = ("Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu")
BULAN = ("Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus", "September", "Oktober",
         "November", "Desember")


def password_karyawan(karyawan_id):
    """EMP-001 -> emp001 (password demo)."""
    return karyawan_id.lower().replace("-", "")


def _saya():
    kid = session.get("karyawan_id")
    return get_db().execute("SELECT * FROM karyawan WHERE karyawan_id = ?", (kid,)).fetchone() if kid else None


@bp.before_request
def _wajib_login_karyawan():
    if request.endpoint == "absen.masuk":
        return None
    k = _saya()
    if not k or k["status"] != "aktif":
        session.pop("karyawan_id", None)
        if k:
            flash(f"Kamu berstatus {k['status']}, jadi tidak bisa memakai Portal Absen.", "gagal")
        return redirect(url_for("absen.masuk"))
    return None


@bp.route("/masuk", methods=["GET", "POST"])
def masuk():
    if (k := _saya()) and k["status"] == "aktif":
        return redirect(url_for("absen.portal"))
    username = ""
    if request.method == "POST":
        alamat = request.remote_addr or "-"
        username = (request.form.get("username") or "").strip().upper()
        sisa = auth_web.sisa_kunci(alamat)
        if sisa:
            flash(f"Terlalu banyak percobaan gagal. Coba lagi dalam {sisa} detik.", "gagal")
            return render_template("absen_masuk.html", username=username)
        k = get_db().execute("SELECT * FROM karyawan WHERE karyawan_id = ?", (username,)).fetchone()
        benar = bool(k) and hmac.compare_digest(password_karyawan(k["karyawan_id"]), request.form.get("password") or "")
        auth_web.catat_percobaan(alamat, benar)
        if not benar:
            sisa = auth_web.sisa_kunci(alamat)
            flash("ID karyawan atau password salah." + (f" Login dikunci {sisa} detik." if sisa else ""), "gagal")
        elif k["status"] != "aktif":
            c = get_db().execute("""SELECT COALESCE(jenis, 'cuti') FROM cuti WHERE karyawan_id = ?
                                     AND tanggal_mulai <= ? AND tanggal_selesai >= ?""",
                                 (k["karyawan_id"], waktu.hari_ini().isoformat(), waktu.hari_ini().isoformat())).fetchone()
            keadaan = f"tercatat {c[0]} hari ini" if c and k["status"] == "cuti" else f"berstatus {k['status']}"
            flash(f"{k['nama']} {keadaan}, jadi tidak bisa memakai Portal Absen.", "gagal")
        else:
            hr = session.get("pengguna")
            session.clear()  # sesi baru setiap login; sesi HR di browser yang sama tetap dipertahankan
            if hr:
                session["pengguna"] = hr
            session.permanent = True
            session["karyawan_id"] = k["karyawan_id"]
            return redirect(url_for("absen.portal"))
    return render_template("absen_masuk.html", username=username)


@bp.post("/keluar")
def keluar():
    session.pop("karyawan_id", None)
    return redirect(url_for("absen.masuk"))


@bp.get("")
def portal():
    hari = waktu.hari_ini()
    return render_template("absen.html", saya=_saya(), b=svc_presensi.status_saya(session["karyawan_id"]),
                           atur=svc_presensi.pengaturan(), jam=waktu.jam_sekarang(),
                           tanggal=f"{HARI[hari.weekday()]}, {hari.day} {BULAN[hari.month - 1]} {hari.year}")


def _jalankan(fungsi, sukses):
    try:
        flash(sukses(fungsi()), "sukses")
    except GagalLayanan as e:
        flash(e.pesan, "gagal")
    return redirect(url_for("absen.portal"))


@bp.post("/check-in")
def check_in():
    return _jalankan(lambda: svc_presensi.check_in(session["karyawan_id"]),
                     lambda h: f"Check-in jam {h[1]} tercatat ({'tepat waktu' if h[0] == 'hadir' else 'terlambat'})")


@bp.post("/check-out")
def check_out():
    return _jalankan(lambda: svc_presensi.check_out(session["karyawan_id"]), lambda jam: f"Check-out jam {jam} tercatat")

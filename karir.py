"""Halaman Karir (/karir): terbuka untuk umum tanpa login.

Menampilkan lowongan yang masih buka dan menerima lamaran (nama, email, telepon, link CV opsional).
Halaman ini tidak menampilkan data pelamar mana pun dan tidak bisa mengubah apa pun selain
mengirim lamaran baru. Kabar hasil lamaran dianggap dikirim HR lewat email.
"""
from flask import Blueprint, redirect, render_template, request, url_for

from layanan import GagalLayanan
from layanan import rekrutmen as svc_rekrutmen

bp = Blueprint("karir", __name__, url_prefix="/karir")


@bp.get("")
def daftar():
    return render_template("karir_daftar.html", lowongan=svc_rekrutmen.lowongan_buka())


@bp.route("/<lowongan_id>", methods=["GET", "POST"])
def lowongan(lowongan_id):
    try:
        low = svc_rekrutmen.ambil_lowongan_buka(lowongan_id)
    except GagalLayanan as e:
        return render_template("karir_tutup.html", pesan=e.pesan), 404
    galat = None
    if request.method == "POST":
        try:
            pid = svc_rekrutmen.lamar(lowongan_id, request.form)
            return redirect(url_for("karir.terkirim", no=pid, low=lowongan_id))
        except GagalLayanan as e:
            galat = e.pesan
    return render_template("karir_lowongan.html", low=low, galat=galat, isian=request.form)


@bp.get("/terkirim")
def terkirim():
    return render_template("karir_terkirim.html", no=request.args.get("no", ""))

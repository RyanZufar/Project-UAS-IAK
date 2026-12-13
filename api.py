"""Endpoint yang dipanggil sistem lain (kontrak Grand Design bagian 4-6).

Semua /v1/... wajib token kecuali GET /v1/health. Format error selalu {"error": "pesan"}.
"""
from flask import Blueprint, g, jsonify, request

import auth
from db import reset_data
from layanan import GagalLayanan
from layanan import karyawan, pengajuan_cuti, penggajian, tugas
from log_api import catat

bp = Blueprint("api", __name__)


def _body_json():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise GagalLayanan("Body harus berupa objek JSON")
    return data


@bp.errorhandler(GagalLayanan)
def _gagal(e):
    return jsonify({"error": e.pesan, **e.tambahan}), e.kode


@bp.after_request
def _catat_masuk(resp):
    if request.path != "/v1/health":
        body = request.get_json(silent=True)
        ref = body.get("ref") if isinstance(body, dict) and isinstance(body.get("ref"), str) else None
        endpoint = request.full_path.rstrip("?")
        keterangan = None
        if resp.status_code >= 400 and resp.is_json:
            keterangan = (resp.get_json(silent=True) or {}).get("error")
        catat("masuk", g.get("client_id") or g.get("pihak"), request.method, endpoint, ref, resp.status_code, keterangan)
    return resp


@bp.post("/oauth/token")
def token():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        data = request.form.to_dict()
    g.pihak = str(data.get("client_id") or "-")[:30]
    return jsonify(auth.terbitkan_token(data.get("client_id"), data.get("client_secret")))


@bp.get("/v1/health")
def health():
    return jsonify({"status": "ok", "sistem": "hrm"})


@bp.get("/v1/karyawan")
@auth.wajib_token()
def daftar_karyawan():
    return jsonify(karyawan.daftar_publik(request.args.get("divisi"), request.args.get("status")))


@bp.get("/v1/karyawan/<karyawan_id>")
@auth.wajib_token()
def detail_karyawan(karyawan_id):
    return jsonify(karyawan.detail_publik(karyawan_id))


@bp.post("/v1/tugas")
@auth.wajib_token()
def buat_tugas():
    return jsonify(tugas.buat_tugas(_body_json(), g.client_id)), 201


@bp.get("/v1/tugas/<tugas_id>")
@auth.wajib_token()
def detail_tugas(tugas_id):
    return jsonify(tugas.ambil_tugas(tugas_id))


@bp.put("/v1/tugas/<tugas_id>/status")
@auth.wajib_token()
def ubah_status_tugas(tugas_id):
    return jsonify(tugas.ubah_status_api(tugas_id, _body_json(), g.client_id))


@bp.post("/v1/cuti")
@auth.wajib_token("scm", "crm", "keuangan")
def ajukan_cuti():
    return jsonify(pengajuan_cuti.ajukan(_body_json(), g.client_id)), 201


@bp.get("/v1/cuti")
@auth.wajib_token("scm", "crm", "keuangan")
def riwayat_cuti():
    return jsonify(pengajuan_cuti.riwayat(request.args.get("id_pegawai")))


@bp.put("/v1/penggajian/<penggajian_id>/status")
@auth.wajib_token("keuangan")
def status_penggajian(penggajian_id):
    return jsonify(penggajian.terima_status_bayar(penggajian_id, _body_json()))


@bp.post("/v1/demo/reset")
@auth.wajib_token("demo")
def demo_reset():
    reset_data()
    return jsonify({"status": "ok", "pesan": "Data transaksi HRM dihapus dan data awal dimuat ulang"})

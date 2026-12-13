"""Server HRM: API untuk sistem lain + tampilan web, dalam satu aplikasi Flask (GD bagian 9).

Jalankan:  python app.py
"""
from datetime import timedelta

from flask import Flask, jsonify, request

import db
import konfigurasi
from api import bp as api_bp
from portal_absen import bp as absen_bp
from karir import bp as karir_bp
from layanan.karyawan import akhiri_cuti_otomatis, mulai_cuti_terjadwal
from web import bp as web_bp


def create_app(cfg=None):
    cfg = cfg or konfigurasi.muat()
    app = Flask(__name__)
    app.config["HRM"] = cfg
    app.secret_key = cfg.get("secret_key_flask") or "hrm-dev"
    # SameSite=Lax mencegah situs lain mengirim form atas nama petugas yang sedang login.
    app.config.update(PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
                      SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_HTTPONLY=True)
    app.json.sort_keys = False
    app.json.ensure_ascii = False

    db.init_app(app)
    app.register_blueprint(api_bp)
    app.register_blueprint(web_bp)
    app.register_blueprint(absen_bp)
    app.register_blueprint(karir_bp)

    @app.before_request
    def _cuti_terjadwal():
        if request.endpoint != "static":
            akhiri_cuti_otomatis()
            mulai_cuti_terjadwal()

    def _api():
        return request.path.startswith(("/v1/", "/oauth/"))

    @app.errorhandler(404)
    def _404(e):
        return (jsonify({"error": "Endpoint tidak ditemukan"}), 404) if _api() else (e.get_body(), 404)

    @app.errorhandler(405)
    def _405(e):
        return (jsonify({"error": "Metode tidak diizinkan untuk endpoint ini"}), 405) if _api() else (e.get_body(), 405)

    @app.errorhandler(500)
    def _500(e):
        return (jsonify({"error": "Terjadi kesalahan di server HRM"}), 500) if _api() else ("Terjadi kesalahan di server HRM", 500)

    return app


if __name__ == "__main__":
    aplikasi = create_app()
    port = aplikasi.config["HRM"]["port"]
    print(f"[HRM] Tampilan: http://localhost:{port}   API: http://localhost:{port}/v1/health")
    aplikasi.run(host="0.0.0.0", port=port, threaded=True)

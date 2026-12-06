"""Panel log API: mencatat panggilan antarsistem yang masuk dan keluar (T20).

Token dan client_secret tidak pernah dicatat. Panggilan /v1/health tidak dicatat supaya log tidak
tertutup oleh pengecekan lampu koneksi yang berjalan tiap 30 detik (T26).
"""
from flask import current_app

import waktu
from db import get_db


def catat(arah, pihak, metode, endpoint, ref, status_code, keterangan=None):
    try:
        get_db().execute(
            """INSERT INTO log_api (waktu, arah, pihak, metode, endpoint, ref, status_code, keterangan)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (waktu.sekarang(), arah, pihak or "-", metode, endpoint, ref, status_code,
             (keterangan or None) and str(keterangan)[:300]))
    except Exception:  # noqa: BLE001 - kegagalan log tidak boleh menggagalkan transaksi
        current_app.logger.exception("Gagal mencatat log API")


def terbaru(batas=50):
    rows = get_db().execute("SELECT * FROM log_api ORDER BY log_id DESC LIMIT ?", (batas,)).fetchall()
    return [dict(r) for r in rows]

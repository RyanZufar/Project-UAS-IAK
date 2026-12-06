"""Token Bearer 15 menit (GD bagian 4): POST /oauth/token dan pemeriksaan header Authorization."""
import hmac
import secrets
import time
from functools import wraps

from flask import g, request

from db import cfg, get_db
from layanan import GagalLayanan

UMUR_TOKEN = 15 * 60


def terbitkan_token(client_id, client_secret):
    if not client_id or not client_secret:
        raise GagalLayanan("client_id dan client_secret wajib diisi", 400)
    rahasia = cfg()["client_secrets"].get(str(client_id))
    if not rahasia or not hmac.compare_digest(str(rahasia), str(client_secret)):
        raise GagalLayanan("client_id atau client_secret salah", 401)
    token = secrets.token_urlsafe(32)
    sekarang = time.time()
    conn = get_db()
    conn.execute("DELETE FROM token WHERE kedaluwarsa < ?", (sekarang,))
    conn.execute("INSERT INTO token (token, client_id, kedaluwarsa) VALUES (?, ?, ?)",
                 (token, client_id, sekarang + UMUR_TOKEN))
    return {"access_token": token, "token_type": "Bearer", "expires_in": UMUR_TOKEN}


def wajib_token(*client_diizinkan):
    """Dekorator endpoint /v1. Tanpa argumen: semua client bertoken sah boleh memanggil.
    Dengan argumen: hanya client tersebut; client lain dijawab 401 karena 403 tidak ada di
    daftar kode status kontrak (usulan Tabel 2.3 no. 4)."""

    def dekorator(fungsi):
        @wraps(fungsi)
        def pembungkus(*args, **kwargs):
            header = request.headers.get("Authorization", "")
            token = header[7:].strip() if header.startswith("Bearer ") else ""
            baris = get_db().execute(
                "SELECT client_id FROM token WHERE token = ? AND kedaluwarsa > ?",
                (token, time.time())).fetchone() if token else None
            if not baris:
                raise GagalLayanan("Token tidak ada, salah, atau sudah kedaluwarsa", 401)
            g.client_id = baris["client_id"]
            if client_diizinkan and g.client_id not in client_diizinkan:
                raise GagalLayanan(f"Client '{g.client_id}' tidak berhak memanggil endpoint ini", 401)
            return fungsi(*args, **kwargs)

        return pembungkus

    return dekorator

"""Login tampilan web HRM (terpisah dari token API).

- Hanya halaman web yang butuh login. Endpoint /v1/... dan /oauth/token tetap memakai token Bearer,
  jadi kontrak dengan CRM, SCM, dan Keuangan tidak berubah.
- Password dicocokkan dengan hash di config.json (tidak pernah disimpan sebagai teks asli).
- Setelah 5 kali gagal berturut-turut, login dikunci 60 detik untuk memperlambat tebak-tebakan password.
"""
import hmac
import threading
import time

from flask import current_app
from werkzeug.security import check_password_hash

BATAS_GAGAL = 5
LAMA_KUNCI = 60

_kunci = threading.Lock()
_gagal = {}  # alamat -> (jumlah_gagal, terkunci_sampai)


def sisa_kunci(alamat):
    """Detik tersisa sebelum boleh mencoba lagi, atau 0 bila tidak terkunci."""
    with _kunci:
        _, sampai = _gagal.get(alamat, (0, 0))
    return max(0, int(sampai - time.time() + 0.999))


def cocok(alamat, username, password):
    akun = current_app.config["HRM"].get("akun_web") or {}
    benar = (bool(akun.get("password_hash"))
             and hmac.compare_digest(str(akun.get("username", "")), str(username or ""))
             and check_password_hash(akun["password_hash"], password or ""))
    return catat_percobaan(alamat, benar)


def catat_percobaan(alamat, benar):
    """Mencatat hasil percobaan login (HR maupun Portal Absen) untuk aturan kunci 5x gagal."""
    with _kunci:
        if benar:
            _gagal.pop(alamat, None)
        else:
            jumlah = _gagal.get(alamat, (0, 0))[0] + 1
            _gagal[alamat] = (0, time.time() + LAMA_KUNCI) if jumlah >= BATAS_GAGAL else (jumlah, 0)
    return benar


def reset_percobaan():
    with _kunci:
        _gagal.clear()

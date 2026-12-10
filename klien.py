"""Client HRM untuk memanggil sistem lain (Keuangan) dan mengecek health CRM, SCM, Keuangan.

- Token disimpan beserta waktu terbitnya dan diminta ulang sebelum 15 menit habis.
- Bila mendapat 401, HRM meminta token baru lalu mengulang permintaan satu kali.
- Gangguan koneksi atau batas waktu tunggu dilaporkan sebagai 502 (aturan GD).
- Semua panggilan diberi header ngrok-skip-browser-warning: true.
"""
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, NamedTuple

import requests
from flask import current_app

from log_api import catat

HEADER_NGROK = {"ngrok-skip-browser-warning": "true"}
_kirim = requests.request  # diganti saat pengujian otomatis
_token_cache = {}  # nama sistem -> (token, berlaku_sampai)


class Hasil(NamedTuple):
    kode: int
    body: Any
    pesan: str | None


def _sistem(nama):
    s = current_app.config["HRM"]["sistem_lain"][nama]
    return {**s, "base_url": s["base_url"].rstrip("/")}


def _timeout():
    return current_app.config["HRM"].get("timeout_detik", 10)


def _ringkas(err):
    teks = str(err)
    return teks if len(teks) <= 160 else teks[:157] + "..."


def _baca_json(resp):
    try:
        return resp.json()
    except ValueError:
        return None


def _ambil_token(nama, s, paksa_baru=False):
    simpanan = _token_cache.get(nama)
    if simpanan and not paksa_baru and simpanan[1] > time.time():
        return simpanan[0], None
    try:
        r = _kirim("POST", s["base_url"] + "/oauth/token", headers=HEADER_NGROK, timeout=_timeout(),
                   json={"client_id": s.get("client_id", "hrm"), "client_secret": s.get("client_secret", "")})
    except requests.RequestException as e:
        catat("keluar", nama, "POST", "/oauth/token", None, 502, _ringkas(e))
        return None, Hasil(502, None, f"{nama.capitalize()} tidak dapat dihubungi: {_ringkas(e)}")
    body = _baca_json(r)
    catat("keluar", nama, "POST", "/oauth/token", None, r.status_code)
    token = body.get("access_token") if isinstance(body, dict) else None
    if r.status_code != 200 or not token:
        pesan = body.get("error") if isinstance(body, dict) else None
        return None, Hasil(r.status_code if r.status_code != 200 else 502, body,
                           f"Gagal mendapat token dari {nama.capitalize()} ({r.status_code})" + (f": {pesan}" if pesan else ""))
    umur = int(body.get("expires_in", 900))
    _token_cache[nama] = (token, time.time() + umur - 30)
    return token, None


def panggil(nama, metode, path, json=None, ref=None):
    s = _sistem(nama)
    for percobaan in (1, 2):
        token, gagal = _ambil_token(nama, s, paksa_baru=percobaan == 2)
        if gagal:
            return gagal
        try:
            r = _kirim(metode, s["base_url"] + path, json=json, timeout=_timeout(),
                       headers={**HEADER_NGROK, "Authorization": f"Bearer {token}"})
        except requests.RequestException as e:
            catat("keluar", nama, metode, path, ref, 502, _ringkas(e))
            return Hasil(502, None, f"{nama.capitalize()} tidak dapat dihubungi: {_ringkas(e)}")
        catat("keluar", nama, metode, path, ref, r.status_code)
        body = _baca_json(r)
        if r.status_code == 401 and percobaan == 1:
            _token_cache.pop(nama, None)
            continue
        return Hasil(r.status_code, body, body.get("error") if isinstance(body, dict) else None)
    raise AssertionError("tidak tercapai")


def unduh(nama, path):
    """GET file (misalnya PDF) dari sistem lain dengan token yang sama seperti panggil().
    Mengembalikan (isi_bytes, None) atau (None, pesan_kesalahan)."""
    s = _sistem(nama)
    for percobaan in (1, 2):
        token, gagal = _ambil_token(nama, s, paksa_baru=percobaan == 2)
        if gagal:
            return None, gagal.pesan
        try:
            r = _kirim("GET", s["base_url"] + path, timeout=_timeout(),
                       headers={**HEADER_NGROK, "Authorization": f"Bearer {token}"})
        except requests.RequestException as e:
            catat("keluar", nama, "GET", path, None, 502, _ringkas(e))
            return None, f"{nama.capitalize()} tidak dapat dihubungi: {_ringkas(e)}"
        catat("keluar", nama, "GET", path, None, r.status_code)
        if r.status_code == 401 and percobaan == 1:
            _token_cache.pop(nama, None)
            continue
        break
    if r.status_code == 200 and r.content.startswith(b"%PDF"):
        return r.content, None
    body = _baca_json(r)
    pesan = body.get("error") if isinstance(body, dict) else None
    if r.status_code == 200:
        pesan = "jawaban bukan file PDF"
    return None, f"{nama.capitalize()} menjawab {r.status_code}" + (f": {pesan}" if pesan else "")


def status_koneksi():
    """Lampu koneksi ke CRM, SCM, Keuangan dari GET /v1/health (tidak dicatat di log)."""
    cfg = current_app.config["HRM"]
    target = {n: s["base_url"].rstrip("/") + "/v1/health" for n, s in cfg["sistem_lain"].items()}
    batas = cfg.get("timeout_health_detik", 3)

    def cek(url):
        try:
            return _kirim("GET", url, headers=HEADER_NGROK, timeout=batas).status_code == 200
        except requests.RequestException:
            return False

    with ThreadPoolExecutor(max_workers=len(target)) as ex:
        hasil = dict(zip(target, ex.map(cek, target.values())))
    return hasil


def reset_cache():
    _token_cache.clear()

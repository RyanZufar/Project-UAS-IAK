"""Memuat konfigurasi HRM dari config.json.

Alamat server lain dan client_secret disimpan di file ini, bukan di kode (aturan GD bagian 4).
Kalau config.json belum ada, file dibuat dari config.contoh.json dengan secret acak untuk
client crm, scm, keuangan, dan demo. Secret dari Keuangan untuk client "hrm" tetap harus diisi manual.

Akun login tampilan web disimpan sebagai hash password (bukan teks asli). Kalau belum ada, akun
dibuat otomatis dengan password acak yang dicetak sekali di terminal; ganti lewat atur_password.py.
"""
import json
import secrets
from pathlib import Path

from werkzeug.security import generate_password_hash

FOLDER = Path(__file__).resolve().parent


def muat(path=None):
    path = Path(path) if path else FOLDER / "config.json"
    if not path.exists():
        _buat_config_awal(path)
    cfg = json.loads(path.read_text(encoding="utf-8"))
    if not (cfg.get("akun_web") or {}).get("password_hash"):
        _buat_akun_web(path, cfg)
    for kunci in ("database", "seed"):
        p = Path(cfg[kunci])
        cfg[kunci] = str(p if p.is_absolute() else (FOLDER / p).resolve())
    return cfg


def simpan_akun_web(path, cfg, username, password):
    """Menyimpan akun login tampilan web (hash password) ke config.json."""
    cfg["akun_web"] = {"username": username, "password_hash": generate_password_hash(password)}
    path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")


def _buat_config_awal(path):
    cfg = json.loads((FOLDER / "config.contoh.json").read_text(encoding="utf-8"))
    for client in cfg["client_secrets"]:
        cfg["client_secrets"][client] = secrets.token_urlsafe(24)
    cfg["secret_key_flask"] = secrets.token_hex(16)
    path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[HRM] {path.name} dibuat dengan secret acak. Bagikan secret tiap client secara pribadi, "
          "dan isi sistem_lain.keuangan.client_secret dengan secret dari Keuangan.")


def _buat_akun_web(path, cfg):
    username = (cfg.get("akun_web") or {}).get("username") or "admin"
    password = secrets.token_urlsafe(9)
    simpan_akun_web(path, cfg, username, password)
    print("=" * 70)
    print("[HRM] Akun login tampilan web dibuat.")
    print(f"      Username : {username}")
    print(f"      Password : {password}")
    print("      Password ini hanya ditampilkan sekali. Ganti kapan saja dengan:")
    print("      python atur_password.py")
    print("=" * 70)

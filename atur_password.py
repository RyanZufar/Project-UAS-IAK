"""Mengganti username dan password login tampilan web HRM.

Jalankan:  python atur_password.py
Password disimpan sebagai hash di config.json. Restart server HRM setelah mengganti password.
"""
import getpass
import json

import konfigurasi


def main():
    path = konfigurasi.FOLDER / "config.json"
    if not path.exists():
        raise SystemExit("config.json belum ada. Jalankan python app.py sekali dulu.")
    cfg = json.loads(path.read_text(encoding="utf-8"))
    lama = (cfg.get("akun_web") or {}).get("username") or "admin"
    username = input(f"Username [{lama}]: ").strip() or lama
    while True:
        password = getpass.getpass("Password baru (minimal 8 karakter, tidak terlihat saat diketik): ")
        if len(password) < 8:
            print("Password terlalu pendek.")
            continue
        if getpass.getpass("Ulangi password: ") != password:
            print("Password tidak sama, ulangi.")
            continue
        break
    konfigurasi.simpan_akun_web(path, cfg, username, password)
    print(f"Akun web '{username}' disimpan. Restart server HRM (Ctrl+C lalu python app.py).")


if __name__ == "__main__":
    main()

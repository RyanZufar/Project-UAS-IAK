"""Simulasi panggilan CRM/SCM ke HRM (pengganti sementara selama CRM dan SCM belum siap).

Contoh:
  python simulasi_crm_scm.py scm "Negosiasi perpanjangan kontrak LIC-003 (Kolektif Indie)" --ref LIC-003-2026-12 --tenggat 2026-12-20
  python simulasi_crm_scm.py crm "Eskalasi tiket TIK-0004: lagu tidak bisa diputar" --ref TIK-0004
  python simulasi_crm_scm.py cek TSK-0001 --sebagai scm
Menjalankan perintah yang sama dua kali dengan --ref yang sama menunjukkan penolakan 409.
"""
import argparse
import json
import uuid

import requests

import konfigurasi

DIVISI = {"scm": "LIS", "crm": "SUP"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pengirim", choices=["crm", "scm", "cek"])
    ap.add_argument("judul_atau_id")
    ap.add_argument("--ref")
    ap.add_argument("--tenggat", default="2026-12-20")
    ap.add_argument("--sebagai", choices=["crm", "scm"], default="scm", help="identitas untuk perintah cek")
    a = ap.parse_args()

    cfg = konfigurasi.muat()
    base = f"http://localhost:{cfg['port']}"
    client = a.sebagai if a.pengirim == "cek" else a.pengirim
    t = requests.post(f"{base}/oauth/token", timeout=10,
                      json={"client_id": client, "client_secret": cfg["client_secrets"][client]}).json()["access_token"]
    hdr = {"Authorization": f"Bearer {t}"}

    if a.pengirim == "cek":
        r = requests.get(f"{base}/v1/tugas/{a.judul_atau_id}", headers=hdr, timeout=10)
    else:
        body = {"ref": a.ref or f"SIM-{uuid.uuid4().hex[:6].upper()}", "dari": client,
                "divisi": DIVISI[client], "tenggat": a.tenggat, "judul": a.judul_atau_id}
        print("POST /v1/tugas", json.dumps(body, ensure_ascii=False))
        r = requests.post(f"{base}/v1/tugas", headers=hdr, json=body, timeout=10)
    print("->", r.status_code, json.dumps(r.json(), ensure_ascii=False))


if __name__ == "__main__":
    main()

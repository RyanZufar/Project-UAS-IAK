"""Mock (tiruan) server Keuangan untuk menguji HRM selama sistem Keuangan asli belum siap (GD bagian 10).

Hanya meniru bagian kontrak yang berhubungan dengan HRM:
  POST /oauth/token, GET /v1/health, POST /v1/penggajian (201 / 409), GET /v1/penggajian/{id}/pdf,
  GET /v1/laporan/laba-rugi,
  dan halaman kecil dengan tombol "Bayar gaji" yang memanggil PUT /v1/penggajian/{id}/status di HRM.

Pengaturan dibaca dari config.json HRM, jadi tidak perlu diisi dua kali:
  - secret yang diterima untuk client "hrm"  = sistem_lain.keuangan.client_secret
  - secret untuk memanggil HRM sebagai "keuangan" = client_secrets.keuangan
Jalankan:  python mock_keuangan.py      (port mengikuti sistem_lain.keuangan.base_url, bawaan 5004)
Matikan dengan Ctrl+C untuk mensimulasikan Keuangan mati (uji tombol Kirim ulang).
"""
import secrets
import time
from datetime import date
from urllib.parse import urlparse

import requests
from flask import Flask, Response, jsonify, redirect, render_template_string, request

HALAMAN = """<!doctype html><html lang="id"><head><meta charset="utf-8"><title>Mock Keuangan</title>
<style>body{font-family:system-ui,sans-serif;margin:24px;background:#f6f7f9;color:#1f2933}
table{border-collapse:collapse;background:#fff;width:100%}td,th{border:1px solid #d9dee5;padding:8px;text-align:left}
th{background:#eef1f5}.pesan{padding:10px;background:#fff8e1;border:1px solid #f0d27a;margin:12px 0}
button{padding:6px 12px;cursor:pointer}</style></head><body>
<h1>Mock Keuangan <small style="font-weight:normal;color:#66788a">tiruan untuk menguji HRM</small></h1>
{% if pesan %}<div class="pesan">{{ pesan }}</div>{% endif %}
<h2>Utang gaji dari HRM</h2>
<table><tr><th>Ref</th><th>Periode</th><th>Jumlah karyawan</th><th>Jumlah</th><th>Status</th><th>Aksi</th></tr>
{% for ref, p in data.items() %}<tr><td>{{ ref }}</td><td>{{ p.periode }}</td><td>{{ p.jumlah_karyawan }}</td>
<td>Rp{{ "{:,}".format(p.jumlah).replace(",", ".") }}</td><td>{{ p.status }}</td>
<td>{% if p.status != 'dibayar' %}<form method="post" action="/bayar/{{ ref }}"><button>Bayar gaji</button></form>
{% else %}dibayar {{ p.dibayar_pada }}{% endif %}</td></tr>
{% else %}<tr><td colspan="6">Belum ada pengajuan gaji dari HRM.</td></tr>{% endfor %}</table>
</body></html>"""


def _pdf_sederhana(teks):
    """PDF satu halaman berisi satu baris teks, cukup untuk menguji tombol unduh di HRM."""
    teks = teks.replace("\\", "").replace("(", "").replace(")", "")
    isi = f"BT /F1 14 Tf 72 760 Td ({teks}) Tj ET".encode("latin-1", "replace")
    objek = [b"<< /Type /Catalog /Pages 2 0 R >>",
             b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
             b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
             b"/Resources << /Font << /F1 5 0 R >> >> >>",
             b"<< /Length " + str(len(isi)).encode() + b" >>\nstream\n" + isi + b"\nendstream",
             b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    hasil, posisi = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objek, start=1):
        posisi.append(len(hasil))
        hasil += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(hasil)
    hasil += f"xref\n0 {len(objek) + 1}\n0000000000 65535 f \n".encode()
    hasil += b"".join(f"{p:010d} 00000 n \n".encode() for p in posisi)
    hasil += f"trailer\n<< /Size {len(objek) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(hasil)


def create_app(secret_hrm, hrm_base_url=None, secret_keuangan_di_hrm=None):
    app = Flask(__name__)
    app.json.sort_keys = False
    token_sah = {}
    penggajian = {}
    status = {"pesan": None}

    def butuh_token():
        h = request.headers.get("Authorization", "")
        t = h[7:] if h.startswith("Bearer ") else ""
        return token_sah.get(t, 0) > time.time()

    @app.post("/oauth/token")
    def token():
        d = request.get_json(silent=True) or {}
        if d.get("client_id") != "hrm" or d.get("client_secret") != secret_hrm:
            return jsonify(error="client_id atau client_secret salah"), 401
        t = secrets.token_urlsafe(24)
        token_sah[t] = time.time() + 900
        return jsonify(access_token=t, token_type="Bearer", expires_in=900)

    @app.get("/v1/health")
    def health():
        return jsonify(status="ok", sistem="keuangan (mock)")

    @app.post("/v1/penggajian")
    def terima_penggajian():
        if not butuh_token():
            return jsonify(error="Token tidak ada, salah, atau sudah kedaluwarsa"), 401
        d = request.get_json(silent=True) or {}
        wajib = ("ref", "periode", "jumlah_karyawan", "jumlah", "rincian_divisi")
        if any(k not in d for k in wajib) or not isinstance(d.get("jumlah"), int):
            return jsonify(error="Field wajib penggajian tidak lengkap atau jumlah bukan bilangan bulat"), 400
        if sum(r.get("jumlah", 0) for r in d["rincian_divisi"]) != d["jumlah"]:
            return jsonify(error="Total rincian_divisi tidak sama dengan jumlah"), 400
        rp = d.get("rincian_pegawai")
        if rp is not None:
            if not isinstance(rp, list) or not rp:
                return jsonify(error="rincian_pegawai harus berupa daftar dan tidak boleh kosong"), 400
            for i, r in enumerate(rp, start=1):
                if r.get("gaji_pokok", 0) + r.get("tunjangan", 0) - r.get("potongan", 0) != r.get("total"):
                    return jsonify(error=f"rincian_pegawai ke-{i}: total harus gaji_pokok + tunjangan - potongan"), 400
            if len({r.get("id_pegawai") for r in rp}) != len(rp):
                return jsonify(error="rincian_pegawai: id_pegawai muncul dua kali"), 400
            if sum(r["total"] for r in rp) != d["jumlah"]:
                return jsonify(error="Total rincian_pegawai tidak sama dengan jumlah"), 400
        if d["ref"] in penggajian:
            return jsonify(error=f"Penggajian dengan ref {d['ref']} dari hrm sudah tercatat"), 409
        penggajian[d["ref"]] = {**d, "status": "menunggu_bayar", "dibayar_pada": None}
        return jsonify(status="menunggu_bayar"), 201

    @app.get("/v1/penggajian/<ref>/pdf")
    def pdf_penggajian(ref):
        if not butuh_token():
            return jsonify(error="Token tidak ada, salah, atau sudah kedaluwarsa"), 401
        p = penggajian.get(ref)
        if not p:
            return jsonify(error=f"penggajian {ref} tidak ditemukan"), 404
        judul = "Bukti pembayaran" if p["status"] == "dibayar" else "Voucher utang gaji"
        return Response(_pdf_sederhana(f"{judul} {ref} Rp{p['jumlah']}"), mimetype="application/pdf",
                        headers={"Content-Disposition": f"attachment; filename={ref}.pdf"})

    @app.get("/v1/laporan/laba-rugi")
    def laba_rugi():
        if not butuh_token():
            return jsonify(error="Token tidak ada, salah, atau sudah kedaluwarsa"), 401
        periode = request.args.get("periode", "")
        gaji = sum(p["jumlah"] for p in penggajian.values() if p["periode"] == periode)
        return jsonify(periode=periode, pendapatan=0, beban={"gaji": gaji}, laba_rugi=-gaji)

    @app.get("/")
    def halaman():
        pesan, status["pesan"] = status["pesan"], None
        return render_template_string(HALAMAN, data=penggajian, pesan=pesan)

    @app.post("/bayar/<ref>")
    def bayar(ref):
        p = penggajian.get(ref)
        if not p or not hrm_base_url:
            status["pesan"] = "Data tidak ditemukan atau alamat HRM belum diatur"
            return redirect("/")
        hari_ini = date.today().isoformat()
        hdr = {"ngrok-skip-browser-warning": "true"}
        try:
            t = requests.post(f"{hrm_base_url}/oauth/token", headers=hdr, timeout=10,
                              json={"client_id": "keuangan", "client_secret": secret_keuangan_di_hrm}).json()["access_token"]
            r = requests.put(f"{hrm_base_url}/v1/penggajian/{ref}/status", timeout=10,
                             headers={**hdr, "Authorization": f"Bearer {t}"},
                             json={"status": "dibayar", "dibayar_pada": hari_ini})
        except (requests.RequestException, KeyError, ValueError) as e:
            status["pesan"] = f"Gagal memanggil HRM: {e}"
            return redirect("/")
        if r.status_code == 200:
            p.update(status="dibayar", dibayar_pada=hari_ini)
        status["pesan"] = f"PUT /v1/penggajian/{ref}/status ke HRM -> {r.status_code} {r.text[:150]}"
        return redirect("/")

    return app


if __name__ == "__main__":
    import konfigurasi

    cfg = konfigurasi.muat()
    keu = cfg["sistem_lain"]["keuangan"]
    port = urlparse(keu["base_url"]).port or 5004
    aplikasi = create_app(keu["client_secret"], f"http://localhost:{cfg['port']}", cfg["client_secrets"]["keuangan"])
    print(f"[Mock Keuangan] http://localhost:{port}")
    aplikasi.run(host="0.0.0.0", port=port)

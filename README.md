# Program HRM

Server REST, basis data, dan tampilan web modul HRM (Kelompok 10) untuk final project IAK 2026.
Teknologi: Python 3.11, Flask, SQLite, Jinja2, Requests.

## Menjalankan

```powershell
python -m pip install -r requirements.txt
python app.py
```

- Tampilan: http://localhost:5003
- Saat pertama kali dijalankan, `config.json` dibuat otomatis dari `config.contoh.json` dengan secret acak untuk client `crm`, `scm`, `keuangan`, dan `demo`.
- Bagikan tiap secret secara pribadi ke kelompok yang bersangkutan, jangan di grup umum.
- Isi `sistem_lain.keuangan.client_secret` dengan secret yang diberikan Keuangan untuk client `hrm`.
- Isi juga `base_url` CRM, SCM, dan Keuangan dengan alamat ngrok mereka.
- Basis data `hrm.db` dibuat otomatis dan diisi dari `seed/hrm.json` bila masih kosong. File itu salinan bagian HRM dari seed bersama kelompok; kalau seed bersama berubah, salin ulang ke sini.
- `config.json` dan `hrm.db` tidak ikut di-upload ke GitHub (lihat `.gitignore`), jadi tiap orang punya secret dan database sendiri.

### Login tampilan web

Halaman web HRM butuh login. Endpoint `/v1/...` untuk CRM, SCM, dan Keuangan **tidak** butuh login; mereka tetap memakai token Bearer, jadi kontrak API tidak berubah.

- Saat server pertama kali dijalankan tanpa akun web, akun `admin` dibuat dengan password acak. Password itu **dicetak sekali di terminal**.
- Password disimpan sebagai hash di `config.json` (`akun_web.password_hash`), bukan teks asli.
- Untuk mengganti username atau password, jalankan perintah berikut, lalu restart server:

```powershell
python atur_password.py
```

- Setelah 5 kali gagal berturut-turut, login dikunci 60 detik.
- Sesi login berlaku 8 jam. Tombol **Keluar** ada di bagian bawah sidebar.

### Membuka lewat ngrok

```powershell
ngrok http --domain=<domain-statis-hrm>.ngrok-free.app 5003
```

### Menguji tanpa kelompok lain (mock)

Jalankan mock Keuangan. Pengaturannya dibaca dari `config.json` HRM:

```powershell
python mock_keuangan.py
```

Buka http://localhost:5004 untuk tombol **Bayar gaji**. Tombol itu memanggil `PUT /v1/penggajian/{id}/status` di HRM. Untuk mensimulasikan Keuangan mati, hentikan mock dengan Ctrl+C.

Simulasi CRM/SCM mengirim tugas:

```powershell
python simulasi_crm_scm.py scm "Negosiasi perpanjangan kontrak LIC-003 (Kolektif Indie)" --ref LIC-003-2026-12
```

```powershell
python simulasi_crm_scm.py crm "Eskalasi tiket TIK-0004: lagu tidak bisa diputar" --ref TIK-0004
```

### Uji otomatis

```powershell
python -m unittest -v
```

## Isi folder

| File | Isi |
|---|---|
| `app.py` | Membuat aplikasi Flask, error JSON untuk `/v1` |
| `api.py` | Endpoint kontrak GD: token, health, karyawan, tugas, status penggajian, reset demo |
| `web.py`, `templates/`, `static/` | Tampilan: Rekrutmen, Karyawan, Absensi & Cuti, Tugas, KPI, Penggajian, lampu koneksi, log API |
| `portal_absen.py`, `templates/absen*.html` | Portal Absen `/absen`: karyawan login dengan ID karyawan (password `emp001` untuk `EMP-001`) lalu check-in (06:00–12:00, tepat waktu sampai 09:00) dan check-out |
| `layanan/presensi.py` | Status harian (hadir/terlambat/alpa/izin/sakit/cuti), rekap, isi contoh presensi. Izin, sakit, dan cuti dicatat HR lewat satu form (tabel `cuti` dengan kolom `jenis`) |
| `karir.py`, `templates/karir_*.html` | Halaman Karir `/karir` tanpa login: daftar lowongan buka dan form lamaran (nama, email, telepon, link CV opsional). Lamaran masuk ke menu Rekrutmen; HR memilih Interview/Tolak lalu Terima/Tolak, dan Terima langsung menjadikan pelamar karyawan |
| `layanan/` | Logika bisnis: `tugas`, `kpi`, `penggajian`, `rekrutmen`, `karyawan`, `pengajuan_cuti` |
| `klien.py` | Client ke Keuangan (token, ulang saat 401, 502 saat gagal terhubung) dan cek health |
| `db.py` | Skema SQLite, seed, reset |
| `seed/hrm.json` | Data awal: divisi dan karyawan |
| `auth.py` | Token Bearer 15 menit untuk API |
| `auth_web.py`, `atur_password.py` | Login tampilan web dan penggantian password |
| `log_api.py` | Panel log API |
| `mock_keuangan.py`, `simulasi_crm_scm.py` | Pengganti sementara sistem lain |
| `tests/test_hrm.py` | Uji otomatis seluruh alur |

## Endpoint untuk kelompok lain

| Endpoint | Pemanggil | Keterangan |
|---|---|---|
| `POST /oauth/token` | crm, scm, keuangan, demo | Body `client_id`, `client_secret`. Respons `{"access_token", "token_type": "Bearer", "expires_in": 900}` |
| `GET /v1/health` | semua | Tanpa token |
| `GET /v1/karyawan?divisi=&status=` | CRM, SCM | Larik karyawan tanpa data gaji |
| `GET /v1/karyawan/{id}` | semua | Satu karyawan, 404 bila tidak ada |
| `POST /v1/tugas` | CRM, SCM | Body `ref`, `dari`, `divisi`, `tenggat`, `judul`. 201 berisi petugas (karyawan aktif, bukan Manager). 409 bila ref ganda (respons memuat `tugas_id`) |
| `GET /v1/tugas/{id}` | CRM, SCM | Status tugas, plus `hasil`, `catatan`, `waktu_selesai` |
| `PUT /v1/tugas/{id}/status` | Pembuat tugas | Body `{"status": "dikerjakan"}` atau `{"status": "selesai", "hasil": "berhasil/gagal/dibatalkan", "catatan": "..."}`. Status hanya maju, boleh langsung ke selesai. 200 berisi tugas, 404, 409 bila status sama atau mundur (respons memuat `status`). Tugas `dibatalkan` tidak dihitung di KPI |
| `PUT /v1/penggajian/{id}/status` | Keuangan | Body `{"status": "dibayar", "dibayar_pada": "YYYY-MM-DD"}`. Idempoten |
| `POST /v1/cuti` | SCM, CRM, Keuangan | Body `id_pegawai`, `jenis_cuti` (tahunan/sakit/penting/melahirkan/lainnya), `tanggal_mulai`, `tanggal_selesai`, `alasan`. 201 berstatus `diajukan`; petugas HR menyetujui atau menolak di halaman Absensi & Cuti. 409 bila bertabrakan dengan pengajuan lain |
| `GET /v1/cuti?id_pegawai=` | SCM, CRM, Keuangan | Riwayat cuti pegawai: pengajuan lewat API dan cuti yang dicatat langsung HR |
| `POST /v1/demo/reset` | demo | Hapus transaksi, muat ulang seed |

HRM memanggil Keuangan: `POST /oauth/token`, `POST /v1/penggajian`, `GET /v1/penggajian/{id}/pdf` (tombol Unduh voucher / bukti bayar di halaman Penggajian), `GET /v1/laporan/laba-rugi?periode=`, `GET /v1/health`.
Kiriman `POST /v1/penggajian` berisi total per divisi (`rincian_divisi`) dan slip gaji per karyawan (`rincian_pegawai`). Di `rincian_pegawai`, bonus KPI dijumlahkan ke `tunjangan` karena Keuangan memeriksa `total = gaji_pokok + tunjangan - potongan`; besarnya bonus juga dikirim di `bonus_kpi`.

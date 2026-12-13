"""Fungsi bantu tanggal dan periode (format GD: tanggal YYYY-MM-DD, periode YYYY-MM)."""
import re
from datetime import date, datetime, timedelta

from flask import current_app

_RE_TANGGAL = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_RE_PERIODE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def hari_ini():
    """Tanggal hari ini. Bisa ditimpa lewat config "tanggal_hari_ini" untuk simulasi dan pengujian."""
    tetap = current_app.config["HRM"].get("tanggal_hari_ini")
    return date.fromisoformat(tetap) if tetap else date.today()


def sekarang():
    return f"{hari_ini().isoformat()} {datetime.now().strftime('%H:%M:%S')}"


def jam_sekarang():
    """Jam server HH:MM untuk check-in/out. Bisa ditimpa lewat config "jam_sekarang" untuk pengujian."""
    return current_app.config["HRM"].get("jam_sekarang") or datetime.now().strftime("%H:%M")


def tanggal_valid(teks):
    """Mengembalikan objek date bila teks berformat YYYY-MM-DD dan tanggalnya ada, selain itu None."""
    if not isinstance(teks, str) or not _RE_TANGGAL.match(teks):
        return None
    try:
        return date.fromisoformat(teks)
    except ValueError:
        return None


def periode_valid(teks):
    return isinstance(teks, str) and bool(_RE_PERIODE.match(teks))


def batas_periode(periode):
    tahun, bulan = map(int, periode.split("-"))
    awal = date(tahun, bulan, 1)
    berikut = date(tahun + 1, 1, 1) if bulan == 12 else date(tahun, bulan + 1, 1)
    return awal, berikut - timedelta(days=1)


def hari_kerja(awal, akhir):
    """Daftar hari Senin–Jumat dari awal sampai akhir (inklusif), tanpa daftar libur."""
    hasil, d = [], awal
    while d <= akhir:
        if d.weekday() < 5:
            hasil.append(d)
        d += timedelta(days=1)
    return hasil

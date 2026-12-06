"""Logika bisnis HRM. Setiap fungsi melempar GagalLayanan bila permintaan ditolak."""


class GagalLayanan(Exception):
    """Penolakan yang pesannya ditampilkan ke pemanggil.

    kode  : kode status HTTP untuk API (400, 401, 404, 409, 502).
    tambahan: field tambahan pada respons error API, misalnya tugas_id pada 409 (T14).
    """

    def __init__(self, pesan, kode=400, **tambahan):
        super().__init__(pesan)
        self.pesan = pesan
        self.kode = kode
        self.tambahan = tambahan

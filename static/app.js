// Lampu koneksi (tiap 30 detik) dan panel log API (tiap 5 detik). Teks diisi lewat textContent.
(function () {
  function cekKoneksi() {
    fetch("/status-koneksi").then(function (r) { return r.json(); }).then(function (data) {
      document.querySelectorAll(".lampu").forEach(function (el) {
        var hidup = data[el.dataset.sistem] === true;
        el.classList.toggle("hidup", hidup);
        el.classList.toggle("mati", !hidup);
        var ket = el.querySelector("em");
        if (ket) ket.textContent = hidup ? "terhubung" : "terputus";
      });
    }).catch(function () {});
  }

  function sel(teks, kelas) {
    var td = document.createElement("td");
    if (kelas) td.className = kelas;
    td.textContent = teks === null || teks === undefined ? "" : teks;
    return td;
  }

  function selLencana(teks, kelas) {
    var td = document.createElement("td");
    var span = document.createElement("span");
    span.className = kelas;
    span.textContent = teks;
    td.appendChild(span);
    return td;
  }

  function muatLog() {
    fetch("/log-api").then(function (r) { return r.json(); }).then(function (baris) {
      var tbody = document.getElementById("log-isi");
      var jumlah = document.getElementById("log-jumlah");
      if (jumlah) jumlah.textContent = baris.length;
      tbody.textContent = "";
      if (!baris.length) {
        var tr = document.createElement("tr");
        var td = sel("Belum ada panggilan API antarsistem.", "redup");
        td.colSpan = 8;
        tr.appendChild(td);
        tbody.appendChild(tr);
        return;
      }
      baris.forEach(function (b) {
        var tr = document.createElement("tr");
        tr.appendChild(sel(b.waktu, "redup"));
        tr.appendChild(selLencana(b.arah === "masuk" ? "← masuk" : "→ keluar", "arah " + b.arah));
        tr.appendChild(sel(b.pihak, "tebal"));
        tr.appendChild(sel(b.metode, "kode"));
        tr.appendChild(sel(b.endpoint, "kode"));
        tr.appendChild(sel(b.ref, "kode"));
        tr.appendChild(selLencana(String(b.status_code), "kode-status s" + String(b.status_code).charAt(0)));
        tr.appendChild(sel(b.keterangan, "redup"));
        tbody.appendChild(tr);
      });
    }).catch(function () {});
  }

  cekKoneksi();
  muatLog();
  setInterval(cekKoneksi, 30000);
  setInterval(muatLog, 5000);
})();

// Pilihan Jabatan mengikuti Divisi yang dipilih di form yang sama.
(function () {
  document.querySelectorAll("select.ikut-divisi").forEach(function (jab) {
    var div = jab.form && jab.form.querySelector("select[name=divisi_id]");
    if (!div) return;  // divisi tetap (mis. dari lowongan): opsi sudah disaring di server
    function saring() {
      var pertama = null;
      Array.prototype.forEach.call(jab.options, function (o) {
        var cocok = o.dataset.divisi === div.value;
        o.hidden = !cocok;
        o.disabled = !cocok;
        if (cocok && !pertama) pertama = o;
      });
      var kini = jab.options[jab.selectedIndex];
      if ((!kini || kini.disabled) && pertama) pertama.selected = true;
    }
    div.addEventListener("change", saring);
    saring();
  });
})();

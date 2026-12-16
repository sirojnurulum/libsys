// Registrasi service worker dan indikator status offline untuk OPAC.
(function () {
  const banner = document.getElementById("offline-banner");

  // Tampilkan/sembunyikan banner offline sesuai status koneksi browser.
  function updateOnlineStatus() {
    if (!banner) {
      return;
    }
    banner.hidden = navigator.onLine;
  }

  window.addEventListener("online", updateOnlineStatus);
  window.addEventListener("offline", updateOnlineStatus);
  updateOnlineStatus();

  // Daftarkan service worker dari root agar scope mencakup seluruh aplikasi.
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", function () {
      navigator.serviceWorker.register("/sw.js").catch(function () {});
    });
  }
})();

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

// Tutup dropdown bahasa saat klik di luar atau menekan Escape.
function closeLanguageMenus(except) {
  document.querySelectorAll("details.lang-dropdown[open]").forEach(function (item) {
    if (item !== except) {
      item.removeAttribute("open");
    }
  });
}
document.addEventListener("click", function (event) {
  const dropdown = event.target.closest("details.lang-dropdown");
  closeLanguageMenus(dropdown);
});
document.addEventListener("keydown", function (event) {
  if (event.key === "Escape") {
    closeLanguageMenus(null);
  }
});

# Peta routing utama proyek: memetakan setiap URL ke fungsi view terkait.
# Import panel admin Django dan LogoutView bawaan untuk keluar anggota.
from django.contrib import admin
from django.contrib.auth.views import LogoutView
from django.urls import path

# Import view stock opname dari app catalog.
from catalog.stocktake_views import (
    staff_stocktake_complete,
    staff_stocktake_create,
    staff_stocktake_detail,
    staff_stocktake_list,
    staff_stocktake_scan,
)

# Import view katalog: OPAC publik, manajemen katalog staf, impor/ekspor, label/QR.
from catalog.views import (
    catalog_export,
    catalog_import,
    opac_detail,
    opac_search,
    staff_catalog_index,
    staff_item_label,
    staff_item_qr,
)

# Import view sirkulasi: kebijakan denda, checkout, checkin.
from circulation.views import (
    fine_policy_create,
    fine_policy_edit,
    fine_policy_list,
    staff_checkin,
    staff_checkout,
)

# Import view inti: login staf, health check, dan halaman beranda staf.
from core.views import (
    StaffLoginView,
    healthz,
    offline_page,
    pwa_manifest,
    service_worker,
    staff_home,
)

# Import view digital: daftar/baca/stream ebook dan manajemen staf.
from digital.views import (
    ebook_borrow,
    ebook_detail,
    ebook_list,
    ebook_read,
    ebook_return,
    ebook_stream,
    staff_ebook_create,
    staff_ebook_delete,
    staff_ebook_edit,
    staff_ebook_license,
    staff_ebook_list,
    staff_network_create,
    staff_network_delete,
    staff_network_list,
)

# Import API kiosk: ack perintah dan heartbeat perangkat.
from kiosk.api import command_ack, heartbeat

# Import view kiosk: booking anggota, manajemen workstation, sesi, dan pengaturan.
from kiosk.views import (
    member_booking_cancel,
    member_booking_create,
    staff_kiosk_cancel_booking,
    staff_kiosk_command,
    staff_kiosk_dashboard,
    staff_kiosk_end_session,
    staff_kiosk_extend_session,
    staff_kiosk_policy,
    staff_kiosk_reset_token,
    staff_kiosk_start_session,
    staff_kiosk_workstation_create,
)

# Import view log notifikasi.
from notifications.views import notification_log
from oai.views import oai_view

# Import view anggota: login member, akun, perpanjangan, reservasi, manajemen staf.
from patrons.views import (
    MemberLoginView,
    account_renew,
    account_reserve,
    member_account,
    patron_export,
    patron_import,
    staff_add_restriction,
    staff_patron_card,
    staff_patron_detail,
    staff_patron_qr,
    staff_register_patron,
    staff_revoke_restriction,
    staff_settle_fine,
)

# Import view laporan: dasbor, detail laporan, ekspor.
from reports.views import report_dashboard, report_detail, report_export

# Daftar seluruh route: (pola URL, view, nama unik untuk reverse()).
urlpatterns = [
    # Route admin Django.
    path("admin/", admin.site.urls),
    # Health check untuk load balancer/monitoring.
    path("healthz/", healthz, name="healthz"),
    path("manifest.webmanifest", pwa_manifest, name="pwa_manifest"),
    path("sw.js", service_worker, name="service_worker"),
    path("offline/", offline_page, name="offline_page"),
    path("oai/", oai_view, name="oai_pmh"),
    # Endpoint API perangkat kiosk: heartbeat dan ack perintah.
    path("api/kiosk/heartbeat/", heartbeat, name="kiosk_heartbeat"),
    path("api/kiosk/commands/<int:command_id>/ack/", command_ack, name="kiosk_command_ack"),
    # OPAC publik: pencarian dan detail katalog.
    path("katalog/", opac_search, name="opac_search"),
    path("katalog/<int:pk>/", opac_detail, name="opac_detail"),
    # Reservasi dari halaman OPAC publik.
    path("katalog/<int:bib_id>/reservasi/", account_reserve, name="opac_reserve"),
    # Halaman publik ebook: daftar, detail, baca, stream.
    path("ebook/", ebook_list, name="ebook_list"),
    path("ebook/<int:pk>/", ebook_detail, name="ebook_detail"),
    path("ebook/<int:pk>/baca/", ebook_read, name="ebook_read"),
    path("ebook/<int:pk>/stream/", ebook_stream, name="ebook_stream"),
    path("ebook/<int:pk>/pinjam/", ebook_borrow, name="ebook_borrow"),
    path("akun/ebook/<int:loan_id>/kembali/", ebook_return, name="ebook_return"),
    # Autentikasi anggota: login, logout, dan halaman akun.
    path("masuk/", MemberLoginView.as_view(), name="member_login"),
    path("keluar/", LogoutView.as_view(), name="member_logout"),
    path("akun/", member_account, name="member_account"),
    # Aksi anggota: perpanjangan pinjaman dan reservasi katalog.
    path("akun/pinjam/<int:loan_id>/perpanjang/", account_renew, name="account_renew"),
    path("akun/katalog/<int:bib_id>/reservasi/", account_reserve, name="account_reserve"),
    # Booking kiosk oleh anggota: buat dan batalkan.
    path("akun/booking/", member_booking_create, name="member_booking_create"),
    path("akun/booking/<int:pk>/batalin/", member_booking_cancel, name="member_booking_cancel"),
    # Area staf: login dan beranda.
    path("staf/login/", StaffLoginView.as_view(), name="staff_login"),
    path("staf/", staff_home, name="staff_home"),
    # Manajemen katalog staf: daftar, impor, ekspor, label eksemplar, QR eksemplar.
    path("staf/katalog/", staff_catalog_index, name="staff_catalog_index"),
    path("staf/katalog/impor/", catalog_import, name="catalog_import"),
    path("staf/katalog/ekspor/", catalog_export, name="catalog_export"),
    path("staf/katalog/eksemplar/<int:pk>/label/", staff_item_label, name="staff_item_label"),
    # Stock opname staf: daftar, buat, detail, scan, selesai.
    path("staf/stock-opname/", staff_stocktake_list, name="staff_stocktake_list"),
    path("staf/stock-opname/baru/", staff_stocktake_create, name="staff_stocktake_create"),
    path("staf/stock-opname/<int:pk>/", staff_stocktake_detail, name="staff_stocktake_detail"),
    path("staf/stock-opname/<int:pk>/scan/", staff_stocktake_scan, name="staff_stocktake_scan"),
    path("staf/stock-opname/<int:pk>/selesai/", staff_stocktake_complete, name="staff_stocktake_complete"),
    # QR code eksemplar dalam format SVG.
    path("staf/katalog/eksemplar/<int:pk>/qr.svg", staff_item_qr, name="staff_item_qr"),
    # Impor/ekspor data anggota.
    path("staf/anggota/impor/", patron_import, name="patron_import"),
    path("staf/anggota/ekspor/", patron_export, name="patron_export"),
    # Log notifikasi dan laporan staf.
    path("staf/notifikasi/", notification_log, name="notification_log"),
    path("staf/laporan/", report_dashboard, name="report_dashboard"),
    path("staf/laporan/<slug:slug>/", report_detail, name="report_detail"),
    path("staf/laporan/<slug:slug>/ekspor/", report_export, name="report_export"),
    # Manajemen anggota staf: daftar, detail, kartu, QR, restriksi, pelunasan denda.
    path("staf/anggota/daftar/", staff_register_patron, name="staff_register_patron"),
    path("staf/anggota/<str:member_no>/", staff_patron_detail, name="staff_patron_detail"),
    path("staf/anggota/<str:member_no>/kartu/", staff_patron_card, name="staff_patron_card"),
    path("staf/anggota/<str:member_no>/qr.svg", staff_patron_qr, name="staff_patron_qr"),
    path("staf/anggota/<str:member_no>/restriksi/tambah/", staff_add_restriction, name="staff_add_restriction"),
    path("staf/anggota/<str:member_no>/restriksi/<int:pk>/cabut/", staff_revoke_restriction, name="staff_revoke_restriction"),
    path("staf/anggota/<str:member_no>/denda/<int:pk>/lunasi/", staff_settle_fine, name="staff_settle_fine"),
    # Sirkulasi staf: checkout (pinjam) dan checkin (kembali).
    path("staf/sirkulasi/pinjam/", staff_checkout, name="staff_checkout"),
    path("staf/sirkulasi/kembali/", staff_checkin, name="staff_checkin"),
    # Pengaturan kebijakan denda: daftar, buat, ubah.
    path("staf/pengaturan-denda/", fine_policy_list, name="fine_policy_list"),
    path("staf/pengaturan-denda/baru/", fine_policy_create, name="fine_policy_create"),
    path("staf/pengaturan-denda/<int:pk>/ubah/", fine_policy_edit, name="fine_policy_edit"),
    # Manajemen ebook staf: daftar, buat, ubah, hapus.
    path("staf/ebook/", staff_ebook_list, name="staff_ebook_list"),
    path("staf/ebook/baru/", staff_ebook_create, name="staff_ebook_create"),
    path("staf/ebook/<int:pk>/ubah/", staff_ebook_edit, name="staff_ebook_edit"),
    path("staf/ebook/<int:pk>/lisensi/", staff_ebook_license, name="staff_ebook_license"),
    path("staf/ebook/<int:pk>/hapus/", staff_ebook_delete, name="staff_ebook_delete"),
    # Manajemen jaringan staf: daftar, buat, hapus.
    path("staf/jaringan/", staff_network_list, name="staff_network_list"),
    path("staf/jaringan/baru/", staff_network_create, name="staff_network_create"),
    # Dasbor kiosk staf dan pembuatan workstation.
    path("staf/kiosk/", staff_kiosk_dashboard, name="staff_kiosk_dashboard"),
    path("staf/kiosk/workstation/baru/", staff_kiosk_workstation_create, name="staff_kiosk_workstation_create"),
    # Reset token workstation kiosk.
    path("staf/kiosk/workstation/<int:pk>/token/", staff_kiosk_reset_token, name="staff_kiosk_reset_token"),
    # Pengaturan kebijakan kiosk.
    path("staf/kiosk/pengaturan/", staff_kiosk_policy, name="staff_kiosk_policy"),
    # Kirim perintah ke workstation kiosk.
    path("staf/kiosk/workstation/<int:pk>/perintah/", staff_kiosk_command, name="staff_kiosk_command"),
    # Aksi sesi kiosk: mulai, akhiri, perpanjang.
    path("staf/kiosk/workstation/<int:pk>/sesi/mulai/", staff_kiosk_start_session, name="staff_kiosk_start_session"),
    path("staf/kiosk/sesi/<int:pk>/akhiri/", staff_kiosk_end_session, name="staff_kiosk_end_session"),
    path("staf/kiosk/sesi/<int:pk>/perpanjang/", staff_kiosk_extend_session, name="staff_kiosk_extend_session"),
    # Batalkan booking kiosk oleh staf.
    path("staf/kiosk/booking/<int:pk>/batal/", staff_kiosk_cancel_booking, name="staff_kiosk_cancel_booking"),
    # Hapus jaringan.
    path("staf/jaringan/<int:pk>/hapus/", staff_network_delete, name="staff_network_delete"),
]


# Route tambahan dari modul workstream paralel (diintegrasikan tanpa mengubah file ini lagi).
from acquisitions.urls_extra import urlpatterns as acquisitions_extra_urlpatterns
from catalog.urls_extra import urlpatterns as catalog_extra_urlpatterns
from circulation.urls_extra import urlpatterns as circulation_extra_urlpatterns
from core.urls_extra import urlpatterns as core_extra_urlpatterns
from ill.urls_extra import urlpatterns as ill_extra_urlpatterns
from kiosk.urls_extra import urlpatterns as kiosk_extra_urlpatterns
from patrons.urls_extra import urlpatterns as patrons_extra_urlpatterns
from reserves.urls_extra import urlpatterns as reserves_extra_urlpatterns
from serials.urls_extra import urlpatterns as serials_extra_urlpatterns

urlpatterns += [
    *acquisitions_extra_urlpatterns,
    *serials_extra_urlpatterns,
    *reserves_extra_urlpatterns,
    *ill_extra_urlpatterns,
    *catalog_extra_urlpatterns,
    *circulation_extra_urlpatterns,
    *core_extra_urlpatterns,
    *kiosk_extra_urlpatterns,
    *patrons_extra_urlpatterns,
]

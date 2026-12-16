from django.contrib import admin
from django.contrib.auth.views import LogoutView
from django.urls import path

from catalog.views import (
    catalog_export,
    catalog_import,
    opac_detail,
    opac_search,
    staff_catalog_index,
    staff_item_label,
    staff_item_qr,
)
from circulation.views import (
    fine_policy_create,
    fine_policy_edit,
    fine_policy_list,
    staff_checkin,
    staff_checkout,
)
from core.views import StaffLoginView, healthz, staff_home
from notifications.views import notification_log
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
from reports.views import report_dashboard, report_detail, report_export

urlpatterns = [
    path("admin/", admin.site.urls),
    path("healthz/", healthz, name="healthz"),
    path("katalog/", opac_search, name="opac_search"),
    path("katalog/<int:pk>/", opac_detail, name="opac_detail"),
    path("katalog/<int:bib_id>/reservasi/", account_reserve, name="opac_reserve"),
    path("masuk/", MemberLoginView.as_view(), name="member_login"),
    path("keluar/", LogoutView.as_view(), name="member_logout"),
    path("akun/", member_account, name="member_account"),
    path("akun/pinjam/<int:loan_id>/perpanjang/", account_renew, name="account_renew"),
    path("akun/katalog/<int:bib_id>/reservasi/", account_reserve, name="account_reserve"),
    path("staf/login/", StaffLoginView.as_view(), name="staff_login"),
    path("staf/", staff_home, name="staff_home"),
    path("staf/katalog/", staff_catalog_index, name="staff_catalog_index"),
    path("staf/katalog/impor/", catalog_import, name="catalog_import"),
    path("staf/katalog/ekspor/", catalog_export, name="catalog_export"),
    path("staf/katalog/eksemplar/<int:pk>/label/", staff_item_label, name="staff_item_label"),
    path("staf/katalog/eksemplar/<int:pk>/qr.svg", staff_item_qr, name="staff_item_qr"),
    path("staf/anggota/impor/", patron_import, name="patron_import"),
    path("staf/anggota/ekspor/", patron_export, name="patron_export"),
    path("staf/notifikasi/", notification_log, name="notification_log"),
    path("staf/laporan/", report_dashboard, name="report_dashboard"),
    path("staf/laporan/<slug:slug>/", report_detail, name="report_detail"),
    path("staf/laporan/<slug:slug>/ekspor/", report_export, name="report_export"),
    path("staf/anggota/daftar/", staff_register_patron, name="staff_register_patron"),
    path("staf/anggota/<str:member_no>/", staff_patron_detail, name="staff_patron_detail"),
    path("staf/anggota/<str:member_no>/kartu/", staff_patron_card, name="staff_patron_card"),
    path("staf/anggota/<str:member_no>/qr.svg", staff_patron_qr, name="staff_patron_qr"),
    path("staf/anggota/<str:member_no>/restriksi/tambah/", staff_add_restriction, name="staff_add_restriction"),
    path("staf/anggota/<str:member_no>/restriksi/<int:pk>/cabut/", staff_revoke_restriction, name="staff_revoke_restriction"),
    path("staf/anggota/<str:member_no>/denda/<int:pk>/lunasi/", staff_settle_fine, name="staff_settle_fine"),
    path("staf/sirkulasi/pinjam/", staff_checkout, name="staff_checkout"),
    path("staf/sirkulasi/kembali/", staff_checkin, name="staff_checkin"),
    path("staf/pengaturan-denda/", fine_policy_list, name="fine_policy_list"),
    path("staf/pengaturan-denda/baru/", fine_policy_create, name="fine_policy_create"),
    path("staf/pengaturan-denda/<int:pk>/ubah/", fine_policy_edit, name="fine_policy_edit"),
]

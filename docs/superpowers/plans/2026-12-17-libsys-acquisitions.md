# Rencana Implementasi — Modul Akuisisi (Workstream W10)

## Ringkasan

Modul akuisisi tahap awal (Phase 3) mencakup pengelolaan **vendor pengadaan** dan **pesanan
pembelian (purchase order)** beserta barisnya, alur status pesanan, dan **penerimaan pesanan**
yang otomatis membuat bibliografi serta eksemplar koleksi di katalog.

## Cakupan

- Model `Vendor`, `PurchaseOrder`, `PurchaseOrderLine` + migrasi `0001_initial`.
- Service domain dengan transaksi atomik, penguncian baris, error domain `AcquisitionError(code)`,
  dan audit `core.audit.log_action`.
- Halaman staf: daftar/tambah/ubah vendor, daftar/buat/ubah/detail pesanan, tambah/hapus baris,
  aksi pesan, terima, dan batal.
- Permission model Django untuk `acquisitions`; peran `Pustakawan` mendapat seluruh permission
  akuisisi, `Admin` otomatis semua, `Petugas Sirkulasi` tidak mendapat akses (403).
- Navigasi `templates/staff/_nav_acquisitions.html` digating dengan `view_vendor` dan
  `view_purchaseorder`.
- Test otomatis `tests/test_acquisitions.py`.

## Model Data

### Vendor
`name`, `contact_person`, `email`, `phone`, `address`, `is_active`, `created_at`, `updated_at`.

### PurchaseOrder
`vendor` (FK `PROTECT` ke Vendor), `number` (unik), `status`
(`draft`/`ordered`/`received`/`cancelled`), `order_date` (default tanggal lokal), `expected_date`
(nullable), `notes`, `created_by`, `ordered_by`, `received_by` (nullable `SET_NULL`), timestamps.
Properti `total_cents` menjumlahkan `line_total_cents` semua baris.

### PurchaseOrderLine
`order` (FK `CASCADE`, `related_name="lines"`), `bib` (FK opsional ke
`catalog.BibliographicRecord`, `SET_NULL`), `title`, `isbn`, `quantity`, `unit_price_cents`,
`received_quantity`. Properti `line_total_cents = quantity * unit_price_cents`.

Batasan database (`CheckConstraint`):
- `quantity >= 1`
- `unit_price_cents >= 0`
- `received_quantity >= 0`
- `received_quantity <= quantity`

## Service Domain (`acquisitions/services.py`)

| Fungsi | Perilaku | Audit |
|--------|----------|-------|
| `create_purchase_order` | Buat PO draf, validasi vendor & nomor unik | `purchase_order.create` |
| `update_purchase_order` | Ubah PO hanya saat draf | `purchase_order.update` |
| `add_line` | Tambah baris hanya saat draf, validasi judul/jumlah/harga/bib | `purchase_order.line_add` |
| `update_line` | Ubah baris hanya saat draf (field `None` dipertahankan) | `purchase_order.line_update` |
| `remove_line` | Hapus baris hanya saat draf | `purchase_order.line_remove` |
| `mark_ordered` | Transisi `draft` → `ordered`, isi `ordered_by` | `purchase_order.order` |
| `receive_order` | Transisi `ordered` → `received`: isi `received_quantity`, cari/buat bibliografi, buat `Item` | `purchase_order.receive` |
| `cancel_order` | Transisi `draft`/`ordered` → `cancelled` | `purchase_order.cancel` |

Semua fungsi memakai `transaction.atomic()` dan mengunci baris pesanan dengan
`select_for_update()`. Kode error domain dipetakan ke pesan Bahasa Indonesia di `views.py`
(`ERROR_MESSAGES`).

### Aturan Penerimaan Pesanan

1. Hanya pesanan berstatus `ordered` yang dapat diterima; penerimaan ulang ditolak dengan
   `AcquisitionError("invalid_status")` sehingga idempoten terhadap pembuatan item (tidak ada
   item/bibliografi ganda).
2. Bibliografi ditentukan per baris:
   - bila `line.bib` sudah terisi, pakai bibliografi tersebut;
   - bila `isbn` tidak kosong, cari `BibliographicRecord` dengan ISBN yang sama; bila tidak ada,
     buat baru (`title`, `isbn`);
   - bila ISBN kosong, cari berdasarkan judul (`title__iexact`); bila tidak ada, buat baru.
3. Untuk setiap baris dibuat `Item` sejumlah `quantity` dengan `item_type=book`,
   `status=available`, dan barcode unik deterministik
   `PO-<nomor>-<id baris>-<urutan>` (dipotong aman ≤ 50 karakter dasar dan diberi sufiks `-n`
   bila barcode sudah terpakai).
4. Metadata audit `purchase_order.receive` mencatat `number`, `lines`, `items_created`,
   `bibs_created`, `received_at`.

## Rute & View (`acquisitions/urls_extra.py`, `acquisitions/views.py`)

| Path | Name | Permission | Metode |
|------|------|------------|--------|
| `/staf/akuisisi/vendor/` | `staff_vendor_list` | `acquisitions.view_vendor` | GET |
| `/staf/akuisisi/vendor/tambah/` | `staff_vendor_create` | `acquisitions.add_vendor` | GET/POST |
| `/staf/akuisisi/vendor/<pk>/ubah/` | `staff_vendor_edit` | `acquisitions.change_vendor` | GET/POST |
| `/staf/akuisisi/pesanan/` | `staff_po_list` | `acquisitions.view_purchaseorder` | GET |
| `/staf/akuisisi/pesanan/tambah/` | `staff_po_create` | `acquisitions.add_purchaseorder` | GET/POST |
| `/staf/akuisisi/pesanan/<pk>/` | `staff_po_detail` | `acquisitions.view_purchaseorder` | GET |
| `/staf/akuisisi/pesanan/<pk>/ubah/` | `staff_po_edit` | `acquisitions.change_purchaseorder` | GET/POST |
| `/staf/akuisisi/pesanan/<pk>/baris/tambah/` | `staff_po_line_add` | `acquisitions.change_purchaseorder` | POST |
| `/staf/akuisisi/pesanan/baris/<line_pk>/hapus/` | `staff_po_line_remove` | `acquisitions.change_purchaseorder` | POST |
| `/staf/akuisisi/pesanan/<pk>/pesan/` | `staff_po_order` | `acquisitions.change_purchaseorder` | POST |
| `/staf/akuisisi/pesanan/<pk>/terima/` | `staff_po_receive` | `acquisitions.change_purchaseorder` | POST |
| `/staf/akuisisi/pesanan/<pk>/batal/` | `staff_po_cancel` | `acquisitions.change_purchaseorder` | POST |

Detail:
- Semua aksi POST dilindungi CSRF token (`{% csrf_token %}`) dan `@require_POST` untuk aksi.
- Objek tidak ditemukan menghasilkan 404 (`get_object_or_404`); tanpa permission 403
  (`staff_permission_required`).
- Error domain ditampilkan sebagai pesan flash Bahasa Indonesia; error form divalidasi dalam
  Bahasa Indonesia.
- Form baris menerima harga dalam rupiah (`unit_price_rupiah`) lalu dikonversi ke sen
  (`× 100`) saat memanggil service.

## Template

- `templates/staff/_nav_acquisitions.html` — tautan `Vendor`
  (`data-testid="acquisition-nav-vendors"`) dan `Pesanan Pembelian`
  (`data-testid="acquisition-nav-orders"`), digating `perms.acquisitions.view_vendor` dan
  `perms.acquisitions.view_purchaseorder`.
- `templates/staff/acquisitions_vendor_list.html`, `acquisitions_vendor_form.html`.
- `templates/staff/acquisitions_po_list.html`, `acquisitions_po_form.html`,
  `acquisitions_po_detail.html`.

Data-testid utama:
`acquisition-vendor-name-input`, `acquisition-vendor-submit-button`,
`acquisition-vendor-add-link`, `acquisition-vendor-edit-link`,
`acquisition-po-vendor-select`, `acquisition-po-number-input`,
`acquisition-po-submit-button`, `acquisition-po-create-link`,
`acquisition-po-line-title-input`, `acquisition-po-line-add-button`,
`acquisition-po-line-remove-button`, `acquisition-po-order-button`,
`acquisition-po-receive-button`, `acquisition-po-cancel-button`.

## Permission & Peran

- `core/roles.py`: peran `Pustakawan` ditambah `models.Q(content_type__app_label="acquisitions")`
  sehingga mendapat seluruh permission akuisisi. `Admin` sudah mendapat semua permission lewat
  `Permission.objects.all()`.
- `Petugas Sirkulasi` tidak mendapat permission akuisisi; akses halaman ditolak 403.
- `acquisitions/admin.py` mendaftarkan `Vendor`, `PurchaseOrder`, dan inline
  `PurchaseOrderLine`.

## Rencana Pengujian (`tests/test_acquisitions.py`)

1. CRUD vendor via view + audit `vendor.create`/`vendor.update` + validasi nama kosong.
2. PO draf: create/update, tambah/update/hapus baris, perhitungan total, penolakan operasi
   non-draf (`invalid_status`), audit tiap aksi.
3. Validasi domain baris (`title_required`, `invalid_quantity`, `invalid_price`,
   `bib_not_found`, `vendor_not_found`).
4. Transisi status + audit (`purchase_order.order`, `purchase_order.cancel`) dan transisi
   terlarang.
5. Penerimaan pesanan: reuse bib berdasarkan ISBN, pembuatan bib baru, item book/available,
   barcode unik (termasuk kolisi dengan barcode lama), guard penerimaan ulang, metadata audit
   `purchase_order.receive`.
6. Check constraint database untuk `quantity`, `unit_price_cents`, dan `received_quantity`.
7. View: 403 tanpa permission, 404 pk tak ada, 405 metode salah, alur buat/edit/baris/pesan/
   terima/batal, pesan error Bahasa Indonesia.
8. CSRF: POST tanpa token ditolak 403, dengan token dari halaman detail berhasil.
9. Peran: `Pustakawan` mendapat semua permission akuisisi, `Petugas Sirkulasi` ditolak 403.
10. Partial navigasi `_nav_acquisitions.html` digating permission.

## Verifikasi

```bash
POSTGRES_DB=libsys_acq .venv/bin/pytest tests/test_acquisitions.py
.venv/bin/ruff check acquisitions tests/test_acquisitions.py core/roles.py
```

## Catatan Integrasi

Saat implementasi, `libsys/settings.py` belum memuat `"acquisitions"` di `INSTALLED_APPS` dan
`templates/staff/base.html` belum meng-`include` `staff/_nav_acquisitions.html`. Kedua file
tersebut di luar kepemilikan workstream ini sehingga perlu ditambahkan oleh integrator/main
agent agar seluruh halaman akuisisi & navigasi aktif di suite penuh.

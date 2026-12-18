# Import models untuk definisi model Django.
from django.db import models
from django.utils.translation import gettext_lazy as _


# Log notifikasi email: menyimpan status kirim, dedupe key, dan jumlah percobaan.
class NotificationLog(models.Model):
    # Jenis notifikasi yang dikirim.
    class Kind(models.TextChoices):
        # Pengingat H-1 jatuh tempo.
        DUE_SOON = "due_soon", _("Pengingat jatuh tempo")
        # Pemberitahuan keterlambatan.
        OVERDUE = "overdue", _("Terlambat")
        # Pemberitahuan reservasi siap diambil.
        HOLD_READY = "hold_ready", _("Reservasi siap diambil")

    # Status pengiriman notifikasi.
    class Status(models.TextChoices):
        # Menunggu/akan dikirim.
        PENDING = "pending", _("Menunggu")
        # Berhasil terkirim.
        SENT = "sent", _("Terkirim")
        # Gagal terkirim (akan dicoba lagi sampai MAX_ATTEMPTS).
        FAILED = "failed", _("Gagal")

    # Kanal pengiriman notifikasi; default email agar log lama tetap kompatibel.
    class Channel(models.TextChoices):
        # Notifikasi via email.
        EMAIL = "email", _("Email")
        # Notifikasi via gateway WhatsApp.
        WHATSAPP = "whatsapp", _("WhatsApp")

    # Jenis notifikasi.
    kind = models.CharField(max_length=20, choices=Kind.choices)
    # Kanal pengiriman (email atau WhatsApp).
    channel = models.CharField(
        max_length=20, choices=Channel.choices, default=Channel.EMAIL
    )
    # Alamat email atau nomor WhatsApp penerima (ternormalisasi).
    recipient = models.EmailField()
    # Kunci deduplikasi unik agar notifikasi yang sama tidak dikirim berulang.
    dedupe_key = models.CharField(max_length=150, unique=True)
    # Subjek email (sudah dibersihkan dari newline).
    subject = models.CharField(max_length=255)
    # Isi email.
    body = models.TextField()
    # Status pengiriman.
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    # Pesan error terakhir bila gagal (dipotong 500 karakter).
    error = models.TextField(blank=True)
    # Jumlah percobaan pengiriman yang sudah dilakukan.
    attempts = models.PositiveSmallIntegerField(default=0)
    # Waktu sukses terkirim (null bila belum).
    sent_at = models.DateTimeField(null=True, blank=True)
    # Waktu pembuatan baris (otomatis).
    created_at = models.DateTimeField(auto_now_add=True)
    # Waktu pembaruan terakhir (otomatis).
    updated_at = models.DateTimeField(auto_now=True)

    # Representasi teks log notifikasi.
    def __str__(self):
        return f"{self.kind} {self.recipient} {self.status}"


# Template email per jenis notifikasi; dapat diubah lewat admin tanpa deploy ulang.
class NotificationTemplate(models.Model):
    # Jenis notifikasi (unik, sama dengan pilihan NotificationLog.Kind).
    kind = models.CharField(max_length=20, choices=NotificationLog.Kind.choices, unique=True)
    # Template subjek email; placeholder memakai format {nama_kunci}.
    subject_template = models.CharField(max_length=255)
    # Template isi email; placeholder memakai format {nama_kunci}.
    body_template = models.TextField()
    # Apakah template aktif dipakai (false -> pakai teks bawaan Indonesia).
    is_active = models.BooleanField(default=True)
    # Waktu pembuatan template (otomatis).
    created_at = models.DateTimeField(auto_now_add=True)
    # Waktu pembaruan terakhir (otomatis).
    updated_at = models.DateTimeField(auto_now=True)

    # Representasi teks template notifikasi.
    def __str__(self):
        return f"{self.kind} {'aktif' if self.is_active else 'nonaktif'}"

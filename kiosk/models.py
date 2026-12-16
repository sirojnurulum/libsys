# Import timedelta untuk perhitungan batas waktu online workstation.
from datetime import timedelta

# Import settings untuk mengacu model User kustom (issued_by/created_by).
from django.conf import settings

# Import models untuk definisi semua model Django.
from django.db import models

# Import timezone untuk perbandingan waktu yang timezone-aware.
from django.utils import timezone


# Kebijakan global kiosk: durasi default, timeout idle, kuota harian, izin tamu, mode browsing.
class KioskPolicy(models.Model):
    # Pilihan mode browsing untuk workstation kiosk.
    class BrowsingMode(models.TextChoices):
        # Browsing penuh tanpa pembatasan.
        GENERAL = "general", "Browsing umum"
        # Akses terbatas (saat ini hanya informasi kebijakan).
        RESTRICTED = "restricted", "Akses terbatas"

    # Nama kebijakan; unik, default "default" agar get_or_create(name="default") menemukannya.
    name = models.CharField(max_length=50, unique=True, default="default")
    # Durasi sesi default (menit) bila petugas tidak mengisi durasi.
    default_session_minutes = models.PositiveSmallIntegerField(default=60)
    # Batas idle (menit) sebelum agen mengunci layar.
    idle_timeout_minutes = models.PositiveSmallIntegerField(default=15)
    # Kuota pemakaian harian per anggota (menit); 0 berarti tanpa batas.
    max_daily_minutes_per_patron = models.PositiveIntegerField(default=180)
    # Apakah sesi tamu (tanpa login anggota) diizinkan.
    allow_guest = models.BooleanField(default=True)
    # Mode browsing kiosk dengan pilihan BrowsingMode.
    browsing_mode = models.CharField(
        max_length=20, choices=BrowsingMode.choices, default=BrowsingMode.GENERAL
    )
    # Waktu pembuatan baris (otomatis).
    created_at = models.DateTimeField(auto_now_add=True)
    # Waktu pembaruan terakhir (otomatis).
    updated_at = models.DateTimeField(auto_now=True)

    # Representasi teks kebijakan = namanya.
    def __str__(self):
        return self.name


# Workstation/PC publik yang menjalankan agen kiosk.
class Workstation(models.Model):
    # Status lifecycle workstation yang dilaporkan agen atau diubah service.
    class Status(models.TextChoices):
        # Agen aktif melapor heartbeat, tanpa sesi.
        ONLINE = "online", "Online"
        # Tidak ada heartbeat/berstatus offline.
        OFFLINE = "offline", "Offline"
        # Sedang menjalankan sesi kiosk aktif.
        IN_SESSION = "in_session", "Sedang digunakan"
        # Layar terkunci.
        LOCKED = "locked", "Terkunci"
        # Workstation dalam kondisi error.
        ERROR = "error", "Error"

    # Nama workstation yang ditampilkan ke petugas.
    name = models.CharField(max_length=100)
    # Kode unik workstation (mis. PC-01) yang dicocokkan dengan kode agen.
    code = models.CharField(max_length=50, unique=True)
    # Lokasi/workstation area (bebas).
    location = models.CharField(max_length=100, blank=True)
    # SHA-256 hash token agen (token asli hanya ditampilkan sekali saat create/reset).
    agent_token_hash = models.CharField(max_length=64, blank=True)
    # Apakah workstation diizinkan dipakai.
    is_active = models.BooleanField(default=True)
    # Status terakhir workstation.
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.OFFLINE)
    # Waktu heartbeat terakhir diterima dari agen.
    last_seen_at = models.DateTimeField(null=True, blank=True)
    # Versi agen yang dilaporkan saat heartbeat.
    agent_version = models.CharField(max_length=32, blank=True)
    # Waktu pembuatan baris (otomatis).
    created_at = models.DateTimeField(auto_now_add=True)
    # Waktu pembaruan terakhir (otomatis).
    updated_at = models.DateTimeField(auto_now=True)

    # Urutan default query: lokasi, nama, lalu id.
    class Meta:
        ordering = ["location", "name", "id"]

    # Properti: workstation dianggap online bila heartbeat terakhir <= 120 detik lalu.
    @property
    def is_online(self) -> bool:
        # Belum pernah heartbeat -> offline.
        if self.last_seen_at is None:
            return False
        # Bandingkan selisih waktu sekarang dengan last_seen_at terhadap ambang 120 detik.
        return timezone.now() - self.last_seen_at <= timedelta(seconds=120)

    # Representasi teks workstation: "kode — nama".
    def __str__(self):
        return f"{self.code} — {self.name}"


# Sesi penggunaan workstation oleh anggota (patron) atau tamu.
class KioskSession(models.Model):
    # Status lifecycle sesi kiosk.
    class Status(models.TextChoices):
        # Sesi sedang berjalan.
        ACTIVE = "active", "Aktif"
        # Sesi diakhiri manual.
        ENDED = "ended", "Selesai"
        # Sesi kedaluwarsa karena melewati ends_at.
        EXPIRED = "expired", "Kedaluwarsa"
        # Sesi dibatalkan.
        CANCELLED = "cancelled", "Dibatalkan"

    # Workstation tempat sesi berjalan; PROTECT mencegah penghapusan workstation yang punya sesi.
    workstation = models.ForeignKey(
        Workstation, related_name="sessions", on_delete=models.PROTECT
    )
    # Anggota yang memakai sesi; null untuk sesi tamu, SET_NULL bila patron dihapus.
    patron = models.ForeignKey(
        "patrons.Patron", null=True, blank=True, related_name="kiosk_sessions", on_delete=models.SET_NULL
    )
    # Nama tamu (dipakai bila bukan sesi anggota).
    guest_name = models.CharField(max_length=100, blank=True)
    # Waktu mulai sesi.
    started_at = models.DateTimeField()
    # Waktu sesi berakhir (mulai + durasi).
    ends_at = models.DateTimeField()
    # Waktu sesi benar-benar berakhir/diakhiri (null selama aktif).
    ended_at = models.DateTimeField(null=True, blank=True)
    # Status sesi saat ini.
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)
    # Total menit perpanjangan yang pernah diberikan.
    extended_minutes = models.PositiveSmallIntegerField(default=0)
    # Waktu pembuatan baris (otomatis).
    created_at = models.DateTimeField(auto_now_add=True)
    # Waktu pembaruan terakhir (otomatis).
    updated_at = models.DateTimeField(auto_now=True)

    # Urutan default: sesi terbaru lebih dulu.
    class Meta:
        ordering = ["-started_at", "-id"]
        # Constraint DB: hanya boleh satu sesi ACTIVE per workstation.
        constraints = [
            models.UniqueConstraint(
                fields=["workstation"],
                condition=models.Q(status="active"),
                name="one_active_session_per_workstation",
            )
        ]

    # Properti: sesi aktif iff status ACTIVE dan ended_at masih null.
    @property
    def is_active(self) -> bool:
        return self.status == self.Status.ACTIVE and self.ended_at is None

    # Label tampilan: nama lengkap anggota, atau nama tamu, atau "Tamu".
    @property
    def label(self) -> str:
        # Jika ada patron, pakai full_name patron.
        if self.patron_id is not None:
            return self.patron.full_name
        # Selain itu pakai guest_name atau fallback "Tamu".
        return self.guest_name or "Tamu"

    # Representasi teks sesi: kode workstation / label.
    def __str__(self):
        return f"{self.workstation.code} / {self.label}"


# Antrean perintah dari server ke agen kiosk (lock/unlock/restart/logoff/shutdown).
class AgentCommand(models.Model):
    # Daftar perintah yang didukung.
    class Command(models.TextChoices):
        # Kunci layar.
        LOCK = "lock", "Kunci layar"
        # Buka kunci.
        UNLOCK = "unlock", "Buka kunci"
        # Restart workstation.
        RESTART = "restart", "Restart"
        # Logoff user.
        LOGOFF = "logoff", "Logoff"
        # Matikan workstation.
        SHUTDOWN = "shutdown", "Shutdown"

    # Status pengiriman/eksekusi perintah.
    class Status(models.TextChoices):
        # Menunggu diambil agen lewat heartbeat.
        PENDING = "pending", "Menunggu"
        # Sudah diambil agen (delivered_at terisi).
        DELIVERED = "delivered", "Terkirim"
        # Sudah dieksekusi agen dan di-ack sukses.
        COMPLETED = "completed", "Selesai"
        # Gagal/kedaluwarsa dieksekusi.
        FAILED = "failed", "Gagal"

    # Workstation tujuan; CASCADE menghapus perintah bila workstation dihapus.
    workstation = models.ForeignKey(
        Workstation, related_name="commands", on_delete=models.CASCADE
    )
    # Jenis perintah.
    command = models.CharField(max_length=20, choices=Command.choices)
    # Data tambahan JSON untuk perintah (default dict kosong).
    payload = models.JSONField(default=dict, blank=True)
    # Status perintah saat ini.
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    # Hasil/teks balasan dari agen saat ack.
    result = models.TextField(blank=True)
    # Petugas yang mengirim perintah (null untuk aksi sistem).
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="issued_kiosk_commands",
    )
    # Waktu perintah dibuat.
    created_at = models.DateTimeField(auto_now_add=True)
    # Waktu perintah diambil agen.
    delivered_at = models.DateTimeField(null=True, blank=True)
    # Waktu agen melaporkan hasil.
    completed_at = models.DateTimeField(null=True, blank=True)

    # Urutan default: perintah tertua lebih dulu (urutan klaim agen).
    class Meta:
        ordering = ["created_at", "id"]

    # Representasi teks perintah.
    def __str__(self):
        return f"{self.workstation.code}: {self.command} ({self.status})"


# Reservasi workstation oleh anggota untuk slot waktu tertentu.
class WorkstationBooking(models.Model):
    # Status lifecycle booking.
    class Status(models.TextChoices):
        # Booking aktif menunggu waktu mulai.
        BOOKED = "booked", "Dipesan"
        # Booking dipakai menjadi sesi kiosk.
        FULFILLED = "fulfilled", "Terpenuhi"
        # Booking dibatalkan.
        CANCELLED = "cancelled", "Dibatalkan"
        # Booking terlewat melewati end_at.
        EXPIRED = "expired", "Kedaluwarsa"

    # Workstation yang dibooking; PROTECT menjaga integritas riwayat.
    workstation = models.ForeignKey(
        Workstation, related_name="bookings", on_delete=models.PROTECT
    )
    # Anggota yang membuat booking; PROTECT agar riwayat booking tetap valid.
    patron = models.ForeignKey(
        "patrons.Patron", related_name="workstation_bookings", on_delete=models.PROTECT
    )
    # Awal slot booking.
    start_at = models.DateTimeField()
    # Akhir slot booking.
    end_at = models.DateTimeField()
    # Status booking saat ini.
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.BOOKED)
    # Sesi kiosk yang memenuhi booking ini (OneToOne, null bila belum terpenuhi).
    fulfilled_session = models.OneToOneField(
        KioskSession,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="booking",
    )
    # Petugas/anggota yang membuat booking.
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="created_bookings",
    )
    # Waktu pembatalan booking (null bila tidak dibatalkan).
    cancelled_at = models.DateTimeField(null=True, blank=True)
    # Waktu pembuatan baris (otomatis).
    created_at = models.DateTimeField(auto_now_add=True)
    # Waktu pembaruan terakhir (otomatis).
    updated_at = models.DateTimeField(auto_now=True)

    # Urutan default: booking paling awal lebih dulu.
    class Meta:
        ordering = ["start_at", "id"]
        # Index untuk query booking per workstation berdasarkan waktu mulai.
        indexes = [
            models.Index(fields=["workstation", "start_at"], name="kiosk_booking_ws_start_idx")
        ]
        constraints = [
            # Slot booking harus berakhir setelah waktu mulai.
            models.CheckConstraint(
                condition=models.Q(end_at__gt=models.F("start_at")),
                name="kiosk_booking_end_after_start",
            )
        ]

    # Representasi teks booking.
    def __str__(self):
        local_start = timezone.localtime(self.start_at)
        return f"{self.workstation.code} {local_start:%Y-%m-%d %H:%M} ({self.status})"


# Antrean booking workstation: anggota menunggu slot yang sudah penuh dipesan.
class BookingWaitlist(models.Model):
    # Status lifecycle antrean booking.
    class Status(models.TextChoices):
        # Menunggu slot dilepas oleh pemesan saat ini.
        WAITING = "waiting", "Menunggu"
        # Slot dilepas dan sedang ditawarkan ke anggota ini (batas waktu offered_until).
        OFFERED = "offered", "Ditawarkan"
        # Antrean dibatalkan anggota/petugas.
        CANCELLED = "cancelled", "Dibatalkan"
        # Penawaran kedaluwarsa karena lewat offered_until.
        EXPIRED = "expired", "Kedaluwarsa"
        # Slot berhasil dipenuhi menjadi booking/sesi.
        FULFILLED = "fulfilled", "Terpenuhi"

    # Workstation yang diantre; PROTECT menjaga integritas riwayat.
    workstation = models.ForeignKey(
        Workstation, related_name="waitlist_entries", on_delete=models.PROTECT
    )
    # Anggota yang mengantre; PROTECT agar riwayat antrean tetap valid.
    patron = models.ForeignKey(
        "patrons.Patron", related_name="booking_waitlist", on_delete=models.PROTECT
    )
    # Awal slot yang diinginkan.
    start_at = models.DateTimeField()
    # Akhir slot yang diinginkan.
    end_at = models.DateTimeField()
    # Status antrean saat ini.
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.WAITING)
    # Batas waktu penawaran slot (hanya terisi saat status OFFERED).
    offered_until = models.DateTimeField(null=True, blank=True)
    # Petugas/anggota yang membuat entri antrean.
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="created_waitlist_entries",
    )
    # Waktu pembuatan baris (otomatis).
    created_at = models.DateTimeField(auto_now_add=True)
    # Waktu pembaruan terakhir (otomatis).
    updated_at = models.DateTimeField(auto_now=True)

    # Urutan default: antrean paling awal lebih dulu (urutan penawaran).
    class Meta:
        ordering = ["created_at", "id"]
        constraints = [
            # Slot antrean harus berakhir setelah waktu mulai.
            models.CheckConstraint(
                condition=models.Q(end_at__gt=models.F("start_at")),
                name="kiosk_waitlist_end_after_start",
            )
        ]

    # Representasi teks antrean.
    def __str__(self):
        local_start = timezone.localtime(self.start_at)
        return f"{self.workstation.code} {local_start:%Y-%m-%d %H:%M} ({self.status})"

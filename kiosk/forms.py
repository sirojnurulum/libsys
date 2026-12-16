# Import forms untuk validasi input dari form/HTML.
from django import forms

# Import timezone untuk cek waktu booking tidak di masa lalu.
from django.utils import timezone

# Import model yang divalidasi form.
from .models import KioskPolicy, Workstation


# Form tambah/edit data workstation (hanya field ini; token diatur terpisah).
class WorkstationForm(forms.ModelForm):
    class Meta:
        # Model yang diikat ke form.
        model = Workstation
        # Field yang boleh diisi lewat form.
        fields = ["name", "code", "location"]
        # Atribut tambahan widget HTML (data-testid untuk testing UI).
        widgets = {
            "name": forms.TextInput(attrs={"data-testid": "kiosk-workstation-name-input"}),
            "code": forms.TextInput(attrs={"data-testid": "kiosk-workstation-code-input"}),
            "location": forms.TextInput(attrs={"data-testid": "kiosk-workstation-location-input"}),
        }
        # Pesan error khusus bila kode workstation sudah unik terpakai.
        error_messages = {"code": {"unique": "Kode workstation sudah dipakai."}}


# Form pengaturan kebijakan kiosk (mengikat model KioskPolicy).
class KioskPolicyForm(forms.ModelForm):
    class Meta:
        # Model yang diikat ke form.
        model = KioskPolicy
        # Field kebijakan yang dapat diubah.
        fields = [
            "default_session_minutes",
            "idle_timeout_minutes",
            "max_daily_minutes_per_patron",
            "allow_guest",
            "browsing_mode",
        ]
        # Widget HTML dengan data-testid dan batas min untuk input angka.
        widgets = {
            "default_session_minutes": forms.NumberInput(
                attrs={"data-testid": "kiosk-default-minutes-input", "min": 1}
            ),
            "idle_timeout_minutes": forms.NumberInput(
                attrs={"data-testid": "kiosk-idle-timeout-input", "min": 1}
            ),
            "max_daily_minutes_per_patron": forms.NumberInput(
                attrs={"data-testid": "kiosk-daily-quota-input", "min": 0}
            ),
            "allow_guest": forms.CheckboxInput(attrs={"data-testid": "kiosk-allow-guest-checkbox"}),
            "browsing_mode": forms.Select(attrs={"data-testid": "kiosk-browsing-mode-select"}),
        }

    # Validasi tambahan: durasi sesi default minimal 1 menit.
    def clean_default_session_minutes(self):
        # Ambil nilai yang sudah dibersihkan field.
        value = self.cleaned_data.get("default_session_minutes")
        # Tolak bila terisi tapi kurang dari 1.
        if value is not None and value < 1:
            raise forms.ValidationError("Durasi sesi default minimal 1 menit.")
        return value

    # Validasi tambahan: batas idle minimal 1 menit.
    def clean_idle_timeout_minutes(self):
        # Ambil nilai yang sudah dibersihkan field.
        value = self.cleaned_data.get("idle_timeout_minutes")
        # Tolak bila terisi tapi kurang dari 1.
        if value is not None and value < 1:
            raise forms.ValidationError("Batas idle minimal 1 menit.")
        return value

    # Inisialisasi form: menambah teks bantuan untuk pilihan mode browsing.
    def __init__(self, *args, **kwargs):
        # Panggil inisialisasi bawaan ModelForm.
        super().__init__(*args, **kwargs)
        # Set help_text yang menjelaskan restricted belum diterapkan agen.
        self.fields["browsing_mode"].help_text = (
            "Mode akses terbatas belum diterapkan pada agen kiosk; saat ini hanya informasi kebijakan."
        )


# Form star sesi kiosk oleh petugas (opsional member_no / guest_name / durasi).
class SessionStartForm(forms.Form):
    # Nomor anggota; opsional (kosong -> sesi tamu).
    member_no = forms.CharField(
        required=False, widget=forms.TextInput(attrs={"data-testid": "kiosk-member-input"})
    )
    # Nama tamu; opsional, maksimal 100 karakter.
    guest_name = forms.CharField(
        required=False,
        max_length=100,
        error_messages={"max_length": "Nama tamu maksimal 100 karakter."},
        widget=forms.TextInput(attrs={"data-testid": "kiosk-guest-input", "maxlength": 100}),
    )
    # Durasi sesi (menit) opsional; dibatasi 1..240 dengan pesan error seragam.
    duration_minutes = forms.IntegerField(
        required=False,
        min_value=1,
        max_value=240,
        error_messages={
            "min_value": "Durasi sesi tidak valid.",
            "max_value": "Durasi sesi tidak valid.",
            "invalid": "Durasi sesi tidak valid.",
        },
        widget=forms.NumberInput(attrs={"data-testid": "kiosk-duration-input", "min": 1, "max": 240}),
    )


# Form booking workstation oleh anggota.
class BookingForm(forms.Form):
    # Pilihan workstation; queryset diisi di __init__ (awalnya kosong).
    workstation = forms.ModelChoiceField(
        queryset=Workstation.objects.none(),
        label="Workstation",
        widget=forms.Select(attrs={"data-testid": "booking-workstation-select"}),
    )
    # Waktu mulai booking (format input datetime-local).
    start_at = forms.DateTimeField(
        label="Waktu mulai",
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S"],
        widget=forms.DateTimeInput(
            attrs={"type": "datetime-local", "data-testid": "booking-start-input"}
        ),
    )
    # Durasi booking dalam menit (15..240, default 60).
    duration_minutes = forms.IntegerField(
        label="Durasi (menit)",
        min_value=15,
        max_value=240,
        initial=60,
        widget=forms.NumberInput(
            attrs={"data-testid": "booking-duration-input", "min": 15, "max": 240}
        ),
    )

    # Inisialisasi: batasi pilihan workstation hanya yang aktif, urut lokasi/nama/id.
    def __init__(self, *args, **kwargs):
        # Panggil inisialisasi form bawaan.
        super().__init__(*args, **kwargs)
        # Set queryset workstation aktif terurut.
        self.fields["workstation"].queryset = Workstation.objects.filter(
            is_active=True
        ).order_by("location", "name", "id")

    # Validasi tambahan: waktu mulai tidak boleh di masa lalu.
    def clean_start_at(self):
        # Ambil nilai start_at hasil cleaning.
        value = self.cleaned_data.get("start_at")
        # Tolak bila nilainya sebelum waktu sekarang.
        if value is not None and value < timezone.now():
            raise forms.ValidationError("Waktu booking tidak boleh di masa lalu.")
        return value


# Form antrean booking workstation oleh anggota (slot yang sudah penuh dipesan).
class WaitlistForm(forms.Form):
    # Pilihan workstation; queryset diisi di __init__ (awalnya kosong).
    workstation = forms.ModelChoiceField(
        queryset=Workstation.objects.none(),
        label="Workstation",
        widget=forms.Select(attrs={"data-testid": "waitlist-workstation-select"}),
    )
    # Waktu mulai slot antrean (format input datetime-local).
    start_at = forms.DateTimeField(
        label="Waktu mulai",
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S"],
        widget=forms.DateTimeInput(
            attrs={"type": "datetime-local", "data-testid": "waitlist-start-input"}
        ),
    )
    # Durasi slot antrean dalam menit (15..240, default 60).
    duration_minutes = forms.IntegerField(
        label="Durasi (menit)",
        min_value=15,
        max_value=240,
        initial=60,
        widget=forms.NumberInput(
            attrs={"data-testid": "waitlist-duration-input", "min": 15, "max": 240}
        ),
    )

    # Inisialisasi: batasi pilihan workstation hanya yang aktif, urut lokasi/nama/id.
    def __init__(self, *args, **kwargs):
        # Panggil inisialisasi form bawaan.
        super().__init__(*args, **kwargs)
        # Set queryset workstation aktif terurut.
        self.fields["workstation"].queryset = Workstation.objects.filter(
            is_active=True
        ).order_by("location", "name", "id")

    # Validasi tambahan: waktu mulai antrean tidak boleh di masa lalu.
    def clean_start_at(self):
        # Ambil nilai start_at hasil cleaning.
        value = self.cleaned_data.get("start_at")
        # Tolak bila nilainya sebelum waktu sekarang.
        if value is not None and value < timezone.now():
            raise forms.ValidationError("Waktu antrean tidak boleh di masa lalu.")
        return value

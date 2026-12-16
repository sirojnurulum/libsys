from django import forms

from .models import KioskPolicy, Workstation


class WorkstationForm(forms.ModelForm):
    class Meta:
        model = Workstation
        fields = ["name", "code", "location"]
        widgets = {
            "name": forms.TextInput(attrs={"data-testid": "kiosk-workstation-name-input"}),
            "code": forms.TextInput(attrs={"data-testid": "kiosk-workstation-code-input"}),
            "location": forms.TextInput(attrs={"data-testid": "kiosk-workstation-location-input"}),
        }
        error_messages = {"code": {"unique": "Kode workstation sudah dipakai."}}


class KioskPolicyForm(forms.ModelForm):
    class Meta:
        model = KioskPolicy
        fields = [
            "default_session_minutes",
            "idle_timeout_minutes",
            "max_daily_minutes_per_patron",
            "allow_guest",
            "browsing_mode",
        ]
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

    def clean_default_session_minutes(self):
        value = self.cleaned_data.get("default_session_minutes")
        if value is not None and value < 1:
            raise forms.ValidationError("Durasi sesi default minimal 1 menit.")
        return value

    def clean_idle_timeout_minutes(self):
        value = self.cleaned_data.get("idle_timeout_minutes")
        if value is not None and value < 1:
            raise forms.ValidationError("Batas idle minimal 1 menit.")
        return value

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["browsing_mode"].help_text = (
            "Mode akses terbatas belum diterapkan pada agen kiosk; saat ini hanya informasi kebijakan."
        )


class SessionStartForm(forms.Form):
    member_no = forms.CharField(
        required=False, widget=forms.TextInput(attrs={"data-testid": "kiosk-member-input"})
    )
    guest_name = forms.CharField(
        required=False,
        max_length=100,
        error_messages={"max_length": "Nama tamu maksimal 100 karakter."},
        widget=forms.TextInput(attrs={"data-testid": "kiosk-guest-input", "maxlength": 100}),
    )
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

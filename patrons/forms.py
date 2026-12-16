from django import forms
from django.contrib.auth import authenticate
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.models import User
from django.db.models import Q

from .models import Patron
from .services import PatronError, register_patron


class PatronRegistrationForm(forms.Form):
    member_no = forms.CharField(label="Nomor anggota", max_length=32)
    full_name = forms.CharField(label="Nama lengkap", max_length=255)
    email = forms.EmailField(label="Email")
    phone = forms.CharField(label="Telepon", max_length=32, required=False)
    category = forms.ChoiceField(label="Kategori", choices=Patron.Category.choices)
    membership_expires_at = forms.DateField(
        label="Masa berlaku", widget=forms.DateInput(attrs={"type": "date"})
    )
    initial_password = forms.CharField(
        label="Password awal", widget=forms.PasswordInput, min_length=8
    )
    history_retention_opt_in = forms.BooleanField(
        label="Simpan riwayat pinjam pribadi", required=False
    )

    def __init__(self, *args, actor=None, **kwargs):
        self.actor = actor
        super().__init__(*args, **kwargs)
        testids = {
            "member_no": "patron-member-no-input",
            "full_name": "patron-full-name-input",
            "email": "patron-email-input",
            "phone": "patron-phone-input",
            "category": "patron-category-select",
            "membership_expires_at": "patron-expiry-input",
            "initial_password": "patron-password-input",
            "history_retention_opt_in": "patron-optin-checkbox",
        }
        for name, testid in testids.items():
            self.fields[name].widget.attrs["data-testid"] = testid

    def save(self):
        try:
            return register_patron(
                actor=self.actor,
                member_no=self.cleaned_data["member_no"],
                full_name=self.cleaned_data["full_name"],
                email=self.cleaned_data["email"],
                phone=self.cleaned_data["phone"],
                category=self.cleaned_data["category"],
                membership_expires_at=self.cleaned_data["membership_expires_at"],
                initial_password=self.cleaned_data["initial_password"],
                history_retention_opt_in=self.cleaned_data["history_retention_opt_in"],
            )
        except PatronError as exc:
            message = "Nomor anggota sudah dipakai." if exc.code == "duplicate_member_no" else "Email sudah dipakai."
            raise forms.ValidationError(message)


class MemberLoginForm(AuthenticationForm):
    username = forms.CharField(label="Nomor anggota atau email")
    password = forms.CharField(label="Password", strip=False, widget=forms.PasswordInput)

    def clean(self):
        identifier = (self.cleaned_data.get("username") or "").strip()
        password = self.cleaned_data.get("password")
        if identifier and password:
            user = User.objects.filter(
                Q(username__iexact=identifier) | Q(email__iexact=identifier),
                is_staff=False,
                is_active=True,
            ).first()
            self.user_cache = (
                authenticate(self.request, username=user.username, password=password)
                if user
                else None
            )
            if self.user_cache is None:
                raise self.get_invalid_login_error()
        return self.cleaned_data


class RestrictionForm(forms.Form):
    reason = forms.CharField(
        label="Alasan restriksi",
        widget=forms.TextInput(attrs={"data-testid": "restriction-reason-input"}),
    )
    expires_at = forms.DateField(
        label="Berlaku sampai (opsional)",
        required=False,
        widget=forms.DateInput(
            attrs={"type": "date", "data-testid": "restriction-expires-input"}
        ),
    )

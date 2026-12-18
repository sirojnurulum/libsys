from django import forms
from django.contrib.auth import authenticate
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.models import User
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from .models import Patron
from .services import PatronError, register_patron


class PatronRegistrationForm(forms.Form):
    # Form pendaftaran anggota oleh petugas. Validasi field dasar dilakukan Django,
    # sedangkan duplikasi & pembuatan User+Patron didelegasikan ke service register_patron.
    member_no = forms.CharField(label=_("Nomor anggota"), max_length=32)
    full_name = forms.CharField(label=_("Nama lengkap"), max_length=255)
    email = forms.EmailField(label=_("Email"))
    phone = forms.CharField(label=_("Telepon"), max_length=32, required=False)  # telepon opsional
    category = forms.ChoiceField(label=_("Kategori"), choices=Patron.Category.choices)
    membership_expires_at = forms.DateField(
        label=_("Masa berlaku"), widget=forms.DateInput(attrs={"type": "date"})
    )
    initial_password = forms.CharField(
        label=_("Password awal"), widget=forms.PasswordInput, min_length=8
    )  # password awal minimal 8 karakter
    history_retention_opt_in = forms.BooleanField(
        label=_("Simpan riwayat pinjam pribadi"), required=False
    )  # opsional: izin anggota menyimpan riwayat pinjam

    def __init__(self, *args, actor=None, **kwargs):
        # 'actor' = petugas yang menjalankan pendaftaran (diteruskan ke service untuk audit log)
        self.actor = actor
        super().__init__(*args, **kwargs)
        # Pasang data-testid pada tiap widget agar mudah diuji otomatis (E2E)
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
            # Panggil service pendaftaran dengan data form yang sudah tervalidasi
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
            # Ubah error domain menjadi ValidationError form agar tampil di halaman
            message = _("Nomor anggota sudah dipakai.") if exc.code == "duplicate_member_no" else _("Email sudah dipakai.")
            raise forms.ValidationError(message)


class MemberLoginForm(AuthenticationForm):
    # Form login anggota: boleh memasukkan nomor anggota ATAU email sebagai username.
    username = forms.CharField(
        label=_("Nomor anggota atau email"),
        widget=forms.TextInput(attrs={"data-testid": "member-login-username-input"}),
    )
    password = forms.CharField(
        label=_("Password"),
        strip=False,
        widget=forms.PasswordInput(attrs={"data-testid": "member-login-password-input"}),
    )  # strip=False agar spasi di password tidak dipotong

    def clean(self):
        # Validasi login kustom: cari User non-staff aktif berdasarkan username atau email (case-insensitive)
        identifier = (self.cleaned_data.get("username") or "").strip()
        password = self.cleaned_data.get("password")
        if identifier and password:
            user = User.objects.filter(
                Q(username__iexact=identifier) | Q(email__iexact=identifier),
                is_staff=False,
                is_active=True,
            ).first()
            # Autentikasi memakai username asli user yang ditemukan (bukan identifier input)
            self.user_cache = (
                authenticate(self.request, username=user.username, password=password)
                if user
                else None
            )
            if self.user_cache is None:
                # User tidak ditemukan atau password salah -> error login standar Django
                raise self.get_invalid_login_error()
        return self.cleaned_data


class RestrictionForm(forms.Form):
    # Form sederhana untuk petugas menambah restriksi pada anggota.
    reason = forms.CharField(
        label=_("Alasan restriksi"),
        widget=forms.TextInput(attrs={"data-testid": "restriction-reason-input"}),
    )
    expires_at = forms.DateField(
        label=_("Berlaku sampai (opsional)"),
        required=False,  # kosong = restriksi tanpa batas waktu
        widget=forms.DateInput(
            attrs={"type": "date", "data-testid": "restriction-expires-input"}
        ),
    )

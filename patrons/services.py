from datetime import date

from django.contrib.auth.models import User
from django.db import transaction

from core.audit import log_action

from .models import Patron


class PatronError(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@transaction.atomic
def register_patron(
    *,
    member_no: str,
    full_name: str,
    email: str,
    phone: str,
    category: str,
    membership_expires_at: date,
    actor,
    initial_password: str,
    history_retention_opt_in: bool = False,
) -> Patron:
    if Patron.objects.filter(member_no__iexact=member_no).exists() or User.objects.filter(
        username__iexact=member_no
    ).exists():
        raise PatronError("duplicate_member_no")
    if Patron.objects.filter(email__iexact=email).exists() or User.objects.filter(
        email__iexact=email
    ).exists():
        raise PatronError("duplicate_email")
    user = User(username=member_no, email=email, is_staff=False, is_active=True)
    user.set_password(initial_password)
    user.save()
    patron = Patron.objects.create(
        user=user,
        member_no=member_no,
        full_name=full_name,
        email=email,
        phone=phone,
        category=category,
        membership_expires_at=membership_expires_at,
        history_retention_opt_in=history_retention_opt_in,
    )
    log_action(actor=actor, action="patron.register", entity=patron)
    return patron

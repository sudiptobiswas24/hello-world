"""
manage.py rotate_field_keys: every sealed secret in the database sealed
again under the first of ERP_FIELD_KEYS (O255, apps/core/sealed.py).

To rotate: put the new key first in ERP_FIELD_KEYS, keep the old one after
it, restart, run this, and only then drop the old key. A value no key opens
is left as it is and named: its login is reset (Logins, Reset second
factor) and enrols again. The command then fails, so a script sees it.
"""

from apps.core.models import numbering_first
from django.apps import apps
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.core.sealed import FERNET_MARK, SEALED_COLUMNS, SEALED_FIELDS, Unreadable, reseal, unseal
from django.db.models import TextField
from django.db.models.functions import Cast


class Command(BaseCommand):
    help = "Seal every sealed secret again under the first key in ERP_FIELD_KEYS."

    def handle(self, *args, **options):
        resealed, unreadable = 0, []
        for label, field in SEALED_FIELDS:
            model = apps.get_model(label)
            with transaction.atomic():
                numbering_first()  # a raw row lock, after the company's numbering row (O257)
                for row in model.objects.select_for_update(no_key=True).order_by("pk"):
                    try:
                        value = reseal(getattr(row, field))
                    except Unreadable:
                        unreadable.append(f"{label} {row.pk} ({row})")
                        continue
                    model.objects.filter(pk=row.pk).update(**{field: value})
                    resealed += 1
        # A person's particulars (O686): each token read as it stands (through the model, a value no key opens
        # would stop the read), opened with any key, and written back through the model, which seals it under the
        # first. The edit log keeps only that it changed.
        for label, field in SEALED_COLUMNS:
            model = apps.get_model(label)
            kind = model._meta.get_field(field)
            with transaction.atomic():
                numbering_first()
                tokens = model.objects.annotate(token=Cast(field, TextField())).filter(token__startswith=FERNET_MARK)
                for pk, token in tokens.values_list("pk", "token").order_by("pk"):
                    try:
                        plain = unseal(token)
                    except Unreadable:
                        unreadable.append(f"{label} {pk} {field}")
                        continue
                    model.objects.filter(pk=pk).update(**{field: kind.to_python(plain)})
                    resealed += 1
        self.stdout.write(f"{resealed} sealed again under the first key.")
        if unreadable:
            raise CommandError(
                f"{len(unreadable)} no key opens, left as they are: " + "; ".join(unreadable)
                + ". Reset each one's second factor; it enrols again at its next sign-in.")

"""
Secrets kept in the database, sealed with a key that is not (O255).

A secret the server must read back (the second factor's, which checking a
code needs) cannot be hashed like a password. It is sealed with Fernet
under settings.FIELD_KEYS, which come from the environment (ERP_FIELD_KEYS)
and never from the database: a copy of the database, a backup included,
holds only sealed text. The first key seals; every key opens (MultiFernet),
so a key is rotated by putting a new one first and running
`manage.py rotate_field_keys`, and the old one is dropped after that.

A sealed value that no key opens (a restore without its key, a key dropped
too soon) raises Unreadable, which a reader turns into words: never a
server error, and never treated as a match.
"""

from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import models


class Unreadable(Exception):
    """A sealed value that none of the keys opens."""


@lru_cache(maxsize=4)
def _fernet(keys):
    try:
        return MultiFernet([Fernet(key) for key in keys])
    except (ValueError, TypeError) as error:
        raise ImproperlyConfigured(
            "ERP_FIELD_KEYS holds a key that is not a Fernet key (32 bytes in url-safe base64, as "
            "Fernet.generate_key() prints)."
        ) from error


def fernet():
    keys = tuple(settings.FIELD_KEYS)
    if not keys:
        raise ImproperlyConfigured("ERP_FIELD_KEYS is empty: the database's secrets cannot be sealed.")
    return _fernet(keys)


def seal(text):
    return fernet().encrypt(text.encode()).decode()


def unseal(token):
    try:
        return fernet().decrypt((token or "").encode()).decode()
    except InvalidToken as error:
        raise Unreadable from error


def reseal(token):
    """`token` sealed again under the first key; Unreadable if no key opens it."""
    try:
        return fernet().rotate((token or "").encode()).decode()
    except InvalidToken as error:
        raise Unreadable from error


# Every sealed column, as (app_label.Model, field): what rotate_field_keys seals again.
SEALED_FIELDS = [("core.SecondFactor", "sealed_secret")]


# -- a column of a person's particulars, sealed (O686) ---------------------------------------------------------

FERNET_MARK = "gAAAAA"


class SealedValueLookup(Exception):
    """A sealed column asked for by its value: every value seals differently, so the answer would be nothing."""


class _Sealed:
    """
    A person's particulars kept sealed in the database and read back plain (O686): a PAN, a bank account's
    number, a date of birth, a UAN. The column holds Fernet text under ERP_FIELD_KEYS, so a copy of the
    database, a backup or a dump holds none of them; the model, the API and the screens see the value.

    Blank stays blank and NULL stays NULL, so "is it on file" is still asked of the column. Nothing else is:
    Fernet seals the same value differently each time, so a lookup by value would silently find nothing, and
    is refused instead. No uniqueness, no ordering, no index on what is sealed. The change log keeps only that
    it changed (apps.core.history, a sealed field is a secret).
    """

    sealed = True

    def get_internal_type(self):
        return "TextField"

    def as_plain_text(self, value):
        return str(value)

    def from_db_value(self, value, expression, connection):
        if value is None or value == "":
            return value
        return self.to_python(unseal(value))

    def get_db_prep_save(self, value, connection):
        value = self.to_python(value)
        if value is None or value == "":
            return value
        return seal(self.as_plain_text(value))

    def get_prep_value(self, value):
        # What a lookup is prepared with: blank and NULL are kept as they are, and nothing else can be found.
        if value is None or value == "":
            return value
        raise SealedValueLookup(f"{self.model.__name__}.{self.name} is sealed: it is asked only whether it is "
                                "blank, never for a value.")


class SealedCharField(_Sealed, models.CharField):
    """Text, sealed: max_length still limits what is typed; the column itself holds the longer sealed text."""


class SealedDateField(_Sealed, models.DateField):
    """A day, sealed: kept as its ISO text under the seal, read back a date."""

    def as_plain_text(self, value):
        return value.isoformat()


# The columns of a sealed field type above, as (app_label.Model, field): rotate_field_keys seals them again
# token for token, without reading them through the model (a value no key opens would stop the read).
SEALED_COLUMNS = [
    ("hr.EmployeePayDetails", "account_number"),
    ("hr.EmployeePayDetails", "pan"),
    ("hr.EmployeePayDetails", "date_of_birth"),
    ("hr.Employee", "uan"),
    ("hr.Employee", "esi_number"),
    ("hr.SalaryTransfer", "account_number"),
]


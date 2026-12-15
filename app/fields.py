"""
Encrypted model fields.

The value is encrypted in Python before it is written and decrypted when
it is read, so the database (and any copy of it) only ever holds
ciphertext. Forms, templates and code see normal Python values.

Limits (by design - the database cannot read the value):
* no LIKE / icontains / ordering / exact-value filters. Only `isnull` and
  `exact` / `in` against an EMPTY value work (e.g. `.filter(email="")`).
  Use a blind-index column (see app/crypto.py) for exact searches.
"""

from datetime import date

from django.core import exceptions, validators
from django.db import models
from django.db.models.lookups import Exact, In, IsNull
from django.utils.dateparse import parse_date

from app import crypto


class _EmptyOnlyExact(Exact):
    def get_prep_lookup(self):
        if self.rhs not in ("", None):
            raise exceptions.FieldError(
                f"'{self.lhs.target.name}' is encrypted: it can only be compared with an empty value."
            )
        return super().get_prep_lookup()


class _EmptyOnlyIn(In):
    def get_prep_lookup(self):
        if any(v not in ("", None) for v in self.rhs):
            raise exceptions.FieldError(
                f"'{self.lhs.target.name}' is encrypted: it can only be compared with an empty value."
            )
        return super().get_prep_lookup()


class EncryptedMixin:
    encrypted = True
    _allowed_lookups = {"exact": _EmptyOnlyExact, "in": _EmptyOnlyIn, "isnull": IsNull}

    def get_lookup(self, lookup_name):
        return self._allowed_lookups.get(lookup_name)

    def get_transform(self, lookup_name):
        return None

    def db_type(self, connection):
        return connection.data_types["TextField"]

    def rel_db_type(self, connection):
        return self.db_type(connection)

    def get_internal_type(self):
        return "TextField"

    def to_plain_string(self, value):
        return value

    def from_plain_string(self, value):
        return value

    def from_db_value(self, value, expression, connection):
        if value is None:
            return value
        return self.from_plain_string(crypto.decrypt_str(value))

    def get_prep_value(self, value):
        value = super().get_prep_value(value)
        if value is None or value == "":
            return value
        return crypto.encrypt_str(self.to_plain_string(value))

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        return name, path, args, kwargs


class EncryptedTextField(EncryptedMixin, models.TextField):
    def to_plain_string(self, value):
        return str(value)


class EncryptedCharField(EncryptedMixin, models.CharField):
    """CharField in forms (max_length checked on the plain value), TEXT in the database."""

    def to_plain_string(self, value):
        return str(value)

    def _check_db_collation(self, databases):
        return []


class EncryptedEmailField(EncryptedCharField):
    default_validators = [validators.validate_email]

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("max_length", 254)
        super().__init__(*args, **kwargs)

    def formfield(self, **kwargs):
        from django import forms

        return super().formfield(**{"form_class": forms.EmailField, **kwargs})


class EncryptedDateField(EncryptedMixin, models.DateField):
    """Date stored as encrypted ISO text (YYYY-MM-DD)."""

    def to_plain_string(self, value):
        if isinstance(value, date):
            return value.isoformat()
        return str(value)

    def from_plain_string(self, value):
        if value in (None, ""):
            return None
        return parse_date(value)

    def get_prep_value(self, value):
        value = self.to_python(value)
        if value is None:
            return None
        return crypto.encrypt_str(self.to_plain_string(value))

    def get_db_prep_value(self, value, connection, prepared=False):
        if not prepared:
            value = self.get_prep_value(value)
        return value

    def pre_save(self, model_instance, add):
        return getattr(model_instance, self.attname)

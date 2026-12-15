"""
Encryption at rest: personal data, uploads, blind-index search, key rotation.

Run with:  python manage.py test app.tests.test_encryption
"""

import io
import os
import tempfile
from datetime import date
from decimal import Decimal

from cryptography.fernet import Fernet
from django.contrib.auth.models import User
from django.core.exceptions import FieldError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import connection
from django.test import TestCase, override_settings
from django.urls import reverse

from app import crypto
from app.models import Candidate, Employee, EmployeeImport, Location
from app.roles import ensure_roles
from app.storage import decrypted_copy


def raw_row(model, pk, *columns):
    table = connection.ops.quote_name(model._meta.db_table)
    cols = ", ".join(connection.ops.quote_name(c) for c in columns)
    with connection.cursor() as cur:
        cur.execute(f"SELECT {cols} FROM {table} WHERE id = %s", [pk])
        return cur.fetchone()


class EncryptedFieldTests(TestCase):
    def setUp(self):
        self.loc = Location.objects.create(name="Branch A", location_type="OUTLET")
        self.emp = Employee.objects.create(
            emp_id="E1", name="Asha Rao", joining_date=date(2024, 1, 1),
            mobile_number="+91 98200 11111", emergency_contact_number="9820022222",
            email="asha@example.com", current_address="12 Lake Road", permanent_address="Village 7",
            date_of_birth=date(1990, 5, 17), ctc_pm=Decimal("20000"), designation="Cashier",
            location=self.loc,
        )

    def test_database_holds_only_ciphertext(self):
        row = raw_row(Employee, self.emp.pk, "mobile_number", "emergency_contact_number", "email",
                      "current_address", "permanent_address", "date_of_birth")
        for value in row:
            self.assertTrue(value.startswith(crypto.PREFIX), value)
        joined = " ".join(row)
        for plain in ("98200", "asha@example.com", "Lake Road", "Village 7", "1990-05-17"):
            self.assertNotIn(plain, joined)

    def test_values_read_back_normally(self):
        emp = Employee.objects.get(pk=self.emp.pk)
        self.assertEqual(emp.mobile_number, "+91 98200 11111")
        self.assertEqual(emp.email, "asha@example.com")
        self.assertEqual(emp.date_of_birth, date(1990, 5, 17))
        self.assertEqual(emp.current_address, "12 Lake Road")

    def test_same_value_encrypts_differently(self):
        self.assertNotEqual(crypto.encrypt_str("9820011111"), crypto.encrypt_str("9820011111"))

    def test_empty_values_and_filters(self):
        Employee.objects.filter(pk=self.emp.pk).update(email="")
        self.assertEqual(Employee.objects.filter(email="").count(), 1)
        with self.assertRaises(FieldError):
            list(Employee.objects.filter(email="asha@example.com"))
        with self.assertRaises(FieldError):
            list(Employee.objects.filter(mobile_number__icontains="982"))

    def test_blind_index_search_any_format(self):
        hits = Employee.objects.filter(mobile_hash=crypto.phone_index("098200 11111"))
        self.assertEqual(list(hits), [self.emp])
        self.assertNotIn("98200", self.emp.mobile_hash)
        hits = Employee.objects.filter(emergency_hash=crypto.phone_index("+919820022222"))
        self.assertEqual(list(hits), [self.emp])

    def test_update_fields_keeps_index_in_sync(self):
        self.emp.mobile_number = "9000000099"
        self.emp.save(update_fields=["mobile_number"])
        self.assertTrue(Employee.objects.filter(mobile_hash=crypto.phone_index("9000000099")).exists())

    def test_legacy_plain_values_are_readable_then_encrypted_by_rotation(self):
        table = connection.ops.quote_name(Employee._meta.db_table)
        with connection.cursor() as cur:
            cur.execute(f"UPDATE {table} SET permanent_address = %s, mobile_hash = '' WHERE id = %s",
                        ["Old plain address", self.emp.pk])
        self.assertEqual(Employee.objects.get(pk=self.emp.pk).permanent_address, "Old plain address")
        call_command("rotate_encryption_keys", stdout=io.StringIO())
        (raw,) = raw_row(Employee, self.emp.pk, "permanent_address")
        self.assertTrue(raw.startswith(crypto.PREFIX))
        self.assertTrue(Employee.objects.get(pk=self.emp.pk).mobile_hash)

    def test_key_rotation(self):
        from django.conf import settings

        old_keys = list(settings.FIELD_ENCRYPTION_KEYS)
        new_key = Fernet.generate_key().decode()
        (before,) = raw_row(Employee, self.emp.pk, "current_address")
        with override_settings(FIELD_ENCRYPTION_KEYS=[new_key] + old_keys):
            crypto.reset_key_cache()
            try:
                call_command("rotate_encryption_keys", stdout=io.StringIO())
                (after,) = raw_row(Employee, self.emp.pk, "current_address")
                self.assertNotEqual(before, after)
                with override_settings(FIELD_ENCRYPTION_KEYS=[new_key]):
                    crypto.reset_key_cache()
                    self.assertEqual(Employee.objects.get(pk=self.emp.pk).current_address, "12 Lake Road")
            finally:
                crypto.reset_key_cache()

    def test_candidate_contact_encrypted(self):
        c = Candidate.objects.create(candidate_name="Ravi", mobile_number="9811122233",
                                     email="ravi@example.com", position="Cook")
        mobile, email = raw_row(Candidate, c.pk, "mobile_number", "email")
        self.assertNotIn("98111", mobile)
        self.assertNotIn("ravi@", email)
        self.assertEqual(Candidate.objects.get(mobile_hash=crypto.phone_index("9811122233")), c)


class EncryptedUploadTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        override = override_settings(MEDIA_ROOT=self.tmp)
        override.enable()
        self.addCleanup(override.disable)

    def test_upload_encrypted_on_disk_and_readable_through_helper(self):
        content = b"emp_id,name\n1,Asha\n"
        job = EmployeeImport.objects.create(file=SimpleUploadedFile("people.csv", content))
        path = os.path.join(self.tmp, job.file.name)
        with open(path, "rb") as fh:
            on_disk = fh.read()
        self.assertTrue(on_disk.startswith(crypto.FILE_MAGIC))
        self.assertNotIn(b"Asha", on_disk)
        with decrypted_copy(job.file) as plain_path:
            with open(plain_path, "rb") as fh:
                self.assertEqual(fh.read(), content)
            self.assertTrue(plain_path.endswith(".csv"))
        self.assertFalse(os.path.exists(plain_path))

    def test_big_file_round_trip_in_chunks(self):
        data = os.urandom(crypto.FILE_CHUNK * 2 + 123)
        src, enc, out = io.BytesIO(data), io.BytesIO(), io.BytesIO()
        crypto.encrypt_stream(src, enc)
        enc.seek(0)
        crypto.decrypt_stream(enc, out)
        self.assertEqual(out.getvalue(), data)


class SearchViewsUseBlindIndexTests(TestCase):
    def setUp(self):
        ensure_roles()
        self.admin = User.objects.create_superuser("boss", "b@x.com", "pw")
        self.client.force_login(self.admin)
        self.old = Employee.objects.create(
            emp_id="OLD1", name="Former Person", joining_date=date(2020, 1, 1),
            mobile_number="9876543210", ctc_pm=Decimal("10000"), designation="Helper", is_active=False,
        )

    def test_admin_search_by_full_mobile(self):
        r = self.client.get(reverse("admin:app_employee_changelist"), {"q": "98765 43210"})
        self.assertContains(r, "Former Person")

    def test_former_employee_match_uses_hash(self):
        from app.views import _former_employee_matches

        self.assertEqual(_former_employee_matches("+91-98765-43210"), [self.old])
        self.assertEqual(_former_employee_matches("98765"), [])

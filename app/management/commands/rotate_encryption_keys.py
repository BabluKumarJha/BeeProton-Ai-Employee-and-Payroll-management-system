"""
Re-encrypt all personal data with the newest key, and (re)build the
mobile-number search index.

Key rotation:
  1. Put a new key FIRST in FIELD_ENCRYPTION_KEYS in .env (keep the old one after it,
     comma separated). `python setup_env.py --new-key` prints a fresh key.
  2. Restart the server, run: python manage.py rotate_encryption_keys
  3. Remove the old key from .env and restart.

Also run it once after importing an old, unencrypted database: plain values
get encrypted and the search index is filled.
"""

from django.apps import apps
from django.core.management.base import BaseCommand
from django.db import connection, transaction

from app import crypto


class Command(BaseCommand):
    help = "Re-encrypt encrypted columns with the newest key and rebuild blind indexes."

    def add_arguments(self, parser):
        parser.add_argument("--batch", type=int, default=500)

    def handle(self, *args, **opts):
        batch = opts["batch"]
        total = 0
        for model in apps.get_app_config("app").get_models():
            enc_fields = [f for f in model._meta.concrete_fields if getattr(f, "encrypted", False)]
            if not enc_fields:
                continue
            table = connection.ops.quote_name(model._meta.db_table)
            pk = connection.ops.quote_name(model._meta.pk.column)
            cols = [connection.ops.quote_name(f.column) for f in enc_fields]
            last = 0
            count = 0
            while True:
                with connection.cursor() as cur:
                    cur.execute(
                        f"SELECT {pk}, {', '.join(cols)} FROM {table} WHERE {pk} > %s ORDER BY {pk} LIMIT %s",
                        [last, batch],
                    )
                    rows = cur.fetchall()
                if not rows:
                    break
                with transaction.atomic(), connection.cursor() as cur:
                    for row in rows:
                        last = row[0]
                        values = [crypto.rotate_str(v) for v in row[1:]]
                        cur.execute(
                            f"UPDATE {table} SET {', '.join(c + ' = %s' for c in cols)} WHERE {pk} = %s",
                            values + [row[0]],
                        )
                        count += 1
            # Rebuild blind indexes from the (decrypted) values.
            hash_fields = {"mobile_hash": "mobile_number", "emergency_hash": "emergency_contact_number"}
            present = {h: src for h, src in hash_fields.items() if any(f.name == h for f in model._meta.fields)}
            if present:
                for obj in model._default_manager.only("pk", *present.values()).iterator(chunk_size=batch):
                    updates = {h: crypto.phone_index(getattr(obj, src)) for h, src in present.items()}
                    model._default_manager.filter(pk=obj.pk).update(**updates)
            total += count
            self.stdout.write(f"{model._meta.label}: {count} row(s)")
        self.stdout.write(self.style.SUCCESS(f"Done - {total} row(s) re-encrypted with the newest key."))

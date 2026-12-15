"""
BeeProton PeopleDesk
Designed and developed by Bablu Kumar Jha (https://github.com/bablukumarjha)

Create or update the .env file (secrets + server settings).

    python setup_env.py                         # first time: creates .env with new random keys
    python setup_env.py --rotate DJANGO_SECRET_KEY
    python setup_env.py --rotate BIOMETRIC_INBOUND_API_KEY
    python setup_env.py --new-key               # print a new encryption key (for key rotation)

Never commit .env to git and never email it. Keep one copy somewhere safe
(a password manager) - encrypted data and backups cannot be read without it.
"""

import argparse
import base64
import os
import secrets
import shutil
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
ENV = BASE / ".env"
EXAMPLE = BASE / ".env.example"

GENERATED = {
    "DJANGO_SECRET_KEY": lambda: secrets.token_urlsafe(64),
    "FIELD_ENCRYPTION_KEYS": lambda: base64.urlsafe_b64encode(os.urandom(32)).decode(),
    "BLIND_INDEX_KEY": lambda: secrets.token_urlsafe(48),
    "BIOMETRIC_INBOUND_API_KEY": lambda: secrets.token_urlsafe(32),
}


def read_lines():
    source = ENV if ENV.exists() else EXAMPLE
    return source.read_text(encoding="utf-8").splitlines()


def set_value(lines, key, value):
    for i, line in enumerate(lines):
        if line.split("=", 1)[0].strip() == key:
            lines[i] = f"{key}={value}"
            return lines
    lines.append(f"{key}={value}")
    return lines


def current(lines, key):
    for line in lines:
        k, sep, v = line.partition("=")
        if sep and k.strip() == key:
            return v.strip()
    return ""


def write(lines):
    if ENV.exists():
        shutil.copy2(ENV, ENV.with_name(".env.bak"))
    ENV.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        os.chmod(ENV, 0o600)
    except OSError:
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--rotate", metavar="KEY", help="Replace one generated secret with a new random value")
    parser.add_argument("--new-key", action="store_true", help="Print a new encryption key and exit")
    args = parser.parse_args()

    if args.new_key:
        print(GENERATED["FIELD_ENCRYPTION_KEYS"]())
        return

    lines = read_lines()

    if args.rotate:
        key = args.rotate.strip().upper()
        if key == "FIELD_ENCRYPTION_KEYS":
            sys.exit(
                "Encryption keys are rotated differently (data must be re-encrypted):\n"
                "  1. python setup_env.py --new-key\n"
                "  2. put it FIRST in FIELD_ENCRYPTION_KEYS, keep the old key after a comma\n"
                "  3. python manage.py rotate_encryption_keys, then remove the old key."
            )
        if key == "BLIND_INDEX_KEY":
            sys.exit("Changing BLIND_INDEX_KEY needs `python manage.py rotate_encryption_keys` straight after.")
        if key not in GENERATED:
            sys.exit(f"Only these can be rotated here: {', '.join(GENERATED)}")
        value = GENERATED[key]()
        write(set_value(lines, key, value))
        print(f"{key} changed in .env (old file saved as .env.bak). Restart the server.")
        if key == "BIOMETRIC_INBOUND_API_KEY":
            print(f"New API key (give it to the systems that push punches): {value}")
        return

    created = []
    for key, make in GENERATED.items():
        if not current(lines, key):
            lines = set_value(lines, key, make())
            created.append(key)
    write(lines)
    if created:
        print("Created in .env: " + ", ".join(created))
    else:
        print(".env already has all generated secrets - nothing changed.")
    print("Now edit .env (ORG_NAME, DJANGO_ALLOWED_HOSTS, email passwords ...). Keep a safe copy of it.")


if __name__ == "__main__":
    main()

"""
Encryption at rest.

* Personal data columns (mobile numbers, email, address, date of birth ...)
  are encrypted with Fernet (AES-128-CBC + HMAC-SHA256) before they reach
  the database - see app/fields.py.
* Uploaded import files and database backups are encrypted on disk with
  the same keys (chunked, so big files do not need to fit in memory).
* Encrypted columns cannot be searched with LIKE, so a "blind index"
  (keyed HMAC-SHA256 of the normalised value) is kept next to the mobile
  numbers. It allows exact lookups without storing the number in clear.

Keys come from the .env file (never from code or the database):

    FIELD_ENCRYPTION_KEYS=<newest key>,<older key>,...
    BLIND_INDEX_KEY=<random string>

Key rotation: put a new key FIRST in FIELD_ENCRYPTION_KEYS, keep the old
ones after it, then run `python manage.py rotate_encryption_keys`. When it
finishes the old keys can be removed.
"""

import hashlib
import hmac
import struct
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

# Encrypted values in the database start with this marker, so plain values
# left over from an old database are still readable (and get encrypted the
# next time the row is saved or when rotate_encryption_keys runs).
PREFIX = "enc1:"

# Encrypted files start with this header.
FILE_MAGIC = b"HRMENC1\n"
FILE_CHUNK = 4 * 1024 * 1024


def generate_key():
    return Fernet.generate_key().decode("ascii")


@lru_cache(maxsize=1)
def _fernet():
    keys = [k for k in getattr(settings, "FIELD_ENCRYPTION_KEYS", []) if k]
    if not keys:
        raise ImproperlyConfigured(
            "FIELD_ENCRYPTION_KEYS is not set. Run `python setup_env.py` to create a .env file."
        )
    try:
        return MultiFernet([Fernet(k.encode("ascii")) for k in keys])
    except (ValueError, TypeError) as exc:
        raise ImproperlyConfigured(f"FIELD_ENCRYPTION_KEYS contains an invalid key: {exc}") from exc


@lru_cache(maxsize=1)
def _blind_key():
    key = getattr(settings, "BLIND_INDEX_KEY", "")
    if not key:
        raise ImproperlyConfigured(
            "BLIND_INDEX_KEY is not set. Run `python setup_env.py` to create a .env file."
        )
    return key.encode("utf-8")


def reset_key_cache():
    """Forget cached keys (used by tests and after settings change)."""
    _fernet.cache_clear()
    _blind_key.cache_clear()


# ---------------------------------------------------------------------
# Text values
# ---------------------------------------------------------------------

def is_encrypted(value):
    return isinstance(value, str) and value.startswith(PREFIX)


def encrypt_str(value):
    if value is None or value == "":
        return value
    if is_encrypted(value):
        return value
    token = _fernet().encrypt(str(value).encode("utf-8"))
    return PREFIX + token.decode("ascii")


def decrypt_str(value):
    if not is_encrypted(value):
        return value  # empty / NULL / legacy plain value
    try:
        return _fernet().decrypt(value[len(PREFIX):].encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise ImproperlyConfigured(
            "Cannot decrypt stored data - FIELD_ENCRYPTION_KEYS does not contain the key "
            "it was encrypted with."
        ) from exc


def rotate_str(value):
    """Re-encrypt with the newest key (plain values get encrypted)."""
    if value is None or value == "":
        return value
    if not is_encrypted(value):
        return encrypt_str(value)
    token = _fernet().rotate(value[len(PREFIX):].encode("ascii"))
    return PREFIX + token.decode("ascii")


# ---------------------------------------------------------------------
# Blind index (exact search on encrypted columns)
# ---------------------------------------------------------------------

def normalize_phone(value):
    """Digits only, last 10 (drops +91 / 0 prefixes and spaces)."""
    digits = "".join(ch for ch in str(value or "") if ch.isdigit())
    return digits[-10:]


def blind_index(value):
    value = (value or "").strip().lower()
    if not value:
        return ""
    return hmac.new(_blind_key(), value.encode("utf-8"), hashlib.sha256).hexdigest()


def phone_index(value):
    return blind_index(normalize_phone(value))


# ---------------------------------------------------------------------
# Files (uploads, backups)
# ---------------------------------------------------------------------

def encrypt_stream(src, dst, chunk_size=FILE_CHUNK):
    """Read plain bytes from `src`, write encrypted chunks to `dst`."""
    fernet = _fernet()
    dst.write(FILE_MAGIC)
    while True:
        chunk = src.read(chunk_size)
        if not chunk:
            break
        token = fernet.encrypt(chunk)
        dst.write(struct.pack(">I", len(token)))
        dst.write(token)


def decrypt_stream(src, dst):
    """Reverse of encrypt_stream. Plain (old, unencrypted) files are copied as-is."""
    fernet = _fernet()
    head = src.read(len(FILE_MAGIC))
    if head != FILE_MAGIC:
        dst.write(head)
        while True:
            chunk = src.read(FILE_CHUNK)
            if not chunk:
                return
            dst.write(chunk)
    while True:
        size_raw = src.read(4)
        if not size_raw:
            return
        if len(size_raw) != 4:
            raise ValueError("Encrypted file is truncated.")
        (size,) = struct.unpack(">I", size_raw)
        token = src.read(size)
        if len(token) != size:
            raise ValueError("Encrypted file is truncated.")
        try:
            dst.write(fernet.decrypt(token))
        except InvalidToken as exc:
            raise ValueError("Encrypted file cannot be decrypted with the configured keys.") from exc


def encrypt_file(src_path, dst_path):
    with open(src_path, "rb") as src, open(dst_path, "wb") as dst:
        encrypt_stream(src, dst)


def decrypt_file(src_path, dst_path):
    with open(src_path, "rb") as src, open(dst_path, "wb") as dst:
        decrypt_stream(src, dst)

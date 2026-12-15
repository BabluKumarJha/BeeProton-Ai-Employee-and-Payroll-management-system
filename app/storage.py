"""
Encrypted storage for uploaded files (attendance / employee imports).

Files are encrypted before they touch the disk. Code that needs to read an
upload uses `decrypted_copy(field_file)`, which gives a temporary plain
copy that is deleted straight after use.
"""

import os
import shutil
import tempfile
from contextlib import contextmanager

from django.core.files.base import File
from django.core.files.storage import FileSystemStorage

from app import crypto


class EncryptedFileSystemStorage(FileSystemStorage):
    def _save(self, name, content):
        tmp = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024)
        content.seek(0)
        crypto.encrypt_stream(content, tmp)
        tmp.seek(0)
        try:
            return super()._save(name, File(tmp, name=name))
        finally:
            tmp.close()

    def _open(self, name, mode="rb"):
        if "w" in mode or "a" in mode:
            raise ValueError("Encrypted uploads are read-only.")
        plain = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024)
        with super()._open(name, "rb") as raw:
            crypto.decrypt_stream(raw, plain)
        plain.seek(0)
        return File(plain, name=name)

    def url(self, name):
        raise ValueError("Private uploads have no public URL.")


def encrypted_upload_storage():
    """Callable used by FileField(storage=...) so migrations stay stable."""
    return EncryptedFileSystemStorage()


@contextmanager
def decrypted_copy(field_file):
    """Yield the path of a temporary decrypted copy of an uploaded file."""
    suffix = os.path.splitext(field_file.name or "")[1]
    fd, tmp_path = tempfile.mkstemp(suffix=suffix, prefix="hrm_import_")
    try:
        with os.fdopen(fd, "wb") as out, field_file.storage.open(field_file.name, "rb") as src:
            shutil.copyfileobj(src, out)
        yield tmp_path
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass

"""Шифрование паролей камер.

На Windows используется DPAPI (привязка к учётной записи пользователя).
На других ОС — Fernet с ключом в каталоге данных приложения.
"""

from __future__ import annotations

import base64
import logging
import os
import sys
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from nvr.paths import app_data_dir

log = logging.getLogger(__name__)

PREFIX_DPAPI = "dpapi:"
PREFIX_FERNET = "fernet:"
PREFIX_PLAIN = "plain:"


def _fernet_key_path() -> Path:
    return app_data_dir() / "secret.key"


def _load_or_create_fernet() -> Fernet:
    path = _fernet_key_path()
    if path.exists():
        key = path.read_bytes().strip()
    else:
        key = Fernet.generate_key()
        path.write_bytes(key)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    return Fernet(key)


def _dpapi_protect(data: bytes) -> bytes:
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32

    blob_in = DATA_BLOB(len(data), ctypes.cast(ctypes.create_string_buffer(data, len(data)), ctypes.POINTER(ctypes.c_char)))
    blob_out = DATA_BLOB()
    if not crypt32.CryptProtectData(
        ctypes.byref(blob_in),
        "OnvifNvr",
        None,
        None,
        None,
        0,
        ctypes.byref(blob_out),
    ):
        raise OSError("CryptProtectData failed")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def _dpapi_unprotect(data: bytes) -> bytes:
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32

    blob_in = DATA_BLOB(len(data), ctypes.cast(ctypes.create_string_buffer(data, len(data)), ctypes.POINTER(ctypes.c_char)))
    blob_out = DATA_BLOB()
    if not crypt32.CryptUnprotectData(
        ctypes.byref(blob_in),
        None,
        None,
        None,
        None,
        0,
        ctypes.byref(blob_out),
    ):
        raise OSError("CryptUnprotectData failed")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def encrypt_secret(plain: str) -> str:
    if not plain:
        return ""
    raw = plain.encode("utf-8")
    if sys.platform == "win32":
        try:
            protected = _dpapi_protect(raw)
            return PREFIX_DPAPI + base64.b64encode(protected).decode("ascii")
        except Exception:
            log.warning("DPAPI недоступен, пароль будет защищён ключом в каталоге данных")
    token = _load_or_create_fernet().encrypt(raw)
    return PREFIX_FERNET + token.decode("ascii")


def decrypt_secret(stored: str) -> str:
    if not stored:
        return ""
    if stored.startswith(PREFIX_DPAPI):
        blob = base64.b64decode(stored[len(PREFIX_DPAPI) :].encode("ascii"))
        return _dpapi_unprotect(blob).decode("utf-8")
    if stored.startswith(PREFIX_FERNET):
        token = stored[len(PREFIX_FERNET) :].encode("ascii")
        try:
            return _load_or_create_fernet().decrypt(token).decode("utf-8")
        except InvalidToken as exc:
            raise ValueError("Не удалось расшифровать пароль камеры") from exc
    if stored.startswith(PREFIX_PLAIN):
        return stored[len(PREFIX_PLAIN) :]
    # Старые/ручные записи без префикса считаем открытым текстом.
    return stored


def is_encrypted(stored: str) -> bool:
    return stored.startswith(PREFIX_DPAPI) or stored.startswith(PREFIX_FERNET)

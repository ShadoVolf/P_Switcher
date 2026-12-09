"""DPAPI-шифрование секретов (ключей API) с привязкой к учётной записи Windows.

CryptProtectData / CryptUnprotectData через ctypes: данные шифруются
на уровне пользователя; без его учётных записей blob не расшифровывается.
Используется для ключей AI-подключений — открытый текст не хранится.

На non-Windows функции поднимают RuntimeError.
"""

from __future__ import annotations

import ctypes
import logging
import sys
from ctypes import wintypes

logger = logging.getLogger(__name__)

CRYPTPROTECT_UI_FORBIDDEN = 0x01


class DATA_BLOB(ctypes.Structure):
    """WinAPI-структура для обмена байтами с DPAPI."""

    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_byte)),
    ]


def _blob_from_bytes(data: bytes) -> DATA_BLOB:
    buf = ctypes.create_string_buffer(data, len(data))
    return DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_byte)))


def _bytes_from_blob(blob: DATA_BLOB) -> bytes:
    out = bytes(ctypes.string_at(blob.pbData, blob.cbData))
    ctypes.windll.kernel32.LocalFree(blob.pbData)
    return out


def protect(data: bytes) -> bytes:
    """Зашифровать байты через DPAPI (текущий пользователь)."""
    if sys.platform != "win32":
        raise RuntimeError("DPAPI доступен только на Windows")
    in_blob = _blob_from_bytes(data)
    out_blob = DATA_BLOB()
    ok = ctypes.windll.crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "P_Switcher",
        None,  # описание; доп. энтропии нет
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        err = ctypes.get_last_error()
        raise RuntimeError(f"CryptProtectData failed: {err}")
    return _bytes_from_blob(out_blob)


def unprotect(data: bytes) -> bytes:
    """Расшифровать DPAPI-blob (текущий пользователь)."""
    if sys.platform != "win32":
        raise RuntimeError("DPAPI доступен только на Windows")
    in_blob = _blob_from_bytes(data)
    out_blob = DATA_BLOB()
    ok = ctypes.windll.crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        err = ctypes.get_last_error()
        raise RuntimeError(f"CryptUnprotectData failed: {err}")
    return _bytes_from_blob(out_blob)


class DPAPIKeyProtector:
    """Протектор ключей на DPAPI (см. pswitcher.core.ai.KeyProtector)."""

    def protect(self, data: bytes) -> bytes:
        return protect(data)

    def unprotect(self, data: bytes) -> bytes:
        return unprotect(data)

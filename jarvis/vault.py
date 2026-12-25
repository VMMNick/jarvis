"""Адреси календарів, пароль пошти й ключ розумного дому у сховищі облікових даних Windows.

Windows шифрує їх для цього користувача. У config.toml, резервній копії налаштувань і
data/jarvis.db їх немає.
"""

import ctypes
import json
import sys
from ctypes import wintypes
from typing import Any

AVAILABLE = sys.platform == "win32"
CALENDARS = "Jarvis/calendars"
MAIL = "Jarvis/mail"
HOME = "Jarvis/home"
DEVICES = "Jarvis/devices"

_GENERIC = 1
_THIS_PC = 2
_NOT_FOUND = 1168
_LIMIT = 5 * 512


class VaultError(Exception):
    """Проблема зі сховищем, текст якої можна показати користувачеві."""


class _Credential(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR),
        ("Comment", wintypes.LPWSTR),
        ("LastWritten", wintypes.FILETIME),
        ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_char)),
        ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wintypes.LPWSTR),
        ("UserName", wintypes.LPWSTR),
    ]


def _library() -> Any:
    library = ctypes.WinDLL("advapi32", use_last_error=True)
    pointer = ctypes.POINTER(_Credential)
    library.CredWriteW.argtypes = [pointer, wintypes.DWORD]
    library.CredReadW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(pointer),
    ]  # fmt: skip
    library.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    library.CredFree.argtypes = [ctypes.c_void_p]
    library.CredFree.restype = None
    return library


def read(name: str) -> Any:
    """Збережене значення або None, якщо його немає."""
    if not AVAILABLE:
        return None
    library = _library()
    found = ctypes.POINTER(_Credential)()
    if not library.CredReadW(name, _GENERIC, 0, ctypes.byref(found)):
        if (code := ctypes.get_last_error()) == _NOT_FOUND:
            return None
        raise VaultError(f"Сховище паролів Windows не відповіло (помилка {code}).")
    try:
        item = found.contents
        return json.loads(ctypes.string_at(item.CredentialBlob, item.CredentialBlobSize))
    except ValueError as error:
        raise VaultError("Збережене підключення пошкоджене. Підключіть ще раз.") from error
    finally:
        library.CredFree(found)


def write(name: str, value: Any) -> None:
    if not AVAILABLE:
        raise VaultError("Підключення доступне лише у Windows.")
    data = json.dumps(value, ensure_ascii=False).encode()
    if len(data) > _LIMIT:
        raise VaultError("Забагато підключень: сховище Windows більше не вміщує.")
    item = _Credential(
        Type=_GENERIC,
        TargetName=name,
        CredentialBlobSize=len(data),
        CredentialBlob=ctypes.create_string_buffer(data, len(data)),
        Persist=_THIS_PC,
        UserName="Jarvis",
    )
    if not _library().CredWriteW(ctypes.byref(item), 0):
        raise VaultError(f"Windows не зберегла підключення (помилка {ctypes.get_last_error()}).")


def delete(name: str) -> None:
    if not AVAILABLE:
        return
    deleted = _library().CredDeleteW(name, _GENERIC, 0)
    if not deleted and (code := ctypes.get_last_error()) != _NOT_FOUND:
        raise VaultError(f"Windows не видалила підключення (помилка {code}).")

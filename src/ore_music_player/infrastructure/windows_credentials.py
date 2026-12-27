from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

_CRED_TYPE_GENERIC = 1
_CRED_PERSIST_LOCAL_MACHINE = 2
_ERROR_NOT_FOUND = 1168


class WindowsCredentialError(RuntimeError):
    pass


class _FileTime(ctypes.Structure):
    _fields_ = [
        ("LowDateTime", wintypes.DWORD),
        ("HighDateTime", wintypes.DWORD),
    ]


class _CredentialAttribute(ctypes.Structure):
    _fields_ = [
        ("Keyword", wintypes.LPWSTR),
        ("Flags", wintypes.DWORD),
        ("ValueSize", wintypes.DWORD),
        ("Value", ctypes.POINTER(ctypes.c_ubyte)),
    ]


class _Credential(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR),
        ("Comment", wintypes.LPWSTR),
        ("LastWritten", _FileTime),
        ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
        ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.POINTER(_CredentialAttribute)),
        ("TargetAlias", wintypes.LPWSTR),
        ("UserName", wintypes.LPWSTR),
    ]


def save_credential(target: str, secret: str) -> None:
    _require_windows()
    encoded = secret.encode("utf-16-le")
    blob = (ctypes.c_ubyte * len(encoded)).from_buffer_copy(encoded)
    credential = _Credential(
        Type=_CRED_TYPE_GENERIC,
        TargetName=target,
        Comment="Ore Music Player",
        CredentialBlobSize=len(encoded),
        CredentialBlob=ctypes.cast(blob, ctypes.POINTER(ctypes.c_ubyte)),
        Persist=_CRED_PERSIST_LOCAL_MACHINE,
        UserName="OreMusicPlayer",
    )
    if not _advapi32().CredWriteW(ctypes.byref(credential), 0):
        raise WindowsCredentialError(
            f"Windows資格情報を保存できませんでした: {ctypes.WinError()}"
        )


def load_credential(target: str) -> str | None:
    _require_windows()
    pointer = ctypes.POINTER(_Credential)()
    if not _advapi32().CredReadW(
        target,
        _CRED_TYPE_GENERIC,
        0,
        ctypes.byref(pointer),
    ):
        error = ctypes.get_last_error()
        if error == _ERROR_NOT_FOUND:
            return None
        raise WindowsCredentialError(
            f"Windows資格情報を読み取れませんでした: {ctypes.WinError(error)}"
        )
    try:
        raw = ctypes.string_at(
            pointer.contents.CredentialBlob,
            pointer.contents.CredentialBlobSize,
        )
        return raw.decode("utf-16-le")
    finally:
        _advapi32().CredFree(pointer)


def delete_credential(target: str) -> None:
    _require_windows()
    if not _advapi32().CredDeleteW(target, _CRED_TYPE_GENERIC, 0):
        error = ctypes.get_last_error()
        if error == _ERROR_NOT_FOUND:
            return
        raise WindowsCredentialError(
            f"Windows資格情報を削除できませんでした: {ctypes.WinError(error)}"
        )


def _require_windows() -> None:
    if sys.platform != "win32":
        raise WindowsCredentialError("Windows資格情報マネージャーは利用できません")


_advapi: ctypes.WinDLL | None = None


def _advapi32() -> ctypes.WinDLL:
    global _advapi
    if _advapi is None:
        _advapi = ctypes.WinDLL("advapi32", use_last_error=True)
        _advapi.CredWriteW.argtypes = [ctypes.POINTER(_Credential), wintypes.DWORD]
        _advapi.CredReadW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.POINTER(ctypes.POINTER(_Credential)),
        ]
        _advapi.CredDeleteW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
        ]
        _advapi.CredFree.argtypes = [ctypes.c_void_p]
        for method in (
            _advapi.CredWriteW,
            _advapi.CredReadW,
            _advapi.CredDeleteW,
        ):
            method.restype = wintypes.BOOL
    return _advapi

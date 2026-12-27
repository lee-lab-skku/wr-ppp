"""User-bound Windows DPAPI storage for the report app's own AI credentials."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import threading

from . import core


_NAMES = ('chatgpt', 'chatgpt_host', 'openai', 'anthropic')
_MAX_RECORD = 1024 * 1024
_LOCK = threading.RLock()
_CRYPTPROTECT_UI_FORBIDDEN = 1


class _Blob(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('data', ctypes.c_void_p)]


def _directory() -> Path:
    local = Path(os.environ.get('LOCALAPPDATA', ''))
    if os.name != 'nt' or not local.is_absolute():
        raise RuntimeError('Windows 사용자 인증 저장소를 찾을 수 없습니다.')
    # The source build stores its normal settings in the checkout. Credentials
    # always use the Windows profile, independent of WR_CONFIG and report paths.
    return local / 'WeeklyReport' / 'credentials'


def root() -> Path:
    """Get an existing directory for cross-process account locks."""
    directory = _directory()
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError:
        raise RuntimeError('AI 인증 저장소 폴더를 만들 수 없습니다.') from None
    return directory


def _path(name: str) -> Path:
    if name not in _NAMES:
        raise RuntimeError('지원하지 않는 AI 인증 정보입니다.')
    return _directory() / (name + '.dpapi')


def _dpapi(name: str, data: bytes, *, decrypt: bool) -> bytes:
    if not data or len(data) > _MAX_RECORD:
        raise ValueError
    crypt = ctypes.WinDLL('crypt32')
    convert = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    blob_ptr = ctypes.POINTER(_Blob)
    convert.argtypes = [blob_ptr, ctypes.c_void_p, blob_ptr, ctypes.c_void_p,
                        ctypes.c_void_p, wintypes.DWORD, blob_ptr]
    convert.restype = wintypes.BOOL
    free = ctypes.WinDLL('kernel32').LocalFree
    free.argtypes = [ctypes.c_void_p]
    free.restype = ctypes.c_void_p
    # Bind the DPAPI integrity check to this app and slot. Moving a valid
    # record to another provider must never make its credentials usable there.
    context = ctypes.create_string_buffer(('WeeklyReport/AI/v1/' + name).encode('ascii'))
    entropy = _Blob(len(context) - 1, ctypes.addressof(context))
    buffer = ctypes.create_string_buffer(data, len(data))
    source = _Blob(len(data), ctypes.addressof(buffer))
    result = _Blob()
    try:
        if not convert(ctypes.byref(source), None, ctypes.byref(entropy), None, None,
                       _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(result)):
            raise OSError
        if not result.data or not 0 < result.size <= _MAX_RECORD:
            raise ValueError
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.memset(source.data, 0, source.size)
        if result.data:
            ctypes.memset(result.data, 0, result.size)
            free(result.data)


def exists(name: str) -> bool:
    """Check for a saved record without decrypting it or prompting the user."""
    return _path(name).is_file()


def read(name: str) -> dict | None:
    path = _path(name)
    try:
        with _LOCK, path.open('rb') as stream:
            encrypted = stream.read(_MAX_RECORD + 1)
    except FileNotFoundError:
        return None
    except OSError:
        raise RuntimeError('AI 인증 저장소를 읽을 수 없습니다. 파일 권한을 확인하세요.') from None
    try:
        record = json.loads(_dpapi(name, encrypted, decrypt=True))
        if not isinstance(record, dict) or record.get('slot') != name or not isinstance(record.get('data'), dict):
            raise ValueError
        return record['data']
    except (OSError, ValueError, RecursionError, ctypes.ArgumentError):
        raise RuntimeError('저장된 AI 인증 정보를 열 수 없습니다. 계정을 다시 연결하세요.') from None


def write(name: str, data: dict) -> None:
    path = _path(name)
    try:
        if not isinstance(data, dict):
            raise ValueError
        payload = json.dumps({'slot': name, 'data': data}, ensure_ascii=False, allow_nan=False).encode('utf-8')
        encrypted = _dpapi(name, payload, decrypt=False)
        with _LOCK:
            core.atomic_write(path, encrypted)
    except (OSError, ValueError, TypeError, RecursionError, ctypes.ArgumentError):
        raise RuntimeError('AI 인증 정보를 Windows 사용자 저장소에 저장할 수 없습니다.') from None


def delete(name: str) -> None:
    path = _path(name)
    try:
        with _LOCK:
            path.unlink(missing_ok=True)
    except OSError:
        raise RuntimeError('이 PC에서 AI 인증 정보를 삭제할 수 없습니다. 파일 권한을 확인하세요.') from None

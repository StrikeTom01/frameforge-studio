"""Windows-user protected backend credential; never exposed by HTTP routes.

DPAPI references: Microsoft CryptProtectData / CryptUnprotectData documentation.
The encrypted file belongs to runtime data, not a source or distribution asset.
"""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import tempfile


def key_path():
    root = Path(os.environ.get('FRAMEFORGE_DATA', str(Path(__file__).resolve().parents[2] / 'data')))
    return root / 'secrets' / 'minimax.dpapi'


def _crypt(data: bytes, decrypt: bool = False) -> bytes:
    if os.name != 'nt':
        raise RuntimeError('Windows protected credentials require Windows')

    class Blob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]

    crypt32 = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    operation = crypt32.CryptUnprotectData if decrypt else crypt32.CryptProtectData
    operation.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                          ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    operation.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    source = Blob(len(data), buffer)
    output = Blob()
    try:
        # UI_FORBIDDEN only: protection is scoped to the current Windows user,
        # not CRYPTPROTECT_LOCAL_MACHINE (which would permit other local users).
        if not operation(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output)):
            raise RuntimeError('Unable to access protected backend credential for this Windows account')
        return ctypes.string_at(output.data, output.size)
    finally:
        ctypes.memset(buffer, 0, len(data))
        if output.data:
            ctypes.memset(output.data, 0, output.size)
            kernel32.LocalFree(output.data)


def save_minimax_key(value: str):
    value = value.strip()
    if not value or value.startswith('{{') or any(c.isspace() for c in value) or len(value) > 8192:
        raise ValueError('A non-placeholder backend credential is required')
    encrypted = _crypt(value.encode('utf-8'))
    path = key_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, suffix='.tmp')
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(encrypted)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def read_minimax_key():
    path = key_path()
    if not path.is_file():
        return ''
    if path.stat().st_size > 65536:
        raise RuntimeError('Protected backend credential file is invalid')
    value = _crypt(path.read_bytes(), decrypt=True).decode('utf-8')
    if not value or value.startswith('{{') or any(c.isspace() for c in value):
        raise RuntimeError('Protected backend credential is invalid')
    return value

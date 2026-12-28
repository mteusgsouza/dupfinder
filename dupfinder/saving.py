"""Grava a imagem cortada mantendo data, permissões e atributos do arquivo original.

A ordem importa: o arquivo novo é escrito inteiro antes de tocar no original, e o original só
troca de nome. Se algo falhar no meio, a imagem continua na pasta.
"""

from __future__ import annotations

import ctypes
import os
import sys
import tempfile
from ctypes import wintypes
from pathlib import Path

from .language import Refused


def free_name(path: Path, label: str) -> Path:
    """foto.png -> "foto - corte.png", ou "foto - corte 2.png" se já existir."""
    number, target = 1, path.with_name(f"{path.stem} - {label}{path.suffix}")
    while target.exists():
        number += 1
        target = path.with_name(f"{path.stem} - {label} {number}{path.suffix}")
    return target


def save_beside(path: str, data: bytes, label: str) -> str:
    """Salva uma cópia ao lado, com a mesma data do original."""
    source = Path(path)
    fresh = _write(source, data)
    try:
        target = free_name(source, label)
        _copy_times(source, fresh)
        os.rename(fresh, target)
    except BaseException:
        fresh.unlink(missing_ok=True)
        raise
    return str(target)


def replace(path: str, data: bytes) -> str:
    """Põe o conteúdo novo no lugar do original e devolve o nome com que o original ficou."""
    source = Path(path)
    fresh = _write(source, data)
    old = free_name(source, "original")
    try:
        _copy_times(source, fresh)
        _swap(source, fresh, old)
    except BaseException:
        fresh.unlink(missing_ok=True)
        raise
    return str(old)


def _write(source: Path, data: bytes) -> Path:
    handle, name = tempfile.mkstemp(".tmp", "~dupfinder", source.parent)
    try:
        with open(handle, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
    except BaseException:
        os.unlink(name)
        raise
    return Path(name)


def _swap(source: Path, fresh: Path, old: Path) -> None:
    if sys.platform == "win32":
        # Mantém data de criação, permissões e atributos, tudo em uma operação só.
        # Chamada direta: win32file.ReplaceFile (pywin32 312) recebe os dois primeiros nomes trocados.
        call = ctypes.WinDLL("kernel32", use_last_error=True).ReplaceFileW
        call.argtypes = [wintypes.LPCWSTR] * 3 + [wintypes.DWORD, wintypes.LPVOID, wintypes.LPVOID]
        call.restype = wintypes.BOOL
        if call(str(source), str(fresh), str(old), 0, None, None):
            return
        if not source.exists() and old.exists():  # parou no meio: volta ao que era
            os.rename(old, source)
            raise Refused("swap_stopped")
        # Pendrives e pastas de rede podem não ter essa operação.
    os.rename(source, old)
    try:
        os.rename(fresh, source)
    except OSError:
        os.rename(old, source)
        raise


def _copy_times(source: Path, target: Path) -> None:
    stat = os.stat(source)
    if sys.platform == "win32":
        import win32con
        import win32file

        handle = win32file.CreateFile(
            str(target), win32con.GENERIC_WRITE, 0, None, win32con.OPEN_EXISTING, 0, None
        )
        try:
            origin = win32file.CreateFile(
                str(source), win32con.GENERIC_READ, win32con.FILE_SHARE_READ, None,
                win32con.OPEN_EXISTING, 0, None,
            )  # fmt: skip
            try:
                created = win32file.GetFileTime(origin)[0]
            finally:
                origin.Close()
            win32file.SetFileTime(handle, created, None, None)
        finally:
            handle.Close()
    os.utime(target, ns=(stat.st_atime_ns, stat.st_mtime_ns))

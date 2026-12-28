"""Tira a imagem da pasta de um jeito que sempre dá para desfazer.

Normalmente ela vai para a Lixeira. Pendrives, cartões e pastas de rede não têm Lixeira, e
nesses o Windows apagaria de vez. Ali a imagem é movida para uma pasta separada.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from send2trash import send2trash

from .engine import QUARANTINE_NAME


def has_recycle_bin(folder: str) -> bool:
    if sys.platform != "win32":
        return True
    import pywintypes
    import win32file

    try:
        volume = win32file.GetVolumePathName(os.path.abspath(folder))
        if win32file.GetDriveType(volume) != win32file.DRIVE_FIXED:
            return False
        guid = win32file.GetVolumeNameForVolumeMountPoint(volume)
    except pywintypes.error:
        return False
    return not _bin_disabled(guid[guid.find("{") : guid.find("}") + 1])


def _bin_disabled(volume_guid: str) -> bool:
    """O usuário pode ter marcado "não mover para a Lixeira" nas propriedades dela."""
    import winreg

    base = r"Software\Microsoft\Windows\CurrentVersion"
    checks = (
        (rf"{base}\Explorer\BitBucket\Volume\{volume_guid}", "NukeOnDelete"),
        (rf"{base}\Policies\Explorer", "NoRecycleFiles"),
    )
    for key, name in checks:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
                if winreg.QueryValueEx(handle, name)[0]:
                    return True
        except OSError:
            continue
    return False


def quarantine(path: str, root: str) -> str:
    source = Path(path)
    target = Path(root) / QUARANTINE_NAME / source.relative_to(root)
    target.parent.mkdir(parents=True, exist_ok=True)
    number = 1
    while target.exists():
        number += 1
        target = target.with_name(f"{source.stem} [{number}]{source.suffix}")
    os.rename(source, target)
    return str(target)


def discard(path: str, root: str, use_bin: bool) -> None:
    if use_bin:
        send2trash(path)
        if os.path.exists(path):
            raise OSError("O Windows não moveu o arquivo")
    else:
        quarantine(path, root)

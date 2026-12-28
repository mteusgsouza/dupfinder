"""Gera dist/DupFinder.exe e dist/LICENSES.txt.

    .venv\\Scripts\\python -m pip install -r exe\\requirements.txt
    .venv\\Scripts\\python exe\\build.py

O .exe leva junto bibliotecas de outras pessoas, algumas em GPL. Por isso, sempre que ele for
distribuído, o LICENSES.txt vai junto.
"""

import importlib.metadata as metadata
import re
import sys
from pathlib import Path

import jpeglib
import PyInstaller.__main__

VERSION = "1.1.0"
HOME = "https://github.com/mteusgsouza/dupfinder"

HERE = Path(__file__).parent
ROOT = HERE.parent
DIST = ROOT / "dist"
BUILD = ROOT / "build"

LIBRARIES = [
    "pillow", "pillow_heif", "numpy", "jpeglib", "send2trash", "pywin32", "pywebview", "pythonnet",
    "clr_loader", "cffi", "pycparser", "bottle", "proxy_tools", "typing_extensions", "pyinstaller",
]  # fmt: skip

LICENSES = """\
DupFinder {version}
{home}

DupFinder's own code is under the MIT license, included right below. DupFinder.exe also contains
Python and the libraries listed after it, each under its own license.

The components that read HEIC (libheif, libde265 and x265) use LGPL 3 and GPL 2. Because of them,
DupFinder.exe as a whole is distributed under the terms of the GPL. The source code is available at
the addresses given in each section. DupFinder's, with the script that builds the .exe, is at {home}

Microsoft's WebView2 SDK is under the license published at
https://www.nuget.org/packages/Microsoft.Web.WebView2/
"""

VERSION_INFO = """\
VSVersionInfo(
  ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}, mask=0x3F, flags=0, OS=0x40004, fileType=1),
  kids=[
    StringFileInfo([StringTable("040904B0", [
      StringStruct("FileDescription", "DupFinder"),
      StringStruct("ProductName", "DupFinder"),
      StringStruct("CompanyName", "mteusgsouza"),
      StringStruct("LegalCopyright", "MIT License. See LICENSES.txt"),
      StringStruct("OriginalFilename", "DupFinder.exe"),
      StringStruct("FileVersion", "{version}"),
      StringStruct("ProductVersion", "{version}"),
    ])]),
    VarFileInfo([VarStruct("Translation", [0x0409, 0x04B0])]),
  ],
)
"""


def main() -> None:
    BUILD.mkdir(exist_ok=True)
    DIST.mkdir(exist_ok=True)
    version_file = BUILD / "version.txt"
    numbers = (*map(int, VERSION.split(".")), 0)
    version_file.write_text(VERSION_INFO.format(version=VERSION, numbers=numbers), "utf-8")
    (DIST / "LICENSES.txt").write_text(licenses(), "utf-8-sig")

    # O jpeglib traz 24 versões da mesma biblioteca e só usa esta.
    jpeg = Path(jpeglib.__file__).parent / "cjpeglib" / "cjpeglib_6b.pyd"
    PyInstaller.__main__.run([
        str(HERE / "start.py"),
        "--name=DupFinder", "--onefile", "--windowed", "--noconfirm", "--log-level=WARN",
        f"--icon={HERE / 'DupFinder.ico'}",
        f"--version-file={version_file}",
        f"--paths={ROOT}",
        f"--add-data={ROOT / 'dupfinder' / 'web'};dupfinder/web",
        f"--add-binary={jpeg};jpeglib/cjpeglib",
        "--hidden-import=win32timezone",
        "--exclude-module=tkinter", "--exclude-module=setuptools", "--exclude-module=wheel",
        f"--distpath={DIST}", f"--workpath={BUILD}", f"--specpath={BUILD}",
    ])  # fmt: skip
    size = (DIST / "DupFinder.exe").stat().st_size / 1024**2
    print(f"Done: {DIST / 'DupFinder.exe'} ({size:.0f} MB)")


def licenses() -> str:
    parts = [
        LICENSES.format(version=VERSION, home=HOME),
        _part("DupFinder", (ROOT / "LICENSE").read_text("utf-8")),
        _part("Python " + sys.version.split()[0], Path(sys.base_prefix, "LICENSE.txt").read_text("utf-8")),
    ]
    for name in LIBRARIES:
        package = metadata.distribution(name)
        about = package.metadata
        links = [link.split(", ", 1)[1] for link in about.get_all("Project-URL") or []]
        home = about.get("Home-page") or next(iter(links), "")
        texts = [
            file.read_text("utf-8")
            for file in package.files or []
            if ".dist-info" in str(file) and re.search(r"licen|copying", file.name, re.IGNORECASE)
        ]
        kind = about.get("License-Expression") or about.get("License") or ""
        body = "\n\n".join([home, *dict.fromkeys(texts)] if texts else [home, f"License: {kind}"])
        parts.append(_part(f"{about['Name']} {package.version}", body))
    for file in sorted((HERE / "licenses").glob("*.txt")):
        parts.append(_part(file.stem.upper(), file.read_text("utf-8")))
    return "\n\n".join(parts)


def _part(title: str, body: str) -> str:
    return f"{'=' * 78}\n{title}\n{'=' * 78}\n\n{body.strip()}\n"


if __name__ == "__main__":
    main()

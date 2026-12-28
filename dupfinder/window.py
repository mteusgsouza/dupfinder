"""O DupFinder em uma janela própria, sem navegador nem janela preta. É o que o .exe abre."""

from __future__ import annotations

import argparse
import ctypes
import os
import sys
import threading
import webbrowser
import winreg
from pathlib import Path

import webview
from webview.platforms import winforms

from .language import system_language
from .server import create_server, history_path

WEBVIEW2 = "https://developer.microsoft.com/microsoft-edge/webview2/"
SIZE = (1280, 860)
SMALLEST = (720, 560)
NO_WEBVIEW2 = {
    "pt": "Falta o WebView2, um componente gratuito da Microsoft que mostra a janela do DupFinder.\n\n"
    "Abrir a página para instalar?",
    "en": "WebView2 is missing. It is a free Microsoft component that DupFinder needs to show its window.\n\n"
    "Open the download page?",
}
TABLE = {"dark": "#151719", "light": "#eceeef"}  # --table do style.css: evita um clarão ao abrir


def main() -> None:
    parser = argparse.ArgumentParser(prog="DupFinder", description="Finds duplicate images.")
    parser.add_argument("--history", type=Path, help="running total file")
    options = parser.parse_args()

    if winforms.renderer != "edgechromium":
        return _ask_for_webview2()
    if getattr(sys, "frozen", False):
        # Sem isto, os programas abertos por aqui procurariam bibliotecas dentro do .exe.
        ctypes.windll.kernel32.SetDllDirectoryW(None)

    def pick(start: str, language: str) -> str:
        folder = start if os.path.isdir(start) else ""
        chosen = window.create_file_dialog(webview.FileDialog.FOLDER, directory=folder)
        return chosen[0] if chosen else ""

    server = create_server(0, options.history or history_path(), pick)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    screen = webview.screens[0]
    window = webview.create_window(
        "DupFinder",
        f"http://127.0.0.1:{server.server_port}/",
        width=min(SIZE[0], round(screen.width * 0.92)),
        height=min(SIZE[1], round(screen.height * 0.88)),
        min_size=SMALLEST,
        background_color=TABLE[_theme()],
        text_select=True,
        zoomable=True,
    )
    webview.start(gui="edgechromium")  # só volta quando a janela fecha
    server.app.close()


def _theme() -> str:
    try:
        key = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
            return "light" if winreg.QueryValueEx(handle, "AppsUseLightTheme")[0] else "dark"
    except OSError:
        return "light"


def _ask_for_webview2() -> None:
    """O Windows 11 já vem com ele. Em alguns Windows 10, falta instalar."""
    text = NO_WEBVIEW2[system_language()]
    yes_no, information, yes = 0x4, 0x40, 6
    if ctypes.windll.user32.MessageBoxW(None, text, "DupFinder", yes_no | information) == yes:
        webbrowser.open(WEBVIEW2)


if __name__ == "__main__":
    main()

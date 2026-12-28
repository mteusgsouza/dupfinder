"""Idioma do app. Os textos da tela ficam em web/texts.js.

O Python não escreve frases para a tela: manda um código e os dados, e a tela traduz.
"""

from __future__ import annotations

import ctypes
import json
import os
import sys
from pathlib import Path

LANGUAGES = ("pt", "en")
PORTUGUESE = 0x16  # número do idioma no Windows, sem o país


def message(code: str, **data) -> dict:
    return {"code": code, **data}


class Problem(Exception):
    """Erro que a tela sabe explicar."""

    def __init__(self, code: str, **data) -> None:
        super().__init__(code)
        self.message = message(code, **data)


class Refused(Problem, OSError):
    """O Windows não fez o que foi pedido com o arquivo."""


def explain(error: BaseException) -> dict:
    if isinstance(error, Problem):
        return error.message
    text = getattr(error, "strerror", None) or str(error)
    return message("system", text=text) if text else message("unknown")


def system_language() -> str:
    if sys.platform == "win32":
        portuguese = ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == PORTUGUESE
    else:
        portuguese = os.environ.get("LANG", "").startswith("pt")
    return "pt" if portuguese else "en"


class Settings:
    """A escolha da pessoa vale para as próximas vezes. Sem escolha, segue o Windows."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self.language = system_language()
        try:
            saved = json.loads(path.read_text("utf-8"))["language"] if path else None
        except (OSError, ValueError, KeyError, TypeError):
            saved = None
        if saved in LANGUAGES:
            self.language = saved

    def set_language(self, language: str) -> None:
        self.language = language
        if self.path:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(json.dumps({"language": language}), "utf-8")
            except OSError:
                pass  # vale até fechar

"""Abre a janela de escolher pasta do Windows e imprime o caminho escolhido.

Roda em um processo separado porque o tkinter não convive bem com as threads do servidor.
"""

import ctypes
import sys
import tkinter
from tkinter import filedialog

if sys.platform == "win32":
    ctypes.windll.shcore.SetProcessDpiAwareness(1)

window = tkinter.Tk()
window.withdraw()
window.attributes("-topmost", True)
print(
    filedialog.askdirectory(
        parent=window,
        title="Escolha a pasta com as imagens",
        initialdir=sys.argv[1] if len(sys.argv) > 1 else None,
        mustexist=True,
    ),
    end="",
)

import argparse
import threading
import webbrowser
from pathlib import Path

from .server import create_server, history_path

TEXTS = {
    "pt": ("DupFinder aberto em", "Deixe esta janela aberta enquanto usa. Para encerrar, feche-a."),
    "en": ("DupFinder is open at", "Keep this window open while you use it. Close it to quit."),
}


def main() -> None:
    parser = argparse.ArgumentParser(prog="dupfinder", description="Finds duplicate images.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true", help="don't open the browser")
    parser.add_argument("--history", type=Path, help="running total file")
    options = parser.parse_args()

    server = create_server(options.port, options.history or history_path())
    address = f"http://127.0.0.1:{server.server_port}/"
    opened, keep = TEXTS[server.app.settings.language]
    print(f"{opened} {address}\n{keep}", flush=True)
    if not options.no_browser:
        threading.Timer(0.3, webbrowser.open, [address]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

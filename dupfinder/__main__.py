import argparse
import threading
import webbrowser
from pathlib import Path

from .server import create_server

HISTORY = Path(__file__).parent.parent / "historico.json"


def main() -> None:
    parser = argparse.ArgumentParser(prog="dupfinder", description="Acha imagens repetidas.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true", help="não abre o navegador")
    parser.add_argument("--history", type=Path, default=HISTORY, help="arquivo do contador")
    options = parser.parse_args()

    server = create_server(options.port, options.history)
    address = f"http://127.0.0.1:{server.server_port}/"
    print(f"DupFinder aberto em {address}")
    print("Deixe esta janela aberta enquanto usa. Para encerrar, feche-a.", flush=True)
    if not options.no_browser:
        threading.Timer(0.3, webbrowser.open, [address]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

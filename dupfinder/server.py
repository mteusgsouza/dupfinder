"""Servidor local: entrega a página e executa o que ela pede. Só atende este computador."""

from __future__ import annotations

import io
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from queue import Empty, SimpleQueue
from typing import Callable

from PIL import Image, ImageOps

from . import crop, saving, trash
from .engine import LEVELS, QUARANTINE, Group, Library, Match, Photo
from .language import LANGUAGES, Problem, Refused, Settings, explain, message

WEB = Path(__file__).parent / "web"
BROWSER_FORMATS = {
    "JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp",
    "GIF": "image/gif", "AVIF": "image/avif",
}  # fmt: skip
CROP_LABEL = {"pt": "corte", "en": "crop"}  # "foto - corte.png"


class UserError(Problem):
    """O pedido não pode ser atendido agora, e a tela explica por quê."""


def history_path() -> Path:
    """Fora da pasta do programa: o .exe e o .bat somam no mesmo total, e atualizar não zera."""
    local = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
    path = Path(local, "DupFinder", "historico.json")
    old = Path(__file__).parent.parent / "historico.json"  # onde ficava antes
    if old.exists() and not path.exists():
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(old, path)
        except OSError:
            return old
    return path


class History:
    """Quanto já foi para a Lixeira, somando todas as vezes que o app foi usado."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self.count = self.bytes = 0
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text("utf-8")) if self.path else {}
            self.count, self.bytes = int(data["count"]), int(data["bytes"])
        except (OSError, ValueError, KeyError, TypeError):
            pass  # ainda não existe ou foi editado à mão: segue com o que já tem

    def add(self, size: int) -> None:
        self._load()  # outro DupFinder aberto pode ter somado também
        self.count += 1
        self.bytes += size
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fresh = self.path.with_suffix(".tmp")
            fresh.write_text(json.dumps({"count": self.count, "bytes": self.bytes}), "utf-8")
            os.replace(fresh, self.path)


class Thumbs:
    """Miniaturas prontas na memória, para a lista não engasgar ao rolar (HEIC leva 0,3 s)."""

    LIMIT = 4000  # cerca de 15 KB cada
    AHEAD = 1500
    WORKERS = 4

    def __init__(self, read: Callable[[Photo], bytes]) -> None:
        self._read = read
        self._ready: OrderedDict[str, bytes] = OrderedDict()
        self._lock = threading.Lock()
        self._turn = 0

    def get(self, photo: Photo) -> bytes:
        with self._lock:
            if photo.sha in self._ready:
                self._ready.move_to_end(photo.sha)
                return self._ready[photo.sha]
        body = _as_jpeg(self._read(photo), 480, 82)
        with self._lock:
            self._ready[photo.sha] = body
            while len(self._ready) > self.LIMIT:
                self._ready.popitem(last=False)
        return body

    def prepare(self, groups: list[Group]) -> None:
        """Adianta as primeiras da lista. Uma lista nova interrompe o adiantamento da antiga."""
        self._turn += 1
        turn = self._turn
        waiting: SimpleQueue[Photo] = SimpleQueue()
        photos = [p for g in groups for p in (g.keeper, *(m.photo for m in g.matches))]
        for photo in photos[: self.AHEAD]:
            waiting.put(photo)

        def work() -> None:
            while turn == self._turn:
                try:
                    self.get(waiting.get_nowait())
                except Empty:
                    return
                except Exception:
                    continue  # quem pedir esta miniatura recebe o erro

        for _ in range(self.WORKERS):
            threading.Thread(target=work, daemon=True).start()


class App:
    def __init__(self, history: Path | None = None) -> None:
        self.lock = threading.RLock()
        self.history = History(history)
        self.settings = Settings(history and history.with_name("config.json"))
        # O Windows não remove um arquivo aberto: ler para exibir e remover nunca coincidem.
        self.disk = threading.Lock()
        self.thumbs = Thumbs(self.read)
        self.library = Library()
        self.cancel = threading.Event()
        self.phase = "inicio"  # inicio, lendo, conferindo, pronto, apagando
        self.done = self.total = 0
        self.root = ""
        self.level = "muito"
        self.scan_id = 0
        self.photos: dict[int, Photo] = {}
        self.ids: dict[str, int] = {}
        self.groups: list[Group] = []
        self.failures: list[tuple[str, str]] = []
        self.use_bin = True
        self.error: dict | None = None
        self.removal: dict | None = None
        self.outside: set[int] = set()  # abertas em outro programa: podem voltar mudadas

    # -------------------------------------------------------- consultas

    @property
    def separate(self) -> str:
        """Pasta que faz o papel da Lixeira nos discos que não têm uma."""
        return QUARANTINE[self.settings.language]

    def state(self) -> dict:
        with self.lock:
            return {
                "phase": self.phase,
                "done": self.done,
                "total": self.total,
                "root": self.root,
                "level": self.level,
                "scan": self.scan_id,
                "photos": len(self.photos),
                "useBin": self.use_bin,
                "separate": self.separate,
                "language": self.settings.language,
                "error": self.error,
                "removal": self.removal,
                "sent": {"count": self.history.count, "bytes": self.history.bytes},
                "failures": [
                    {"path": os.path.relpath(path, self.root), "why": why}
                    for path, why in self.failures
                ],
            }

    def groups_json(self) -> dict:
        with self.lock:
            return {
                "scan": self.scan_id,
                "level": self.level,
                "groups": [
                    [self._photo_json(g.keeper, "fica", g.keeper_reason)]
                    + [
                        self._photo_json(m.photo, m.kind, m.reason)
                        | ({} if m.source is g.keeper else {"copyOf": os.path.basename(m.source.path)})
                        for m in g.matches
                    ]
                    for g in self.groups
                ],
            }

    def _photo_json(self, photo: Photo, kind: str, reason: dict) -> dict:
        folder, name = os.path.split(os.path.relpath(photo.path, self.root))
        return {
            "id": self.ids[photo.path],
            "version": photo.sha[:12],
            "name": name,
            "folder": folder,
            "size": photo.size,
            "width": photo.width,
            "height": photo.height,
            "format": photo.format,
            "date": photo.mtime_ns // 1_000_000,
            "kind": kind,
            "reason": reason,
        }

    def photo(self, scan: int, photo_id: int) -> Photo | None:
        with self.lock:
            return self.photos.get(photo_id) if scan == self.scan_id else None

    def read(self, photo: Photo) -> bytes:
        with self.disk:
            return Path(photo.path).read_bytes()

    # -------------------------------------------------------- ações

    def start_scan(self, root: str, recursive: bool) -> None:
        root = root.strip().strip('"')
        if not root:
            raise UserError("no_folder")
        root = os.path.abspath(root)
        if not os.path.isdir(root):
            raise UserError("folder_missing", path=root)
        with self.lock:
            self._require_free()
            self.phase, self.done, self.total = "lendo", 0, 0
            self.root, self.error, self.removal = root, None, None
            self.photos, self.ids, self.groups, self.failures = {}, {}, [], []
            self.outside.clear()
            self.cancel.clear()
        threading.Thread(target=self._scan, args=(root, recursive), daemon=True).start()

    def _scan(self, root: str, recursive: bool) -> None:
        def progress(done: int, total: int) -> None:
            self.done, self.total = done, total

        try:
            photos, failures = self.library.scan(root, recursive, progress, self.cancel)
            if not self.cancel.is_set():
                self.phase, self.done, self.total = "conferindo", 0, 0
            groups = self.library.group(photos, self.level, progress, self.cancel)
            use_bin = trash.has_recycle_bin(root)
        except Exception as error:
            with self.lock:
                self.phase, self.error = "inicio", message("scan_stopped", why=explain(error))
            return
        with self.lock:
            if self.cancel.is_set():
                self.phase = "inicio"
                return
            self.scan_id = time.time_ns() // 1_000_000
            self.photos = dict(enumerate(photos))
            self.ids = {photo.path: number for number, photo in self.photos.items()}
            self.groups, self.failures, self.use_bin = groups, failures, use_bin
            self.phase = "pronto"
        self.thumbs.prepare(groups)

    def set_language(self, language: str) -> None:
        if language not in LANGUAGES:
            raise UserError("bad_request")
        with self.lock:
            self._require_free()
            self.settings.set_language(language)

    def set_level(self, level: str) -> None:
        if level not in LEVELS:
            raise UserError("bad_request")
        with self.lock:
            self._require_free()
            self.level = level
            self.groups = self.library.group(list(self.photos.values()), level)
            self.thumbs.prepare(self.groups)

    def start_removal(self, scan: int, ids: list[int]) -> None:
        with self.lock:
            self._require_free()
            if scan != self.scan_id:
                raise UserError("list_changed")
            chosen = set(ids)
            shown = {
                self.ids[p.path] for g in self.groups for p in [g.keeper, *(m.photo for m in g.matches)]
            }
            if not chosen or not chosen <= shown:
                raise UserError("list_changed")
            self.phase, self.done, self.total = "apagando", 0, len(chosen)
            self.removal = None
        threading.Thread(target=self._remove, args=(chosen,), daemon=True).start()

    def _remove(self, chosen: set[int]) -> None:
        removed: list[int] = []
        problems: list[dict] = []
        freed = 0
        for group in self.groups:
            members = [group.keeper, *(m.photo for m in group.matches)]
            marked = [p for p in members if self.ids[p.path] in chosen]
            staying = [p for p in members if self.ids[p.path] not in chosen]
            original = {m.photo.path: m.source for m in group.matches if m.kind != "parecida"}
            for photo in marked:
                source = original.get(photo.path, photo)
                twins = [p for p in staying if original.get(p.path, p) is source]
                try:
                    # Se a que ficaria sumiu depois da leitura, apagar esta perderia a imagem.
                    if staying and not any(_unchanged(p) for p in twins or staying):
                        raise Refused("keeper_gone")
                    if not _unchanged(photo):
                        raise Refused("changed_after_scan")
                    with self.disk:
                        trash.discard(photo.path, self.root, self.use_bin, self.separate)
                        if self.use_bin:
                            self._remember(photo.size)
                    removed.append(self.ids[photo.path])
                    freed += photo.size
                except Exception as error:
                    name = os.path.relpath(photo.path, self.root)
                    problems.append({"path": name, "why": explain(error)})
                self.done += 1
        with self.lock:
            for number in removed:
                del self.ids[self.photos.pop(number).path]
            try:
                self.groups = self.library.group(list(self.photos.values()), self.level)
            finally:
                self.removal = {"count": len(removed), "freed": freed, "problems": problems}
                self.phase = "pronto"

    # -------------------------------------------------------- edição

    def _current(self, scan: int, photo_id: int) -> Photo:
        photo = self.photo(scan, photo_id)
        if photo is None:
            raise UserError("list_changed_open")
        if not _unchanged(photo):
            raise UserError("file_changed")
        return photo

    def crop_rules(self, scan: int, photo_id: int) -> dict:
        photo = self._current(scan, photo_id)
        try:
            grid = crop.grid(self.read(photo))
        except crop.CannotCrop as error:
            raise UserError(**error.message) from None
        return {"x": grid.x, "y": grid.y, "xEnd": grid.x_end, "yEnd": grid.y_end, "smallest": crop.SMALLEST}

    def crop(self, scan: int, photo_id: int, box: crop.Box, replace: bool) -> dict:
        with self.lock:
            self._require_free()
            photo = self._current(scan, photo_id)
            left = ""
            try:
                data = crop.crop(self.read(photo), box)
                with self.disk:
                    if not replace:
                        path = saving.save_beside(photo.path, data, CROP_LABEL[self.settings.language])
                    else:
                        path, old = photo.path, saving.replace(photo.path, data)
                        try:
                            trash.discard(old, self.root, self.use_bin, self.separate)
                        except Exception:
                            left = os.path.basename(old)  # nada se perdeu: só não saiu da pasta
            except crop.CannotCrop as error:
                raise UserError(**error.message) from None
            except OSError as error:
                raise UserError("crop_not_saved", why=explain(error)) from None
            fresh = self.library.reread(path)
            if replace:
                self._swap(photo_id, fresh, message("cropped_now"))
            else:
                photo_id = self._add_beside(photo, fresh)
            return {"id": photo_id, "name": os.path.basename(path), "left": left}

    def open_outside(self, scan: int, photo_id: int) -> None:
        photo = self._current(scan, photo_id)
        try:
            try:
                os.startfile(photo.path, "edit")
            except OSError:  # a maioria dos PCs não tem um editor registrado para isso
                os.startfile(photo.path)
        except OSError:
            raise UserError("no_default_app") from None
        self.outside.add(photo_id)

    def refresh(self, scan: int) -> list[int]:
        """Relê as imagens abertas em outro programa que voltaram diferentes."""
        with self.lock:
            changed: list[int] = []
            if scan != self.scan_id or self.phase != "pronto":
                return changed
            for photo_id in list(self.outside):
                photo = self.photos.get(photo_id)
                if photo is None:
                    self.outside.discard(photo_id)
                elif os.path.exists(photo.path) and not _unchanged(photo):
                    try:
                        fresh = self.library.reread(photo.path)
                    except Exception:
                        continue  # o outro programa ainda está gravando
                    self._swap(photo_id, fresh, message("edited_now"))
                    changed.append(photo_id)
            return changed

    def _swap(self, photo_id: int, fresh: Photo, reason: dict) -> None:
        """Troca a imagem no lugar dela. Depois de editada, ninguém mais é cópia comprovada dela."""
        old = self.photos[photo_id]
        self.photos[photo_id] = fresh
        for group in self.groups:
            if group.keeper is old:
                group.keeper, group.keeper_reason = fresh, reason
            for match in group.matches:
                if match.photo is old:
                    match.photo, match.reason = fresh, reason
                elif match.source is old and match.kind != "parecida":
                    match.reason = message("was_same")
                elif match.source is not old:
                    continue
                match.kind, match.source = "parecida", group.keeper

    def _add_beside(self, photo: Photo, fresh: Photo) -> int:
        photo_id = max(self.photos) + 1
        self.photos[photo_id] = fresh
        self.ids[fresh.path] = photo_id
        for group in self.groups:
            shown = [group.keeper.path, *(m.photo.path for m in group.matches)]
            if photo.path in shown:
                reason = message("crop_of", name=os.path.basename(photo.path))
                group.matches.insert(shown.index(photo.path), Match(fresh, "parecida", reason, group.keeper))
                break
        return photo_id

    def _remember(self, size: int) -> None:
        try:
            self.history.add(size)
        except OSError:
            pass  # o contador é só informativo: não pode virar erro de remoção

    def close(self) -> None:
        """Para o que estiver em andamento sem deixar nenhum arquivo pela metade."""
        self.cancel.set()
        self.disk.acquire()  # espera o arquivo atual e não deixa começar outro

    def _require_free(self) -> None:
        if self.phase in ("lendo", "conferindo", "apagando"):
            raise UserError("busy")


def _unchanged(photo: Photo) -> bool:
    try:
        stat = os.stat(photo.path)
    except OSError:
        return False
    return (stat.st_size, stat.st_mtime_ns) == (photo.size, photo.mtime_ns)


def _pick_folder(start: str, language: str) -> str:
    result = subprocess.run(
        [sys.executable, "-X", "utf8", str(Path(__file__).with_name("pick_folder.py")), start, language],
        capture_output=True,
        encoding="utf-8",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode:
        raise UserError("picker_failed")
    return os.path.normpath(result.stdout) if result.stdout else ""


def _as_jpeg(data: bytes, limit: int, quality: int) -> bytes:
    with Image.open(io.BytesIO(data)) as image:
        image.draft("RGB", (limit, limit))
        image = ImageOps.exif_transpose(image)
        image.thumbnail((limit, limit))
        if image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info:
            rgba = image.convert("RGBA")
            image = Image.alpha_composite(Image.new("RGBA", rgba.size, (200, 200, 200, 255)), rgba)
        output = io.BytesIO()
        image.convert("RGB").save(output, "JPEG", quality=quality)
        return output.getvalue()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    app: App
    pick: Callable[[str, str], str]

    def log_message(self, *args) -> None:
        pass

    def _allowed(self) -> bool:
        # Barra sites que apontem um domínio próprio para 127.0.0.1 (DNS rebinding).
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
        return host in ("127.0.0.1", "localhost")

    def _send(self, status: int, body: bytes, kind: str, cache: str = "no-store") -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data, status: int = 200) -> None:
        self._send(status, json.dumps(data).encode(), "application/json")

    def do_GET(self) -> None:
        if not self._allowed():
            return self._json({"error": message("denied")}, 403)
        path = self.path.split("?", 1)[0]
        if path == "/api/state":
            return self._json(self.app.state())
        if path == "/api/groups":
            return self._json(self.app.groups_json())
        if found := re.fullmatch(r"/(mini|foto)/(\d+)/(\d+)", path):
            return self._image(found[1], int(found[2]), int(found[3]))
        name = "index.html" if path == "/" else path.lstrip("/")
        if name in ("index.html", "style.css", "texts.js", "app.js"):
            kind = mimetypes.guess_type(name)[0] or "text/plain"
            kind = "text/javascript" if name.endswith(".js") else kind
            return self._send(200, (WEB / name).read_bytes(), f"{kind}; charset=utf-8")
        self._json({"error": message("not_found")}, 404)

    def _image(self, size: str, scan: int, photo_id: int) -> None:
        photo = self.app.photo(scan, photo_id)
        if photo is None:
            return self._json({"error": message("not_found")}, 404)
        try:
            if size == "mini":
                body, kind = self.app.thumbs.get(photo), "image/jpeg"
            elif photo.format in BROWSER_FORMATS:
                body, kind = self.app.read(photo), BROWSER_FORMATS[photo.format]
            else:
                body, kind = _as_jpeg(self.app.read(photo), 2400, 92), "image/jpeg"
        except Exception:
            return self._json({"error": message("unreadable")}, 410)
        self._send(200, body, kind, "private, max-age=86400")

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if 0 < length < 5_000_000 else b"{}"
        # Outros sites não conseguem mandar este cabeçalho sem permissão do servidor.
        if not self._allowed() or self.headers.get("X-DupFinder") != "1":
            return self._json({"error": message("denied")}, 403)
        try:
            data = json.loads(raw)
            match self.path:
                case "/api/pick":
                    return self._json({"path": self.pick(str(data.get("start", "")), self.app.settings.language)})
                case "/api/scan":
                    self.app.start_scan(str(data["root"]), bool(data.get("recursive", True)))
                case "/api/cancel":
                    self.app.cancel.set()
                case "/api/language":
                    self.app.set_language(str(data["language"]))
                case "/api/level":
                    self.app.set_level(str(data["level"]))
                case "/api/remove":
                    self.app.start_removal(int(data["scan"]), [int(i) for i in data["ids"]])
                case "/api/reveal":
                    photo = self.app.photo(int(data["scan"]), int(data["id"]))
                    if photo is None or not os.path.exists(photo.path):
                        raise UserError("file_gone")
                    subprocess.Popen(f'explorer /select,"{photo.path}"')
                case "/api/crop-rules":
                    return self._json(self.app.crop_rules(int(data["scan"]), int(data["id"])))
                case "/api/crop":
                    left, top, right, bottom = (int(n) for n in data["box"])
                    box = left, top, right, bottom
                    return self._json(
                        self.app.crop(int(data["scan"]), int(data["id"]), box, data["replace"] is True)
                    )
                case "/api/open":
                    self.app.open_outside(int(data["scan"]), int(data["id"]))
                case "/api/refresh":
                    return self._json({"changed": self.app.refresh(int(data["scan"]))})
                case _:
                    return self._json({"error": message("not_found")}, 404)
            self._json(self.app.state())
        except UserError as error:
            self._json({"error": error.message}, 409)
        except (KeyError, TypeError, ValueError, AttributeError):
            self._json({"error": message("bad_request")}, 400)


class Server(ThreadingHTTPServer):
    app: App
    daemon_threads = True
    # No Windows, True deixaria dois DupFinder abertos dividirem a mesma porta.
    allow_reuse_address = os.name != "nt"

    def handle_error(self, request, client_address) -> None:
        if not isinstance(sys.exc_info()[1], ConnectionError):  # o navegador desistiu da imagem
            super().handle_error(request, client_address)


def create_server(
    port: int, history: Path | None = None, pick: Callable[[str, str], str] = _pick_folder
) -> Server:
    app = App(history)
    handler = type("BoundHandler", (Handler,), {"app": app, "pick": staticmethod(pick)})
    try:
        server = Server(("127.0.0.1", port), handler)
    except OSError:
        server = Server(("127.0.0.1", 0), handler)
    server.app = app
    return server

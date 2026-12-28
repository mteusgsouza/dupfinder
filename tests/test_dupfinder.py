"""Rode com: .venv\\Scripts\\python -m unittest

Nada aqui usa a Lixeira de verdade: a remoção é testada com a pasta separada.
"""

import ast
import json
import os
import random
import re
import shutil
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from dupfinder import engine, server
from dupfinder import scene as scenes
from dupfinder.engine import QUARANTINE, Library, find_images, looks_like_copy


def scene(seed: int, size=(1200, 800)) -> Image.Image:
    """Uma "foto" inventada: formas suaves de cores variadas."""
    rng = random.Random(seed)
    image = Image.new("RGB", size, tuple(rng.randint(40, 215) for _ in range(3)))
    draw = ImageDraw.Draw(image)
    for _ in range(28):
        x, y = rng.randint(-100, size[0]), rng.randint(-100, size[1])
        w, h = rng.randint(80, 420), rng.randint(80, 420)
        shape = rng.choice((draw.ellipse, draw.rectangle))
        shape((x, y, x + w, y + h), fill=tuple(rng.randint(0, 255) for _ in range(3)))
    return image.filter(ImageFilter.GaussianBlur(3))


def receipt(name: str, value: str) -> Image.Image:
    image = Image.new("RGB", (1080, 2000), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 1080, 240), fill="#7a1fa2")
    lines = ["Comprovante de Pix", "Valor", value, "Para", name, "Banco Exemplo"]
    for row, text in enumerate(lines):
        color = "white" if row == 0 else "black"
        draw.text((60, 90 + row * 230), text, font=ImageFont.load_default(64), fill=color)
    return image


class FolderTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()

    def groups(self, level="muito"):
        library = Library()
        photos, self.failures = library.scan(str(self.root))
        return [
            (Path(g.keeper.path).name, {Path(m.photo.path).name: m.kind for m in g.matches})
            for g in library.group(photos, level)
        ]


class EngineTest(FolderTest):
    def test_finds_every_kind_of_copy_and_keeps_the_best(self):
        photo = scene(1)
        photo.save(self.root / "foto.jpg", quality=95)
        shutil.copy2(self.root / "foto.jpg", self.root / "foto (1).jpg")
        photo.save(self.root / "zap.jpg", quality=40)
        photo.resize((600, 400)).save(self.root / "menor.webp", quality=80)
        exif = Image.Exif()
        exif[0x0112] = 6
        photo.rotate(90, expand=True).save(self.root / "deitada.jpg", quality=70, exif=exif)
        for seed in range(2, 8):
            scene(seed).save(self.root / f"outra{seed}.jpg")
        expected = {
            "foto (1).jpg": "identica", "zap.jpg": "mesma",
            "menor.webp": "mesma", "deitada.jpg": "mesma",
        }  # fmt: skip
        for level in engine.LEVELS:
            with self.subTest(level):
                self.assertEqual(self.groups(level), [("foto.jpg", expected)])

    def test_different_receipts_are_never_called_copies(self):
        people = [("Ana Souza", "R$ 150,00"), ("Bruno Lima", "R$ 982,40"), ("Ana Souza", "R$ 750,00")]
        for number, person in enumerate(people):
            receipt(*person).save(self.root / f"pix{number}.png")
        self.assertEqual(self.groups("copias"), [])
        for _, matches in self.groups("parecidas"):
            self.assertEqual(set(matches.values()), {"parecida"})

    def test_copy_points_to_its_own_original_inside_a_similar_group(self):
        for number, name in enumerate(("Ana Souza", "Ana Sousa")):
            image = receipt(name, "R$ 150,00")
            image.save(self.root / f"pix{number}.png")
            image.resize((540, 1000)).save(self.root / f"pix{number}-menor.jpg", quality=80)
        library = Library()
        photos, _ = library.scan(str(self.root))
        (group,) = library.group(photos, "parecidas")
        found = {
            Path(m.photo.path).name: (m.kind, Path(m.source.path).stem)
            for m in group.matches
        }
        for number in (0, 1):
            self.assertEqual(found[f"pix{number}-menor.jpg"], ("mesma", f"pix{number}"))

    def test_slightly_moved_photo_is_similar_but_not_a_copy(self):
        big = scene(3, (1300, 900))
        big.crop((0, 0, 1200, 800)).save(self.root / "a.jpg", quality=95)
        big.crop((30, 20, 1230, 820)).save(self.root / "b.jpg", quality=95)
        self.assertEqual(self.groups("copias"), [])
        ((_, matches),) = self.groups("parecidas")
        self.assertEqual(list(matches.values()), ["parecida"])

    def test_keeps_the_sharper_print_even_when_its_file_is_smaller(self):
        sharp = scene(4)
        ImageDraw.Draw(sharp).text((300, 300), "Texto nitido", font=ImageFont.load_default(90))
        noise = Image.effect_noise(sharp.size, 6).convert("RGB")
        soft = Image.blend(sharp.filter(ImageFilter.GaussianBlur(2)), noise, 0.02)
        sharp.save(self.root / "nitida.png")
        soft.save(self.root / "borrada.png")
        small, large = ((self.root / name).stat().st_size for name in ("nitida.png", "borrada.png"))
        self.assertLess(small, large)
        self.assertEqual(self.groups("copias"), [("nitida.png", {"borrada.png": "mesma"})])

    def save_at(self, image: Image.Image, name: str, second: float):
        image.save(self.root / name)
        os.utime(self.root / name, (1_700_000_000 + second,) * 2)

    def test_same_stream_layout_does_not_join_different_moments(self):
        """Cenário fixo em todas; só o quadro do meio muda. Cada momento tem dois prints seguidos."""
        room = scene(50, (1280, 720))
        for moment in range(14):
            for shot in range(2):
                image = room.copy()
                image.paste(scene(100 + moment, (420, 420)), (400 + 12 * shot, 200))
                self.save_at(image, f"m{moment:02}-{shot}.png", moment * 600 + shot)
        for level in ("muito", "parecidas"):
            with self.subTest(level):
                found = sorted(sorted([keeper, *others]) for keeper, others in self.groups(level))
                expected = [[f"m{m:02}-0.png", f"m{m:02}-1.png"] for m in range(14)]
                self.assertEqual(found, expected)

    def test_shots_taken_in_sequence_get_a_looser_limit(self):
        room = scene(50, (1280, 720))
        other = room.copy()
        other.paste(scene(7, (500, 400)), (380, 160))
        self.save_at(room, "a.png", 0)
        self.save_at(other, "b.png", 2)
        self.assertEqual(len(self.groups("muito")), 1)
        self.save_at(other, "b.png", 3600)
        self.assertEqual(self.groups("muito"), [])

    def test_files_copied_in_bulk_do_not_count_as_a_sequence(self):
        for number in range(30):
            self.save_at(scene(number, (300, 200)), f"{number}.png", number * 0.1)
        photos, _ = Library().scan(str(self.root))
        pairs = scenes.near_pairs(photos, aspect=0.05, seconds=5.0)
        self.assertTrue(pairs.a.size)
        self.assertTrue((pairs.seconds > 1e9).all())

    def test_two_monitor_print_matches_the_single_screen(self):
        screen = scene(5, (960, 540))
        both = Image.new("RGB", (1920, 540))
        both.paste(scene(6, (960, 540)), (0, 0))
        both.paste(screen, (960, 0))
        self.save_at(both, "dois.png", 0)
        self.save_at(screen, "um.png", 9000)
        self.assertEqual(self.groups("copias"), [])
        self.assertEqual(self.groups("muito"), [("dois.png", {"um.png": "parecida"})])
        self.save_at(Image.new("RGB", (960, 540)), "um.png", 9000)
        self.assertEqual(self.groups("parecidas"), [])

    def test_broken_file_is_reported_and_does_not_stop_the_scan(self):
        (self.root / "quebrada.jpg").write_bytes(b"isto nao e uma foto")
        scene(1).save(self.root / "a.png")
        shutil.copy2(self.root / "a.png", self.root / "b.png")
        self.assertEqual(len(self.groups()), 1)
        self.assertEqual([Path(path).name for path, _ in self.failures], ["quebrada.jpg"])

    def test_animated_gif_is_not_a_copy_of_its_first_frame(self):
        frames = [scene(1, (400, 400)), scene(2, (400, 400))]
        frames[0].save(self.root / "a.gif", save_all=True, append_images=frames[1:])
        frames[0].save(self.root / "b.gif")
        self.assertEqual(self.groups("parecidas"), [])

    def test_quarantine_folder_and_subfolder_option(self):
        for folder in (".", "sub", *QUARANTINE.values()):
            (self.root / folder).mkdir(exist_ok=True)
            scene(1, (300, 200)).save(self.root / folder / "a.png")
        self.assertEqual(len(list(find_images(str(self.root)))), 2)
        self.assertEqual(len(list(find_images(str(self.root), recursive=False))), 1)

    def test_copy_names(self):
        for name in ("foto (1).jpg", "foto - Copia.jpg", "foto - Cópia (2).jpg", "foto copy.png"):
            self.assertTrue(looks_like_copy(name), name)
        for name in ("foto.jpg", "IMG_2041.jpg", "fotocopia.jpg", "praia 2019.jpg"):
            self.assertFalse(looks_like_copy(name), name)


class RemovalTest(FolderTest):
    def setUp(self):
        super().setUp()
        (self.root / "sub").mkdir()
        scene(1).save(self.root / "a.png")
        shutil.copy2(self.root / "a.png", self.root / "sub" / "b.png")
        self.app = server.App()
        self.app.set_language("pt")
        with mock.patch("dupfinder.trash.has_recycle_bin", return_value=False):
            self.app.start_scan(str(self.root), True)
            self.wait()
        self.ids = {Path(path).name: number for path, number in self.app.ids.items()}

    def wait(self):
        limit = time.monotonic() + 20
        while self.app.phase in ("lendo", "conferindo", "apagando"):
            self.assertLess(time.monotonic(), limit, "demorou demais")
            time.sleep(0.01)
        self.assertEqual(self.app.phase, "pronto", self.app.error)

    def remove(self, *names):
        self.app.start_removal(self.app.scan_id, [self.ids[name] for name in names])
        self.wait()
        return self.app.removal

    def test_moves_only_what_was_marked(self):
        result = self.remove("b.png")
        self.assertEqual((result["count"], result["problems"]), (1, []))
        self.assertTrue((self.root / "a.png").exists())
        self.assertFalse((self.root / "sub" / "b.png").exists())
        self.assertTrue((self.root / QUARANTINE["pt"] / "sub" / "b.png").exists())
        self.assertEqual(self.app.groups, [])

    def test_keeps_the_copy_when_the_original_disappeared(self):
        os.remove(self.root / "a.png")
        result = self.remove("b.png")
        self.assertEqual((result["count"], len(result["problems"])), (0, 1))
        self.assertTrue((self.root / "sub" / "b.png").exists())

    def test_does_not_touch_a_file_edited_after_the_scan(self):
        scene(9).save(self.root / "sub" / "b.png")
        self.assertEqual(self.remove("b.png")["count"], 0)
        self.assertTrue((self.root / "sub" / "b.png").exists())

    def test_counts_only_what_really_went_to_the_bin(self):
        path = self.root / "historico.json"
        self.app.history = server.History(path)
        size = (self.root / "sub" / "b.png").stat().st_size
        self.app.use_bin = True
        with mock.patch("dupfinder.trash.send2trash", side_effect=OSError("em uso")):
            self.assertEqual(self.remove("b.png")["count"], 0)
        self.assertEqual(self.app.state()["sent"], {"count": 0, "bytes": 0})
        with mock.patch("dupfinder.trash.send2trash", side_effect=os.remove):
            self.assertEqual(self.remove("b.png")["count"], 1)
        self.assertEqual(self.app.state()["sent"], {"count": 1, "bytes": size})
        reopened = server.History(path)
        self.assertEqual((reopened.count, reopened.bytes), (1, size))

    def test_separate_folder_does_not_count_as_bin(self):
        self.remove("b.png")
        self.assertEqual(self.app.state()["sent"]["count"], 0)

    def test_damaged_history_starts_from_zero(self):
        path = self.root / "historico.json"
        path.write_text("{estragado", "utf-8")
        history = server.History(path)
        history.add(10)
        self.assertEqual((history.count, server.History(path).bytes), (1, 10))

    def test_history_moves_out_of_the_program_folder(self):
        old = self.root / "app" / "historico.json"
        old.parent.mkdir()
        old.write_text('{"count": 3, "bytes": 30}', "utf-8")
        code = old.parent / "dupfinder" / "server.py"
        local = self.root / "local"
        with mock.patch.object(server, "__file__", str(code)), mock.patch.dict(os.environ, LOCALAPPDATA=str(local)):
            path = server.history_path()
            self.assertEqual(path, local / "DupFinder" / "historico.json")
            self.assertEqual(server.History(path).count, 3)
            self.assertFalse(old.exists())
            os.remove(path)  # zerado pela pessoa: não pode voltar
            self.assertEqual(server.History(server.history_path()).count, 0)

    def test_history_creates_its_folder(self):
        path = self.root / "nova" / "historico.json"
        server.History(path).add(10)
        self.assertEqual(server.History(path).bytes, 10)

    def test_closing_stops_between_files(self):
        started, release = threading.Event(), threading.Event()
        gone = []

        def slow(path, *rest):
            started.set()
            release.wait(5)
            gone.append(path)

        with mock.patch("dupfinder.trash.discard", side_effect=slow):
            self.app.start_removal(self.app.scan_id, [self.ids["a.png"], self.ids["b.png"]])
            self.assertTrue(started.wait(5))
            closing = threading.Thread(target=self.app.close)
            closing.start()
            closing.join(0.1)
            self.assertTrue(closing.is_alive())  # espera o arquivo que já começou
            release.set()
            closing.join(5)
            self.assertFalse(closing.is_alive())
            done = len(gone)
            time.sleep(0.05)
            self.assertEqual(len(gone), done)  # depois de fechar, nada mais sai
            self.app.disk.release()
            self.wait()

    def test_rejects_old_scan_and_unknown_ids(self):
        with self.assertRaises(server.UserError):
            self.app.start_removal(self.app.scan_id - 1, [self.ids["b.png"]])
        with self.assertRaises(server.UserError):
            self.app.start_removal(self.app.scan_id, [999])


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.server = server.create_server(0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def status(self, path, data=None, **headers):
        url = f"http://127.0.0.1:{self.server.server_port}{path}"
        body = None if data is None else json.dumps(data).encode()
        request = urllib.request.Request(url, body, {k.replace("_", "-"): v for k, v in headers.items()})
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status
        except urllib.error.HTTPError as error:
            error.close()
            return error.code

    def test_only_the_local_page_is_served(self):
        self.assertEqual(self.status("/"), 200)
        self.assertEqual(self.status("/", Host="site-malicioso.com"), 403)
        self.assertEqual(self.status("/../server.py"), 404)
        self.assertEqual(self.status("/api/cancel", {}), 403)
        self.assertEqual(self.status("/api/cancel", {}, X_DupFinder="1"), 200)

    def test_folder_window_can_be_replaced(self):
        other = server.create_server(0, pick=lambda start, language: f"{start}/{language}")
        self.addCleanup(other.server_close)
        self.assertEqual(other.RequestHandlerClass.pick("C:", "en"), "C:/en")


class LanguageTest(FolderTest):
    def test_choice_is_kept_and_a_damaged_file_follows_windows(self):
        history = self.root / "nova" / "historico.json"
        for language in ("en", "pt"):
            server.App(history).set_language(language)
            self.assertEqual(server.App(history).state()["language"], language)
        (history.parent / "config.json").write_text("{estragado", "utf-8")
        with mock.patch("dupfinder.language.system_language", return_value="en"):
            self.assertEqual(server.App(history).state()["language"], "en")
        with self.assertRaises(server.UserError):
            server.App(history).set_language("xx")

    def test_every_text_exists_in_both_languages(self):
        code = Path(server.__file__).parent
        _, pt, en = re.split(r"^  (?:pt|en): \{$", (code / "web" / "texts.js").read_text("utf-8"), flags=re.M)
        pt, en = (re.findall(r"^    (\w+):", block, re.M) for block in (pt, en))
        self.assertEqual(pt, en)
        self.assertEqual(len(pt), len(set(pt)))

        used = set(re.findall(r'data-t(?:-\w+)?="(\w+)"', (code / "web" / "index.html").read_text("utf-8")))
        for call in re.findall(r"\bt\(([^()]*(?:\([^()]*\))?[^()]*)\)", (code / "web" / "app.js").read_text("utf-8")):
            used |= set(re.findall(r'(?<!== )"(\w+)"', call))
        for path in code.glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text("utf-8"))):
                if isinstance(node, ast.Call) and node.args and getattr(node.func, "id", "") in (
                    "message", "UserError", "Refused", "CannotCrop"
                ):  # fmt: skip
                    choice = node.args[0]
                    options = [choice.body, choice.orelse] if isinstance(choice, ast.IfExp) else [choice]
                    used |= {o.value for o in options if isinstance(o, ast.Constant)}
        self.assertGreater(len(used), 100)
        self.assertEqual(used - set(pt), set())


if __name__ == "__main__":
    unittest.main()

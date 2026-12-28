"""Rode com: .venv\\Scripts\\python -m unittest

Tudo acontece em pastas temporárias, e a Lixeira nunca é usada de verdade.
"""

import io
import os
import struct
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image, ImageOps
from PIL.PngImagePlugin import PngInfo

from dupfinder import crop, saving, server
from dupfinder.engine import QUARANTINE

from .test_dupfinder import FolderTest, scene


def save(image: Image.Image, kind: str, **options) -> bytes:
    output = io.BytesIO()
    image.save(output, kind, **options)
    return output.getvalue()


def pixels(data: bytes) -> np.ndarray:
    with Image.open(io.BytesIO(data)) as image:
        return np.asarray(ImageOps.exif_transpose(image))


class CropTest(unittest.TestCase):
    def test_png_keeps_every_pixel_and_all_information(self):
        photo = scene(1, (640, 400))
        info = PngInfo()
        info.add_text("Software", "Lightshot")
        info.add_itxt("Título", "ação")
        box = (33, 17, 401, 299)
        alpha = photo.convert("RGBA")
        alpha.putalpha(photo.convert("L"))
        images = {
            "RGB": photo, "RGBA": alpha, "L": photo.convert("L"), "LA": alpha.convert("LA"),
            "P": photo.quantize(200), "P de 16 cores": photo.quantize(16), "1": photo.convert("1"),
            "16 bits": Image.fromarray(np.asarray(photo.convert("L"), np.uint16) * 257),
        }  # fmt: skip
        for name, image in images.items():
            with self.subTest(name):
                data = save(image, "PNG", pnginfo=info, dpi=(144, 144), icc_profile=b"perfil" * 30)
                result = crop.crop(data, box)
                np.testing.assert_array_equal(pixels(result), pixels(data)[17:299, 33:401])
                other = [c for c in crop._chunks(data) if c[0] not in (b"IHDR", b"IDAT")]
                self.assertEqual([c for c in crop._chunks(result) if c[0] not in (b"IHDR", b"IDAT")], other)
                with Image.open(io.BytesIO(result)) as new, Image.open(io.BytesIO(data)) as old:
                    self.assertEqual((new.mode, new.info), (old.mode, old.info))

    def test_jpeg_is_cut_without_compressing_again(self):
        photo = scene(2, (643, 405))
        for name, options in {
            "4:2:0": {"subsampling": 2}, "4:2:2": {"subsampling": 1}, "4:4:4": {"subsampling": 0},
            "progressivo": {"progressive": True}, "cinza": {},
        }.items():  # fmt: skip
            with self.subTest(name):
                image = photo.convert("L") if name == "cinza" else photo
                exif = Image.Exif()
                exif[0x010F] = "Camera"
                data = save(image, "JPEG", quality=80, exif=exif, comment="oi", dpi=(300, 300),
                            icc_profile=b"perfil" * 30, **options)  # fmt: skip
                result = crop.crop(data, (32, 48, 501, 333))
                before, after = pixels(data)[48:333, 32:501], pixels(result)
                self.assertEqual(before.shape, after.shape)
                np.testing.assert_array_equal(before[2:-2, 2:-2], after[2:-2, 2:-2])
                with Image.open(io.BytesIO(result)) as new, Image.open(io.BytesIO(data)) as old:
                    self.assertEqual(new.quantization, old.quantization)
                    self.assertEqual(new.getexif()[0x010F], "Camera")
                    for key in ("icc_profile", "comment", "dpi"):
                        self.assertEqual(new.info[key], old.info[key], key)

    def test_photo_stored_sideways_is_cut_where_the_person_sees(self):
        photo = scene(3, (640, 416))
        for turn in range(1, 9):
            exif = Image.Exif()
            exif[0x0112] = turn
            for kind in ("JPEG", "PNG"):
                with self.subTest(turn=turn, kind=kind):
                    data = save(photo, kind, exif=exif)
                    height, width = pixels(data).shape[:2]
                    grid = crop.grid(data)
                    left, right, top, bottom = 40, width - 90, 55, height - 70
                    # A mesma conta que a tela faz: o lado preso anda de passo em passo.
                    if grid.x_end:
                        right = width - (width - right) // grid.x * grid.x
                    else:
                        left = left // grid.x * grid.x
                    if grid.y_end:
                        bottom = height - (height - bottom) // grid.y * grid.y
                    else:
                        top = top // grid.y * grid.y
                    before = pixels(data)[top:bottom, left:right]
                    after = pixels(crop.crop(data, (left, top, right, bottom)))
                    self.assertEqual(before.shape, after.shape)
                    np.testing.assert_array_equal(before[2:-2, 2:-2], after[2:-2, 2:-2])

    def test_embedded_thumbnail_and_old_size_do_not_survive(self):
        small = save(scene(4, (160, 120)), "JPEG")
        entry = struct.Struct("<HHII")
        first = struct.pack("<H", 1) + entry.pack(0x8769, 4, 1, 26) + struct.pack("<I", 56)
        details = struct.pack("<H", 2) + entry.pack(0xA002, 4, 1, 640) + entry.pack(0xA003, 4, 1, 400)
        details += struct.pack("<I", 0)
        thumbnail = struct.pack("<H", 2) + entry.pack(0x0201, 4, 1, 86) + entry.pack(0x0202, 4, 1, len(small))
        exif = b"II*\0" + struct.pack("<I", 8) + first + details + thumbnail + struct.pack("<I", 0) + small
        data = save(scene(4, (640, 400)), "JPEG", exif=b"Exif\0\0" + exif)
        self.assertIn(small, data)
        result = crop.crop(data, (0, 0, 320, 200))
        self.assertNotIn(small, result)
        with Image.open(io.BytesIO(result)) as image:
            sizes = image.getexif().get_ifd(0x8769)
            self.assertEqual((sizes[0xA002], sizes[0xA003]), (320, 200))
            self.assertFalse(image.getexif().get_ifd(0x0201))

    def test_refuses_what_would_lose_something(self):
        photo = scene(5, (320, 240))
        cases = {
            "WEBP": save(photo, "WEBP"),
            "animada": save(photo, "PNG", save_all=True, append_images=[scene(6, (320, 240))]),
            "outros dados": save(photo, "JPEG") + b"video da foto em movimento",
            "quebrada": b"isto nao e uma foto",
            "cortada no meio": save(photo, "JPEG")[:3000],
        }
        for name, data in cases.items():
            with self.subTest(name), self.assertRaises(crop.CannotCrop):
                crop.grid(data)
        data = save(photo, "PNG")
        for box in ((0, 0, 320, 240), (0, 0, 321, 200), (-1, 0, 100, 100), (50, 50, 40, 90), (0, 0, 5, 200)):
            with self.subTest(box), self.assertRaises(crop.CannotCrop):
                crop.crop(data, box)


class EditingTest(FolderTest):
    def setUp(self):
        super().setUp()
        self.path = self.root / "ação 1.png"
        scene(1).save(self.path)
        scene(1).save(self.root / "b.png", compress_level=1)
        scene(1).resize((600, 400)).save(self.root / "c.png")
        for name in ("ação 1.png", "b.png", "c.png"):
            os.utime(self.root / name, ns=(1_600_000_000_123_456_700,) * 2)
        self.app = server.App()
        self.app.set_language("pt")
        with mock.patch("dupfinder.trash.has_recycle_bin", return_value=False):
            self.app.start_scan(str(self.root), True)
            while self.app.phase != "pronto":
                self.assertNotEqual(self.app.phase, "inicio", self.app.error)
                time.sleep(0.01)
        self.ids = {Path(path).name: number for path, number in self.app.ids.items()}

    def names(self):
        return sorted(p.name for p in self.root.iterdir())

    def test_replacing_keeps_name_and_dates_and_the_original_is_recoverable(self):
        number, before, data = self.ids["ação 1.png"], os.stat(self.path), self.path.read_bytes()
        result = self.app.crop(self.app.scan_id, number, (100, 50, 700, 650), True)
        self.assertEqual((result["id"], result["left"]), (number, ""))
        after = os.stat(self.path)
        self.assertEqual(after.st_mtime_ns, before.st_mtime_ns)
        self.assertEqual(after.st_birthtime_ns, before.st_birthtime_ns)
        with Image.open(self.path) as image:
            self.assertEqual(image.size, (600, 600))
        saved = self.root / QUARANTINE["pt"] / "ação 1 - original.png"
        self.assertEqual(saved.read_bytes(), data)
        self.assertEqual(self.names(), sorted(["ação 1.png", "b.png", "c.png", QUARANTINE["pt"]]))

    def test_nothing_stays_marked_as_a_copy_of_an_edited_image(self):
        (group,) = self.app.groups
        self.assertEqual({m.kind for m in group.matches}, {"mesma"})
        self.app.crop(self.app.scan_id, self.app.ids[group.keeper.path], (100, 50, 700, 650), True)
        self.assertEqual(group.keeper.width, 600)
        self.assertEqual({m.kind for m in group.matches}, {"parecida"})
        self.assertTrue(all(m.source is group.keeper for m in group.matches))

    def test_copy_goes_beside_the_original(self):
        number, data = self.ids["ação 1.png"], self.path.read_bytes()
        first = self.app.crop(self.app.scan_id, number, (100, 50, 700, 650), False)
        second = self.app.crop(self.app.scan_id, number, (100, 50, 700, 640), False)
        self.assertEqual([first["name"], second["name"]], ["ação 1 - corte.png", "ação 1 - corte 2.png"])
        self.assertEqual(self.path.read_bytes(), data)
        self.assertEqual(os.stat(self.root / first["name"]).st_mtime_ns, os.stat(self.path).st_mtime_ns)
        self.app.set_language("en")
        third = self.app.crop(self.app.scan_id, number, (100, 50, 700, 630), False)
        self.assertEqual(third["name"], "ação 1 - crop.png")
        shown = self.app.groups_json()["groups"][0]
        self.assertTrue({first["id"], second["id"]} <= {photo["id"] for photo in shown})

    def test_failure_while_saving_leaves_everything_as_it_was(self):
        before = {name: (self.root / name).read_bytes() for name in self.names()}
        with mock.patch.object(saving, "_swap", side_effect=OSError("disco cheio")):
            with self.assertRaises(server.UserError):
                self.app.crop(self.app.scan_id, self.ids["ação 1.png"], (100, 50, 700, 650), True)
        self.assertEqual({name: (self.root / name).read_bytes() for name in self.names()}, before)

    def test_swap_also_works_without_the_windows_operation(self):
        data = self.path.read_bytes()
        with mock.patch.object(saving.ctypes, "WinDLL") as library:
            library.return_value.ReplaceFileW.return_value = 0
            old = saving.replace(str(self.path), b"novo")
        self.assertEqual((self.path.read_bytes(), Path(old).read_bytes()), (b"novo", data))
        self.assertEqual(os.stat(self.path).st_mtime_ns, os.stat(old).st_mtime_ns)

    def test_original_stays_in_the_folder_when_the_bin_refuses_it(self):
        with mock.patch("dupfinder.trash.quarantine", side_effect=OSError("negado")):
            result = self.app.crop(self.app.scan_id, self.ids["ação 1.png"], (100, 50, 700, 650), True)
        self.assertEqual(result["left"], "ação 1 - original.png")
        self.assertIn("ação 1 - original.png", self.names())

    def test_image_edited_in_another_program_is_read_again(self):
        number = self.ids["ação 1.png"]
        with mock.patch("os.startfile", create=True) as opened:
            self.app.open_outside(self.app.scan_id, number)
        opened.assert_called_once()
        self.assertEqual(self.app.refresh(self.app.scan_id), [])
        scene(9, (500, 300)).save(self.path)
        self.assertEqual(self.app.refresh(self.app.scan_id), [number])
        self.assertEqual(self.app.photos[number].width, 500)
        self.assertEqual(self.app.refresh(self.app.scan_id), [])


if __name__ == "__main__":
    unittest.main()

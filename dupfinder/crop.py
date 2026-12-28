"""Corta PNG e JPEG sem perder qualidade e sem mexer nas outras informações do arquivo.

PNG não tem perda: os pontos são regravados iguais, e os blocos de informação do arquivo original
(perfil de cor, DPI, textos) são copiados como estavam.

JPEG perde qualidade toda vez que é salvo. Aqui os blocos já comprimidos são só recortados, sem
descomprimir. Por isso o começo do corte precisa cair no início de um bloco (8 ou 16 pontos).

O resultado sempre é aberto e comparado com o original antes de ser entregue.
"""

from __future__ import annotations

import io
import struct
import tempfile
import zlib
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

SMALLEST = 16  # menor lado aceito
PNG_START = b"\x89PNG\r\n\x1a\n"

Box = tuple[int, int, int, int]  # esquerda, cima, direita, baixo


class CannotCrop(Exception):
    """Motivo pronto para aparecer na tela."""


@dataclass(frozen=True, slots=True)
class Grid:
    """De quantos em quantos pontos cada lado pode andar, com a imagem em pé.

    `x_end` e `y_end` dizem que o lado preso ao passo é o da direita ou o de baixo. Acontece com
    fotos de celular, que são gravadas deitadas e só giradas na hora de mostrar.
    """

    x: int = 1
    y: int = 1
    x_end: bool = False
    y_end: bool = False


def grid(data: bytes) -> Grid:
    """Confere se dá para cortar sem perda. Se não der, explica por quê."""
    with _open(data) as image:
        if image.format == "PNG":
            _check_png(data)
            return Grid()
        step_x, step_y = _check_jpeg(data, image)
        turn = _turn(image)
    x_end, y_end = turn in (2, 3, 6, 7), turn in (3, 4, 7, 8)
    if turn >= 5:
        step_x, step_y = step_y, step_x
    return Grid(step_x, step_y, x_end, y_end)


def crop(data: bytes, box: Box) -> bytes:
    """Devolve o arquivo cortado. `box` é medido na imagem em pé, como aparece na tela."""
    with _open(data) as image:
        try:
            image.load()
        except Exception:
            raise CannotCrop("Esta imagem está danificada.") from None
        stored = _stored_box(box, image.size, _turn(image))
        if image.format == "PNG":
            _check_png(data)
            result, margin = _crop_png(data, image, stored), 0
        else:
            step_x, step_y = _check_jpeg(data, image)
            left, top, right, bottom = stored
            stored = left - left % step_x, top - top % step_y, right, bottom
            # Na borda nova, o vizinho que suavizava a cor não existe mais.
            result, margin = _crop_jpeg(data, stored), 2
        _compare(image, stored, result, margin)
    return result


def _open(data: bytes) -> Image.Image:
    try:
        image = Image.open(io.BytesIO(data))
    except Exception:
        raise CannotCrop("Não consegui abrir a imagem.") from None
    if image.format == "MPO":
        image.close()
        raise CannotCrop(
            "Esta foto guarda uma segunda imagem dentro do arquivo (HDR ou profundidade), e o corte a perderia."
        )
    if image.format not in ("PNG", "JPEG"):
        name = image.format
        image.close()
        raise CannotCrop(f"O corte sem perda funciona em PNG e JPEG. Esta imagem é {name}.")
    return image


# ---------------------------------------------------------------- posição


def _turn(image: Image.Image) -> int:
    turn = image.getexif().get(0x0112, 1)
    return turn if turn in range(1, 9) else 1


def _stored_box(box: Box, size: tuple[int, int], turn: int) -> Box:
    """Leva o corte feito na imagem em pé para a posição em que ela está gravada."""
    width, height = size
    left, top, right, bottom = box
    shown = (height, width) if turn >= 5 else size
    if not (0 <= left < right <= shown[0] and 0 <= top < bottom <= shown[1]):
        raise CannotCrop("O corte passou da borda da imagem.")
    if min(right - left, bottom - top) < min(SMALLEST, *shown):
        raise CannotCrop("O corte ficou pequeno demais.")
    if (right - left, bottom - top) == shown:
        raise CannotCrop("O corte está do tamanho da imagem inteira.")
    if turn >= 5:  # gravada deitada: linhas e colunas trocadas
        left, top, right, bottom = top, left, bottom, right
    if turn in (2, 3, 7, 8):
        left, right = width - right, width - left
    if turn in (3, 4, 6, 7):
        top, bottom = height - bottom, height - top
    return left, top, right, bottom


def _compare(image: Image.Image, box: Box, result: bytes, margin: int) -> None:
    left, top, right, bottom = box
    before = np.asarray(image)[top:bottom, left:right]
    with Image.open(io.BytesIO(result)) as new:
        after = np.asarray(new)
        same = new.mode == image.mode and before.shape == after.shape
    inside = (slice(margin, -margin or None),) * 2
    if not same or not np.array_equal(before[inside], after[inside]):
        raise CannotCrop("O corte não ficou idêntico ao original, então nada foi alterado.")


# ---------------------------------------------------------------- PNG


def _chunks(data: bytes) -> list[tuple[bytes, bytes]]:
    chunks, position = [], len(PNG_START)
    while position + 8 <= len(data):
        length, kind = struct.unpack_from(">I4s", data, position)
        chunks.append((kind, data[position + 8 : position + 8 + length]))
        position += length + 12
        if kind == b"IEND":
            break
    return chunks


def _check_png(data: bytes) -> None:
    if any(kind == b"acTL" for kind, _ in _chunks(data)):
        raise CannotCrop("Esta imagem é animada, e o corte deixaria só o primeiro quadro.")


def _crop_png(data: bytes, image: Image.Image, box: Box) -> bytes:
    output = io.BytesIO()
    image.crop(box).save(output, "PNG")
    fresh = _chunks(output.getvalue())
    old_header, new_header = _chunks(data)[0][1], fresh[0][1]
    if old_header[8:10] != new_header[8:10]:  # bits por ponto e tipo de cor
        raise CannotCrop("Este PNG usa um tipo de cor que o corte mudaria.")
    pixels = [chunk for chunk in fresh if chunk[0] == b"IDAT"]
    width, height = box[2] - box[0], box[3] - box[1]

    result, placed = [PNG_START], False
    for kind, body in _chunks(data):
        if kind == b"IDAT":
            if placed:
                continue
            placed, new = True, pixels
        elif kind == b"IHDR":
            new = [(kind, new_header)]
        elif kind == b"eXIf":
            new = [(kind, _fix_exif(body, width, height))]
        else:
            new = [(kind, body)]
        for name, content in new:
            check = zlib.crc32(name + content)
            result.append(struct.pack(">I", len(content)) + name + content + struct.pack(">I", check))
    return b"".join(result)


# ---------------------------------------------------------------- JPEG


def _segments(data: bytes) -> list[tuple[int, bytes]]:
    """Partes do cabeçalho. A última (0xDA) leva junto toda a imagem comprimida."""
    parts, position = [], 2
    while position + 4 <= len(data):
        if data[position] != 0xFF:
            break
        marker = data[position + 1]
        if marker == 0xFF:  # enchimento
            position += 1
            continue
        if marker == 0xDA:
            parts.append((marker, data[position:]))
            return parts
        end = position + 2 + struct.unpack_from(">H", data, position + 2)[0]
        parts.append((marker, data[position:end]))
        position = end
    raise CannotCrop("Este JPEG está danificado.")


def _is_note(marker: int) -> bool:
    """APP0 a APP15 e comentário: tudo que não é a imagem em si."""
    return 0xE0 <= marker <= 0xEF or marker == 0xFE


def _check_jpeg(data: bytes, image: Image.Image) -> tuple[int, int]:
    layers = [(across, down) for _, across, down, _ in image.layer]
    if len(layers) not in (1, 3) or any(layer != (1, 1) for layer in layers[1:]):
        raise CannotCrop("Este JPEG usa um tipo de cor que o corte mudaria.")
    if not data.rstrip(b"\0").endswith(b"\xff\xd9"):
        raise CannotCrop(
            "Este JPEG guarda outros dados depois da foto (como o vídeo da foto em movimento), e o corte os perderia."
        )
    across, down = layers[0] if len(layers) == 3 else (1, 1)
    return 8 * across, 8 * down


def _crop_jpeg(data: bytes, box: Box) -> bytes:
    try:
        import jpeglib
    except ImportError:
        raise CannotCrop("Falta a biblioteca que corta JPEG sem perda (jpeglib).") from None

    left, top, right, bottom = box
    with tempfile.TemporaryDirectory(prefix="dupfinder") as folder:
        # A biblioteca não abre caminhos com acento.
        source, target = (Path(_plain(folder)) / name for name in ("antes.jpg", "depois.jpg"))
        source.write_bytes(data)
        try:
            blocks = jpeglib.read_dct(str(source))
            down, across = (int(n) for n in blocks.samp_factor[0])
            if blocks.Cb is None:
                down = across = 1

            def cut(part: np.ndarray, x: int, y: int) -> np.ndarray:
                rows = slice(top // (8 * y), -(-bottom // (8 * y)))
                columns = slice(left // (8 * x), -(-right // (8 * x)))
                return np.ascontiguousarray(part[rows, columns])

            blocks.Y = cut(blocks.Y, 1, 1)
            if blocks.Cb is not None:
                blocks.Cb, blocks.Cr = cut(blocks.Cb, across, down), cut(blocks.Cr, across, down)
            blocks.height, blocks.width = bottom - top, right - left
            blocks.write_dct(str(target))
            fresh = _segments(target.read_bytes())
        except CannotCrop:
            raise
        except Exception as error:
            raise CannotCrop(f"Não consegui cortar este JPEG sem perda ({error}).") from None

    notes = []
    for marker, part in _segments(data):
        if _is_note(marker):
            if marker == 0xE1 and part[4:10] == b"Exif\0\0":
                part = part[:10] + _fix_exif(part[10:], right - left, bottom - top)
            notes.append(part)
    picture = [part for marker, part in fresh if not _is_note(marker)]
    return b"".join([b"\xff\xd8", *notes, *picture])


def _plain(folder: str) -> str:
    if folder.isascii():
        return folder
    try:
        import win32api

        return win32api.GetShortPathName(folder)
    except Exception:
        return folder


# ---------------------------------------------------------------- EXIF


def _fix_exif(exif: bytes, width: int, height: int) -> bytes:
    """Atualiza a medida anotada e apaga a miniatura embutida, que ainda mostraria a foto inteira.

    Altera só esses bytes no lugar. Regravar o EXIF embaralharia as notas próprias de cada câmera.
    """
    data = bytearray(exif)
    order = "<" if data[:2] == b"II" else ">"

    def number(kind: str, at: int) -> int:
        return struct.unpack_from(order + kind, data, at)[0]

    def entries(start: int):
        for i in range(number("H", start)):
            at = start + 2 + 12 * i
            yield number("H", at), number("H", at + 2), at + 8

    sizes = {0x0100: width, 0x0101: height, 0xA002: width, 0xA003: height}
    try:
        first = number("I", 4)
        details = [number("I", at) for tag, _, at in entries(first) if tag == 0x8769]
        for start in (first, *details):
            for tag, kind, at in entries(start):
                if tag in sizes and kind in (3, 4):
                    struct.pack_into(order + ("H" if kind == 3 else "I"), data, at, sizes[tag])
        link = first + 2 + 12 * number("H", first)
        if small := number("I", link):
            place = {tag: number("I", at) for tag, _, at in entries(small) if tag in (0x0201, 0x0202)}
            start, length = place.get(0x0201, 0), place.get(0x0202, 0)
            if start and start + length <= len(data):
                data[start : start + length] = bytes(length)
            struct.pack_into(order + "I", data, link, 0)
    except struct.error:
        return exif  # EXIF fora do padrão: melhor deixar como está
    return bytes(data)

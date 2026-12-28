"""Leitura das imagens, comparação e escolha de qual manter.

Cada imagem vira quatro coisas pequenas:
  - um hash SHA-256 do arquivo (diz se dois arquivos são idênticos);
  - um pHash de 64 bits (filtro rápido: cópias têm hashes próximos);
  - miniaturas de 64x64 em cinza e 16x16 em cor (confirmam o que o pHash sugeriu);
  - uma miniatura colorida por monitor, usada por scene.py para achar cenas quase iguais.

Antes de chamar duas imagens de "mesma imagem", os arquivos são reabertos e comparados em
resolução maior. Miniaturas não enxergam a diferença entre dois comprovantes do mesmo banco.
"""

from __future__ import annotations

import hashlib
import io
import math
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator

import numpy as np
from PIL import Image, ImageOps

from . import scene
from .language import message
from .scene import SceneLimits

try:
    from pillow_heif import register_heif_opener

    register_heif_opener()
    HEIF = {".heic", ".heif"}
except ImportError:
    HEIF = set()

# Fotos panorâmicas passam do limite padrão do Pillow. Os arquivos são do próprio usuário.
Image.MAX_IMAGE_PIXELS = 500_000_000

EXTENSIONS = {
    ".jpg", ".jpeg", ".jfif", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".avif",
} | HEIF

# Pasta para onde vão os arquivos de discos sem Lixeira. Nunca é escaneada.
QUARANTINE = {"pt": "_DupFinder_removidas", "en": "_DupFinder_removed"}

# Nestes formatos o arquivo maior não é o melhor: um print com ruído de vídeo pesa mais que um nítido.
LOSSLESS = {"PNG", "BMP", "TIFF"}

EDGE = 8  # degrau mínimo entre dois pontos vizinhos para contar como contorno

GRAY = 64
COLOR = 16
BLOCK = 8


@dataclass(slots=True)
class Photo:
    path: str
    size: int
    mtime_ns: int
    width: int
    height: int
    format: str
    frames: int
    sha: str
    phash: int
    gray: np.ndarray = field(repr=False)
    color: np.ndarray = field(repr=False)
    screens: np.ndarray = field(repr=False)  # miniaturas de scene.py, uma por monitor
    sharp: float = 0.0  # nitidez, medida só nos formatos sem perda

    @property
    def pixels(self) -> int:
        return self.width * self.height


@dataclass(frozen=True, slots=True)
class Limits:
    """Até onde duas imagens ainda contam como cópias."""

    phash: int  # bits diferentes no pHash (0 a 64)
    mean: float  # diferença média de brilho, 0 a 255
    block: float  # maior diferença média dentro de um bloco da imagem
    color: float  # diferença média de cor, 0 a 255
    aspect: float  # diferença relativa de proporção
    detail: float  # quanto os contornos coincidem, 0 a 1 (mínimo exigido)


# Medido com fotos reais: cópias redimensionadas ou recomprimidas ficam com detail >= 0,96;
# páginas de texto diferentes com o mesmo layout chegam a 0,76.
COPY = Limits(phash=6, mean=3.0, block=9.0, color=4.0, aspect=0.02, detail=0.9)

# Fora as cópias, quem decide é scene.py. Medido com 3.680 prints de lives e jogos.
LEVELS: dict[str, SceneLimits | None] = {
    "copias": None,
    "muito": SceneLimits(sure=0.3, ratio=0.3, most=7.0, burst=9.0, seconds=5.0, aspect=0.05),
    "parecidas": SceneLimits(sure=0.3, ratio=0.5, most=12.0, burst=14.0, seconds=15.0, aspect=0.12),
}


# ---------------------------------------------------------------- leitura


def find_images(root: str, recursive: bool = True) -> Iterator[str]:
    """Percorre a pasta sem seguir atalhos, para nunca listar o mesmo arquivo duas vezes."""
    pending = [root]
    while pending:
        try:
            entries = list(os.scandir(pending.pop()))
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_symlink() or entry.is_junction():
                    continue
                if entry.is_dir():
                    skip = entry.name in QUARANTINE.values() or entry.name.upper() == "$RECYCLE.BIN"
                    if recursive and not skip:
                        pending.append(entry.path)
                elif os.path.splitext(entry.name)[1].lower() in EXTENSIONS:
                    yield entry.path
            except OSError:
                continue


def _dct_matrix(size: int, keep: int) -> np.ndarray:
    k = np.arange(keep)[:, None]
    n = np.arange(size)[None, :]
    return np.cos(np.pi * (2 * n + 1) * k / (2 * size)).astype(np.float32)


_DCT = _dct_matrix(32, 8)


def _phash(gray64: np.ndarray) -> int:
    small = gray64.astype(np.float32).reshape(32, 2, 32, 2).mean(axis=(1, 3))
    freq = (_DCT @ small @ _DCT.T).ravel()
    # O primeiro coeficiente é só o brilho geral, então fica fora da mediana.
    bits = freq > np.median(freq[1:])
    return int.from_bytes(np.packbits(bits).tobytes(), "big")


def read_photo(path: str) -> Photo:
    stat = os.stat(path)
    data = Path(path).read_bytes()
    with Image.open(io.BytesIO(data)) as image:
        fmt = image.format or "?"
        # MPO é o JPEG de celular com imagem extra embutida: conta como foto comum.
        frames = 1 if fmt == "MPO" else getattr(image, "n_frames", 1)
        if frames > 1:
            image.seek(0)
        width, height = image.size
        if image.getexif().get(0x0112, 1) in (5, 6, 7, 8):
            width, height = height, width
        rgb = _flatten(image, 256)
        gray = np.asarray(
            rgb.convert("L").resize((GRAY, GRAY), Image.Resampling.BOX), dtype=np.uint8
        )
        color = np.asarray(rgb.resize((COLOR, COLOR), Image.Resampling.BOX), dtype=np.uint8)
        screens = scene.thumbs(rgb, scene.screens(width, height))
        # Imagem com paleta (256 cores) já perdeu qualidade, então fica de fora.
        sharp = _sharpness(image) if fmt in LOSSLESS and image.mode != "P" else 0.0
    return Photo(
        path=path,
        size=stat.st_size,
        mtime_ns=stat.st_mtime_ns,
        width=width,
        height=height,
        format="JPEG" if fmt == "MPO" else fmt,
        frames=frames,
        sha=hashlib.sha256(data).hexdigest(),
        phash=_phash(gray),
        gray=gray,
        color=color,
        screens=screens,
        sharp=sharp,
    )


def _sharpness(image: Image.Image) -> float:
    """Força dos contornos, em uma a cada quatro linhas. Diferença fraca é ruído e não conta."""
    if image.mode.startswith("I") or image.mode == "F":
        image = _to_8bit(image)
    # NEAREST sem mudar a largura só pula linhas, não borra nada.
    image = image.resize((image.width, max(1, image.height // 4)), Image.Resampling.NEAREST)
    band = image.getchannel("G") if image.mode in ("RGB", "RGBA") else image.convert("L")
    steps = np.abs(np.diff(np.asarray(band).astype(np.int16), axis=1))
    strong = steps[steps > EDGE].astype(np.float32)
    return float(np.sqrt((strong @ strong) / max(1, steps.size)))


def _flatten(image: Image.Image, limit: int) -> Image.Image:
    """Imagem em pé, sem transparência, em RGB, já reduzida para perto do limite.

    Converter um print inteiro para depois encolher custa mais que ler e decodificar o arquivo.
    """
    image.draft("RGB", (limit, limit))  # JPEG já é decodificado reduzido
    image.load()
    if image.getexif().get(0x0112, 1) != 1:
        image = ImageOps.exif_transpose(image)
    if image.mode == "RGBA" and image.getchannel("A").getextrema()[0] == 255:
        image = image.convert("RGB")
    factor = min(image.size) // (limit * 2)  # sobra o dobro, senão a miniatura final sai deslocada
    if factor > 1 and image.mode in ("RGB", "RGBA", "L"):
        image = image.reduce(factor)
    if image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info:
        rgba = image.convert("RGBA")
        image = Image.alpha_composite(Image.new("RGBA", rgba.size, (128, 128, 128, 255)), rgba)
    if image.mode.startswith("I") or image.mode == "F":
        image = _to_8bit(image)
    return image.convert("RGB")


def _to_8bit(image: Image.Image) -> Image.Image:
    """Imagens de 16 bits: o convert() do Pillow estoura para branco, então reescala antes."""
    values = np.asarray(image, dtype=np.float32)
    top = 65535.0 if values.max(initial=0) > 255 else 255.0
    return Image.fromarray(np.clip(values / top * 255, 0, 255).astype(np.uint8))


class Library:
    """Lê as imagens em paralelo e lembra das que não mudaram desde a última leitura."""

    def __init__(self) -> None:
        self._known: dict[str, Photo] = {}
        self._confirmed: dict[tuple[str, str], bool] = {}

    def scan(
        self,
        root: str,
        recursive: bool = True,
        progress: Callable[[int, int], None] = lambda done, total: None,
        cancel: threading.Event | None = None,
    ) -> tuple[list[Photo], list[tuple[str, str]]]:
        cancel = cancel or threading.Event()
        paths = sorted(find_images(root, recursive))
        progress(0, len(paths))
        photos: list[Photo] = []
        failures: list[tuple[str, str]] = []

        def load(path: str) -> Photo | None:
            if cancel.is_set():
                return None
            stat = os.stat(path)
            known = self._known.get(path)
            if known and (known.size, known.mtime_ns) == (stat.st_size, stat.st_mtime_ns):
                return known
            return read_photo(path)

        with ThreadPoolExecutor(max_workers=min(12, os.cpu_count() or 4)) as pool:
            jobs = {pool.submit(load, path): path for path in paths}
            for done, job in enumerate(as_completed(jobs), 1):
                try:
                    photo = job.result()
                except Exception as error:  # arquivo corrompido não pode parar o resto
                    failures.append((jobs[job], str(error) or type(error).__name__))
                else:
                    if photo:
                        photos.append(photo)
                progress(done, len(paths))

        self._known.update((photo.path, photo) for photo in photos)
        photos.sort(key=lambda photo: photo.path)
        return photos, sorted(failures)

    def reread(self, path: str) -> Photo:
        photo = self._known[path] = read_photo(path)
        return photo

    def group(
        self,
        photos: list[Photo],
        level: str,
        progress: Callable[[int, int], None] = lambda done, total: None,
        cancel: threading.Event | None = None,
    ) -> list[Group]:
        """Agrupa e confere de perto, em paralelo, tudo que parece ser cópia."""
        cancel = cancel or threading.Event()
        pending: dict[str, tuple[Photo, list[Photo]]] = {}

        def note(keeper: Photo, other: Photo) -> bool:
            if (keeper.sha, other.sha) not in self._confirmed:
                pending.setdefault(keeper.path, (keeper, []))[1].append(other)
            return True

        def check(keeper: Photo, others: list[Photo]) -> None:
            if not cancel.is_set():
                for other, same in zip(others, same_up_close(keeper, others)):
                    self._confirmed[keeper.sha, other.sha] = same

        group_similar(photos, level, note)
        progress(0, len(pending))
        with ThreadPoolExecutor(max_workers=min(12, os.cpu_count() or 4)) as pool:
            jobs = [pool.submit(check, *job) for job in pending.values()]
            for done, job in enumerate(as_completed(jobs), 1):
                job.result()
                progress(done, len(jobs))
        if cancel.is_set():
            return []

        def confirm(keeper: Photo, other: Photo) -> bool:
            pair = keeper.sha, other.sha
            if pair not in self._confirmed:
                self._confirmed[pair] = same_up_close(keeper, [other])[0]
            return self._confirmed[pair]

        return group_similar(photos, level, confirm)


# ---------------------------------------------------------------- comparação

# "foto (1).jpg", "foto - Copia.jpg", "foto copy 2.jpg"...
_COPY_NAME = re.compile(r"(\(\d+\)|[-_ ]+(c[oó]pia|copy)( ?\(?\d+\)?)?)$", re.IGNORECASE)


def looks_like_copy(path: str) -> bool:
    return bool(_COPY_NAME.search(Path(path).stem.strip()))


def _quality(photo: Photo) -> tuple:
    """Menor = melhor. Mais pixels, mais nítida, arquivo maior, nome original, mais antiga."""
    return (
        -photo.pixels,
        -round(math.log1p(photo.sharp) * 40),  # em degraus: diferença mínima não decide
        -photo.size,
        looks_like_copy(photo.path),
        photo.mtime_ns,
        len(photo.path),
        photo.path,
    )


CLOSE_SIDE = 1024  # lado maior usado na conferência de perto
CLOSE_MIN = 320  # abaixo disso não dá para ler texto, então não dá para garantir que é cópia
CLOSE_BLOCK = 48.0  # cópias reais ficam até 44; comprovantes diferentes, de 80 para cima


def same_up_close(keeper: Photo, others: list[Photo]) -> list[bool]:
    """Procura qualquer pedaço pequeno que tenha mudado: um valor, um nome, uma legenda."""
    try:
        reference = _open_gray(keeper)
    except Exception:
        return [False] * len(others)
    return [_same_blocks(keeper, reference, other) for other in others]


def _open_gray(photo: Photo) -> Image.Image:
    with Image.open(photo.path) as image:
        return _flatten(image, CLOSE_SIDE).convert("L")


def _same_blocks(keeper: Photo, reference: Image.Image, other: Photo) -> bool:
    longest = max(keeper.width, keeper.height)
    side = min(CLOSE_SIDE, longest, max(other.width, other.height))
    if side < CLOSE_MIN:
        return False
    scale = side / longest
    size = (max(BLOCK, round(keeper.width * scale)), max(BLOCK, round(keeper.height * scale)))
    try:
        a, b = (
            np.asarray(image.resize(size, Image.Resampling.BOX), dtype=np.float32)
            for image in (reference, _open_gray(other))
        )
    except Exception:
        return False
    rows, columns = size[1] // BLOCK, size[0] // BLOCK
    diff = np.abs(a - b)[: rows * BLOCK, : columns * BLOCK]
    blocks = diff.reshape(rows, BLOCK, columns, BLOCK).mean(axis=(1, 3))
    return bool(blocks.max() <= CLOSE_BLOCK)


@dataclass(slots=True)
class Match:
    photo: Photo
    kind: str  # "identica", "mesma" ou "parecida"
    reason: dict  # mensagem de language.py
    source: Photo  # a imagem com que foi comparada


@dataclass(slots=True)
class Group:
    keeper: Photo
    keeper_reason: dict
    matches: list[Match]


def group_similar(
    photos: list[Photo],
    level: str = "muito",
    confirm: Callable[[Photo, Photo], bool] = lambda keeper, other: same_up_close(keeper, [other])[0],
) -> list[Group]:
    """Junta primeiro cada cópia ao seu original e depois os originais parecidos entre si.

    Assim uma cópia sempre aponta para a imagem de que é cópia, mesmo que o original dela
    só seja parecido com o melhor do grupo.
    """
    clusters = _stars(sorted(photos, key=_quality), COPY, confirm)
    copies = {keeper.path: others for keeper, others in clusters}

    def copies_of(source: Photo) -> list[Match]:
        return [
            Match(
                other,
                "identica" if other.sha == source.sha else "mesma",
                _why_delete(source, other),
                source,
            )
            for other in copies[source.path]
        ]

    limits = LEVELS[level]
    if limits:
        clusters = _scenes([keeper for keeper, _ in clusters], limits)
    groups = []
    for keeper, others in clusters:
        matches = copies_of(keeper)
        if limits:
            for other in others:
                matches.append(Match(other, "parecida", _why_similar(keeper, other), keeper))
                matches.extend(copies_of(other))
        if matches:
            groups.append(Group(keeper, _why_keep(keeper, matches), matches))
    groups.sort(key=lambda g: (-sum(m.photo.size for m in g.matches), g.keeper.path))
    return groups


def _scenes(photos: list[Photo], limits: SceneLimits) -> list[tuple[Photo, list[Photo]]]:
    """Junta quem mostra a mesma cena. Entre imagens do mesmo tamanho, a mais central puxa as outras."""
    if len(photos) < 2:
        return [(photo, []) for photo in photos]
    pairs = scene.near_pairs(photos, limits.aspect, limits.seconds)
    alike = pairs.alike(limits)
    friends: list[list[int]] = [[] for _ in photos]
    for a, b in zip(pairs.a[alike].tolist(), pairs.b[alike].tolist()):
        friends[a].append(b)
        friends[b].append(a)

    def rank(i: int) -> tuple:
        return -round(math.log(photos[i].pixels) * 10), -len(friends[i]), i

    free = [True] * len(photos)
    stars = []
    for i in sorted(range(len(photos)), key=rank):
        if free[i]:
            free[i] = False
            others = [j for j in friends[i] if free[j]]
            for j in others:
                free[j] = False
            stars.append((photos[i], [photos[j] for j in sorted(others)]))
    return stars


def _stars(
    photos: list[Photo], limits: Limits, confirm: Callable[[Photo, Photo], bool]
) -> list[tuple[Photo, list[Photo]]]:
    """Da melhor para a pior, cada imagem livre puxa as suas cópias.

    Toda imagem é comparada diretamente com a que a puxou. Sem isso, uma corrente A~B~C
    juntaria A e C mesmo que as duas fossem bem diferentes.
    """
    if not photos:
        return []
    phashes = np.array([p.phash for p in photos], dtype=np.uint64)
    grays = np.stack([p.gray for p in photos])
    colors = np.stack([p.color for p in photos])
    aspects = np.log(np.array([p.width / p.height for p in photos]))
    frames = np.array([p.frames for p in photos])
    free = np.ones(len(photos), dtype=bool)

    stars = []
    for i, keeper in enumerate(photos):
        if not free[i]:
            continue
        free[i] = False
        others: list[Photo] = []
        stars.append((keeper, others))
        distance = np.bitwise_count(phashes[i + 1 :] ^ phashes[i])
        near = i + 1 + np.flatnonzero((distance <= limits.phash) & free[i + 1 :])
        near = near[
            (frames[near] == frames[i]) & (np.abs(aspects[near] - aspects[i]) <= limits.aspect)
        ]
        if not near.size:
            continue
        mean, block, color = _differences(grays[i], colors[i], grays[near], colors[near])
        near = near[(mean <= limits.mean) & (block <= limits.block) & (color <= limits.color)]
        if not near.size:
            continue
        for j in near[_detail(grays[i], grays[near]) >= limits.detail]:
            other = photos[j]
            if other.sha == keeper.sha or confirm(keeper, other):
                free[j] = False
                others.append(other)
    return stars


def _differences(gray, color, grays, colors):
    diff = np.abs(grays.astype(np.int16) - gray.astype(np.int16)).astype(np.float32)
    cells = GRAY // BLOCK
    blocks = diff.reshape(-1, cells, BLOCK, cells, BLOCK).mean(axis=(2, 4))
    tint = np.abs(colors.astype(np.int16) - color.astype(np.int16)).mean(axis=(1, 2, 3))
    return blocks.mean(axis=(1, 2)), blocks.max(axis=(1, 2)), tint


_WINDOW = np.outer(np.hanning(GRAY), np.hanning(GRAY)).astype(np.float32)
_BLUR = [np.clip(np.arange(GRAY) + step, 0, GRAY - 1) for step in range(-2, 3)]
_NOISE = 150.0  # energia de ruído: evita comparar ruído com ruído em áreas lisas


def _contours(grays: np.ndarray) -> np.ndarray:
    grays = grays.astype(np.float32)
    # Borrão 5x5 em duas passadas (linhas, depois colunas), repetindo a borda.
    rows = sum(grays[:, index] for index in _BLUR)
    blur = sum(rows[:, :, index] for index in _BLUR) / 25
    edges = (grays - blur) * _WINDOW
    return edges - edges.mean(axis=(1, 2), keepdims=True)


def _detail(gray: np.ndarray, grays: np.ndarray) -> np.ndarray:
    """Quanto os contornos coincidem. Separa cópias de documentos que só têm o mesmo layout."""
    one = _contours(gray[None])
    many = _contours(grays)
    cross = (one * many).sum(axis=(1, 2))
    energy = ((one**2).sum() + (many**2).sum(axis=(1, 2))) / 2
    return (cross + _NOISE) / (energy + _NOISE)


def _why_delete(keeper: Photo, other: Photo) -> dict:
    if other.sha == keeper.sha:
        return message("identical")
    if other.pixels < keeper.pixels:
        return message("smaller")
    if _sharper(keeper, other):
        return message("blurrier")
    if other.size < keeper.size:
        lossless = {keeper.format, other.format} <= LOSSLESS
        return message("lighter" if lossless else "compressed")
    return message("same_quality")


def _why_similar(keeper: Photo, other: Photo) -> dict:
    if len(keeper.screens) > len(other.screens):
        return message("one_screen")
    if _bigger(keeper, other):
        return message("smaller")
    seconds = (other.mtime_ns - keeper.mtime_ns) / 1e9
    if abs(seconds) < 60:
        return message("saved_after" if seconds >= 0 else "saved_before", seconds=max(1, round(abs(seconds))))
    return message("same_quality")


def _bigger(keeper: Photo, other: Photo) -> bool:
    """Um ou dois pixels a mais no recorte do print não contam como resolução maior."""
    return keeper.pixels > other.pixels * 1.02


def _sharper(keeper: Photo, other: Photo) -> bool:
    return other.sharp > 0 and keeper.sharp > other.sharp * 1.03


def _why_keep(keeper: Photo, matches: list[Match]) -> dict:
    others = [m.photo for m in matches]
    similar = [m.photo for m in matches if m.kind == "parecida"]
    if similar and not all(_bigger(keeper, o) for o in similar):
        return message("closest" if len(similar) > 1 else "same_as_other")
    if all(keeper.pixels > o.pixels for o in others):
        return message("largest")
    rivals = [o for o in others if o.pixels == keeper.pixels]
    if all(_sharper(keeper, o) for o in rivals):
        return message("sharpest")
    if all(keeper.size > o.size for o in rivals):
        lossless = {keeper.format, *(o.format for o in rivals)} <= LOSSLESS
        return message("heaviest" if lossless else "least_compressed")
    if not looks_like_copy(keeper.path) and any(looks_like_copy(o.path) for o in rivals):
        return message("original_name")
    if all(keeper.mtime_ns < o.mtime_ns for o in rivals):
        return message("oldest")
    return message("same_as_others")

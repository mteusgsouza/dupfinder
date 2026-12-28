"""Decide quais imagens diferentes mostram praticamente a mesma cena.

Um limite fixo não serve: numa pasta com 800 prints da mesma live, o cenário, o chat e a moldura
são iguais em todos, e qualquer limite que junte duas fotos seguidas de um jogo junta também a
live inteira. Por isso cada imagem tem a sua régua: a distância até a 10ª imagem mais próxima.
Duas imagens só contam como parecidas quando estão bem mais perto uma da outra do que é normal
naquela cena.

Imagens feitas com poucos segundos de diferença são quase sempre tentativas da mesma foto, então
para elas o limite é mais folgado.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np
from PIL import Image

if TYPE_CHECKING:
    from .engine import Photo

SIDE = 32  # miniatura colorida usada na comparação
CAP = 40.0  # teto por ponto: um pedaço que mudou muito não pesa mais que isso
NEIGHBOURS = 24  # vizinhas mais próximas avaliadas para cada imagem
RANK = 10  # a régua da cena é a distância até a vizinha nesta posição
COARSE = 8
COARSE_LIMIT = 48.0  # acima disso a diferença já é grande demais para valer a conferência
CROWD = 24  # mais arquivos que isso no mesmo intervalo: foi cópia em lote, o horário não diz nada
TWO_SCREENS = (3.15, 3.7)  # proporção de um print que pega dois monitores lado a lado


@dataclass(frozen=True, slots=True)
class SceneLimits:
    sure: float  # diferença tão pequena que vale em qualquer cena
    ratio: float  # fração da régua da cena
    most: float  # teto da diferença, por mais variada que seja a pasta
    burst: float  # teto para imagens feitas em sequência
    seconds: float  # intervalo que ainda conta como sequência
    aspect: float  # diferença relativa de proporção


def screens(width: int, height: int) -> int:
    return 2 if TWO_SCREENS[0] <= width / height <= TWO_SCREENS[1] else 1


def thumbs(rgb: Image.Image, count: int) -> np.ndarray:
    """Uma miniatura por monitor, no formato (monitores, SIDE, SIDE, 3)."""
    step = rgb.width / count
    return np.stack([
        np.asarray(
            rgb.resize((SIDE, SIDE), Image.Resampling.BOX, (i * step, 0, (i + 1) * step, rgb.height)),
            dtype=np.uint8,
        )
        for i in range(count)
    ])


@dataclass(slots=True)
class Pairs:
    """Pares de imagens próximas: índices, diferença e se foram feitas em sequência."""

    a: np.ndarray
    b: np.ndarray
    difference: np.ndarray
    seconds: np.ndarray  # infinito quando o horário não é confiável
    scale: np.ndarray  # régua da cena de cada imagem

    def alike(self, limits: SceneLimits) -> np.ndarray:
        scene = np.sqrt(self.scale[self.a] * self.scale[self.b])
        reach = np.maximum(limits.sure, np.minimum(limits.most, limits.ratio * scene))
        reach = np.where(self.seconds <= limits.seconds, np.maximum(reach, limits.burst), reach)
        return self.difference <= reach


def near_pairs(photos: list[Photo], aspect: float, seconds: float) -> Pairs:
    count = np.array([len(p.screens) for p in photos])
    first = np.concatenate(([0], np.cumsum(count)[:-1]))
    owner = np.repeat(np.arange(len(photos)), count)
    small = np.concatenate([p.screens for p in photos])
    shape = np.log(np.array([p.width / p.height for p in photos]) / count)
    frames = np.array([p.frames for p in photos])
    times = np.array([p.mtime_ns / 1e9 for p in photos])

    with ThreadPoolExecutor(8) as pool:
        pairs = np.concatenate([_neighbours(small, owner, pool), _sequence(times, seconds)])
        pairs = np.unique(np.sort(pairs, axis=1), axis=0)
        a, b = pairs.T
        fits = (a != b) & (frames[a] == frames[b]) & (np.abs(shape[a] - shape[b]) <= aspect)
        a, b = a[fits], b[fits]
        difference = _photo_differences(small, first, count, a, b, pool)

    gap = np.abs(times[a] - times[b])
    crowded = _crowd(times, seconds) > CROWD
    gap[crowded[a] | crowded[b]] = np.inf
    return Pairs(a, b, difference, gap, _scales(len(photos), a, b, difference))


def _neighbours(small: np.ndarray, owner: np.ndarray, pool: ThreadPoolExecutor) -> np.ndarray:
    """As vizinhas mais próximas de cada miniatura, comparando todas com todas em 8x8."""
    total = len(small)
    step = SIDE // COARSE
    flat = small.reshape(total, COARSE, step, COARSE, step, 3).mean(axis=(2, 4), dtype=np.float32)
    flat = flat.reshape(total, -1)
    norms = (flat**2).sum(axis=1)
    keep = min(NEIGHBOURS + 1, total)  # a própria imagem está entre as mais próximas
    limit = COARSE_LIMIT**2 * flat.shape[1]

    def look(start: int) -> np.ndarray:
        block = slice(start, start + 512)
        distance = norms[block, None] + norms - 2 * flat[block] @ flat.T
        best = np.argpartition(distance, keep - 1, axis=1)[:, :keep]
        rows, columns = np.nonzero(np.take_along_axis(distance, best, axis=1) <= limit)
        return np.stack([owner[start + rows], owner[best[rows, columns]]], axis=1)

    return np.concatenate(list(pool.map(look, range(0, total, 512))))


def _sequence(times: np.ndarray, seconds: float) -> np.ndarray:
    order = np.argsort(times, kind="stable")
    found = [np.empty((0, 2), dtype=np.int64)]
    for step in range(1, 9):
        close = times[order[step:]] - times[order[:-step]] <= seconds
        found.append(np.stack([order[:-step][close], order[step:][close]], axis=1))
    return np.concatenate(found)


def _crowd(times: np.ndarray, seconds: float) -> np.ndarray:
    ordered = np.sort(times)
    after = np.searchsorted(ordered, times + seconds, side="right")
    return after - np.searchsorted(ordered, times - seconds, side="left")


def _photo_differences(small, first, count, a, b, pool) -> np.ndarray:
    """Dois prints de dois monitores precisam combinar nos dois; contra um print simples, basta um."""
    low, high = _ranges(small)

    def measure(x: np.ndarray, y: np.ndarray) -> np.ndarray:
        chunks = [slice(i, i + 512) for i in range(0, len(x), 512)]
        jobs = pool.map(lambda c: _difference(small, low, high, x[c], y[c]), chunks)
        return np.concatenate([np.empty(0, dtype=np.float32), *jobs])

    result = measure(first[a], first[b])
    more = np.flatnonzero((count[a] == 2) | (count[b] == 2))
    other = measure(first[a[more]] + count[a[more]] - 1, first[b[more]] + count[b[more]] - 1)
    both = count[a[more]] == count[b[more]]
    result[more] = np.where(both, np.maximum(result[more], other), np.minimum(result[more], other))
    return result


def _ranges(small: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Menor e maior valor em volta de cada ponto: absorve movimentos de até um ponto."""
    padded = np.pad(small, ((0, 0), (1, 1), (1, 1), (0, 0)), mode="edge")
    low, high = small.copy(), small.copy()
    for i in range(3):
        for j in range(3):
            moved = padded[:, i : i + SIDE, j : j + SIDE]
            np.minimum(low, moved, out=low)
            np.maximum(high, moved, out=high)
    return low, high


def _difference(small, low, high, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    one, two = small[x].astype(np.int16), small[y].astype(np.int16)
    outside = np.maximum(one - high[y], low[y] - one)
    np.maximum(outside, two - high[x], out=outside)
    np.maximum(outside, low[x] - two, out=outside)
    return np.clip(outside.max(axis=3), 0, CAP).mean(axis=(1, 2), dtype=np.float32)


def _scales(total: int, a: np.ndarray, b: np.ndarray, difference: np.ndarray) -> np.ndarray:
    """Distância até a vizinha número RANK. Quem tem poucas vizinhas não está numa cena repetida."""
    ends = np.concatenate([a, b])
    values = np.concatenate([difference, difference])
    order = np.lexsort((values, ends))
    ends, values = ends[order], values[order]
    start = np.searchsorted(ends, np.arange(total))
    stop = np.searchsorted(ends, np.arange(total), side="right")
    scale = np.full(total, CAP, dtype=np.float32)
    enough = stop - start >= RANK
    scale[enough] = values[start[enough] + RANK - 1]
    return scale

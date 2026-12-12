"""Read the source text incrementally, a fixed number of characters at a time."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Chunk:
    index: int  # 0-based position of the chunk in the file
    start: int  # character offset of the first character (inclusive)
    end: int  # character offset just past the last character (exclusive)
    text: str


def iter_chunks(path: Path, size: int, *, repeat: bool = False) -> Iterator[Chunk]:
    """Yield consecutive chunks of `size` characters; the last one may be shorter.

    The file is read lazily with `read(size)`, and newline="" keeps line endings
    exactly as stored so offsets always point at the same characters in the file.

    With `repeat`, the text starts again from the beginning whenever it ends, so the
    chunks never run out and every one is full; a chunk may span the seam. Offsets then
    count characters in that endless text.
    """
    if size < 1:
        raise ValueError(f"chunk size must be >= 1, got {size}")
    if repeat:
        yield from _repeating(path, size)
        return
    with path.open("r", encoding="utf-8", newline="") as source:
        index = 0
        start = 0
        while text := source.read(size):
            yield Chunk(index=index, start=start, end=start + len(text), text=text)
            index += 1
            start += len(text)


def _repeating(path: Path, size: int) -> Iterator[Chunk]:
    with path.open("r", encoding="utf-8", newline="") as source:
        whole = source.read()
    if not whole:
        return
    index = 0
    while True:
        start = index * size
        offset = start % len(whole)
        text = ""
        while len(text) < size:
            text += whole[offset : offset + size - len(text)]
            offset = 0
        yield Chunk(index=index, start=start, end=start + size, text=text)
        index += 1

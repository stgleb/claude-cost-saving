from itertools import islice
from pathlib import Path

import pytest

from cache_demo.chunks import Chunk, iter_chunks

BOOK = Path(__file__).resolve().parent.parent / "alice_in_wonderland.txt"


def write(tmp_path: Path, content: str) -> Path:
    path = tmp_path / "source.txt"
    path.write_bytes(content.encode("utf-8"))
    return path


def test_chunks_cover_the_file_in_order_with_offsets(tmp_path):
    path = write(tmp_path, "abcdefghij")

    assert list(iter_chunks(path, 4)) == [
        Chunk(index=0, start=0, end=4, text="abcd"),
        Chunk(index=1, start=4, end=8, text="efgh"),
        Chunk(index=2, start=8, end=10, text="ij"),
    ]


def test_line_endings_are_kept_verbatim_so_offsets_match_the_file(tmp_path):
    path = write(tmp_path, "ab\r\ncd\n")

    assert [chunk.text for chunk in iter_chunks(path, 3)] == ["ab\r", "\ncd", "\n"]


def test_chunk_size_counts_characters_not_bytes(tmp_path):
    path = write(tmp_path, "héllo wörld")

    assert [chunk.text for chunk in iter_chunks(path, 4)] == ["héll", "o wö", "rld"]


def test_empty_file_yields_no_chunks(tmp_path):
    path = write(tmp_path, "")

    assert list(iter_chunks(path, 1024)) == []


def test_chunk_larger_than_the_file_yields_the_whole_file_once(tmp_path):
    path = write(tmp_path, "hello")

    assert list(iter_chunks(path, 100)) == [Chunk(index=0, start=0, end=5, text="hello")]


def test_chunk_size_must_be_positive(tmp_path):
    path = write(tmp_path, "hello")

    with pytest.raises(ValueError):
        list(iter_chunks(path, 0))


def test_the_book_splits_into_146_chunks_of_1024_characters():
    # 148,574 characters = 145 full chunks of 1024 + one final chunk of 94.
    chunks = list(iter_chunks(BOOK, 1024))

    assert len(chunks) == 146
    assert chunks[0].text.startswith("Alice's Adventures in Wonderland")
    assert all(len(chunk.text) == 1024 for chunk in chunks[:-1])
    assert (chunks[-1].start, chunks[-1].end, len(chunks[-1].text)) == (148480, 148574, 94)


def test_with_repeat_the_text_starts_again_after_the_end(tmp_path):
    path = write(tmp_path, "abcde")

    chunks = list(islice(iter_chunks(path, 3, repeat=True), 4))

    assert [c.text for c in chunks] == ["abc", "dea", "bcd", "eab"]
    assert [(c.index, c.start, c.end) for c in chunks] == [(0, 0, 3), (1, 3, 6), (2, 6, 9),
                                                            (3, 9, 12)]


def test_repeat_on_an_empty_file_yields_nothing(tmp_path):
    assert list(iter_chunks(write(tmp_path, ""), 3, repeat=True)) == []

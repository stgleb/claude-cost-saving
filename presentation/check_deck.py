# /// script
# requires-python = ">=3.10"
# dependencies = ["python-pptx>=1.0.2"]
# ///
"""Check the talk deck that build_deck.py writes. Free: it calls no API.

    uv run presentation/check_deck.py [DECK]

It checks that:
- the main deck (the slides before the one titled "Backup") has 10 to 15 slides;
- the Phil Karlton quote is on a main slide, verbatim;
- every picture README.md embeds is on a main slide, and every chart it only links to is on a
  backup slide, compared by SHA-256, so a picture counts only if its bytes are unchanged;
- every slide has a title and speaker notes;
- no shape reaches past the slide edge;
- no text is set below 10 pt.

Exit codes: 0 every check passed, 1 a check failed, 2 the deck is missing or unreadable.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
import zipfile
from pathlib import Path

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.exc import PackageNotFoundError
from pptx.util import Pt

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
DEFAULT_DECK = HERE / "cache-invalidation-priced.pptx"

QUOTE = (
    "There are only two hard things in Computer Science: "
    "cache invalidation and naming things."
)
AUTHOR = "Phil Karlton"
BACKUP_TITLE = "Backup"
MAIN_SLIDE_COUNT = range(10, 16)
MIN_FONT = Pt(10)

# README.md embeds two pictures from other sites; these are their local copies.
REMOTE_COPIES = {
    "key-value-caching_.png": HERE / "assets" / "kv-caching-nvidia.png",
    "prompt-caching-prefix": HERE / "assets" / "prompt-caching-prefix.png",
}

EMBEDDED_LOCAL = re.compile(r"!\[[^\]]*\]\((images/[^)\s]+)\)")
EMBEDDED_REMOTE = re.compile(r"!\[[^\]]*\]\((https?://[^)\s]+)\)")
LINKED_LOCAL = re.compile(r"(?<!!)\[[^\]]*\]\((images/[^)\s]+\.png)\)")


def readme_pictures(readme: str) -> tuple[dict[str, Path], dict[str, Path], list[str]]:
    """Return (embedded, linked, problems); each maps the README reference to a local file."""
    problems: list[str] = []
    embedded = {rel: REPO / rel for rel in EMBEDDED_LOCAL.findall(readme)}
    for url in EMBEDDED_REMOTE.findall(readme):
        copy = next((path for key, path in REMOTE_COPIES.items() if key in url), None)
        if copy is None:
            problems.append(f"README.md embeds {url}, which has no copy in presentation/assets/")
        else:
            embedded[url] = copy
    linked = {rel: REPO / rel for rel in LINKED_LOCAL.findall(readme)}
    return embedded, linked, problems


def iter_shapes(shapes):
    for shape in shapes:
        yield shape
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from iter_shapes(shape.shapes)


def text_frames(slide):
    for shape in iter_shapes(slide.shapes):
        if shape.has_text_frame:
            yield shape.text_frame
        if getattr(shape, "has_table", False) and shape.has_table:
            for row in shape.table.rows:
                for cell in row.cells:
                    yield cell.text_frame


def flat_text(slide) -> str:
    return " ".join(" ".join(tf.text for tf in text_frames(slide)).split())


def title_of(slide) -> str:
    title = slide.shapes.title
    return title.text_frame.text.strip() if title is not None else ""


def picture_hashes(slides) -> set[str]:
    return {
        hashlib.sha256(shape.image.blob).hexdigest()
        for slide in slides
        for shape in iter_shapes(slide.shapes)
        if shape.shape_type == MSO_SHAPE_TYPE.PICTURE
    }


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def small_fonts(slide) -> list[str]:
    found = []
    for tf in text_frames(slide):
        for paragraph in tf.paragraphs:
            sizes = [paragraph.font.size] + [run.font.size for run in paragraph.runs]
            if any(size is not None and size < MIN_FONT for size in sizes):
                found.append(paragraph.text[:40] or "(empty paragraph)")
    for shape in iter_shapes(slide.shapes):
        if getattr(shape, "has_chart", False) and shape.has_chart:
            chart = shape.chart
            fonts = [chart.font]
            if chart.has_legend:
                fonts.append(chart.legend.font)
            for axis_name in ("category_axis", "value_axis"):
                try:
                    fonts.append(getattr(chart, axis_name).tick_labels.font)
                except ValueError:  # the chart type has no such axis
                    pass
            if any(font.size is not None and font.size < MIN_FONT for font in fonts):
                found.append(f"chart {shape.name!r}")
    return found


def outside(slide, width: int, height: int) -> list[str]:
    found = []
    for shape in slide.shapes:
        if None in (shape.left, shape.top, shape.width, shape.height):
            continue
        if (
            shape.left < 0
            or shape.top < 0
            or shape.left + shape.width > width
            or shape.top + shape.height > height
        ):
            found.append(shape.name)
    return found


def check(deck: Path) -> list[str]:
    """Return one line per failed check; print one line per passed check."""
    failures: list[str] = []

    def result(ok: bool, passed: str, failed: str) -> None:
        if ok:
            print(f"ok    {passed}")
        else:
            failures.append(failed)
            print(f"FAIL  {failed}")

    prs = Presentation(str(deck))
    slides = list(prs.slides)
    titles = [title_of(slide) for slide in slides]
    backup_at = next((i for i, t in enumerate(titles) if t == BACKUP_TITLE), len(slides))
    main, backup = slides[:backup_at], slides[backup_at:]
    number = {id(slide): i for i, slide in enumerate(slides, start=1)}

    result(
        len(main) in MAIN_SLIDE_COUNT,
        f"the main deck has {len(main)} slides, the backup {len(backup)}",
        f"the main deck has {len(main)} slides; it needs {MAIN_SLIDE_COUNT.start}"
        f" to {MAIN_SLIDE_COUNT.stop - 1}",
    )

    quoted = [number[id(s)] for s in main if QUOTE in flat_text(s) and AUTHOR in flat_text(s)]
    result(
        bool(quoted),
        f"the Karlton quote is on slide {quoted[0] if quoted else '?'}",
        "no main slide has the Phil Karlton quote verbatim with his name",
    )

    embedded, linked, problems = readme_pictures((REPO / "README.md").read_text("utf-8"))
    for problem in problems:
        result(False, "", problem)
    for wanted, slides_to_search, where in (
        (embedded, main, "main"),
        (linked, backup, "backup"),
    ):
        on_slides = picture_hashes(slides_to_search)
        missing = [
            ref for ref, path in wanted.items()
            if not path.is_file() or file_hash(path) not in on_slides
        ]
        kind = "embeds" if wanted is embedded else "links to"
        result(
            not missing,
            f"all {len(wanted)} pictures README.md {kind} are on {where} slides",
            f"README.md {kind} pictures that no {where} slide shows: {', '.join(missing)}",
        )

    untitled = [number[id(s)] for s in slides if not title_of(s)]
    result(not untitled, "every slide has a title", f"slides without a title: {untitled}")

    no_notes = [
        number[id(s)] for s in slides
        if not (s.has_notes_slide and s.notes_slide.notes_text_frame.text.strip())
    ]
    result(not no_notes, "every slide has speaker notes", f"slides without notes: {no_notes}")

    off = {
        number[id(s)]: names
        for s in slides
        if (names := outside(s, prs.slide_width, prs.slide_height))
    }
    result(not off, "no shape reaches past the slide edge", f"shapes past the edge: {off}")

    tiny = {number[id(s)]: found for s in slides if (found := small_fonts(s))}
    result(not tiny, "no text under 10 pt", f"text under 10 pt: {tiny}")

    return failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("deck", nargs="?", type=Path, default=DEFAULT_DECK)
    args = parser.parse_args(argv)
    if not args.deck.is_file():
        print(f"error: {args.deck} does not exist; run build_deck.py first", file=sys.stderr)
        return 2
    try:
        failures = check(args.deck)
    except (PackageNotFoundError, zipfile.BadZipFile, KeyError) as error:
        print(f"error: cannot read {args.deck}: {error}", file=sys.stderr)
        return 2
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

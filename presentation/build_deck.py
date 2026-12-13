# /// script
# requires-python = ">=3.10"
# dependencies = ["python-pptx>=1.0.2"]
# ///
"""Build the talk deck "Cache invalidation, priced" from README.md's figures and data/.

    uv run presentation/build_deck.py [--out PATH]

Writes presentation/cache-invalidation-priced.pptx: 15 main slides, then backup slides, each
with speaker notes. Free: it reads files and calls no API. Check the result with
check_deck.py.

Figures on the slides are copied from README.md (each block names its README section). The
title-slide totals and the two native charts are read from data/ at build time, and the
builder stops if data/ no longer matches the README figures the slides quote.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from PIL import Image
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_LEGEND_POSITION, XL_TICK_MARK
from pptx.enum.dml import MSO_LINE_DASH_STYLE
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.opc.constants import RELATIONSHIP_TYPE as RT
from pptx.oxml.ns import qn
from pptx.util import Emu, Inches, Pt
from lxml import etree

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
DATA = REPO / "data"
IMAGES = REPO / "images"
ASSETS = HERE / "assets"
DEFAULT_OUT = HERE / "cache-invalidation-priced.pptx"

# --- Look -----------------------------------------------------------------------------------

NAVY = "14213D"  # dominant dark: title, quote and closing slides, code card
INK = "191919"  # primary text (the charts' title ink)
MUTED = "666666"  # secondary text (the charts' axis ink)
SOFT = "C9D3E6"  # secondary text on navy
WHITE = "FFFFFF"
CARD = "F3F4F6"  # card fill on white slides
RULE = "C2C2C2"  # rules and baselines
GRID = "E7E7E7"  # chart gridlines
GREEN = "1A7F37"  # money saved, on white
GREEN_ON_DARK = "57D68D"  # money saved, on navy
RED = "C0392B"  # money wasted, on white
NAVY_SOFT = "24365A"  # quiet blocks on navy

# Chart series: the dataviz reference palette's first four categorical slots, in order.
# validate_palette.js: all checks pass (worst adjacent CVD dE 11.8); slots 2-4 sit under 3:1
# on white, so the charts carry a legend, direct labels on big segments and a notes table.
SERIES = ["257DE0", "F47230", "00B894", "F2A600"]

HEAD = "Georgia"
BODY = "Arial"
MONO = "Courier New"

SLIDE_W, SLIDE_H = 13.333, 7.5
X0 = 0.6  # left margin
X1 = SLIDE_W - 0.6  # right edge of the content
CONTENT_W = X1 - X0
KICKER_Y = 0.42
TITLE_Y, TITLE_H = 0.72, 0.72
CONTENT_Y = 1.75
CONTENT_BOTTOM = 6.72
FOOTER_Y = 6.98

TITLE_SIZE = 36
BODY_SIZE = 18
SMALL_SIZE = 15
CAPTION_SIZE = 13
FOOTER_SIZE = 11

ALIGN = {"l": PP_ALIGN.LEFT, "c": PP_ALIGN.CENTER, "r": PP_ALIGN.RIGHT}
ANCHOR = {"t": MSO_ANCHOR.TOP, "m": MSO_ANCHOR.MIDDLE, "b": MSO_ANCHOR.BOTTOM}

QUOTE = (
    "There are only two hard things in Computer Science: "
    "cache invalidation and naming things."
)


def rgb(hex_color: str) -> RGBColor:
    return RGBColor.from_string(hex_color)


# --- Data -----------------------------------------------------------------------------------


def one_run(pattern: str) -> dict:
    """Load the single experiment file in data/ whose name matches pattern."""
    matches = sorted(DATA.glob(f"*_{pattern}_*.json"))
    if len(matches) != 1:
        raise SystemExit(f"expected one data file for {pattern!r}, found {len(matches)}")
    return json.loads(matches[0].read_text("utf-8"))


def turns(run: dict) -> list[dict]:
    return [entry for entry in run["iterations"] if entry.get("kind", "turn") == "turn"]


def resend_ratio(run: dict) -> float:
    prompts = [entry["usage"]["prompt_tokens"] for entry in turns(run)]
    return sum(prompts) / prompts[-1]


def load_facts() -> dict:
    files = sorted(DATA.glob("*.json"))
    runs = [json.loads(path.read_text("utf-8")) for path in files]
    facts = {
        "runs": len(runs),
        "total": sum(run["summary"]["cost_usd"]["total"] for run in runs),
        "resend": one_run("claude-opus-5-5_medium_1h_chunk1024_iter20"),
        "modes": {
            mode: one_run(f"claude-opus-5-5_medium_{mode}_chunk1024_iter20")["summary"]["cost_usd"]
            for mode in ("none", "1h", "miss")
        },
    }
    # The slides quote these README figures; stop if data/ disagrees with them.
    expected = {
        "20-turn resend ratio": (round(resend_ratio(facts["resend"]), 1), 10.6),
        "50-turn resend ratio": (
            round(resend_ratio(one_run(
                "claude-opus-5-5_xhigh_1h_bounded_chunk12000_iter50_idle-no-break-b25")), 1),
            25.4,
        ),
        "Opus medium none total": (round(facts["modes"]["none"]["total"], 2), 0.41),
        "Opus medium 1h total": (round(facts["modes"]["1h"]["total"], 2), 0.13),
        "Opus medium miss total": (round(facts["modes"]["miss"]["total"], 2), 0.75),
    }
    wrong = {name: pair for name, pair in expected.items() if pair[0] != pair[1]}
    if wrong:
        raise SystemExit(f"data/ no longer matches the slides: {wrong}")
    return facts


# --- Text -----------------------------------------------------------------------------------


def para(*runs, **options) -> dict:
    """A paragraph: runs are strings or run() dicts; options override the box defaults."""
    return {"runs": list(runs), **options}


def run(text: str, **options) -> dict:
    return {"text": text, **options}


_BULLET_TAGS = (
    "a:buClrTx", "a:buClr", "a:buSzTx", "a:buSzPct", "a:buSzPts",
    "a:buFontTx", "a:buFont", "a:buNone", "a:buAutoNum", "a:buChar", "a:buBlip",
)
_AFTER_BULLETS = ("a:tabLst", "a:defRPr", "a:extLst")


def set_bullet(paragraph, char: str, color: str, indent: float) -> None:
    p_pr = paragraph._p.get_or_add_pPr()
    p_pr.set("marL", str(int(Inches(indent))))
    p_pr.set("indent", str(-int(Inches(indent))))
    for tag in _BULLET_TAGS:
        for element in p_pr.findall(qn(tag)):
            p_pr.remove(element)
    colour = p_pr.makeelement(qn("a:buClr"), {})
    colour.append(colour.makeelement(qn("a:srgbClr"), {"val": color}))
    new = [
        colour,
        p_pr.makeelement(qn("a:buFont"), {"typeface": BODY}),
        p_pr.makeelement(qn("a:buChar"), {"char": char}),
    ]
    anchor = next(
        (p_pr.find(qn(tag)) for tag in _AFTER_BULLETS if p_pr.find(qn(tag)) is not None), None
    )
    for element in new:
        if anchor is not None:
            anchor.addprevious(element)
        else:
            p_pr.append(element)


def fill_text(text_frame, paragraphs, **defaults) -> None:
    base = {
        "size": BODY_SIZE, "color": INK, "font": BODY, "bold": False, "italic": False,
        "align": "l", "line": 1.08, "after": 0, "before": 0, "bullet": None,
        "bullet_color": INK, "indent": 0.28, "spacing": None,
    }
    base.update(defaults)
    for index, item in enumerate(paragraphs):
        paragraph = text_frame.paragraphs[0] if index == 0 else text_frame.add_paragraph()
        spec = item if isinstance(item, dict) else {"runs": [item]}
        options = {**base, **{key: value for key, value in spec.items() if key != "runs"}}
        paragraph.alignment = ALIGN[options["align"]]
        paragraph.line_spacing = options["line"]
        paragraph.space_after = Pt(options["after"])
        paragraph.space_before = Pt(options["before"])
        if options["bullet"]:
            set_bullet(paragraph, options["bullet"], options["bullet_color"], options["indent"])
        for piece in spec["runs"]:
            run_spec = {**options, **(piece if isinstance(piece, dict) else {"text": piece})}
            text_run = paragraph.add_run()
            text_run.text = run_spec["text"]
            font = text_run.font
            font.name = run_spec["font"]
            font.size = Pt(run_spec["size"])
            font.bold = run_spec["bold"]
            font.italic = run_spec["italic"]
            font.color.rgb = rgb(run_spec["color"])
            if run_spec["spacing"]:
                text_run._r.get_or_add_rPr().set("spc", str(int(run_spec["spacing"] * 100)))


def prepare_frame(text_frame, anchor: str = "t", wrap: bool = True) -> None:
    text_frame.word_wrap = wrap
    text_frame.auto_size = MSO_AUTO_SIZE.NONE
    text_frame.vertical_anchor = ANCHOR[anchor]
    for side in ("left", "right", "top", "bottom"):
        setattr(text_frame, f"margin_{side}", Emu(0))


def set_name(shape, name: str) -> None:
    try:
        shape.name = name
    except AttributeError:
        shape._element.xpath("./*[1]/p:cNvPr")[0].set("name", name)


def text(slide, x, y, w, h, paragraphs, *, name, anchor="t", wrap=True, **defaults):
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    set_name(box, name)
    prepare_frame(box.text_frame, anchor, wrap)
    fill_text(box.text_frame, paragraphs, **defaults)
    return box


def set_title(slide, title_text, *, x=X0, y=TITLE_Y, w=CONTENT_W, h=TITLE_H, **defaults):
    title = slide.shapes.title
    title.left, title.top, title.width, title.height = Inches(x), Inches(y), Inches(w), Inches(h)
    text_frame = title.text_frame
    text_frame.clear()
    prepare_frame(text_frame, "t")
    options = {"size": TITLE_SIZE, "font": HEAD, "bold": True, "color": INK, "line": 1.0}
    options.update(defaults)
    items = title_text if isinstance(title_text, list) else [title_text]
    fill_text(text_frame, items, **options)
    return title


def kicker(slide, label: str, color: str = GREEN, y: float = KICKER_Y) -> None:
    text(slide, X0, y, CONTENT_W, 0.3, [label], name="Kicker", size=13, bold=True,
         color=color, spacing=1.5)


def footer(slide, source: str, number: int) -> None:
    text(slide, X0, FOOTER_Y, CONTENT_W - 1.0, 0.3, [source], name="Source", size=FOOTER_SIZE,
         color=MUTED)
    box = slide.shapes.add_textbox(Inches(X1 - 0.8), Inches(FOOTER_Y), Inches(0.8), Inches(0.3))
    set_name(box, "Slide number")
    prepare_frame(box.text_frame, "t", wrap=False)
    paragraph = box.text_frame.paragraphs[0]
    paragraph.alignment = PP_ALIGN.RIGHT
    field = paragraph._p.makeelement(
        qn("a:fld"), {"id": "{7D1C6A52-9C1E-4B8A-A4F0-2B6E3D5C9A10}", "type": "slidenum"}
    )
    r_pr = field.makeelement(qn("a:rPr"), {"lang": "en-US", "sz": str(FOOTER_SIZE * 100)})
    fill = r_pr.makeelement(qn("a:solidFill"), {})
    fill.append(fill.makeelement(qn("a:srgbClr"), {"val": MUTED}))
    r_pr.append(fill)
    r_pr.append(r_pr.makeelement(qn("a:latin"), {"typeface": BODY}))
    field.append(r_pr)
    number_text = field.makeelement(qn("a:t"), {})
    number_text.text = str(number)
    field.append(number_text)
    end = paragraph._p.find(qn("a:endParaRPr"))
    if end is not None:
        end.addprevious(field)
    else:
        paragraph._p.append(field)


def notes(slide, body: str) -> None:
    slide.notes_slide.notes_text_frame.text = " ".join(body.split())


# --- Shapes ---------------------------------------------------------------------------------


def card(slide, x, y, w, h, *, fill=CARD, name="Card", radius=0.06):
    shape = slide.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGLE, Inches(x), Inches(y), Inches(w), Inches(h)
    )
    set_name(shape, name)
    shape.adjustments[0] = radius
    shape.fill.solid()
    shape.fill.fore_color.rgb = rgb(fill)
    shape.line.fill.background()
    shape.shadow.inherit = False
    return shape


def dot(slide, x, y, d, label: str, *, fill=NAVY, color=WHITE, name="Number"):
    shape = slide.shapes.add_shape(MSO_SHAPE.OVAL, Inches(x), Inches(y), Inches(d), Inches(d))
    set_name(shape, name)
    shape.fill.solid()
    shape.fill.fore_color.rgb = rgb(fill)
    shape.line.fill.background()
    shape.shadow.inherit = False
    prepare_frame(shape.text_frame, "m", wrap=False)
    fill_text(shape.text_frame, [label], size=15, bold=True, color=color, align="c")
    return shape


def dashed_rule(slide, x, y, w, *, color=RULE, name="Rule"):
    line = slide.shapes.add_connector(
        MSO_CONNECTOR.STRAIGHT, Inches(x), Inches(y), Inches(x + w), Inches(y)
    )
    set_name(line, name)
    line.line.color.rgb = rgb(color)
    line.line.width = Pt(1.25)
    line.line.dash_style = MSO_LINE_DASH_STYLE.DASH
    return line


def picture(slide, path: Path, x, y, w, h, *, alt: str, name: str, align="c", valign="t"):
    """Place a picture as large as fits the box, keeping its aspect ratio."""
    with Image.open(path) as image:
        px_w, px_h = image.size
    scale = min(w / px_w, h / px_h)
    pic_w, pic_h = px_w * scale, px_h * scale
    left = {"l": x, "c": x + (w - pic_w) / 2, "r": x + w - pic_w}[align]
    top = {"t": y, "m": y + (h - pic_h) / 2, "b": y + h - pic_h}[valign]
    pic = slide.shapes.add_picture(
        str(path), Inches(left), Inches(top), Inches(pic_w), Inches(pic_h)
    )
    set_name(pic, name)
    pic._element.nvPicPr.cNvPr.set("descr", alt)
    return pic, (left, top, pic_w, pic_h)


# --- Tables ---------------------------------------------------------------------------------

NO_STYLE_NO_GRID = "{2D5ABB26-0587-4C30-8999-92F81FD0307C}"
_AFTER_BORDERS = {
    qn(tag) for tag in (
        "a:lnTlToBr", "a:lnBlToTr", "a:cell3D", "a:noFill", "a:solidFill", "a:gradFill",
        "a:blipFill", "a:pattFill", "a:grpFill", "a:headers", "a:extLst",
    )
}


def bottom_border(cell, color: str, width_pt: float) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    for element in tc_pr.findall(qn("a:lnB")):
        tc_pr.remove(element)
    line = tc_pr.makeelement(qn("a:lnB"), {"w": str(int(Pt(width_pt))), "cmpd": "sng"})
    fill = line.makeelement(qn("a:solidFill"), {})
    fill.append(fill.makeelement(qn("a:srgbClr"), {"val": color}))
    line.append(fill)
    line.append(line.makeelement(qn("a:prstDash"), {"val": "solid"}))
    anchor = next((element for element in tc_pr if element.tag in _AFTER_BORDERS), None)
    if anchor is not None:
        anchor.addprevious(line)
    else:
        tc_pr.append(line)


def table(slide, x, y, widths, rows, *, name, row_h=0.5, header_h=0.48, size=BODY_SIZE,
          header_size=13, cell_styles=None):
    """rows[0] is the header. cell_styles maps (row, col) to run options for that cell."""
    cell_styles = cell_styles or {}
    shape = slide.shapes.add_table(
        len(rows), len(widths), Inches(x), Inches(y), Inches(sum(widths)),
        Inches(header_h + row_h * (len(rows) - 1)),
    )
    set_name(shape, name)
    grid = shape.table
    grid._tbl.tblPr.find(qn("a:tableStyleId")).text = NO_STYLE_NO_GRID
    grid.first_row = True
    grid.horz_banding = False
    for col, width in enumerate(widths):
        grid.columns[col].width = Inches(width)
    for row_index, values in enumerate(rows):
        grid.rows[row_index].height = Inches(header_h if row_index == 0 else row_h)
        for col, value in enumerate(values):
            cell = grid.cell(row_index, col)
            cell.margin_left = Inches(0.12 if col == 0 else 0.1)
            cell.margin_right = Inches(0.1)
            cell.margin_top = cell.margin_bottom = Inches(0.04)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.text_frame.word_wrap = True
            if row_index == 0:
                cell.fill.solid()
                cell.fill.fore_color.rgb = rgb(CARD)
                style = {"size": header_size, "bold": True, "color": MUTED}
            else:
                cell.fill.background()
                style = {"size": size, "color": INK}
            style.update(cell_styles.get((row_index, col), {}))
            fill_text(cell.text_frame, [value], **style)
            bottom_border(cell, RULE if row_index == 0 else GRID, 1.0)
    return shape


# --- Charts ---------------------------------------------------------------------------------


def style_chart(chart, title: str) -> None:
    chart.font.name = BODY
    chart.font.size = Pt(12)
    chart.font.color.rgb = rgb(MUTED)
    chart.has_title = True
    chart.chart_title.text_frame.text = title
    title_run = chart.chart_title.text_frame.paragraphs[0].runs[0]
    title_run.font.size = Pt(14)
    title_run.font.bold = True
    title_run.font.color.rgb = rgb(INK)
    chart.has_legend = True
    chart.legend.position = XL_LEGEND_POSITION.TOP
    chart.legend.include_in_layout = False
    chart.legend.font.size = Pt(13)
    chart.legend.font.color.rgb = rgb(INK)
    values = chart.value_axis
    values.has_major_gridlines = True
    values.major_gridlines.format.line.color.rgb = rgb(GRID)
    values.major_gridlines.format.line.width = Pt(0.75)
    values.format.line.fill.background()
    values.major_tick_mark = XL_TICK_MARK.NONE
    values.minor_tick_mark = XL_TICK_MARK.NONE
    values.tick_labels.font.size = Pt(12)
    values.tick_labels.font.color.rgb = rgb(MUTED)
    categories = chart.category_axis
    categories.format.line.color.rgb = rgb(RULE)
    categories.major_tick_mark = XL_TICK_MARK.NONE
    categories.minor_tick_mark = XL_TICK_MARK.NONE
    categories.tick_labels.font.size = Pt(12)
    categories.tick_labels.font.color.rgb = rgb(MUTED)


def colour_series(chart, colours) -> None:
    for series, colour in zip(chart.plots[0].series, colours):
        series.invert_if_negative = False
        series.format.fill.solid()
        series.format.fill.fore_color.rgb = rgb(colour)
        series.format.line.color.rgb = rgb(WHITE)  # the 2 px surface gap between segments
        series.format.line.width = Pt(1.5)


def label_point(series, index: int, label: str, colour: str = WHITE) -> None:
    data_label = series.points[index].data_label
    data_label.has_text_frame = True
    data_label.text_frame.text = label
    data_label.position = XL_LABEL_POSITION.CENTER
    label_run = data_label.text_frame.paragraphs[0].runs[0]
    label_run.font.size = Pt(13)
    label_run.font.bold = True
    label_run.font.color.rgb = rgb(colour)


# --- Theme ----------------------------------------------------------------------------------

A = "http://schemas.openxmlformats.org/drawingml/2006/main"
THEME_COLOURS = {
    "dk1": INK, "lt1": WHITE, "dk2": NAVY, "lt2": CARD,
    "accent1": SERIES[0], "accent2": SERIES[1], "accent3": SERIES[2], "accent4": SERIES[3],
    "accent5": GREEN, "accent6": RED, "hlink": SERIES[0], "folHlink": "6A4CE2",
}


def apply_theme(prs) -> None:
    """Write the deck's fonts and colours into the master's theme, so new text matches."""
    part = prs.slide_master.part.part_related_by(RT.THEME)
    root = part._element if hasattr(part, "_element") else etree.fromstring(part.blob)
    ns = {"a": A}
    root.find(".//a:fontScheme", ns).set("name", "Cache invalidation, priced")
    root.find(".//a:fontScheme/a:majorFont/a:latin", ns).set("typeface", HEAD)
    root.find(".//a:fontScheme/a:minorFont/a:latin", ns).set("typeface", BODY)
    scheme = root.find(".//a:clrScheme", ns)
    scheme.set("name", "Cache invalidation, priced")
    for slot, value in THEME_COLOURS.items():
        element = scheme.find(f"a:{slot}", ns)
        for child in list(element):
            element.remove(child)
        etree.SubElement(element, f"{{{A}}}srgbClr", val=value)
    if not hasattr(part, "_element"):
        part._blob = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def widen_layouts(prs, factor: float) -> None:
    """Stretch the 4:3 template's master and layout placeholders to the 16:9 width."""
    shapes = list(prs.slide_master.placeholders)
    for layout in prs.slide_layouts:
        shapes.extend(layout.placeholders)
    for shape in shapes:
        if shape._element.xfrm is not None:
            shape.left = int(shape.left * factor)
            shape.width = int(shape.width * factor)


# --- Slides ---------------------------------------------------------------------------------


class Deck:
    def __init__(self) -> None:
        self.prs = Presentation()
        old_width = self.prs.slide_width
        self.prs.slide_width = Inches(SLIDE_W)
        self.prs.slide_height = Inches(SLIDE_H)
        widen_layouts(self.prs, self.prs.slide_width / old_width)
        apply_theme(self.prs)
        self.layout = self.prs.slide_layouts.get_by_name("Title Only")
        self.count = 0

    def slide(self, *, dark: bool = False):
        slide = self.prs.slides.add_slide(self.layout)
        self.count += 1
        if dark:
            slide.background.fill.solid()
            slide.background.fill.fore_color.rgb = rgb(NAVY)
        return slide


def receipt(slide, x, y, w, header, rows, *, wins, saved_label="Saved", saved=""):
    """The receipt card: rows of (label, sublabel or None, amount, colour), then the saving.

    Returns the card's bottom edge."""
    pad, row_h, sub_h, gap, amount_w, saved_w = 0.25, 0.44, 0.27, 0.08, 1.9, 1.6
    height = pad + 0.42
    for _, sub, _, _ in rows:
        height += row_h + (sub_h if sub else 0) + gap
    height += 0.22 + row_h + 0.66 + pad
    card(slide, x, y, w, height, name="Receipt card")
    inner_x, inner_w = x + pad, w - 2 * pad
    amount_x = x + w - pad - amount_w
    cy = y + pad
    text(slide, inner_x, cy, inner_w, 0.3, [header], name="Receipt header", size=12,
         bold=True, color=MUTED, spacing=1.5)
    cy += 0.42
    for label, sub, amount, colour in rows:
        text(slide, inner_x, cy + 0.06, inner_w - amount_w - 0.1, 0.36, [label],
             name="Receipt label", size=BODY_SIZE)
        text(slide, amount_x, cy, amount_w, row_h, [amount], name="Receipt amount", size=24,
             bold=True, font=MONO, color=colour, align="r", line=1.0)
        cy += row_h
        if sub:
            text(slide, inner_x, cy - 0.04, inner_w, sub_h, [sub], name="Receipt sublabel",
                 size=CAPTION_SIZE, color=MUTED)
            cy += sub_h
        cy += gap
    dashed_rule(slide, inner_x, cy + 0.08, inner_w, name="Receipt rule")
    cy += 0.22
    text(slide, inner_x, cy + 0.08, inner_w - amount_w - 0.1, 0.34, [wins[0]],
         name="Receipt label", size=SMALL_SIZE + 1)
    text(slide, amount_x, cy, amount_w, row_h, [wins[1]], name="Receipt amount", size=20,
         bold=True, font=MONO, align="r", line=1.0)
    cy += row_h
    text(slide, inner_x, cy + 0.17, inner_w - saved_w - 0.1, 0.4, [saved_label],
         name="Receipt label", size=BODY_SIZE, bold=True)
    text(slide, x + w - pad - saved_w, cy, saved_w, 0.66, [saved], name="Receipt saving",
         size=40, bold=True, color=GREEN, align="r", line=1.0)
    return y + height


def stat(slide, x, y, w, number, label, *, number_size=48, colour=INK, label_colour=MUTED,
         label_size=SMALL_SIZE, label_h=0.6, name="Stat"):
    number_h = number_size / 72 * 1.22
    text(slide, x, y, w, number_h, [number], name=f"{name} number", size=number_size,
         bold=True, color=colour, line=1.0)
    text(slide, x, y + number_h, w, label_h, [label], name=f"{name} label", size=label_size,
         color=label_colour)
    return y + number_h + label_h


def slide_title(deck: Deck, facts: dict) -> None:
    slide = deck.slide(dark=True)
    kicker(slide, "PROMPT CACHING ON CLAUDE, MEASURED", color=GREEN_ON_DARK, y=2.05)
    set_title(slide, "Cache invalidation, priced", x=0.9, y=2.45, w=11.5, h=1.2, size=60,
              color=WHITE)
    text(slide, 0.9, 3.8, 10.6, 1.0, [
        f"{facts['runs']} runs of Alice's Adventures in Wonderland through Claude Opus, "
        f"Sonnet and Haiku 5.5 and Fable 5.2, for ${facts['total']:.2f} in API calls",
    ], name="Subtitle", size=22, color=SOFT, line=1.15)
    for i in range(9):  # a prefix read from cache, then one new block
        block = card(slide, 0.9 + i * 0.5, 5.3, 0.42, 0.42, name="Token block", radius=0.18,
                     fill=GREEN_ON_DARK if i == 8 else NAVY_SOFT)
        block.text_frame.text = ""
    text(slide, 0.9, 6.55, 11.0, 0.35, [
        "Built from README.md and data/ in the claude-cost-saving repository · December 2026",
    ], name="Date line", size=12, color=SOFT)
    notes(slide, f"""
        Over two days we sent Alice's Adventures in Wonderland to Claude one passage at a time,
        in one growing conversation, and recorded what every request cost: {facts['runs']} runs
        across Opus, Sonnet and Haiku 5.5 plus Fable 5.2, ${facts['total']:.2f} of API calls.
        Every number in this talk comes from those run files in data/, or is computed from
        their token counts and marked "computed". (The README's headline and follow-up
        totals say 51 runs and $33.20: they leave out the four Fable comparison runs, $6.16,
        though the README reports one of those pairs.) Prices are from the
        Claude pricing page as of 2026-12-11. The blocks at the bottom are the idea of the
        whole talk: a long prefix you already paid for, read back cheaply, and one new block
        you pay for in full.
    """)


def slide_quote(deck: Deck) -> None:
    slide = deck.slide(dark=True)
    # The mark's visible top lines up with the quote's first line; its box stays left of it.
    text(slide, 0.55, 1.64, 1.0, 2.25, ["“"], name="Quote mark", size=140, font=HEAD,
         bold=True, color=GREEN_ON_DARK, line=1.0)
    set_title(slide, QUOTE, x=1.6, y=1.95, w=10.4, h=2.5, size=40, italic=True, bold=False,
              color=WHITE, line=1.12)
    text(slide, 1.6, 4.6, 8.0, 0.5, ["— Phil Karlton"], name="Attribution", size=22,
         color=SOFT)
    text(slide, 1.6, 5.55, 10.4, 0.5, ["This talk: what the first one costs, in dollars."],
         name="Subline", size=22, color=GREEN_ON_DARK)
    notes(slide, """
        Phil Karlton's line is the oldest joke about caching, and it holds here. Naming we
        won't solve; the tool is called cache-demo. Cache invalidation is the subject: while
        the cache stays valid, most of every request is billed at a fraction of the price;
        when something invalidates it, you pay full price, sometimes double, and nothing
        raises an error. We'll put a dollar figure on both sides, and then list what
        invalidates the cache in Claude Code.
    """)


def slide_resend(deck: Deck, facts: dict) -> None:
    slide = deck.slide()
    set_title(slide, "Every turn pays for the whole history again")
    run_turns = turns(facts["resend"])
    # Each request starts with the previous request's whole prompt; the rest is the reply to
    # it plus the new passage. Counted from prompt sizes, so it holds with or without a cache
    # (turn 1's 479-token prompt was under the 512-token minimum and was never cached).
    prompts = [entry["usage"]["prompt_tokens"] for entry in run_turns]
    history = [0] + prompts[:-1]
    new = [prompt - before for prompt, before in zip(prompts, history)]
    data = CategoryChartData()
    data.categories = [str(entry["iteration"]) for entry in run_turns]
    data.add_series("History sent again", history, number_format="#,##0")
    data.add_series("New this turn", new, number_format="#,##0")
    frame = slide.shapes.add_chart(
        XL_CHART_TYPE.COLUMN_STACKED, Inches(X0), Inches(CONTENT_Y - 0.05), Inches(8.0),
        Inches(5.0), data,
    )
    set_name(frame, "Chart: tokens per request")
    chart = frame.chart
    style_chart(chart, "Tokens sent per request: one 20-turn Opus 5.5 conversation")
    chart.value_axis.tick_labels.number_format = "#,##0"
    chart.value_axis.tick_labels.number_format_is_linked = False
    chart.value_axis.major_unit = 2000
    chart.category_axis.has_title = True
    chart.category_axis.axis_title.text_frame.text = "Turn"
    axis_run = chart.category_axis.axis_title.text_frame.paragraphs[0].runs[0]
    axis_run.font.size = Pt(12)
    axis_run.font.bold = False
    axis_run.font.color.rgb = rgb(MUTED)
    chart.plots[0].gap_width = 45
    chart.plots[0].overlap = 100
    colour_series(chart, SERIES[:2])
    right = 9.05
    y = stat(slide, right, CONTENT_Y, X1 - right, "10.6×",
             "what 20 turns sent, counted against their last prompt", label_h=0.62)
    y = stat(slide, right, y + 0.2, X1 - right, "25.4×",
             "the same count over a 50-turn session", label_h=0.62)
    text(slide, right, y + 0.3, X1 - right, 1.3, [
        "The API keeps no state. A reply is billed once as output, then again as input on "
        "every later turn.",
    ], name="Explanation", size=SMALL_SIZE + 1, line=1.12)
    footer(slide, "Tokens: data/, Opus 5.5 medium 1h, 20 turns of 1,024 characters · "
           "README, “Why a long conversation needs a cache”", deck.count)
    tokens_table = "; ".join(
        f"turn {entry['iteration']}: {h:,} history + {n:,} new"
        for entry, h, n in zip(run_turns, history, new)
    )
    notes(slide, f"""
        The API keeps no state between requests. Each turn sends the whole conversation
        again, and the model processes all of it again. Output turns into input: the reply to
        turn n goes back as history in request n+1, so you pay for it once as output and
        again as input on every later turn. The chart is a real 20-turn run: blue is history
        sent again (the previous request's whole prompt), orange is new (the reply to it plus
        the next passage). Added up, the 20 requests sent 10.6 times their last prompt; the
        50-turn no-break session reached 25.4 times. Without a cache every blue token is billed at the
        full input price. Source: README, "Why a long conversation needs a cache"; prompt
        sizes from the Opus medium 1h run. Values: {tokens_table}.
    """)


def slide_prefill(deck: Deck) -> None:
    slide = deck.slide()
    set_title(slide, "What the cache stores: the prefill")
    text(slide, X0, CONTENT_Y, 5.6, 3.5, [
        para(run("Prefill ", bold=True), "reads the whole prompt and computes a key and a "
             "value for every token at every layer. Compute-bound; it grows with prompt "
             "length.", after=12),
        para(run("Decode ", bold=True), "writes the reply one token at a time, against those "
             "stored keys and values. Memory-bound.", after=12),
        para(run("Prompt caching ", bold=True), "keeps a prefix’s keys and values after "
             "the request ends. The next request with the same prefix skips that prefill and "
             "pays the read price. Only input is cached."),
    ], name="Explanation", size=17, line=1.12)
    picture(slide, ASSETS / "kv-caching-nvidia.png", 6.55, CONTENT_Y - 0.1, 6.18, 3.45,
            alt="KV caching: prefill computes keys and values for all prompt tokens and "
            "stores them in cache memory; each decode step computes them for one new token "
            "and restores the rest from the cache",
            name="Figure: KV caching (NVIDIA)")
    chips = [
        ("One changed byte invalidates everything after it", RED, True),
        ("An entry belongs to one model", INK, False),
        ("It expires 5 min or 1 h after its last use", INK, False),
        ("It needs at least 512 tokens on the 5.5 models", INK, False),
    ]
    gap = 0.22
    chip_w = (CONTENT_W - gap * 3) / 4
    for i, (label, colour, bold) in enumerate(chips):
        x = X0 + i * (chip_w + gap)
        card(slide, x, 5.5, chip_w, 1.05, name="Rule chip")
        text(slide, x + 0.18, 5.5, chip_w - 0.36, 1.05, [label], name="Rule chip text",
             anchor="m", size=SMALL_SIZE, color=colour, bold=bold, line=1.1)
    footer(slide, "Figure: NVIDIA, “Mastering LLM Techniques: Inference Optimization” "
           "· Rules: Claude prompt caching docs, via README", deck.count)
    notes(slide, """
        Why caching is possible at all. A request runs in two phases. In prefill the model
        reads the whole prompt and computes a key and a value for every token at every layer,
        each depending on the tokens before it. The whole prompt is known up front, so this
        runs as large matrix-matrix multiplications: compute-heavy, and it grows with prompt
        length. In decode the model writes the reply one token at a time, a matrix-vector
        product bound by memory bandwidth. The KV cache holds those keys and values so each
        is computed once. Prompt caching keeps them after the request ends: a request that
        starts with the same prefix skips prefill for it and pays the read price instead. The
        cache holds only input; the reply comes out of decode and enters the cache when the
        next request sends it back. One changed byte invalidates everything after it. An
        entry belongs to one model, expires 5 minutes or 1 hour after its last use, and needs
        at least 512 tokens on the 5.5 models. Source: README, "What the cache stores: the
        prefill". Figure: NVIDIA, Mastering LLM Techniques: Inference Optimization.
    """)


def slide_prices(deck: Deck) -> None:
    slide = deck.slide()
    set_title(slide, "A cache read costs 5% of a fresh token")
    read = {"bold": True, "color": GREEN}
    table(slide, X0, CONTENT_Y + 0.05, [1.55, 1.15, 1.3, 1.3, 1.2, 1.15], [
        ["Model", "Input", "5-minute write", "1-hour write", "Cache read", "Output"],
        ["Opus 5.5", "$4.00", "$5.00", "$8.00", "$0.20", "$20.00"],
        ["Sonnet 5.5", "$2.00", "$2.50", "$4.00", "$0.10", "$10.00"],
        ["Haiku 5.5", "$0.10", "$0.125", "$0.20", "$0.01", "$0.50"],
    ], name="Price table", row_h=0.52, header_h=0.62,
        cell_styles={(r, 4): read for r in (1, 2, 3)})
    text(slide, X0, 4.1, 7.65, 0.6, [
        "USD per million tokens, pricing page on 2026-12-11. On Haiku a read costs 10% of "
        "input.",
    ], name="Table caption", size=CAPTION_SIZE, color=MUTED)
    for i, (head, number, label) in enumerate([
        ("5-minute write", "1.25× input", "pays for itself after 1 read"),
        ("1-hour write", "2× input", "pays for itself after 2 reads"),
    ]):
        x = X0 + i * 3.95
        card(slide, x, 4.85, 3.7, 1.85, name="Break-even card")
        text(slide, x + 0.28, 5.0, 3.2, 0.35, [head], name="Break-even head",
             size=SMALL_SIZE, bold=True, color=MUTED)
        text(slide, x + 0.28, 5.38, 3.2, 0.6, [number], name="Break-even number", size=30,
             bold=True)
        text(slide, x + 0.28, 6.05, 3.2, 0.5, [label], name="Break-even label",
             size=SMALL_SIZE)
    x, w = 8.75, X1 - 8.75
    card(slide, x, CONTENT_Y + 0.05, w, 4.9, fill=NAVY, name="Session card")
    text(slide, x + 0.35, CONTENT_Y + 0.35, w - 0.7, 0.75,
         ["The same 50-turn Opus session"], name="Session head", size=SMALL_SIZE + 1,
         color=SOFT, bold=True)
    text(slide, x + 0.35, 2.75, w - 0.7, 0.8, ["$22.96"], name="Session without", size=44,
         bold=True, color=WHITE, line=1.0)
    text(slide, x + 0.35, 3.5, w - 0.7, 0.4, ["with no cache"], name="Session label",
         size=SMALL_SIZE, color=SOFT)
    text(slide, x + 0.35, 4.2, w - 0.7, 0.95, ["$3.34"], name="Session with", size=60,
         bold=True, color=GREEN_ON_DARK, line=1.0)
    text(slide, x + 0.35, 5.15, w - 0.7, 0.4, ["with the 1-hour cache"], name="Session label",
         size=SMALL_SIZE, color=SOFT)
    text(slide, x + 0.35, 5.95, w - 0.7, 0.5, ["$22.96 is computed: the same tokens, no caching"],
         name="Session note", size=12, color=SOFT)
    footer(slide, "Prices: Claude pricing page, 2026-12-11 · Session: README, “Why a long "
           "conversation needs a cache” (computed)", deck.count)
    notes(slide, """
        Prices per million tokens, from the pricing page on 2026-12-11. A cache read costs 5%
        of the input price on Opus and Sonnet, and 10% on Haiku. Writing costs extra: a
        5-minute write costs 1.25 times the input price and pays for itself after one read; a
        1-hour write costs twice the input price and needs two. Over a long session that adds
        up. On Opus, a token added at turn 25 of a 50-turn session costs $104 per million over
        the session without a cache and $13 with the 1-hour cache (computed from the prices).
        The 50-turn lunch-break session you will see later cost $3.34 with the 1-hour cache;
        with no caching at all, the same tokens would have cost $22.96 (computed: every prompt
        token at the input price, plus the output). Source: README, "Why a long conversation
        needs a cache".
    """)


def slide_experiment(deck: Deck, facts: dict) -> None:
    slide = deck.slide()
    set_title(slide, "One book, one conversation, four modes")
    text(slide, X0, 1.4, CONTENT_W, 0.35, [
        "“Begin at the beginning,” the King said gravely, “and go on till you "
        "come to the end: then stop.”",
    ], name="Epigraph", size=SMALL_SIZE, italic=True, font=HEAD, color=MUTED)
    code = {"font": MONO, "bold": True}
    table(slide, X0, 2.05, [1.2, 3.0, 3.5], [
        ["Mode", "The request carries", "The prompt costs"],
        ["none", "no cache marker", "every token at the input price"],
        ["5m", "one marker on the newest message", "reads at 0.05× (Haiku 0.1×), "
         "new tokens written at 1.25×"],
        ["1h", "the same marker, ttl: “1h”", "the same reads, writes at 2×"],
        ["miss", "the 1h marker and a new session id every turn",
         "the whole prompt written at 2×, every turn"],
    ], name="Mode table", row_h=0.82, header_h=0.5, size=16, cell_styles={
        **{(r, 0): code for r in range(1, 5)},
        (4, 2): {"color": RED, "bold": True},
    })
    text(slide, X0, 6.4, 7.7, 0.3, [
        "No 5m runs yet: its figures in this talk are computed, not measured.",
    ], name="Table caption", size=CAPTION_SIZE, color=MUTED)
    right = 8.75
    y = stat(slide, right, 2.05, X1 - right, "36",
             "20-turn grid runs across 3 models, 4 efforts and 3 modes",
             label_h=0.62, number_size=44)
    y = stat(slide, right, y + 0.15, X1 - right, "720",
             "grid requests, every one ending with end_turn", label_h=0.62, number_size=44)
    stat(slide, right, y + 0.15, X1 - right, f"{facts['runs']} · ${facts['total']:.2f}",
         "all runs, with follow-ups on reply length, model choice and a lunch break",
         label_h=0.62, number_size=44)
    footer(slide, "README, “The experiment” · totals from the files in data/",
           deck.count)
    notes(slide, f"""
        The tool, cache-demo, sends the same conversation in every mode; the modes differ
        only in the cache marker and in the first line of the system prompt, a random session
        id. none sends no marker. 5m and 1h put one marker on the newest message. miss uses
        the 1h marker but changes the session id every turn, so the prefix never matches and
        the whole prompt is written again at twice the input price. The grid crossed Opus,
        Sonnet and Haiku 5.5 with efforts medium, high, xhigh and max and modes none, 1h and
        miss: 36 runs of 20 turns with 1,024-character passages, for $9.47. It skips Opus max
        miss, adds one Haiku low miss run, and has no 5m. All 720 requests ended with
        end_turn. Follow-ups: reply-limit pairs ($4.06), model comparisons ($9.04), the Fable
        pairs ($6.16) and three lunch-break runs ($10.62), {facts['runs']} runs and
        ${facts['total']:.2f} in all. The King's advice is also the method: the tool reads
        the book from the beginning, one passage per turn. Source: README, "The experiment".
    """)


def slide_three_bills(deck: Deck, facts: dict) -> None:
    slide = deck.slide()
    kicker(slide, "SHOWCASE 1 · CACHE MODE")
    set_title(slide, "Same conversation, three bills")
    modes = facts["modes"]
    names = {"none": "No cache", "1h": "1-hour cache", "miss": "Miss every turn"}
    order = ["miss", "1h", "none"]  # bar charts draw the first category at the bottom
    parts = {
        "Output": [modes[m]["output"] for m in order],
        "Fresh input": [modes[m]["input"] for m in order],
        "Cache write": [modes[m]["cache_write_5m"] + modes[m]["cache_write_1h"] for m in order],
        "Cache read": [modes[m]["cache_read"] for m in order],
    }
    data = CategoryChartData()
    data.categories = [f"{names[m]}  ${modes[m]['total']:.2f}" for m in order]
    for label, values in parts.items():
        data.add_series(label, [round(v, 4) for v in values], number_format='"$"0.000')
    frame = slide.shapes.add_chart(
        XL_CHART_TYPE.BAR_STACKED, Inches(X0), Inches(CONTENT_Y), Inches(7.95), Inches(4.65),
        data,
    )
    set_name(frame, "Chart: where the money goes")
    chart = frame.chart
    style_chart(chart, "Where the money goes: one 20-turn Opus 5.5 run per mode")
    chart.value_axis.tick_labels.number_format = '"$"0.00'
    chart.value_axis.tick_labels.number_format_is_linked = False
    chart.value_axis.major_unit = 0.2
    chart.value_axis.maximum_scale = 0.8
    chart.category_axis.tick_labels.font.size = Pt(14)
    chart.category_axis.tick_labels.font.color.rgb = rgb(INK)
    chart.plots[0].gap_width = 70
    chart.plots[0].overlap = 100
    colour_series(chart, SERIES)
    series = {s.name: s for s in chart.plots[0].series}
    label_point(series["Fresh input"], order.index("none"), f"${modes['none']['input']:.2f}")
    for mode in ("1h", "miss"):
        write = modes[mode]["cache_write_5m"] + modes[mode]["cache_write_1h"]
        label_point(series["Cache write"], order.index(mode), f"${write:.2f}")
    text(slide, X0, 6.42, 7.95, 0.3, [
        "Output, about $0.05, is in every bar: the cache never discounts it.",
    ], name="Chart caption", size=CAPTION_SIZE, color=MUTED)
    right = 8.95
    y = CONTENT_Y + 0.05
    for number, label, colour in [
        ("−76%", "Opus 5.5 prompt cost with the 1-hour cache", GREEN),
        ("−76%", "Sonnet 5.5, the same", GREEN),
        ("−71%", "Haiku 5.5, whose reads cost 10% instead of 5%", GREEN),
        ("+99%", "prompt cost when every turn misses, on any model", RED),
    ]:
        y = stat(slide, right, y, X1 - right, number, label, number_size=34, colour=colour,
                 label_h=0.55, label_size=14) + 0.08
    footer(slide, "Chart: data/, Opus 5.5 medium, 20 turns · Percentages: README, "
           "“What the cache saved”", deck.count)
    values = "; ".join(
        f"{names[m]}: output ${modes[m]['output']:.4f}, fresh input ${modes[m]['input']:.4f}, "
        f"cache write ${modes[m]['cache_write_5m'] + modes[m]['cache_write_1h']:.4f}, "
        f"cache read ${modes[m]['cache_read']:.4f}, total ${modes[m]['total']:.4f}"
        for m in ("none", "1h", "miss")
    )
    notes(slide, f"""
        First showcase: the same 20-turn conversation under three modes. The chart splits one
        Opus medium run per mode into output, fresh input, cache writes and cache reads:
        $0.41 with no cache, $0.13 with the 1-hour cache, $0.75 when every turn misses.
        Output, about five cents, is in every bar: the cache never touches it. Effort moved
        the prompt bill by 2.1% or less, so model and mode decide it. Prompt cost of a
        20-turn run: Opus none $0.350 to $0.352, 1h $0.0842 to $0.0844, miss $0.696 to
        $0.701; Sonnet $0.175 to $0.177, $0.0419 to $0.0428, $0.348 to $0.352; Haiku $0.0087
        to $0.0088, $0.0025, $0.0173 to $0.0175. The 1-hour cache saved 76% on Opus and
        Sonnet and 71% on Haiku, whose reads cost 0.1 times the input price instead of 0.05.
        In a 1h run, cache reads supplied 90% of the prompt tokens. A miss on every turn paid
        nearly twice what no cache paid for the prompt (1.98 to 2.00 times). Total cost ranked 1h below none below miss in all 11 cells
        that ran the three modes. Source: README, "What the cache saved". Chart values:
        {values}.
    """)


SHOWCASE_CHART = (X0, CONTENT_Y - 0.05, 6.6, 5.0)
RECEIPT_X = 7.6
RECEIPT_W = X1 - RECEIPT_X


def showcase(deck: Deck, *, label, title, image, alt, header, rows, wins, saved, facts_text,
             source, body, saved_label="Saved"):
    slide = deck.slide()
    kicker(slide, label)
    set_title(slide, title)
    picture(slide, IMAGES / image, *SHOWCASE_CHART, alt=alt, name=f"Chart: {image}",
            align="l")
    bottom = receipt(slide, RECEIPT_X, CONTENT_Y, RECEIPT_W, header, rows, wins=wins,
                     saved=saved, saved_label=saved_label)
    text(slide, RECEIPT_X, bottom + 0.25, RECEIPT_W, CONTENT_BOTTOM - bottom - 0.25,
         facts_text, name="Facts", size=SMALL_SIZE, line=1.12)
    footer(slide, source, deck.count)
    notes(slide, body)


def slide_model_choice(deck: Deck) -> None:
    showcase(
        deck, label="SHOWCASE 2 · MODEL CHOICE",
        title="Opus with a cache beats Sonnet without",
        image="compare_opus-xhigh-1h_vs_sonnet-medium-miss_chunk1470.png",
        alt="Opus xhigh 1h vs Sonnet medium miss: Opus cheaper from turn 9",
        header="RECEIPT · 30 TURNS",
        rows=[
            ("With a cache", "Opus 5.5 · xhigh · 1h", "$0.423", INK),
            ("Without", "Sonnet 5.5 · medium · miss", "$1.095", RED),
        ],
        wins=("Cache wins from", "turn 9"), saved="61%",
        facts_text=[
            "Each missed turn writes its whole, growing prompt at twice the input price.",
        ],
        source="Measured 2026-12-11 · README, “A bigger model with a cache, or a "
        "smaller one without”",
        body="""
            Second showcase: model choice. A bigger model with a working cache against a
            cheaper model whose cache misses every turn: Opus 5.5 at xhigh effort with the
            1-hour cache, against Sonnet 5.5 at medium; 1,470-character passages, about 520
            tokens, for 30 turns. Sonnet starts cheaper, but in miss mode each turn writes its
            whole, growing prompt at twice the input price, so its running cost curves up.
            Opus is cheaper from turn 9 ($0.109 against $0.110). After 30 turns Opus cost
            $0.423 and Sonnet $1.095, 2.6 times as much. "Saved 61%" is computed from those
            two totals. Source: README, "A bigger model with a cache, or a smaller one
            without".
        """,
    )


def slide_long_prompts(deck: Deck) -> None:
    showcase(
        deck, label="SHOWCASE 3 · LONG PROMPTS",
        title="Haiku without a cache outspends Opus",
        image="compare_opus-xhigh-1h_vs_haiku-medium-miss_chunk12000loop.png",
        alt="Opus xhigh 1h vs Haiku medium miss, 12,000-character passages: Opus cheaper "
        "from turn 38",
        header="RECEIPT · 45 TURNS",
        rows=[
            ("With a cache", "Opus 5.5 · xhigh · 1h", "$2.912", INK),
            ("Without", "Haiku 5.5 · medium · miss", "$3.673", RED),
        ],
        wins=("Cache wins from", "turn 38"), saved="21%",
        facts_text=[
            para("Turn 23: past 100K tokens, Haiku bills the whole request at 5× its rates.",
                 after=6),
            "Haiku’s 20-turn grid run with a cache: $0.0031.",
        ],
        source="Measured 2026-12-11 · README, “A bigger model with a cache, or a "
        "smaller one without”",
        body="""
            Third showcase: long prompts. Opus xhigh with the 1-hour cache against Haiku
            medium missing every turn, with 12,000-character passages (about 4,350 tokens),
            reading the book in a loop for 45 turns. Haiku looks almost free for 22 turns. At
            turn 23 its prompt passed 100,000 tokens, where Haiku 5.5 starts billing the whole
            request at five times its base rates. From turn 38 Opus is cheaper ($2.362 against
            $2.377); after 45 turns Opus cost $2.912 and Haiku $3.673. "Saved 21%" is computed
            from those totals. This pits a working cache against a broken one. For scale, in
            the 20-turn grid with 1,024-character passages, Haiku medium with the 1-hour cache
            was the cheapest run at $0.0031, about 400 times below Opus max with no cache
            ($1.24). The cache decides the bill as much as the model does.
            Source: README, "A bigger model with a cache, or a smaller one without".
        """,
    )


def slide_price_per_token(deck: Deck) -> None:
    showcase(
        deck, label="SHOWCASE 4 · PRICE PER TOKEN",
        title="Twice the price, a third of the bill",
        image="compare_fable-high-1h_vs_opus-high-miss_chunk12382.png",
        alt="Fable 5.2 high 1h vs Opus 5.5 high miss, the whole book in 12 turns: Fable "
        "cheaper from turn 3",
        header="RECEIPT · WHOLE BOOK, 12 TURNS",
        rows=[
            ("With a cache", "Fable 5.2 · high · 1h", "$1.023", INK),
            ("Without", "Opus 5.5 · high · miss", "$2.915", RED),
        ],
        wins=("Cache wins from", "turn 3"), saved="65%",
        facts_text=[
            para("Fable lists at twice Opus, but a cache read costs $0.20 per million on "
                 "both.", after=6),
            para("“Curiouser and curiouser!” cried Alice.", italic=True, font=HEAD,
                 color=MUTED, size=14),
        ],
        source="Measured 2026-12-12 · README, “A bigger model with a cache, or a "
        "smaller one without” · Fable prices: src/cache_demo/pricing.py",
        body="""
            Fourth showcase: price per token. Fable 5.2 lists at twice Opus 5.5 for input,
            cache writes and output: $8, $16 and $40 per million against $4, $8 and $20. But a
            cache read costs $0.20 per million on both. This pair read the whole book in 12
            Claude Code-sized turns of about 4.6K tokens each. Each Fable request wrote only
            the new passage and read the rest, so it stayed at $0.07 to $0.10. Each Opus
            request wrote its whole prompt again at $8 per million, so by turn 12 one request
            cost $0.44. Fable was cheaper from turn 3 and finished at $1.023 against $2.915, a
            third as much; "saved 65%" is computed from those totals. Without the cache, Fable
            would have paid $2.91, about what Opus paid. Source: README, "A bigger model with
            a cache, or a smaller one without"; Fable prices from src/cache_demo/pricing.py,
            copied from the pricing page.
        """,
    )


def slide_lunch_break(deck: Deck) -> None:
    showcase(
        deck, label="SHOWCASE 5 · BREAKS",
        title="Lunch break: compact while it’s warm",
        image="idle_break_measured_claude-opus-5-5_xhigh_1h_chunk12000_turns50_break25.png",
        alt="Measured: a lunch break after turn 25 of 50",
        header="RECEIPT · 50 TURNS, BREAK AFTER 25",
        rows=[
            ("No break", None, "$3.34", INK),
            ("Keep the history", None, "$4.20", RED),
            ("Compact first", None, "$3.08", GREEN),
        ],
        wins=("Below no-break from", "turn 37"), saved="27%",
        saved_label="Saved vs keeping",
        facts_text=[
            para("Keep’s turn 26 wrote 114,580 tokens: $0.92 (on a warm cache, $0.06).",
                 after=6),
            "The summary read 110,365 cached tokens: $0.02.",
        ],
        source="Measured 2026-12-12 · README, “A lunch break: compact while the cache "
        "is warm”",
        body="""
            Fifth showcase: breaks. A 50-turn Opus xhigh session with the 1-hour cache and
            12,000-character passages that loses its cache after turn 25, as a lunch break
            past the TTL would. Three paid runs. No break: $3.34. Keep: after the break, turn
            26 writes the whole history again, 114,580 tokens for $0.92 against $0.06 on a warm
            cache; $4.20 in all, 1.26 times no-break. Compact: before the break, one request
            summarizes the history while the cache is still warm. It read 110,365 cached
            tokens for $0.02 and cost $0.19 in all, $0.16 of it for 8,212 output tokens: 3,048
            of thinking and a 2,364-word summary, where we asked for 1,500 words. Turn 26 then
            sent 9,428 tokens, and compact's running total dropped below no-break's at turn
            37. $3.08 in all: 27% less than keeping the history and 8% less than no break.
            Claude Code's /compact works the same way: on a warm cache its summary request
            reads the history from the cache; after a break past the TTL it processes the
            whole history again. Source: README, "A lunch break: compact while the cache is
            warm".
        """,
    )


def slide_output(deck: Deck) -> None:
    slide = deck.slide()
    set_title(slide, "Output: the part the cache can’t touch")
    picture(slide, IMAGES / "compare_opus-max-1h_bounded_vs_unbounded_chunk1470.png",
            X0, CONTENT_Y - 0.05, 7.2, 4.4,
            alt="Opus max, 1h: bounded replies vs unbounded replies, which stopped at turn 8",
            name="Chart: bounded vs unbounded at max", align="l")
    text(slide, X0, 6.15, 7.2, 0.55, [
        "Opus 5.5 max, 1h, 20 turns, log scale. Blue: replies of at most 25 words. Red: unbounded; it "
        "stopped at turn 8, when one request spent all 16,000 max_tokens and returned no text.",
    ], name="Chart caption", size=CAPTION_SIZE, color=MUTED, line=1.1)
    right = 8.35
    text(slide, right, CONTENT_Y, X1 - right, 0.35, ["Total cost against no cache"],
         name="Table head", size=SMALL_SIZE, bold=True, color=MUTED)
    table(slide, right, CONTENT_Y + 0.45, [1.55, 1.42, 1.41], [
        ["Effort", "1h", "miss"],
        ["medium, high", "0.28–0.35×", "1.82–1.96×"],
        ["xhigh", "0.36–0.50×", "1.74–1.91×"],
        ["max", "0.66–0.89×", "1.27–1.57×"],
    ], name="Effort table", row_h=0.52, header_h=0.46, size=16, cell_styles={
        (3, 1): {"bold": True}, (3, 2): {"bold": True},
    })
    stat(slide, right, 4.45, X1 - right, "$0.447 → $1.115",
         "a separate 10-turn pair at max: replies of at most 25 words, then unbounded",
         number_size=30,
         label_h=0.62)
    text(slide, right, 5.95, X1 - right, 0.75, [
        "Higher effort means more thinking, and thinking is output.",
    ], name="Takeaway", size=SMALL_SIZE + 1, bold=True)
    footer(slide, "README, “Output: the part the cache can’t touch”", deck.count)
    notes(slide, """
        The limit. Output, thinking included, never comes from the cache, and effort sets how
        much the model thinks, so higher effort leaves the cache a smaller share of the bill.
        At medium and high effort a 1h run cost 0.28 to 0.35 times a run with no cache; at
        xhigh 0.36 to 0.50; at max 0.66 to 0.89. Medium and high wrote about 137 output tokens
        per request on Opus and 58 on Sonnet; xhigh raised that to 392 and 216; Haiku stayed
        under 140 until max, then wrote about 3,400. Reply length adds output too: three pairs
        of Opus 1h runs set bounded replies, at most 25 words, against unbounded ones. At
        medium, 10 turns cost $0.092 with 24-word replies and $0.156 with 209-word replies. At
        max, a 10-turn pair cost $0.447 and $1.115, as output rose from 1,978 to 5,148 tokens per request, most of
        it thinking. The 20-turn unbounded max run in the chart stopped at turn 8, when one
        request spent all 16,000 max_tokens and returned no text. Sending the thinking back
        as well would make an Opus max session grow 5.4 times faster and cost 41% more
        (computed). Source: README, "Output: the part the cache can't touch".
    """)


def slide_invalidation(deck: Deck) -> None:
    slide = deck.slide()
    set_title(slide, "Cache invalidation in practice")
    text(slide, X0, 1.4, CONTENT_W, 0.35, [
        "Change one layer, and the next request recomputes it and every layer after it.",
    ], name="Subtitle", size=SMALL_SIZE + 1, color=MUTED)
    picture(slide, ASSETS / "prompt-caching-prefix.png", X0, 2.0, 6.55, 4.7,
            alt="Four turns: each reads the previous request from cache, until a changed "
            "system prompt on turn 4 reprocesses everything",
            name="Diagram: prompt caching prefix", align="l")
    right, width = 7.55, X1 - 7.55
    bullet = {"bullet": "●", "after": 5, "indent": 0.3}
    text(slide, right, 2.0, width, 3.3, [
        para("Breaks the cache", bold=True, color=RED, size=SMALL_SIZE + 1, after=6),
        para("Switching models, including opusplan and fallback", bullet_color=RED, **bullet),
        para("Changing effort, except on Fable 5.1+ and the 5.5 models with an API key or a "
             "subscription", bullet_color=RED, **bullet),
        para("Turning fast mode on or off", bullet_color=RED, **bullet),
        para("Adding or removing upfront tools: an MCP server, a plugin, a denied tool",
             bullet_color=RED, **bullet),
        para("/compact, which replaces the history", bullet_color=RED, **bullet),
        para("Trimming the oldest images and PDFs at the limit", bullet_color=RED, **bullet),
        para("An upgrade that changes the system prompt or tools", bullet_color=RED, **bullet),
    ], name="Breaks the cache", size=SMALL_SIZE, line=1.05)
    text(slide, right, 5.45, width, 1.3, [
        para("Keeps it", bold=True, color=GREEN, size=SMALL_SIZE + 1, after=6),
        para("Editing files or CLAUDE.md, permission mode, output style, skills, commands, "
             "/recap, /rewind, subagents"),
    ], name="Keeps the cache", size=SMALL_SIZE, line=1.05)
    footer(slide, "Diagram: “How Claude Code uses prompt caching” · Lists: README, "
           "“Session layout and what breaks the cache”", deck.count)
    notes(slide, """
        Back to Karlton. The API reads a request as tools, then system, then messages, and
        Claude Code fills that order in three layers, the least changing first: the system
        prompt with core instructions and tool definitions; project context such as
        CLAUDE.md, auto memory and unscoped rules; then the conversation. Change one layer
        and the next request recomputes it and every layer after it, as turn 4 in the diagram
        shows. These make the next turn miss part or all of the cache: switching models,
        including opusplan toggles, skills that set a model, and automatic fallback; changing
        effort, except on Fable 5.1 or later and the 5.5 models with an API key or a
        subscription; turning fast mode on or off; adding or removing tools that load
        upfront, such as connecting an MCP server, enabling a plugin that brings one, or
        denying a whole tool (tool search, the default, keeps the list fixed); /compact,
        which replaces the history with a summary; removing the oldest images and PDFs once a
        request would pass the limit; and upgrading Claude Code when the new version changes
        the system prompt or tools. Editing files or CLAUDE.md mid-session, changing
        permission mode or output style, invoking skills or commands, /recap, /rewind and
        spawning subagents keep the cache. Source: README, "Session layout and what breaks
        the cache"; diagram from "How Claude Code uses prompt caching".
    """)


def slide_monday(deck: Deck) -> None:
    slide = deck.slide()
    set_title(slide, "What to do on Monday")
    items = [
        ("Keep the prefix byte-stable", " and mark the newest block."),
        ("Pick model and effort", " when the session starts."),
        ("Choose the TTL from the gap:", " 5m under 5 minutes, 1h up to an hour."),
        ("Compact before a break", " past the TTL; /rewind lands on a cached prefix."),
        ("Set reply length and effort per task:", " the cache can’t discount output."),
        ("Leave headroom under max_tokens:", " Haiku max used 13,289 of 16,000."),
        ("Check cache_read_input_tokens", " after changing how you build prompts."),
    ]
    pitch = 0.68
    for i, (lead, rest) in enumerate(items):
        y = CONTENT_Y + 0.05 + i * pitch
        dot(slide, X0, y + 0.02, 0.44, str(i + 1), name=f"Step {i + 1}")
        text(slide, X0 + 0.62, y, 6.95, pitch, [para(run(lead, bold=True), rest)],
             name=f"Step {i + 1} text", size=17, line=1.05)
    right, width = 8.35, X1 - 8.35
    card(slide, right, CONTENT_Y + 0.05, width, 2.35, fill=NAVY, name="Code card")
    text(slide, right + 0.3, CONTENT_Y + 0.25, width - 0.6, 0.3, ["CHECK IT"],
         name="Code label", size=12, bold=True, color=GREEN_ON_DARK, spacing=1.5)
    text(slide, right + 0.3, CONTENT_Y + 0.65, width - 0.6, 1.0, [
        'claude -p "hello" \\',
        "  --output-format json \\",
        "  | jq .usage.cache_creation",
    ], name="Code", size=14, font=MONO, color=WHITE, line=1.1)
    text(slide, right + 0.3, CONTENT_Y + 1.6, width - 0.6, 0.7, [
        "Writes show up as ephemeral_1h_input_tokens or ephemeral_5m_input_tokens.",
    ], name="Code note", size=12, color=SOFT, line=1.1)
    card(slide, right, 4.3, width, 1.72, name="TTL card")
    text(slide, right + 0.3, 4.44, width - 0.6, 1.5, [
        para("Claude Code’s TTL", bold=True, after=4, size=SMALL_SIZE),
        para("Main conversation: 1h on a subscription within plan usage, 5m otherwise. "
             "CLAUDE_CODE_PROMPT_CACHE_TTL overrides it.", size=14),
    ], name="TTL text", line=1.08)
    text(slide, right, 6.15, width, 0.6, [
        "A broken prefix raises no error. The bill grows.",
    ], name="Warning", size=17, bold=True, color=RED, line=1.05)
    footer(slide, "README, “Choosing and checking the TTL” and “What to do”",
           deck.count)
    notes(slide, """
        Seven habits, all from the README's "What to do". Keep each request a byte-for-byte
        prefix of the next, and mark the newest block. Pick the model and effort when the
        session starts. Choose the TTL from the gap between requests: 5m under 5 minutes, 1h
        up to an hour; Claude Code's main conversation gets 1h on a subscription within plan
        usage and 5m otherwise, and CLAUDE_CODE_PROMPT_CACHE_TTL overrides it. Compact before
        a break past the TTL; in Claude Code, /rewind drops a dead end and lands on a cached
        prefix. Set reply length and effort per task: the cache can't discount output. Leave
        headroom under max_tokens: Haiku max used 13,289 of 16,000 on one request. Check
        cache_read_input_tokens after changing how you build prompts: a broken prefix raises
        no error; the bill grows. The command on the right prints where Claude Code reports
        cache writes, ephemeral_1h_input_tokens or ephemeral_5m_input_tokens. Source:
        README, "Choosing and checking the TTL" and "What to do".
    """)


def slide_close(deck: Deck) -> None:
    slide = deck.slide(dark=True)
    set_title(slide, "Cache invalidation is still hard. Now it has a price",
              x=0.9, y=0.85, w=11.5, h=1.5, size=40, color=WHITE, line=1.05)
    columns = [
        ("76%", "less prompt spend with a 1-hour cache on Opus and Sonnet, over 20 turns"),
        ("2.6×", "what Sonnet missing the cache cost against Opus keeping it, 30 turns"),
        ("27%", "less than keeping the history: compact on a warm cache before a lunch break"),
    ]
    width, gap = 3.55, 0.45
    for i, (number, label) in enumerate(columns):
        x = 0.9 + i * (width + gap)
        stat(slide, x, 2.75, width, number, label, number_size=66, colour=GREEN_ON_DARK,
             label_colour=SOFT, label_size=17, label_h=1.0, name="Closing stat")
    text(slide, 0.9, 5.35, 11.0, 0.65, ["Questions?"], name="Questions", size=30, font=HEAD,
         color=WHITE)
    text(slide, 0.9, 6.15, 11.5, 0.4, [
        "Run it yourself: uv run cache-demo · every figure: README.md and data/",
    ], name="Run it yourself", size=15, color=SOFT)
    notes(slide, """
        Three numbers to take away. 76%: the 1-hour cache cut the prompt bill of a 20-turn
        run by 76% on Opus and Sonnet. 2.6 times: Sonnet missing its cache cost 2.6 times as
        much as Opus keeping it, over 30 turns. 27%: compacting on a warm cache before a
        lunch break cost 27% less than keeping the history, and 8% less than no break. You can
        run it yourself: uv run cache-demo; the README's "Run it yourself" section lists the
        commands. Questions.
    """)


def slide_backup_divider(deck: Deck) -> None:
    slide = deck.slide(dark=True)
    set_title(slide, "Backup", x=0.9, y=2.55, w=11.5, h=1.1, size=54, color=WHITE)
    text(slide, 0.9, 3.75, 11.0, 0.5, [
        "The charts the README links to, and what the runs leave out",
    ], name="Subtitle", size=22, color=SOFT)
    notes(slide, """
        Backup slides: the five charts the README links to without embedding them, and the
        list of what these runs don't cover.
    """)


def backup_chart(deck: Deck, *, title, image, alt, caption, source, body) -> None:
    slide = deck.slide()
    set_title(slide, title)
    picture(slide, IMAGES / image, X0, CONTENT_Y - 0.1, CONTENT_W, 4.6, alt=alt,
            name=f"Chart: {image}")
    text(slide, X0, 6.4, CONTENT_W, 0.35, [caption], name="Chart caption",
         size=CAPTION_SIZE, color=MUTED, align="c")
    footer(slide, source, deck.count)
    notes(slide, body)


def slide_not_covered(deck: Deck) -> None:
    slide = deck.slide()
    set_title(slide, "What these runs don’t cover")
    gaps = [
        "The 5m TTL: its figures are computed, not measured",
        "Gaps between requests over 5 minutes",
        "Time to first token",
        "Tools",
        "Images",
        "Several cache markers per request",
        "Replayed thinking",
        "Repeat runs per grid cell",
    ]
    gap = 0.25
    chip_w = (CONTENT_W - 3 * gap) / 4
    for i, label in enumerate(gaps):
        x = X0 + (i % 4) * (chip_w + gap)
        y = CONTENT_Y + 0.1 + (i // 4) * 1.45
        card(slide, x, y, chip_w, 1.2, name="Gap chip")
        text(slide, x + 0.2, y, chip_w - 0.4, 1.2, [label], name="Gap chip text", anchor="m",
             size=16, line=1.1)
    text(slide, X0, 5.05, CONTENT_W, 1.2, [
        para(run("Next: ", bold=True), "scripts/run_all_modes.sh measures 5m with the "
             "defaults, for about $0.35–0.50 (none, 5m, 1h and miss, then the report).",
             after=6),
        para("Every run calls the API and costs money.", color=MUTED, size=SMALL_SIZE),
    ], name="Next step", size=BODY_SIZE, line=1.1)
    footer(slide, "README, “What to do” and “Run it yourself”", deck.count)
    notes(slide, """
        What the runs leave out, from the end of the README's "What to do": the 5m TTL (its
        figures in this talk are computed, not measured), gaps over 5 minutes, time to first
        token, tools, images, several cache markers, replayed thinking, and repeat runs per
        grid cell. The recorded latencies follow output length and show no clear cache
        effect, so this talk makes no speed claims. scripts/run_all_modes.sh with the
        defaults would measure 5m for about $0.35 to $0.50: none, 5m, 1h and miss in turn,
        then the report.
    """)


def build(out: Path) -> Path:
    facts = load_facts()
    deck = Deck()
    deck.prs.core_properties.title = "Cache invalidation, priced"
    deck.prs.core_properties.subject = "What prompt caching saves on Claude, measured"
    deck.prs.core_properties.author = ""  # no presenter name; add yours in the app
    deck.prs.core_properties.last_modified_by = ""
    slide_title(deck, facts)
    slide_quote(deck)
    slide_resend(deck, facts)
    slide_prefill(deck)
    slide_prices(deck)
    slide_experiment(deck, facts)
    slide_three_bills(deck, facts)
    slide_model_choice(deck)
    slide_long_prompts(deck)
    slide_price_per_token(deck)
    slide_lunch_break(deck)
    slide_output(deck)
    slide_invalidation(deck)
    slide_monday(deck)
    slide_close(deck)
    slide_backup_divider(deck)
    legend = ("Log scale. Colour is the model, shade the effort, line style the mode: solid "
              "none, dashed 1h, dotted miss.")
    linked = "Linked from README, “Run it yourself” · drawn by plot_costs.py"
    backup_chart(
        deck, title="Shorter replies cost less at medium effort too",
        image="compare_opus-medium-1h_bounded_vs_unbounded_chunk1470.png",
        alt="Opus medium, 1h: bounded replies vs unbounded replies",
        caption="Opus 5.5 medium, 1h: $0.092 for 10 turns with 24-word replies, $0.156 with "
        "209-word replies.",
        source="Linked from README, “Output: the part the cache can’t touch”",
        body="""
            Reply length at medium effort: Opus 5.5 medium with the 1-hour cache and
            1,470-character passages, 10 turns. Bounded replies, at most 25 words and 24 on
            average, cost $0.092; unbounded replies, 209 words on average, cost $0.156.
            Source: README, "Output: the part the cache can't touch".
        """,
    )
    backup_chart(
        deck, title="Running cost per turn: effort low",
        image="cumulative_cost_low.png", alt="Running cost per iteration, effort low",
        caption="The only run at effort low: Haiku 5.5, missing the cache on every turn.",
        source=linked,
        body="""
            Running cost per turn for every run at effort low. There is only one: Haiku 5.5
            missing the cache on every turn. The grid's efforts were medium to max.
        """,
    )
    backup_chart(
        deck, title="Running cost per turn: effort medium",
        image="cumulative_cost_medium.png", alt="Running cost per iteration, effort medium",
        caption=legend, source=linked,
        body="""
            Effort medium: Opus, Sonnet and Haiku in all three modes, the reply-limit runs and
            the long Sonnet and Haiku miss runs. For each model's 20-turn runs, from turn 3 or
            4 on, the dashed 1h line sits lowest and the dotted miss line highest; at turn 2 the
            1h line is briefly the highest, because that turn makes its first cache write at
            twice the input price.
        """,
    )
    backup_chart(
        deck, title="Running cost per turn: effort xhigh",
        image="cumulative_cost_xhigh.png", alt="Running cost per iteration, effort xhigh",
        caption=legend + " Grey: Fable 5.2.", source=linked,
        body="""
            Effort xhigh, including the long Opus 1h runs, the three lunch-break runs and the
            Fable 5.2 xhigh 1h run in grey. The keep run's jump at turn 26 is the rewritten
            history.
        """,
    )
    backup_chart(
        deck, title="Every run at once", image="cumulative_cost_all.png",
        alt="Running cost per iteration, all efforts",
        caption="All runs in data/, log scale.", source=linked,
        body="""
            Every run in data/ at once, as the plotting script draws it. Its legend is clipped
            at the bottom; CHANGELOG.md records that as a known issue.
        """,
    )
    slide_not_covered(deck)
    out.parent.mkdir(parents=True, exist_ok=True)
    deck.prs.save(str(out))
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="where to write the deck")
    args = parser.parse_args(argv)
    path = build(args.out)
    print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())

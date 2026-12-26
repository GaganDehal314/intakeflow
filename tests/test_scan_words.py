"""Finding a value on a scan. The recogniser's text only has to resemble the value the model read, and never replaces it."""

import io

import pytest
from PIL import Image, ImageDraw, ImageFont

from intakeflow import scan_words, words
from intakeflow.highlights import highlight_boxes
from intakeflow.models import ExtractedDocument, FieldValue, Job, PageInfo

W, H = 1000, 1400


def quad(x, y, w, h=30, slope=0.0):
    return [[x, y + slope * x], [x + w, y + slope * (x + w)], [x + w, y + h + slope * (x + w)], [x, y + h + slope * x]]


@pytest.fixture
def scan(monkeypatch):
    """A blank picture as a PDF, and a recogniser that says what the test tells it to."""
    img = io.BytesIO()
    Image.new("L", (W, H), 255).save(img, format="PDF")
    seen = []
    monkeypatch.setattr(scan_words, "ocr_available", lambda: True)
    monkeypatch.setattr(words, "recognise", lambda _img: seen)
    scan_words._phrases.cache_clear()
    yield img.getvalue(), seen
    scan_words._phrases.cache_clear()


def show(seen, *phrases):
    # the page is drawn larger than W by H for the recogniser: its corners are given in that size
    big = 2200 / H
    seen.extend(([[x * big, y * big] for x, y in q], text) for q, text in phrases)


def boxes(pdf, header=None, lines=()):
    fv = lambda v: v if isinstance(v, FieldValue) else FieldValue(value=v, confidence=1, page=1)  # noqa: E731
    doc = ExtractedDocument(document_type="po", header={k: fv(v) for k, v in (header or {}).items()}, lines=[{k: fv(v) for k, v in ln.items()} for ln in lines])
    return highlight_boxes(Job(tenant="t", source="s", message_id="m", pages=[PageInfo(index=0, has_text_layer=False)], document=doc), pdf)


def test_look_alikes_and_small_misreadings_still_find_the_place(scan):
    pdf, seen = scan
    show(seen, (quad(100, 100, 200), "P0 No. 4500B70577"), (quad(100, 200, 300), "1901 Kishwaukee 5t"), (quad(600, 100, 100), "80 550.5O"))
    b = boxes(pdf, {"po_number": "4500870577", "street": "1901 Kishwaukee St", "total": "80 550.50", "ghost": "NOT THERE"})
    assert set(b) == {"header.po_number", "header.street", "header.total"}
    x, y, w, h = b["header.po_number"]["boxes"][0]
    assert 0.13 < x < 0.2 and abs(x + w - 0.3) < 0.01 and abs(y - 100 / H) < 0.005  # only the number, not the words before it


def test_short_numbers_are_not_found_inside_longer_ones(scan):
    pdf, seen = scan
    show(seen, (quad(100, 100, 100), "120"), (quad(300, 100, 100), "12.50"))
    assert boxes(pdf, {"n": 12}) == {}


def test_equal_values_on_a_crooked_page_stay_on_their_own_lines(scan):
    pdf, seen = scan
    slope = 0.05  # over the width of the page the print drops by more than a line
    for i, (item, amount) in enumerate([("HX-1420", "38.00"), ("HX-1555", "38.00"), ("HX-1999", "38.00")]):
        y = 300 + 40 * i
        show(seen, (quad(50, y, 120, 25, slope), item), (quad(400, y, 20, 25, slope), "2"), (quad(500, y, 20, 25, slope), "2"), (quad(850, y, 80, 25, slope), amount))
    b = boxes(pdf, lines=[{"item": c, "units": 2, "pieces": 2, "amount": 38.0} for c in ("HX-1420", "HX-1555", "HX-1999")])
    for i in range(3):
        at = {k: b[f"lines[{i}].{k}"]["boxes"][0] for k in ("item", "units", "pieces", "amount")}
        level = [v[1] + v[3] / 2 - slope * W / H * (v[0] + v[2] / 2) for v in at.values()]
        assert max(level) - min(level) < 0.004
        assert at["units"][0] != at["pieces"][0]  # two values of one line do not share a place


def test_a_pen_stroke_the_recogniser_missed_is_covered_from_its_label(scan):
    pdf, seen = scan
    show(seen, (quad(700, 1000, 110), "Units taken"))
    x, _, w, _ = boxes(pdf, {"driver_units": FieldValue(value=1, confidence=1, page=1, evidence="Units taken 1")})["header.driver_units"]["boxes"][0]
    assert abs(x - 0.7) < 0.005 and w > 0.16


def test_without_a_recogniser_a_scan_has_no_marks(scan, monkeypatch):
    pdf, seen = scan
    show(seen, (quad(100, 100, 200), "4500870577"))
    monkeypatch.setattr(scan_words, "ocr_available", lambda: False)
    assert boxes(pdf, {"po_number": "4500870577"}) == {}


@pytest.mark.skipif(not words.ocr_available(), reason="needs the ocr extra")
def test_the_real_recogniser_finds_a_printed_value():
    img, out = Image.new("L", (W, H), 255), io.BytesIO()
    draw, font = ImageDraw.Draw(img), ImageFont.load_default(size=30)
    draw.text((100, 200), "Order number", fill=0, font=font)
    draw.text((500, 200), "HX-20418", fill=0, font=font)
    img.save(out, format="PDF")
    scan_words._phrases.cache_clear()
    [box] = boxes(out.getvalue(), {"po_number": "HX-20418"})["header.po_number"]["boxes"]
    assert box[0] == pytest.approx(0.5, abs=0.02) and box[1] == pytest.approx(200 / H, abs=0.02)
    assert words.recognise(Image.new("RGB", (400, 400), "white")) == []

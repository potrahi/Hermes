import re

from .layout import normalized_heading, read_spans
from .prose import Line, page_rows, row_runs


PRAISE = re.compile(r"^praise for\s+", re.I)
ISBN = re.compile(r"\bISBN(?:[- ]1[03])?\s*:?\s*(?:\d[ -]?){9,13}\b", re.I)
PRICE = re.compile(r"[$€£]\s*\d+(?:[.,]\d{2})\b")


def quiet_opening_page(page, page_count):
    return page_count >= 30 and 1 <= page <= 8


def is_back_cover(page, fonts, title):
    height = float(page.get("height"))
    spans = list(read_spans(page, fonts))
    footer = " ".join(span.text for span in spans if span.top >= height * .78)
    title = normalized_heading(title)
    return (bool(title) and any(normalized_heading(span.text) == title and span.top < height * .32
                                for span in spans)
            and bool(ISBN.search(footer) and PRICE.search(footer)))


def endorsement_lines(rows, page, size):
    lines = []
    previous = None
    quote = False
    signed = False
    for row in rows:
        runs = row_runs(row, size)
        text = "".join(run.text for run in runs)
        if not text:
            continue
        spans = [item.span for item in row]
        left = min(span.left for span in spans)
        top = min(span.top for span in spans)
        right = max(span.left + span.width for span in spans)
        bottom = max(span.top + span.height for span in spans)
        box = (left, top, right, bottom)
        if not lines and PRAISE.match(text):
            lines.append(Line(page, box, top, runs, "heading", level=2))
            continue
        if previous and abs(right - previous.bbox[2]) > size:
            return []
        if text.startswith(("—", "–")):
            if not quote or not previous or top - previous.flow_top < size * 1.08:
                return []
            kind = "endorsement_credit"
            quote = False
            signed = True
        elif previous and previous.kind == "endorsement_credit" and top - previous.flow_top <= size * 1.65:
            kind = "endorsement_credit"
        else:
            kind = "endorsement"
            quote = True
        previous = Line(page, box, top, runs, kind)
        lines.append(previous)
    return lines if signed and not quote else []


def identify_front_matter(pages, layouts, fonts, size, title, bookmarks):
    result = {}
    praise_started = False
    other_sections = {item["page"] for item in bookmarks if item["depth"] == 0 and item["page"] and item["page"] > 1
                      and not PRAISE.match(item["title"])}
    for page, layout in zip(pages[1:12], layouts[1:12]):
        number = int(page.get("number"))
        if number in other_sections:
            break
        if number == 2 and is_back_cover(page, fonts, title):
            result[number] = "back_cover"
            continue
        rows = page_rows(page, fonts, layout, size).get((0, 0), ())
        lines = endorsement_lines(rows, number, size)
        if lines and (praise_started or lines[0].kind == "heading"):
            praise_started = True
            result[number] = "endorsements"
        elif praise_started:
            break
    return result

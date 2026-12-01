import re
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass

from .layout import normalized_heading, read_spans
from .regions import coordinates


@dataclass(frozen=True)
class ColumnBand:
    top: float
    bottom: float
    gutter: tuple[float, ...]
    right_to_left: bool
    additional_gutters: tuple[tuple[float, float], ...] = ()

    @property
    def gutters(self):
        return (self.gutter, *self.additional_gutters)


def load_columns(items, report):
    if not isinstance(items, list):
        raise ValueError("Profile reading_order must be a list.")
    pages = defaultdict(list)
    for item in items:
        if not isinstance(item, dict) or item.keys() - {"page", "band_pt", "gutter_pt", "direction"}:
            raise ValueError("A reading order entry needs a page, band and gutter.")
        page = item.get("page")
        if type(page) is not int or not 1 <= page <= report["page_count"]:
            raise ValueError("A reading order entry has an invalid PDF page.")
        geometry = report["pages"][page - 1]
        vertical = coordinates(item.get("band_pt"))
        gutter = coordinates(item.get("gutter_pt"))
        direction = item.get("direction", "ltr")
        if (len(vertical) != 2 or not 0 <= vertical[0] < vertical[1] <= geometry["height_pt"]
                or len(gutter) != 2 or not 0 < gutter[0] < gutter[1] < geometry["width_pt"]
                or direction not in ("ltr", "rtl")):
            raise ValueError(f"Invalid column band or gutter on PDF page {page}.")
        top, bottom = vertical
        if any(top < band.bottom and bottom > band.top for band in pages[page]):
            raise ValueError(f"Column bands overlap on PDF page {page}.")
        pages[page].append(ColumnBand(top, bottom, gutter, direction == "rtl"))
    return {page: sorted(bands, key=lambda band: band.top) for page, bands in pages.items()}


class ColumnFlow:
    def __init__(self, bands):
        self.bands = bands
        self.edges = [value for band in bands for value in (band.top, band.bottom)]
        self.conflicts = []

    def position(self, box):
        left, top, right, bottom = box
        section = bisect_right(self.edges, (top + bottom) / 2)
        if any(top < edge < bottom for edge in self.edges):
            self.conflicts.append(box)
        if section % 2 == 0:
            return section, 0
        band = self.bands[section // 2]
        if any(left < high and right > low for low, high in band.gutters):
            self.conflicts.append(box)
        midpoint = (left + right) / 2
        column = sum(midpoint > (low + high) / 2 for low, high in band.gutters)
        return section, len(band.gutters) - column if band.right_to_left else column


def reference_sections(pages, layouts, bookmarks, fonts, body_size):
    supported = {"index", "glossary"}
    transitions = {
        item["page"]: "".join(item["title"].casefold().split())
        for item in bookmarks if item["page"] and item["depth"] == 0
    }
    section = None
    for offset, (page, layout) in enumerate(zip(pages, layouts), 1):
        if offset < len(pages) * .60 and offset not in transitions:
            continue
        number = int(page.get("number"))
        if number in transitions:
            section = transitions[number]
        height = float(page.get("height"))
        spans = list(read_spans(page, fonts))
        for span in spans:
            if span.top < height * .26 and span.font and span.font[1] >= body_size * 1.4:
                label = "".join(span.text.casefold().split())
                if label in supported | {"references", "bibliography", "abouttheauthor", "abouttheauthors"}:
                    section = label
                    break
        if section in supported:
            yield number, section, spans, layout, float(page.get("width")), height


def detect_page_columns(pages, layouts, bookmarks, fonts, size):
    result = {}
    named_pages = set()
    for number, section, spans, layout, width, height in reference_sections(pages, layouts, bookmarks, fonts, size):
        named_pages.add(number)
        layout["margin_candidates"].extend(reference_guidewords(spans, width, height, size))
        margins = {tuple(row["bbox_pt"]) for row in layout["margin_candidates"]}
        all_boxes = [tuple(span.evidence()["bbox_pt"]) for span in spans
                     if tuple(span.evidence()["bbox_pt"]) not in margins]
        body = [tuple(span.evidence()["bbox_pt"]) for span in spans
                if height * .075 < span.top < height * .93 and span.font and span.font[1] < size * 1.18
                and tuple(span.evidence()["bbox_pt"]) not in margins]
        for start in (0, height * .30, height * .42):
            if band := detect_lanes(body, all_boxes, width, height, size, start):
                result[number] = section, (band,)
                break
    for page, layout in zip(pages, layouts):
        number = int(page.get("number"))
        if number <= 2 or number in named_pages or layout["caption_candidates"]:
            continue
        width, height = float(page.get("width")), float(page.get("height"))
        margins = {tuple(row["bbox_pt"]) for row in layout["margin_candidates"]}
        spans = [(span, tuple(span.evidence()["bbox_pt"])) for span in read_spans(page, fonts)]
        content = [(span, box) for span, box in spans if box not in margins]
        body = [box for span, box in content if height * .075 < span.top < height * .93
                and span.font and abs(span.font[1] - size) <= .5]
        if len(body) < 32:
            continue
        boxes = [box for _, box in content]
        after_intro = max((box[3] for box in body if box[1] < height * .32 and box[0] < width * .35
                           and box[2] > width * .65), default=0)
        for start in dict.fromkeys((0, after_intro)):
            band = detect_lanes(body, boxes, width, height, size, start, min_rows=16,
                                shared_height=height * (.38 if start else .48))
            if band and len(band.gutters) == 1:
                result[number] = "body", (band,)
                break
    return result


def reference_guidewords(spans, width, height, size):
    if not spans:
        return []
    ordered = sorted(spans, key=lambda span: span.top)
    top = ordered[0].top
    header = [span for span in ordered if span.top <= top + size * .35]
    body = ordered[len(header):]
    if not body or top > height * .1 or body[0].top - max(span.top + span.height for span in header) < size * .85:
        return []
    entries = {normalized_heading(re.split(r"\s*[:;,]|\s+[—–-]\s+", span.text, maxsplit=1)[0])
               for span in body}
    guides = []
    for span in header:
        label = normalized_heading(span.text)
        if (span.font and span.font[1] <= size * 1.15 and span.width <= width * .32
                and re.fullmatch(r"[\w]+(?:[ -][\w]+){0,4}", span.text)
                and sum(char.isalpha() for char in label) >= 2 and label in entries):
            guides.append({**span.evidence(), "edge": "top", "signal": "reference_guideword", "matching_pages": 1})
    return guides


def detect_lanes(body, boxes, width, height, size, start, *, min_rows=3, shared_height=None):
    body = [box for box in body if box[1] >= start]
    occupied = []
    for left, _, right, _ in sorted(body):
        if not occupied or left > occupied[-1][1]:
            occupied.append([left, right])
        else:
            occupied[-1][1] = max(occupied[-1][1], right)
    gutters = [(a[1] + .5, b[0] - .5) for a, b in zip(occupied, occupied[1:])
               if b[0] - a[1] >= size * .58 and width * .24 <= a[1] < b[0] <= width * .77]
    if not 1 <= len(gutters) <= 2:
        return None
    limits = [0, *(sum(gutter) / 2 for gutter in gutters), width]
    lanes = [[box for box in body if left <= box[0] and box[2] <= right]
             for left, right in zip(limits, limits[1:])]
    if any(len({round(box[1] / 3) for box in lane}) < min_rows or
           max(box[2] for box in lane) - min(box[0] for box in lane) < width * .13 for lane in lanes):
        return None
    shared = min(max(box[3] for box in lane) for lane in lanes) - max(min(box[1] for box in lane) for lane in lanes)
    if shared < (shared_height if shared_height is not None else size * 1.8):
        return None
    top = max(0, min(box[1] for box in body) - size * .65)
    bottom = min(height, max(box[3] for box in body) + 2)
    band = ColumnBand(top, bottom, gutters[0], False, tuple(gutters[1:]))
    flow = ColumnFlow((band,))
    for box in boxes:
        flow.position(box)
    return band if not flow.conflicts else None

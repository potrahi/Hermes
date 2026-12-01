import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from statistics import median


CHAPTER_PREFIX = re.compile(r"^(?:chapter\s+\d+\b|\d+(?=\s+[^\W\d_]))\s*[.:-]?\s*", re.I)
CAPTION_PREFIX = re.compile(r"^(figure|fig\.?|table|example)\s+((?:\d+|[ivxlcdm]+|[a-z])[.\-–]\d+)(?:\s*[.:]|(?=\s)|$)", re.I)
PDF_DESTINATION = re.compile(r"(?:[^/\\:?#]+\.html)?#([1-9]\d*)", re.I)
PAGE_NUMBER = re.compile(r"^(\d+)(?:\s*\|.*)?$|\|\s*(\d+)$")
ROMAN_NUMBER = re.compile(r"M{0,3}(?:CM|CD|D?C{0,3})(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3})")
ROMAN_DIGITS = dict(zip("IVXLCDM", (1, 5, 10, 50, 100, 500, 1000)))
MIN_REPEATED_PAGES = 3
EDGE_FRACTION = 0.14
BODY_SHIFT_FRACTION = 0.075


@dataclass(frozen=True)
class Span:
    text: str
    left: float
    top: float
    width: float
    height: float
    font: tuple[str, float] | None
    linked_page: int | None = None

    def evidence(self):
        return {
            "text": self.text,
            "bbox_pt": [round(value, 2) for value in (
                self.left, self.top, self.left + self.width, self.top + self.height
            )],
            "font_family": self.font[0] if self.font else None,
            "font_size_pt": self.font[1] if self.font else None,
        }


def read_spans(page, fonts):
    for element in page.findall("text"):
        content = " ".join("".join(element.itertext()).split())
        if content:
            yield source_span(element, fonts, content)


def source_span(element, fonts, content):
    anchor = element.find(".//a") if CAPTION_PREFIX.fullmatch(content) else None
    target = None
    if anchor is not None and " ".join("".join(anchor.itertext()).split()) == content:
        target = PDF_DESTINATION.fullmatch(anchor.get("href", "").strip())
    return Span(
        content,
        float(element.attrib["left"]), float(element.attrib["top"]),
        float(element.attrib["width"]), float(element.attrib["height"]),
        fonts.get(element.get("font")),
        int(target[1]) if target else None,
    )


def roman_number(text):
    letters = "".join(unicodedata.normalize("NFKC", text).upper().split())
    if not letters or not ROMAN_NUMBER.fullmatch(letters):
        return None
    digits = [ROMAN_DIGITS[letter] for letter in letters]
    return sum(-value if value < following else value for value, following in zip(digits, digits[1:] + [0]))


def edge_signature(span, page, width, height):
    if height <= 0 or width <= 0:
        return None
    position = (span.top + span.height / 2) / height
    if EDGE_FRACTION < position < 1 - EDGE_FRACTION:
        return None
    edge = "top" if position <= EDGE_FRACTION else "bottom"
    side = "left" if (span.left + span.width / 2) < width / 2 else "right"
    match = PAGE_NUMBER.search(span.text)
    if match:
        # Footnote numbers can advance with page numbers inside the lower text area.
        if edge == "bottom" and position < .91:
            return None
        printed_page = int(match[1] or match[2])
        signal = "page_number_sequence", printed_page - page
    elif (printed_page := roman_number(span.text)) is not None:
        signal = "page_number_sequence", printed_page - page
    elif any(character.isalpha() for character in span.text):
        signal = "repeated_margin_text", span.text.casefold()
    else:
        return None
    return edge, side, round(position * 100), span.font, signal


def normalized_heading(text):
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFKC", text).casefold()))


def caption_key(text):
    label = normalized_heading(text)
    return "figure " + label[4:] if label.startswith("fig ") else label


def heading_evidence(body, bookmarks, body_size):
    candidates = []
    unmatched_chapters = []
    by_title = defaultdict(list)
    for span in body:
        label = normalized_heading(span.text)
        if label:
            by_title[label].append(span)

    for bookmark in bookmarks:
        title = bookmark["title"]
        chapter = CHAPTER_PREFIX.match(title)
        label = normalized_heading(title)
        matches = by_title.get(label, [])
        if chapter:
            matches = [*matches, *by_title.get(normalized_heading(title[chapter.end():]), [])]
        if not matches:
            if chapter:
                unmatched_chapters.append(title)
            continue

        span = max(matches, key=lambda match: match.font[1] if match.font else 0)
        larger = bool(span.font and body_size and span.font[1] >= body_size * 1.2)
        signals = ["same_page_bookmark_title"]
        if larger:
            signals.append("larger_than_typical_body")
        candidates.append({
            **span.evidence(),
            "bookmark_title": title,
            "bookmark_depth": bookmark["depth"],
            "signals": signals,
            "needs_review": len(matches) > 1 or not larger,
        })
    return candidates, unmatched_chapters


def body_geometry(spans, dominant_font):
    if dominant_font is None:
        return None
    representative = [span for span in spans if span.font == dominant_font and len(span.text) >= 25]
    if len(representative) < 4:
        return None
    return (
        median(span.left for span in representative),
        median(span.left + span.width for span in representative),
    )


def paired_top_folios(spans, height, size):
    if not spans:
        return []
    ordered = sorted(spans, key=lambda span: span.top)
    if ordered[0].top >= height * .085:
        return []
    top = ordered[0].top
    header = [span for span in ordered if span.top <= top + size * .45]
    following = ordered[len(header):]
    if (len(header) != 2 or not following or
            following[0].top < max(span.top + span.height for span in header) + size
            or any(not span.font or span.font[1] > size for span in header)):
        return []
    for number, title in (header, header[::-1]):
        if ((number.text.isdecimal() or roman_number(number.text) is not None)
                and len(title.text) <= 100 and sum(char.isalpha() for char in title.text) >= 3):
            return header
    return []


def profile_layout(document, fonts, bookmarks):
    bookmarks_by_page = defaultdict(list)
    for bookmark in bookmarks:
        if bookmark["page"] is not None:
            bookmarks_by_page[bookmark["page"]].append(bookmark)

    source_pages = []
    repeated_edges = defaultdict(set)
    interior_fonts = Counter()
    for page in document.findall("page"):
        number = int(page.attrib["number"])
        width, height = float(page.attrib["width"]), float(page.attrib["height"])
        spans = list(read_spans(page, fonts))
        edges = [(span, edge_signature(span, number, width, height)) for span in spans]
        for span, signature in edges:
            if signature is not None:
                repeated_edges[signature].add(number)
            if span.font and height > 0 and EDGE_FRACTION < span.top / height < 1 - EDGE_FRACTION:
                interior_fonts[span.font] += len(span.text)
        source_pages.append((number, width, height, spans, edges))

    interior_font = interior_fonts.most_common(1)[0][0] if interior_fonts else None
    prepared = []
    typical_fonts = Counter()
    for number, width, height, spans, edges in source_pages:
        margin_candidates = []
        body = []
        paired = set(paired_top_folios(spans, height, interior_font[1] if interior_font else 11))
        for span, signature in edges:
            support = len(repeated_edges[signature]) if signature is not None else 0
            repeated_body_text = signature and signature[-1][0] == "repeated_margin_text" and span.font == interior_font
            if span in paired:
                margin_candidates.append({**span.evidence(), "edge": "top", "matching_pages": 1,
                                          "signal": "paired_top_folio"})
            elif support >= MIN_REPEATED_PAGES and not repeated_body_text:
                margin_candidates.append({
                    **span.evidence(), "edge": signature[0], "matching_pages": support,
                    "signal": signature[-1][0],
                })
            else:
                body.append(span)
        font_chars = Counter()
        for span in body:
            if span.font:
                font_chars[span.font] += len(span.text)
        typical_fonts.update(font_chars)
        prepared.append((number, width, height, spans, body, margin_candidates, font_chars))

    typical_font = next(iter(typical_fonts.most_common(1)), (None, 0))[0]
    geometry_by_page = {}
    geometry_groups = defaultdict(list)
    for number, width, height, _, body, _, _ in prepared:
        geometry = body_geometry(body, typical_font)
        if geometry:
            geometry_by_page[number] = geometry
            geometry_groups[width, height, number % 2].append(geometry)

    typical_geometry = {
        group: tuple(median(axis) for axis in zip(*samples))
        for group, samples in geometry_groups.items() if len(samples) >= MIN_REPEATED_PAGES
    }

    pages = []
    previous_size = None
    for number, width, height, spans, body, margins, font_chars in prepared:
        headings, unmatched = heading_evidence(
            body, bookmarks_by_page[number], typical_font[1] if typical_font else None
        )
        captions = []
        for span in body:
            match = CAPTION_PREFIX.match(span.text)
            if match:
                kind = "figure" if match[1].lower().startswith("fig") else match[1].lower()
                entry = {
                    **span.evidence(), "type": kind, "label": match[2],
                    "possible_inline_reference": span.font == typical_font or (
                        kind == "figure" and span.linked_page not in (None, number)
                    ),
                }
                if match.end() == len(span.text) and span.font:
                    nearby = [
                        other for other in body
                        if other.font and abs(other.font[1] - span.font[1]) < 0.5 and abs(other.top - span.top) < 0.5
                        and -0.5 <= other.left - span.left - span.width <= 2.5 * span.font[1]
                        and not CAPTION_PREFIX.match(other.text)
                    ]
                    if nearby:
                        continuation = min(nearby, key=lambda other: other.left)
                        if span.text[-1:] not in ".:" and re.match(
                            r"^(?:and|or|above|below|illustrates?|shows?|depicts?|describes?)\b",
                            continuation.text, re.I,
                        ):
                            entry["possible_inline_reference"] = True
                        label_box = entry["bbox_pt"]
                        text_box = continuation.evidence()["bbox_pt"]
                        entry["caption_text"] = f"{span.text} {continuation.text}"
                        entry["caption_bbox_pt"] = [
                            label_box[0], min(label_box[1], text_box[1]), max(label_box[2], text_box[2]),
                            max(label_box[3], text_box[3]),
                        ]
                captions.append(entry)

        flags = []
        if not spans:
            flags.append("no_extracted_text")
        if unmatched or any(candidate["needs_review"] for candidate in headings):
            flags.append("heading_needs_review")
        if captions:
            flags.append("technical_caption_candidates")
        if previous_size and previous_size != (width, height):
            flags.append("page_size_changed")
        previous_size = width, height

        geometry = geometry_by_page.get(number)
        reference = typical_geometry.get((width, height, number % 2))
        if geometry and reference and any(
            abs(observed - expected) > width * BODY_SHIFT_FRACTION
            for observed, expected in zip(geometry, reference)
        ):
            flags.append("body_geometry_shift")

        pages.append({
            "page": number,
            "flags": flags,
            "fonts": [
                {"family": family, "size_pt": size, "text_character_count": count}
                for (family, size), count in font_chars.most_common()
            ],
            "body_horizontal_bounds_pt": [round(value, 2) for value in geometry] if geometry else None,
            "margin_candidates": margins,
            "heading_candidates": headings,
            "unmatched_chapter_bookmarks": unmatched,
            "caption_candidates": captions,
        })

    return {
        "typical_body_font": (
            {"family": typical_font[0], "size_pt": typical_font[1]} if typical_font else None
        ),
        "coordinate_origin": "top_left",
        "pages": pages,
    }

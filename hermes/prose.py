import re
import unicodedata
from dataclasses import dataclass
from statistics import median

from .layout import Span, source_span


LIGATURE_GAP = re.compile(r"([ﬀ-ﬆ]) +(?=[a-z])")
SPLIT_FF = re.compile(r"\b((?:diff|eff|aff|buff|trade-off)) (?=(?:er|ect|ort|s\b))", re.I)
WORD = re.compile(r"[^\W\d_]+(?:[-‐][^\W\d_]+)*")
LIST_MARKER = re.compile(r"^(?:([•▪■●])\s*|(\d+)\.\s+)")
REFERENCE_MARKER = re.compile(r"^\[\d+\]\s+")
MONOSPACE = re.compile(r"mono|lettergothic|courier", re.I)
STOP = re.compile(r"""[.!?][”’"'\])]*$""")


@dataclass(frozen=True)
class Run:
    text: str
    styles: tuple[str, ...] = ()


@dataclass(frozen=True)
class Fragment:
    span: Span
    runs: tuple[Run, ...]


@dataclass(frozen=True)
class Line:
    page: int
    bbox: tuple[float, float, float, float]
    flow_top: float
    runs: tuple[Run, ...]
    kind: str
    level: int | None = None
    marker: str | None = None

    @property
    def text(self):
        return "".join(run.text for run in self.runs)


def normalize_prose(text):
    text = LIGATURE_GAP.sub(r"\1", text)
    text = SPLIT_FF.sub(r"\1", text)
    text = re.sub(r" +(?=[,.;!?])", "", text)
    return "".join(
        unicodedata.normalize("NFKC", character) if "ﬀ" <= character <= "ﬆ" else character
        for character in text
    )


def fragment_runs(element, styles=()):
    style = {"b": "strong", "i": "em"}.get(element.tag)
    if style and style not in styles:
        styles += (style,)
    if element.text:
        yield Run(element.text, styles)
    for child in element:
        yield from fragment_runs(child, styles)
        if child.tail:
            yield Run(child.tail, styles)


def page_rows(page, fonts, layout, body_size):
    margin_boxes = {tuple(candidate["bbox_pt"]) for candidate in layout["margin_candidates"]}
    fragments = []
    for element in page.findall("text"):
        text = " ".join("".join(element.itertext()).split())
        if not text:
            continue
        span = source_span(element, fonts, text)
        if tuple(span.evidence()["bbox_pt"]) not in margin_boxes:
            fragments.append(Fragment(span, tuple(fragment_runs(element))))

    # Drop caps overlap the following lines, so pair them with the first line
    # that starts beside them before grouping the remaining text by baseline.
    attached = {}
    base_fragments = []
    for fragment in fragments:
        span = fragment.span
        if len(span.text) == 1 and span.text.isupper() and span.font and span.font[1] >= body_size * 2:
            following = [
                item for item in fragments
                if item.span.text[0].islower() and item.span.font
                and item.span.font[1] <= body_size * 1.15
                and 0 <= item.span.top - span.top < span.height
                and abs(item.span.left - span.left - span.width) <= body_size * 0.65
            ]
            if following:
                attached.setdefault(id(min(following, key=lambda item: item.span.top)), []).append(fragment)
                continue
        if span.font and span.font[1] <= body_size * 0.66 and re.fullmatch(r"[ivxlcdm]{1,5}|\d{1,3}", span.text):
            near = [
                item for item in fragments
                if item.span.font and abs(item.span.font[1] - body_size) <= 1
                and abs(item.span.top - span.top) <= body_size * 0.5
                and abs(item.span.left + item.span.width - span.left) <= body_size * 0.3
                and item.span.left < span.left
            ]
            if near:
                base = min(near, key=lambda item: abs(item.span.top - span.top))
                attached.setdefault(id(base), []).append(Fragment(span, (Run(span.text, ("sup",)),)))
                continue
        base_fragments.append(fragment)

    rows = []
    anchors = []
    for fragment in sorted(base_fragments, key=lambda item: item.span.top + item.span.height * 0.75):
        anchor = fragment.span.top + fragment.span.height * 0.75
        if not anchors or anchor - anchors[-1] > body_size * 0.32:
            rows.append([])
            anchors.append(anchor)
        rows[-1].append(fragment)
        rows[-1].extend(attached.get(id(fragment), []))
    return [sorted(row, key=lambda item: item.span.left) for row in rows]


def row_runs(row, body_size, raw=False):
    runs = []
    previous = None
    for fragment in row:
        span = fragment.span
        if previous:
            gap = span.left - previous.left - previous.width
            drop_cap = len(previous.text) == 1 and previous.text.isupper() and (
                previous.font and previous.font[1] >= body_size * 2
            )
            if not raw and (drop_cap or (gap < -body_size * 0.3 and span.text[0].islower())):
                if runs:
                    runs[-1] = Run(runs[-1].text.rstrip(), runs[-1].styles)
                first, *rest = fragment.runs
                part = (Run(first.text.lstrip(), first.styles), *rest)
            else:
                part = fragment.runs
                if gap > body_size * 0.15 and not (
                    runs[-1].text[-1:].isspace() or part[0].text[:1].isspace()
                    or span.text[0] in ".,;:!?)]}”’"
                ):
                    count = max(1, min(32, round(gap / (body_size * 0.42)))) if raw else 1
                    runs.append(Run(" " * count))
        else:
            part = fragment.runs
        runs.extend(part)
        previous = span

    cleaned = []
    for run in runs:
        text = run.text if raw else re.sub(r"\s+", " ", normalize_prose(run.text))
        if cleaned and cleaned[-1].text.endswith(" ") and not raw:
            text = text.lstrip()
        if text:
            cleaned.append(Run(text, run.styles))
    return trim_runs(cleaned)


def trim_runs(runs):
    if runs:
        runs[0] = Run(runs[0].text.lstrip(), runs[0].styles)
        runs[-1] = Run(runs[-1].text.rstrip(), runs[-1].styles)
    return tuple(run for run in runs if run.text)


def strip_marker(runs, length):
    remaining = []
    for run in runs:
        if length >= len(run.text):
            length -= len(run.text)
        else:
            remaining.append(Run(run.text[length:], run.styles))
            length = 0
    return trim_runs(remaining)


def line_spacing(lines, size):
    starts = [line.flow_top for line in lines if line.kind in ("paragraph", "list_item")]
    deltas = [b - a for a, b in zip(starts, starts[1:]) if size * 0.92 <= b - a <= size * 1.55]
    return median(deltas) if deltas else size * 1.2


def append_line(runs, next_runs, words):
    previous = "".join(run.text for run in runs)
    following = "".join(run.text for run in next_runs)
    tail = re.search(r"([^\W\d_]+)([-‐\u00ad])$", previous)
    head = re.match(r"[^\W\d_]+", following)
    uncertain = False
    if tail and head:
        prefix, character = tail.groups()
        left, right = prefix.casefold(), head[0].casefold()
        joined, hyphenated = left + right, f"{left}-{right}"
        if character == "\u00ad" or (
            hyphenated not in words and (joined in words or character == "‐")
        ):
            last = runs[-1]
            runs[-1] = Run(last.text[:-1], last.styles)
        elif hyphenated not in words:
            uncertain = True
    elif not previous.endswith("/") or not following[:1].isupper():
        runs.append(Run(" "))
    runs.extend(next_runs)
    return uncertain

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path
from statistics import median

from .layout import Span, source_span


LIGATURE_GAP = re.compile(r"([ﬀ-ﬆ]) +(?=[a-z])")
SPLIT_FF = re.compile(r"\b((?:diff|eff|aff|buff|trade-off)) (?=(?:er|ect|ort|s\b))", re.I)
WORD = re.compile(r"[^\W\d_]+(?:[-‐‑][^\W\d_]+)*")
BULLET = r"[•▪■●‣◦]"
LIST_MARKER = re.compile(rf"^(?:({BULLET})(?:\s*{BULLET})*\s*|(\d+)\.\s+)")
REFERENCE_MARKER = re.compile(r"^\[\d+\]\s+")
MONOSPACE = re.compile(r"mono|lettergothic|courier", re.I)
CODE_CUE = re.compile(
    r"""(?im)^\s*(?:[{}]\s*$|\$\s+\S|>>>\s+|(?:select|where|having|group by|order by|create|import)\s+\S"""
    r"""|from\s+\S+\s+import\s|@prefix\s+\S+\s*<|\([^\n]*?\)\s*-\[:|\?\w+\s+:\w+"""
    r"""|\w+\([^\n]*,[^\n]*\)\.\s*$|\$\w+\s+.*\$\w+|\w+\([^\n]*\)\s+(?:not\s+)?like\s+['"])"""
    r"""|[{};]|["'][^"'\n]+["']\s*:|\b\w+\s*=(?!=)\s*\S"""
)
STOP = re.compile(r"""[.!?][”’"'\])]*$""")
LINE_END_WORD = re.compile(rf"({WORD.pattern})([-‐‑\u00ad])$")
ENGLISH_DICTIONARY = Path(__file__).resolve().parents[1] / "models" / "cmudict" / "cmudict.dict"
SUSPENDED_COMPOUND = re.compile(rf"^(?:and|or|to)\s+({WORD.pattern})", re.I)
BOUND_PREFIXES = {"de", "dis", "mis", "non", "over", "pre", "re", "un", "under"}
PATH_EXAMPLE = re.compile(r"(?i)(?:/[\w.-]+/|[a-z][\w+.-]*://)\S+")
COUNTED_PATH = re.compile(r"\s*\d+\s+/\S*\s*")


@dataclass(frozen=True)
class Run:
    text: str
    styles: tuple[str, ...] = ()
    source_href: str | None = None
    href: str | None = None
    anchor: str | None = None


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
    code_pitch: float | None = None
    flow_left: float | None = None
    asset: dict | None = None
    font: tuple[str, float] | None = None
    caption_body_left: float | None = None
    figure_label_left: float | None = None
    callout: str | None = None
    inset_group: str | None = None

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


def fragment_runs(element, styles=(), href=None):
    style = {"b": "strong", "i": "em"}.get(element.tag)
    if style and style not in styles:
        styles += (style,)
    if element.tag == "a":
        href = element.get("href")
    if element.text:
        yield Run(element.text, styles, source_href=href)
    for child in element:
        yield from fragment_runs(child, styles, href)
        if child.tail:
            yield Run(child.tail, styles, source_href=href)


def page_rows(page, fonts, layout, body_size, exclude_span=None, position=None):
    margin_boxes = {tuple(candidate["bbox_pt"]) for candidate in layout["margin_candidates"]}
    groups = defaultdict(list)
    for element in page.findall("text"):
        text = " ".join("".join(element.itertext()).split())
        if not text:
            continue
        span = source_span(element, fonts, text)
        if exclude_span and exclude_span(span):
            continue
        box = tuple(span.evidence()["bbox_pt"])
        if box not in margin_boxes:
            styles = ("code",) if span.font and MONOSPACE.search(span.font[0]) else ()
            group = position(box) if position else (0, 0)
            groups[group].append(Fragment(span, tuple(fragment_runs(element, styles))))

    return {group: fragment_rows(fragments, body_size) for group, fragments in groups.items()}


def fragment_rows(fragments, body_size):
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
                and -0.05 <= item.span.top - span.top < span.height
                and abs(item.span.left - span.left - span.width) <= body_size * 0.65
            ]
            if following:
                attached.setdefault(id(min(following, key=lambda item: item.span.top)), []).append(fragment)
                continue
        if span.font and span.font[1] <= body_size * 0.66 and re.fullmatch(r"[ivxlcdm]{1,5}|\d{1,3}", span.text):
            near = [
                item for item in fragments
                if item.span.font and body_size * .8 <= item.span.font[1] <= body_size + 1
                and span.font[1] <= item.span.font[1] * .7
                and abs(item.span.top - span.top) <= body_size * 0.5
                and abs(item.span.left + item.span.width - span.left) <= body_size * 0.3
                and item.span.left < span.left
            ]
            if near:
                base = min(near, key=lambda item: abs(item.span.top - span.top))
                runs = tuple(replace(run, styles=(*run.styles, "sup")) for run in fragment.runs)
                attached.setdefault(id(base), []).append(Fragment(span, runs))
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
    return [sorted(without_duplicate_bullets(row), key=lambda item: item.span.left) for row in rows]


def without_duplicate_bullets(row):
    for fragment in row:
        span = fragment.span
        if span.text in ("•", "▪", "■", "●") and any(
            other.span.text.startswith(span.text + " ")
            and abs(other.span.left - span.left) < 0.5
            and abs(other.span.top - span.top) < 0.5
            for other in row
        ):
            continue
        yield fragment


def read_code_row(row):
    if not all(fragment.span.font and MONOSPACE.search(fragment.span.font[0]) for fragment in row):
        return None
    segments = [(fragment.span, "".join(run.text for run in fragment.runs)) for fragment in row]
    pitches = [span.width / len(text) for span, text in segments if span.width > 0]
    if not pitches:
        return None
    pitch = median(pitches)
    cells = []
    previous = None
    for span, text in segments:
        if previous and text == previous[1] and abs(span.left - previous[0].left) < .5:
            continue
        left = round((span.left - segments[0][0].left) / pitch)
        if left > len(cells):
            cells.extend(" " * (left - len(cells)))
        cells.extend(text)
        previous = span, text
    return "".join(cells).rstrip(), pitch


def code_block_kind(text):
    if CODE_CUE.search(text) or PATH_EXAMPLE.fullmatch(text):
        return "code"
    lines = [line for line in text.splitlines() if line.strip()]
    if len(lines) >= 2 and all(COUNTED_PATH.fullmatch(line) for line in lines):
        return "program_output"
    return "review"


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
                    runs[-1] = replace(runs[-1], text=runs[-1].text.rstrip())
                first, *rest = fragment.runs
                part = (replace(first, text=first.text.lstrip()), *rest)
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
        text = run.text if raw or "code" in run.styles else re.sub(r"\s+", " ", normalize_prose(run.text))
        if cleaned and cleaned[-1].text.endswith(" ") and not raw:
            text = text.lstrip()
        if text:
            styles = tuple(style for style in run.styles if style != "code") if raw else run.styles
            cleaned.append(replace(run, text=text, styles=styles))
    return trim_runs(cleaned)


def trim_runs(runs):
    if runs:
        runs[0] = replace(runs[0], text=runs[0].text.lstrip())
        runs[-1] = replace(runs[-1], text=runs[-1].text.rstrip())
    return tuple(run for run in runs if run.text)


def strip_marker(runs, length):
    remaining = []
    for run in runs:
        if length >= len(run.text):
            length -= len(run.text)
        else:
            remaining.append(replace(run, text=run.text[length:]))
            length = 0
    return trim_runs(remaining)


def line_spacing(lines, size):
    starts = [line.flow_top for line in lines if line.kind in ("paragraph", "list_item")]
    deltas = [b - a for a, b in zip(starts, starts[1:]) if size * 0.92 <= b - a <= size * 1.55]
    return median(deltas) if deltas else size * 1.2


@cache
def english_words():
    if not ENGLISH_DICTIONARY.is_file():
        return frozenset()
    with ENGLISH_DICTIONARY.open(encoding="utf-8") as source:
        return frozenset(word for line in source if WORD.fullmatch(word := line.split(" ", 1)[0].split("(")[0]))


def word_break(previous, following, tail, head, words, dictionary, neighbors):
    prefix, character = tail.groups()
    left, right = (part.casefold().replace("‐", "-").replace("‑", "-") for part in (prefix, head[0]))
    joined, hyphenated = left + right, f"{left}-{right}"
    if character == "\u00ad":
        return "join"
    if character == "‑":
        return "keep"
    suspended = SUSPENDED_COMPOUND.match(following)
    if (suspended and (left in dictionary or left in words or left == "mid" or left in BOUND_PREFIXES)
            and any(mark in suspended[1] for mark in ("-", "‐", "‑"))):
        return "space"
    if joined in words and hyphenated in words:
        before = WORD.findall(previous[:tail.start()].casefold())
        after = WORD.findall(following[head.end():].casefold())
        options = [variant for variant in (joined, hyphenated) if (
            (before and (before[-1], variant) in neighbors) or (after and (variant, after[0]) in neighbors)
        )]
        if len(options) == 1:
            return "join" if options[0] == joined else "keep"
        return "review"
    if hyphenated in words:
        return "keep"
    if joined in words:
        return "join"
    if hyphenated in dictionary:
        return "review" if joined in dictionary else "keep"
    # Publishers often use the distinct U+2010 glyph for a discretionary line break.
    if character == "‐":
        return "join"
    known_parts = all(len(part) >= 2 and part in dictionary for part in hyphenated.split("-"))
    if joined in dictionary and min(len(left), len(right)) >= 2 and not known_parts:
        return "join"
    if known_parts and joined not in dictionary and (
        left not in BOUND_PREFIXES or sum(term.startswith(f"{left}-") for term in words) >= 3
    ):
        return "keep"
    return "review"


def append_line(runs, next_runs, words, dictionary=(), neighbors=()):
    previous = "".join(run.text for run in runs)
    following = "".join(run.text for run in next_runs)
    if (runs and next_runs and "code" in runs[-1].styles and "code" in next_runs[0].styles
            and previous.endswith(("-", "/", "_")) and following[:1].isalnum()):
        runs.extend(next_runs)
        return False
    tail = LINE_END_WORD.search(previous)
    head = WORD.match(following)
    uncertain = False
    if tail and head and "code" not in runs[-1].styles and "code" not in next_runs[0].styles:
        decision = word_break(previous, following, tail, head, words, dictionary, neighbors)
        if decision == "join":
            last = runs[-1]
            runs[-1] = replace(last, text=last.text[:-1])
        elif decision == "space":
            runs.append(Run(" "))
        uncertain = decision == "review"
    elif not previous.endswith("/") or not following[:1].isupper():
        runs.append(Run(" "))
    runs.extend(next_runs)
    return uncertain

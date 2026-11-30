import re

from .figure_discovery import document_geometry
from .prose import MONOSPACE, row_runs


MARKER = r"(?:\d{1,3}|[ivxlcdm]{1,5})"
NOTE_START = re.compile(rf"^({MARKER})[.)]?\s+(?=\S)", re.I)
SUPERSCRIPT = re.compile(MARKER, re.I)


def separator_rules(source, number, geometry, size):
    try:
        pages, _ = document_geometry(source, [(number, geometry)])
    except ImportError:
        return ()
    return tuple(
        box for box in pages.get(number, ((), (), False, ()))[3]
        if box[1] >= geometry["height_pt"] * .52
        and box[2] - box[0] >= size * 3 and box[3] - box[1] <= 2
    )


def starts_after_separator(first, rules, size):
    for left, top, right, bottom in rules:
        if abs(first.left - left) > size or not 0 <= first.top - bottom <= size * 1.25:
            continue
        # A table grid repeats horizontal edges at the same width near its rows.
        if not any(.5 < abs(y - top) <= size * 2.5
                   and abs(x - left) <= 2 and abs(end - right) <= 2 for x, y, end, _ in rules):
            return True
    return False


def identify_footnote_rows(rows, height, size, get_rules):
    references = {
        run.text.strip().casefold() for row in rows for fragment in row for run in fragment.runs
        if "sup" in run.styles
    }
    previous = None
    note_left = None
    ruled = False
    for index, row in enumerate(rows):
        first = row[0].span
        if (first.top < height * .55
                or not all(f.span.font and f.span.font[1] <= size - 1.5 for f in row)
                or all(MONOSPACE.search(f.span.font[0]) for f in row)):
            previous = None
            continue
        text = "".join(run.text for run in row_runs(row, size))
        match = NOTE_START.match(text)
        marker = match[1] if match else None
        # A separate marker at the left of the note can have a lower baseline than its text.
        if marker is None and len(row) > 1 and SUPERSCRIPT.fullmatch(first.text):
            marker = first.text
        adjacent = previous is not None and 0 < first.top - previous.top <= first.font[1] * 1.9
        same_run = adjacent and abs(first.left - note_left) <= size * .5
        if marker:
            key = marker.casefold()
            ruled = (same_run and ruled) or starts_after_separator(first, get_rules(), size)
            if ruled or key in references:
                note_left = first.left
                previous = first
                yield index, ("footnote", key)
            else:
                previous = None
        elif adjacent and note_left - size * .35 <= first.left <= note_left + size * 1.5:
            previous = first
            yield index, ("footnote_continuation", None)
        else:
            previous = None

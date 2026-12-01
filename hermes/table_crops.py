from collections import defaultdict
from itertools import pairwise
from statistics import median

from .regions import intersects


def stripes(paths, *, gap):
    at_height = defaultdict(list)
    for left, top, right, bottom in paths:
        if right - left >= 6:
            at_height[round(top * 2)].append((left, top, right, bottom))
    for paths_on_row in (at_height[key] for key in sorted(at_height)):
        row = []
        for left, top, right, bottom in sorted(paths_on_row):
            if row and left <= row[-1][2] + gap and abs(bottom - row[-1][3]) <= 1:
                row[-1][2] = max(right, row[-1][2])
            else:
                row.append([left, top, right, bottom])
        yield from (box for box in row if box[2] - box[0] >= 32)


def aligned(a, b, *, tolerance=9):
    return abs(a[0] - b[0]) <= 3 and abs(a[2] - b[2]) <= tolerance


def table_rules(paths):
    return list(stripes((b for b in paths if 0 <= b[3] - b[1] <= 1.8), gap=52))


def table_bands(paths):
    return list(stripes((b for b in paths if 7 <= b[3] - b[1] <= 25), gap=2))


def ruled_tables(rules, headers, spans):
    """Find rows enclosed by a header band or by repeated horizontal rules."""
    runs = []
    for stripe in rules:
        matches = [run for run in runs if 5 <= stripe[1] - run[-1][1] <= 29 and aligned(stripe, run[-1])]
        if len(matches) == 1:
            matches[0].append(stripe)
        else:
            runs.append([stripe])

    boxes = []
    for run in runs:
        left, first_rule, right, _ = run[0]
        top = next((band[1] for band in reversed(headers)
                    if 5 <= first_rule - band[3] <= 29 and aligned(band, run[0])), None)
        if top is None and len(run) < 2:
            continue
        if top is None:
            step = median(b[1] - a[1] for a, b in pairwise(run))
            top = max(0, first_rule - step * 2.15)
        bottom = run[-1][3]
        cells = [box for box in spans if left - 1 <= box[0] < box[2] <= right + 1
                 and top <= box[1] < box[3] <= bottom + 1]
        if len(cells) >= 3 and any(box[3] < first_rule for box in cells):
            boxes.append((left, top, right, bottom))
    return boxes


def complete_table(box, rules, headers):
    """Include visible table edges just outside the model's rectangle."""
    left, top, right, bottom = box
    bounds = [edge for edge in (*headers, *rules) if abs(left - edge[0]) <= 6 and abs(right - edge[2]) <= 9
              and top - 8 <= edge[1] <= bottom + 12 and edge[3] <= bottom + 12]
    return (
        min([left, *(edge[0] for edge in bounds)]), min([top, *(edge[1] for edge in bounds)]),
        max([right, *(edge[2] for edge in bounds)]), max([bottom, *(edge[3] for edge in bounds)]),
    )


def table_header(spans, box):
    cells = [span for span in spans if intersects(span.evidence()["bbox_pt"], box)]
    if not cells:
        return ""
    top = min(span.top for span in cells)
    return " ".join(span.text.casefold() for span in sorted(cells, key=lambda span: span.left)
                    if span.top <= top + 2)

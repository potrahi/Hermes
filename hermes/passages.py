import re
from dataclasses import replace


ATTRIBUTION = re.compile(r"^[—–]\s*\S")
PROSE = {"paragraph", "review"}


def mostly_italic(line):
    letters = sum(char.isalpha() for char in line.text)
    emphasized = sum(char.isalpha() for run in line.runs if "em" in run.styles for char in run.text)
    return letters > 0 and emphasized >= letters * .8


def mark_indented_passages(lines, body_bounds, size):
    if not body_bounds:
        return lines
    result = list(lines)
    body_left = body_bounds[0]
    for index, credit in enumerate(lines):
        if index == 0 or credit.kind not in PROSE or not ATTRIBUTION.match(credit.text):
            continue
        previous = lines[index - 1]
        left = previous.bbox[0]
        if credit.bbox[0] < left - size * .5 or left < body_left + size * .85:
            continue
        start = index
        for offset in range(index - 1, -1, -1):
            line = lines[offset]
            if (line.kind not in PROSE or not mostly_italic(line) or abs(line.bbox[0] - left) > size * .45
                    or not 0 < lines[offset + 1].flow_top - line.flow_top <= size * 1.7):
                break
            start = offset
        if start < index:
            result[start:index] = [replace(line, kind="quotation") for line in lines[start:index]]
            result[index] = replace(credit, kind="quote_credit")

    for index, intro in enumerate(lines[:-1]):
        if result[index].kind != "paragraph" or not intro.text.endswith(":"):
            continue
        first = result[index + 1]
        left = first.bbox[0]
        if (first.kind != "paragraph" or left < min(intro.bbox[0], body_left) + size * 1.25
                or not size * .8 <= first.flow_top - intro.flow_top <= size * 3):
            continue
        end = index + 2
        while end < len(lines):
            line = result[end]
            if (line.kind != "paragraph" or abs(line.bbox[0] - left) > size * .45
                    or line.flow_top - lines[end - 1].flow_top > size * 1.65):
                break
            end += 1
        # A normal first-line indent is followed immediately by a line at the body margin.
        if (end == index + 2 and end < len(lines) and result[end].kind == "paragraph"
                and lines[end].flow_top - first.flow_top <= size * 1.4):
            continue
        result[index + 1:end] = [replace(line, kind="inset") for line in lines[index + 1:end]]
    return result

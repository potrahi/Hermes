import re
from dataclasses import replace

from .prose import LIST_MARKER, STOP, normalize_prose, strip_marker


ATTRIBUTION = re.compile(r"^[—–]\s*\S")


def mostly_italic(line):
    letters = sum(char.isalpha() for char in line.text)
    emphasized = sum(char.isalpha() for run in line.runs if "em" in run.styles for char in run.text)
    return letters > 0 and emphasized >= letters * .8


def prose_line(line):
    return line.kind == "paragraph" or (
        line.kind == "review" and (line.font is not None or mostly_italic(line))
    )


def reflow(line, kind):
    runs = tuple(replace(run, text=re.sub(r"\s+", " ", normalize_prose(run.text))) for run in line.runs)
    return replace(line, kind=kind, runs=runs)


def mark_indented_passages(lines, body_bounds, size):
    if not body_bounds:
        return lines
    result = list(lines)
    body_left = body_bounds[0]
    for index, credit in enumerate(lines):
        if not prose_line(credit) or not ATTRIBUTION.match(credit.text):
            continue
        if index == 0:
            if (len(lines) > 1 and credit.font and credit.font[1] < size
                    and credit.bbox[0] >= body_left + size * 1.25
                    and prose_line(lines[1]) and lines[1].bbox[0] >= body_left + size * .85):
                result[index] = reflow(credit, "quote_credit")
            continue
        previous = lines[index - 1]
        left = previous.bbox[0]
        italic = mostly_italic(previous)
        signed_italic = italic and credit.bbox[0] >= left + size * .7 and previous.font and previous.font[1] < size
        if credit.bbox[0] < left - size * .5 or (left < body_left + size * .85 and not signed_italic):
            continue
        # A regular-weight quotation needs matching small type and a visibly inset body.
        if not italic and (not previous.font or previous.font[1] > size - 1
                           or not credit.font or abs(previous.font[1] - credit.font[1]) > .75):
            continue
        start = index
        for offset in range(index - 1, -1, -1):
            line = lines[offset]
            matches = mostly_italic(line) if italic else bool(
                line.font and abs(line.font[1] - previous.font[1]) <= .75
            )
            following = lines[offset + 1]
            aligned = (abs(line.bbox[0] - left) <= size * .55
                       or (offset < index - 1 and abs(line.bbox[2] - following.bbox[2]) <= size * .55))
            if (not prose_line(line) or not matches or not aligned or ATTRIBUTION.match(line.text)
                    or not 0 < following.flow_top - line.flow_top <= size * 1.85):
                break
            start = offset
        if start < index:
            result[start:index] = [reflow(line, "quotation") for line in lines[start:index]]
            result[index] = reflow(credit, "quote_credit")
            for offset in range(index + 1, len(lines)):
                tail = lines[offset]
                preceding = lines[offset - 1]
                if (not prose_line(tail) or not tail.font or not credit.font
                        or abs(tail.font[1] - credit.font[1]) > .75 or ATTRIBUTION.match(tail.text)
                        or abs(tail.bbox[0] - credit.bbox[0]) > size * .45
                        or not 0 < tail.flow_top - preceding.flow_top <= size * 1.45
                        or STOP.search(preceding.text)):
                    break
                result[offset] = reflow(tail, "quote_credit")

    for index, intro in enumerate(lines[:-1]):
        introduction = "".join(run.text for run in intro.runs if "sup" not in run.styles).rstrip()
        if result[index].kind != "paragraph" or not introduction.endswith(":"):
            continue
        first = result[index + 1]
        left = first.bbox[0]
        if (first.kind not in ("paragraph", "review") or not prose_line(first)
                or left < min(intro.bbox[0], body_left) + size * 1.25
                or not size * .8 <= first.flow_top - intro.flow_top <= size * 3):
            continue
        if mark_inset_list(result, index + 1, left, size):
            continue
        end = index + 2
        while end < len(lines):
            line = result[end]
            if (line.kind not in ("paragraph", "review") or not prose_line(line)
                    or abs(line.bbox[0] - left) > size * .45
                    or line.flow_top - lines[end - 1].flow_top > size * 1.85):
                break
            end += 1
        # A normal first-line indent is followed immediately by a line at the body margin.
        if (end == index + 2 and end < len(lines) and result[end].kind == "paragraph"
                and lines[end].flow_top - first.flow_top <= size * 1.4):
            continue
        result[index + 1:end] = [reflow(line, "inset") for line in lines[index + 1:end]]
    bullet = None
    for index, line in enumerate(result):
        if line.kind == "list_item" and line.marker and not line.marker.isdecimal():
            bullet = line
        elif (bullet and line.kind == "review" and line.font == bullet.font
              and size * .35 <= line.bbox[0] - bullet.bbox[0] <= size * 2
              and 0 < line.flow_top - result[index - 1].flow_top <= size * 1.45):
            result[index] = reflow(line, "paragraph")
        else:
            bullet = None
    for start, end in small_prose_passages(result, size):
        result[start:end] = [reflow(line, "inset") for line in result[start:end]]
    return result


def mark_inset_list(lines, start, left, size):
    end = start + 1
    numbered = {}
    while end < len(lines):
        line = lines[end]
        if (line.kind not in ("paragraph", "review", "list_item") or line.bbox[0] < left - size * .3
                or not 0 < line.flow_top - lines[end - 1].flow_top <= size * 2.15):
            break
        if line.kind == "list_item" and line.marker and line.marker.isdecimal():
            numbered[end] = int(line.marker), None
        elif prose_line(line) and (marker := LIST_MARKER.match(line.text)) and marker[2]:
            numbered[end] = int(marker[2]), marker.end()
        elif not prose_line(line):
            break
        end += 1
    if [number for number, _ in numbered.values()] != list(range(1, len(numbered) + 1)) or len(numbered) < 2:
        return False
    key = f"inset-{lines[start].page}-{round(lines[start].flow_top * 100)}"
    for index in range(start, end):
        line = lines[index]
        if index in numbered:
            number, offset = numbered[index]
            if offset is not None:
                line = reflow(line, "list_item")
                line = replace(line, runs=strip_marker(line.runs, offset), marker=str(number))
        else:
            line = reflow(line, "paragraph")
        lines[index] = replace(line, inset_group=key)
    return True


def small_prose_passages(lines, size):
    start = 0
    while start < len(lines):
        first = lines[start]
        if first.kind != "review" or not first.font:
            start += 1
            continue
        end = start + 1
        while end < len(lines):
            line = lines[end]
            if (line.kind != "review" or line.font != first.font
                    or abs(line.bbox[0] - first.bbox[0]) > size * 1.6
                    or not size * .65 <= line.flow_top - lines[end - 1].flow_top <= size * 1.7):
                break
            end += 1
        if end - start >= 2:
            passage = lines[start:end]
            right = max(line.bbox[2] for line in passage)
            wrapped = sum(line.bbox[2] >= right - size * 1.4 and len(line.text.split()) >= 8
                          and not STOP.search(line.text) for line in passage[:-1])
            two_line_sentence = (len(passage) == 2 and wrapped == 1 and len(first.text.split()) >= 11
                                 and first.bbox[2] - first.bbox[0] >= size * 12)
            if (wrapped >= 2 or two_line_sentence) and any(STOP.search(line.text) for line in passage):
                yield start, end
        start = end

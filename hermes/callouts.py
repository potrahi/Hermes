import re

from .regions import intersects


LEGEND = re.compile(r"This element (?:signifies|indicates) an? ([a-z ]+)\.", re.I)


def legend_label(spans, box, size):
    for span in spans:
        gap = max(span.left - box[2], box[0] - span.left - span.width)
        if 0 <= gap <= size * 3 and abs(span.top - box[1]) <= size:
            if match := LEGEND.fullmatch(span.text):
                return match[1].capitalize()
    return None


def find_callouts(lines, boxes, size, obstacles):
    """Pair a recurring icon with a nearby, consistently inset run of text."""
    claimed = set()
    for box in sorted(boxes, key=lambda item: item[1]):
        if any(intersects(box, other) for other in obstacles):
            continue
        choices = []
        for side in ("left", "right"):
            def beside(line):
                if line.kind not in ("paragraph", "heading", "list_item", "reference", "review"):
                    return False
                return line.bbox[0] >= box[2] + 2 if side == "left" else line.bbox[2] <= box[0] - 2

            for i, line in enumerate(lines):
                if i in claimed or not beside(line) or abs(line.bbox[1] - box[1]) > size * .8:
                    continue
                gap = line.bbox[0] - box[2] if side == "left" else box[0] - line.bbox[2]
                if not 2 <= gap <= size * 3 or line.bbox[2] - line.bbox[0] < size * 3:
                    continue
                end = i + 1
                while end < len(lines) and end not in claimed:
                    following = lines[end]
                    if (not beside(following) or abs(following.bbox[0] - line.bbox[0]) > size * 1.25
                            or following.bbox[1] - lines[end - 1].bbox[1] > size * 1.95
                            or any(other != box and abs(other[1] - following.bbox[1]) <= size * .8
                                   for other in boxes)):
                        break
                    end += 1
                choices.append((side, i, end))
                break
        if len(choices) == 1:
            side, start, end = choices[0]
            claimed.update(range(start, end))
            yield box, side, start, end

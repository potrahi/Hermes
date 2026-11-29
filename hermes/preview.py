from dataclasses import asdict
from html import escape
from itertools import groupby

from .inspection import inspect_document
from .layout import normalized_heading
from .prose import (
    LIST_MARKER, MONOSPACE, REFERENCE_MARKER, STOP, WORD, Line, Run, append_line, line_spacing,
    normalize_prose, page_rows, row_runs, strip_marker,
)


def build_preview(source, start, end, *, poppler_bin=None):
    if not 1 <= start <= end:
        raise ValueError("Page ranges must be 1-based and in ascending order.")
    report, document, fonts = inspect_document(source, poppler_bin, include_layout=True)
    if end > report["page_count"]:
        raise ValueError(f"The PDF has {report['page_count']} pages.")
    layouts = report["layout"]["pages"]
    typical = report["layout"]["typical_body_font"]
    size = typical["size_pt"] if typical else 11
    words = set()
    for element in document.iterfind(".//text"):
        text = normalize_prose("".join(element.itertext())).casefold().replace("‐", "-")
        words.update(WORD.findall(text))

    initial_headings = layouts[start - 1]["heading_candidates"]
    chapter = min(initial_headings, key=lambda entry: entry["bookmark_depth"], default=None)
    chapter_depth = chapter["bookmark_depth"] if chapter else 0
    title = chapter["bookmark_title"] if chapter else report["metadata"].get("title", source.stem)
    blocks = []
    for page in document.findall("page")[start - 1:end]:
        number = int(page.attrib["number"])
        layout = layouts[number - 1]
        rows = page_rows(page, fonts, layout, size)
        lines = classify_rows(rows, number, layout, typical, size, chapter_depth, chapter if number == start else None)
        assemble_blocks(blocks, lines, layout, size, words)

    return {
        "schema_version": 1,
        "source": report["source"],
        "page_range": [start, end],
        "title": title,
        "coordinate_origin": "top_left",
        "pages_without_text": [page for page in report["pages_without_text"] if start <= page <= end],
        "blocks": blocks,
    }


def classify_rows(rows, number, layout, typical, size, chapter_depth, chapter):
    matched = {tuple(item["bbox_pt"]): item for item in layout["heading_candidates"]}
    captions = {
        tuple(item["bbox_pt"]) for item in layout["caption_candidates"]
        if not item["possible_inline_reference"]
    }
    for row in rows:
        spans = [fragment.span for fragment in row]
        boxes = [tuple(span.evidence()["bbox_pt"]) for span in spans]
        bbox = (
            min(box[0] for box in boxes), min(box[1] for box in boxes),
            max(box[2] for box in boxes), max(box[3] for box in boxes),
        )
        flow_top = min(
            (span.top for span in spans if span.font and abs(span.font[1] - size) <= 1),
            default=bbox[1],
        )
        # The numbered ornament on a chapter opener is captured in the bookmark
        # title. Its size and distance from the title distinguish it from prose.
        if chapter and len(spans) == 1 and is_chapter_ornament(spans[0], chapter, size):
            continue
        heading = next((matched[box] for box in boxes if box in matched), None)
        if heading and len(spans) == 1:
            level = 1 if heading == chapter else min(6, max(2, heading["bookmark_depth"] - chapter_depth + 1))
            runs = (Run(chapter["bookmark_title"]),) if level == 1 else row_runs(row, size)
            yield Line(number, bbox, flow_top, runs, "heading", level=level)
            continue

        runs = row_runs(row, size)
        text = "".join(run.text for run in runs)
        if not text:
            continue
        caption = boxes[0] in captions
        marker = LIST_MARKER.match(text)
        if caption:
            yield Line(number, bbox, flow_top, runs, "caption")
        elif is_technical_row(spans, size):
            yield Line(number, bbox, flow_top, row_runs(row, size, raw=True), "review")
        elif marker:
            yield Line(number, bbox, flow_top, strip_marker(runs, marker.end()), "list_item",
                       marker=marker[2] or marker[1])
        elif REFERENCE_MARKER.match(text):
            yield Line(number, bbox, flow_top, runs, "reference")
        elif len(spans) == 1 and fallback_heading(spans[0], text, typical, size):
            yield Line(number, bbox, flow_top, runs, "heading", level=3)
        else:
            yield Line(number, bbox, flow_top, runs, "paragraph")


def is_chapter_ornament(span, chapter, size):
    if not span.font or span.font[1] < size * 1.4 or abs(span.top - chapter["bbox_pt"][1]) > size * 3:
        return False
    label = normalized_heading(span.text)
    title = normalized_heading(chapter["bookmark_title"])
    for prefix in ("chapter ", ""):
        if label.startswith(prefix) and label[len(prefix):].isdecimal():
            number = label[len(prefix):]
            return title.startswith(f"chapter {number} ") or title.startswith(f"{number} ")
    return False


def is_technical_row(spans, size):
    lengths = sum(len(span.text) for span in spans)
    technical = sum(
        len(span.text) for span in spans
        if span.font and (span.font[1] <= size - 2 or MONOSPACE.search(span.font[0]))
    )
    separated = any(
        right.left - left.left - left.width > size * 2.6 for left, right in zip(spans, spans[1:])
    )
    return technical >= lengths * 0.65 or separated


def fallback_heading(span, text, typical, size):
    return (
        span.font and typical and span.font[0] != typical["family"]
        and size * 1.08 <= span.font[1] <= size * 2.5
        and 2 <= len(text.split()) <= 16 and not text.endswith((".", ":", ";", "?"))
    )


def assemble_blocks(blocks, lines, layout, size, words):
    lines = list(lines)
    spacing = line_spacing(lines, size)
    body_bounds = layout["body_horizontal_bounds_pt"]
    previous = None
    for line in lines:
        current = blocks[-1] if blocks else None
        can_continue = current and same_block(current, previous, line, spacing, size, body_bounds)
        if can_continue:
            if current["kind"] == "review":
                current["runs"].append(Run("\n"))
                current["runs"].extend(line.runs)
            elif append_line(current["runs"], line.runs, words):
                current["review_flags"] = ["ambiguous_line_end_hyphen"]
            add_region(current["source_regions"], line)
        else:
            left, top = line.bbox[:2]
            block = {
                "id": f"p{line.page}-{round(left * 100)}-{round(top * 100)}",
                "kind": line.kind,
                "runs": list(line.runs),
                "source_regions": [],
                "review_flags": ["technical_content_pending"] if line.kind == "review" else [],
            }
            if line.level is not None:
                block["level"] = line.level
            if line.marker:
                block["marker"] = line.marker
            add_region(block["source_regions"], line)
            blocks.append(block)
        previous = line


def same_block(block, previous, line, spacing, size, body_bounds):
    kind = block["kind"]
    if previous is None:
        earlier = block["source_regions"][-1]["page"]
        if earlier != line.page - 1 or kind not in ("paragraph", "list_item") or line.kind != "paragraph":
            return False
        ending = "".join(run.text for run in block["runs"] if "sup" not in run.styles)
        aligns = body_bounds is None or line.bbox[0] <= body_bounds[0] + size * 0.65
        return aligns and not STOP.search(ending) and not ending.endswith((":", ";"))

    gap = line.flow_top - previous.flow_top
    if kind == "review":
        return line.kind == "review" and gap <= size * 2.3
    if kind == "caption":
        return line.kind == "paragraph" and gap <= spacing * 0.96 and abs(line.bbox[0] - previous.bbox[0]) < size
    if kind == "reference":
        return line.kind == "paragraph" and gap <= spacing * 1.42
    if line.kind != "paragraph" or kind not in ("paragraph", "list_item") or gap > spacing * 1.42:
        return False
    if kind == "list_item":
        regions = block["source_regions"]
        if len(regions) > 1:
            return line.bbox[0] >= previous.bbox[0] - size * 0.35
        return line.bbox[0] >= regions[0]["bbox_pt"][0] + size * 0.35
    return line.bbox[0] - previous.bbox[0] < size * 0.72 or (
        previous.bbox[1] < previous.flow_top - size * 0.5 and not STOP.search(previous.text)
    )


def add_region(regions, line):
    if not regions or regions[-1]["page"] != line.page:
        regions.append({"page": line.page, "bbox_pt": list(line.bbox)})
        return
    box = regions[-1]["bbox_pt"]
    left, top, right, bottom = line.bbox
    box[:] = min(box[0], left), min(box[1], top), max(box[2], right), max(box[3], bottom)


def serialize_preview(preview):
    return {
        **preview,
        "blocks": [{**block, "runs": [asdict(run) for run in block["runs"]]} for block in preview["blocks"]],
    }


def render_preview(preview):
    def render_block(block, tag):
        pages = ",".join(str(region["page"]) for region in block["source_regions"])
        contents = []
        for run in block["runs"]:
            text = escape(run.text)
            for style in reversed(run.styles):
                text = f"<{style}>{text}</{style}>"
            contents.append(text)
        text = "".join(contents)
        attributes = f'id="{block["id"]}" data-pdf-pages="{pages}"'
        if tag == "li" and block["marker"].isdecimal():
            attributes += f' value="{int(block["marker"])}"'
        if tag == "details":
            return f"<details {attributes}><summary>Technical material · PDF {pages}</summary><pre>{text}</pre></details>"
        if block["kind"] == "caption":
            attributes += ' class="caption"'
        if block["review_flags"]:
            attributes += f' data-review="{",".join(block["review_flags"])}"'
        return f"<{tag} {attributes}>{text}</{tag}>"

    def group(block):
        if block["kind"] == "list_item":
            return "ol" if block["marker"].isdecimal() else "ul"
        return block["kind"]

    body = []
    for kind, blocks in groupby(preview["blocks"], key=group):
        if kind in ("ul", "ol"):
            body.extend([f"<{kind}>", *(render_block(block, "li") for block in blocks), f"</{kind}>"])
        else:
            for block in blocks:
                tag = f'h{block["level"]}' if kind == "heading" else "details" if kind == "review" else "p"
                body.append(render_block(block, tag))

    title = escape(preview["title"])
    content = "\n".join(body)
    return f'''<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
  :root {{ color-scheme: light dark }}
  body {{ font: 1.1rem/1.55 Georgia, serif; max-width: 64ch; margin: 2rem auto; padding: 0 1.25rem }}
  h1, h2, h3, h4, h5, h6 {{ line-height: 1.2 }}
  .caption {{ font-size: .9em; font-style: italic }}
  details {{ margin: 1rem 0; border-block: 1px solid GrayText; padding: .5rem 0 }}
  summary {{ cursor: pointer }}
  pre {{ overflow: auto; font-size: .8em }}
</style>
<main>
{content}
</main>
</html>
'''

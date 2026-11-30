import base64
from dataclasses import asdict, dataclass, replace
from html import escape
from itertools import groupby
from pathlib import Path
from xml.etree.ElementTree import Element

from .columns import ColumnFlow
from .equations import equation_report, render_mathml
from .inspection import inspect_document, render_pdf_page
from .layout import CAPTION_PREFIX, normalized_heading
from .links import FOOTNOTE_MARKER, resolve_links
from .ocr import SOURCE_IMAGE_STATES, recover_page
from .profiles import BookProfile, apply_headings, load_profile, review_report
from .prose import (
    CODE_CUE, LIST_MARKER, MONOSPACE, REFERENCE_MARKER, STOP, WORD, Line, Run, append_line, line_spacing,
    normalize_prose, page_rows, read_code_row, row_runs, strip_marker,
)
from .regions import attach_captions, build_region, contains_center, read_regions


@dataclass
class PreviewSource:
    source: Path
    poppler_bin: Path | None
    report: dict
    pages: list[Element]
    fonts: dict
    profile: BookProfile
    regions: dict
    metadata: dict
    words: set


def prepare_source(source, poppler_bin, region_file, profile_file):
    if region_file is not None and profile_file is not None:
        raise ValueError("Use a book profile or a standalone region file.")
    report, document, fonts = inspect_document(source, poppler_bin, include_layout=True)
    profile = load_profile(profile_file, report)
    regions = read_regions(region_file, report) if region_file is not None else profile.regions
    metadata = {**report["metadata"], **profile.metadata}
    words = set()
    for element in document.iterfind(".//text"):
        text = normalize_prose("".join(element.itertext())).casefold().replace("‐", "-")
        words.update(WORD.findall(text))
    return PreviewSource(source, poppler_bin, report, document.findall("page"), fonts, profile, regions, metadata, words)


def reconstruct_preview(source, start, end, section_title=None, *, include_ocr_images=False):
    layouts = source.report["layout"]["pages"]
    typical = source.report["layout"]["typical_body_font"]
    size = typical["size_pt"] if typical else 11
    initial_headings = layouts[start - 1]["heading_candidates"]
    if section_title:
        chapter = next((entry for entry in initial_headings if entry["bookmark_title"] == section_title), None)
    else:
        chapter = min(initial_headings, key=lambda entry: entry["bookmark_depth"], default=None)
    chapter_depth = chapter["bookmark_depth"] if chapter else 0
    title = section_title or (chapter["bookmark_title"] if chapter else source.metadata.get("title", source.source.stem))
    blocks = []
    for page in source.pages[start - 1:end]:
        number = int(page.attrib["number"])
        if (ocr := recover_page(source, number)) and ocr[0]["status"] in SOURCE_IMAGE_STATES:
            _, recovered = ocr
            if include_ocr_images:
                image = render_pdf_page(source.source, number, source.poppler_bin)
                label = f"Original PDF page {number}"
                blocks.append({
                    "id": f"ocr-source-{number}", "kind": "figure", "runs": [],
                    "source_regions": [{"page": number}], "review_flags": [],
                    "asset": {
                        "caption_label": label, "description": label,
                        "image_base64": base64.b64encode(image).decode("ascii"),
                    },
                })
            blocks.extend(recovered)
            continue
        layout = layouts[number - 1]
        page_regions = source.regions.get(number, ())
        bands = source.profile.reading_order.get(number)
        flow = ColumnFlow(bands) if bands else None
        exclude = (lambda span: any(contains_center(region.box, span) for region in page_regions)) if page_regions else None
        rows = page_rows(page, source.fonts, layout, size, exclude, flow.position if flow else None)
        assets = {}
        if flow:
            assets = {region: flow.position(region.box) for region in page_regions}
            if flow.conflicts:
                rows = page_rows(page, source.fonts, layout, size, exclude)
                assets.clear()
            source.report.setdefault("reading_order", []).append({
                "page": number, "status": "needs_review" if flow.conflicts else "applied",
                "conflicting_boxes_pt": sorted(set(flow.conflicts)),
            })
        groups = {
            group: list(classify_rows(group_rows, number, float(page.attrib["height"]), layout, typical, size,
                                      chapter_depth, chapter if number == start else None))
            for group, group_rows in rows.items()
        }
        if number == start and chapter is None and not section_title and len(groups) == 1:
            group, lines = next(iter(groups.items()))
            if opening := visual_chapter_opener(lines, page, size):
                groups[group] = opening
                title = opening[0].text
        for region in page_regions:
            kind, asset = build_region(region, source.source, page, source.fonts, source.poppler_bin)
            lines = groups.setdefault(assets.get(region, (0, 0)), [])
            lines.append(Line(number, region.box, region.box[1], (), kind, asset=asset))
        for _, lines in sorted(groups.items()):
            if page_regions:
                lines.sort(key=lambda line: line.flow_top)
            assemble_blocks(blocks, lines, layout, size, source.words, continue_page=not flow or bool(flow.conflicts))

    for block in blocks:
        if block["kind"] == "code":
            formatted = format_code_block(block.pop("code_lines"))
            block["runs"] = [Run(formatted)]
            if not CODE_CUE.search(formatted):
                block["kind"] = "review"
                block["review_flags"] = ["monospace_content_needs_review"]

    heading_issues = apply_headings(blocks, source.profile, start, end)
    chapter_heading = next((block for block in blocks if block["kind"] == "heading" and block["level"] == 1), None)
    if chapter_heading:
        title = "".join(run.text for run in chapter_heading["runs"])
    return title, blocks, heading_issues


def build_preview(source, start, end, *, poppler_bin=None, region_file=None, profile_file=None):
    if not 1 <= start <= end:
        raise ValueError("Page ranges must be 1-based and in ascending order.")
    prepared = prepare_source(source, poppler_bin, region_file, profile_file)
    report = prepared.report
    if end > report["page_count"]:
        raise ValueError(f"The PDF has {report['page_count']} pages.")
    title, blocks, heading_issues = reconstruct_preview(prepared, start, end, include_ocr_images=True)
    links = resolve_links(blocks)
    if prepared.regions:
        blocks = attach_captions(blocks)
    equations = equation_report(blocks)
    return {
        "schema_version": 1,
        "source": report["source"],
        "page_range": [start, end],
        "title": title,
        "metadata": prepared.metadata,
        "coordinate_origin": "top_left",
        "pages_without_text": [page for page in report["pages_without_text"] if start <= page <= end],
        **{key: report[key] for key in ("reading_order", "ocr") if key in report},
        **({"equations": equations} if equations else {}),
        "link_summary": links,
        "review_report": review_report(blocks, prepared.profile, start, end, heading_issues),
        "blocks": blocks,
    }


def classify_rows(rows, number, height, layout, typical, size, chapter_depth, chapter):
    matched = {tuple(item["bbox_pt"]): item for item in layout["heading_candidates"]}
    captions = {
        tuple(item["bbox_pt"]): item for item in layout["caption_candidates"]
        if not item["possible_inline_reference"]
    }
    caption_line = None
    for row in rows:
        previous_caption, caption_line = caption_line, None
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
        flow_left = next((span.left for span in spans if span.font and abs(span.font[1] - size) <= 1), bbox[0])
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
        caption = captions.get(boxes[0])
        marker = LIST_MARKER.match(text)
        footnote = FOOTNOTE_MARKER.match(text)
        code = read_code_row(row)
        if caption:
            prefix = CAPTION_PREFIX.fullmatch(spans[0].text)
            start = 1 if prefix and len(spans) > 1 else 0
            caption_line = Line(number, bbox, flow_top, runs, "caption", font=spans[start].font,
                                caption_body_left=spans[start].left,
                                figure_label_left=spans[0].left if caption.get("type") == "figure" else None)
            yield caption_line
        elif (not (code or footnote or REFERENCE_MARKER.match(text))
              and follows_caption(previous_caption, spans, layout.get("body_horizontal_bounds_pt"), marker=marker)):
            caption_line = Line(number, bbox, flow_top, runs, "paragraph", font=previous_caption.font,
                                marker=marker[1] if marker else None, flow_left=flow_left,
                                caption_body_left=previous_caption.caption_body_left,
                                figure_label_left=previous_caption.figure_label_left)
            yield caption_line
        elif code:
            yield Line(number, bbox, flow_top, (Run(code[0]),), "code", code_pitch=code[1])
        elif footnote and flow_top >= height * 0.55 and all(
            span.font and span.font[1] <= size - 2 for span in spans
        ):
            yield Line(number, bbox, flow_top, runs, "footnote", marker=footnote[1])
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
            yield Line(number, bbox, flow_top, runs, "paragraph", flow_left=flow_left, font=spans[0].font)


def follows_caption(previous, spans, body_bounds=None, *, marker=None):
    if previous is None or not previous.font or CAPTION_PREFIX.match(spans[0].text):
        return False
    family, size = previous.font
    offset = spans[0].top - previous.bbox[1]
    if (MONOSPACE.search(family) or not 0.65 * size <= offset <= 1.5 * size
            or any(right.left - left.left - left.width > size for left, right in zip(spans, spans[1:]))):
        return False
    label_left = previous.figure_label_left
    if label_left is None:
        return (not marker and not STOP.search(previous.text) and all(span.font == previous.font for span in spans)
                and abs(spans[0].left - previous.caption_body_left) <= size * 0.25)

    body_left = previous.caption_body_left
    left = spans[0].left
    hanging = body_left - label_left > size
    if marker:
        if not (marker[1] and hanging and abs(left - body_left) <= size * 0.25
                and (previous.marker or previous.text.endswith(":"))):
            return False
    else:
        anchors = (body_left, label_left)
        aligned = any(abs(left - anchor) <= size * 0.25 for anchor in anchors)
        bullet_wrap = previous.marker and body_left < left <= body_left + size
        near_margin = body_bounds and previous.bbox[2] >= body_bounds[1] - 2.5 * size
        if not (aligned or bullet_wrap) or (STOP.search(previous.text) and not near_margin):
            return False

    # A few words of inline code or emphasis can use a different face.
    matching_width = sum(span.width for span in spans if span.font == previous.font)
    return (matching_width >= 0.6 * sum(span.width for span in spans)
            and all(span.font and abs(span.font[1] - size) <= 1.25 for span in spans))


def visual_chapter_opener(lines, source_page, size):
    if len(lines) < 2 or not lines[0].text.isdecimal() or lines[1].kind != "heading":
        return None
    if lines[0].bbox[1] > float(source_page.attrib["height"]) * 0.2:
        return None
    if not any("".join("".join(span.itertext()).split()).casefold() == "chapter"
               for span in source_page.findall("text")):
        return None

    title_lines = [lines[1]]
    for line in lines[2:]:
        previous = title_lines[-1]
        if (line.kind != "heading" or abs(line.bbox[0] - previous.bbox[0]) > size * 0.3
                or line.flow_top - previous.flow_top > (previous.bbox[3] - previous.bbox[1]) * 1.4):
            break
        title_lines.append(line)

    title = f"Chapter {lines[0].text}. " + " ".join(line.text for line in title_lines)
    title_box = (
        title_lines[0].bbox[0], title_lines[0].bbox[1],
        max(line.bbox[2] for line in title_lines), title_lines[-1].bbox[3],
    )
    heading = replace(title_lines[0], bbox=title_box, level=1, runs=(Run(title),))
    return [heading, *lines[1 + len(title_lines):]]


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


def assemble_blocks(blocks, lines, layout, size, words, *, continue_page=True):
    lines = list(lines)
    spacing = line_spacing(lines, size)
    body_bounds = layout["body_horizontal_bounds_pt"]
    previous = None
    for line in lines:
        current = blocks[-1] if blocks else None
        can_continue = current and (previous is not None or continue_page) and same_block(
            current, previous, line, spacing, size, body_bounds,
        )
        if can_continue:
            if current["kind"] == "code":
                current["code_lines"].append(line)
            elif current["kind"] == "review" or (current["kind"] == "caption" and line.marker):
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
            if line.kind == "code":
                block["code_lines"] = [line]
            if line.asset is not None:
                block["asset"] = line.asset
                if "fallback_reason" in line.asset:
                    block["review_flags"].append(line.asset["fallback_reason"])
            add_region(block["source_regions"], line)
            blocks.append(block)
        previous = line


def same_block(block, previous, line, spacing, size, body_bounds):
    kind = block["kind"]
    if previous is None:
        if "ocr_text_needs_review" in block["review_flags"]:
            return False
        earlier = block["source_regions"][-1]["page"]
        if earlier != line.page - 1 or kind not in ("paragraph", "list_item") or line.kind != "paragraph":
            return False
        ending = "".join(run.text for run in block["runs"] if "sup" not in run.styles)
        aligns = body_bounds is None or line.bbox[0] <= body_bounds[0] + size * 0.65
        return aligns and not STOP.search(ending) and not ending.endswith((":", ";"))

    gap = line.flow_top - previous.flow_top
    if kind == "code":
        return line.kind == "code" and 0 < gap <= max(previous.bbox[3] - previous.bbox[1], size) * 2.25
    if kind == "footnote":
        return line.kind == "review" and gap <= spacing * 1.1 and abs(line.bbox[0] - previous.bbox[0]) <= size
    if kind == "review":
        return line.kind == "review" and gap <= size * 2.3
    if kind == "caption":
        left = previous.caption_body_left if previous.caption_body_left is not None else previous.bbox[0]
        if line.kind == "paragraph" and line.caption_body_left is not None and line.caption_body_left == left:
            return True
        return (line.kind == "paragraph" and line.font == previous.font and 0 < gap <= spacing * 1.18
                and abs(line.bbox[0] - left) < size and not STOP.search(previous.text))
    if kind == "reference":
        return line.kind == "paragraph" and gap <= spacing * 1.42
    if line.kind != "paragraph" or kind not in ("paragraph", "list_item") or gap > spacing * 1.42:
        return False
    if kind == "list_item":
        regions = block["source_regions"]
        if len(regions) > 1:
            return line.bbox[0] >= previous.bbox[0] - size * 0.35
        return line.bbox[0] >= regions[0]["bbox_pt"][0] + size * 0.35
    # In a drop-cap paragraph the first body line can begin to the right
    # of the bounding box that includes the large initial.
    previous_left = previous.flow_left if previous.flow_left is not None else previous.bbox[0]
    return line.bbox[0] - previous_left < size * 0.72


def add_region(regions, line):
    if not regions or regions[-1]["page"] != line.page:
        regions.append({"page": line.page, "bbox_pt": list(line.bbox)})
        return
    box = regions[-1]["bbox_pt"]
    left, top, right, bottom = line.bbox
    box[:] = min(box[0], left), min(box[1], top), max(box[2], right), max(box[3], bottom)


def format_code_block(lines):
    left = min(line.bbox[0] for line in lines)
    result = []
    previous = None
    for line in lines:
        if previous and line.flow_top - previous.flow_top > (previous.bbox[3] - previous.bbox[1]) * 1.85:
            result.append("")
        indent = round((line.bbox[0] - left) / line.code_pitch)
        result.append(" " * indent + line.text)
        previous = line
    return "\n".join(result)


def serialize_preview(preview):
    def serialize_block(block):
        result = {
            **block,
            "runs": [{key: value for key, value in asdict(run).items() if value is not None}
                     for run in block["runs"]],
        }
        if "caption" in block:
            result["caption"] = serialize_block(block["caption"])
        return result

    return {**preview, "blocks": [serialize_block(block) for block in preview["blocks"]]}


def render_blocks(blocks, *, image_sources=None, link_target=None):
    epub = image_sources is not None
    if link_target is None:
        link_target = lambda value: value

    def render_runs(runs, *, caption=False):
        contents = []
        for run in runs:
            text = escape(run.text)
            if caption:
                text = text.replace("\n", "<br />")
            for style in reversed(run.styles):
                text = f"<{style}>{text}</{style}>"
            if run.href:
                anchor = f' id="{run.anchor}" role="doc-noteref"' if run.anchor else ""
                if epub and run.anchor:
                    anchor += ' epub:type="noteref"'
                text = f'<a href="{escape(link_target(run.href), quote=True)}"{anchor}>{text}</a>'
            contents.append(text)
        return "".join(contents)

    def render_block(block, tag):
        if block["kind"] == "pagebreak":
            number = block["source_regions"][0]["page"]
            marker = f'<span id="{block["id"]}" epub:type="pagebreak" role="doc-pagebreak" aria-label="{number}"></span>'
            if "original" in block:
                return marker + f'<p class="source-page"><a href="{block["original"]}">View original PDF page {number}</a></p>'
            if "page_image" in block:
                return marker + f'<figure><img src="{block["page_image"]}" alt="Original PDF page {number}" /></figure>'
            return marker
        pages = ",".join(str(region["page"]) for region in block["source_regions"])
        text = render_runs(block["runs"], caption=block["kind"] == "caption")
        attributes = f'id="{block["id"]}" data-pdf-pages="{pages}"'
        if block["review_flags"]:
            attributes += f' data-review="{",".join(block["review_flags"])}"'
        if block["kind"] == "equation":
            asset = block["asset"]
            source = image_sources[block["id"]] if epub else f'data:image/png;base64,{asset["image_base64"]}'
            if "mathml" in asset:
                expression = render_mathml(asset["mathml"], asset["description"], source)
            else:
                expression = (f'<img src="{escape(source, quote=True)}"'
                              f' alt="{escape(asset["description"], quote=True)}" />')
            label = escape(asset["caption_label"])
            return f'<figure {attributes} class="equation">{expression}<figcaption>{label}</figcaption></figure>'
        if block["kind"] in ("figure", "table"):
            caption = block.get("caption")
            asset = block["asset"]
            caption_id = f'{block["id"]}-caption' if caption is None else caption["id"]
            caption_text = escape(asset["caption_label"]) if caption is None else render_runs(caption["runs"], caption=True)
            if block["kind"] == "figure":
                source = image_sources[block["id"]] if epub else f'data:image/png;base64,{asset["image_base64"]}'
                picture = f'<img src="{escape(source, quote=True)}" alt="{escape(asset["description"], quote=True)}" />'
                if asset.get("unlabelled"):
                    return f'<figure {attributes}>{picture}</figure>'
                label = f'<figcaption id="{caption_id}">{caption_text}</figcaption>'
                figure_box = block["source_regions"][0].get("bbox_pt")
                label_box = caption["source_regions"][0].get("bbox_pt") if caption else None
                content = label + picture if label_box and figure_box and label_box[3] <= figure_box[1] else picture + label
                return f'<figure {attributes}>{content}</figure>'
            head, *rows = asset["rows"]
            headers = "".join(f'<th scope="col">{escape(cell)}</th>' for cell in head)
            data = []
            for row in rows:
                cells = [f'<td>{escape(cell)}</td>' for cell in row]
                if asset["row_headers"]:
                    cells[0] = f'<th scope="row">{escape(row[0])}</th>'
                data.append("<tr>" + "".join(cells) + "</tr>")
            return (
                f'<div class="table-scroll" tabindex="0" role="region" aria-labelledby="{caption_id}">'
                f'<table {attributes}><caption id="{caption_id}">{caption_text}</caption>'
                f'<thead><tr>{headers}</tr></thead><tbody>{"".join(data)}</tbody></table></div>'
            )
        if tag == "li" and block["marker"].isdecimal():
            attributes += f' value="{int(block["marker"])}"'
        if tag == "details":
            if epub:
                return f'<aside {attributes} class="technical-review"><p>Technical material · PDF {pages}</p><pre>{text}</pre></aside>'
            return f"<details {attributes}><summary>Technical material · PDF {pages}</summary><pre>{text}</pre></details>"
        if block["kind"] == "code":
            return f"<pre {attributes}><code>{text}</code></pre>"
        if block["kind"] == "footnote":
            backlinks = " ".join(
                f'<a role="doc-backlink" href="{escape(link_target(f"#{anchor}"), quote=True)}" aria-label="Back to reference">↩</a>'
                for anchor in block.get("backlinks", ())
            )
            note_type = ' epub:type="footnote"' if epub else ""
            return f'<aside {attributes} role="doc-footnote"{note_type}><p>{text} {backlinks}</p></aside>'
        if block["kind"] == "caption":
            attributes += ' class="caption"'
        return f"<{tag} {attributes}>{text}</{tag}>"

    def group(block):
        if block["kind"] == "list_item":
            return "ol" if block["marker"].isdecimal() else "ul"
        return block["kind"]

    body = []
    for kind, blocks in groupby(blocks, key=group):
        if kind in ("ul", "ol"):
            body.extend([f"<{kind}>", *(render_block(block, "li") for block in blocks), f"</{kind}>"])
        else:
            for block in blocks:
                tag = f'h{block["level"]}' if kind == "heading" else "details" if kind == "review" else "p"
                body.append(render_block(block, tag))

    return "\n".join(body)


def render_preview(preview):
    title = escape(preview["title"])
    metadata = preview.get("metadata", {})
    language = escape(metadata.get("language", "en"), quote=True)
    author = escape(metadata.get("author", ""), quote=True)
    author_tag = f'<meta name="author" content="{author}">\n' if author else ""
    content = render_blocks(preview["blocks"])
    return f'''<!doctype html>
<html lang="{language}">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
{author_tag}<title>{title}</title>
<style>
  :root {{ color-scheme: light dark }}
  body {{ font: 1.1rem/1.55 Georgia, serif; max-width: 64ch; margin: 2rem auto; padding: 0 1.25rem }}
  h1, h2, h3, h4, h5, h6 {{ line-height: 1.2 }}
  .caption {{ font-size: .9em; font-style: italic }}
  figure {{ margin: 1.5rem 0 }}
  figure img {{ display: block; max-width: 100%; height: auto }}
  .equation {{ overflow-x: auto }}
  figcaption, caption {{ font-size: .9em; text-align: left; font-style: italic }}
  .table-scroll {{ overflow-x: auto; margin: 1.5rem 0 }}
  table {{ border-collapse: collapse; min-width: 100%; line-height: 1.35 }}
  th, td {{ border: 1px solid GrayText; padding: .4em .6em; text-align: left; vertical-align: top }}
  details {{ margin: 1rem 0; border-block: 1px solid GrayText; padding: .5rem 0 }}
  summary {{ cursor: pointer }}
  pre {{ overflow: auto; font-size: .8em }}
</style>
<main>
{content}
</main>
</html>
'''

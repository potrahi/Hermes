import base64
import json
import re
from collections import Counter
from dataclasses import asdict, dataclass, field, replace
from functools import cache
from html import escape
from itertools import groupby
from pathlib import Path
from xml.etree.ElementTree import Element

from .callouts import find_callouts
from .columns import ColumnFlow, detect_page_columns
from .equations import equation_report, render_mathml
from .figure_discovery import same_region
from .footnotes import identify_footnote_rows, separator_rules
from .front_matter import endorsement_lines, identify_front_matter, quiet_opening_page
from .inspection import inspect_document, render_pdf_page
from .layout import CAPTION_PREFIX, caption_key, normalized_heading, roman_number
from .links import resolve_links
from .ocr import EPUB_LANGUAGES, SOURCE_IMAGE_STATES, OcrSelection, ocr_language, recover_page
from .passages import mark_indented_passages
from .profiles import BookProfile, apply_headings, load_profile, review_report
from .prose import (
    LIST_MARKER, MONOSPACE, REFERENCE_MARKER, STOP, WORD, Line, Run, append_line, code_block_kind,
    english_words, line_spacing, normalize_prose, page_rows, read_code_row, row_runs, strip_marker,
)
from .regions import Region, attach_captions, build_region, contains_center, intersects, parse_regions, read_regions


REFLOW_CSS = """
.callout { display: flex; align-items: flex-start; gap: .65em; margin: 1em 0; break-inside: avoid }
.callout > figure { flex: 0 0 2.6em; margin: 0 }
.callout-text { flex: 1; min-width: 0 }
.callout-text > :first-child { margin-top: 0 }
.callout-text > :last-child { margin-bottom: 0 }
.index-entry { margin: .2em 0 }
.index-indent-1 { margin-inline-start: .8em }
.index-indent-2 { margin-inline-start: 1.6em }
.index-indent-3 { margin-inline-start: 2.4em }
.endorsement { margin: 1em 0 .25em; break-after: avoid }
.endorsement > p { margin: 0 }
.endorsement > p + p { margin-top: .6em }
.endorsement-credit { text-align: end; margin: .25em 0 1.5em }
.quotation, .indented-passage { margin: .85em 0 .85em 1.35em }
.quotation > p, .indented-passage > p { margin: 0 }
.quotation > p + p, .indented-passage > p + p { margin-top: .6em }
.quote-credit { text-align: end; margin: .25em 0 1em 1.35em }
pre.code-block { white-space: pre; overflow-x: auto; overflow-wrap: normal; font-family: monospace }
[role="doc-footnote"] { font-size: .9em; margin: .45em 0 }
:not([role="doc-footnote"]) + [role="doc-footnote"] {
  border-block-start: 1px solid GrayText; margin-block-start: 1.1em; padding-block-start: .45em;
}
"""
VERIFIED_PAGES = Path(__file__).resolve().parents[1] / "benchmarks" / "verified-pages.json"
PAGE_LABEL = r"(?:\d{1,4}|[ivxlcdm](?:\s*[ivxlcdm]){0,7})"
FOOTER_TITLE = re.compile(r"[^\W\d_][\w ’'&,:.-]{0,80}")
RUNNING_LABEL = (r"(?:[a-z ]*(?:contents|index|introduction|glossary|references)"
                 r"|(?:preface|foreword)(?: for the [a-z]+ edition)?|chapter\s+\d+[. :\w-]*)")
RUNNING_TITLES = {"contents", "tableofcontents", "index", "glossary", "references",
                  "preface", "foreword", "introduction", "bibliography"}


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
    callout_icons: dict = field(default_factory=dict)
    automatic_columns: dict = field(default_factory=dict)
    front_matter: dict = field(default_factory=dict)
    word_neighbors: set = field(default_factory=set)
    omitted_pages: set = field(default_factory=set)
    automatic_ocr: OcrSelection | None = None


def prepare_source(source, poppler_bin, region_file, profile_file, *, ocr="eng"):
    if region_file is not None and profile_file is not None:
        raise ValueError("Use a book profile or a standalone region file.")
    report, document, fonts = inspect_document(source, poppler_bin, include_layout=True)
    profile = load_profile(profile_file, report)
    regions = read_regions(region_file, report) if region_file is not None else profile.regions
    verified = json.loads(VERIFIED_PAGES.read_text(encoding="utf-8")).get(report["source"]["sha256"], {})
    for page, candidates in parse_regions(verified.get("regions", []), report).items():
        existing = regions.setdefault(page, [])
        for region in candidates:
            if any(intersects(region.box, chosen.box)
                   or caption_key(region.caption) == caption_key(chosen.caption) for chosen in existing):
                continue
            existing.append(region)
            report.setdefault("verified_crops", []).append({
                "page": page, "caption": region.caption, "bbox_pt": region.box, "description": region.description,
                "status": "applied", "unlabelled": region.unlabelled,
            })
    if verified.get("omit_pages"):
        report["omitted_pages"] = verified["omit_pages"]
    metadata = {**report["metadata"], **profile.metadata}
    words = set()
    neighbors = set()
    for element in document.iterfind(".//text"):
        text = normalize_prose("".join(element.itertext())).strip().casefold().replace("‐", "-").replace("‑", "-")
        tokens = WORD.findall(re.sub(r"[\w-]+-$", "", text))
        words.update(tokens)
        neighbors.update(zip(tokens, tokens[1:]))
    pages = document.findall("page")
    typical = report["layout"]["typical_body_font"]
    automatic_columns = detect_page_columns(pages, report["layout"]["pages"], report["bookmarks"], fonts,
                                                 typical["size_pt"] if typical else 11)
    front_matter = identify_front_matter(pages, report["layout"]["pages"], fonts,
                                        typical["size_pt"] if typical else 11, metadata.get("title", source.stem),
                                        report["bookmarks"])
    automatic = (OcrSelection(frozenset(report["pages_without_text"]), ocr_language(ocr))
                 if profile.ocr is None and ocr is not None else None)
    selected_ocr = profile.ocr or automatic
    ocr_pages = selected_ocr.pages if selected_ocr else ()
    if selected_ocr and ocr_pages and (language := EPUB_LANGUAGES.get(selected_ocr.language)):
        metadata.setdefault("language", language)
    front_matter = {page: kind for page, kind in front_matter.items()
                    if page not in regions and page not in profile.reading_order and page not in ocr_pages}
    if front_matter:
        report["front_matter"] = front_matter
    return PreviewSource(source, poppler_bin, report, pages, fonts, profile, regions, metadata, words,
                         automatic_columns=automatic_columns, front_matter=front_matter, word_neighbors=neighbors,
                         omitted_pages=set(verified.get("omit_pages", [])), automatic_ocr=automatic)


def reconstruct_preview(source, start, end, section_title=None, *, include_ocr_images=False, skip_pages=(), progress=None):
    layouts = source.report["layout"]["pages"]
    typical = source.report["layout"]["typical_body_font"]
    size = typical["size_pt"] if typical else 11
    dictionary = english_words() if source.metadata.get("language", "en").lower().split("-")[0] == "en" else ()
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
        if number in skip_pages or number in source.omitted_pages:
            continue
        if source.front_matter.get(number) == "back_cover":
            if include_ocr_images:
                image = render_pdf_page(source.source, number, source.poppler_bin)
                blocks.append({
                    "id": f"back-cover-{number}", "kind": "figure", "runs": [], "review_flags": [],
                    "source_regions": [{"page": number}],
                    "asset": {"caption_label": "Back cover", "description": "Original back cover",
                              "image_base64": base64.b64encode(image).decode("ascii"), "unlabelled": True},
                })
            continue
        settings = source.profile.ocr or source.automatic_ocr
        if progress and settings and number in settings.pages:
            progress(f"Checking PDF page {number} for OCR", 15 + number * 35 // len(source.pages))
        ocr = recover_page(source, number)
        if ocr and ocr[0]["status"] == "blank":
            continue
        if ocr and ocr[0]["status"] in SOURCE_IMAGE_STATES:
            _, recovered = ocr
            if include_ocr_images and not recovered:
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
        if source.front_matter.get(number) == "endorsements" and not source.regions.get(number):
            rows = page_rows(page, source.fonts, layout, size).get((0, 0), ())
            lines = endorsement_lines(rows, number, size)
            assemble_blocks(blocks, lines, layout, size, source.words, continue_page=False,
                            dictionary=dictionary, neighbors=source.word_neighbors)
            continue
        page_regions = list(source.regions.get(number, ()))
        reference_kind, detected = source.automatic_columns.get(number, (None, ()))
        configured = source.profile.reading_order.get(number)
        bands = configured or detected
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
                "source": "profile" if configured else "detected",
                "column_count": max(len(band.gutters) + 1 for band in bands),
            })
        groups = {}
        group_sizes = {}
        get_rules = cache(lambda: separator_rules(source.source, number, source.report["pages"][number - 1], size))
        for group, group_rows in rows.items():
            group_size = size
            reference_lane = reference_kind in ("index", "glossary") and flow and not flow.conflicts and group[0] % 2 == 1
            if reference_lane:
                fonts = Counter(fragment.span.font[1] for row in group_rows for fragment in row if fragment.span.font)
                if fonts:
                    group_size = min(size, fonts.most_common(1)[0][0])
            lines = list(classify_rows(group_rows, number, float(page.attrib["height"]), layout, typical, group_size,
                                       chapter_depth, chapter if number == start else None, get_rules=get_rules))
            if reference_lane and reference_kind == "index":
                left = min((line.bbox[0] for line in lines), default=0)
                lines = [replace(line, kind="index_entry",
                                 level=min(3, round((line.bbox[0] - left) / (group_size * 1.15))))
                         if line.kind in ("paragraph", "review") else line for line in lines]
            if not reference_lane:
                lines = mark_indented_passages(lines, layout["body_horizontal_bounds_pt"], group_size)
            groups[group] = lines
            group_sizes[group] = group_size
        if number == start and chapter is None and not section_title and len(groups) == 1:
            group, lines = next(iter(groups.items()))
            if opening := visual_chapter_opener(lines, page, size):
                groups[group] = opening
                title = opening[0].text
        callouts = {}
        if icons := source.callout_icons.get(number):
            obstacles = [region.box for region in page_regions if not region.unlabelled]
            icon_flow = ColumnFlow(bands) if flow and not flow.conflicts else None
            for group, lines in groups.items():
                local_icons = [box for box in icons if icon_flow is None or icon_flow.position(box) == group]
                for box, side, start_line, end_line in find_callouts(lines, local_icons, size, obstacles):
                    region = next((item for item in page_regions if item.unlabelled and same_region(box, item.box, True)), None)
                    if region is None:
                        label = f"Callout symbol ({len(callouts) + 1})"
                        region = Region(box, label, "Callout symbol", unlabelled=True)
                        page_regions.append(region)
                        assets[region] = group
                    key = f"callout-{number}-{len(callouts) + 1}"
                    callouts[region] = key, side, lines[start_line].flow_top, icons[box]
                    lines[start_line:end_line] = [
                        replace(line, callout=key, kind="paragraph" if line.kind == "reference" else line.kind)
                        for line in lines[start_line:end_line]
                    ]
        for region in page_regions:
            kind, asset = build_region(region, source.source, page, source.fonts, source.poppler_bin)
            lines = groups.setdefault(assets.get(region, (0, 0)), [])
            if region in callouts:
                key, side, start_top, description = callouts[region]
                asset.update(callout_side=side, description=description)
                lines.append(Line(number, region.box, start_top - .01, (), kind, asset=asset, callout=key))
            else:
                lines.append(Line(number, region.box, region.box[1], (), kind, asset=asset))
        for group, lines in sorted(groups.items()):
            if page_regions:
                lines.sort(key=lambda line: line.flow_top)
            assemble_blocks(blocks, lines, layout, group_sizes.get(group, size), source.words,
                            continue_page=not flow or bool(flow.conflicts), dictionary=dictionary,
                            neighbors=source.word_neighbors)

    for block in blocks:
        if block["kind"] == "code":
            formatted = format_code_block(block.pop("code_lines"))
            block["runs"] = [Run(formatted)]
            block["kind"] = code_block_kind(formatted)
            if block["kind"] == "review" and len(formatted.splitlines()) == 1:
                block["kind"] = "paragraph"
                block["runs"] = [Run(formatted, ("code",))]
            elif block["kind"] == "review":
                block["review_flags"] = ["monospace_content_needs_review"]
        if block["kind"] == "review" and quiet_opening_page(block["source_regions"][0]["page"], len(source.pages)):
            block["kind"] = "opening_text"
            block["review_flags"] = []

    heading_issues = apply_headings(blocks, source.profile, start, end)
    chapter_heading = next((block for block in blocks if block["kind"] == "heading" and block["level"] == 1), None)
    if chapter_heading:
        title = "".join(run.text for run in chapter_heading["runs"])
    return title, blocks, heading_issues


def build_preview(source, start, end, *, poppler_bin=None, region_file=None, profile_file=None, ocr="eng"):
    if not 1 <= start <= end:
        raise ValueError("Page ranges must be 1-based and in ascending order.")
    prepared = prepare_source(source, poppler_bin, region_file, profile_file, ocr=ocr)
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
        **{key: report[key] for key in ("reading_order", "ocr", "front_matter") if key in report},
        **({"equations": equations} if equations else {}),
        "link_summary": links,
        "review_report": review_report(blocks, prepared.profile, start, end, heading_issues),
        "blocks": blocks,
    }


def classify_rows(rows, number, height, layout, typical, size, chapter_depth, chapter, *, get_rules=lambda: ()):
    matched = {tuple(item["bbox_pt"]): item for item in layout["heading_candidates"]}
    captions = {
        tuple(item["bbox_pt"]): item for item in layout["caption_candidates"]
        if not item["possible_inline_reference"]
    }
    note_rows = dict(identify_footnote_rows(rows, height, size, get_rules))
    caption_line = None
    for index, row in enumerate(rows):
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
        runs = row_runs(row, size)
        text = "".join(run.text for run in runs)
        if not text:
            continue
        heading = next((matched[box] for box in boxes if box in matched), None)
        small_type = all(span.font and span.font[1] < size for span in spans)
        if (not heading or bbox[1] >= height * .85) and is_running_label(
            text, bbox, height, small_type=small_type, last_row=index == len(rows) - 1,
        ):
            continue
        if heading and len(spans) == 1:
            level = 1 if heading == chapter else min(6, max(2, heading["bookmark_depth"] - chapter_depth + 1))
            runs = (Run(chapter["bookmark_title"]),) if level == 1 else runs
            yield Line(number, bbox, flow_top, runs, "heading", level=level)
            continue

        caption = captions.get(boxes[0])
        marker = LIST_MARKER.match(text)
        code = read_code_row(row)
        if caption:
            prefix = CAPTION_PREFIX.fullmatch(spans[0].text)
            start = 1 if prefix and len(spans) > 1 else 0
            caption_line = Line(number, bbox, flow_top, runs, "caption", font=spans[start].font,
                                caption_body_left=spans[start].left,
                                figure_label_left=spans[0].left if caption.get("type") == "figure" else None)
            yield caption_line
        elif index in note_rows:
            kind, note_marker = note_rows[index]
            yield Line(number, bbox, flow_top, runs, kind, marker=note_marker)
        elif (not (code or REFERENCE_MARKER.match(text))
              and follows_caption(previous_caption, spans, layout.get("body_horizontal_bounds_pt"), marker=marker)):
            caption_line = Line(number, bbox, flow_top, runs, "paragraph", font=previous_caption.font,
                                marker=marker[1] if marker else None, flow_left=flow_left,
                                caption_body_left=previous_caption.caption_body_left,
                                figure_label_left=previous_caption.figure_label_left)
            yield caption_line
        elif code:
            yield Line(number, bbox, flow_top, (Run(code[0]),), "code", code_pitch=code[1])
        elif any("code" in run.styles for run in runs) and not separated_spans(spans, size):
            prose_font = next((span.font for span in spans if span.font and not MONOSPACE.search(span.font[0])), None)
            if marker:
                yield Line(number, bbox, flow_top, strip_marker(runs, marker.end()), "list_item",
                           marker=marker[2] or marker[1], font=prose_font)
            else:
                yield Line(number, bbox, flow_top, runs, "paragraph", flow_left=flow_left, font=prose_font)
        elif marker and marker[1]:
            yield Line(number, bbox, flow_top, strip_marker(runs, marker.end()), "list_item",
                       marker=marker[1], font=spans[0].font)
        elif is_technical_row(spans, size):
            prose_font = (spans[0].font if all(span.font and not MONOSPACE.search(span.font[0]) for span in spans)
                          and not separated_spans(spans, size) else None)
            yield Line(number, bbox, flow_top, row_runs(row, size, raw=True), "review", font=prose_font)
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


def is_running_label(text, box, height, *, small_type=False, last_row=True):
    margin = .095 if small_type else .075
    if box[3] > height * margin and box[1] < height * (1 - margin):
        return False
    text = re.sub(r"\s+", " ", text).strip()
    at_top = box[3] <= height * margin
    if at_top or (last_row and box[1] >= height * (1 - margin)):
        for separator in re.finditer(r"[|–—-]", text):
            sides = text[:separator.start()].strip(), text[separator.end():].strip()
            for number, title in (sides, sides[::-1]):
                if roman_number(number) is not None and FOOTER_TITLE.fullmatch(title):
                    return True
    if re.fullmatch(r"\d{1,4}", text) or roman_number(text) is not None:
        # A standalone capital can be an index letter rather than a folio.
        return not (len(text) == 1 and text.isupper())
    if small_type and "".join(text.casefold().split()) in RUNNING_TITLES:
        return True
    if at_top and small_type and re.fullmatch(r"(?:preface|foreword) for the .+ edition", text.casefold()):
        return True
    if at_top and small_type and re.fullmatch(r"chapter\d+", "".join(text.casefold().split())):
        return True
    # Publishers print a page number on either side of the running title.
    text = re.sub(r"\s*\|\s*", " ", text)
    pattern = rf"(?:{RUNNING_LABEL} {PAGE_LABEL}|{PAGE_LABEL} {RUNNING_LABEL})"
    return re.fullmatch(pattern, text, re.I) is not None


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
    return technical >= lengths * 0.65 or separated_spans(spans, size)


def separated_spans(spans, size):
    return any(right.left - left.left - left.width > size * 2.6 for left, right in zip(spans, spans[1:]))


def fallback_heading(span, text, typical, size):
    return (
        span.font and typical and span.font[0] != typical["family"]
        and size * 1.08 <= span.font[1] <= size * 2.5
        and 2 <= len(text.split()) <= 16 and not text.endswith((".", ":", ";", "?"))
    )


def assemble_blocks(blocks, lines, layout, size, words, *, continue_page=True, dictionary=(), neighbors=()):
    lines = list(lines)
    spacing = line_spacing(lines, size)
    body_bounds = layout["body_horizontal_bounds_pt"]
    previous = None
    for line in lines:
        current = blocks[-1] if blocks else None
        can_continue = (current and current.get("callout") == line.callout
                        and current.get("inset_group") == line.inset_group and (previous is not None or continue_page)) and same_block(
            current, previous, line, spacing, size, body_bounds,
        )
        if can_continue:
            if current["kind"] == "code":
                current["code_lines"].append(line)
            elif (current["kind"] == "review" or (current["kind"] == "caption" and line.marker)
                  or passage_paragraph_break(current["kind"], previous, line, size)):
                current["runs"].append(Run("\n"))
                current["runs"].extend(line.runs)
            elif append_line(current["runs"], line.runs, words, dictionary, neighbors):
                if "ambiguous_line_end_hyphen" not in current["review_flags"]:
                    current["review_flags"].append("ambiguous_line_end_hyphen")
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
            if line.callout:
                block["callout"] = line.callout
            if line.inset_group:
                block["inset_group"] = line.inset_group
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
        if kind == "list_item" and line.bbox[0] < block["source_regions"][-1]["bbox_pt"][0] - size * .3:
            return False
        ending = "".join(run.text for run in block["runs"] if "sup" not in run.styles)
        aligns = body_bounds is None or line.bbox[0] <= body_bounds[0] + size * 0.65
        return aligns and not STOP.search(ending) and not ending.endswith((":", ";"))

    gap = line.flow_top - previous.flow_top
    if kind == "code":
        return line.kind == "code" and 0 < gap <= max(previous.bbox[3] - previous.bbox[1], size) * 2.25
    if kind == "footnote":
        return line.kind == "footnote_continuation"
    if kind == "review":
        return line.kind == "review" and gap <= size * 2.3
    if kind in ("endorsement", "endorsement_credit"):
        return line.kind == kind and 0 < gap <= size * 1.7
    if kind in ("quotation", "quote_credit", "inset"):
        return line.kind == kind and 0 < gap <= size * 1.85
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


def passage_paragraph_break(kind, previous, line, size):
    if kind not in ("endorsement", "quotation", "inset") or not STOP.search(previous.text):
        return False
    gap = line.flow_top - previous.flow_top
    if kind == "endorsement":
        return gap > size * 1.32
    type_size = previous.font[1] if previous.font else size
    if kind == "inset" and line.bbox[0] - previous.bbox[0] >= type_size * .75:
        return True
    return gap > max(type_size * 1.6, previous.bbox[3] - previous.bbox[1] + type_size * .35)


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


def render_blocks(blocks, *, image_sources=None, link_target=None, contents=""):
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
        if block["kind"] == "contents":
            return contents
        if block["kind"] == "pagebreak":
            number = block["source_regions"][0]["page"]
            marker = f'<span id="{block["id"]}" epub:type="pagebreak" role="doc-pagebreak" aria-label="{number}"></span>'
            if "page_image" in block:
                label = block.get("page_image_description", f"Original PDF page {number}")
                return marker + f'<figure><img src="{block["page_image"]}" alt="{escape(label, quote=True)}" /></figure>'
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
                    css_class = ' class="callout-symbol"' if "callout_side" in asset else ""
                    return f'<figure {attributes}{css_class}>{picture}</figure>'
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
            css_class = ' class="code-block"' if "monospace_content_needs_review" in block["review_flags"] else ""
            if epub:
                return (f'<aside {attributes} class="technical-review"><p>Layout needs review · PDF {pages}</p>'
                        f'<pre{css_class}>{text}</pre></aside>')
            return f"<details {attributes}><summary>Technical material · PDF {pages}</summary><pre{css_class}>{text}</pre></details>"
        if block["kind"] == "code":
            return f'<pre {attributes} class="code-block"><code>{text}</code></pre>'
        if block["kind"] == "program_output":
            return f'<pre {attributes} class="code-block">{text}</pre>'
        if block["kind"] == "opening_text":
            return f'<pre {attributes}>{text}</pre>'
        if block["kind"] == "footnote":
            backlinks = " ".join(
                f'<a role="doc-backlink" href="{escape(link_target(f"#{anchor}"), quote=True)}" aria-label="Back to reference">↩</a>'
                for anchor in block.get("backlinks", ())
            )
            note_type = ' epub:type="footnote"' if epub else ""
            return f'<aside {attributes} role="doc-footnote"{note_type}><p>{text} {backlinks}</p></aside>'
        if block["kind"] == "caption":
            attributes += ' class="caption"'
        if block["kind"] == "index_entry":
            attributes += f' class="index-entry index-indent-{block["level"]}"'
        if block["kind"] in ("endorsement", "quotation", "inset"):
            paragraphs = "".join(f"<p>{paragraph}</p>" for paragraph in text.split("\n"))
            kind = block["kind"]
            wrapper, css_class = ("div", "indented-passage") if kind == "inset" else ("blockquote", kind)
            return f'<{wrapper} {attributes} class="{css_class}">{paragraphs}</{wrapper}>'
        if block["kind"] == "endorsement_credit":
            attributes += ' class="endorsement-credit"'
        if block["kind"] == "quote_credit":
            attributes += ' class="quote-credit"'
        return f"<{tag} {attributes}>{text}</{tag}>"

    def group(block):
        if block["kind"] == "list_item":
            return "ol" if block["marker"].isdecimal() else "ul"
        return block["kind"]

    def render_group(items):
        for kind, group_blocks in groupby(items, key=group):
            if kind in ("ul", "ol"):
                yield from (f"<{kind}>", *(render_block(block, "li") for block in group_blocks), f"</{kind}>")
            else:
                for block in group_blocks:
                    tag = f'h{block["level"]}' if kind == "heading" else "details" if kind == "review" else "p"
                    yield render_block(block, tag)

    def render_flow(items):
        for inset, subset in groupby(items, key=lambda block: block.get("inset_group")):
            if inset:
                yield '<div class="indented-passage">'
            yield from render_group(subset)
            if inset:
                yield "</div>"

    body = []
    for key, items in groupby(blocks, key=lambda block: block.get("callout")):
        if key is None:
            body.extend(render_flow(items))
            continue
        icon, *content = items
        side = icon.get("asset", {}).get("callout_side")
        if not side:
            body.extend(render_flow([icon, *content]))
            continue
        picture = render_block(icon, "figure")
        text = '<div class="callout-text">' + "\n".join(render_flow(content)) + "</div>"
        body.append(f'<aside class="callout" id="{key}">' + (picture + text if side == "left" else text + picture) + "</aside>")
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
  {REFLOW_CSS}
</style>
<main>
{content}
</main>
</html>
'''

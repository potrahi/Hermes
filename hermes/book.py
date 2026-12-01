import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from .crop_detection import add_automatic_crops
from .contents import printed_contents
from .equations import equation_report
from .figure_discovery import area
from .inspection import render_pdf_page
from .links import resolve_links
from .ocr import SOURCE_IMAGE_STATES, recover_page
from .preview import prepare_source, reconstruct_preview
from .profiles import review_report
from .regions import attach_captions


@dataclass(frozen=True)
class Section:
    title: str
    first_page: int
    last_page: int
    depth: int


def book_sections(bookmarks, page_count, *, include_first_page=False):
    first_page = 1 if include_first_page else 2
    starts = {}
    for bookmark in bookmarks:
        page, depth, title = bookmark["page"], bookmark["depth"], bookmark["title"]
        if not page or not first_page <= page <= page_count:
            continue
        if depth == 0 or re.match(r"^chapter\s+\d+\b", title, re.I):
            starts.setdefault(page, (title, depth))
    if page_count >= first_page:
        starts.setdefault(first_page, ("Front matter", 0))
    positions = sorted(starts)
    return [
        Section(starts[page][0], page, stop - 1, starts[page][1])
        for page, stop in zip(positions, [*positions[1:], page_count + 1])
    ]


def page_anchor(number):
    return f"pdf-page-{number}"


def render_page(prepared, page, *, monochrome=False):
    return render_pdf_page(
        prepared.source, page, prepared.poppler_bin, scale=180 if monochrome else 1500, monochrome=monochrome,
    )


def is_blank_page(prepared, page):
    image = render_page(prepared, page, monochrome=True)
    header, dimensions, maximum, pixels = image.split(b"\n", 3)
    width, height = map(int, dimensions.split())
    if header != b"P5" or maximum != b"255" or len(pixels) != width * height:
        raise ValueError(f"Poppler did not return a grayscale raster for PDF page {page}.")
    return blank_raster(pixels, width, height)


def blank_raster(pixels, width, height):
    # Sparse ink in the outer margin is often crop or registration marks.
    ink = sum(value < 245 for value in pixels)
    if ink == 0:
        return True
    if ink > len(pixels) * 0.005:
        return False
    margin_x, margin_y = width // 10, height // 10
    return all(
        min(pixels[row * width + margin_x:(row + 1) * width - margin_x]) >= 245
        for row in range(margin_y, height - margin_y)
    )


def snapshot_pages(prepared, pages, progress):
    def snapshot(number):
        png = render_page(prepared, number)
        if not png.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError(f"Poppler did not render a PNG for PDF page {number}.")
        return png

    with ThreadPoolExecutor(max_workers=4) as executor:
        images = {}
        for index, (page, png) in enumerate(zip(pages, executor.map(snapshot, pages), strict=True), 1):
            images[page] = png
            if index % 5 == 0 or index == len(pages):
                progress(f"Rendering original pages ({index}/{len(pages)})", 60 + index * 32 // len(pages))
        return images


def page_inventory(prepared, blocks, sections, contents_pages=()):
    report = prepared.report
    inventory = {1: {"page": 1, "status": "cover", "section": "Cover"}}
    for section in sections:
        for page in range(section.first_page, section.last_page + 1):
            if page != 1:
                inventory[page] = {"page": page, "status": "reflowed", "section": section.title}

    fallback = {}
    placed_art = defaultdict(list)
    for block in blocks:
        caption = "".join(run.text for run in block["runs"]).lower()
        if block["kind"] == "review" or (
            block["kind"] == "caption" and caption.startswith(("figure ", "table "))
        ):
            for region in block["source_regions"]:
                fallback[region["page"]] = "unreviewed_technical_content"
        if block["kind"] in ("figure", "table", "equation"):
            for region in block["source_regions"]:
                if region.get("bbox_pt"):
                    placed_art[region["page"]].append(region["bbox_pt"])
                if "caption_not_matched" in block.get("review_flags", ()):
                    fallback.setdefault(region["page"], "figure_crop_needs_review")
    for entry in report.get("reading_order", []):
        if entry["status"] == "needs_review":
            fallback[entry["page"]] = "column_boundaries_need_review"
    automatic = report.get("automatic_crops", {})
    for page in contents_pages:
        fallback[page] = "printed_contents"
    for entry in automatic.get("items", []):
        if entry["status"] != "applied":
            reason = "table_crop_needs_review" if entry.get("kind") == "table" else "figure_crop_needs_review"
            fallback.setdefault(entry["page"], reason)
    for entry in automatic.get("discovery", {}).get("pages", []):
        page = entry["page"]
        if "figure_caption" in entry["signals"] or page in fallback:
            continue
        for candidate in entry["candidates"]:
            sources = candidate["sources"]
            credible = ("pdf_image" in sources or candidate.get("model_confidence", 0) >= .75
                        or (automatic.get("error") and "pdf_drawing" in sources))
            if credible and not artwork_is_placed(candidate.get("bbox_pt"), placed_art[page]):
                fallback[page] = "unmatched_illustration"
                break

    for page, reason in fallback.items():
        if page != 1:
            inventory[page].update(status="reflowed_with_source_image", fallback_reason=reason)
    missing = set(report["pages_without_text"])
    represented = {region["page"] for block in blocks for region in block["source_regions"]}
    missing.update(set(inventory) - represented)
    missing.difference_update(contents_pages)
    for page, kind in report.get("front_matter", {}).items():
        if kind == "back_cover":
            inventory[page].update(status="source_image_only", fallback_reason="back_cover")
            missing.discard(page)
    missing.discard(1)
    for block in blocks:
        if block["kind"] == "equation":
            page = block["source_regions"][0]["page"]
            if page in missing:
                inventory[page].update(status="reflowed_with_source_image", fallback_reason="equation_on_image_page")
                missing.discard(page)
    for result in report.get("ocr", []):
        page, status = result["page"], result["status"]
        if status not in SOURCE_IMAGE_STATES:
            continue
        inventory[page]["ocr_status"] = status
        if page != 1:
            inventory[page].update(
                status="reflowed_with_source_image" if status == "recovered" else "source_image_only",
                fallback_reason="ocr_" + status,
            )
        missing.discard(page)
    for page in sorted(missing):
        status = "blank" if is_blank_page(prepared, page) else "source_image_only"
        inventory[page].update(status=status)
        inventory[page].pop("fallback_reason", None)
    return inventory


def artwork_is_placed(box, regions):
    if not box:
        return False
    left, top, right, bottom = box
    return any(max(0, min(right, x2) - max(left, x1)) * max(0, min(bottom, y2) - max(top, y1))
               >= area(box) * .90 for x1, y1, x2, y2 in regions)


def insert_page_markers(blocks, section, inventory):
    def marker(number):
        block = {"kind": "pagebreak", "id": page_anchor(number), "source_regions": [{"page": number}]}
        status = inventory[number]["status"]
        if status == "cover" and "ocr_status" in inventory[number]:
            block["original"] = "cover.xhtml"
        if status == "reflowed_with_source_image":
            if inventory[number].get("fallback_reason") != "printed_contents":
                block["original"] = f"source-{number:04}.xhtml"
        if status == "source_image_only":
            block["page_image"] = f"images/source-{number:04}.png"
            if inventory[number].get("fallback_reason") == "back_cover":
                block["page_image_description"] = "Original back cover"
        return block

    result = []
    page = section.first_page
    for block in blocks:
        start = block["source_regions"][0]["page"]
        while page <= start:
            result.append(marker(page))
            page += 1
        result.append(block)
    result.extend(marker(number) for number in range(page, section.last_page + 1))
    return result


def build_book(source, *, poppler_bin=None, region_file=None, profile_file=None, progress=None, crop_detector=None):
    if progress is None:
        progress = lambda stage, percent: None
    progress("Analyzing PDF", 5)
    prepared = prepare_source(source, poppler_bin, region_file, profile_file)
    if crop_detector is not None:
        add_automatic_crops(prepared, crop_detector, progress)
    report = prepared.report
    total = report["page_count"]
    include_first_page = any(region.kind == "equation" for region in prepared.regions.get(1, ()))
    if prepared.profile.ocr and 1 in prepared.profile.ocr.pages:
        include_first_page |= 1 in report["pages_without_text"] and 1 not in prepared.regions
        if not include_first_page:
            recover_page(prepared, 1)
    contents_pages, inferred_chapters = printed_contents(prepared)
    sections = book_sections(report["bookmarks"] or inferred_chapters, total, include_first_page=include_first_page)
    skip_pages = set(contents_pages)
    manuscripts = []
    heading_issues = []
    for section in sections:
        progress(f"Reconstructing {section.title}", 15 + section.first_page * 35 // total)
        title, blocks, issues = reconstruct_preview(prepared, section.first_page, section.last_page, section.title,
                                                    skip_pages=skip_pages)
        if contents_pages and section.first_page <= contents_pages[0] <= section.last_page:
            entry = {"kind": "contents", "id": "book-contents", "runs": [], "review_flags": [],
                     "source_regions": [{"page": contents_pages[0]}]}
            position = next((i for i, block in enumerate(blocks)
                             if block["source_regions"][0]["page"] > contents_pages[0]), len(blocks))
            blocks.insert(position, entry)
        manuscripts.append((section, title, blocks))
        heading_issues.extend(issues)

    blocks = [block for _, _, section_blocks in manuscripts for block in section_blocks]
    equations = equation_report(blocks)
    links = resolve_links(blocks, {number: page_anchor(number) for number in range(1, total + 1)})
    manuscripts = [(section, title, attach_captions(blocks)) for section, title, blocks in manuscripts]
    blocks = [block for _, _, section_blocks in manuscripts for block in section_blocks]
    progress("Checking source page coverage", 55)
    inventory = page_inventory(prepared, blocks, sections, contents_pages)
    pages = [
        page for page, row in inventory.items()
        if row["status"] in ("cover", "source_image_only", "reflowed_with_source_image")
    ]
    snapshots = snapshot_pages(prepared, pages, progress)
    title = prepared.metadata.get("title", source.stem)
    return {
        "title": title,
        "metadata": prepared.metadata,
        "source": report["source"],
        "analysis": report,
        "sections": [
            {
                "title": title, "depth": section.depth, "pages": [section.first_page, section.last_page],
                "blocks": insert_page_markers(blocks, section, inventory),
            }
            for section, title, blocks in manuscripts
        ],
        "inventory": inventory,
        "snapshots": snapshots,
        "review": {
            "schema_version": 1, "source": report["source"], "page_count": total,
            "pages_without_text": report["pages_without_text"], "pages": list(inventory.values()),
            **{key: report[key] for key in ("reading_order", "ocr", "automatic_crops", "front_matter") if key in report},
            **({"equations": equations} if equations else {}),
            "link_summary": links,
            "review_report": review_report(blocks, prepared.profile, 1, total, heading_issues),
            "callout_count": sum("callout_side" in block.get("asset", {}) for block in blocks),
            "printed_contents_pages": contents_pages,
        },
    }

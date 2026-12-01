import json
import re
from xml.etree import ElementTree
from zipfile import ZipFile

from .crop_detection import caption_box, caption_description, choose_crop, numbered_captions
from .front_matter import quiet_opening_page
from .inspection import poppler_directory, run_poppler
from .layout import caption_key, normalized_heading
from .profiles import BLOCK_ID
from .regions import intersects, parse_regions


def matching_profile(fingerprint, directory):
    if directory is None:
        return None
    for path in sorted(directory.glob("*.json")):
        if json.loads(path.read_text(encoding="utf-8")).get("sha256") == fingerprint:
            return path
    return None


def editable_profile(fingerprint, directory, path=None):
    path = path or matching_profile(fingerprint, directory)
    if path is None:
        return {"schema_version": 1, "sha256": fingerprint, "regions": []}
    profile = json.loads(path.read_text(encoding="utf-8"))
    if profile.get("sha256") != fingerprint:
        raise ValueError("This profile belongs to a different PDF.")
    if "regions_file" in profile:
        region_file = path.parent / profile.pop("regions_file")
        regions = json.loads(region_file.read_text(encoding="utf-8"))
        if regions.get("sha256") != fingerprint:
            raise ValueError("The reviewed regions belong to a different PDF.")
        profile["regions"] = regions["regions"]
    profile.setdefault("regions", [])
    return profile


def region_key(page, caption):
    return page, caption_key(caption)


def layout_items(report, profile):
    accepted = {(item["block_id"], item["flag"]) for item in profile.get("reviews", [])
                if item["action"] == "accept"}
    return [
        item for item in report.get("review_report", {}).get("unresolved", [])
        if item["flag"] not in ("caption_not_matched", "ambiguous_line_end_hyphen")
        and not (item["flag"] != "ocr_text_needs_review" and item.get("source_regions") and all(
            quiet_opening_page(region["page"], report.get("page_count", 0)) for region in item["source_regions"]
        ))
        and (item["block_id"], item["flag"]) not in accepted
    ]


def accept_layout_item(report, profile, selection):
    if not isinstance(selection, dict):
        raise ValueError("Choose a layout issue to mark as reviewed.")
    block_id, flag = selection.get("block_id"), selection.get("flag")
    if not isinstance(block_id, str) or not BLOCK_ID.fullmatch(block_id) or not isinstance(flag, str):
        raise ValueError("Choose a layout issue to mark as reviewed.")
    if not any((item["block_id"], item["flag"]) == (block_id, flag) for item in layout_items(report, {})):
        raise ValueError("This layout issue is unavailable for review.")
    decisions = {(item["block_id"], item["flag"]): item for item in profile.get("reviews", [])}
    decision = decisions.get((block_id, flag), {})
    if decision.get("action") != "accept":
        decisions[block_id, flag] = {
            "block_id": block_id, "flag": flag, "action": "accept",
            "reason": "Verified against the source PDF in the browser.",
        }
    return {**profile, "reviews": list(decisions.values())}


def converted_block(epub_path, block_id):
    anchor = f'id="{block_id}"'.encode()
    with ZipFile(epub_path) as epub:
        names = epub.namelist()
        for path in names:
            if not re.fullmatch(r"EPUB/section-\d+\.xhtml", path):
                continue
            content = epub.read(path)
            if anchor not in content:
                continue
            block = next((node for node in ElementTree.fromstring(content).iter()
                          if node.get("id") == block_id), None)
            if block is None:
                continue
            preformatted = (block.get("class") == "code-block"
                            or "monospace_content_needs_review" in block.get("data-review", "").split(","))
            if block.get("class") == "technical-review":
                block = block.find("{*}pre")
            return {
                "text": "".join(block.itertext()).strip("\n") if block is not None else "",
                "has_image": f"EPUB/images/{block_id}.png" in names,
                "preformatted": preformatted,
            }
    return {"text": "", "has_image": False, "preformatted": False}


def review_items(analysis, profile, epub_path):
    with ZipFile(epub_path) as epub:
        names = set(epub.namelist())
        uncertain = set()
        for name in names:
            if not re.fullmatch(r"EPUB/section-\d+\.xhtml", name):
                continue
            data = epub.read(name)
            if b"caption_not_matched" not in data:
                continue
            for figure in ElementTree.fromstring(data).iterfind(".//{*}figure"):
                if "caption_not_matched" in figure.get("data-review", "").split(","):
                    uncertain.add(figure.get("id"))

    registered = {region_key(region["page"], region["caption"]): region for region in profile["regions"]}
    automatic = {region_key(item["page"], item["caption"]): item
                 for item in (*analysis.get("automatic_crops", {}).get("items", []),
                              *analysis.get("verified_crops", []))}
    candidates = {}
    for layout in analysis.get("layout", {}).get("pages", []):
        page = layout["page"]
        for candidate in layout["caption_candidates"]:
            if candidate["type"] in ("figure", "table") and not candidate["possible_inline_reference"]:
                caption = f'{candidate["type"].title()} {candidate["label"]}'
                description = caption_description(caption, candidate) if candidate.get("text") else caption
                candidates.setdefault(region_key(page, caption), (caption, description))
    for key, region in registered.items():
        if region["kind"] == "figure":
            candidates.setdefault(key, (region["caption"], region["description"]))
    for key, outcome in automatic.items():
        candidates.setdefault(key, (outcome["caption"], outcome.get("description", outcome["caption"])))

    items = []
    for key, (caption, fallback) in sorted(candidates.items()):
        page = key[0]
        region = registered.get(key)
        if region and region["kind"] != "figure":
            continue
        outcome = automatic.get(key, {})
        crop = region or outcome
        box = crop.get("bbox_pt")
        asset = f"p{page}-{round(box[0] * 100)}-{round(box[1] * 100)}" if box else None
        packaged = asset and f"EPUB/images/{asset}.png" in names
        if packaged and asset not in uncertain and (region or outcome.get("status") == "applied"):
            continue
        items.append({
            "page": page, "kind": "table" if caption.startswith("Table ") else "figure", "caption": caption,
            "bbox_pt": box if packaged else None, "description": crop.get("description") or fallback,
            "asset": asset if packaged else None, "unlabelled": bool(crop.get("unlabelled")),
            "reason": "caption_not_matched" if asset in uncertain else outcome.get("reason", "missing_crop"),
        })
    return items


def revised_profile(analysis, baseline, latest, candidates, payload):
    if not isinstance(payload, dict):
        raise ValueError("Send a list of crop corrections.")
    changes = payload.get("changes", [payload])
    if not isinstance(changes, list) or not changes:
        raise ValueError("Select at least one crop to rebuild.")

    available = {region_key(item["page"], item["caption"]): item for item in candidates}
    old_regions = {region_key(item["page"], item["caption"]): item for item in baseline["regions"]}
    regions = {region_key(item["page"], item["caption"]): item for item in latest["regions"]}
    edited = set()
    for change in changes:
        if not isinstance(change, dict):
            raise ValueError("Send crop coordinates for each selected item.")
        page, caption = change.get("page"), change.get("caption")
        if type(page) is not int or not isinstance(caption, str):
            raise ValueError("Choose a crop to update.")
        key = region_key(page, caption)
        if key in edited:
            raise ValueError("Each crop can be corrected only once per rebuild.")
        selected = available.get(key)
        if selected is None:
            raise ValueError("This crop is unavailable for editing.")
        description = change.get("description")
        if not isinstance(description, str) or not description.strip() or len(description) > 1000:
            raise ValueError("Enter a short description of what the image shows.")
        if regions.get(key) != old_regions.get(key):
            raise ValueError("This crop changed in a newer conversion. Open that conversion to edit it.")
        region = {
            **regions.get(key, {}),
            "page": page, "kind": "figure" if selected.get("kind") == "table" else selected.get("kind", "figure"),
            "caption": selected["caption"],
            "bbox_pt": change.get("bbox_pt"), "description": description.strip(),
        }
        if selected.get("unlabelled"):
            region["unlabelled"] = True
        regions[key] = region
        edited.add(key)
    profile = {**latest, "regions": list(regions.values())}
    parsed = parse_regions(profile["regions"], analysis)
    protected = {}
    for item in (*analysis.get("automatic_crops", {}).get("items", []), *analysis.get("verified_crops", [])):
        key = region_key(item["page"], item["caption"])
        if item.get("status") == "applied" and key not in available and key not in old_regions and item.get("bbox_pt"):
            protected.setdefault(item["page"], []).append(item["bbox_pt"])
    for page, regions_on_page in parsed.items():
        for region in regions_on_page:
            if (region_key(page, region.caption) in edited
                    and any(intersects(region.box, box) for box in protected.get(page, ()))):
                raise ValueError(f"A crop on PDF page {page} overlaps another crop that already passed review.")
    return profile


def suggest_crop(detector, source, analysis, page, label, poppler_bin):
    if type(page) is not int or not 1 <= page <= analysis["page_count"] or not isinstance(label, str):
        raise ValueError("Choose an item with a detected caption.")
    layout = analysis["layout"]["pages"][page - 1]
    kind = "table" if normalized_heading(label).startswith("table ") else "figure"
    captions = [(name, entry) for name, entry in numbered_captions(layout, kind)
                if normalized_heading(name) == normalized_heading(label)]
    if len(captions) != 1:
        raise ValueError("This item does not have a unique detected caption.")
    name, caption = captions[0]
    for item in analysis.get("automatic_crops", {}).get("items", []):
        if item["page"] == page and item["caption"] == name and "bbox_pt" in item:
            return {"suggestion": {key: item[key] for key in ("bbox_pt", "confidence", "description")}}
    geometry = analysis["pages"][page - 1]
    detections = detector.detect(source, page, geometry, poppler_bin)
    boxes = [caption_box(entry) for entry in layout["caption_candidates"] if not entry["possible_inline_reference"]]
    match, reason = choose_crop(detections, caption, geometry, boxes)
    if match is None:
        return {"suggestion": None, "reason": reason}
    return {
        "suggestion": {"bbox_pt": match.box, "confidence": round(match.score, 3),
                       "description": caption_description(name, caption)},
    }


def source_image(source, page, directory):
    return run_poppler(
        poppler_directory(directory), "pdftoppm", "-q", "-png", "-singlefile", "-scale-to", "1300",
        "-hide-annotations", "-f", str(page), "-l", str(page), str(source),
    )


def converted_page_text(epub_path, page):
    anchor = f'id="pdf-page-{page}"'.encode()
    lines = []
    with ZipFile(epub_path) as epub:
        for path in epub.namelist():
            if not re.fullmatch(r"EPUB/(?:section-\d+|cover)\.xhtml", path):
                continue
            content = epub.read(path)
            if anchor not in content:
                continue
            root = ElementTree.fromstring(content)
            for node in root.iter():
                if str(page) not in node.get("data-pdf-pages", "").split(","):
                    continue
                if node.tag.rsplit("}", 1)[-1] in ("p", "li", "pre", "aside", "figcaption", "h1", "h2", "h3", "h4"):
                    text = " ".join("".join(node.itertext()).split())
                    if text and not node.get("class") == "source-page":
                        lines.append(text)
            break
    return "\n\n".join(lines)[:5000]

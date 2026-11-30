import json
import re
from xml.etree import ElementTree
from zipfile import ZipFile

from .crop_detection import caption_box, caption_description, choose_crop, figure_captions
from .inspection import poppler_directory, run_poppler
from .layout import normalized_heading
from .regions import parse_regions


def matching_profile(fingerprint, directory):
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
    return page, normalized_heading(caption)


def review_items(analysis, profile, epub_path):
    items = {}
    registered = set()
    with ZipFile(epub_path) as epub:
        names = set(epub.namelist())
    for region in profile["regions"]:
        page, caption = region["page"], region["caption"]
        key = region_key(page, caption)
        registered.add(key)
        if region["kind"] in ("figure", "equation"):
            box = region["bbox_pt"]
            asset = f"p{page}-{round(box[0] * 100)}-{round(box[1] * 100)}"
            items[key] = {
                "page": page, "kind": region["kind"], "caption": caption,
                "bbox_pt": box, "description": region["description"],
                "asset": asset if f"EPUB/images/{asset}.png" in names else None,
            }
            if region.get("unlabelled"):
                items[key]["unlabelled"] = True

    automatic = {
        region_key(item["page"], item["caption"]): item
        for item in analysis.get("automatic_crops", {}).get("items", [])
    }
    for key, outcome in automatic.items():
        if key in registered or not outcome.get("unlabelled") or outcome["status"] != "applied":
            continue
        page, box = outcome["page"], outcome["bbox_pt"]
        asset = f"p{page}-{round(box[0] * 100)}-{round(box[1] * 100)}"
        items[key] = {
            "page": page, "caption": outcome["caption"], "kind": "figure", "unlabelled": True,
            "bbox_pt": box, "description": outcome["description"], "automatic": True,
            "asset": asset if f"EPUB/images/{asset}.png" in names else None,
        }
    for layout in analysis.get("layout", {}).get("pages", []):
        page = layout["page"]
        for candidate in layout["caption_candidates"]:
            if candidate["type"] not in ("table", "figure") or candidate["possible_inline_reference"]:
                continue
            caption = f'{candidate["type"].title()} {candidate["label"]}'
            key = region_key(page, caption)
            if key not in registered:
                outcome = automatic.get(key, {})
                box = outcome.get("bbox_pt") if outcome.get("status") == "applied" else None
                asset = f"p{page}-{round(box[0] * 100)}-{round(box[1] * 100)}" if box else None
                items.setdefault(key, {
                    "page": page, "kind": candidate["type"], "caption": caption, "bbox_pt": box,
                    "description": outcome.get("description", "") if box else "",
                    "asset": asset if asset and f"EPUB/images/{asset}.png" in names else None,
                    "automatic": bool(box),
                })
    return sorted(items.values(), key=lambda item: (item["page"], item["caption"]))


def revised_profile(analysis, baseline, latest, candidates, changes):
    if not isinstance(changes, dict):
        raise ValueError("Send a review item and its crop coordinates.")
    page, caption = changes.get("page"), changes.get("caption")
    if type(page) is not int or not isinstance(caption, str):
        raise ValueError("Choose a crop to update.")
    key = region_key(page, caption)
    selected = next((item for item in candidates if region_key(item["page"], item["caption"]) == key), None)
    if selected is None:
        raise ValueError("This crop is unavailable for editing.")
    description = changes.get("description")
    if not isinstance(description, str) or not description.strip() or len(description) > 1000:
        raise ValueError("Enter a short description of what the image shows.")

    old_regions = {region_key(item["page"], item["caption"]): item for item in baseline["regions"]}
    regions = {region_key(item["page"], item["caption"]): item for item in latest["regions"]}
    if regions.get(key) != old_regions.get(key):
        raise ValueError("This crop changed in a newer conversion. Open that conversion to edit it.")
    regions[key] = {
        **regions.get(key, {}),
        "page": page, "kind": selected.get("kind", "figure"), "caption": selected["caption"],
        "bbox_pt": changes.get("bbox_pt"), "description": description.strip(),
    }
    if selected.get("unlabelled"):
        regions[key]["unlabelled"] = True
    profile = {**latest, "regions": list(regions.values())}
    parse_regions(profile["regions"], analysis)
    return profile


def suggest_crop(detector, source, analysis, page, label, poppler_bin):
    if type(page) is not int or not 1 <= page <= analysis["page_count"] or not isinstance(label, str):
        raise ValueError("Choose a figure with a detected caption.")
    layout = analysis["layout"]["pages"][page - 1]
    captions = [(name, entry) for name, entry in figure_captions(layout)
                if normalized_heading(name) == normalized_heading(label)]
    if len(captions) != 1:
        raise ValueError("This figure does not have a unique detected caption.")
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

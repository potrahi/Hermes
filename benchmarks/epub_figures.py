"""Score unprofiled full EPUB exports against the figure reference set."""

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from hermes.prose import Run

from .figure_crops import REFERENCE, score_page


def read_sections(archive, crops, reference_pages):
    package = ElementTree.fromstring(archive.read("EPUB/package.opf"))
    manifest = {item.get("id"): item.get("href") for item in package.findall("./{*}manifest/{*}item")}
    blocks = defaultdict(list)
    figure_ids, original_pages = set(), set()
    names = set(archive.namelist())
    for item in package.findall("./{*}spine/{*}itemref"):
        section = manifest[item.get("idref")]
        if not section.startswith("section-"):
            continue
        document = ElementTree.fromstring(archive.read(f"EPUB/{section}"))
        for element in document.iter():
            kind = element.tag.rsplit("}", 1)[-1]
            if kind == "a" or kind == "img":
                original = element.get("href", "") if kind == "a" else element.get("src", "")
                prefix = "source-" if kind == "a" else "images/source-"
                if original.startswith(prefix) and f"EPUB/{original}" in names:
                    original_pages.add(int(original[len(prefix):].split(".", 1)[0]))
            if kind == "figure" and element.get("id") and element.get("class") != "equation":
                identifier = element.get("id")
                image = element.find("{*}img")
                if image is None or f'EPUB/{image.get("src")}' not in names:
                    raise ValueError(f"Missing figure asset for {identifier}.")
                if element.get("class") == "callout-symbol":
                    if identifier in crops:
                        figure_ids.add(identifier)
                    continue
                if identifier not in crops:
                    raise ValueError(f"Figure {identifier} is absent from the automatic crop report.")
                figure_ids.add(identifier)
                crop = crops[identifier]
                if crop["page"] in reference_pages:
                    block = {"kind": "figure", "asset": {"caption_label": crop["caption"]},
                             "source_regions": [{"bbox_pt": crop["bbox_pt"]}]}
                    flags = element.get("data-review", "").split(",")
                    if element.find("{*}figcaption") is not None and "caption_not_matched" not in flags:
                        block["caption"] = True
                    blocks[crop["page"]].append(block)
            elif element.get("data-pdf-pages") and kind != "figure":
                pages = {int(number) for number in element.get("data-pdf-pages").split(",")}
                for page in pages & reference_pages:
                    blocks[page].append({"kind": "text", "runs": [Run("".join(element.itertext()))]})
    return blocks, figure_ids, original_pages


def score_export(book, directory):
    path = directory / book["id"]
    report = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    if report["source"]["sha256"] != book["sha256"]:
        raise ValueError(f"The benchmark fingerprint does not match {path.name}.")
    automatic = report["automatic_crops"]
    if automatic.get("error"):
        raise ValueError(automatic["error"])
    crops = {}
    decisions = defaultdict(dict)
    for crop in automatic["items"]:
        page = crop["page"]
        decisions[page][crop["caption"]] = crop
        if crop["status"] == "applied":
            left, top = crop["bbox_pt"][:2]
            identifier = f"p{page}-{round(left * 100)}-{round(top * 100)}"
            crops[identifier] = crop
    with ZipFile(path.with_suffix(".epub")) as archive:
        blocks, figure_ids, original_pages = read_sections(archive, crops, {case["page"] for case in book["pages"]})
    cases = []
    totals = Counter()
    for case in book["pages"]:
        page = case["page"]
        figures, extras, counts = score_page(blocks[page], case, decisions[page])
        for figure in figures:
            if figure["status"] == "missing":
                figure["source_page_available"] = page in original_pages
                totals["source_fallbacks"] += page in original_pages
        totals.update(counts)
        cases.append({"page": page, "split": case["split"], "figures": figures, "extras": extras})
    return {
        "pages": report["page_count"], "counts": dict(totals), "cases": cases,
        "exported_figures": len(figure_ids), "applied_without_asset": sorted(crops.keys() - figure_ids),
        "unresolved_decisions": sum(crop["status"] == "needs_review" for crop in automatic["items"]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="Directory with one <book-id>.epub and <book-id>.json per book.")
    args = parser.parse_args()
    reference = json.loads(REFERENCE.read_text(encoding="utf-8"))
    try:
        results = {book["id"]: score_export(book, args.directory) for book in reference["books"] if "pdf" in book}
    except (OSError, ValueError, KeyError, BadZipFile, ElementTree.ParseError) as error:
        parser.exit(1, f"EPUB figure benchmark: {error}\n")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()

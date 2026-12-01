"""Score the production figure crop pass against locally reviewed source pages."""

import argparse
import json
from collections import Counter
from pathlib import Path

from hermes.crop_detection import CropDetector, add_automatic_crops
from hermes.layout import normalized_heading
from hermes.preview import prepare_source, reconstruct_preview
from hermes.regions import attach_captions


ROOT = Path(__file__).resolve().parents[2]
REFERENCE = Path(__file__).with_name("figures") / "reference.json"


def overlap(actual, expected):
    def area(box):
        return (box[2] - box[0]) * (box[3] - box[1])

    width = max(0, min(actual[2], expected[2]) - max(actual[0], expected[0]))
    height = max(0, min(actual[3], expected[3]) - max(actual[1], expected[1]))
    shared = width * height
    return shared / (area(actual) + area(expected) - shared), shared / area(expected)


def score_page(blocks, reference, outcomes):
    figures = {index: block for index, block in enumerate(blocks) if block["kind"] == "figure"}
    text = {
        index: normalized_heading("".join(run.text for run in block["runs"]))
        for index, block in enumerate(blocks) if block["kind"] != "figure"
    }
    rows = []
    counts = Counter()
    last = -1
    for expected in reference["figures"]:
        label = expected["caption"]
        rectangle = expected["bbox_pt"]
        result = {"caption": label, "reference_bbox_pt": rectangle}
        outcome = outcomes.get(label, {})
        if "retry" in outcome:
            result["retry"] = outcome["retry"]
        matches = []
        for index, block in figures.items():
            bounds = block["source_regions"][0]["bbox_pt"]
            iou, coverage = overlap(bounds, rectangle)
            if label is None:
                same_figure = iou >= 0.5
            else:
                same_figure = normalized_heading(label) == normalized_heading(block["asset"]["caption_label"])
            if same_figure:
                matches.append((iou, coverage, index, bounds))
        if not matches:
            result["status"] = "missing"
            if outcome:
                result["reason"] = outcome.get("reason", outcome["status"])
        else:
            iou, coverage, index, bounds = max(matches)
            block = figures.pop(index)
            caption_attached = label is None or "caption" in block
            in_order = index > last
            last = max(index, last)
            anchor = expected.get("reading_anchor")
            if anchor:
                snippet = normalized_heading(anchor["text"])
                anchor_indices = [position for position, content in text.items() if snippet == content]
                if not anchor_indices:
                    anchor_indices = [position for position, content in text.items() if snippet in content]
                if len(anchor_indices) != 1:
                    order = "anchor_unverified"
                else:
                    position, = anchor_indices
                    order = "correct" if (index < position) == (anchor["relation"] == "before") else "wrong"
            else:
                order = "correct"
            if not in_order:
                order = "wrong"
            result.update(
                actual_bbox_pt=bounds, iou=round(iou, 3), reference_coverage=round(coverage, 3),
                caption_attached=caption_attached, reading_order=order,
                status=("passes_checks" if iou >= 0.80 and coverage >= 0.95
                        and caption_attached and order == "correct" else "needs_review"),
            )
        counts[result["status"]] += 1
        rows.append(result)
    counts["extra"] += len(figures)
    return rows, [block["asset"]["caption_label"] for block in figures.values()], counts


def score_discovery(candidates, expected):
    pairs = []
    for candidate_index, candidate in enumerate(candidates):
        for reference_index, reference in enumerate(expected):
            iou, coverage = overlap(candidate["bbox_pt"], reference["bbox_pt"])
            if iou >= 0.40 and coverage >= 0.60:
                pairs.append((iou, candidate_index, reference_index))
    found, matched = set(), set()
    for _, candidate_index, reference_index in sorted(pairs, reverse=True):
        if candidate_index not in matched and reference_index not in found:
            found.add(reference_index)
            matched.add(candidate_index)
    return {"found": len(found), "missing": len(expected) - len(found), "extra": len(candidates) - len(matched)}


def score_book(book, split, books_dir, poppler_bin, detector, use_profile):
    cases = [page for page in book["pages"] if split == "all" or page["split"] == split]
    if not cases:
        return [], Counter()
    source = ROOT / book["fixture"] if "fixture" in book else books_dir / book["pdf"]
    profile = ROOT / book["profile"] if use_profile and "profile" in book else None
    prepared = prepare_source(source, poppler_bin, None, profile)
    report = prepared.report
    if report["source"]["sha256"] != book["sha256"]:
        raise ValueError(f"The benchmark fingerprint does not match {source.name}.")
    pages = report["layout"]["pages"]
    report["layout"]["pages"] = [pages[case["page"] - 1] for case in cases]
    add_automatic_crops(prepared, detector, lambda *_: None)
    report["layout"]["pages"] = pages
    automatic = report["automatic_crops"]
    if "error" in automatic:
        raise ValueError(automatic["error"])

    results = []
    total = Counter()
    discovery = {entry["page"]: entry for entry in automatic.get("discovery", {}).get("pages", [])}
    for case in cases:
        page = case["page"]
        _, blocks, _ = reconstruct_preview(prepared, page, page, section_title="Benchmark")
        outcomes = {entry["caption"]: entry for entry in automatic["items"] if entry["page"] == page}
        figures, extras, counts = score_page(attach_captions(blocks), case, outcomes)
        evidence = discovery.get(page, {"signals": [], "candidates": []})
        results.append({
            "book": book["id"], "page": page, "split": case["split"], "figures": figures, "extras": extras,
            "discovery": {**evidence, "counts": score_discovery(evidence["candidates"], case["figures"])},
        })
        total.update(counts)
    return results, total


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--books-dir", type=Path, default=ROOT / "books")
    parser.add_argument("--crop-model", type=Path, required=True)
    parser.add_argument("--poppler-bin", type=Path)
    parser.add_argument("--split", choices=("development", "holdout", "all"), default="development")
    args = parser.parse_args()
    reference = json.loads(REFERENCE.read_text(encoding="utf-8"))
    try:
        detector = CropDetector(args.crop_model)
        runs = {}
        for mode in ("unprofiled", "with_profiles"):
            cases = []
            counts = Counter()
            discovery_counts = Counter()
            for book in reference["books"]:
                results, summary = score_book(
                    book, args.split, args.books_dir, args.poppler_bin, detector, mode == "with_profiles",
                )
                cases.extend(results)
                counts.update(summary)
                for result in results:
                    discovery_counts.update(result["discovery"]["counts"])
            runs[mode] = {"pages": len(cases), "counts": dict(counts),
                          "discovery_counts": dict(discovery_counts), "cases": cases}
    except (OSError, ValueError) as error:
        parser.exit(1, f"figure crop benchmark: {error}\n")
    print(json.dumps({"split": args.split, "runs": runs}, indent=2))


if __name__ == "__main__":
    main()

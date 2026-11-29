import json
import re
from dataclasses import dataclass, field

from .columns import load_columns
from .links import block_link_labels
from .ocr import OcrSelection, load_ocr
from .prose import Run
from .regions import parse_regions, read_regions


BLOCK_ID = re.compile(r"p([1-9]\d*)--?\d+--?\d+(?:-ocr-[1-9]\d*)?")
METADATA_FIELDS = {"title", "author", "subject", "language"}


@dataclass
class BookProfile:
    metadata: dict = field(default_factory=dict)
    headings: dict = field(default_factory=dict)
    reviews: dict = field(default_factory=dict)
    regions: dict = field(default_factory=dict)
    reading_order: dict = field(default_factory=dict)
    ocr: OcrSelection | None = None


def load_profile(path, report):
    if path is None:
        return BookProfile()
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or type(data.get("schema_version")) is not int or data["schema_version"] != 1:
        raise ValueError("A book profile must use schema_version 1.")
    if data.get("sha256") != report["source"]["sha256"]:
        raise ValueError("The book profile fingerprint does not match this PDF.")
    if set(data) - {"schema_version", "sha256", "metadata", "headings", "reviews", "regions", "regions_file",
                    "reading_order", "ocr"}:
        raise ValueError("The book profile contains an unknown field.")

    metadata = data.get("metadata", {})
    if not isinstance(metadata, dict) or metadata.keys() - METADATA_FIELDS or any(
        not isinstance(value, str) or not value.strip() for value in metadata.values()
    ):
        raise ValueError("Profile metadata must use nonempty title, author, subject, or language values.")

    headings = load_heading_overrides(data.get("headings", []))
    reviews = load_review_decisions(data.get("reviews", []))
    regions = {}
    if "regions_file" in data:
        relative = data["regions_file"]
        if "regions" in data or not isinstance(relative, str) or not relative.strip():
            raise ValueError("Use one inline regions list or one regions_file in a book profile.")
        region_path = path.parent / relative
        regions = read_regions(region_path, report)
    elif "regions" in data:
        regions = parse_regions(data["regions"], report)

    return BookProfile(
        metadata={key: value.strip() for key, value in metadata.items()}, headings=headings, reviews=reviews,
        regions=regions, reading_order=load_columns(data.get("reading_order", []), report),
        ocr=load_ocr(data["ocr"], report["page_count"]) if "ocr" in data else None,
    )


def correction_items(items, allowed, label):
    if not isinstance(items, list):
        raise ValueError(f"Profile {label} must be a list.")
    for number, item in enumerate(items, 1):
        if not isinstance(item, dict) or item.keys() - allowed:
            raise ValueError(f"Invalid {label} entry {number}.")
        block_id = item.get("block_id")
        if not isinstance(block_id, str) or not BLOCK_ID.fullmatch(block_id):
            raise ValueError(f"Invalid block_id in {label} entry {number}.")
        yield block_id, item


def load_heading_overrides(items):
    overrides = {}
    allowed = {"block_id", "expected_text", "text", "level"}
    for block_id, item in correction_items(items, allowed, "headings"):
        if block_id in overrides:
            raise ValueError(f"Duplicate heading override for {block_id}.")
        if "text" not in item and "level" not in item:
            raise ValueError(f"Heading override {block_id} needs text or level.")
        for key in ("text", "expected_text"):
            if key in item and (not isinstance(item[key], str) or not item[key].strip()):
                raise ValueError(f"Invalid {key} in heading override {block_id}.")
        if "level" in item and (type(item["level"]) is not int or not 1 <= item["level"] <= 6):
            raise ValueError(f"Invalid level in heading override {block_id}.")
        overrides[block_id] = item
    return overrides


def load_review_decisions(items):
    reviews = {}
    allowed = {"block_id", "flag", "action", "reason"}
    for block_id, item in correction_items(items, allowed, "reviews"):
        flag, action, reason = item.get("flag"), item.get("action"), item.get("reason")
        if (not isinstance(flag, str) or not flag.strip()
                or action not in ("accept", "defer")
                or not isinstance(reason, str) or not reason.strip()):
            raise ValueError(f"Review decision {block_id} needs a flag, accept or defer, and a reason.")
        if (block_id, flag) in reviews:
            raise ValueError(f"Duplicate review decision for {block_id} / {flag}.")
        reviews[block_id, flag] = {"action": action, "reason": reason.strip()}
    return reviews


def in_page_range(block_id, start, end):
    return start <= int(BLOCK_ID.fullmatch(block_id)[1]) <= end


def unapplied(block_id, kind, reason, block=None, **extra):
    return {
        "block_id": block_id, "kind": kind, "reason": reason,
        "page": int(BLOCK_ID.fullmatch(block_id)[1]),
        "source_regions": block["source_regions"] if block else [],
        **extra,
    }


def apply_headings(blocks, profile, start, end):
    by_id = {block["id"]: block for block in blocks}
    issues = []
    for block_id, rule in profile.headings.items():
        if not in_page_range(block_id, start, end):
            continue
        block = by_id.get(block_id)
        if not block or block["kind"] != "heading":
            issues.append(unapplied(block_id, "heading_override", "heading_not_found", block))
            continue
        previous = "".join(run.text for run in block["runs"])
        if "expected_text" in rule and rule["expected_text"] != previous:
            issues.append(unapplied(block_id, "heading_override", "heading_text_changed", block))
            continue
        block["source_link_labels"] = sorted(block_link_labels(block))
        if "text" in rule:
            block["runs"] = [Run(rule["text"].strip())]
        if "level" in rule:
            block["level"] = rule["level"]
    return issues


def review_report(blocks, profile, start, end, heading_issues):
    items = [item for block in blocks for item in (block, block.get("caption")) if item is not None]
    by_id = {block["id"]: block for block in items}
    report = {"unresolved": [], "accepted": [], "unapplied_corrections": heading_issues, "unresolved_links": []}
    for block in items:
        location = {"block_id": block["id"], "source_regions": block["source_regions"]}
        for flag in block["review_flags"]:
            issue = {**location, "flag": flag}
            decision = profile.reviews.get((block["id"], flag))
            if decision:
                issue["decision"] = decision
            key = "accepted" if decision and decision["action"] == "accept" else "unresolved"
            report[key].append(issue)
        count = sum(bool(run.source_href and run.text.strip() and not run.href) for run in block["runs"])
        if count:
            report["unresolved_links"].append({**location, "run_count": count})

    for block_id, flag in profile.reviews:
        if not in_page_range(block_id, start, end):
            continue
        block = by_id.get(block_id)
        if not block or flag not in block["review_flags"]:
            report["unapplied_corrections"].append(
                unapplied(block_id, "review_decision", "review_flag_not_found", block, flag=flag)
            )
    return report

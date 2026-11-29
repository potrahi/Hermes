import re
from collections import defaultdict
from dataclasses import replace
from urllib.parse import urlsplit

from .layout import normalized_heading


PDF_DESTINATION = re.compile(r"(?:[^/\\:?#]+\.html)?#([1-9]\d*)", re.I)
FOOTNOTE_MARKER = re.compile(r"^([ivxlcdm]{1,5}|\d{1,3})\.\s+", re.I)
CHAPTER_LABEL = re.compile(r"^(?:chapter )?(\d+)(?=\s|$)")
PAGE_REFERENCE = re.compile(
    r"""(?ix)(?:page\s+\d+|chapter\s+\d+|(?:figure|example|table)\s+\w+[.\-–]\d+"""
    r"""|[“"][^”"\n]+[”"]\s+on\s+(?:pdf\s+)?page\s+\d+)"""
)


def block_link_labels(block):
    text = "".join(run.text for run in block["runs"])
    if block["kind"] == "heading":
        label = normalized_heading(text)
        labels = {label, *block.get("source_link_labels", ())}
        number = CHAPTER_LABEL.match(label)
        if block["level"] == 1 and number:
            labels.update((f"chapter {number[1]}", label[number.end():].strip()))
        return labels
    if block["kind"] == "caption":
        return {" ".join(normalized_heading(text).split()[:3])}
    if block["kind"] == "reference":
        return {normalized_heading(text.split("]", 1)[0])}
    return set()


def link_label(text):
    text = text.strip()
    quoted = re.match(r"^[“\"](.+?)[”\"](?:\s+on (?:PDF )?page \d+)?$", text, re.I)
    if quoted:
        text = quoted[1]
    return normalized_heading(text)


def external_destination(value):
    if any(character.isspace() or ord(character) < 32 for character in value):
        return None
    try:
        url = urlsplit(value)
    except ValueError:
        return None
    if (url.scheme in ("http", "https") and url.hostname) or (url.scheme == "mailto" and url.path):
        return value
    return None


def resolve_links(blocks, page_targets=None):
    labels = defaultdict(list)
    notes = defaultdict(list)
    for block in blocks:
        page = block["source_regions"][0]["page"]
        for label in block_link_labels(block):
            if label:
                labels[page, label].append(block["id"])
        if block["kind"] == "footnote":
            notes[page, block["marker"].casefold()].append(block)

    summary = {"internal": 0, "external": 0, "footnotes": 0, "unresolved_pdf_runs": 0}
    for block in blocks:
        current_id = block["id"]
        pages = [region["page"] for region in block["source_regions"]]
        for index, run in enumerate(block["runs"]):
            preceded_by_digit = index > 0 and block["runs"][index - 1].text[-1:].isdigit()
            if "sup" in run.styles and not (run.text.isdecimal() and preceded_by_digit):
                candidates = [note for page in pages for note in notes[page, run.text.casefold()]]
                if len(candidates) == 1:
                    anchor = f"{current_id}-note-{index + 1}"
                    note = candidates[0]
                    note.setdefault("backlinks", []).append(anchor)
                    block["runs"][index] = replace(run, anchor=anchor, href=f'#{note["id"]}')
                    summary["footnotes"] += 1
                    continue

            if not run.source_href or not run.text.strip():
                continue
            value = run.source_href.strip()
            destination = PDF_DESTINATION.fullmatch(value)
            if destination:
                target_page = int(destination[1])
                label = link_label(run.text)
                candidates = labels[target_page, label]
                # A digit by itself is too ambiguous. A citation must include brackets.
                if label.isdecimal() and not re.fullmatch(r"\[\d+\]", run.text.strip()):
                    candidates = []
                if len(candidates) == 1 and candidates[0] != current_id:
                    block["runs"][index] = replace(run, href=f"#{candidates[0]}")
                    summary["internal"] += 1
                    continue
                if page_targets and target_page in page_targets and PAGE_REFERENCE.fullmatch(run.text.strip()):
                    block["runs"][index] = replace(run, href=f"#{page_targets[target_page]}")
                    summary["internal"] += 1
                    continue
            else:
                value = external_destination(value)
                if value:
                    block["runs"][index] = replace(run, href=value)
                    summary["external"] += 1
                    continue
            summary["unresolved_pdf_runs"] += 1
    return summary

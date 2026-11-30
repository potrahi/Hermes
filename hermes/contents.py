import re

from .layout import read_spans
from .prose import page_rows


TARGET_PAGE = re.compile(r"(?:\.{3,}\s*|\s+)(?:\d{1,4}|[ivxlcdm]{1,8})$", re.I)
CHAPTER = re.compile(r"^chapter\s+(\d+)[.:]?\s+(.+)$", re.I)


def contents_title(value):
    return "".join(value.casefold().split()) in ("contents", "tableofcontents")


def printed_contents(prepared):
    """Find the printed contents run and verify chapter targets when bookmarks are absent."""
    report = prepared.report
    typical = report["layout"]["typical_body_font"]
    size = typical["size_pt"] if typical else 11
    marked = {item["page"] for item in report["bookmarks"] if contents_title(item["title"])}
    pages = []
    chapters = {}
    for page, layout in zip(prepared.pages[:50], report["layout"]["pages"]):
        number = layout["page"]
        if number == 1:
            continue
        rows = page_rows(page, prepared.fonts, layout, size).get((0, 0), ())
        labels = []
        heading = False
        height = float(page.get("height"))
        for row in rows:
            spans = [fragment.span for fragment in row]
            title = " ".join(span.text for span in spans)
            if spans[0].top < height * .48 and contents_title(title):
                heading = True
            if not height * .075 < spans[0].top < height * .925:
                continue
            suffix = TARGET_PAGE.search(title)
            if not suffix or not any(char.isalpha() for char in title[:suffix.start()]):
                continue
            label = re.sub(r"(?:\.\s*){3,}$", "", title[:suffix.start()]).strip()
            labels.append(label)
        credible = len(labels) >= 4 and len(labels) >= .27 * len(rows)
        if not pages:
            if not credible or not (heading or number in marked):
                continue
        elif not credible:
            break
        pages.append(number)
        for label in labels:
            if match := CHAPTER.match(label):
                chapters.setdefault(int(match[1]), label)

    if not pages:
        return [], []
    if report["bookmarks"]:
        targets = {
            item["page"] for item in report["bookmarks"]
            if item["page"] and item["page"] > pages[-1]
            and (item["depth"] == 0 or CHAPTER.match(item["title"]))
            and not contents_title(item["title"])
        }
        return (pages, []) if len(targets) >= 2 else ([], [])
    if not chapters:
        return [], []

    targets = {}
    for page in prepared.pages[pages[-1]:]:
        height = float(page.get("height"))
        upper = [span for span in read_spans(page, prepared.fonts) if span.top < .19 * height]
        if not any("".join(span.text.casefold().split()) == "chapter" for span in upper):
            continue
        numbers = [int(span.text) for span in upper if span.text.isdecimal() and span.font and span.font[1] >= size * 2]
        if len(numbers) == 1 and numbers[0] in chapters:
            if numbers[0] in targets:
                return [], []
            targets[numbers[0]] = int(page.get("number"))
    if targets.keys() != chapters.keys() or list(targets) != sorted(chapters):
        return [], []
    return pages, [{"page": targets[n], "depth": 0, "title": label} for n, label in sorted(chapters.items())]

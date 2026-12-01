"""Verify the generated book fixtures through the Hermes upload and download API."""

import argparse
import json
import re
import time
from pathlib import Path
from urllib.request import Request, urlopen
from xml.etree import ElementTree
from zipfile import ZipFile

from .book_fixtures import FIRST, GERMAN, SECOND


FIXTURES = {"native": "eng", "scan": "eng", "mixed": "eng", "german-scan": "deu", "columns": "eng"}


def api(base, path, *, data=None, headers=None, raw=False):
    with urlopen(Request(base + path, data=data, headers=headers or {}), timeout=15) as result:
        return result.read() if raw else json.load(result)


def epub_pages(path):
    by_page = {}
    with ZipFile(path) as epub:
        for name in sorted(name for name in epub.namelist() if re.fullmatch(r"EPUB/section-\d+\.xhtml", name)):
            for block in ElementTree.fromstring(epub.read(name)).iter():
                if page := block.get("data-pdf-pages"):
                    by_page.setdefault(page, []).append(block)
    return by_page


def page_text(pages, page):
    return " ".join(" ".join("".join(block.itertext()) for block in pages[str(page)]).split())


def character_errors(expected, actual):
    previous = list(range(len(actual) + 1))
    for row, left in enumerate(expected, 1):
        current = [row]
        for column, right in enumerate(actual, 1):
            current.append(min(current[-1] + 1, previous[column] + 1, previous[column - 1] + (left != right)))
        previous = current
    return previous[-1]


def verify(base, directory, timeout):
    metrics = {}
    for name, language in FIXTURES.items():
        job = api(base, "/api/jobs", data=(directory / f"{name}.pdf").read_bytes(),
                  headers={"Content-Type": "application/pdf", "X-Filename": f"{name}.pdf",
                           "X-OCR-Language": language})
        path = f'/api/jobs/{job["id"]}'
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            job = api(base, path)
            if job["status"] not in ("queued", "running"):
                break
            time.sleep(.2)
        if job["status"] != "completed":
            raise RuntimeError(f"{name}: {job}")
        report = api(base, job["downloads"]["review"])
        epub = directory / f"{name}.epub"
        epub.write_bytes(api(base, job["downloads"]["epub"], raw=True))
        pages = epub_pages(epub)
        ocr = {entry["page"]: entry["status"] for entry in report.get("ocr", [])}
        metric = {"job": job["id"], "ocr": ocr}
        if name == "native":
            assert not ocr and all(line in page_text(pages, 2) for line in FIRST)
            assert any(block.find(".//{*}em") is not None for block in pages["2"])
            assert "she said." in page_text(pages, 2) and SECOND[0] in page_text(pages, 3)
        elif name == "scan":
            assert ocr == {1: "recovered", 2: "recovered"}
            reference = "Chapter 1 " + " ".join(FIRST) + " Remember the morning. “I will,” she said."
            actual = page_text(pages, 1)
            metric["page_1_character_error_rate"] = round(character_errors(reference, actual) / len(reference), 4)
            assert metric["page_1_character_error_rate"] < .05
            assert all(line in page_text(pages, 2) for line in SECOND)
        elif name == "mixed":
            assert ocr == {3: "recovered", 4: "blank", 5: "no_readable_text", 6: "recovered", 7: "recovered"}
            assert all(line in page_text(pages, 1) for line in FIRST)
            assert all(line in page_text(pages, 6) for line in SECOND)
            assert all(line in page_text(pages, 7) for line in FIRST) and "117" not in page_text(pages, 7)
            assert sum(block.tag.endswith("}figure") for block in pages["2"]) == 1
            assert report["pages"][4]["status"] == "source_image_only"
        elif name == "german-scan":
            assert ocr == {1: "recovered"} and all(line in page_text(pages, 1) for line in GERMAN)
        elif name == "columns":
            expected = ("The journal describes", "West shore observation 01.", "West shore observation 20.",
                        "East shore observation 01.", "East shore observation 20.")
            actual = page_text(pages, 3)
            offsets = [actual.index(phrase) for phrase in expected]
            assert offsets == sorted(set(offsets))
        metrics[name] = metric
    return metrics


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--url", default="http://127.0.0.1:8765")
    parser.add_argument("--timeout", type=float, default=180, help="Seconds to wait for each conversion.")
    args = parser.parse_args()
    print(json.dumps(verify(args.url, args.directory, args.timeout), indent=2))

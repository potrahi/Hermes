import csv
import io
import logging
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from statistics import mean

from .figure_discovery import document_geometry
from .inspection import is_blank_page, render_pdf_page
from .layout import read_spans
from .prose import Run


LOGGER = logging.getLogger(__name__)
LANGUAGE = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?:\+[A-Za-z][A-Za-z0-9_]*)*")
OCR_TIMEOUT = 60
WORD_CONFIDENCE = 55
STRONG_WORD_CONFIDENCE = 75
SOURCE_IMAGE_STATES = {"recovered", "no_readable_text", "unavailable", "failed"}
CHAPTER_LABEL = re.compile(r"(?:chapter|part|kapitel|teil)\s+(?:[1-9]\d*|[IVXLCDM]+)", re.I)
PRINTED_FOLIO = re.compile(r"[1-9]\d{0,3}")
EPUB_LANGUAGES = {"eng": "en", "deu": "de", "rus": "ru", "ces": "cs", "fra": "fr", "spa": "es",
                  "ita": "it", "por": "pt", "pol": "pl", "ukr": "uk"}
PORTABLE_TESSERACT = Path(__file__).resolve().parents[1] / "tools" / "tesseract" / "tesseract.exe"
PROJECT_TESSDATA = PORTABLE_TESSERACT.parent.parent / "tessdata"


@dataclass(frozen=True)
class OcrSelection:
    pages: frozenset[int]
    language: str


def load_ocr(settings, page_count):
    if not isinstance(settings, dict) or settings.keys() - {"pages", "language"}:
        raise ValueError("Profile ocr needs a pages list and an optional language.")
    pages = settings.get("pages")
    if not isinstance(pages, list) or not pages or any(
        type(page) is not int or not 1 <= page <= page_count for page in pages
    ) or len(set(pages)) != len(pages):
        raise ValueError("OCR pages must be unique 1-based PDF page numbers.")
    return OcrSelection(frozenset(pages), ocr_language(settings.get("language", "eng")))


def ocr_language(language):
    if not isinstance(language, str) or len(language) > 80 or not LANGUAGE.fullmatch(language):
        raise ValueError("Use Tesseract language codes such as eng or eng+deu.")
    return language


def automatic_selection(source, report, pages, fonts, language):
    candidates = []
    selected = set(report["pages_without_text"])
    for geometry, page in zip(report["pages"], pages, strict=True):
        if geometry["text_span_count"] != 1:
            continue
        spans = list(read_spans(page, fonts))
        if (len(spans) == 1 and spans[0].top >= geometry["height_pt"] * .90
                and PRINTED_FOLIO.fullmatch(spans[0].text.strip())):
            candidates.append((geometry["page"], geometry))
    if candidates:
        try:
            evidence, _ = document_geometry(source, candidates)
        except (ImportError, OSError, ValueError, RuntimeError) as error:
            LOGGER.info("Could not check scan pages with printed folios: %s", error)
        else:
            selected.update(number for number, (_, _, raster_page, _) in evidence.items() if raster_page)
    return OcrSelection(frozenset(selected), ocr_language(language))


def tesseract_executable():
    executable = shutil.which("tesseract")
    if executable is None and os.name == "nt" and PORTABLE_TESSERACT.is_file():
        executable = str(PORTABLE_TESSERACT)
    if executable is None and (directory := os.environ.get("ProgramFiles")):
        executable = shutil.which(str(Path(directory) / "Tesseract-OCR" / "tesseract.exe"))
    return executable


def available_languages():
    if not (executable := tesseract_executable()):
        return []
    return list(installed_languages(executable))


def tesseract_environment():
    if not os.environ.get("TESSDATA_PREFIX") and (PROJECT_TESSDATA / "rus.traineddata").is_file():
        return {**os.environ, "TESSDATA_PREFIX": str(PROJECT_TESSDATA)}
    return None


@lru_cache(maxsize=4)
def installed_languages(executable):
    try:
        result = subprocess.run([executable, "--list-langs"], capture_output=True, check=True, timeout=10,
                                env=tesseract_environment())
        return tuple(sorted(line for line in result.stdout.decode("utf-8").splitlines()
                            if LANGUAGE.fullmatch(line) and line != "osd"))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        LOGGER.warning("Could not check installed Tesseract languages: %s", error)
        return ()


def missing_language_error(language, available):
    missing = [code for code in language.split("+") if code not in available]
    return f"OCR language data is missing for {', '.join(missing)}. Install it or choose an available language." if missing else ""


def read_tsv(data, page, geometry, *, automatic=False):
    rows = csv.DictReader(io.StringIO(data), delimiter="\t", quoting=csv.QUOTE_NONE)
    required = {"level", "block_num", "par_num", "left", "top", "width", "height", "conf", "text"}
    if not required.issubset(rows.fieldnames or []):
        raise ValueError("Tesseract returned an invalid TSV header.")
    raster = next(rows, None)
    if raster is None or raster["level"] != "1":
        raise ValueError("Tesseract did not report raster dimensions.")
    width, height = int(raster["width"]), int(raster["height"])
    if width <= 0 or height <= 0:
        raise ValueError("Tesseract reported invalid raster dimensions.")
    scale_x, scale_y = geometry["width_pt"] / width, geometry["height_pt"] / height

    paragraphs = {}
    scores = []
    readable_words = 0
    has_strong_word = False
    for row in rows:
        if row["level"] != "5" or not row["text"]:
            continue
        word = row["text"].strip()
        if not word:
            continue
        score = float(row["conf"])
        if not 0 <= score <= 100:
            raise ValueError("Tesseract reported an invalid word confidence.")
        scores.append(score)
        length = sum(character.isalnum() for character in word)
        if length and score >= WORD_CONFIDENCE:
            readable_words += 1
            has_strong_word |= length >= 4 and score >= STRONG_WORD_CONFIDENCE
        left, top, word_width, word_height = (int(row[key]) for key in ("left", "top", "width", "height"))
        right, bottom = left + word_width, top + word_height
        if not (0 <= left < right <= width and 0 <= top < bottom <= height):
            raise ValueError("Tesseract reported a word box outside the raster.")
        paragraphs.setdefault((row["block_num"], row["par_num"]), []).append((word, left, top, right, bottom, score))

    blocks = []
    # Short labels and mostly noisy pages are better preserved as images.
    readable_page = (readable_words >= 8 and readable_words * 4 >= len(scores) * 3 if automatic
                     else readable_words >= 2 or has_strong_word)
    if readable_page:
        for index, words in enumerate(paragraphs.values(), 1):
            left = min(word[1] for word in words) * scale_x
            top = min(word[2] for word in words) * scale_y
            right = max(word[3] for word in words) * scale_x
            bottom = max(word[4] for word in words) * scale_y
            text = " ".join(word[0] for word in words)
            if automatic and top >= geometry["height_pt"] * .90 and PRINTED_FOLIO.fullmatch(text):
                continue
            heading = automatic and CHAPTER_LABEL.fullmatch(text) and top <= geometry["height_pt"] * .3
            blocks.append({
                "id": f"p{page}-{round(left * 100)}-{round(top * 100)}-ocr-{index}",
                "kind": "heading" if heading else "paragraph", "runs": [Run(text)],
                **({"level": 2} if heading else {}),
                "source_regions": [{"page": page, "bbox_pt": [round(value, 2) for value in (left, top, right, bottom)]}],
                "review_flags": ["ocr_text_needs_review"] if not automatic or any(
                    word[5] < STRONG_WORD_CONFIDENCE for word in words
                ) else [],
            })
    stats = {"word_count": len(scores), "paragraph_count": len(blocks)}
    if scores:
        stats["mean_confidence"] = round(mean(scores), 1)
        stats["low_confidence_words"] = sum(score < WORD_CONFIDENCE for score in scores)
    return blocks, stats


def recognize(executable, image, language, *, detect_orientation=False):
    args = [executable, "stdin", "stdout", "-l", language]
    if detect_orientation:
        args.extend(("--psm", "1"))
    process = subprocess.run([*args, "-c", "tessedit_create_tsv=1"], input=image, capture_output=True, timeout=OCR_TIMEOUT,
                             env=tesseract_environment())
    if process.returncode:
        detail = process.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError(detail or f"Tesseract exited with code {process.returncode}.")
    return process.stdout.decode("utf-8-sig")


def recover_page(source, page):
    """Return the selected page's OCR report and blocks, or None for native reconstruction."""
    settings = source.profile.ocr
    automatic = settings is None
    if automatic:
        settings = getattr(source, "automatic_ocr", None)
    if settings is None or page not in settings.pages:
        return None
    geometry = source.report["pages"][page - 1]
    result = {"page": page, "language": settings.language}
    blocks = []
    if geometry["text_span_count"] and not automatic:
        result["status"] = "skipped_native_text"
    elif page in source.regions:
        result["status"] = "skipped_reviewed_regions"
    elif automatic and is_blank_page(source, page):
        result["status"] = "blank"
    elif (executable := tesseract_executable()) is None:
        result.update(status="unavailable", message="Tesseract was not found. Install it or add it to PATH.")
    elif (available := installed_languages(executable)) and (message := missing_language_error(settings.language, available)):
        result.update(status="unavailable", message=message)
    else:
        try:
            image = render_pdf_page(source.source, page, source.poppler_bin, scale=2800)
            data = recognize(executable, image, settings.language)
            blocks, stats = read_tsv(data, page, geometry, automatic=automatic)
            if automatic and not blocks and stats["word_count"]:
                try:
                    data = recognize(executable, image, settings.language, detect_orientation=True)
                    oriented, measurements = read_tsv(data, page, geometry, automatic=True)
                except (ValueError, subprocess.TimeoutExpired) as error:
                    LOGGER.info("Orientation retry on PDF page %s: %s", page, error)
                else:
                    if oriented:
                        blocks, stats = oriented, measurements
                        result["orientation_retry"] = True
            result.update(stats, status="recovered" if blocks else "no_readable_text")
        except (OSError, ValueError, TypeError, csv.Error, subprocess.TimeoutExpired) as error:
            result.update(status="failed", message=str(error)[:1000])
    source.report.setdefault("ocr", []).append(result)
    if "message" in result:
        LOGGER.warning("OCR on PDF page %s: %s", page, result["message"])
    return result, blocks

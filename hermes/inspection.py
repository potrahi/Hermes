import hashlib
import re
import shutil
import subprocess
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree

from .layout import profile_layout


PORTABLE_POPPLER = Path(__file__).resolve().parent.parent / "tools" / "poppler" / "Library" / "bin"
POPPLER_TOOLS = ("pdfinfo", "pdftohtml", "pdftoppm")


def inspect_pdf(source: Path, poppler_bin: Path | None = None, *, include_layout: bool = False) -> dict:
    """Collect source evidence without modifying or rendering the PDF."""
    report, _, _ = inspect_document(source, poppler_bin, include_layout=include_layout)
    return report


def inspect_document(source: Path, poppler_bin: Path | None = None, *, include_layout=False):
    source = source.resolve(strict=True)
    if not source.is_file():
        raise ValueError(f"Expected a PDF file: {source}")
    with source.open("rb") as pdf:
        fingerprint = hashlib.file_digest(pdf, "sha256").hexdigest()

    poppler_bin = poppler_directory(poppler_bin)

    info = run_poppler(poppler_bin, "pdfinfo", "-enc", "UTF-8", str(source))
    fields = dict(line.split(":", 1) for line in info.decode("utf-8").splitlines() if ":" in line)
    if "Pages" not in fields:
        raise ValueError("pdfinfo did not report a page count.")

    xml = run_poppler(
        poppler_bin, "pdftohtml",
        "-q", "-xml", "-i", "-zoom", "1", "-noroundcoord", "-enc", "UTF-8",
        "-stdout", str(source),
    )
    document = ElementTree.fromstring(xml)
    font_specs = {}
    fonts_used = Counter()
    pages = []

    for page in document.findall("page"):
        for spec in page.findall("fontspec"):
            family = re.sub(r"^[A-Z]{6}\+", "", spec.attrib["family"])
            font_specs[spec.attrib["id"]] = (family, float(spec.attrib["size"]))
        spans = []
        for element in page.findall("text"):
            content = "".join(element.itertext()).strip()
            if content:
                spans.append((element, content))
                font = font_specs.get(element.get("font"))
                if font is not None:
                    fonts_used[font] += 1

        pages.append({
            "page": int(page.attrib["number"]),
            "width_pt": float(page.attrib["width"]),
            "height_pt": float(page.attrib["height"]),
            "text_span_count": len(spans),
            "text_character_count": sum(len(content) for _, content in spans),
            "replacement_character_count": sum(content.count("\ufffd") for _, content in spans),
            "linked_text_span_count": sum(element.find("a") is not None for element, _ in spans),
        })

    page_count = int(fields["Pages"])
    if [page["page"] for page in pages] != list(range(1, page_count + 1)):
        raise ValueError("The Poppler page inventory does not match the PDF page count.")

    bookmarks = [entry for outline in document.findall("outline") for entry in outline_entries(outline)]
    report = {
        "schema_version": 1,
        "source": {"filename": source.name, "sha256": fingerprint},
        "extractor": {"name": "Poppler", "version": document.get("version")},
        "metadata": {
            key: fields[label].strip()
            for key, label in (
                ("title", "Title"), ("author", "Author"), ("subject", "Subject"),
                ("creator", "Creator"), ("producer", "Producer"), ("pdf_version", "PDF version"),
            )
            if label in fields
        },
        "tagged": fields.get("Tagged", "").strip() == "yes",
        "page_count": page_count,
        "pages_without_text": [page["page"] for page in pages if not page["text_span_count"]],
        "bookmark_count": len(bookmarks),
        "bookmarks": bookmarks,
        "fonts": [
            {"family": family, "size_pt": size, "text_span_count": count}
            for (family, size), count in sorted(fonts_used.items())
        ],
        "pages": pages,
    }
    if include_layout:
        report["layout"] = profile_layout(document, font_specs, bookmarks)
    return report, document, font_specs


def poppler_directory(directory: Path | None) -> Path:
    if directory is not None:
        return directory
    if all(shutil.which(str(PORTABLE_POPPLER / name)) for name in POPPLER_TOOLS):
        return PORTABLE_POPPLER
    pdftohtml = shutil.which("pdftohtml")
    if pdftohtml is None:
        raise ValueError(
            "Poppler's pdftohtml was not found. Install portable Poppler under tools/poppler, "
            "add its binary directory to PATH, or use --poppler-bin."
        )
    return Path(pdftohtml).parent


def run_poppler(directory: Path, program: str, *arguments: str) -> bytes:
    executable = poppler_executable(directory, program)
    result = subprocess.run([executable, *arguments], capture_output=True)
    if result.returncode:
        message = result.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError(f"{program} failed: {message or f'exit code {result.returncode}'}")
    return result.stdout


def poppler_executable(directory: Path, program: str) -> str:
    executable = shutil.which(str(directory.resolve() / program))
    if executable is None:
        raise ValueError(f"Poppler's {program} was not found in {directory}.")
    return executable


def render_pdf_page(source, page, poppler_bin, *, scale=1500, monochrome=False):
    return run_poppler(
        poppler_directory(poppler_bin), "pdftoppm",
        "-q", "-gray" if monochrome else "-png", "-singlefile", "-scale-to", str(scale),
        "-hide-annotations", "-f", str(page), "-l", str(page), str(source.resolve()),
    )


def is_blank_page(prepared, page):
    image = render_pdf_page(prepared.source, page, prepared.poppler_bin, scale=180, monochrome=True)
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
    if ink > len(pixels) * .005:
        return False
    margin_x, margin_y = width // 10, height // 10
    return all(
        min(pixels[row * width + margin_x:(row + 1) * width - margin_x]) >= 245
        for row in range(margin_y, height - margin_y)
    )


def outline_entries(outline: ElementTree.Element, depth: int = 0):
    for element in outline:
        if element.tag == "item":
            destination = element.get("page", "")
            yield {
                "title": "".join(element.itertext()).strip(),
                "page": int(destination) if destination.isdecimal() and int(destination) > 0 else None,
                "depth": depth,
            }
        elif element.tag == "outline":
            yield from outline_entries(element, depth + 1)

import argparse
import json
import signal
import sys
from pathlib import Path
from xml.etree.ElementTree import ParseError

from .book import build_book
from .crop_detection import CropDetector, configured_crop_model
from .epub import write_book_epub, write_epub
from .inspection import inspect_pdf
from .ocr import ocr_language
from .preview import build_preview, render_preview, serialize_preview


def stop_server(_signal, _frame):
    raise KeyboardInterrupt


def main():
    parser = argparse.ArgumentParser(prog="python -m hermes")
    commands = parser.add_subparsers(dest="command", required=True)
    inspect = commands.add_parser("inspect", help="Write a PDF inspection report as JSON.")
    inspect.add_argument("pdf", type=Path, help="Source PDF path.")
    inspect.add_argument("--layout", action="store_true", help="Include page layout candidates.")
    preview = commands.add_parser("preview", help="Reconstruct prose from a PDF page range.")
    preview.add_argument("--format", choices=("html", "json", "review"), default="html")
    preview.add_argument("--pages", nargs=2, type=int, required=True, metavar=("START", "END"))
    export = commands.add_parser("export", help="Write a reflowable EPUB from a PDF.")
    export.add_argument("--output", type=Path, required=True, help="Destination EPUB file.")
    export.add_argument("--geometry-only", action="store_true", help="Find artwork using only PDF geometry.")
    export.add_argument("--review-output", type=Path, help="Write the complete book's review report as JSON.")
    web = commands.add_parser("serve", help="Start the local browser interface.")
    web.add_argument("--port", type=int, default=8765, help="Loopback port (default: 8765).")
    web.add_argument("--workers", type=int, choices=(1, 2), default=1, help="Concurrent conversion jobs.")
    web.add_argument("--bind", choices=("127.0.0.1", "0.0.0.0"), default="127.0.0.1",
                     help="Listen address. Use 0.0.0.0 inside a container with a loopback-only published port.")
    web.add_argument("--browser-port", type=int, help="Published loopback port if different from --port.")
    web.add_argument("--jobs-dir", type=Path, default=Path("output/web-jobs"))
    web.add_argument("--profiles-dir", type=Path, help="Optional directory of explicitly supplied book profiles.")
    mode = export.add_mutually_exclusive_group(required=True)
    mode.add_argument("--pages", nargs=2, type=int, metavar=("START", "END"))
    mode.add_argument("--full", action="store_true", help="Export the complete PDF with chapter navigation.")
    for command in (web, export):
        command.add_argument("--crop-model", type=Path, help="Local PP-DocLayout-S directory for automatic figure crops.")
    for command in (preview, export):
        command.add_argument("pdf", type=Path, help="Source PDF path.")
        command.add_argument("--ocr-language", type=ocr_language, default="eng", help="Tesseract language code(s).")
        command.add_argument("--no-ocr", action="store_true", help="Disable automatic OCR.")
        corrections = command.add_mutually_exclusive_group()
        corrections.add_argument("--regions", type=Path, help="Use reviewed grids and figures from a JSON file.")
        corrections.add_argument("--profile", type=Path, help="Apply a fingerprinted book profile from a JSON file.")
    for command in (inspect, preview, export, web):
        command.add_argument(
            "--poppler-bin", type=Path, help="Directory containing Poppler's pdftohtml and pdfinfo."
        )
    arguments = parser.parse_args()
    try:
        if arguments.command == "serve":
            from .web import serve
            if not 0 <= arguments.port <= 65535:
                raise ValueError("The port must be between 0 and 65535.")
            if arguments.browser_port is not None and not 1 <= arguments.browser_port <= 65535:
                raise ValueError("The browser port must be between 1 and 65535.")
            previous = signal.signal(signal.SIGTERM, stop_server)
            try:
                serve(arguments.port, arguments.jobs_dir, arguments.poppler_bin, arguments.profiles_dir,
                      configured_crop_model(arguments.crop_model), workers=arguments.workers,
                      bind=arguments.bind, browser_port=arguments.browser_port)
            finally:
                signal.signal(signal.SIGTERM, previous)
            return
        if arguments.command == "inspect":
            report = inspect_pdf(arguments.pdf, arguments.poppler_bin, include_layout=arguments.layout)
        else:
            if arguments.command == "export":
                if (arguments.crop_model or arguments.geometry_only) and not arguments.full:
                    raise ValueError("Artwork detection options require --full export.")
                if arguments.crop_model and arguments.geometry_only:
                    raise ValueError("Choose a crop model or --geometry-only.")
                if arguments.output.resolve() == arguments.pdf.resolve():
                    raise ValueError("The EPUB destination must differ from the source PDF.")
                if arguments.review_output and (
                    not arguments.full or arguments.review_output.suffix.lower() != ".json"
                    or arguments.review_output.resolve() in (arguments.pdf.resolve(), arguments.output.resolve())
                ):
                    raise ValueError("--review-output needs a separate .json destination for a full book.")
                if arguments.full:
                    crop_model = None if arguments.geometry_only else configured_crop_model(arguments.crop_model)
                    book = build_book(
                        arguments.pdf, poppler_bin=arguments.poppler_bin,
                        region_file=arguments.regions, profile_file=arguments.profile,
                        crop_detector=CropDetector(crop_model) if crop_model else None,
                        ocr=None if arguments.no_ocr else arguments.ocr_language,
                    )
                    write_book_epub(book, arguments.output)
                    if arguments.review_output:
                        arguments.review_output.parent.mkdir(parents=True, exist_ok=True)
                        arguments.review_output.write_text(json.dumps(book["review"], indent=2), encoding="utf-8")
                    print(f"Saved {arguments.output}")
                    return
            report = build_preview(
                arguments.pdf, *arguments.pages, poppler_bin=arguments.poppler_bin,
                region_file=arguments.regions, profile_file=arguments.profile,
                ocr=None if arguments.no_ocr else arguments.ocr_language,
            )
            if arguments.command == "export":
                write_epub(report, arguments.output)
                print(f"Saved {arguments.output}")
                return
            if arguments.format == "html":
                sys.stdout.buffer.write(render_preview(report).encode("utf-8"))
                return
            if arguments.format == "review":
                report = {
                    key: report[key]
                    for key in ("source", "page_range", "pages_without_text", "review_report", "reading_order",
                                "ocr", "equations")
                    if key in report
                }
            else:
                report = serialize_preview(report)
    except (OSError, ValueError, ParseError) as error:
        parser.exit(1, f"hermes: {error}\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()

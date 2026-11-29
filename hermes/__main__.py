import argparse
import json
from pathlib import Path
from xml.etree.ElementTree import ParseError

from .inspection import inspect_pdf


def main():
    parser = argparse.ArgumentParser(prog="python -m hermes")
    commands = parser.add_subparsers(dest="command", required=True)
    inspect = commands.add_parser("inspect", help="Write a PDF inspection report as JSON.")
    inspect.add_argument("pdf", type=Path, help="Source PDF path.")
    inspect.add_argument("--layout", action="store_true", help="Include page layout candidates.")
    inspect.add_argument(
        "--poppler-bin",
        type=Path,
        help="Directory containing Poppler's pdftohtml and pdfinfo.",
    )
    arguments = parser.parse_args()
    try:
        report = inspect_pdf(arguments.pdf, arguments.poppler_bin, include_layout=arguments.layout)
    except (OSError, ValueError, ParseError) as error:
        parser.exit(1, f"hermes: {error}\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()

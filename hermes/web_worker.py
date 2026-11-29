import argparse
import hashlib
from pathlib import Path

from .book import build_book
from .epub import write_book_epub
from .jobs import read_json, write_json


def matching_profile(source, directory):
    candidates = sorted(directory.glob("*.json"))
    if not candidates:
        return None
    with source.open("rb") as document:
        fingerprint = hashlib.file_digest(document, "sha256").hexdigest()
    return next((path for path in candidates if read_json(path).get("sha256") == fingerprint), None)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("attempt", type=Path)
    parser.add_argument("profiles", type=Path)
    parser.add_argument("--filename", required=True)
    parser.add_argument("--poppler-bin", type=Path)
    args = parser.parse_args()

    def progress(stage, percent):
        write_json(args.attempt / "progress.json", {"stage": stage, "percent": percent})

    try:
        profile = matching_profile(args.source, args.profiles)
        book = build_book(args.source, poppler_bin=args.poppler_bin, profile_file=profile, progress=progress)
        book["source"]["filename"] = args.filename
        if "title" not in book["metadata"]:
            book["title"] = Path(args.filename).stem
        progress("Packaging EPUB", 95)
        write_book_epub(book, args.attempt / "book.epub")
        write_json(args.attempt / "analysis.json", book["analysis"])
        write_json(args.attempt / "review.json", book["review"])
    except Exception as error:
        write_json(args.attempt / "error.json", {"message": str(error)[:1000] or type(error).__name__})
        raise


if __name__ == "__main__":
    main()

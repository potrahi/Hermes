import argparse
import hashlib
from pathlib import Path

from .book import build_book
from .crop_detection import CropDetector
from .epub import write_book_epub
from .jobs import write_json
from .web_review import editable_profile


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("attempt", type=Path)
    parser.add_argument("profiles", type=Path, nargs="?")
    parser.add_argument("--filename", required=True)
    parser.add_argument("--poppler-bin", type=Path)
    parser.add_argument("--local-profiles", required=True, type=Path)
    parser.add_argument("--profile", type=Path)
    parser.add_argument("--crop-model", type=Path)
    parser.add_argument("--ocr", default="eng")
    args = parser.parse_args()

    def progress(stage, percent, **details):
        write_json(args.attempt / "progress.json", {"stage": stage, "percent": percent, **details})

    try:
        with args.source.open("rb") as document:
            fingerprint = hashlib.file_digest(document, "sha256").hexdigest()
        local = args.local_profiles / f"{fingerprint}.json"
        selected = args.profile or (local if local.is_file() else None)
        profile = args.attempt / "profile.json"
        write_json(profile, editable_profile(fingerprint, args.profiles, selected))
        book = build_book(
            args.source, poppler_bin=args.poppler_bin, profile_file=profile, progress=progress,
            crop_detector=CropDetector(args.crop_model) if args.crop_model else None,
            ocr=args.ocr or None,
        )
        book["source"]["filename"] = args.filename
        if "title" not in book["metadata"]:
            book["title"] = Path(args.filename).stem
        crop_error = book["review"].get("automatic_crops", {}).get("error")
        ocr_error = next((row["message"] for row in book["review"].get("ocr", [])
                          if row["status"] in ("unavailable", "failed")), None)
        progress("Packaging EPUB", 95, crop_error=crop_error, ocr_error=ocr_error)
        write_book_epub(book, args.attempt / "book.epub")
        write_json(args.attempt / "analysis.json", book["analysis"])
        write_json(args.attempt / "review.json", book["review"])
    except Exception as error:
        write_json(args.attempt / "error.json", {"message": str(error)[:1000] or type(error).__name__})
        raise


if __name__ == "__main__":
    main()

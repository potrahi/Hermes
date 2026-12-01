# Conversion checks

Run the unit tests from the project root with `python -m unittest discover -s tests -q`. This directory contains optional checks for the installed converter. The app can run without these fixtures and scripts.

## Prose, layout, and OCR

Generate five synthetic books with ReportLab, Pillow, and Poppler. Start Hermes with English and German Tesseract data, then run:

```text
python -m tests.quality.book_fixtures tmp/pdfs/hermes-book-fixtures
python -m tests.quality.book_quality tmp/pdfs/hermes-book-fixtures --url http://127.0.0.1:8765
```

The upload and download checks cover native prose, English and German scans, mixed text and images, a sideways scan, a folio-only text layer, and a wide introduction followed by two columns. Five AMD64 packages and the emulated ARM64 mixed-book package passed EPUBCheck 5.3.0. The English scan's first page had a 1.02% character error rate in the AMD64 container.

## Technical illustrations

The [reference annotations](figures/reference.json) cover 33 pages and 24 reference illustrations. Copy the four matching local edition PDFs into `books/` and set up PP-DocLayout-S. The sample file `figures/captionless.pdf` is a synthetic illustration control.

```text
python -m tests.quality.figure_crops --split all --crop-model models/PP-DocLayout-S
```

All 24 illustrations passed with and without explicit book profiles. For a package-level audit, save each full EPUB as `<book-id>.epub` and its review report as `<book-id>.json` in the same directory. The IDs are in the reference annotations. Run:

```text
python -m tests.quality.epub_figures output/quality-audit
```

## Queue and platform results

The Windows batch contained a three-page text PDF, a two-page Tesseract scan, and a 12-page technical extract with PP-DocLayout-S. Peak RSS sums the process tree and can count shared memory more than once.

| Workers | Batch time | Peak RSS | Sampled CPU time |
| ---: | ---: | ---: | ---: |
| 1 | 12.39 s | 442 MiB | 12.19 s |
| 2 | 6.58 s | 785 MiB | 12.47 s |

The Docker AMD64 tests verified container recreation, backup and restore, and the loopback binding. ARM64 startup and mixed-PDF conversion passed under emulation. See [the roadmap](../../PLAN.md) for physical-device checks.

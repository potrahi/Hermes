# Additional PDF benchmarks

These baselines were generated with Hermes at commit `33ba643`, before adding code and link reconstruction. The PDFs and generated reports are local files. Page numbers are 1-based PDF positions.

| Book | Pages | Pages with extractable text | Outline entries | Sample |
| --- | ---: | ---: | ---: | --- |
| Fundamentals of Data Engineering | 445 | 436 | 373 | Chapter 2, pages 58–95 |
| Building the Data Warehouse | 435 | 424 | 0 | Chapter 1, pages 24–53 |

Both PDFs are untagged. Pages without extracted text need visual classification before making an OCR decision.

## Fundamentals of Data Engineering

The PDF uses Antenna House and Minion Pro, similar to DDIA. The baseline recognized the chapter opener on page 58, section headings, and captions on page 60. Its prose and heading rules carried over from the original two benchmarks. The bullet list on page 58 exposes a gap: some bullet glyphs are emitted on either side of the list text in the reconstructed preview. Diagrams on page 60 remain candidates for figure extraction.

Generated files live under `output/fundamentals-baseline-*`. Use page 58 for the five-item list, page 60 for a prose reference to a caption below it, and the image and caption on pages 59–60 for the figure milestone.

## Building the Data Warehouse

The PDF has a usable native text layer and a printed contents section. It has zero PDF outline entries, and Poppler reports bad annotation destinations when extracting its text. The baseline recovers ordinary prose and visual section headings such as the one on page 32. On page 24 it emits two separate heading blocks for the chapter title and places the drop cap inside the first sentence. The caption convention `Figure 1.1` on page 25 is also a useful benchmark for captions and cross-references.

Generated files live under `output/inmon-baseline-*`. Use this sample to track bookmark-independent navigation, multi-line headings, accurate drop caps, and support for a second caption convention.

## Follow-up after code and link reconstruction

- Fundamentals page 58 now reconstructs a five-item list with one marker per item. The preview resolves the annotated section link on page 68 to its heading on page 64.
- Inmon page 24 now has a single chapter heading and its drop cap is joined to the opening paragraph. The sample still has no PDF link targets that Hermes can resolve. Its printed contents and dot-numbered captions remain inputs for broader navigation and figure recovery.
- Courier text inside Inmon diagrams exposed a code false positive. Monospace rows require code-like syntax before the preview promotes them to copyable code. Other monospace content stays available for review.

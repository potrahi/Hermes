# Hermes roadmap

Hermes converts PDF books to reflowable EPUB 3.3 for Apple Books. The app and its documentation use English. The upload workflow runs locally, with shared conversion rules and optional user-saved corrections.

| Step | Status | Result |
| --- | --- | --- |
| 01–13 | Complete | Source inspection, reflow, chapters, links, notes, tables, figures, equations, EPUB export, browser jobs, and batch crop review. |
| 14 | Device check pending | Open representative full-book EPUBs on an iPhone and check navigation, font size, code copying, tables, figures, and equations. The initial sample EPUBs already opened successfully. |
| 15 | Automated checks passed | Automatic illustration detection and insertion. All 24 technical reference illustrations pass. |
| 16–17 | Automated checks passed | Local OCR for scanned and mixed PDFs, plus prose, illustrated-book, and multicolumn checks. Confirm text search, resizing, and image fallback in Apple Books. |
| 18 | Complete | Configurable one- or two-worker queue. Verified independent failures, concurrent corrections, and restart behavior. |
| 19 | Physical Pi check pending | Docker Compose, persistent data, backup and restore, and mixed-PDF conversion on emulated ARM64 passed. On a physical Raspberry Pi, record the model, RAM, OS, storage, and conversion time, peak memory, and disk usage. Check availability of the optional crop-model runtime separately. |

The [conversion checks](tests/quality/README.md) describe the fixtures, acceptance measurements, and commands. The [README](README.md) covers native and Docker setup.

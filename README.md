# Hermes

Convert technical PDFs to reflowable EPUBs for Apple Books. Hermes runs locally in your browser.

## Quick start

Install [Python 3.11 or later](https://www.python.org/downloads/). Use CPython 3.11–3.13 for automatic figure cropping. On Windows, add Python to PATH when installing it. Open a terminal in the cloned repository.

- **Windows.** Setup downloads a verified Poppler build if the tools are missing. [Poppler for Windows release](https://github.com/oschwartz10612/poppler-windows/releases/tag/v26.09.0-0)
- **macOS.** Install Poppler with `brew install poppler`. [Homebrew Poppler package](https://formulae.brew.sh/formula/poppler)
- **Linux.** Install Poppler so `pdfinfo`, `pdftohtml`, and `pdftoppm` are on PATH. On Debian or Ubuntu, use `sudo apt install python3-venv poppler-utils`. [Debian Poppler package](https://packages.debian.org/stable/utils/poppler-utils)

Run `setup` once. Run `serve` whenever you want to open Hermes. Use `python3` if that is how your terminal names Python.

```text
python scripts/project.py setup
python scripts/project.py serve
```

Setup creates `.venv` and downloads the English dictionary used to repair word breaks. It also installs the local crop model on supported platforms (Windows x64, Linux x64 with glibc, and Apple Silicon). Downloads require internet access. Basic conversion works on Intel Macs and other platforms with Python and Poppler. Add `--skip-crop-model` to `setup` for a smaller first installation. [CMU Pronouncing Dictionary](https://github.com/cmusphinx/cmudict) · [PaddlePaddle release files](https://pypi.org/project/paddlepaddle/3.3.0/#files)

Open [Hermes](http://127.0.0.1:8765/). Keep the terminal open and press Ctrl+C there to stop the server. Hermes runs without Node.js, npm, or Calibre.

## Convert and manage books

1. Choose or drop a PDF and select **Convert to EPUB**. Download the EPUB when the job is ready, then open it in Apple Books.
2. Use **Review crops** to fix unresolved figure and table crops. Draw each correction, then select **Apply drafts and rebuild EPUB** once. Use **Review layout** to compare flagged blocks with the PDF and mark them reviewed. Ambiguous line-end hyphens are recorded in the downloadable review report.
3. To free disk space, select an entry in **Recent conversions**, click **Delete conversion**, and confirm. This removes its EPUB, reports, and unsubmitted crop drafts. Hermes keeps saved book corrections and retains an uploaded PDF while another conversion still uses it. You can delete an active job after it finishes.

Jobs are stored in `output/web-jobs/`, and saved book corrections in `output/web-jobs/book-profiles/`. Back up that profiles directory if you want to take your saved corrections to another installation. Hermes can reuse them when you upload the same PDF.

## Troubleshooting

- If setup or startup fails, read the error in the terminal. Server details are written to `output/web-jobs/server.log`.
- If port 8765 is already in use, open the existing Hermes window or add `--port 8766` to the launch command and open that port.
- If a conversion fails, use **Download diagnostic log** in its result. Choose **Retry conversion** for a failed or interrupted job.

See [PLAN.md](PLAN.md) and [BENCHMARKS.md](BENCHMARKS.md) for the development plan and validation history.

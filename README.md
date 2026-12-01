# Hermes

Convert PDF books to reflowable EPUBs for Apple Books. Hermes runs locally in your browser.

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

The default conversion uses the same layout rules for every book. Open **Conversion options** to set the scan language and, when the layout model is installed, choose how to find artwork. Open **More actions** for review, reports, and deletion. **Recent conversions** opens the saved history. To apply a custom profile explicitly, use `--profile` on the CLI or start the browser server with `--profiles-dir`. The CLI equivalent of **PDF geometry only** is `--geometry-only` on a full export.

## Scanned books

Install [Tesseract](https://tesseract-ocr.github.io/tessdoc/Installation.html) and the language data for your books. On Windows, use an installer linked by the Tesseract project and add it to PATH if installed outside the default location. Run Hermes setup again to add Russian data under `tools/tessdata/` if the Tesseract installation lacks it. On macOS, use `brew install tesseract` and `brew install tesseract-lang` for additional languages. On Debian or Ubuntu, use `sudo apt install tesseract-ocr tesseract-ocr-eng tesseract-ocr-rus`.

Hermes checks pages without extractable text and scans whose only native text is a page number when PDFium is available. It reflows readable OCR paragraphs and keeps a page image when recognition is unavailable or inconclusive. In **Conversion options**, use a code such as `eng`, `rus`, or `eng+rus`. An empty field disables automatic OCR. The CLI equivalents are `--ocr-language rus` and `--no-ocr`. Existing per-book OCR profiles still take precedence. After installing missing language data, restart Hermes and use **Retry OCR** to reuse the uploaded PDF.

## Parallel conversions

The server runs one conversion at a time by default. To run up to two, start it with:

```text
python scripts/project.py serve --workers 2
```

Each running book can use its own crop model and OCR subprocess. Use one worker on a small device. See [the queue measurements](tests/quality/README.md#queue-and-platform-results).

## Docker and Raspberry Pi

Install Docker Engine and its Compose plugin. On a Pi, use 64-bit Raspberry Pi OS and follow Docker's Debian ARM64 instructions. From the cloned repository:

```sh
docker compose up --build -d
```

Open [Hermes](http://127.0.0.1:8765/) on the Docker host. From another computer, open an SSH tunnel to the Pi and keep it open while using the browser:

```sh
ssh -N -L 8765:127.0.0.1:8765 your-user@your-pi
```

The app publishes only the host's loopback port and uses one Hermes service. If 8765 is already in use, set `HERMES_PORT=18765` in the Compose `.env` file and use that port in the browser and at both ends of the SSH tunnel. The image includes English and Russian OCR. Set `HERMES_OCR_LANGUAGES="eng rus deu"` in `.env` and rebuild to add German. Set `HERMES_WORKERS=2` to opt into two workers.

The container includes basic figure recovery from PDF geometry and manual crop review. PP-DocLayout-S remains optional in the native setup. The container has been tested on AMD64 and ARM64 under emulation. Physical Raspberry Pi measurements are pending.

- Use `docker compose logs -f hermes` for startup logs and `docker compose stop` to stop the service. Saved jobs and profiles live in the `hermes-data` volume.
- To back up data, stop Hermes and copy `/data` with `docker compose cp hermes:/data/. ./hermes-backup`. For a restore, copy that backup into a fresh volume and make its files writable by the container's user, UID and GID `10001`. Start Hermes and check jobs and downloads before retiring the previous volume.
- To rebuild after an update, pull the desired Git revision and run `docker compose up --build -d` again with the same Compose project name.

[Docker Engine for Raspberry Pi](https://docs.docker.com/engine/install/raspberry-pi-os/) · [Docker Compose plugin](https://docs.docker.com/compose/install/linux/)

## Troubleshooting

- If setup or startup fails, read the error in the terminal. Server details are written to `output/web-jobs/server.log`.
- If port 8765 is already in use, open the existing Hermes window or add `--port 8766` to the launch command and open that port.
- If a conversion fails, use **Download diagnostic log** in its result. Choose **Retry conversion** for a failed or interrupted job.

## Project layout

- `hermes/` contains the converter and browser app.
- `scripts/project.py` sets up and launches the native app.
- `tests/` contains unit tests and [optional conversion checks](tests/quality/README.md). These files stay outside the Docker image.

See [PLAN.md](PLAN.md) for the remaining device checks.

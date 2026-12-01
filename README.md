# Hermes

Convert technical PDFs to reflowable EPUBs for Apple Books. Hermes runs locally in your browser.

## Quick start on Windows

Install [64-bit Python 3.13](https://www.python.org/downloads/windows/) and choose **Add python.exe to PATH** in the installer. Open PowerShell in the cloned repository.

Set up the project once. This creates a Python environment, installs Poppler, and downloads the local model for automatic figure crops. The first run needs an internet connection.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup.ps1
```

Add `-SkipCropModel` to set up basic conversion without automatic figure cropping. If Python is outside PATH, add `-Python "C:\path\to\python.exe"`. The Poppler build is pinned and checked against its published SHA-256. [Poppler for Windows release](https://github.com/oschwartz10612/poppler-windows/releases/tag/v26.09.0-0)

Start Hermes whenever you need it.

```powershell
.\.venv\Scripts\python.exe -m hermes serve
```

Open [Hermes](http://127.0.0.1:8765/). Keep PowerShell open and press Ctrl+C there to stop the server. The browser interface uses plain HTML, CSS, and JavaScript. Hermes runs without Node.js, npm, or Calibre.

## Convert and manage books

1. Choose or drop a PDF and select **Convert to EPUB**. Download the EPUB when the job is ready, then open it in Apple Books.
2. Use **Review crops** to fix unresolved crops. Draw each correction, then select **Apply drafts and rebuild EPUB** once. Use **Review layout** to compare flagged blocks with the PDF and mark them reviewed.
3. To free disk space, select an entry in **Recent conversions**, click **Delete conversion**, and confirm. This removes its EPUB, reports, and unsubmitted crop drafts. Hermes keeps saved book corrections and retains an uploaded PDF while another conversion still uses it. You can delete an active job after it finishes.

Jobs are stored in `output/web-jobs/`, and saved book corrections in `output/web-jobs/book-profiles/`. Back up that profiles directory if you want to take your saved corrections to another installation. Hermes can reuse them when you upload the same PDF.

## Troubleshooting

- If setup or startup fails, read the error in PowerShell. Server details are written to `output/web-jobs/server.log`.
- If port 8765 is already in use, open the existing Hermes window or add `--port 8766` to the launch command and open that port.
- If a conversion fails, use **Download diagnostic log** in its result. Choose **Retry conversion** for a failed or interrupted job.

Run `.\.venv\Scripts\python.exe -m hermes --help` for CLI commands. See [PLAN.md](PLAN.md) and [BENCHMARKS.md](BENCHMARKS.md) for the development plan and validation history.

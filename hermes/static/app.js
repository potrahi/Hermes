"use strict";

const byId = (id) => document.getElementById(id);
const form = byId("convert-form");
const input = byId("source-file");
const dropZone = byId("drop-zone");
const submit = byId("submit");
const retry = byId("retry");
const deleteConversion = byId("delete-conversion");
const historyList = byId("jobs");
const epubDownload = byId("download-epub");
const scanLanguage = byId("ocr-language");
const params = new URLSearchParams(location.search);
const historyView = params.get("view") === "history";
const labels = {
  queued: "Queued",
  running: "In progress",
  completed: "Ready",
  failed: "Failed",
  interrupted: "Interrupted",
  deleting: "Deletion pending",
};

let selectedFile = null;
let selectedJob = historyView ? params.get("job") : null;
let jobs = [];
let ready = false;
let uploading = false;
let retrying = false;
let deleting = false;
let activeRefresh = 0;
let timer;
let renderedHistory = "";

function showMessage(id, value) {
  const element = byId(id);
  if (element.textContent !== value) element.textContent = value;
  element.hidden = !value;
}

function selectFile(file) {
  selectedFile = file && file.name.toLowerCase().endsWith(".pdf") ? file : null;
  const size = (selectedFile?.size ?? 0) / 1024;
  byId("file-label").textContent = selectedFile ? selectedFile.name : "Choose a PDF";
  byId("file-hint").textContent = selectedFile
    ? `${size >= 1024 ? `${(size / 1024).toFixed(1)} MB` : `${Math.ceil(size)} KB`} · choose another file`
    : "or drop one here";
  showMessage("upload-error", file && !selectedFile ? "Choose a file with a .pdf extension." : "");
  submit.disabled = !selectedFile || uploading || !ready;
}

async function request(path, options) {
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "The request could not be completed.");
  return data;
}

function renderResult(job) {
  byId("job-area").hidden = !job;
  byId("job-result").hidden = !job;
  if (historyView) document.dispatchEvent(new CustomEvent("hermes:selection", { detail: job?.id ?? null }));
  if (!job) return;
  byId("job-name").textContent = job.filename;
  byId("job-revision").hidden = !job.revised_from;
  showMessage("job-stage", job.status === "running" ? `${job.stage} · ${job.percent}%` : job.stage);
  const progress = byId("job-progress");
  progress.value = job.percent;
  progress.hidden = !["queued", "running"].includes(job.status);
  showMessage("job-error", job.error || "");
  showMessage("crop-warning", job.crop_error ? "Some illustrations may need a crop check." : "");
  const incompleteOcr = job.status === "completed" && Boolean(job.ocr_error);
  showMessage("ocr-warning", incompleteOcr
    ? "OCR could not finish. The EPUB includes images for the affected pages. See the diagnostic log for details."
    : "");
  const diagnosticLog = byId("diagnostic-log");
  diagnosticLog.hidden = !job.diagnostic_log;
  if (job.diagnostic_log) diagnosticLog.href = job.diagnostic_log;
  retry.hidden = !incompleteOcr && !["failed", "interrupted"].includes(job.status);
  retry.textContent = incompleteOcr ? "Retry OCR" : "Retry conversion";
  retry.disabled = retrying;
  deleteConversion.hidden = ["queued", "running"].includes(job.status);
  deleteConversion.disabled = deleting;
  byId("job-actions").hidden = !historyView || ["queued", "running"].includes(job.status);
  byId("open-review").hidden = !job.downloads;
  byId("open-layout-review").hidden = !job.downloads;
  epubDownload.hidden = !job.downloads;
  if (job.downloads) epubDownload.href = job.downloads.epub;
  else epubDownload.removeAttribute("href");
  const viewJob = byId("view-job");
  viewJob.hidden = historyView || ["queued", "running"].includes(job.status);
  viewJob.href = `/?view=history&job=${encodeURIComponent(job.id)}`;
}

function renderJobs() {
  const job = jobs.find((item) => item.id === selectedJob)
    || (historyView ? jobs[0] : jobs.find((item) => ["queued", "running"].includes(item.status)));
  selectedJob = job?.id ?? null;
  renderResult(job);
  if (!historyView) return;
  const historyKey = JSON.stringify([selectedJob, jobs.map(({ id, filename, status, revised_from }) => (
    [id, filename, status, revised_from]
  ))]);
  if (renderedHistory === historyKey) return;
  renderedHistory = historyKey;
  byId("empty-history").hidden = jobs.length > 0;
  const focused = document.activeElement?.dataset.jobId;
  const items = jobs.map((entry) => {
    const item = document.createElement("li");
    const button = document.createElement("button");
    button.className = "job-button";
    button.type = "button";
    button.dataset.jobId = entry.id;
    button.setAttribute("aria-current", String(entry.id === selectedJob));
    const name = document.createElement("span");
    name.textContent = entry.filename;
    const status = document.createElement("span");
    status.textContent = [labels[entry.status] || entry.status, entry.revised_from && "revision"].filter(Boolean).join(" · ");
    button.append(name, status);
    item.append(button);
    return item;
  });
  historyList.replaceChildren(...items);
  if (focused) historyList.querySelector(`[data-job-id="${CSS.escape(focused)}"]`)?.focus({ preventScroll: true });
}

function updateScanLanguages(languages) {
  const key = languages.join(" ");
  if (scanLanguage.dataset.languages === key) return;
  const previous = scanLanguage.value;
  const names = new Intl.DisplayNames(["en"], { type: "language", fallback: "none" });
  const options = languages.map((code) => {
    let label;
    try { label = names.of(code.replaceAll("_", "-")); } catch { label = null; }
    return new Option(label || code, code);
  });
  scanLanguage.replaceChildren(...options, new Option("Keep scans as images", ""));
  scanLanguage.value = scanLanguage.dataset.languages !== undefined && (previous === "" || languages.includes(previous))
    ? previous : languages.includes("eng") ? "eng" : languages[0] || "";
  scanLanguage.dataset.languages = key;
  scanLanguage.disabled = !languages.length;
}

function trackJob(job) {
  selectJob(job.id);
  jobs = [job, ...jobs];
  renderJobs();
}

function selectJob(id) {
  selectedJob = id;
  if (!historyView) return;
  params.set("job", id);
  window.history.replaceState(null, "", `/?${params}`);
}

async function refresh() {
  clearTimeout(timer);
  const number = ++activeRefresh;
  try {
    const response = await request("/api/jobs");
    if (number !== activeRefresh) return;
    jobs = response.jobs;
    byId("artwork-settings").hidden = !response.has_layout_model;
    updateScanLanguages(response.ocr_languages || []);
    ready = true;
    submit.disabled = !selectedFile || uploading;
    renderJobs();
    showMessage("connection-error", "");
    if (jobs.some((job) => ["queued", "running"].includes(job.status))) {
      timer = setTimeout(refresh, 1200);
    }
  } catch {
    if (number !== activeRefresh) return;
    ready = false;
    submit.disabled = true;
    showMessage("connection-error", "Connection lost. Hermes will reconnect when the local server is running.");
    timer = setTimeout(refresh, 2400);
  }
}

input.addEventListener("change", () => selectFile(input.files[0]));
dropZone.addEventListener("dragover", (event) => {
  event.preventDefault();
  dropZone.classList.add("is-over");
});
dropZone.addEventListener("dragleave", () => dropZone.classList.remove("is-over"));
dropZone.addEventListener("drop", (event) => {
  event.preventDefault();
  dropZone.classList.remove("is-over");
  input.value = "";
  if (event.dataTransfer.files.length !== 1) {
    selectFile(null);
    showMessage("upload-error", "Choose one PDF per conversion.");
    return;
  }
  selectFile(event.dataTransfer.files[0]);
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!selectedFile || uploading || !ready) return;
  const file = selectedFile;
  uploading = true;
  submit.disabled = true;
  submit.textContent = "Uploading PDF…";
  showMessage("upload-error", "");
  try {
    const job = await request("/api/jobs", {
      method: "POST",
      headers: {
        "Content-Type": "application/pdf",
        "X-Filename": encodeURIComponent(file.name),
        "X-OCR-Language": scanLanguage.value,
        "X-Artwork-Detection": byId("artwork-settings").hidden ? "auto" : byId("artwork-detection").value,
      },
      body: file,
    });
    trackJob(job);
    if (selectedFile === file) {
      input.value = "";
      selectFile(null);
    }
    await refresh();
  } catch (error) {
    showMessage("upload-error", error.message);
  } finally {
    uploading = false;
    submit.textContent = "Convert to EPUB";
    submit.disabled = !selectedFile || !ready;
  }
});

historyList.addEventListener("click", (event) => {
  const button = event.target.closest("[data-job-id]");
  if (!button) return;
  showMessage("delete-error", "");
  selectJob(button.dataset.jobId);
  renderJobs();
});

retry.addEventListener("click", async () => {
  if (!selectedJob || retrying) return;
  retrying = true;
  retry.disabled = true;
  try {
    await request(`/api/jobs/${selectedJob}/retry`, { method: "POST" });
    await refresh();
  } catch (error) {
    showMessage("job-error", error.message);
  } finally {
    retrying = false;
    retry.disabled = false;
  }
});

deleteConversion.addEventListener("click", async () => {
  const job = jobs.find((entry) => entry.id === selectedJob);
  if (!job || deleting) return;
  if (!window.confirm(`Delete this conversion of "${job.filename}"? The EPUB, reports, and any unsubmitted crop drafts will be lost. Saved book corrections are kept.`)) return;
  deleting = true;
  deleteConversion.disabled = true;
  showMessage("delete-error", "");
  try {
    await request(`/api/jobs/${job.id}`, { method: "DELETE" });
    document.dispatchEvent(new CustomEvent("hermes:deleted", { detail: job.id }));
    jobs = jobs.filter((entry) => entry.id !== job.id);
    renderJobs();
    await refresh();
  } catch (error) {
    showMessage("delete-error", error.message);
    await refresh();
  } finally {
    deleting = false;
    deleteConversion.disabled = false;
  }
});

byId("workspace").classList.toggle("history-workspace", historyView);
byId("convert-panel").hidden = historyView;
byId("history-panel").hidden = !historyView;
byId("page-title").textContent = historyView ? "Conversion history" : "Convert PDF to EPUB";
byId(historyView ? "history-link" : "convert-link").setAttribute("aria-current", "page");
refresh();

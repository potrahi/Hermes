FROM python:3.13-slim-trixie

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
ARG OCR_LANGUAGES="eng"
RUN set -eu; \
    apt-get update; \
    set -- poppler-utils tesseract-ocr; \
    for language in ${OCR_LANGUAGES}; do set -- "$@" "tesseract-ocr-${language}"; done; \
    apt-get install -y --no-install-recommends "$@"; \
    rm -rf /var/lib/apt/lists/*; \
    groupadd --system --gid 10001 hermes; \
    useradd --system --uid 10001 --gid hermes --no-create-home hermes; \
    install -d -o hermes -g hermes /data

WORKDIR /app
COPY scripts/project.py scripts/project.py
RUN python -m pip install --no-cache-dir --only-binary=:all: --no-deps pypdfium2==5.15.2 Pillow==13.0.0 \
    && python scripts/project.py setup --skip-crop-model
COPY hermes/ hermes/
COPY benchmarks/profiles/ benchmarks/profiles/
COPY benchmarks/regions/ benchmarks/regions/
COPY benchmarks/verified-pages.json benchmarks/verified-pages.json

USER hermes
EXPOSE 8765
HEALTHCHECK --interval=30s --timeout=25s --start-period=60s \
  CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8765/', timeout=3).close()"]
ENTRYPOINT ["python", "-m", "hermes", "serve", "--bind", "0.0.0.0", "--jobs-dir", "/data"]

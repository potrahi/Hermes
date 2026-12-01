"""Set up and run Hermes using the same commands on Windows and POSIX."""

import argparse
import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import venv
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
WINDOWS = sys.platform == "win32"
ENVIRONMENT = ROOT / ".venv"
PYTHON = ENVIRONMENT / ("Scripts/python.exe" if WINDOWS else "bin/python")
POPPLER = ROOT / "tools" / "poppler"
POPPLER_PROGRAMS = ("pdfinfo", "pdftohtml", "pdftoppm")
POPPLER_RELEASE = "26.09.0-0"
POPPLER_SHA256 = "7a6f256a0ddf7536182246a5733331bf4677cbcc34f4663774947ad34556c8d0"
MODEL = ROOT / "models" / "PP-DocLayout-S"
MODEL_REVISION = "8ac289e66575bb9bba6e15c53719d8b15cc9b3b2"
MODEL_HASHES = {
    "inference.json": "ac09e931895d4c442e5379ab3b7e9b583baf288e816ab7675ca519da9eb2a9d7",
    "inference.pdiparams": "491c3382d84ca04d2033afbee0c105942ed82fea392bb4a19170646adebe088a",
    "inference.yml": "6f690098c438214c67822239a568f0bc2bbe97a8f02fba93e492d4f2c47523c3",
}
DICTIONARY = ROOT / "models" / "cmudict"
DICTIONARY_REVISION = "74790861f652b15e4ac49015a90074ad62a27690"
DICTIONARY_HASHES = {
    "cmudict.dict": "81917843c7f44ce2b094ac63873c2c7a4cf802040792c455ba3ca406891c3d22",
    "LICENSE": "bd4ce8e44170a5f9f481310ca85c51de3c4f851a65e679b40e603b143bd3542a",
}
TESSDATA = ROOT / "tools" / "tessdata"
RUSSIAN_OCR_HASHES = {
    "rus.traineddata": "e16e5e036cce1d9ec2b00063cf8b54472625b9e14d893a169e2b0dedeb4df225",
}


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def download(url, destination, expected_hash):
    print(f"Downloading {url.rsplit('/', 1)[-1]}...", flush=True)
    with urlopen(url, timeout=60) as response, destination.open("wb") as stream:
        shutil.copyfileobj(response, stream)
    if sha256(destination) != expected_hash:
        raise ValueError(f"{destination.name} failed its SHA-256 check.")


def ensure_poppler():
    local_bin = POPPLER / "Library" / "bin"
    if WINDOWS and all((local_bin / f"{name}.exe").is_file() for name in POPPLER_PROGRAMS):
        return
    programs = [shutil.which(name) for name in POPPLER_PROGRAMS]
    if all(programs) and len({Path(path).parent for path in programs}) == 1:
        return
    if not WINDOWS:
        hint = "brew install poppler" if sys.platform == "darwin" else "sudo apt install poppler-utils (Debian/Ubuntu)"
        raise ValueError(f"Poppler utilities must be on PATH in the same directory. Install Poppler with {hint}.")
    POPPLER.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=POPPLER.parent) as folder:
        staging = Path(folder)
        archive = staging / "poppler.zip"
        url = f"https://github.com/oschwartz10612/poppler-windows/releases/download/v{POPPLER_RELEASE}"
        download(f"{url}/Release-{POPPLER_RELEASE}.zip", archive, POPPLER_SHA256)
        with ZipFile(archive) as package:
            package.extractall(staging)
        payload = staging / f"poppler-{POPPLER_RELEASE.rsplit('-', 1)[0]}"
        if not all((payload / "Library" / "bin" / f"{name}.exe").is_file() for name in POPPLER_PROGRAMS):
            raise ValueError("The Poppler archive is missing required executables.")
        if POPPLER.exists():
            shutil.copytree(payload, POPPLER, dirs_exist_ok=True)
        else:
            payload.rename(POPPLER)


def install_crop_model():
    pip = subprocess.run([str(PYTHON), "-m", "pip", "--version"], capture_output=True)
    if pip.returncode:
        try:
            subprocess.run([str(PYTHON), "-m", "ensurepip", "--upgrade"], check=True)
        except subprocess.CalledProcessError as error:
            raise ValueError("Could not install pip in .venv. On Debian/Ubuntu, install python3-venv and rerun setup.") from error
    subprocess.run(
        [str(PYTHON), "-m", "pip", "--isolated", "install", "--index-url", "https://pypi.org/simple",
         "-r", str(ROOT / "requirements-crop.txt")],
        cwd=ROOT, check=True,
    )
    install_files(MODEL, f"https://huggingface.co/PaddlePaddle/PP-DocLayout-S/resolve/{MODEL_REVISION}", MODEL_HASHES)


def install_files(directory, url, hashes):
    directory.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=directory.parent) as folder:
        staging = Path(folder)
        for name, expected in hashes.items():
            target = directory / name
            if target.is_file() and sha256(target) == expected:
                continue
            download(f"{url}/{name}", staging / name, expected)
        directory.mkdir(exist_ok=True)
        for draft in staging.iterdir():
            draft.replace(directory / draft.name)


def crop_supported(python_info):
    platform_name, machine, implementation, version, libc = python_info.split()
    arch = "x86_64" if machine.lower() == "amd64" else machine.lower()
    wheels = {("win32", "x86_64"), ("linux", "x86_64"), ("darwin", "arm64")}
    return (platform_name, arch) in wheels and implementation == "CPython" and version in ("3.11", "3.12", "3.13") and (
        platform_name != "linux" or libc == "glibc"
    )


def install_dictionary():
    install_files(DICTIONARY, f"https://raw.githubusercontent.com/cmusphinx/cmudict/{DICTIONARY_REVISION}",
                  DICTIONARY_HASHES)


def install_russian_ocr():
    if not WINDOWS or os.environ.get("TESSDATA_PREFIX"):
        return
    installed = shutil.which("tesseract")
    candidates = [ROOT / "tools/tesseract/tesseract.exe",
                  Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tesseract-OCR/tesseract.exe"]
    engine = Path(installed) if installed else next((path for path in candidates if path.is_file()), None)
    if engine is None:
        return
    source = engine.parent / "tessdata"
    if not source.is_dir() or (source / "rus.traineddata").is_file() and not TESSDATA.is_dir():
        return
    TESSDATA.mkdir(parents=True, exist_ok=True)
    for data in source.glob("*.traineddata"):
        destination = TESSDATA / data.name
        if not destination.exists():
            shutil.copyfile(data, destination)
    install_files(TESSDATA, "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/4.1.0",
                  RUSSIAN_OCR_HASHES)


def setup(skip_crop_model, *, model_only=False):
    if not model_only:
        ensure_poppler()
        install_dictionary()
        install_russian_ocr()
    if not PYTHON.is_file():
        venv.EnvBuilder().create(ENVIRONMENT)
    if not skip_crop_model:
        probe = ("import platform,sys; print(sys.platform,platform.machine(),platform.python_implementation(),"
                 "f'{sys.version_info.major}.{sys.version_info.minor}',platform.libc_ver()[0] or '-')")
        python_info = subprocess.check_output([str(PYTHON), "-c", probe], text=True)
        if crop_supported(python_info):
            install_crop_model()
        else:
            print("No pinned crop-model wheel for this Python and platform. Basic conversion is available.", flush=True)
    print("Hermes is ready. Run python scripts/project.py serve")


def main(argv):
    if sys.version_info < (3, 11):
        raise ValueError("Hermes requires Python 3.11 or later.")
    if argv[:1] == ["serve"]:
        if not PYTHON.is_file():
            raise ValueError("Run python scripts/project.py setup first.")
        command = [str(PYTHON), "-m", "hermes", "serve", *argv[1:]]
        if not WINDOWS:
            os.chdir(ROOT)
            os.execv(PYTHON, command)
        return subprocess.call(command, cwd=ROOT)
    parser = argparse.ArgumentParser(description=__doc__, usage="%(prog)s {setup,serve,model} [options]")
    parser.add_argument("command", choices=("setup", "model"))
    parser.add_argument("--skip-crop-model", action="store_true", help="set up basic conversion only")
    args = parser.parse_args(argv)
    setup(args.skip_crop_model, model_only=args.command == "model")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        sys.exit(130)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"Hermes: {error}", file=sys.stderr)
        sys.exit(1)

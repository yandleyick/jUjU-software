"""Fetch one release file after checking the published SHA-256 digest."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent
FILES = {"onnx": "FPSSynthNetv5_2x_fp16.onnx", "torch": "model.safetensors"}
BASE = "https://yandleyick.com/FPSSynthNetv5/downloads/"


def digest(p):
    h = hashlib.sha256()
    with p.open("rb") as reader:
        for block in iter(lambda: reader.read(1048576), b""):
            h.update(block)
    return h.hexdigest()


def fetch(fmt="onnx"):
    checks = dict(line.split()[::-1] for line in (ROOT / "SHA256SUMS").read_text().splitlines() if line)
    dst = ROOT / FILES[fmt]
    if dst.exists():
        if digest(dst) == checks[dst.name]:
            return dst
        raise ValueError(f"Existing file differs from the release. Move it first: {dst}")
    with NamedTemporaryFile(dir=ROOT, delete=False) as temp:
        tmp = Path(temp.name)
    try:
        with urlopen(BASE + dst.name, timeout=120) as src, tmp.open("wb") as out:
            shutil.copyfileobj(src, out, 1024 * 1024)
        if digest(tmp) != checks[dst.name]:
            raise IOError(f"Download failed integrity check for {dst.name}")
        os.link(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)
    return dst


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("format", choices=list(FILES), nargs="?", default="onnx")
    print(fetch(parser.parse_args().format))


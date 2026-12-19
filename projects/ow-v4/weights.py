"""Reassemble the two release files from Git and check their original digests."""
import argparse
import hashlib
import os
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
EMA = "owvsr_v4_ultra_25m_best_ema.pth"
ONNX = "OWVSR_v4_Ultra_25M_fp16.onnx"
DIGESTS = {
    EMA: "5a3e9b2d3e75ec5188880fe95674ed384001dce374d29219306095c82c1d9bb0",
    ONNX: "602719f3f7e1bed7e7d6df3d8138eec25c9f6a190ccce350948641e8e2542ebc",
}


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def assemble(name=EMA, directory=ROOT / "models"):
    """Return a verified local file. No network access or Git LFS required."""
    expected = DIGESTS[name]
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / name
    if target.exists():
        if digest(target) != expected:
            raise ValueError(f"Unexpected contents at {target}. Move the file aside and retry.")
        return target

    parts = sorted((ROOT / "weights" / name).glob("part-*"))
    if len(parts) != 9:
        raise ValueError(f"Missing parts for {name}. Check that the full weights folder was cloned.")
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as out:
        tmp = Path(out.name)
        try:
            for part in parts:
                out.write(part.read_bytes())
            out.close()
            if digest(tmp) != expected:
                raise ValueError(f"SHA-256 mismatch for {name}. Check the parts in Git.")
            os.replace(tmp, target)
        finally:
            out.close()
            tmp.unlink(missing_ok=True)
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "models")
    options = parser.parse_args()
    for filename in DIGESTS:
        print(DIGESTS[filename], assemble(filename, options.out))

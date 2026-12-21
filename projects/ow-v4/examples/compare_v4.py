"""Compare the released OW-Synth V4 ONNX model with bicubic on a short RGB sequence."""
import argparse
import hashlib
import io
import json
import math
from pathlib import Path
import platform
import sys

import numpy as np
import onnxruntime as ort
import PIL
from PIL import Image, features

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from weights import ONNX, assemble, digest  # The parent project's verified model loader.


def hud(t):
    # Original 3 x 5 bitmaps. Each digit row is three bits, most significant first.
    glyphs = {"0": (7, 5, 5, 5, 7), "1": (2, 6, 2, 2, 7), "4": (5, 5, 7, 1, 1),
              "8": (7, 5, 7, 5, 7), "/": (1, 1, 2, 4, 4)}
    label = np.zeros((5, 27), dtype=bool)
    for col, char in enumerate("084/100"):
        label[:, 4 * col:4 * col + 3] = np.array(glyphs[char])[:, None] & [4, 2, 1]
    frame = np.full((128, 128, 3), (22, 32, 48), dtype="uint8")
    x = 46 + t
    frame[53:58, x:x + 27][label] = 255
    frame[64:74, x - 13:x + 41][np.repeat(np.repeat(label, 2, 0), 2, 1)] = (90, 218, 212)
    return frame


def reference(t, folder, use_hud):
    if folder is not None:
        path = folder / f"frame{t:02}.png"
        with Image.open(path) as image:
            if image.format != "PNG" or image.size != (128, 128) or image.mode != "RGB":
                raise ValueError(f"Expected a 128 x 128 RGB PNG at {path}")
            return np.array(image)
    if use_hud:
        return hud(t)

    # A sliding grid, a moving target, and a stationary one-pixel cross.
    y, x = np.indices((128, 128))
    u = x + 3 * t
    rgb = np.stack((32 + u % 96, 32 + y, 60 + (u + y) % 112), axis=-1).astype("uint8")
    rgb[(u % 19 == 0) | ((y - u) % 29 == 0)] = (128, 160, 192)
    r2 = (x - 36 - 7 * t) ** 2 + (y - 56 - 2 * t) ** 2
    rgb[r2 <= 17 ** 2] = (231, 89, 48)
    rgb[r2 <= 13 ** 2] = (58, 31, 52)
    rgb[((x == 64) & (abs(y - 64) <= 9)) | ((y == 64) & (abs(x - 64) <= 9))] = 255
    return rgb


def degrade(frame):
    # Average each 2 x 2 block with integer half-up rounding before encoding.
    sums = frame.reshape(64, 2, 64, 2, 3).sum(axis=(1, 3), dtype=np.uint16)
    small = Image.fromarray(((sums + 2) // 4).astype("uint8"))
    stream = io.BytesIO()
    small.save(stream, format="JPEG", quality=40, subsampling=2, optimize=False)
    stream.seek(0)
    with Image.open(stream) as image:
        return np.array(image.convert("RGB"))


def score(pred, truth, known_pattern):
    # Pool all RGB samples from the central 96 x 96 of the five scored frames.
    error = (pred.astype(np.float64) - truth)[:, 16:-16, 16:-16, :]
    mse = np.mean(error ** 2)
    psnr = round(10 * math.log10(255 ** 2 / mse), 4) if mse else "infinite"
    result = {"psnr_db": psnr, "mae_8bit": round(float(np.abs(error).mean()), 4)}
    if known_pattern:
        # Only the cross or tiny white digits reach pure white in the references.
        white = np.all(truth[:, 16:-16, 16:-16, :] == 255, axis=-1)
        result["white_pixels_per_frame"] = int(white[0].sum())
        result["white_mae_8bit"] = round(float(np.abs(error[white]).mean()), 4)
    return result


def run(folder, out, use_hud):
    truth = np.stack([reference(i, folder, use_hud) for i in range(9)])
    low = np.stack([degrade(frame) for frame in truth])
    model = assemble(ONNX)
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = opts.inter_op_num_threads = 1
    session = ort.InferenceSession(str(model), opts, providers=["CPUExecutionProvider"])
    bicubic, restored = [], []
    for i in range(2, 7):
        base = Image.fromarray(low[i]).resize((128, 128), Image.Resampling.BICUBIC)
        bicubic.append(np.array(base))
        window = low[i - 2:i + 3].transpose(0, 3, 1, 2).reshape(1, 15, 64, 64)
        y = session.run(["output"], {"input": window.astype(np.float32) / 255})[0]
        if y.shape != (1, 3, 128, 128) or not np.isfinite(y).all():
            raise ValueError(f"Unexpected V4 output at frame {i}")
        rgb = np.clip(y[0].transpose(1, 2, 0), 0, 1)
        restored.append(np.floor(rgb * 255 + 0.5).astype("uint8"))

    target = truth[2:7]
    report = {
        "fixture": "custom" if folder else ("hud-v1" if use_hud else "moving-grid-v1"),
        "frames": [2, 3, 4, 5, 6],
        "input": "2x box reduction, JPEG Q40 4:2:0, 64x64 RGB",
        "region": "center 96x96 of 128x128, pooled RGB",
        "reference_sha256": hashlib.sha256(truth.tobytes()).hexdigest(),
        "input_sha256": hashlib.sha256(low.tobytes()).hexdigest(),
        "model_sha256": digest(model),
        "versions": {"python": platform.python_version(), "numpy": np.__version__,
                     "pillow": PIL.__version__, "libjpeg_turbo": features.version("libjpeg_turbo"),
                     "onnxruntime_cpu": ort.__version__},
        "bicubic": score(np.stack(bicubic), target, folder is None),
        "ow_synth_v4": score(np.stack(restored), target, folder is None),
    }
    text = json.dumps(report, indent=2, allow_nan=False)
    if out:
        out.mkdir(parents=True, exist_ok=False)
        for name, frames, start in [("reference", truth, 0), ("input", low, 0),
                                    ("bicubic", bicubic, 2), ("v4", restored, 2)]:
            for i, pixels in enumerate(frames, start):
                Image.fromarray(pixels).save(out / f"{name}-{i:02}.png")
        (out / "scores.json").write_text(text + "\n", encoding="utf-8")
    print(text)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--frames", type=Path, help="Directory with frame00.png to frame08.png")
    inputs.add_argument("--hud", action="store_true", help="Use synthetic moving digits")
    parser.add_argument("--out", type=Path, help="New directory for PNGs and scores.json")
    args = parser.parse_args()
    if args.out and args.out.exists():
        parser.error("Choose a new --out directory. Existing directories are protected.")
    try:
        run(args.frames, args.out, args.hud)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

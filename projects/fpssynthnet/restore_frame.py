"""Restore the middle of five RGB frames with the FPSSynthNetv5 ONNX model."""
import argparse
from pathlib import Path

import numpy as np
from PIL import Image

MODEL = Path(__file__).with_name("FPSSynthNetv5_2x_fp16.onnx")


def open_model(path=MODEL, use_cuda=False):
    import onnxruntime as ort
    options = ort.SessionOptions()
    options.enable_cpu_mem_arena = False
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    providers = ["CPUExecutionProvider"]
    if use_cuda:
        if "CUDAExecutionProvider" not in ort.get_available_providers():
            raise RuntimeError("The installed ONNX Runtime has no CUDA provider.")
        providers.insert(0, "CUDAExecutionProvider")
    session = ort.InferenceSession(str(path), sess_options=options, providers=providers)
    if use_cuda and "CUDAExecutionProvider" not in session.get_providers():
        raise RuntimeError("CUDA could not start. Check the runtime or omit --cuda.")
    return session


def restore(session, frames):
    """Accept five H×W×3 uint8 arrays in temporal order. Return a 2H×2W×3 uint8 array."""
    frames = np.asarray(frames)
    if (frames.ndim != 4 or frames.shape[0] != 5 or frames.shape[-1] != 3
            or frames.dtype != np.uint8 or min(frames.shape[1:3]) < 2):
        raise ValueError("Expected five equally sized 8-bit RGB frames.")
    _, h, w, _ = frames.shape
    pad_h, pad_w = (-h) % 64, (-w) % 64
    top, left = pad_h // 2, pad_w // 2
    if pad_h or pad_w:
        frames = np.pad(frames, ((0, 0), (top, pad_h-top), (left, pad_w-left), (0, 0)),
                        mode="reflect")
    x = np.ascontiguousarray(frames.transpose(0, 3, 1, 2), dtype=np.float32)
    x = x.reshape(1, 15, h + pad_h, w + pad_w)
    x /= 255.0
    y, = session.run(["output"], {"input": x})
    if y.shape != (1, 3, 2*(h+pad_h), 2*(w+pad_w)) or not np.isfinite(y).all():
        raise RuntimeError("Unexpected model output size or nonfinite values.")
    cropped = y[0, :, 2*top:2*(top+h), 2*left:2*(left+w)]
    return np.rint(cropped.transpose(1, 2, 0).clip(0, 1) * 255.0).astype(np.uint8)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("frames", nargs=5, type=Path, help="Five frames in chronological order")
    parser.add_argument("-o", "--output", type=Path, required=True, help="New PNG output path")
    parser.add_argument("--model", type=Path, default=MODEL)
    parser.add_argument("--cuda", action="store_true", help="Use a CUDA-enabled ONNX Runtime")
    args = parser.parse_args()
    if args.output.suffix.lower() != ".png" or args.output.exists():
        parser.error("Choose a new output filename ending in .png.")
    frames = []
    for path in args.frames:
        with Image.open(path) as frame:
            frames.append(np.array(frame.convert("RGB")))
    result = restore(open_model(args.model, args.cuda), frames)
    with args.output.open("xb") as stream:
        Image.fromarray(result).save(stream, format="PNG")


if __name__ == "__main__":
    main()


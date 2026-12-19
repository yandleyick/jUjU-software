"""Restore a constant-rate SDR video at 2x resolution with OW-Synth V4."""
import argparse
from collections import deque
from contextlib import closing
import json
from pathlib import Path
import subprocess as sp
import time

import torch
import torch.nn.functional as F

from research.v4_student_model import OWVSRStudentV4, OWVSRv4Config
import video
from weights import assemble, digest


def load_model(path, device):
    data = torch.load(path, map_location="cpu", weights_only=True)
    net = OWVSRStudentV4(OWVSRv4Config(**data["config"]))
    net.load_state_dict(data["ema_state_dict"], strict=True)
    print(f"EMA step {data.get('step')} | {net.count_parameters():,} parameters", flush=True)
    dtype = torch.float16 if device == "cuda" else torch.float32
    return net.eval().to(device=device, dtype=dtype, memory_format=torch.channels_last)


def windows(reader, start, count):
    """Reader begins at max(0, start - 2). Repeat the nearest frame at each edge."""
    first = max(0, start - 2)
    window = deque(maxlen=5)
    newest = first - 1
    for center in range(start, count):
        while newest < min(count - 1, center + 2):
            window.append(next(reader))
            newest += 1
        oldest = newest - len(window) + 1
        yield tuple(window[min(max(i, 0), count - 1) - oldest] for i in range(center - 2, center + 3))
    if next(reader, None) is not None:
        raise ValueError("Unexpected extra frame")


def model_input(window, dtype):
    x = torch.cat(window, dim=1)
    h, w = x.shape[-2:]
    x = F.pad(x, (0, -w % 64, 0, -h % 64), mode="reflect")
    return x.to(dtype=dtype, memory_format=torch.channels_last)


def optimize(net, x):
    """Only keep a compiled graph if a real input passes a numeric and timing check."""
    def measure(fn):
        fn(x)
        torch.cuda.synchronize()
        start = time.perf_counter()
        y = fn(x)
        torch.cuda.synchronize()
        return y, time.perf_counter() - start

    try:
        ref, eager_s = measure(net)
        graph = torch.compile(net, dynamic=False, fullgraph=True)
        out, graph_s = measure(graph)
        diff = (ref.float() - out.float()).abs()
        if diff.mean().item() < .0005 and diff.max().item() < .025 and graph_s < eager_s:
            print("Using compiled model", flush=True)
            return graph
    except Exception as exc:
        print(f"Compilation unavailable ({type(exc).__name__})")
    print("Using eager model", flush=True)
    return net


def existing(folder, spec, segment):
    parts = []
    for offset in range(0, spec.frames, segment):
        path = folder / f"part_{offset:09}.mp4"
        checksum = path.with_suffix(".sha256")
        n = min(spec.frames - offset, segment)
        if not path.is_file() or not checksum.is_file() or digest(path) != checksum.read_text().strip():
            break
        video.validate(path, spec, n)
        parts.append((path, n))
    return parts


@torch.inference_mode()
def restore(source, output, *, weights=None, device="cuda", encoder="auto", segment=300, compile_model=False):
    source, output = Path(source).resolve(strict=True), Path(output).resolve()
    if output.exists() or output.suffix.lower() != ".mp4":
        raise ValueError("Choose a new .mp4 output path. Existing files are protected.")
    if segment < 1:
        raise ValueError("Segment length must be positive.")
    if device == "cuda":
        if not torch.cuda.is_available():
            raise RuntimeError("CUDA unavailable. Check your PyTorch installation and GPU runtime.")
        print("GPU", torch.cuda.get_device_name(), flush=True)
        torch.backends.cuda.matmul.allow_fp16_reduced_precision_reduction = False
    elif compile_model:
        raise ValueError("--compile requires CUDA.")
    spec = video.inspect(source)
    model_path = Path(weights) if weights else assemble()
    folder = output.with_name(output.name + ".owv4")
    folder.mkdir(parents=True, exist_ok=True)
    manifest = folder / "job.json"
    if not manifest.exists() and any(folder.iterdir()):
        raise FileExistsError(f"Unrecognized work directory {folder}")
    job = dict(version=1, source=digest(source), weights=digest(model_path), device=device,
               encoder=encoder, segment=segment, compile=compile_model)
    if manifest.exists():
        recorded = json.loads(manifest.read_text())
        if recorded["job"] != job:
            raise ValueError("Source, model or settings changed. Choose a new output name.")
        backend = recorded["backend"]
    else:
        backend = video.encoder(spec, folder, encoder)
        manifest.write_text(json.dumps(dict(job=job, backend=backend), indent=2))
    parts = existing(folder, spec, segment)
    start = sum(n for _, n in parts)
    print(f"{spec.width*2}x{spec.height*2} @ {spec.fps} | {backend} | {start}/{spec.frames} verified", flush=True)
    if start < spec.frames:
        net = load_model(model_path, device)
        dtype = next(net.parameters()).dtype
        timer = time.monotonic()
        with closing(video.decode(source, spec, max(0, start - 2), device)) as reader:
            views = windows(reader, start, spec.frames)
            for offset in range(start, spec.frames, segment):
                n = min(spec.frames - offset, segment)
                path = folder / f"part_{offset:09}.mp4"
                tmp = folder / "encoding.mp4"
                with sp.Popen(video.command(tmp, spec, backend), stdin=sp.PIPE) as proc:
                    try:
                        for index in range(offset, offset + n):
                            x = model_input(next(views), dtype)
                            if index == start and compile_model:
                                net = optimize(net, x)
                            h, w = 2 * spec.height, 2 * spec.width
                            y = net(x)[:, :, :h, :w]
                            if y.shape != (1, 3, h, w) or not torch.isfinite(y).all().item():
                                raise ValueError(f"Invalid output at frame {index}")
                            proc.stdin.write(video.pack(y))
                            del x, y
                            if (index + 1) % 30 == 0 or index == start:
                                fps = (index + 1 - start) / (time.monotonic() - timer)
                                print(f"{index+1}/{spec.frames} | {fps:.2f} frames/s", flush=True)
                        proc.stdin.close()
                        if proc.wait():
                            raise RuntimeError(f"{backend} failed")
                    finally:
                        if proc.poll() is None:
                            proc.kill()
                if offset + n == spec.frames:
                    next(views, None)  # Check EOF and FFmpeg exit status.
                video.validate(tmp, spec, n)
                tmp.replace(path)
                path.with_suffix(".sha256").write_text(digest(path))
                parts.append((path, n))
                print(f"Verified {offset+n}/{spec.frames} frames", flush=True)
    video.join(source, output, parts, spec)
    print(f"Saved {output}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--weights", type=Path, help="Custom V4 EMA checkpoint")
    parser.add_argument("--device", choices=["cuda", "cpu"], default="cuda")
    parser.add_argument("--encoder", choices=["auto", "nvenc", "x265"], default="auto")
    parser.add_argument("--segment", type=int, default=300, help="Frames per resumable segment")
    parser.add_argument("--compile", action="store_true", dest="compile_model")
    args = parser.parse_args()
    torch.set_num_threads(4)
    restore(**vars(args))


if __name__ == "__main__":
    main()

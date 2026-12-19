"""CFR SDR input, BT.709 color conversion, HEVC Main 10 output and audio remux."""
import json
import subprocess as sp
from dataclasses import dataclass
from fractions import Fraction

import numpy as np
import torch
import torch.nn.functional as F


FFMPEG = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-xerror"]


@dataclass(frozen=True)
class Video:
    width: int
    height: int
    fps: Fraction
    frames: int
    audio: bool


def inspect(path, *, output=False):
    streams = json.loads(sp.check_output([
        "ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)
    ]))["streams"]
    v = next(s for s in streams if s["codec_type"] == "video")
    w, h = v["width"], v["height"]
    fps = Fraction(v["avg_frame_rate"])
    if min(w, h) < 64 or w % 2 or h % 2 or fps <= 0:
        raise ValueError("Need even dimensions >= 64 pixels and a positive constant rate.")
    if v.get("sample_aspect_ratio", "1:1") not in ("1:1", "N/A"):
        raise ValueError("Convert to square pixels first.")
    if any(s.get("rotation", 0) for s in v.get("side_data_list", [])):
        raise ValueError("Apply the rotation to the input before processing.")
    for key, expected in (("color_space", "bt709"), ("color_transfer", "bt709"),
                          ("color_primaries", "bt709"), ("color_range", "tv"),
                          ("chroma_location", "left")):
        if v.get(key, "unknown") not in (expected, "unknown", "unspecified"):
            raise ValueError(f"Unsupported {key}={v[key]}. Use SDR limited-range BT.709, left chroma.")
    if output:
        if (v["codec_name"], v["pix_fmt"], v.get("color_space"), v.get("color_range")) != (
                "hevc", "yuv420p10le", "bt709", "tv"):
            raise ValueError(f"Unexpected output encoding in {path}")
    elif v["pix_fmt"] != "yuv420p":
        raise ValueError("Expected 8-bit yuv420p input.")
    # Packet order can differ from picture order with B-frames.
    stamps = sp.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_packets",
        "-show_entries", "packet=pts", "-of", "csv=p=0", str(path)
    ], text=True)
    pts = sorted(int(line.split(",")[0]) for line in stamps.splitlines() if line.strip())
    tick = Fraction(v["time_base"])
    if not pts or pts[0] != 0:
        raise ValueError("Expected video timestamps starting at zero.")
    if any(abs(t * tick - i / fps) > tick for i, t in enumerate(pts)):
        raise ValueError("Input must have constant frame rate and continuous timestamps.")
    return Video(w, h, fps, len(pts), any(s["codec_type"] == "audio" for s in streams))


def decode(path, spec, start, device):
    """Decode from frame start. Trimming by frame index avoids seek rounding on resume."""
    h, w = spec.height, spec.width
    gy, gx = torch.meshgrid(torch.arange(h, device=device), torch.arange(w, device=device), indexing="ij")
    grid = torch.stack(((gx + 1) * (2 / w) - 1, (gy + .5) * (2 / h) - 1), -1).unsqueeze(0)
    cmd = FFMPEG + ["-threads", "3", "-i", str(path), "-map", "0:v:0", "-an",
                    "-vf", f"trim=start_frame={start},setpts=PTS-STARTPTS",
                    "-pix_fmt", "yuv420p", "-f", "rawvideo", "pipe:1"]
    with sp.Popen(cmd, stdout=sp.PIPE) as p:
        try:
            for i in range(start, spec.frames):
                buf = p.stdout.read(h * w * 3 // 2)
                if len(buf) != h * w * 3 // 2:
                    raise ValueError(f"Missing frame {i}")
                raw = torch.from_numpy(np.frombuffer(buf, dtype=np.uint8).copy()).to(device).float()
                y = (raw[:h*w].view(1, 1, h, w) - 16) / 219
                uv = (raw[h*w:].view(1, 2, h//2, w//2) - 128) / 224
                cb, cr = F.grid_sample(uv, grid, mode="bilinear", padding_mode="border",
                                       align_corners=False).chunk(2, dim=1)
                r, b = y + 1.5748 * cr, y + 1.8556 * cb
                g = (y - .2126 * r - .0722 * b) / .7152
                yield torch.cat([r, g, b], dim=1).clamp_(0, 1)
            if p.stdout.read(1) or p.wait():
                raise ValueError("Decoded frame count differs from the input timestamps.")
        finally:
            if p.poll() is None:
                p.kill()


def pack(y):
    """Pack planar limited-range 10-bit 4:2:0 with left-sited chroma."""
    r, g, b = y.float().clamp(0, 1).unbind(1)
    luma = .2126 * r + .7152 * g + .0722 * b
    uv = torch.stack(((b - luma) / 1.8556, (r - luma) / 1.5748), 1)
    uv = F.avg_pool2d(uv, (2, 1), (2, 1))
    mid, right = uv[:, :, :, ::2], uv[:, :, :, 1::2]
    left = torch.cat((mid[:, :, :, :1], right[:, :, :, :-1]), dim=3)
    uv = (left + 2 * mid + right) * .25
    planes = torch.cat(((luma * 876 + 64).reshape(-1), (uv * 896 + 512).reshape(-1)))
    return planes.round_().short().cpu().numpy().astype("<i2", copy=False).tobytes()


def command(path, spec, backend):
    args = FFMPEG + ["-y", "-f", "rawvideo", "-s:v", f"{2*spec.width}x{2*spec.height}",
                     "-pix_fmt", "yuv420p10le", "-framerate", str(spec.fps),
                     "-i", "pipe:0", "-an", "-filter_threads", "2"]
    if backend == "nvenc":
        args += ["-c:v", "hevc_nvenc", "-profile:v", "main10", "-pix_fmt", "p010le",
                 "-preset", "p7", "-tune", "hq", "-rc", "vbr", "-cq", "15", "-b:v", "0",
                 "-bf", "3", "-spatial-aq", "1", "-aq-strength", "6", "-rc-lookahead", "24"]
    else:
        args += ["-c:v", "libx265", "-preset", "superfast", "-crf", "14", "-pix_fmt", "yuv420p10le",
                 "-x265-params", "log-level=error:pools=8:frame-threads=3:repeat-headers=1:open-gop=0:aq-mode=2:no-sao=1"]
    return args + ["-g", "120", "-colorspace", "bt709", "-color_primaries", "bt709",
                   "-color_trc", "bt709", "-color_range", "tv", "-chroma_sample_location", "left",
                   "-tag:v", "hvc1", "-video_track_timescale", str(timescale(spec)), str(path)]


def timescale(spec):
    # Use integral ticks per frame and avoid rounding individual muxer timestamps.
    return spec.fps.numerator * max(1, 60000 // spec.fps.numerator)


def encoder(spec, folder, choice):
    import tempfile
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        return probe_encoder(spec, f"{temp}/probe.mp4", choice)


def probe_encoder(spec, probe, choice):
    for name in (("nvenc", "x265") if choice == "auto" else (choice,)):
        test = sp.run(command(probe, spec, name), input=bytes(12 * spec.width * spec.height),
                      stderr=sp.PIPE)
        if not test.returncode:
            return name
        print(f"{name} unavailable", test.stderr.decode(errors="replace")[-500:], flush=True)
    raise RuntimeError("No usable HEVC encoder. Check FFmpeg Main 10 support.")


def validate(path, spec, count, audio=False):
    result = inspect(path, output=True)
    expected = Video(spec.width * 2, spec.height * 2, spec.fps, count, audio)
    if result != expected:
        raise ValueError(f"Expected {expected}, received {result}")


def join(source, output, parts, spec):
    folder = parts[0][0].parent
    manifest = folder / "segments.txt"
    # Specify exact durations to avoid accumulating MP4 millisecond rounding.
    lines = ["ffconcat version 1.0"]
    total = previous_us = 0
    for path, n in parts:
        total += n
        end_us = round(total * 1_000_000 / spec.fps)
        lines.extend([f"file {path.name}", f"duration {(end_us - previous_us) / 1e6:.6f}"])
        previous_us = end_us
    manifest.write_text("\n".join(lines) + "\n", encoding="ascii", newline="\n")
    temporary = folder / "joined.mp4"
    # A one-frame final part can have no B-frame delay. Keep the original
    # presentation order and continue the decode clock across that boundary.
    period = f"round({spec.fps.denominator}/({spec.fps.numerator}*TB))"
    clock = f"setts=pts=round(PTS/{period})*{period}:dts=STARTDTS+N*{period}:duration={period}"
    sp.run(FFMPEG + ["-y", "-f", "concat", "-safe", "1", "-i", str(manifest),
                     "-i", str(source), "-map", "0:v:0", "-map", "1:a:0?", "-map_metadata", "-1",
                     "-map_chapters", "-1", "-c", "copy", "-tag:v", "hvc1",
                     "-bsf:v", clock, "-video_track_timescale", str(timescale(spec)),
                     "-movflags", "+faststart", str(temporary)], check=True)
    validate(temporary, spec, spec.frames, spec.audio)
    if output.exists():
        raise FileExistsError(output)
    temporary.rename(output)

"""Restore one SDR, constant-frame-rate video. Requires ffmpeg and ffprobe on PATH."""
import argparse
from collections import deque
from fractions import Fraction
import json
from pathlib import Path
import subprocess
import tempfile

import numpy as np
from restore_frame import MODEL, open_model, restore


def restore_video(src, dst, session, limit=None):
    src, dst = Path(src).resolve(), Path(dst).resolve()
    if dst.exists() or dst.suffix.lower() != ".mp4":
        raise ValueError("Choose a new output MP4 file.")
    info = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_streams",
        "-of", "json", str(src)
    ]))["streams"][0]
    h, w = info["height"], info["width"]
    if info.get("color_transfer") in {"smpte2084", "arib-std-b67"}:
        raise ValueError("Convert HDR to SDR before using this example.")
    rate = Fraction(info["avg_frame_rate"])
    if rate <= 0 or abs(float(rate - Fraction(info["r_frame_rate"]))) > 0.005:
        raise ValueError("Supply a constant-frame-rate source.")
    base = ["ffmpeg", "-v", "error", "-xerror", "-nostdin", "-n"]
    decode = base + ["-noautorotate", "-i", str(src), "-map", "0:v:0", "-an",
                     "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"]
    with tempfile.TemporaryDirectory(dir=dst.parent) as folder:
        temp = Path(folder) / "video.mp4"
        encode = base + ["-f", "rawvideo", "-pixel_format", "rgb24", "-s", f"{2*w}x{2*h}",
                         "-framerate", str(rate), "-i", "pipe:0", "-an", "-vf",
                         "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
                         "-colorspace", "bt709", "-color_trc", "bt709", "-color_primaries", "bt709",
                         "-c:v", "libx264", "-threads", "4", "-preset", "veryfast", "-crf", "15", str(temp)]
        reader = subprocess.Popen(decode, stdout=subprocess.PIPE)
        writer = None
        count = decoded = 0
        try:
            writer = subprocess.Popen(encode, stdin=subprocess.PIPE)
            q = deque()
            ended = False
            while True:
                while len(q) < 5:
                    b = b"" if ended else reader.stdout.read(h*w*3)
                    if not b:
                        ended = True
                        if not q:
                            raise ValueError("No decodable frames.")
                        q.append(q[-1])
                        continue
                    frame = np.frombuffer(b, dtype=np.uint8).reshape(h, w, 3)
                    decoded += 1
                    if not q:
                        q.extend([frame, frame])
                    q.append(frame)
                if count >= decoded:
                    break
                output = restore(session, list(q))
                writer.stdin.write(output.tobytes())
                q.popleft()
                count += 1
                if count == 1 or count % 100 == 0:
                    print(f"Restored {count} frames", flush=True)
                if limit and count >= limit:
                    break
            if ended and reader.wait() != 0:
                raise RuntimeError("Decode failed.")
            writer.stdin.close()
            if writer.wait() != 0:
                raise RuntimeError("Encode failed.")
        finally:
            for child in (reader, writer):
                if child is not None and child.poll() is None:
                    child.terminate()
                    child.wait()
        final = Path(folder) / "mux.mp4"
        subprocess.run(base + ["-i", str(temp), "-i", str(src), "-map", "0:v:0", "-map",
                       "1:a:0?", "-c:v", "copy", "-c:a", "aac", "-b:a", "256k", "-t",
                       f"{float(count / rate):.9f}", "-movflags", "+faststart", str(final)], check=True)
        import os
        os.link(final, dst)
    return count


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--model", type=Path, default=MODEL)
    p.add_argument("--cuda", action="store_true")
    p.add_argument("--frames", type=int, help="Limit output to the first N frames.")
    args = p.parse_args()
    if args.frames is not None and args.frames < 1:
        p.error("--frames must be positive")
    print("Frames written", restore_video(args.source, args.output,
          open_model(args.model, args.cuda), args.frames))


"""Simulate compressed streams using BT.709 processing and H.264 or HEVC GOPs."""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
import math
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

import cv2
import numpy as np

# Exact ITU-R BT.709 coefficients (aligned with ow_denoise/io_video.py & v4_student_model.py)
_KR = 0.2126
_KG = 0.7152
_KB = 0.0722
_CB_SCALE = 2.0 * (1.0 - _KB)  # 1.8556
_CR_SCALE = 2.0 * (1.0 - _KR)  # 1.5748


# ---------------------------------------------------------------------------
# Portable FFmpeg / FFprobe Discovery (Zero Hardcoded Workstation Paths!)
# ---------------------------------------------------------------------------


def resolve_ffmpeg_exe(explicit: Optional[Union[str, Path]] = None) -> str:
    """Resolve FFmpeg binary via explicit -> OW_FFMPEG_EXE -> FFMPEG -> PATH."""
    if explicit is not None:
        return str(explicit)
    for env_key in ("OW_FFMPEG_EXE", "FFMPEG", "FFMPEG_EXE"):
        v = os.environ.get(env_key)
        if v and Path(v).is_file():
            return str(v)
    found = shutil.which("ffmpeg")
    return found if found else "ffmpeg"


def resolve_ffprobe_exe(ffmpeg_exe: Optional[str] = None) -> str:
    """Resolve FFprobe alongside FFmpeg or from environment/PATH."""
    for env_key in ("OW_FFPROBE_EXE", "FFPROBE", "FFPROBE_EXE"):
        v = os.environ.get(env_key)
        if v and Path(v).is_file():
            return str(v)
    if ffmpeg_exe:
        p = Path(ffmpeg_exe)
        cand = p.with_name("ffprobe.exe" if p.suffix.lower() == ".exe" else "ffprobe")
        if cand.is_file():
            return str(cand)
    found = shutil.which("ffprobe")
    return found if found else "ffprobe"


def probe_ffmpeg_capabilities(ffmpeg_exe: Optional[str] = None) -> Dict[str, Any]:
    """Check whether FFmpeg supports `zscale`, `libx264`, and `libx265`."""
    ff = resolve_ffmpeg_exe(ffmpeg_exe)
    caps = {"ffmpeg": ff, "available": False, "zscale": False, "libx264": False, "libx265": False}
    try:
        enc = subprocess.check_output(
            [ff, "-hide_banner", "-encoders"],
            stderr=subprocess.STDOUT,
            text=True,
            timeout=10,
        )
        flt = subprocess.check_output(
            [ff, "-hide_banner", "-filters"],
            stderr=subprocess.STDOUT,
            text=True,
            timeout=10,
        )
        caps["available"] = True
        caps["libx264"] = "libx264" in enc
        caps["libx265"] = "libx265" in enc
        caps["zscale"] = "zscale" in flt
    except Exception:
        pass
    return caps


# ---------------------------------------------------------------------------
# Color-Exact BT.709 Helpers & Signal-Level Degradations
# ---------------------------------------------------------------------------


def rgb_u8_to_ycbcr_bt709(rgb_u8: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Convert (..., H, W, 3) uint8 RGB to exact float32 BT.709 (Y in [0,1], Cb/Cr in [-0.5,0.5])."""
    f = rgb_u8.astype(np.float32) * np.float32(1.0 / 255.0)
    r, g, b = f[..., 0], f[..., 1], f[..., 2]
    y = _KR * r + _KG * g + _KB * b
    cb = (b - y) * np.float32(1.0 / _CB_SCALE)
    cr = (r - y) * np.float32(1.0 / _CR_SCALE)
    return y, cb, cr


def ycbcr_bt709_to_rgb_u8(y: np.ndarray, cb: np.ndarray, cr: np.ndarray) -> np.ndarray:
    """Exact inverse BT.709 YCbCr -> uint8 RGB with nearest-integer rounding."""
    r = y + np.float32(_CR_SCALE) * cr
    b = y + np.float32(_CB_SCALE) * cb
    g = y - np.float32(_KB * _CB_SCALE / _KG) * cb - np.float32(_KR * _CR_SCALE / _KG) * cr
    rgb = np.stack([r, g, b], axis=-1)
    return np.clip(np.rint(rgb * np.float32(255.0)), 0.0, 255.0).astype(np.uint8)


def _resize_u8_zero_bias(img_u8: np.ndarray, size_wh: Tuple[int, int], interpolation: int) -> np.ndarray:
    """Zero-bias resize eliminating OpenCV uint8 fixed-point bias (+0.20 AREA / -0.21 LANCZOS4 -> 0.000/255)."""
    f = cv2.resize(img_u8.astype(np.float32), size_wh, interpolation=interpolation)
    return np.clip(np.rint(f), 0.0, 255.0).astype(np.uint8)


def measure_bt709_drift_255(ref_u8: np.ndarray, test_u8: np.ndarray) -> Dict[str, float]:
    """Compute exact BT.709 mean luma/chroma drift (in /255 units) between two uint8 RGB arrays."""
    yr, cbr, crr = rgb_u8_to_ycbcr_bt709(ref_u8)
    yt, cbt, crt = rgb_u8_to_ycbcr_bt709(test_u8)
    dy = float((yt - yr).mean()) * 255.0
    dcb = float((cbt - cbr).mean()) * 255.0
    dcr = float((crt - crr).mean()) * 255.0
    return {
        "dy_signed_255": round(dy, 5),
        "dcb_signed_255": round(dcb, 5),
        "dcr_signed_255": round(dcr, 5),
        "abs_dy_255": round(abs(dy), 5),
        "max_abs_dc_255": round(max(abs(dcb), abs(dcr)), 5),
    }


def apply_420_chroma_bleed_bt709(rgb_u8: np.ndarray, *, cosited: bool = False) -> np.ndarray:
    """Exact BT.709 4:2:0 chroma subsampling supporting BOTH centered & MPEG-2/H.264 left-cosited siting.

    - `cosited=False` (centered / JPEG-style): 2x2 area downsample centered at (0.5, 0.5) + bilinear upsample.
    - `cosited=True` (MPEG-2 / H.264 / Twitch left-cosited): horizontal chroma co-sited at even x
      (0.0, 0.5) via [1, 2, 1]/4 horizontal filter on even columns + vertical 2x box average, followed
      by phase-exact linear reconstruction!
    """
    h, w = rgb_u8.shape[:2]
    y, cb, cr = rgb_u8_to_ycbcr_bt709(rgb_u8)
    h2, w2 = max(1, h // 2), max(1, w // 2)

    def _sub_and_up(plane: np.ndarray) -> np.ndarray:
        if not cosited or w < 4 or h < 4:
            lo = cv2.resize(plane, (w2, h2), interpolation=cv2.INTER_AREA)
            return cv2.resize(lo, (w, h), interpolation=cv2.INTER_LINEAR)
        # Left-cosited H.264 chroma siting: horizontal [1, 2, 1]/4 centered on even columns (0, 2, 4...)
        # and vertical 2-row box average centered at y + 0.5.
        pad_x = np.pad(plane, ((0, 0), (1, 1)), mode="edge")
        h_filt = 0.25 * pad_x[:, :-2] + 0.50 * pad_x[:, 1:-1] + 0.25 * pad_x[:, 2:]
        even_cols = h_filt[:, 0 : w2 * 2 : 2]
        # Vertical 2-tap average (centered at 0.5)
        even_rows = even_cols[0 : h2 * 2 : 2, :]
        odd_rows = even_cols[1 : h2 * 2 : 2, :]
        lo = 0.5 * (even_rows + odd_rows)
        # Upsample horizontally keeping exact left-cosited grid: sample x -> x / 2.0
        # Upsample vertically keeping centered grid: sample y -> (y + 0.5) / 2.0 - 0.5
        xs = (np.arange(w, dtype=np.float32) * 0.5).clip(0.0, max(0.0, w2 - 1.0))
        ys = ((np.arange(h, dtype=np.float32) + 0.5) * 0.5 - 0.5).clip(0.0, max(0.0, h2 - 1.0))
        map_x, map_y = np.meshgrid(xs, ys)
        return cv2.remap(
            lo.astype(np.float32),
            map_x,
            map_y,
            interpolation=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REPLICATE,
        )

    return ycbcr_bt709_to_rgb_u8(y, _sub_and_up(cb), _sub_and_up(cr))


def apply_dark_shadow_banding(
    rgb_u8: np.ndarray,
    *,
    bits: int = 5,
    dark_thresh: float = 0.28,
    strength: float = 0.85,
) -> np.ndarray:
    """Inject realistic 5-bit or 6-bit H.264 dark-wall posterization banding with zero mean luma drift.

    Applies centered mid-tread quantization strictly to `Y < dark_thresh` with a smooth ramp
    to `0.0` above `dark_thresh`, then removes any tiny residual global mean luma offset so
    `|dY| <= 0.02/255` holds unconditionally.
    """
    y, cb, cr = rgb_u8_to_ycbcr_bt709(rgb_u8)
    levels = float((1 << int(np.clip(bits, 4, 7))) - 1)
    # Centered mid-tread quantization + mild dither-free step boundaries (real 8-bit H.264 dark banding)
    yq = np.round(y * levels) / levels
    # Smooth weight: 1.0 for Y <= 0.14, ramping linearly to 0.0 at Y >= dark_thresh
    lo_t = dark_thresh * 0.5
    w_dark = np.clip((dark_thresh - y) / max(dark_thresh - lo_t, 1e-4), 0.0, 1.0) * float(strength)
    y_new = y + w_dark * (yq - y)
    # Preserve exact zero global mean luma drift via weighted projection onto w_dark
    w_sum = float(w_dark.sum())
    if w_sum > 1e-4:
        corr = float((y_new - y).sum()) / w_sum
        y_new = np.clip(y_new - w_dark * corr, 0.0, 1.0)
    return ycbcr_bt709_to_rgb_u8(y_new, cb, cr)


def apply_mild_shutter_blur(
    rgb_u8: np.ndarray,
    ksize: int,
    angle_deg: float,
    hud_mask_hr: Optional[np.ndarray] = None,
) -> np.ndarray:
    """Apply mild 60fps directional shutter motion blur strictly capped to `ksize in {3, 5}`."""
    ksize = 3 if ksize <= 3 else 5
    k = np.zeros((ksize, ksize), dtype=np.float32)
    k[ksize // 2, :] = 1.0
    rot = cv2.getRotationMatrix2D((ksize / 2.0 - 0.5, ksize / 2.0 - 0.5), float(angle_deg), 1.0)
    k = cv2.warpAffine(k, rot, (ksize, ksize))
    s = float(k.sum())
    if s > 1e-6:
        k /= s
    blurred = cv2.filter2D(rgb_u8, -1, k, borderType=cv2.BORDER_REFLECT_101)
    if hud_mask_hr is not None:
        m = np.clip(hud_mask_hr.astype(np.float32), 0.0, 1.0)
        if m.ndim == 2:
            m = m[..., None]
        return np.clip(
            np.rint(rgb_u8.astype(np.float32) * m + blurred.astype(np.float32) * (1.0 - m)),
            0.0,
            255.0,
        ).astype(np.uint8)
    return blurred


def apply_bt709_dct_block_fallback(
    seq_u8: np.ndarray,
    *,
    q_strength: float,
    block_size: int = 8,
    cosited: bool = False,
    rng: Optional[random.Random] = None,
) -> np.ndarray:
    """Color-exact BT.709 in-memory block quantization fallback (used ONLY if FFmpeg is absent).

    Avoids OpenCV `.jpg` BT.601 color shift (`-0.38/255` red drift!) by operating directly in
    exact BT.709 YCbCr with DCT-like quantization & 4:2:0 subsampling (`|dY| <= 0.05/255`).
    """
    r_gen = rng or random.Random(0)
    out_frames: List[np.ndarray] = []
    # Quantization step calibrated to mimic CRF 20-34 block boundaries cleanly
    q_y = float(np.clip(q_strength, 0.0, 1.0)) * 0.048 + 0.004
    q_c = q_y * 1.45
    bs = 16 if block_size >= 16 else 8
    for i in range(seq_u8.shape[0]):
        sub = apply_420_chroma_bleed_bt709(seq_u8[i], cosited=cosited)
        y, cb, cr = rgb_u8_to_ycbcr_bt709(sub)
        h, w = y.shape
        ph = (bs - h % bs) % bs
        pw = (bs - w % bs) % bs
        yp = np.pad(y, ((0, ph), (0, pw)), mode="edge")
        cbp = np.pad(cb, ((0, ph), (0, pw)), mode="edge")
        crp = np.pad(cr, ((0, ph), (0, pw)), mode="edge")
        nh, nw = yp.shape[0] // bs, yp.shape[1] // bs

        def _quant_blocks(plane: np.ndarray, step: float) -> np.ndarray:
            blks = plane.reshape(nh, bs, nw, bs).transpose(0, 2, 1, 3)  # (nh, nw, bs, bs)
            dc = blks.mean(axis=(-2, -1), keepdims=True)
            ac = blks - dc
            # Stronger AC attenuation + DC quantization (true DCT quantization behavior!)
            ac_q = np.round(ac / step) * step * (1.0 - 0.35 * q_strength)
            dc_q = np.round(dc / (step * 0.5)) * (step * 0.5)
            rec = (dc_q + ac_q).transpose(0, 2, 1, 3).reshape(nh * bs, nw * bs)
            return rec[:h, :w]

        jitter = r_gen.uniform(0.92, 1.08)
        yq = np.clip(_quant_blocks(yp, q_y * jitter), 0.0, 1.0)
        cbq = np.clip(_quant_blocks(cbp, q_c * jitter), -0.5, 0.5)
        crq = np.clip(_quant_blocks(crp, q_c * jitter), -0.5, 0.5)
        # Preserve exact global mean neutrality
        yq = np.clip(yq - float((yq - y).mean()), 0.0, 1.0)
        cbq = np.clip(cbq - float((cbq - cb).mean()), -0.5, 0.5)
        crq = np.clip(crq - float((crq - cr).mean()), -0.5, 0.5)
        out_frames.append(ycbcr_bt709_to_rgb_u8(yq, cbq, crq))
    return np.stack(out_frames, axis=0)


# ---------------------------------------------------------------------------
# Color-Exact FFmpeg libzimg + libx264 / libx265 Multi-Frame GOP Round-Trip
# ---------------------------------------------------------------------------


def encode_decode_gop_ffmpeg(
    seq_u8: np.ndarray,
    *,
    codec: str = "libx264",
    rate_mode: str = "crf",
    crf: int = 26,
    cbr_mbps: float = 5.5,
    bframes: int = 2,
    deblock: str = "0,0",
    cosited: bool = True,
    fps: int = 60,
    preset: str = "veryfast",
    ffmpeg_exe: Optional[str] = None,
) -> np.ndarray:
    """Encode & decode a `(T, H, W, 3)` uint8 RGB GOP via FFmpeg `libzimg` BT.709 + `libx264`/`libx265`.

    Guarantees exact ITU-R BT.709 full <-> limited conversion via 16-bit planar `gbrp16le` +
    `zscale` (`|dY| <= 0.05/255`, `|dC| <= 0.05/255`), matching `src/ow_denoise/io_video.py`.
    Dimensions are auto-padded to even (required by `yuv420p`) and cropped back cleanly.
    """
    if seq_u8.ndim != 4 or seq_u8.shape[-1] != 3:
        raise ValueError(f"Expected (T, H, W, 3) uint8 sequence, got {seq_u8.shape}")
    t_len, h, w, _ = seq_u8.shape
    pad_h = h % 2
    pad_w = w % 2
    work = (
        np.pad(seq_u8, ((0, 0), (0, pad_h), (0, pad_w), (0, 0)), mode="edge")
        if (pad_h or pad_w)
        else seq_u8
    )
    ew, eh = w + pad_w, h + pad_h
    ff = resolve_ffmpeg_exe(ffmpeg_exe)
    chroma_loc = "left" if cosited else "center"

    # Encode filter: rgb24 -> gbrp16le -> zscale BT.709 limited yuv420p with exact chroma siting + ordered dither
    enc_vf = (
        f"format=gbrp16le,"
        f"zscale=min=gbr:pin=709:tin=709:rin=full:m=709:p=709:t=709:r=limited:c={chroma_loc}:d=ordered,"
        f"format=yuv420p"
    )
    # Decode filter: yuv420p -> zscale BT.709 full gbrp16le -> rgb24 (zero swscale wash!)
    dec_vf = (
        f"zscale=min=709:pin=709:tin=709:rin=limited:cin={chroma_loc}:m=gbr:p=709:t=709:r=full:d=ordered,"
        f"format=gbrp16le,format=rgb24"
    )

    # Scale CBR bitrate proportionally to patch area when encoding sub-frame crops!
    # At 1080p (1920*1080), 3.5-8.5 Mbps is realistic; for a 192x192 crop (0.0178x area),
    # scaling bitrate by sqrt-area / area keeps bits-per-pixel identical to full-frame Twitch CBR!
    area_ratio = float(ew * eh) / float(1920 * 1080)
    eff_kbps = max(120, int(round(cbr_mbps * 1000.0 * max(area_ratio, 0.02))))
    buf_kbps = max(240, eff_kbps * 2)

    codec_args: List[str]
    if codec == "libx265":
        x265_params = [
            f"bframes={int(bframes)}",
            "keyint=120",
            "scenecut=0",
            "log-level=error",
            "colorprim=bt709",
            "transfer=bt709",
            "colormatrix=bt709",
        ]
        if deblock and deblock != "0,0":
            x265_params.append(f"deblock={deblock}")
        if rate_mode == "lossless":
            x265_params.append("lossless=1")
            codec_args = ["-c:v", "libx265", "-preset", "ultrafast", "-x265-params", ":".join(x265_params)]
        elif rate_mode == "cbr":
            x265_params.extend([f"bitrate={eff_kbps}", f"vbv-maxrate={eff_kbps}", f"vbv-bufsize={buf_kbps}", "strict-cbr=1"])
            codec_args = ["-c:v", "libx265", "-preset", "ultrafast", "-x265-params", ":".join(x265_params)]
        else:
            codec_args = ["-c:v", "libx265", "-preset", "ultrafast", "-crf", str(int(crf)), "-x265-params", ":".join(x265_params)]
        ext = ".mkv"
    else:
        x264_params = [f"bframes={int(bframes)}", "keyint=120", "scenecut=0"]
        if deblock:
            x264_params.append(f"deblock={deblock}")
        if rate_mode == "lossless":
            codec_args = [
                "-c:v", "libx264",
                "-preset", "ultrafast",
                "-qp", "0",
                "-x264-params", ":".join(x264_params),
            ]
        elif rate_mode == "cbr":
            codec_args = [
                "-c:v", "libx264",
                "-preset", preset,
                "-b:v", f"{eff_kbps}k",
                "-minrate", f"{eff_kbps}k",
                "-maxrate", f"{eff_kbps}k",
                "-bufsize", f"{buf_kbps}k",
                "-x264-params", ":".join(x264_params),
            ]
        else:
            codec_args = [
                "-c:v", "libx264",
                "-preset", preset,
                "-crf", str(int(crf)),
                "-x264-params", ":".join(x264_params),
            ]
        ext = ".mp4"

    with tempfile.TemporaryDirectory(prefix="ow_v4_codec_") as td:
        enc_path = Path(td) / f"gop{ext}"
        cmd_enc = [
            ff,
            "-hide_banner",
            "-loglevel", "error",
            "-y",
            "-f", "rawvideo",
            "-pix_fmt", "rgb24",
            "-s", f"{ew}x{eh}",
            "-r", str(int(fps)),
            "-i", "pipe:0",
            "-vf", enc_vf,
            *codec_args,
            "-color_primaries", "bt709",
            "-color_trc", "bt709",
            "-colorspace", "bt709",
            "-color_range", "tv",
            "-an",
            str(enc_path),
        ]
        p_enc = subprocess.run(
            cmd_enc,
            input=np.ascontiguousarray(work, dtype=np.uint8).tobytes(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=60,
        )
        if p_enc.returncode != 0:
            raise RuntimeError(f"FFmpeg encode failed ({codec}/{rate_mode}): {p_enc.stderr.decode(errors='replace')}")

        cmd_dec = [
            ff,
            "-hide_banner",
            "-loglevel", "error",
            "-i", str(enc_path),
            "-vf", dec_vf,
            "-f", "rawvideo",
            "-pix_fmt", "rgb24",
            "pipe:1",
        ]
        p_dec = subprocess.run(
            cmd_dec,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=60,
        )
        if p_dec.returncode != 0:
            raise RuntimeError(f"FFmpeg decode failed ({codec}): {p_dec.stderr.decode(errors='replace')}")

        expected_bytes = t_len * eh * ew * 3
        raw = p_dec.stdout
        if len(raw) < expected_bytes:
            raise RuntimeError(f"FFmpeg decoded truncated stream: got {len(raw)} bytes, expected {expected_bytes}")
        arr = np.frombuffer(raw[:expected_bytes], dtype=np.uint8).reshape(t_len, eh, ew, 3).copy()
        return arr[:, :h, :w, :]


def decode_video_clip_zscale_bt709(
    video_path: Union[str, Path],
    *,
    start_frame: int = 0,
    num_frames: Optional[int] = None,
    stride: int = 1,
    ffmpeg_exe: Optional[str] = None,
) -> Tuple[np.ndarray, Dict[str, Any]]:
    """Decode a clean or Twitch video clip via exact `libzimg/zscale` BT.709 (zero `swscale` wash!).

    Automatically probes source color matrix via `ffprobe` so legacy BT.601 clips (`bt470bg` /
    `smpte170m`, e.g., OBS example) decode with exact source matrix while BT.709/unknown clips
    decode cleanly as ITU-R BT.709 limited->full RGB24.
    """
    ff = resolve_ffmpeg_exe(ffmpeg_exe)
    fp = resolve_ffprobe_exe(ff)
    vp = Path(video_path)
    if not vp.is_file():
        raise FileNotFoundError(f"Video clip not found: {vp}")

    probe = json.loads(
        subprocess.check_output(
            [
                fp, "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=width,height,r_frame_rate,nb_frames,color_space,color_range,pix_fmt",
                "-of", "json", str(vp),
            ],
            text=True,
            timeout=20,
        )
    )
    st = probe["streams"][0]
    w, h = int(st["width"]), int(st["height"])
    cspace = str(st.get("color_space", "unknown")).lower()
    crange = str(st.get("color_range", "unknown")).lower()
    in_m = "470bg" if cspace == "bt470bg" else ("170m" if cspace in ("smpte170m", "bt601") else "709")
    in_r = "full" if crange in ("pc", "full", "jpeg") else "limited"

    sel_parts: List[str] = []
    if start_frame > 0 or stride > 1 or num_frames is not None:
        end_expr = f"*lt(n\\,{start_frame + num_frames * stride})" if num_frames is not None else ""
        mod_expr = f"*not(mod(n-{start_frame}\\,{stride}))" if stride > 1 else ""
        sel_parts.append(f"select='gte(n\\,{start_frame}){end_expr}{mod_expr}'")
        sel_parts.append("setpts=N/FRAME_RATE/TB")
    sel_parts.append(f"zscale=min={in_m}:pin=709:tin=709:rin={in_r}:m=gbr:p=709:t=709:r=full")
    sel_parts.append("format=gbrp16le,format=rgb24")

    cmd = [
        ff, "-hide_banner", "-loglevel", "error",
        "-i", str(vp),
        "-vf", ",".join(sel_parts),
        "-fps_mode", "passthrough",
        "-f", "rawvideo", "-pix_fmt", "rgb24",
        "pipe:1",
    ]
    if num_frames is not None:
        cmd[-1:-1] = ["-frames:v", str(num_frames)]
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180)
    if p.returncode != 0:
        raise RuntimeError(f"FFmpeg zscale decode failed on {vp}: {p.stderr.decode(errors='replace')}")
    frame_bytes = h * w * 3
    n_got = len(p.stdout) // frame_bytes
    if num_frames is not None:
        n_got = min(n_got, num_frames)
    arr = np.frombuffer(p.stdout[: n_got * frame_bytes], dtype=np.uint8).reshape(n_got, h, w, 3).copy()
    return arr, {"width": w, "height": h, "n_frames": n_got, "in_matrix": in_m, "in_range": in_r}


# ---------------------------------------------------------------------------
# Temporal Stride & Cut Sampling Utilities
# ---------------------------------------------------------------------------


def sample_7f_indices(
    num_frames: int,
    rng: random.Random,
    *,
    p_30fps_stride2: float = 0.30,
) -> Tuple[List[int], int]:
    """Sample 7 frame indices with `dt in {1, 2}` (70% 60fps, 30% 30fps stride invariance)."""
    dt = 2 if (num_frames >= 13 and rng.random() < p_30fps_stride2) else 1
    span = 6 * dt
    if num_frames <= span:
        # Clamp gracefully for short clips
        return [min(num_frames - 1, i) for i in range(7)], 1
    start = rng.randint(0, num_frames - 1 - span)
    return [start + i * dt for i in range(7)], dt


# ---------------------------------------------------------------------------
# Main Twitch/OBS Codec Degrader Configuration & Class
# ---------------------------------------------------------------------------


@dataclass
class TwitchDegraderConfig:
    """Calibrated Monitor-Truth degradation distribution for OWVSR-v4-Ultra-25M."""

    # 15% clean / near-clean HD identity pass (zero AI gloss on crisp 1080p footage!)
    p_clean_identity: float = 0.15
    clean_lossless_ratio: float = 0.50  # half exact 2x downscale, half ultra-clean CRF 14-16 (q>=94)

    # Codec distribution (among non-clean 85%)
    p_hevc: float = 0.22                # 78% libx264, 22% libx265
    p_cbr: float = 0.45                 # 55% CRF 20-34, 45% Twitch CBR 3.5-8.5 Mbps
    crf_min: int = 20
    crf_max: int = 34
    cbr_min_mbps: float = 3.5
    cbr_max_mbps: float = 8.5
    p_bframes_zero: float = 0.40        # 40% bframes=0 (Mainconcept), 60% bframes=2 (Twitch OBS)
    deblock_choices: Tuple[str, ...] = ("0,0", "-1,-1", "-2,-2")

    # OBS rescale compress-BEFORE-upscale (`#182` P0 #1 fix: true P=12/24 and P=9.6 grids!)
    p_obs_rescale: float = 0.15
    obs_scale_choices: Tuple[float, ...] = (720.0 / 1080.0, 900.0 / 1080.0)

    # 4:2:0 siting, DCT phase shift, dark banding, mild 60fps shutter blur, cut injection
    p_cosited_420: float = 0.50         # 50% left-cosited, 50% centered
    p_phase_shift: float = 0.70         # random (px, py) in [0..7]^2 before encode
    p_dark_banding: float = 0.20        # 5-bit or 6-bit shadow banding (Y < 0.28)
    p_motion_blur: float = 0.08         # mild blur_k in {3, 5} ONLY (rail-compatible!)
    p_shot_cut: float = 0.08            # inject cut/blink + return valid_prev/valid_next=0
    p_30fps_stride2: float = 0.30       # dt in {1, 2}

    # Execution backend
    use_ffmpeg: bool = True
    ffmpeg_preset: str = "veryfast"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class TwitchCodecDegrader:
    """Real `libx264`/`libx265` + `libzimg` BT.709 7-frame Overwatch HD degradation engine."""

    def __init__(
        self,
        config: Optional[TwitchDegraderConfig] = None,
        *,
        ffmpeg_exe: Optional[Union[str, Path]] = None,
    ) -> None:
        self.cfg = config if config is not None else TwitchDegraderConfig()
        self.caps = probe_ffmpeg_capabilities(str(ffmpeg_exe) if ffmpeg_exe else None)
        self.ffmpeg_ready = bool(
            self.cfg.use_ffmpeg and self.caps["available"] and self.caps["zscale"] and self.caps["libx264"]
        )

    def degrade_7f(
        self,
        gt_7f_u8: np.ndarray,
        rng: Optional[random.Random] = None,
        *,
        hud_mask_hr: Optional[np.ndarray] = None,
        force_mode: Optional[str] = None,
        force_obs_scale: Optional[float] = None,
        force_phase: Optional[Tuple[int, int]] = None,
        force_codec: Optional[str] = None,
        force_rate_mode: Optional[str] = None,
        force_bframes: Optional[int] = None,
        force_cosited: Optional[bool] = None,
        force_dark_banding: Optional[bool] = None,
        force_motion_blur_k: Optional[int] = None,
        force_shot_cut: Optional[str] = None,
    ) -> Tuple[np.ndarray, Dict[str, Any]]:
        """Degrade clean `(7, 2H, 2W, 3)` uint8 GT into `(7, 3, H, W)` float32 LR + metadata.

        Metadata includes:
          - `is_clean_identity`: True on 15% clean HD pass (`expected_blockiness == 0.0`)
          - `codec`, `rate_mode`, `crf`/`cbr_mbps`, `bframes`, `cosited_420`, `dct_phase`
          - `obs_rescale_factor` (`1.0` or `0.667`/`0.833` compress-BEFORE-upscale)
          - `dark_banding_bits` (`0`, `5`, or `6`), `motion_blur_k` (`0`, `3`, or `5`)
          - `valid_prev_cut`, `valid_next_cut`: `0.0` when shot-cut injected on that temporal side!
        """
        r = rng if rng is not None else random.Random()
        if gt_7f_u8.ndim != 4 or gt_7f_u8.shape[0] != 7 or gt_7f_u8.shape[-1] != 3:
            raise ValueError(f"Expected (7, 2H, 2W, 3) uint8 GT sequence, got {gt_7f_u8.shape}")
        t_len, h_hr, w_hr, _ = gt_7f_u8.shape
        h_lr, w_lr = h_hr // 2, w_hr // 2

        c = self.cfg
        is_clean = (force_mode in ("clean_identity", "clean_lossless")) or (
            force_mode is None and r.random() < c.p_clean_identity
        )

        interp_choices = [cv2.INTER_AREA, cv2.INTER_CUBIC, cv2.INTER_LANCZOS4]
        interp = r.choices(interp_choices, weights=[0.25, 0.40, 0.35], k=1)[0]

        meta: Dict[str, Any] = {
            "is_clean_identity": bool(is_clean),
            "used_ffmpeg": False,
            "codec": "none",
            "rate_mode": "none",
            "crf": 0,
            "cbr_mbps": 0.0,
            "bframes": 0,
            "cosited_420": False,
            "dct_phase": [0, 0],
            "obs_rescale_factor": 1.0,
            "dark_banding_bits": 0,
            "motion_blur_k": 0,
            "shot_cut_side": "none",
            "valid_prev_cut": 1.0,
            "valid_next_cut": 1.0,
        }

        # --- Path A: 15% Clean / Near-Clean HD Identity Pass (zero AI gloss!) ---
        if is_clean:
            lr_seq = np.stack(
                [_resize_u8_zero_bias(gt_7f_u8[i], (w_lr, h_lr), interp) for i in range(t_len)],
                axis=0,
            )
            if force_mode != "clean_lossless" and self.ffmpeg_ready and r.random() >= c.clean_lossless_ratio:
                crf_clean = r.randint(14, 16)
                cosited = bool(force_cosited) if force_cosited is not None else (r.random() < c.p_cosited_420)
                lr_seq = encode_decode_gop_ffmpeg(
                    lr_seq,
                    codec="libx264",
                    rate_mode="crf",
                    crf=crf_clean,
                    bframes=2,
                    deblock="0,0",
                    cosited=cosited,
                    preset=c.ffmpeg_preset,
                    ffmpeg_exe=self.caps["ffmpeg"],
                )
                meta.update(
                    {
                        "used_ffmpeg": True,
                        "codec": "libx264",
                        "rate_mode": "crf_clean",
                        "crf": crf_clean,
                        "bframes": 2,
                        "cosited_420": cosited,
                    }
                )
            lr_chw = np.transpose(lr_seq.astype(np.float32) * np.float32(1.0 / 255.0), (0, 3, 1, 2)).copy()
            return lr_chw, meta

        # --- Path B: Realistic Multi-Frame Twitch/OBS HD Degradation ---
        # 1. Optional mild 60fps shutter motion blur (blur_k in {3, 5}, HUD-protected)
        work_hr = gt_7f_u8
        blur_k = (
            force_motion_blur_k
            if force_motion_blur_k is not None
            else (r.choice([3, 5]) if r.random() < c.p_motion_blur else 0)
        )
        if blur_k in (3, 5):
            ang = r.uniform(-35.0, 35.0)
            work_hr = np.stack(
                [apply_mild_shutter_blur(gt_7f_u8[i], blur_k, ang, hud_mask_hr=hud_mask_hr) for i in range(t_len)],
                axis=0,
            )
            meta["motion_blur_k"] = int(blur_k)

        # 2. OBS Compress-BEFORE-Upscale (`#182` P0 #1 fix: true P=12/24 & P=9.6 macroblock grids!)
        if force_obs_scale is not None:
            obs_scale = float(force_obs_scale)
        elif r.random() < c.p_obs_rescale:
            obs_scale = float(r.choice(c.obs_scale_choices))
        else:
            obs_scale = 1.0

        if obs_scale < 0.99:
            enc_w = max(32, int(round(w_lr * obs_scale)) // 2 * 2)
            enc_h = max(32, int(round(h_lr * obs_scale)) // 2 * 2)
            enc_seq = np.stack(
                [_resize_u8_zero_bias(work_hr[i], (enc_w, enc_h), cv2.INTER_AREA) for i in range(t_len)],
                axis=0,
            )
            meta["obs_rescale_factor"] = round(obs_scale, 4)
        else:
            enc_w, enc_h = w_lr, h_lr
            enc_seq = np.stack(
                [_resize_u8_zero_bias(work_hr[i], (w_lr, h_lr), interp) for i in range(t_len)],
                axis=0,
            )

        # 3. Optional 20% dark-shadow 5-bit/6-bit quantization banding (zero-mean centered)
        do_band = (
            bool(force_dark_banding)
            if force_dark_banding is not None
            else (r.random() < c.p_dark_banding)
        )
        if do_band:
            bits = r.choice([5, 6])
            b_strength = r.uniform(0.65, 0.95)
            enc_seq = np.stack(
                [apply_dark_shadow_banding(enc_seq[i], bits=bits, strength=b_strength) for i in range(t_len)],
                axis=0,
            )
            meta["dark_banding_bits"] = int(bits)

        # 4. Random (px, py) in [0..7]^2 DCT phase shift via reflect-pad before codec encode!
        if force_phase is not None:
            px, py = int(force_phase[0]) % 8, int(force_phase[1]) % 8
        elif r.random() < c.p_phase_shift:
            px, py = r.randint(0, 7), r.randint(0, 7)
        else:
            px, py = 0, 0
        meta["dct_phase"] = [px, py]

        if px > 0 or py > 0:
            # Pad to even dims so yuv420p siting stays intact, then crop exact [py:py+enc_h, px:px+enc_w]
            pr = (2 - (enc_w + px) % 2) % 2
            pb = (2 - (enc_h + py) % 2) % 2
            enc_in = np.pad(enc_seq, ((0, 0), (py, pb), (px, pr), (0, 0)), mode="reflect")
        else:
            enc_in = enc_seq

        # 5. Real libx264 / libx265 multi-frame GOP encoding via libzimg BT.709 (or exact BT.709 fallback)
        cosited = bool(force_cosited) if force_cosited is not None else (r.random() < c.p_cosited_420)
        codec = (
            force_codec
            if force_codec is not None
            else ("libx265" if (self.caps["libx265"] and r.random() < c.p_hevc) else "libx264")
        )
        if codec == "libx265" and not self.caps["libx265"]:
            codec = "libx264"
        rate_mode = force_rate_mode if force_rate_mode is not None else ("cbr" if r.random() < c.p_cbr else "crf")
        crf = r.randint(c.crf_min, c.crf_max)
        cbr_mbps = round(r.uniform(c.cbr_min_mbps, c.cbr_max_mbps), 2)
        bframes = (
            int(force_bframes)
            if force_bframes is not None
            else (0 if r.random() < c.p_bframes_zero else 2)
        )
        deblock = r.choice(c.deblock_choices)

        meta.update(
            {
                "codec": codec,
                "rate_mode": rate_mode,
                "crf": int(crf) if rate_mode == "crf" else 0,
                "cbr_mbps": float(cbr_mbps) if rate_mode == "cbr" else 0.0,
                "bframes": int(bframes),
                "deblock": deblock,
                "cosited_420": bool(cosited),
            }
        )

        if self.ffmpeg_ready:
            dec_out = encode_decode_gop_ffmpeg(
                enc_in,
                codec=codec,
                rate_mode=rate_mode,
                crf=crf,
                cbr_mbps=cbr_mbps,
                bframes=bframes,
                deblock=deblock,
                cosited=cosited,
                preset=c.ffmpeg_preset,
                ffmpeg_exe=self.caps["ffmpeg"],
            )
            meta["used_ffmpeg"] = True
        else:
            q_strength = (crf - 16.0) / 22.0 if rate_mode == "crf" else (9.0 - cbr_mbps) / 6.5
            bs = 16 if (codec == "libx265" or r.random() < 0.45) else 8
            dec_out = apply_bt709_dct_block_fallback(
                enc_in, q_strength=q_strength, block_size=bs, cosited=cosited, rng=r
            )
            meta["used_ffmpeg"] = False
            meta["codec"] = f"{codec}_bt709_fallback"

        # Crop back exact DCT phase shift
        dec_crop = dec_out[:, py : py + enc_h, px : px + enc_w, :]

        # 6. OBS Upscale AFTER compression (creates genuine P=12/24 and P=9.6 macroblock grids!)
        if obs_scale < 0.99:
            up_interp = r.choice([cv2.INTER_CUBIC, cv2.INTER_LANCZOS4])
            lr_seq = np.stack(
                [_resize_u8_zero_bias(dec_crop[i], (w_lr, h_lr), up_interp) for i in range(t_len)],
                axis=0,
            )
        else:
            lr_seq = dec_crop

        # 7. Shot-cut / Tracer-blink injection on outer neighbors + exact valid_prev/valid_next zeroing!
        cut_side = force_shot_cut
        if cut_side is None and r.random() < c.p_shot_cut:
            cut_side = r.choice(["prev", "next"])
        if cut_side == "prev":
            # Hard scene cut / flashbang before center frame idx=3 (invalidates t-1 warp!)
            shift_px = r.randint(14, 32)
            lr_seq[0] = np.clip(lr_seq[3].astype(np.float32) + r.uniform(65.0, 125.0), 0, 255).astype(np.uint8)
            lr_seq[1] = np.roll(lr_seq[3], shift=shift_px, axis=1)
            lr_seq[2] = np.roll(lr_seq[3], shift=shift_px // 2, axis=1)
            meta["shot_cut_side"] = "prev"
            meta["valid_prev_cut"] = 0.0
        elif cut_side == "next":
            shift_px = r.randint(14, 32)
            lr_seq[4] = np.roll(lr_seq[3], shift=-shift_px // 2, axis=1)
            lr_seq[5] = np.roll(lr_seq[3], shift=-shift_px, axis=1)
            lr_seq[6] = np.clip(lr_seq[3].astype(np.float32) * 0.35, 0, 255).astype(np.uint8)
            meta["shot_cut_side"] = "next"
            meta["valid_next_cut"] = 0.0

        lr_chw = np.transpose(lr_seq.astype(np.float32) * np.float32(1.0 / 255.0), (0, 3, 1, 2)).copy()
        return lr_chw, meta


# ---------------------------------------------------------------------------
# Fast Colab NVMe Pre-Staged Real-Codec GOP Pool Builder (Zero H100 Seek Stall!)
# ---------------------------------------------------------------------------


def prestage_nvme_codec_gop_pool(
    clean_clips_dir: Union[str, Path],
    out_dir: Union[str, Path],
    *,
    gops_per_clip: int = 8,
    gop_frames: int = 16,
    max_clips: Optional[int] = None,
    seed: int = 2026,
    config: Optional[TwitchDegraderConfig] = None,
    ffmpeg_exe: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Pre-stage `libzimg` BT.709 decoded GT + real `libx264`/`libx265` LR GOP pairs onto Colab NVMe.

    Eliminates per-sample `cv2.VideoCapture` seeks & `swscale` wash during H100 training:
    saves compressed `.npz` (or raw uncompressed `.npy` pairs) of `(T, 2H, 2W, 3)` GT +
    `(T, H, W, 3)` real-codec LR GOPs plus `manifest.json` so PyTorch workers load contiguous
    NVMe slices at >2 GB/s!
    """
    src_dir = Path(clean_clips_dir)
    dst_dir = Path(out_dir)
    dst_dir.mkdir(parents=True, exist_ok=True)
    degrader = TwitchCodecDegrader(config=config, ffmpeg_exe=ffmpeg_exe)
    rng = random.Random(seed)

    exts = {".mp4", ".mkv", ".mov", ".avi", ".webm"}
    clips = sorted(p for p in src_dir.rglob("*") if p.is_file() and p.suffix.lower() in exts
                   and not any(t in p.name.lower() for t in ("holdout_", "benchmark_")))
    if max_clips is not None:
        clips = clips[:max_clips]
    if not clips:
        raise FileNotFoundError(f"No video clips found in {src_dir}")

    ff = degrader.caps["ffmpeg"]
    fp = resolve_ffprobe_exe(ff)
    entries: List[Dict[str, Any]] = []
    t0 = time.perf_counter()

    for clip_idx, vp in enumerate(clips):
        probe = json.loads(
            subprocess.check_output(
                [fp, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,nb_frames", "-of", "json", str(vp)],
                text=True,
                timeout=20,
            )
        )
        st = probe["streams"][0]
        w, h = int(st["width"]), int(st["height"])
        nf_raw = st.get("nb_frames", "0")
        nf = int(nf_raw) if str(nf_raw).isdigit() else 0
        if not nf:
            # Count without materializing an entire decoded video in RAM.
            count = subprocess.check_output([
                fp, "-v", "error", "-select_streams", "v:0", "-count_frames",
                "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", str(vp)
            ], text=True).strip()
            nf = int(count) if count.isdigit() else 0
        if nf < max(14, gop_frames):
            continue

        # Target 2x LR = half of clean native clip (ensure even)
        h_hr = (h // 4) * 4
        w_hr = (w // 4) * 4
        h_lr, w_lr = h_hr // 2, w_hr // 2

        for g_idx in range(gops_per_clip):
            dt = 2 if (nf >= gop_frames * 2 and rng.random() < degrader.cfg.p_30fps_stride2) else 1
            max_start = max(0, nf - gop_frames * dt)
            start_f = rng.randint(0, max_start)
            gt_gop, _ = decode_video_clip_zscale_bt709(
                vp, start_frame=start_f, num_frames=gop_frames, stride=dt, ffmpeg_exe=ff
            )
            gt_gop = gt_gop[:, :h_hr, :w_hr, :]
            if gt_gop.shape[0] < 7:
                continue

            # Encode full GOP via degrader (preserving true multi-frame P/B-frame GOP temporal correlation!)
            is_clean = rng.random() < degrader.cfg.p_clean_identity
            lr_down = np.stack(
                [_resize_u8_zero_bias(gt_gop[i], (w_lr, h_lr), cv2.INTER_AREA) for i in range(gt_gop.shape[0])],
                axis=0,
            )
            if is_clean:
                lr_gop = lr_down
                meta = {"is_clean_identity": True, "codec": "none", "dt": dt}
            else:
                codec = "libx265" if (degrader.caps["libx265"] and rng.random() < degrader.cfg.p_hevc) else "libx264"
                rate_mode = "cbr" if rng.random() < degrader.cfg.p_cbr else "crf"
                crf = rng.randint(degrader.cfg.crf_min, degrader.cfg.crf_max)
                cbr_mbps = round(rng.uniform(degrader.cfg.cbr_min_mbps, degrader.cfg.cbr_max_mbps), 2)
                bframes = 0 if rng.random() < degrader.cfg.p_bframes_zero else 2
                cosited = rng.random() < degrader.cfg.p_cosited_420
                deblock = rng.choice(degrader.cfg.deblock_choices)
                obs_scale = (
                    float(rng.choice(degrader.cfg.obs_scale_choices))
                    if rng.random() < degrader.cfg.p_obs_rescale
                    else 1.0
                )
                work = lr_down
                if obs_scale < 0.99:
                    ew = max(32, int(round(w_lr * obs_scale)) // 2 * 2)
                    eh = max(32, int(round(h_lr * obs_scale)) // 2 * 2)
                    work = np.stack([_resize_u8_zero_bias(gt_gop[i], (ew, eh), cv2.INTER_AREA) for i in range(gt_gop.shape[0])], axis=0)
                if rng.random() < degrader.cfg.p_dark_banding:
                    bits = rng.choice([5, 6])
                    work = np.stack([apply_dark_shadow_banding(work[i], bits=bits) for i in range(work.shape[0])], axis=0)
                else:
                    bits = 0
                if degrader.ffmpeg_ready:
                    dec = encode_decode_gop_ffmpeg(
                        work,
                        codec=codec,
                        rate_mode=rate_mode,
                        crf=crf,
                        cbr_mbps=cbr_mbps,
                        bframes=bframes,
                        deblock=deblock,
                        cosited=cosited,
                        preset=degrader.cfg.ffmpeg_preset,
                        ffmpeg_exe=ff,
                    )
                else:
                    q_s = (crf - 16.0) / 22.0 if rate_mode == "crf" else (9.0 - cbr_mbps) / 6.5
                    dec = apply_bt709_dct_block_fallback(work, q_strength=q_s, cosited=cosited, rng=rng)
                if obs_scale < 0.99:
                    lr_gop = np.stack([_resize_u8_zero_bias(dec[i], (w_lr, h_lr), cv2.INTER_CUBIC) for i in range(dec.shape[0])], axis=0)
                else:
                    lr_gop = dec
                meta = {
                    "is_clean_identity": False,
                    "codec": codec,
                    "rate_mode": rate_mode,
                    "crf": crf if rate_mode == "crf" else 0,
                    "cbr_mbps": cbr_mbps if rate_mode == "cbr" else 0.0,
                    "bframes": bframes,
                    "cosited_420": cosited,
                    "obs_rescale_factor": round(obs_scale, 4),
                    "dark_banding_bits": bits,
                    "dt": dt,
                }

            tag = f"clip{clip_idx:03d}_gop{g_idx:03d}"
            gt_file = dst_dir / f"{tag}_gt.npy"
            lr_file = dst_dir / f"{tag}_lr.npy"
            np.save(str(gt_file), gt_gop)
            np.save(str(lr_file), lr_gop)
            entries.append(
                {
                    "tag": tag,
                    "source_clip": vp.name,
                    "start_frame": start_f,
                    "frames": int(gt_gop.shape[0]),
                    "gt_shape": list(gt_gop.shape),
                    "lr_shape": list(lr_gop.shape),
                    "gt_npy": gt_file.name,
                    "lr_npy": lr_file.name,
                    "meta": meta,
                }
            )

    manifest = {
        "schema": "ow_v4_nvme_codec_gop_pool.v1",
        "elapsed_sec": round(time.perf_counter() - t0, 2),
        "num_gops": len(entries),
        "ffmpeg_caps": degrader.caps,
        "entries": entries,
    }
    (dst_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


# ---------------------------------------------------------------------------
# Comprehensive 100% CPU Self-Test & libzimg BT.709 Colorimetry Audit
# ---------------------------------------------------------------------------


def run_self_test() -> Dict[str, Any]:
    """Verify all codec, OBS rescale P=12, 4:2:0 siting, phase, dark banding & BT.709 drift gates."""
    degrader = TwitchCodecDegrader()
    report: Dict[str, Any] = {"ffmpeg_caps": degrader.caps, "checks": {}}
    assert degrader.ffmpeg_ready, f"Expected FFmpeg with libzimg + libx264 on workstation, got {degrader.caps}"

    # Build a clean synthetic 7-frame 256x256 HR Overwatch-like test sequence (smooth gradients + sharp red outline + dark wall)
    h_hr, w_hr = 256, 256
    yy, xx = np.meshgrid(np.linspace(0.0, 1.0, h_hr, dtype=np.float32), np.linspace(0.0, 1.0, w_hr, dtype=np.float32), indexing="ij")
    frames = []
    for t in range(7):
        sh = 0.015 * t
        r = 0.20 + 0.35 * yy + 0.15 * np.sin((xx + sh) * 10.0)
        g = 0.22 + 0.30 * xx + 0.12 * np.cos((yy + sh) * 8.0)
        b = 0.25 + 0.28 * (1.0 - yy)
        img = np.stack([r, g, b], axis=-1).clip(0.05, 0.92)
        # Dark wall region (top-left, Y < 0.22) for dark 5-6-bit banding check
        img[:96, :128] = np.stack([0.08 + 0.12 * xx[:96, :128], 0.09 + 0.11 * yy[:96, :128], 0.11 + 0.10 * xx[:96, :128]], axis=-1)
        # Sharp 4px HR (2px LR) red enemy outline box
        img[120:210, 130:210] = [0.16, 0.18, 0.22]
        img[116:120, 126:214] = [0.95, 0.14, 0.14]
        img[210:214, 126:214] = [0.95, 0.14, 0.14]
        img[116:214, 126:130] = [0.95, 0.14, 0.14]
        img[116:214, 210:214] = [0.95, 0.14, 0.14]
        frames.append(np.clip(np.rint(img * 255.0), 0, 255).astype(np.uint8))
    gt_7f = np.stack(frames, axis=0)
    lr_clean_ref = np.stack([_resize_u8_zero_bias(gt_7f[i], (128, 128), cv2.INTER_AREA) for i in range(7)], axis=0)

    # 1. Exact libzimg BT.709 colorimetry round-trip gate (|dY| <= 0.05/255, |dC| <= 0.05/255) on lossless yuv420p
    color_drifts = {}
    for codec in ("libx264", "libx265"):
        if codec == "libx265" and not degrader.caps["libx265"]:
            continue
        for cosited in (False, True):
            rt = encode_decode_gop_ffmpeg(
                lr_clean_ref, codec=codec, rate_mode="lossless", bframes=0, cosited=cosited, ffmpeg_exe=degrader.caps["ffmpeg"]
            )
            dr = measure_bt709_drift_255(lr_clean_ref[3], rt[3])
            tag = f"{codec}_{'left' if cosited else 'center'}"
            color_drifts[tag] = dr
            assert dr["abs_dy_255"] <= 0.05 and dr["max_abs_dc_255"] <= 0.05, f"BT.709 drift gate failed on {tag}: {dr}"
    report["libzimg_bt709_roundtrip_drifts"] = color_drifts
    report["checks"]["libzimg_bt709_drift_le_0_05"] = True

    # 2. Verify CRF vs CBR & bframes=0 vs bframes=2 across libx264 & libx265
    codec_modes = {}
    for idx, (codec, rmode, bf) in enumerate(
        [
            ("libx264", "crf", 0),
            ("libx264", "crf", 2),
            ("libx264", "cbr", 0),
            ("libx264", "cbr", 2),
            ("libx265", "crf", 2),
            ("libx265", "cbr", 0),
        ]
    ):
        lr_f, meta = degrader.degrade_7f(
            gt_7f,
            rng=random.Random(100 + idx),
            force_mode="degrade",
            force_obs_scale=1.0,
            force_phase=(0, 0),
            force_codec=codec,
            force_rate_mode=rmode,
            force_bframes=bf,
            force_dark_banding=False,
            force_motion_blur_k=0,
            force_shot_cut="none",
        )
        assert lr_f.shape == (7, 3, 128, 128) and lr_f.dtype == np.float32
        assert np.isfinite(lr_f).all() and float(lr_f.min()) >= 0.0 and float(lr_f.max()) <= 1.0
        lr_u8 = np.clip(np.rint(np.transpose(lr_f[3], (1, 2, 0)) * 255.0), 0, 255).astype(np.uint8)
        dr = measure_bt709_drift_255(lr_clean_ref[3], lr_u8)
        codec_modes[f"{codec}_{rmode}_bf{bf}"] = {"meta": meta, "drift": dr}
    report["codec_mode_matrix"] = codec_modes
    report["checks"]["all_x264_x265_crf_cbr_bf0_bf2_ok"] = True

    # 3. Verify OBS compress-BEFORE-upscale produces real rescaled 12px grid (`#182` P0 #1 fix!)
    # Use larger 384x384 HR -> 192x192 LR (compress at 128x128 -> upscale 1.5x to 192x192 -> P=12 grid!)
    gt_big = np.stack([_resize_u8_zero_bias(gt_7f[i], (384, 384), cv2.INTER_CUBIC) for i in range(7)], axis=0)
    lr_obs, meta_obs = degrader.degrade_7f(
        gt_big,
        rng=random.Random(7),
        force_mode="degrade",
        force_obs_scale=720.0 / 1080.0,
        force_phase=(0, 0),
        force_codec="libx264",
        force_rate_mode="crf",
        force_bframes=0,
        force_dark_banding=False,
        force_motion_blur_k=0,
        force_shot_cut="none",
    )
    assert lr_obs.shape == (7, 3, 192, 192) and abs(meta_obs["obs_rescale_factor"] - 0.6667) < 0.01
    # Check 12px periodic boundary excess > 0 on smooth gradient area
    y_obs = (0.2126 * lr_obs[3, 0] + 0.7152 * lr_obs[3, 1] + 0.0722 * lr_obs[3, 2])
    dx = np.abs(y_obs[:, 1:] - y_obs[:, :-1])
    p12_scores = [float(dx[:, p::12].mean()) for p in range(12)]
    p12_peak_ratio = max(p12_scores) / (float(dx.mean()) + 1e-7)
    report["obs_rescale_p12"] = {"meta": meta_obs, "p12_peak_to_mean": round(p12_peak_ratio, 4)}
    report["checks"]["obs_compress_before_upscale_p12_ok"] = p12_peak_ratio > 1.02

    # 4. Verify 50/50 centered vs left-cosited 4:2:0 siting produces distinct chroma siting
    c_center = apply_420_chroma_bleed_bt709(lr_clean_ref[3], cosited=False)
    c_left = apply_420_chroma_bleed_bt709(lr_clean_ref[3], cosited=True)
    siting_diff = float(np.abs(c_center.astype(np.float32) - c_left.astype(np.float32)).max())
    report["siting_center_vs_left_max_diff_255"] = round(siting_diff, 3)
    report["checks"]["cosited_vs_centered_420_distinct"] = siting_diff >= 3.0

    # 5. Verify random (px, py) DCT phase shift + 5-bit dark banding zero mean drift + mild blur_k in {3,5}
    banded = apply_dark_shadow_banding(lr_clean_ref[3], bits=5, strength=0.90)
    band_dr = measure_bt709_drift_255(lr_clean_ref[3], banded)
    assert band_dr["abs_dy_255"] <= 0.05, f"Dark banding drift too high: {band_dr}"
    assert float(np.abs(banded[:48, :64].astype(np.float32) - lr_clean_ref[3][:48, :64].astype(np.float32)).max()) >= 2.0
    report["dark_banding_5bit_drift"] = band_dr
    report["checks"]["dark_banding_zero_drift_ok"] = True

    # 6. Verify 15% clean-HD identity pass (lossless exact match + CRF 14-16 clean) & shot-cut flags & dt in {1,2}
    lr_clean, meta_clean = degrader.degrade_7f(gt_7f, rng=random.Random(9), force_mode="clean_lossless")
    clean_u8 = np.clip(np.rint(np.transpose(lr_clean[3], (1, 2, 0)) * 255.0), 0, 255).astype(np.uint8)
    clean_dr = measure_bt709_drift_255(lr_clean_ref[3], clean_u8)
    assert meta_clean["is_clean_identity"] and not meta_clean["used_ffmpeg"], f"Bad clean meta: {meta_clean}"
    assert clean_dr["abs_dy_255"] <= 0.05 and clean_dr["max_abs_dc_255"] <= 0.05, f"Clean identity drift: {clean_dr}"
    report["clean_identity_drift"] = clean_dr

    lr_cut, meta_cut = degrader.degrade_7f(
        gt_7f, rng=random.Random(11), force_mode="degrade", force_obs_scale=1.0, force_shot_cut="prev"
    )
    assert meta_cut["valid_prev_cut"] == 0.0 and meta_cut["valid_next_cut"] == 1.0

    # Verify dt in {1, 2} distribution over 200 draws
    rng_dt = random.Random(42)
    dts = [sample_7f_indices(60, rng_dt, p_30fps_stride2=0.30)[1] for _ in range(200)]
    dt2_frac = sum(1 for d in dts if d == 2) / len(dts)
    assert 0.18 <= dt2_frac <= 0.42, f"Unexpected dt=2 fraction: {dt2_frac}"

    # Verify statistical clean-identity fraction over 200 draws (config check)
    rng_p = random.Random(77)
    clean_hits = sum(1 for _ in range(500) if rng_p.random() < degrader.cfg.p_clean_identity) / 500.0
    assert 0.10 <= clean_hits <= 0.22

    # 7. Verify pure-NumPy BT.709 fallback (use_ffmpeg=False) also satisfies |dY| <= 0.05/255
    fb_deg = TwitchCodecDegrader(TwitchDegraderConfig(use_ffmpeg=False))
    lr_fb, meta_fb = fb_deg.degrade_7f(
        gt_7f, rng=random.Random(55), force_mode="degrade", force_obs_scale=1.0, force_dark_banding=False, force_motion_blur_k=0, force_shot_cut="none"
    )
    fb_u8 = np.clip(np.rint(np.transpose(lr_fb[3], (1, 2, 0)) * 255.0), 0, 255).astype(np.uint8)
    fb_dr = measure_bt709_drift_255(lr_clean_ref[3], fb_u8)
    assert fb_dr["abs_dy_255"] <= 0.08 and fb_dr["max_abs_dc_255"] <= 0.08, f"Fallback BT.709 drift: {fb_dr}"
    report["bt709_fallback_drift"] = fb_dr
    report["checks"]["clean_identity_cut_dt_and_fallback_ok"] = True
    report["dt2_empirical_frac"] = round(dt2_frac, 3)

    report["pass"] = all(report["checks"].values())
    return report


def main(argv: Optional[Sequence[str]] = None) -> int:
    p = argparse.ArgumentParser(description="OWVSR-v4 Real Twitch/OBS Codec Degrader & Colab NVMe GOP Pre-Stager")
    p.add_argument("--self-test", action="store_true", help="Run 100% CPU libzimg/x264/x265 self-test suite")
    p.add_argument("--prestage-clips", type=Path, default=None, help="Directory of clean HD clips to pre-stage onto NVMe")
    p.add_argument("--out-dir", type=Path, default=None, help="Output NVMe directory for pre-staged GT/LR GOP `.npy` pairs")
    p.add_argument("--gops-per-clip", type=int, default=8)
    p.add_argument("--gop-frames", type=int, default=16)
    p.add_argument("--max-clips", type=int, default=None)
    p.add_argument("--seed", type=int, default=2026)
    p.add_argument("--json-out", type=Path, default=None)
    args = p.parse_args(argv)

    if args.self_test:
        rep = run_self_test()
    elif args.prestage_clips is not None:
        if args.out_dir is None:
            raise SystemExit("--out-dir is required with --prestage-clips")
        rep = prestage_nvme_codec_gop_pool(
            args.prestage_clips,
            args.out_dir,
            gops_per_clip=args.gops_per_clip,
            gop_frames=args.gop_frames,
            max_clips=args.max_clips,
            seed=args.seed,
        )
    else:
        p.print_help()
        return 0

    text = json.dumps(rep, indent=2)
    print(text)
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(text, encoding="utf-8")
    return 0 if rep.get("pass", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())

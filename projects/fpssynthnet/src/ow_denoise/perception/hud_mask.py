"""Overwatch-specific HUD, Killfeed, Crosshair, and Outline Semantic Masker.

Pure-PyTorch, resolution-adaptive semantic masking for Overwatch 1 & Overwatch 2
restoration pipelines (synthesizing GameUpV2 + Real-ESRGAN without garbling HUD
text, smearing changing numbers, or washing out thin red/cyan player outlines).

Primary entry point:
    compute_hud_masks(frames_window, ...) -> dict[str, torch.Tensor]

Returned dictionary (all float32 tensors in [0.0, 1.0]):
    - ``hud_static_mask``: Temporal persistence + adaptive 16:9 Overwatch UI layout
      priors (bottom-left hero/HP/shield, bottom-center ult circle, bottom-right
      abilities/ammo, top-center objective bar, center reticle/crosshair, optional
      spectator top roster). Handles letterboxed montages and streamer facecams.
    - ``hud_text_mask``: Dynamic top-right killfeed pills/text, center-lower
      elimination banners, HUD numerals, chat lines, telemetry, floating
      nameplates, and crisp high-contrast UI glyphs (OW1 & OW2 layouts).
    - ``outline_mask``: Chromatic + thin-contour detector for Overwatch enemy red
      outlines (``R >> G,B``), ally cyan/blue outlines, floating healthbars, and
      optional auto-detected colorblind yellow/magenta enemy outlines.
    - ``hud_protect_mask``: Clean, peak-preserving feathered ``[0, 1]`` union mask
      with tunable component weights.

Input / Output Shape Contract:
    - ``(B, T, 3, H, W)`` -> masks of shape ``(B, 1, H_out, W_out)``
    - ``(T, 3, H, W)``    -> masks of shape ``(1, 1, H_out, W_out)``
    - ``(3, H, W)``       -> masks of shape ``(1, H_out, W_out)``
    Values may be float in ``[0, 1]`` or uint8/float in ``[0, 255]`` (RGB order).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
import math
from typing import Any, Sequence

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F


@dataclass
class HudMaskConfig:
    """Tunable parameters for Overwatch semantic HUD/text/outline masking."""

    # Component union weights for hud_protect_mask
    static_weight: float = 1.0
    text_weight: float = 1.0
    outline_weight: float = 0.85

    # Feathering & peak preservation (at 1080p reference height; auto-scaled)
    feather_sigma_1080p: float = 2.0
    core_dilate_1080p: int = 2

    # Temporal persistence tuning
    scene_cut_mad_thresh: float = 0.22
    temporal_static_tau: float = 0.055
    motion_active_thresh: float = 0.025

    # Layout & robustness toggles
    detect_letterbox: bool = True
    suppress_facecam: bool = True
    # Soft skin-aware protection floor applied onto `hud_protect_mask` inside
    # detected streamer facecams (0.35 default prevents ESRGAN porcelain-clay
    # skin collapse while still allowing moderate webcam macroblock cleanup and
    # keeping `hud_static_mask=0` so moving heads/mouths never ghost under flow).
    facecam_protect_floor: float = 0.35
    detect_spectator_bar: bool = True
    enable_colorblind_outlines: bool = True

    # Sensitivity tuning
    static_sensitivity: float = 1.0
    text_sensitivity: float = 1.0
    outline_sensitivity: float = 1.0

    # Performance cap: analyze internally at <= max_work_height (preserving aspect
    # ratio), then bilinearly resample (align_corners=False) to requested output size.
    max_work_height: int = 1080

    # Strict mode (for `hud-strict` preset: slightly stronger protection & wider
    # core dilation on killfeed/crosshair/HUD numerals)
    strict_mode: bool = False

    # Optional custom weights override
    extra_weights: dict[str, float] = field(default_factory=dict)

    @classmethod
    def strict(cls) -> "HudMaskConfig":
        """Preset tuned for `hud-strict` (540p/720p competitive clips)."""
        return cls(
            static_weight=1.0,
            text_weight=1.0,
            outline_weight=0.95,
            feather_sigma_1080p=2.2,
            core_dilate_1080p=3,
            static_sensitivity=1.18,
            text_sensitivity=1.18,
            outline_sensitivity=1.10,
            strict_mode=True,
        )

    @classmethod
    def conservative(cls) -> "HudMaskConfig":
        """Lower false-positive profile for heavy cinematic/VFX montages."""
        return cls(
            static_weight=0.92,
            text_weight=0.95,
            outline_weight=0.78,
            feather_sigma_1080p=2.0,
            core_dilate_1080p=2,
            static_sensitivity=0.88,
            text_sensitivity=0.90,
            outline_sensitivity=0.90,
            strict_mode=False,
        )


# ---------------------------------------------------------------------------
# Pure-PyTorch Morphological & Filtering Primitives (Separable & Exact)
# ---------------------------------------------------------------------------


def _odd_kernel(val: float, minimum: int = 3, maximum: int = 61) -> int:
    k = int(round(val))
    k = max(minimum, min(maximum, k))
    if k % 2 == 0:
        k += 1
    return k


def _pad_replicate_2d(x: torch.Tensor, pad_h: int, pad_w: int) -> torch.Tensor:
    if pad_h == 0 and pad_w == 0:
        return x
    return F.pad(x, (pad_w, pad_w, pad_h, pad_h), mode="replicate")


def _dilate_rect(x: torch.Tensor, kh: int, kw: int) -> torch.Tensor:
    """Separable 2D morphological dilation (exact replicate-equivalent via -inf pad)."""
    out = x
    if kw > 1:
        out = F.max_pool2d(out, kernel_size=(1, kw), stride=1, padding=(0, kw // 2))
    if kh > 1:
        out = F.max_pool2d(out, kernel_size=(kh, 1), stride=1, padding=(kh // 2, 0))
    return out


def _erode_rect(x: torch.Tensor, kh: int, kw: int) -> torch.Tensor:
    """Separable 2D morphological erosion (exact replicate-equivalent via -inf pad)."""
    return -_dilate_rect(-x, kh, kw)


def _open_rect(x: torch.Tensor, kh: int, kw: int) -> torch.Tensor:
    """Morphological opening (erode then dilate)."""
    return _dilate_rect(_erode_rect(x, kh, kw), kh, kw)


def _close_rect(x: torch.Tensor, kh: int, kw: int) -> torch.Tensor:
    """Morphological closing (dilate then erode)."""
    return _erode_rect(_dilate_rect(x, kh, kw), kh, kw)


def _white_tophat(x: torch.Tensor, kh: int, kw: int) -> torch.Tensor:
    """White top-hat: extracts bright structures thinner than (kh, kw)."""
    return (x - _open_rect(x, kh, kw)).clamp_min(0.0)


def _black_tophat(x: torch.Tensor, kh: int, kw: int) -> torch.Tensor:
    """Black top-hat: extracts dark structures thinner than (kh, kw)."""
    return (_close_rect(x, kh, kw) - x).clamp_min(0.0)


def _bipolar_tophat_maxc(x: torch.Tensor, k: int) -> torch.Tensor:
    """Fused white+black top-hat across channels in half the kernel launches."""
    # For x_neg = -x: white_tophat(-x) == -x - open(-x) == close(x) - x == black_tophat(x)!
    stacked = torch.cat([x, -x], dim=1)
    th = (stacked - _open_rect(stacked, k, k)).clamp_min(0.0)
    return th.amax(dim=1, keepdim=True)


def _box_blur(x: torch.Tensor, kh: int, kw: int) -> torch.Tensor:
    """Separable box average with exact replicate boundary."""
    out = x
    if kw > 1:
        pw = kw // 2
        out = F.avg_pool2d(_pad_replicate_2d(out, 0, pw), kernel_size=(1, kw), stride=1)
    if kh > 1:
        ph = kh // 2
        out = F.avg_pool2d(_pad_replicate_2d(out, ph, 0), kernel_size=(kh, 1), stride=1)
    return out


@lru_cache(maxsize=64)
def _cached_gaussian_1d(sigma_q: float, device_str: str, dtype: torch.dtype) -> torch.Tensor:
    device = torch.device(device_str)
    if sigma_q <= 0.05:
        return torch.ones(1, device=device, dtype=dtype)
    radius = max(1, int(math.ceil(2.5 * sigma_q)))
    coords = torch.arange(-radius, radius + 1, device=device, dtype=dtype)
    kernel = torch.exp(-0.5 * (coords / sigma_q) ** 2)
    kernel = kernel / kernel.sum().clamp_min(1e-8)
    return kernel


def _gaussian_blur(x: torch.Tensor, sigma: float) -> torch.Tensor:
    """Separable 2D Gaussian blur for (B, C, H, W) tensor using cached 1D kernels."""
    if sigma <= 0.05:
        return x
    c = x.shape[1]
    k1d = _cached_gaussian_1d(round(float(sigma), 3), str(x.device), x.dtype)
    r = k1d.numel() // 2
    kw = k1d.view(1, 1, 1, -1).expand(c, 1, 1, -1)
    kh = k1d.view(1, 1, -1, 1).expand(c, 1, -1, 1)
    out = F.conv2d(_pad_replicate_2d(x, 0, r), kw, groups=c)
    out = F.conv2d(_pad_replicate_2d(out, r, 0), kh, groups=c)
    return out


def _smoothstep(edge0: float, edge1: float, x: torch.Tensor) -> torch.Tensor:
    if edge1 <= edge0:
        return (x >= edge1).to(x.dtype)
    t = ((x - edge0) / (edge1 - edge0)).clamp(0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _rgb_to_luma(rgb: torch.Tensor) -> torch.Tensor:
    """BT.709 luminance from (..., 3, H, W) RGB tensor in [0, 1]."""
    return (
        0.2126 * rgb[..., 0:1, :, :]
        + 0.7152 * rgb[..., 1:2, :, :]
        + 0.0722 * rgb[..., 2:3, :, :]
    )


@lru_cache(maxsize=16)
def _cached_sobel_kernels(device_str: str, dtype: torch.dtype) -> tuple[torch.Tensor, torch.Tensor]:
    device = torch.device(device_str)
    kx = torch.tensor(
        [[-1.0, 0.0, 1.0], [-2.0, 0.0, 2.0], [-1.0, 0.0, 1.0]],
        device=device,
        dtype=dtype,
    ).view(1, 1, 3, 3) / 4.0
    ky = torch.tensor(
        [[-1.0, -2.0, -1.0], [0.0, 0.0, 0.0], [1.0, 2.0, 1.0]],
        device=device,
        dtype=dtype,
    ).view(1, 1, 3, 3) / 4.0
    return kx, ky


def _sobel_xy(x: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
    """Channel-wise Sobel horizontal (dx) and vertical (dy) derivatives."""
    c = x.shape[1]
    kx, ky = _cached_sobel_kernels(str(x.device), x.dtype)
    padded = _pad_replicate_2d(x, 1, 1)
    dx = F.conv2d(padded, kx.expand(c, 1, 3, 3), groups=c)
    dy = F.conv2d(padded, ky.expand(c, 1, 3, 3), groups=c)
    return dx, dy


# ---------------------------------------------------------------------------
# Active Viewport (Letterbox / Pillarbox) & Adaptive Coordinate Grid
# ---------------------------------------------------------------------------


def _detect_active_viewport(
    luma_seq: torch.Tensor,
    enable: bool,
) -> tuple[list[tuple[int, int, int, int]], torch.Tensor]:
    """Detect persistent cinema letterbox / pillarbox black bars per batch item.

    Args:
        luma_seq: (B, T, 1, H, W) in [0, 1].
        enable: Whether to scan for letterbox/pillarbox bars.

    Returns:
        boxes: list of (x0, y0, x1, y1) exclusive bounds per batch element.
        viewport_mask: (B, 1, H, W) float32 mask (1 inside active game viewport).
    """
    b, t, _, h, w = luma_seq.shape
    device = luma_seq.device
    dtype = luma_seq.dtype

    if not enable or h < 32 or w < 32:
        boxes = [(0, 0, w, h) for _ in range(b)]
        return boxes, torch.ones((b, 1, h, w), device=device, dtype=dtype)

    # Compute max over time so any HUD element or brief bright pixel inside a
    # row prevents it from being misclassified as a black letterbox bar.
    luma_max_t = luma_seq.amax(dim=1).squeeze(1)  # (B, H, W)
    row_mean = luma_max_t.mean(dim=2)  # (B, H)
    row_std = luma_max_t.std(dim=2, unbiased=False)  # (B, H)
    col_mean = luma_max_t.mean(dim=1)  # (B, W)
    col_std = luma_max_t.std(dim=1, unbiased=False)  # (B, W)

    # A row/column is a letterbox bar only if almost completely uniform black.
    row_black = (row_mean < 0.022) & (row_std < 0.022)
    col_black = (col_mean < 0.022) & (col_std < 0.022)

    # Single GPU->CPU sync for row/col flags across entire batch
    rb_cpu = row_black.cpu().tolist()
    cb_cpu = col_black.cpu().tolist()

    boxes: list[tuple[int, int, int, int]] = []
    full_frame = True

    max_y_scan = h // 4
    max_x_scan = w // 4

    for i in range(b):
        rb = rb_cpu[i]
        cb = cb_cpu[i]

        y0 = 0
        while y0 < max_y_scan and rb[y0]:
            y0 += 1
        y1 = h
        while y1 > h - max_y_scan and rb[y1 - 1]:
            y1 -= 1

        x0 = 0
        while x0 < max_x_scan and cb[x0]:
            x0 += 1
        x1 = w
        while x1 > w - max_x_scan and cb[x1 - 1]:
            x1 -= 1

        # Require meaningful bar thickness (>= 1.5% of dimension) and guard
        # against fade-to-black frames collapsing the active viewport.
        if y0 < int(0.015 * h):
            y0 = 0
        if (h - y1) < int(0.015 * h):
            y1 = h
        if x0 < int(0.015 * w):
            x0 = 0
        if (w - x1) < int(0.015 * w):
            x1 = w

        if (y1 - y0) < int(0.55 * h):
            y0, y1 = 0, h
        if (x1 - x0) < int(0.55 * w):
            x0, x1 = 0, w

        if (x0, y0, x1, y1) != (0, 0, w, h):
            full_frame = False
        boxes.append((x0, y0, x1, y1))

    if full_frame:
        viewport_mask = torch.ones((b, 1, h, w), device=device, dtype=dtype)
    else:
        viewport_mask = torch.zeros((b, 1, h, w), device=device, dtype=dtype)
        for i, (x0, y0, x1, y1) in enumerate(boxes):
            viewport_mask[i, 0, y0:y1, x0:x1] = 1.0

    return boxes, viewport_mask


def _build_viewport_coords(
    boxes: list[tuple[int, int, int, int]],
    h: int,
    w: int,
    device: torch.device,
    dtype: torch.dtype,
) -> tuple[torch.Tensor, torch.Tensor]:
    """Build separable 1D normalized viewport coordinates: u (B,1,1,W), v (B,1,H,1).

    Keeping u and v 1D avoids launching 2M-pixel elementwise kernels for every
    axis-aligned prior box (a ~100x reduction in prior-mask memory traffic!).
    """
    xs = torch.arange(w, device=device, dtype=dtype) + 0.5
    ys = torch.arange(h, device=device, dtype=dtype) + 0.5

    u_list = []
    v_list = []
    for x0, y0, x1, y1 in boxes:
        aw = max(float(x1 - x0), 1.0)
        ah = max(float(y1 - y0), 1.0)
        u_list.append(((xs - float(x0)) / aw).view(1, 1, 1, w))
        v_list.append(((ys - float(y0)) / ah).view(1, 1, h, 1))
    return torch.cat(u_list, dim=0), torch.cat(v_list, dim=0)


def _soft_box(
    u: torch.Tensor,
    v: torch.Tensor,
    u0: float,
    v0: float,
    u1: float,
    v1: float,
    margin: float = 0.012,
) -> torch.Tensor:
    """Smooth rectangular prior in active viewport coordinates (separable 1D -> 2D)."""
    horiz = _smoothstep(u0 - margin, u0 + margin * 0.25, u) * (1.0 - _smoothstep(u1 - margin * 0.25, u1 + margin, u))
    vert = _smoothstep(v0 - margin, v0 + margin * 0.25, v) * (1.0 - _smoothstep(v1 - margin * 0.25, v1 + margin, v))
    return (vert * horiz).clamp(0.0, 1.0)


def _soft_ellipse(
    u: torch.Tensor,
    v: torch.Tensor,
    cu: float,
    cv: float,
    ru: float,
    rv: float,
    margin: float = 0.18,
) -> torch.Tensor:
    """Smooth elliptical prior in active viewport coordinates (separable squared terms)."""
    du2 = ((u - cu) / max(ru, 1e-4)) ** 2
    dv2 = ((v - cv) / max(rv, 1e-4)) ** 2
    dist = torch.sqrt(du2 + dv2 + 1e-8)
    return (1.0 - _smoothstep(1.0 - margin * 0.3, 1.0 + margin, dist)).clamp(0.0, 1.0)


@lru_cache(maxsize=16)
def _cached_prior_bank(
    boxes_key: tuple[tuple[int, int, int, int], ...],
    h: int,
    w: int,
    device_str: str,
    dtype: torch.dtype,
) -> dict[str, torch.Tensor]:
    """Precompute and cache all static 16:9 Overwatch UI prior tensors per geometry."""
    device = torch.device(device_str)
    u, v = _build_viewport_coords(list(boxes_key), h, w, device, dtype)

    bl_portrait = _soft_ellipse(u, v, 0.088, 0.875, 0.056, 0.095, margin=0.22)
    bl_hp = _soft_box(u, v, 0.125, 0.815, 0.278, 0.945, margin=0.014)
    bl_shield_ext = _soft_box(u, v, 0.265, 0.805, 0.398, 0.920, margin=0.014)
    p_bottom_left = torch.maximum(bl_portrait, bl_hp)

    bc_ult = _soft_ellipse(u, v, 0.500, 0.858, 0.050, 0.090, margin=0.20)
    bc_key = _soft_ellipse(u, v, 0.500, 0.952, 0.018, 0.028, margin=0.25)
    p_bottom_center = torch.maximum(bc_ult, bc_key)

    br_abilities = _soft_box(u, v, 0.745, 0.812, 0.895, 0.955, margin=0.012)
    br_weapon = _soft_box(u, v, 0.875, 0.785, 0.975, 0.955, margin=0.014)
    p_bottom_right = torch.maximum(br_abilities, br_weapon)

    tc_main = _soft_box(u, v, 0.382, 0.022, 0.618, 0.158, margin=0.012)
    tc_sub = _soft_box(u, v, 0.438, 0.145, 0.562, 0.212, margin=0.012)
    p_top_center = torch.maximum(tc_main, 0.85 * tc_sub)

    core_prior = torch.maximum(
        torch.maximum(p_bottom_left, p_bottom_center),
        torch.maximum(p_bottom_right, p_top_center),
    )
    tight_core_prior = torch.maximum(
        torch.maximum(
            _soft_ellipse(u, v, 0.088, 0.875, 0.044, 0.076, margin=0.18),
            _soft_ellipse(u, v, 0.500, 0.858, 0.042, 0.074, margin=0.18),
        ),
        _soft_box(u, v, 0.395, 0.032, 0.605, 0.135, margin=0.010),
    )

    hud_num_zone = torch.maximum(
        torch.maximum(
            _soft_box(u, v, 0.11, 0.79, 0.40, 0.96, margin=0.012),
            _soft_ellipse(u, v, 0.50, 0.86, 0.055, 0.095, margin=0.18),
        ),
        torch.maximum(
            _soft_box(u, v, 0.72, 0.78, 0.985, 0.965, margin=0.012),
            _soft_box(u, v, 0.37, 0.015, 0.63, 0.215, margin=0.012),
        ),
    )
    hud_num_zone = torch.maximum(hud_num_zone, _soft_box(u, v, 0.00, 0.00, 0.245, 0.115, margin=0.008))
    hud_num_zone = torch.maximum(hud_num_zone, _soft_box(u, v, 0.935, 0.00, 1.00, 0.036, margin=0.006))
    hud_num_zone = torch.maximum(hud_num_zone, _soft_box(u, v, 0.472, 0.538, 0.528, 0.625, margin=0.008))  # Hero center charge/chevrons

    ui_palette_roi = torch.maximum(
        _soft_box(u, v, 0.38, 0.02, 0.62, 0.15, margin=0.005),
        _soft_box(u, v, 0.72, 0.02, 0.99, 0.28, margin=0.005),
    )

    return {
        "gameplay_roi": _soft_box(u, v, 0.22, 0.20, 0.78, 0.72, margin=0.01),
        "core_prior": core_prior,
        "tight_core_prior": tight_core_prior,
        "bl_shield_ext": bl_shield_ext,
        "tl_perf": _soft_box(u, v, 0.000, 0.000, 0.240, 0.028, margin=0.005),
        "tl_voice": _soft_box(u, v, 0.012, 0.032, 0.165, 0.112, margin=0.010),
        "tr_clock": _soft_box(u, v, 0.942, 0.000, 1.000, 0.032, margin=0.005),
        "spec_header_l": _soft_box(u, v, 0.005, 0.012, 0.365, 0.058, margin=0.004),
        "spec_header_r": _soft_box(u, v, 0.635, 0.012, 0.995, 0.058, margin=0.004),
        "spec_body_l": _soft_box(u, v, 0.000, 0.005, 0.372, 0.145, margin=0.008),
        "spec_body_r": _soft_box(u, v, 0.628, 0.005, 1.000, 0.145, margin=0.008),
        "reticle_zone": _soft_ellipse(u, v, 0.500, 0.500, 0.024, 0.042, margin=0.18),
        "pinpoint": _soft_ellipse(u, v, 0.500, 0.500, 0.0032, 0.0056, margin=0.30),
        "hero_center_zone": _soft_box(u, v, 0.474, 0.540, 0.526, 0.628, margin=0.008),
        "kf_zone": _soft_box(u, v, 0.695, 0.022, 0.996, 0.345, margin=0.010),
        "upper_banner_zone": _soft_box(u, v, 0.385, 0.185, 0.615, 0.292, margin=0.012),
        "elim_zone": _soft_box(u, v, 0.26, 0.575, 0.74, 0.772, margin=0.014),
        "hud_num_zone": hud_num_zone,
        "chat_zone_base": _soft_box(u, v, 0.005, 0.44, 0.235, 0.73, margin=0.010),
        "weapon_fg_zone": _soft_box(u, v, 0.15, 0.60, 0.85, 1.00, margin=0.05),
        "ui_palette_roi": ui_palette_roi,
        "gameplay_mid": _soft_box(u, v, 0.04, 0.14, 0.96, 0.79, margin=0.03),
        "nameplate_mid": _soft_box(u, v, 0.12, 0.15, 0.88, 0.65, margin=0.02),
    }


# ---------------------------------------------------------------------------
# Facecam Inset Detector (Suppresses Static Webcam Walls from HUD Mask)
# ---------------------------------------------------------------------------


def _detect_facecam_mask(
    center: torch.Tensor,
    luma: torch.Tensor,
    temp_diff: torch.Tensor,
    global_motion: torch.Tensor,
    has_temporal: torch.Tensor,
    boxes: list[tuple[int, int, int, int]],
    enable: bool,
) -> torch.Tensor:
    """Detect rectangular streamer facecam (and stacked handcam) insets on side margins.

    Hardened against 3D map pillars/doorways and dark translucent chat boxes via:
    1. Dual horizontal-border requirement (both top AND bottom edges crisp).
    2. Temporal border-pinning verification when camera motion exists.
    3. Photographic luma/saturation validation (rejecting dark chat boxes & neon UI).
    4. Inset (non-flush) outer border + stacked secondary box (facecam+handcam) support.
    """
    b, _, h, w = center.shape
    device = center.device
    dtype = center.dtype
    facecam_mask = torch.zeros((b, 1, h, w), device=device, dtype=dtype)

    if not enable or h < 96 or w < 128:
        return facecam_mask

    ds = 2 if (h >= 540 and w >= 960) else 1
    luma_s = F.avg_pool2d(luma, ds, ds) if ds > 1 else luma
    hs, ws = luma_s.shape[-2], luma_s.shape[-1]
    dx, dy = _sobel_xy(luma_s)
    adx_cpu = dx.abs().detach().cpu()
    ady_cpu = dy.abs().detach().cpu()
    gm_cpu = global_motion.detach().cpu().view(b).tolist()
    ht_cpu = has_temporal.detach().cpu().view(b).tolist()

    any_found = False
    for i in range(b):
        x0, y0, x1, y1 = boxes[i]
        aw = x1 - x0
        ah = y1 - y0
        if aw < 128 or ah < 96:
            continue

        sx0, sy0 = x0 // ds, y0 // ds
        sx1, sy1 = min(ws, x1 // ds), min(hs, y1 // ds)
        saw, sah = sx1 - sx0, sy1 - sy0
        if saw < 64 or sah < 48:
            continue

        gm = gm_cpu[i]
        has_t = ht_cpu[i] > 0.45

        for side in ("left", "right"):
            if side == "left":
                xs_min = sx0 + int(0.11 * saw)
                xs_max = sx0 + int(0.35 * saw)
                ys_top_min = sy0 + int(0.04 * sah)
                ys_bot_max = sy0 + int(0.68 * sah)
            else:
                xs_min = sx0 + int(0.65 * saw)
                xs_max = sx0 + int(0.89 * saw)
                # Right-side scan starts below top-right killfeed zone
                ys_top_min = sy0 + int(0.28 * sah)
                ys_bot_max = sy0 + int(0.72 * sah)

            if xs_max <= xs_min + 4 or ys_bot_max <= ys_top_min + 12:
                continue

            band_adx = adx_cpu[i, 0, ys_top_min:ys_bot_max, xs_min:xs_max]
            strong_v = (band_adx > 0.065).to(torch.float32)
            win_h = max(8, int(0.16 * sah))
            if strong_v.shape[0] <= win_h:
                continue

            csum_v = torch.cumsum(strong_v, dim=0)
            win_sum_v = csum_v[win_h:] - csum_v[:-win_h]
            col_scores, best_y_rel = win_sum_v.max(dim=0)
            col_frac = col_scores / float(win_h)
            best_col_val, best_col_idx = col_frac.max(dim=0)

            if float(best_col_val.item()) < 0.72:
                continue

            bx_s = xs_min + int(best_col_idx.item())
            approx_y_start = int(best_y_rel[best_col_idx].item())
            approx_y_end = min(band_adx.shape[0] - 1, approx_y_start + win_h)

            # Start with screen-flush horizontal span; detect top/bottom borders FIRST
            # so any inset outer vertical border is only accepted when the horizontal
            # borders actually terminate there (prevents interior room walls inside a
            # flush facecam like `drose` from clipping the left/right facecam edge!).
            sfx0, sfx1 = (sx0, bx_s) if side == "left" else (bx_s, sx1)
            sfw_init = sfx1 - sfx0
            if sfw_init < int(0.10 * saw) or sfw_init > int(0.36 * saw):
                continue

            strip_ady = ady_cpu[i, 0, ys_top_min:ys_bot_max, sfx0:sfx1]
            row_edge_frac = (strip_ady > 0.065).to(torch.float32).mean(dim=1)

            top_search_end = min(strip_ady.shape[0], approx_y_start + max(4, int(0.08 * sah)))
            top_search_start = max(0, approx_y_start - max(6, int(0.14 * sah)))
            bot_search_start = max(top_search_end, approx_y_end - max(4, int(0.08 * sah)))
            bot_search_end = min(strip_ady.shape[0], approx_y_end + max(8, int(0.22 * sah)))

            if top_search_end <= top_search_start or bot_search_end <= bot_search_start:
                continue

            top_val, top_rel = row_edge_frac[top_search_start:top_search_end].max(dim=0)
            bot_val, bot_rel = row_edge_frac[bot_search_start:bot_search_end].max(dim=0)

            sfy0 = ys_top_min + top_search_start + int(top_rel.item())
            sfy1 = ys_top_min + bot_search_start + int(bot_rel.item())
            sfh = sfy1 - sfy0
            if sfh < int(0.14 * sah) or sfh > int(0.55 * sah):
                continue

            # Support floating / inset facecams (e.g., `honda` at u=0.018): accept an
            # inset outer vertical border ONLY when the top/bottom horizontal borders
            # do NOT continue across the outer margin to the screen edge.
            if side == "left":
                outer_max = min(bx_s - max(6, int(0.08 * saw)), sx0 + int(0.08 * saw))
                if outer_max > sx0 + 2:
                    outer_strip = adx_cpu[i, 0, sfy0:sfy1, sx0 + 1 : outer_max]
                    if outer_strip.numel() > 0:
                        o_frac = (outer_strip > 0.065).to(torch.float32).mean(dim=0)
                        ov, oidx = o_frac.max(dim=0)
                        if float(ov.item()) >= 0.58:
                            cand_x = sx0 + 1 + int(oidx.item())
                            if cand_x > sx0 + 1:
                                m_end = max(sx0 + 1, cand_x - 2)
                                m_top = ady_cpu[i, 0, max(sy0, sfy0 - 1) : min(sy1, sfy0 + 2), sx0:m_end].amax(dim=0)
                                m_bot = ady_cpu[i, 0, max(sy0, sfy1 - 1) : min(sy1, sfy1 + 2), sx0:m_end].amax(dim=0)
                                margin_h = float((torch.maximum(m_top, m_bot) > 0.065).to(torch.float32).mean().item())
                                if margin_h < 0.45:
                                    sfx0 = cand_x
            else:
                outer_min = max(bx_s + max(6, int(0.08 * saw)), sx1 - int(0.08 * saw))
                if sx1 - 1 > outer_min:
                    outer_strip = adx_cpu[i, 0, sfy0:sfy1, outer_min : sx1 - 1]
                    if outer_strip.numel() > 0:
                        o_frac = (outer_strip > 0.065).to(torch.float32).mean(dim=0)
                        ov, oidx = o_frac.max(dim=0)
                        if float(ov.item()) >= 0.58:
                            cand_x = outer_min + int(oidx.item())
                            if cand_x < sx1 - 1:
                                m_start = min(sx1 - 1, cand_x + 3)
                                m_top = ady_cpu[i, 0, max(sy0, sfy0 - 1) : min(sy1, sfy0 + 2), m_start:sx1].amax(dim=0)
                                m_bot = ady_cpu[i, 0, max(sy0, sfy1 - 1) : min(sy1, sfy1 + 2), m_start:sx1].amax(dim=0)
                                margin_h = float((torch.maximum(m_top, m_bot) > 0.065).to(torch.float32).mean().item())
                                if margin_h < 0.45:
                                    sfx1 = cand_x

            sfw = sfx1 - sfx0
            if sfw < int(0.10 * saw) or sfw > int(0.36 * saw):
                continue

            # Re-measure exact top/bottom border crispness across final [sfx0, sfx1] span
            tv = float((ady_cpu[i, 0, max(sy0, sfy0 - 1) : min(sy1, sfy0 + 2), sfx0:sfx1].amax(dim=0) > 0.065).to(torch.float32).mean().item())
            bv = float((ady_cpu[i, 0, max(sy0, sfy1 - 1) : min(sy1, sfy1 + 2), sfx0:sfx1].amax(dim=0) > 0.065).to(torch.float32).mean().item())
            # Require BOTH top & bottom horizontal borders to be crisp (eliminates
            # 3D map pillars intersecting a single spectator/killfeed edge!).
            top_flush = sfy0 <= sy0 + 3
            if (not top_flush and (tv < 0.45 or bv < 0.45)) or max(tv, bv) < 0.60:
                continue

            fx0, fx1 = min(x1, sfx0 * ds), min(x1, sfx1 * ds)
            fy0, fy1 = min(y1, sfy0 * ds), min(y1, sfy1 * ds)

            # Verify photographic / webcam-like interior (rejects dark translucent chat boxes & solid UI)
            patch = center[i, :, fy0:fy1:4, fx0:fx1:4]
            if patch.numel() < 12:
                continue
            cmax = patch.amax(dim=0)
            cmin = patch.amin(dim=0)
            sat_p = (cmax - cmin) / (cmax + 1e-5)
            luma_p = 0.2126 * patch[0] + 0.7152 * patch[1] + 0.0722 * patch[2]
            stats_cpu = torch.stack([sat_p.mean(), luma_p.mean(), luma_p.std()]).detach().cpu().tolist()
            mean_sat, mean_luma, luma_std = stats_cpu[0], stats_cpu[1], stats_cpu[2]

            if mean_luma < 0.13 or luma_std < 0.045 or mean_sat > 0.58:
                continue

            # Temporal pinning check: when camera is moving, a real facecam interior
            # & inner border stay much more stationary than 3D moving map pillars!
            if has_t and gm > 0.03:
                patch_td_sub = temp_diff[i, 0, fy0:fy1:4, fx0:fx1:4]
                if side == "left":
                    bx_in0 = max(fx0, fx1 - 4)
                    bx_in1 = min(x1, fx1 + 1)
                else:
                    bx_in0 = max(x0, fx0)
                    bx_in1 = min(fx1, fx0 + 4)
                border_td_sub = temp_diff[i, 0, fy0:fy1:2, bx_in0:bx_in1]
                td_vals = torch.stack([
                    patch_td_sub.median() if patch_td_sub.numel() > 0 else torch.tensor(0.0, device=device),
                    border_td_sub.median() if border_td_sub.numel() > 0 else torch.tensor(0.0, device=device),
                ]).detach().cpu().tolist()
                if td_vals[0] > max(0.055, gm * 0.85) or td_vals[1] > max(0.060, gm * 0.75):
                    continue

            pad = max(2, int(0.004 * ah))
            iy0 = min(fy1, fy0 + pad)
            iy1 = max(iy0, fy1 - pad)
            ix0 = min(fx1, fx0 + (0 if (side == "left" and sfx0 == sx0) else pad))
            ix1 = max(ix0, fx1 - (0 if (side == "right" and sfx1 == sx1) else pad))
            facecam_mask[i, 0, iy0:iy1, ix0:ix1] = 1.0
            any_found = True

            # Check for a stacked secondary inset directly below/overlapping the
            # primary facecam (e.g., `honda` mouse/handcam stacked beneath facecam!).
            ext_y_lo = min(sy1 - 2, sfy1 + max(6, int(0.07 * sah)))
            ext_y_hi = min(sy0 + int(0.64 * sah), sfy1 + int(0.24 * sah))
            if ext_y_hi > ext_y_lo + 4:
                # Search for horizontal bottom border of the stacked box within the facecam's X span
                in_x0 = sfx0 + int(0.08 * sfw)
                in_x1 = sfx1 - int(0.08 * sfw)
                if in_x1 > in_x0 + 8:
                    ext_ady = ady_cpu[i, 0, ext_y_lo:ext_y_hi, in_x0:in_x1]
                    ext_row_frac = (ext_ady > 0.065).to(torch.float32).mean(dim=1)
                    b2_val, b2_rel = ext_row_frac.max(dim=0)
                    if float(b2_val.item()) >= 0.55:
                        sfy2 = ext_y_lo + int(b2_rel.item())
                        # Locate tight left/right vertical borders of the stacked box
                        l_srch_0 = max(sx0, sfx0 - int(0.03 * saw))
                        l_srch_1 = min(in_x0 + int(0.18 * sfw), sfx1 - 8)
                        r_srch_0 = max(in_x1 - int(0.18 * sfw), sfx0 + 8)
                        r_srch_1 = min(sx1, sfx1 + int(0.03 * saw))
                        sec_l_strip = adx_cpu[i, 0, sfy1:sfy2, l_srch_0:l_srch_1]
                        sec_r_strip = adx_cpu[i, 0, sfy1:sfy2, r_srch_0:r_srch_1]
                        if sec_l_strip.numel() > 0 and sec_r_strip.numel() > 0:
                            lv2, lidx2 = (sec_l_strip > 0.065).to(torch.float32).mean(dim=0).max(dim=0)
                            rv2, ridx2 = (sec_r_strip > 0.065).to(torch.float32).mean(dim=0).max(dim=0)
                            if float(lv2.item()) >= 0.55 and float(rv2.item()) >= 0.55:
                                sfx0_2 = l_srch_0 + int(lidx2.item())
                                sfx1_2 = r_srch_0 + int(ridx2.item())
                                if sfx1_2 - sfx0_2 >= int(0.08 * saw):
                                    fx0_2, fx1_2 = min(x1, sfx0_2 * ds), min(x1, sfx1_2 * ds)
                                    fy2 = min(y1, sfy2 * ds)
                                    # Verify temporal stability on stacked handcam too
                                    ok_ext = True
                                    if has_t and gm > 0.03:
                                        ext_td = temp_diff[i, 0, fy1:fy2:4, fx0_2:fx1_2:4]
                                        if ext_td.numel() > 0 and float(ext_td.median().item()) > max(0.060, gm * 0.90):
                                            ok_ext = False
                                    if ok_ext:
                                        facecam_mask[i, 0, max(iy0, fy1 - pad) : max(fy1, fy2 - pad), min(fx1_2, fx0_2 + pad) : max(fx0_2, fx1_2 - pad)] = 1.0

    if any_found:
        facecam_mask = _gaussian_blur(facecam_mask, sigma=2.0).clamp(0.0, 1.0)
    return facecam_mask


# ---------------------------------------------------------------------------
# Temporal Persistence Computation (Cut-Aware)
# ---------------------------------------------------------------------------


def _compute_temporal_persistence(
    frames: torch.Tensor,
    center_idx: int,
    viewport_mask: torch.Tensor,
    priors: dict[str, torch.Tensor],
    cfg: HudMaskConfig,
) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor]:
    """Compute shot-cut-aware temporal stability across frames_window.

    Returns:
        temp_persistence: (B, 1, H, W) in [0, 1] (high = pixel stays constant)
        temp_diff:        (B, 1, H, W) max-channel temporal deviation
        global_motion:    (B, 1, 1, 1) median gameplay temporal motion
        has_temporal:     (B, 1, 1, 1) in [0, 1] confidence that valid motion exists
    """
    b, t, _, h, w = frames.shape
    device = frames.device
    dtype = frames.dtype
    center = frames[:, center_idx]  # (B, 3, H, W)

    if t <= 1:
        zeros = torch.zeros((b, 1, h, w), device=device, dtype=dtype)
        gm = torch.zeros((b, 1, 1, 1), device=device, dtype=dtype)
        return zeros, zeros, gm, gm

    # Difference of every neighbor frame relative to center frame
    diffs_rgb = (frames - center.unsqueeze(1)).abs()  # (B, T, 3, H, W)
    diffs_maxc = diffs_rgb.amax(dim=2, keepdim=True)  # (B, T, 1, H, W)
    diffs_mean = diffs_rgb.mean(dim=2, keepdim=True)  # (B, T, 1, H, W)

    # Mask out center index and detect hard scene cuts / flashes per neighbor
    vp_sum = viewport_mask.sum(dim=(2, 3), keepdim=True).clamp_min(1.0)
    frame_mad = (diffs_mean * viewport_mask.unsqueeze(1)).sum(dim=(3, 4)) / vp_sum.squeeze(-1)

    neighbor_mask = torch.ones((1, t, 1), device=device, dtype=dtype)
    neighbor_mask[:, center_idx, :] = 0.0

    # Smooth cut weight: ~1 when mad < cut_thresh, drops smoothly to 0 across cuts
    cut_w = torch.exp(-((frame_mad / max(cfg.scene_cut_mad_thresh, 0.05)) ** 4)) * neighbor_mask
    valid_weight_sum = cut_w.sum(dim=1, keepdim=True)

    w_5d = cut_w.view(b, t, 1, 1, 1)
    weighted_mean_diff = (diffs_maxc * w_5d).sum(dim=1) / valid_weight_sum.view(b, 1, 1, 1).clamp_min(1e-5)
    valid_bool = (cut_w > 0.35).view(b, t, 1, 1, 1)
    weighted_max_diff = torch.where(valid_bool, diffs_maxc, torch.zeros_like(diffs_maxc)).amax(dim=1)
    temp_diff = 0.55 * weighted_mean_diff + 0.45 * weighted_max_diff

    # Estimate global camera/gameplay motion inside central 3D gameplay zone (4x subsampled)
    gameplay_roi = priors["gameplay_roi"] * viewport_mask
    if h >= 32 and w >= 32:
        td_sub = F.avg_pool2d(temp_diff, kernel_size=4, stride=4)
        gp_sub = F.avg_pool2d(gameplay_roi, kernel_size=4, stride=4) > 0.5
    else:
        td_sub = temp_diff
        gp_sub = gameplay_roi > 0.5
    gm_list = []
    for i in range(b):
        vals = td_sub[i, 0][gp_sub[i, 0]]
        gm_val = torch.quantile(vals, 0.60) if vals.numel() > 16 else td_sub[i].mean()
        gm_list.append(gm_val)
    global_motion = torch.stack(gm_list, dim=0).view(b, 1, 1, 1)

    tau = cfg.temporal_static_tau
    p_abs = torch.exp(-((temp_diff / tau) ** 2))

    rel_ratio = temp_diff / (global_motion + 0.015)
    p_rel = 1.0 - _smoothstep(0.28, 0.85, rel_ratio)

    shot_ok = _smoothstep(0.3, 0.9, valid_weight_sum.view(b, 1, 1, 1))
    motion_ok = _smoothstep(cfg.motion_active_thresh * 0.5, cfg.motion_active_thresh * 2.0, global_motion)
    has_temporal = shot_ok * motion_ok

    temp_persistence = shot_ok * (0.55 * p_abs + 0.45 * torch.minimum(p_abs.sqrt(), p_rel))
    return temp_persistence.clamp(0.0, 1.0), temp_diff, global_motion, has_temporal


# ---------------------------------------------------------------------------
# Component 1: Static Overwatch HUD Mask (`hud_static_mask`)
# ---------------------------------------------------------------------------


def _compute_hud_static_mask(
    center: torch.Tensor,
    luma: torch.Tensor,
    sat: torch.Tensor,
    min_rgb: torch.Tensor,
    max_rgb: torch.Tensor,
    grad_mag: torch.Tensor,
    tophat_any: torch.Tensor,
    temp_persistence: torch.Tensor,
    has_temporal: torch.Tensor,
    viewport_mask: torch.Tensor,
    facecam_mask: torch.Tensor,
    priors: dict[str, torch.Tensor],
    boxes: list[tuple[int, int, int, int]],
    scale: float,
    cfg: HudMaskConfig,
) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
    """Compute adaptive static Overwatch HUD mask + spectator confidence + tight sub-pixel crosshair mask."""
    sens = cfg.static_sensitivity

    # --- 1. Canonical 16:9 Overwatch UI Priors (Cached per viewport geometry) ---
    core_prior = priors["core_prior"]
    tight_core_prior = priors["tight_core_prior"]
    bl_shield_ext = priors["bl_shield_ext"]
    tl_perf = priors["tl_perf"]
    tl_voice = priors["tl_voice"]
    tr_clock = priors["tr_clock"]

    # --- 2. Adaptive Spectator / Replay Top Roster Bar Detector (Colored & White Headers!) ---
    spectator_prior = torch.zeros_like(core_prior)
    if cfg.detect_spectator_bar:
        spec_header_l = priors["spec_header_l"]
        spec_header_r = priors["spec_header_r"]
        spec_body_l = priors["spec_body_l"]
        spec_body_r = priors["spec_body_r"]

        # Supports both colored team banners (`kkyy` cyan/yellow) AND white replay
        # viewer banners (`vex` pure-white `TEAM 1` / `TEAM 2` headers!).
        bright_banner = (
            ((sat > 0.45) & (max_rgb > 0.60)) | ((min_rgb > 0.76) & (max_rgb > 0.84))
        ).to(center.dtype)
        l_hdr_frac = (bright_banner * spec_header_l).sum(dim=(2, 3), keepdim=True) / spec_header_l.sum(dim=(2, 3), keepdim=True).clamp_min(1.0)
        r_hdr_frac = (bright_banner * spec_header_r).sum(dim=(2, 3), keepdim=True) / spec_header_r.sum(dim=(2, 3), keepdim=True).clamp_min(1.0)
        body_edge = (grad_mag > 0.10).to(center.dtype)
        l_body_edge = (body_edge * spec_body_l).sum(dim=(2, 3), keepdim=True) / spec_body_l.sum(dim=(2, 3), keepdim=True).clamp_min(1.0)
        r_body_edge = (body_edge * spec_body_r).sum(dim=(2, 3), keepdim=True) / spec_body_r.sum(dim=(2, 3), keepdim=True).clamp_min(1.0)

        spec_hdr_score = torch.minimum(l_hdr_frac, r_hdr_frac)
        spec_edge_score = torch.minimum(l_body_edge, r_body_edge)
        spec_conf = _smoothstep(0.32, 0.58, spec_hdr_score) * _smoothstep(0.08, 0.20, spec_edge_score)
        spectator_prior = spec_conf * torch.maximum(spec_body_l, spec_body_r)

    # --- 3. Local UI Graphic Evidence (Tight Segmentation Inside Priors) ---
    k_close = _odd_kernel(13.0 * scale, minimum=5, maximum=25)
    k_dil = _odd_kernel(5.0 * scale, minimum=3, maximum=11)

    edge_ev = _smoothstep(0.065 / sens, 0.19 / sens, grad_mag)
    stroke_ev = _smoothstep(0.075 / sens, 0.22 / sens, tophat_any)
    local_grad_peak = _dilate_rect(grad_mag, k_close, k_close)
    bright_ui = _smoothstep(0.68, 0.88, max_rgb) * _smoothstep(0.08, 0.20, local_grad_peak)
    vivid_ui = _smoothstep(0.42, 0.72, sat) * _smoothstep(0.35, 0.65, max_rgb) * _smoothstep(0.06, 0.18, local_grad_peak)

    ui_raw = torch.maximum(
        torch.maximum(edge_ev, stroke_ev),
        torch.maximum(0.85 * bright_ui, 0.78 * vivid_ui),
    )
    ui_closed = _close_rect(_dilate_rect(ui_raw, k_dil, k_dil), k_close, k_close)

    # --- 4. Combine Temporal Persistence + UI Evidence Inside Canonical Zones ---
    bright_or_vivid = torch.maximum(bright_ui, vivid_ui)
    temp_gate = (0.34 + 0.66 * temp_persistence) + 0.16 * bright_or_vivid * (1.0 - temp_persistence)
    temp_gate = temp_gate.clamp(0.0, 1.0)
    eff_temp_gate = has_temporal * temp_gate + (1.0 - has_temporal) * 0.88

    core_hud = core_prior * ui_closed * eff_temp_gate

    region_has_ui = _box_blur(ui_raw, _odd_kernel(35.0 * scale, 9, 61), _odd_kernel(35.0 * scale, 9, 61))
    widget_present = _smoothstep(0.04, 0.14, region_has_ui)
    core_hud = torch.maximum(
        core_hud,
        0.92 * tight_core_prior * widget_present * (has_temporal * temp_persistence * _smoothstep(0.02, 0.10, ui_closed)),
    )

    shield_stroke_local = _box_blur(stroke_ev, _odd_kernel(19.0 * scale, 5, 35), _odd_kernel(31.0 * scale, 7, 51))
    shield_hud = bl_shield_ext * ui_closed * _smoothstep(0.06, 0.18, shield_stroke_local) * eff_temp_gate
    tl_perf_hud = tl_perf * _smoothstep(0.08, 0.24, _dilate_rect(tophat_any, k_dil, _odd_kernel(11.0 * scale, 5, 21))) * (0.45 + 0.55 * (1.0 - _smoothstep(0.35, 0.65, luma)))
    tl_voice_hud = tl_voice * ui_closed * _smoothstep(0.06, 0.18, _box_blur(stroke_ev, _odd_kernel(13.0 * scale, 5, 25), _odd_kernel(25.0 * scale, 7, 45))) * eff_temp_gate
    tr_clock_hud = tr_clock * _smoothstep(0.08, 0.22, _dilate_rect(tophat_any, k_dil, _odd_kernel(9.0 * scale, 3, 17)))
    spec_hud = spectator_prior * torch.maximum(ui_closed, 0.80 * temp_persistence * has_temporal)

    # --- 5. Surgical Sub-Pixel 1080p/720p Center Crosshair / Reticle Detector ---
    # Uses a dedicated k=3 micro bi-polar top-hat + 180-deg central symmetry gate
    # on ONLY the tiny center reticle crop (~0.6% of frame -> <0.05ms):
    # - Traces 1px `+`, hollow circle dots, and black-ringed dots at peak=1.00.
    # - Rejects asymmetric 3D enemy shoulders (`honda_tracer`) and empty death-cam
    #   walls (`honda_facecam`) so gameplay 8-30px from center stays unbloated!
    hud_active = _smoothstep(
        0.012,
        0.032,
        (core_hud.sum(dim=(2, 3), keepdim=True) / core_prior.sum(dim=(2, 3), keepdim=True).clamp_min(1.0)),
    )
    reticle_zone = priors["reticle_zone"]
    pinpoint = priors["pinpoint"]
    b_cnt, _, h, w = center.shape
    crosshair_core = torch.zeros_like(luma)
    rgby_c = torch.cat([center, luma], dim=1)

    for i in range(b_cnt):
        bx0, by0, bx1, by1 = boxes[i]
        baw = bx1 - bx0
        bah = by1 - by0
        cx = (bx0 + bx1) // 2
        cy = (by0 + by1) // 2
        rx = min(cx - bx0, bx1 - cx, max(10, int(round(0.028 * baw))))
        ry = min(cy - by0, by1 - cy, max(10, int(round(0.050 * bah))))
        if rx >= 6 and ry >= 6:
            c_patch = rgby_c[i : i + 1, :, cy - ry : cy + ry, cx - rx : cx + rx]
            s3 = _bipolar_tophat_maxc(c_patch, 3)
            s5 = _bipolar_tophat_maxc(c_patch, 5)
            s_micro = torch.maximum(s3, 0.70 * s5)

            # 180-degree central symmetry with +-1px tolerance (`3x3` dilate on flipped)
            s_flip = torch.flip(s_micro, dims=(-2, -1))
            s_sym = torch.sqrt((s_micro * _dilate_rect(s_flip, 3, 3)).clamp_min(0.0) + 1e-8)

            tp_patch = temp_persistence[i : i + 1, :, cy - ry : cy + ry, cx - rx : cx + rx]
            ht_i = has_temporal[i : i + 1]
            # Symmetric strokes stay protected even during rapid aim flicks (0.55 floor);
            # ultra-crisp symmetric strokes (>0.22) bypass temporal damping completely.
            sym_ev = _smoothstep(0.12 / sens, 0.26 / sens, s_sym)
            crisp_sym = _smoothstep(0.20 / sens, 0.36 / sens, s_sym)
            sym_gate = ht_i * (0.50 + 0.50 * tp_patch) + (1.0 - ht_i) * 0.95
            arm_sig = torch.maximum(sym_ev * sym_gate, crisp_sym)

            # Pinpoint core (+-5px @ 1080p) supports both tiny 2-4px dots (`s_micro`)
            # AND solid 6-8px white/colored center dots (`s9`, e.g. PHEROMONES Tracer dot),
            # gated by 180-deg central symmetry so empty blurry walls stay 0.0!
            s9 = _bipolar_tophat_maxc(c_patch, 9)
            s9_sym = torch.sqrt((s9 * _dilate_rect(torch.flip(s9, dims=(-2, -1)), 3, 3)).clamp_min(0.0) + 1e-8)
            pin_patch = pinpoint[i : i + 1, :, cy - ry : cy + ry, cx - rx : cx + rx]
            dot_sig = pin_patch * _smoothstep(0.085 / sens, 0.20 / sens, torch.maximum(s_micro, 0.75 * s9_sym))

            rz_patch = reticle_zone[i : i + 1, :, cy - ry : cy + ry, cx - rx : cx + rx]
            raw_xh = torch.maximum(arm_sig, dot_sig)
            k_fill = _odd_kernel(5.0 * scale, minimum=3, maximum=5)
            filled_xh = torch.maximum(raw_xh, pin_patch * _close_rect(raw_xh, k_fill, k_fill))
            crosshair_core[i : i + 1, :, cy - ry : cy + ry, cx - rx : cx + rx] = (
                hud_active[i : i + 1] * rz_patch * filled_xh
            )

    # Tight 1px dilation (`k=3`) + tight sub-pixel feather preserves 1px crosshair arms
    # at >=0.95 peak WITHOUT bloating a 40px pillow onto the enemy head around them!
    k_xh_dil = 3 if not cfg.strict_mode else _odd_kernel(4.0 * scale, minimum=3, maximum=5)
    crosshair_dil = _dilate_rect(crosshair_core, k_xh_dil, k_xh_dil)
    crosshair_mask = torch.maximum(
        crosshair_core,
        _gaussian_blur(crosshair_dil, sigma=max(0.55, 0.80 * scale)),
    ).clamp(0.0, 1.0)

    # Hero center indicator right below reticle (Tracer 3 blink chevrons, Zarya charge)
    hero_center_zone = priors["hero_center_zone"]
    ret_temp_gate = has_temporal * (0.70 + 0.30 * temp_persistence) + (1.0 - has_temporal) * 0.92
    k_hero_dil = _odd_kernel((3.0 if not cfg.strict_mode else 5.0) * scale, minimum=3, maximum=7)
    hero_center_sig = (
        hero_center_zone
        * hud_active
        * torch.maximum(
            _smoothstep(0.070 / sens, 0.20 / sens, tophat_any) * _smoothstep(0.32, 0.65, max_rgb),
            _smoothstep(0.38, 0.68, sat) * _smoothstep(0.075, 0.20, tophat_any),
        )
        * ret_temp_gate
    )
    hero_center_mask = _dilate_rect(hero_center_sig, k_hero_dil, k_hero_dil)

    # Keep crosshair out of wide blur; merge peak-preserved crosshair AFTER static blur
    hud_static_base = torch.maximum(core_hud, shield_hud)
    hud_static_base = torch.maximum(hud_static_base, tl_perf_hud)
    hud_static_base = torch.maximum(hud_static_base, tl_voice_hud)
    hud_static_base = torch.maximum(hud_static_base, tr_clock_hud)
    hud_static_base = torch.maximum(hud_static_base, spec_hud)
    hud_static_base = torch.maximum(hud_static_base, hero_center_mask)

    hud_static_base = hud_static_base * viewport_mask * (1.0 - 0.95 * facecam_mask)
    hud_static_base = _gaussian_blur(hud_static_base, sigma=max(0.8, 1.2 * scale)).clamp(0.0, 1.0)
    hud_static = torch.maximum(hud_static_base, crosshair_mask * viewport_mask).clamp(0.0, 1.0)
    return hud_static, crosshair_mask, spectator_prior


# ---------------------------------------------------------------------------
# Component 2: Dynamic Killfeed & Crisp UI Text Mask (`hud_text_mask`)
# ---------------------------------------------------------------------------


def _compute_hud_text_mask(
    center: torch.Tensor,
    luma: torch.Tensor,
    sat: torch.Tensor,
    max_rgb: torch.Tensor,
    tophat_fine: torch.Tensor,
    tophat_med: torch.Tensor,
    grad_x_maxc: torch.Tensor,
    grad_y_maxc: torch.Tensor,
    local_range: torch.Tensor,
    temp_persistence: torch.Tensor,
    has_temporal: torch.Tensor,
    viewport_mask: torch.Tensor,
    facecam_mask: torch.Tensor,
    hud_static_mask: torch.Tensor,
    spectator_prior: torch.Tensor,
    healthbar_above_prior: torch.Tensor,
    priors: dict[str, torch.Tensor],
    scale: float,
    cfg: HudMaskConfig,
) -> tuple[torch.Tensor, torch.Tensor]:
    """Detect OW1 & OW2 killfeed pills/text, elimination names, HUD numerals & crisp glyphs."""
    sens = cfg.text_sensitivity

    stroke = torch.maximum(tophat_fine, 0.85 * tophat_med)
    k_word_h = _odd_kernel(5.0 * scale, minimum=3, maximum=11)
    k_word_w = _odd_kernel(25.0 * scale, minimum=7, maximum=49)
    stem_coincide = torch.sqrt((stroke * grad_x_maxc).clamp_min(0.0) + 1e-8)
    # Fuse 3 horizontal box blurs into 1 stacked 3-channel box blur!
    word_stack = _box_blur(torch.cat([stem_coincide, grad_x_maxc, grad_y_maxc], dim=1), k_word_h, k_word_w)
    word_density = word_stack[:, 0:1]
    gx_band = word_stack[:, 1:2]
    gy_band = word_stack[:, 2:3]
    stem_orient = _smoothstep(0.72, 1.25, gx_band / (gy_band + 1e-4))

    crisp_stroke = (
        _smoothstep(0.11 / sens, 0.27 / sens, stroke)
        * _smoothstep(0.18 / sens, 0.40 / sens, local_range)
    )
    text_line_coh = _smoothstep(0.045 / sens, 0.135 / sens, word_density)

    # --- Zone A: Top-Right Killfeed (OW1 normal, OW1 spectator, OW2) ---
    kf_zone = priors["kf_zone"]
    kf_stroke = crisp_stroke * _smoothstep(0.036 / sens, 0.11 / sens, word_density) * (0.35 + 0.65 * stem_orient)
    k_kf_min_w = _odd_kernel(33.0 * scale, minimum=11, maximum=61)
    kf_vivid_raw = _smoothstep(0.48, 0.78, sat) * _smoothstep(0.45, 0.75, max_rgb)
    kf_vivid_horiz = _open_rect(kf_vivid_raw, 1, k_kf_min_w)
    kf_vivid_pill = (
        kf_vivid_horiz
        * _smoothstep(0.030 / sens, 0.090 / sens, _box_blur(stem_coincide, k_word_h, _odd_kernel(65.0 * scale, 15, 111)))
    )
    kf_seed = kf_zone * torch.maximum(kf_stroke, 0.85 * kf_vivid_pill)

    k_kf_close_w = _odd_kernel(57.0 * scale, minimum=15, maximum=99)
    k_kf_close_h = _odd_kernel(5.0 * scale, minimum=3, maximum=11)
    k_kf_dil_h = _odd_kernel((7.0 if not cfg.strict_mode else 9.0) * scale, minimum=3, maximum=15)
    k_kf_dil_w = _odd_kernel(9.0 * scale, minimum=3, maximum=17)
    kf_bridged = _close_rect(_dilate_rect(kf_seed, k_kf_dil_h, k_kf_dil_w), k_kf_close_h, k_kf_close_w)
    killfeed_mask = _open_rect(kf_bridged, 1, k_kf_min_w) * kf_zone

    # --- Zone B: Center-Lower Elimination Banner & Upper-Center Status Banner ---
    # Lower: "ELIMINATED AIDYAKA 42", "YOU WERE ELIMINATED BY ...", "BLOCKING +14",
    # "INFRA-SIGHT GAINED FROM ..."
    # Upper: "CONTESTING POINT!", "CAPTURING OBJECTIVE!", "OVERTIME" (yellow/orange/white italic)
    elim_zone = priors["elim_zone"]
    upper_banner_zone = priors["upper_banner_zone"]
    elim_bright = _smoothstep(0.50, 0.82, max_rgb)
    elim_seed = elim_zone * crisp_stroke * text_line_coh * (0.45 + 0.55 * elim_bright)
    upper_banner_seed = (
        upper_banner_zone
        * _smoothstep(0.095 / sens, 0.23 / sens, stroke)
        * _smoothstep(0.16 / sens, 0.36 / sens, local_range)
        * _smoothstep(0.036 / sens, 0.115 / sens, word_density)
        * (0.40 + 0.60 * elim_bright)
    )
    banner_seed = torch.maximum(elim_seed, upper_banner_seed)
    k_elim_w = _odd_kernel(19.0 * scale, minimum=5, maximum=35)
    k_elim_h = _odd_kernel(5.0 * scale, minimum=3, maximum=11)
    elim_mask = _open_rect(_close_rect(_dilate_rect(banner_seed, k_elim_h, _odd_kernel(7.0 * scale, 3, 13)), k_elim_h, k_elim_w), 1, _odd_kernel(15.0 * scale, 5, 29))

    # --- Zone C: Canonical HUD Numerals & Labels ---
    hud_num_zone = torch.maximum(priors["hud_num_zone"], spectator_prior)
    hud_num_seed = hud_num_zone * crisp_stroke * _smoothstep(0.020 / sens, 0.075 / sens, word_density)
    k_num_dil = _odd_kernel((5.0 if not cfg.strict_mode else 7.0) * scale, minimum=3, maximum=11)
    hud_num_mask = _dilate_rect(hud_num_seed, k_num_dil, k_num_dil)

    # --- Zone D: Left Chat Box Text ---
    chat_zone = priors["chat_zone_base"] * (1.0 - 0.95 * facecam_mask)
    chat_seed = chat_zone * _smoothstep(0.095 / sens, 0.24 / sens, tophat_fine) * _smoothstep(0.16 / sens, 0.36 / sens, local_range) * _smoothstep(0.042 / sens, 0.125 / sens, word_density)
    chat_mask = _open_rect(_close_rect(_dilate_rect(chat_seed, _odd_kernel(3.0 * scale, 3, 7), _odd_kernel(7.0 * scale, 3, 13)), 3, _odd_kernel(15.0 * scale, 5, 29)), 1, _odd_kernel(13.0 * scale, 5, 25))

    # --- Zone E: Floating Player Nameplates (Above Healthbars + Standalone Spotted Team-Color Names) ---
    # Catches both damaged-enemy names above healthbars AND full-HP spotted enemy/ally
    # floating names (e.g. colorblind yellow `GOLDMATIZ`, red `TWTCHTHINGTV`, cyan `ARDAN`).
    r_c, g_c, b_c = center[:, 0:1], center[:, 1:2], center[:, 2:3]
    c_red_n = (r_c - 0.78 * g_c - 0.22 * b_c).clamp_min(0.0)
    c_cyan_n = (0.50 * g_c + 0.50 * b_c - r_c).clamp_min(0.0)
    c_yel_n = (torch.minimum(r_c, g_c) - b_c).clamp_min(0.0)

    k_np_v = _odd_kernel(13.0 * scale, minimum=5, maximum=25)
    red_vthin = (c_red_n - _open_rect(c_red_n, k_np_v, 1)).clamp_min(0.0)
    cyan_vthin = (c_cyan_n - _open_rect(c_cyan_n, k_np_v, 1)).clamp_min(0.0)
    team_name_sig = torch.maximum(
        _smoothstep(0.11, 0.24, red_vthin) * _smoothstep(0.28, 0.48, r_c),
        _smoothstep(0.12, 0.26, cyan_vthin) * _smoothstep(0.32, 0.52, torch.maximum(g_c, b_c)),
    )
    if cfg.enable_colorblind_outlines:
        ui_pal = priors["ui_palette_roi"]
        yel_ui_px = ((r_c > 0.75) & (g_c > 0.70) & (b_c < 0.28) & ((r_c - g_c).abs() < 0.22)).to(center.dtype)
        has_yel_ui = _smoothstep(0.015, 0.045, (yel_ui_px * ui_pal).sum(dim=(2, 3), keepdim=True) / ui_pal.sum(dim=(2, 3), keepdim=True).clamp_min(1.0))
        yel_vthin = (c_yel_n - _open_rect(c_yel_n, k_np_v, 1)).clamp_min(0.0)
        yel_name = has_yel_ui * _smoothstep(0.10, 0.24, yel_vthin) * _smoothstep(0.36, 0.56, r_c) * _smoothstep(0.34, 0.54, g_c)
        team_name_sig = torch.maximum(team_name_sig, yel_name)

    standalone_nameplate = (
        priors["nameplate_mid"]
        * (1.0 - 0.95 * facecam_mask)
        * team_name_sig
        * _smoothstep(0.070 / sens, 0.18 / sens, tophat_fine)
        * _smoothstep(0.13 / sens, 0.30 / sens, local_range)
        * _smoothstep(0.028 / sens, 0.095 / sens, word_density)
        * (0.35 + 0.65 * stem_orient)
    )
    standalone_nameplate = _open_rect(
        _close_rect(
            _dilate_rect(standalone_nameplate, _odd_kernel(5.0 * scale, 3, 9), _odd_kernel(13.0 * scale, 5, 21)),
            1,
            _odd_kernel(17.0 * scale, 5, 31),
        ),
        1,
        _odd_kernel(11.0 * scale, 5, 21),
    )

    nameplate_seed = healthbar_above_prior * _smoothstep(0.09 / sens, 0.24 / sens, tophat_fine) * _smoothstep(0.16 / sens, 0.36 / sens, local_range)
    nameplate_mask = torch.maximum(
        _dilate_rect(nameplate_seed, _odd_kernel(5.0 * scale, 3, 9), _odd_kernel(7.0 * scale, 3, 13)),
        standalone_nameplate,
    )

    # --- Zone F: Arbitrary Stream Overlay Text & Fullscreen UI / Menu Text ---
    strict_text_temp = has_temporal * (0.15 + 0.85 * temp_persistence) + (1.0 - has_temporal) * 0.78
    overlay_text_seed = (
        _smoothstep(0.24 / sens, 0.46 / sens, stroke)
        * _smoothstep(0.38 / sens, 0.68 / sens, local_range)
        * _smoothstep(0.10 / sens, 0.23 / sens, word_density)
        * stem_orient
        * strict_text_temp
    )
    overlay_text_mask = _open_rect(
        _close_rect(_dilate_rect(overlay_text_seed, k_elim_h, _odd_kernel(7.0 * scale, 3, 13)), k_elim_h, _odd_kernel(17.0 * scale, 5, 31)),
        1,
        _odd_kernel(21.0 * scale, 7, 39),
    )

    hud_text = torch.maximum(killfeed_mask, elim_mask)
    hud_text = torch.maximum(hud_text, hud_num_mask)
    hud_text = torch.maximum(hud_text, chat_mask)
    hud_text = torch.maximum(hud_text, nameplate_mask)
    hud_text = torch.maximum(hud_text, overlay_text_mask)

    hud_text = hud_text * viewport_mask
    hud_text = torch.maximum(hud_text * 0.85, _gaussian_blur(hud_text, sigma=max(0.7, 1.0 * scale))).clamp(0.0, 1.0)
    return hud_text, killfeed_mask


# ---------------------------------------------------------------------------
# Component 3: Enemy Red Outlines, Ally Cyan Outlines & Floating Healthbars
# ---------------------------------------------------------------------------


def _compute_outline_mask(
    center: torch.Tensor,
    luma: torch.Tensor,
    sat: torch.Tensor,
    min_rgb: torch.Tensor,
    max_rgb: torch.Tensor,
    viewport_mask: torch.Tensor,
    facecam_mask: torch.Tensor,
    hud_static_mask: torch.Tensor,
    priors: dict[str, torch.Tensor],
    scale: float,
    cfg: HudMaskConfig,
) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor]:
    """Chromatic + thin-contour detector for OW outlines & floating healthbars."""
    sens = cfg.outline_sensitivity
    r = center[:, 0:1]
    g = center[:, 1:2]
    b = center[:, 2:3]

    not_white_core = 1.0 - _smoothstep(0.62, 0.82, min_rgb)
    k_bloom = _odd_kernel(21.0 * scale, minimum=7, maximum=39)
    local_luma_avg = _box_blur(luma, k_bloom, k_bloom)
    not_blinding_bloom = 1.0 - _smoothstep(0.72, 0.90, local_luma_avg)

    k_thin = _odd_kernel(7.0 * scale, minimum=3, maximum=13)
    k_med = _odd_kernel(11.0 * scale, minimum=5, maximum=21)

    # BT.709 Cr-aligned crimson opponent channel (`r - 0.78*g - 0.22*b`):
    # Higher sensitivity to crimson outlines over cool-blue backgrounds/VFX
    # (`PHEROMONES`, `calvinsus`) AND stronger rejection of orange/gold/lava!
    c_red = (r - 0.78 * g - 0.22 * b).clamp_min(0.0)
    c_cyan = (0.50 * g + 0.50 * b - r).clamp_min(0.0)

    # Batch thin top-hat across red & cyan channels simultaneously
    rc_thin = _white_tophat(torch.cat([c_red, c_cyan], dim=1), k_thin, k_thin)
    th_red_thin = rc_thin[:, 0:1]
    th_cyan = rc_thin[:, 1:2]
    th_red_med = _white_tophat(c_red, k_med, k_med)
    th_red = torch.maximum(th_red_thin, 0.78 * th_red_med)

    red_purity = (
        _smoothstep(0.22, 0.38, r)
        * _smoothstep(0.11 / sens, 0.24 / sens, r - g)
        * _smoothstep(0.095 / sens, 0.22 / sens, c_red)
        * _smoothstep(0.22, 0.44, sat)
        * not_white_core
    )
    red_outline = _smoothstep(0.062 / sens, 0.18 / sens, th_red) * red_purity

    cyan_purity = (
        _smoothstep(0.28, 0.50, torch.maximum(g, b))
        * _smoothstep(0.08 / sens, 0.22 / sens, torch.minimum(g, b) - r)
        * _smoothstep(0.16 / sens, 0.32 / sens, c_cyan)
        * _smoothstep(0.32, 0.56, sat)
        * not_white_core
        * not_blinding_bloom
    )
    not_weapon_fg = 1.0 - 0.65 * priors["weapon_fg_zone"] * _smoothstep(0.75, 0.95, max_rgb)
    cyan_outline = _smoothstep(0.11 / sens, 0.27 / sens, th_cyan) * cyan_purity * not_weapon_fg

    # --- 3. Floating Healthbars (Vertically thin + horizontally elongated) ---
    k_v = _odd_kernel(11.0 * scale, minimum=5, maximum=21)
    k_h = _odd_kernel(15.0 * scale, minimum=5, maximum=29)

    rc_cat = torch.cat([c_red, c_cyan], dim=1)
    rc_vthin = (rc_cat - _open_rect(rc_cat, k_v, 1)).clamp_min(0.0)
    rc_hbar = _open_rect(rc_vthin, 1, k_h)
    hbar_red = _smoothstep(0.11 / sens, 0.26 / sens, rc_hbar[:, 0:1]) * red_purity
    hbar_cyan = _smoothstep(0.12 / sens, 0.28 / sens, rc_hbar[:, 1:2]) * cyan_purity

    # --- 4. Adaptive Colorblind Yellow / Magenta Outlines & Healthbars ---
    cb_outline = torch.zeros_like(red_outline)
    hbar_cb = torch.zeros_like(hbar_red)

    if cfg.enable_colorblind_outlines:
        ui_palette_roi = priors["ui_palette_roi"]
        roi_area = ui_palette_roi.sum(dim=(2, 3), keepdim=True).clamp_min(1.0)

        yel_ui_px = ((r > 0.75) & (g > 0.70) & (b < 0.28) & ((r - g).abs() < 0.22)).to(center.dtype)
        yel_frac = (yel_ui_px * ui_palette_roi).sum(dim=(2, 3), keepdim=True) / roi_area
        has_yellow_team = _smoothstep(0.015, 0.045, yel_frac)

        mag_ui_px = ((r > 0.72) & (b > 0.58) & (g < 0.35)).to(center.dtype)
        mag_frac = (mag_ui_px * ui_palette_roi).sum(dim=(2, 3), keepdim=True) / roi_area
        has_magenta_team = _smoothstep(0.015, 0.045, mag_frac)

        gameplay_mid = priors["gameplay_mid"]
        c_yel = (torch.minimum(r, g) - b).clamp_min(0.0)
        c_mag = (torch.minimum(r, b) - g).clamp_min(0.0)
        ym_cat = torch.cat([c_yel, c_mag], dim=1)
        ym_thin = _white_tophat(ym_cat, k_thin, k_thin)
        ym_vthin = (ym_cat - _open_rect(ym_cat, k_v, 1)).clamp_min(0.0)
        ym_hbar = _open_rect(ym_vthin, 1, k_h)

        yel_purity = (
            _smoothstep(0.68, 0.85, r)
            * _smoothstep(0.62, 0.82, g)
            * (1.0 - _smoothstep(0.22, 0.42, b))
            * _smoothstep(0.62, 0.82, sat)
            * not_white_core
            * not_blinding_bloom
        )
        yel_outline = has_yellow_team * gameplay_mid * _smoothstep(0.18 / sens, 0.38 / sens, ym_thin[:, 0:1]) * yel_purity
        hbar_yel = has_yellow_team * gameplay_mid * _smoothstep(0.22 / sens, 0.42 / sens, ym_hbar[:, 0:1]) * yel_purity

        mag_purity = (
            _smoothstep(0.62, 0.82, r)
            * _smoothstep(0.45, 0.70, b)
            * (1.0 - _smoothstep(0.32, 0.50, g))
            * _smoothstep(0.50, 0.75, sat)
            * not_white_core
        )
        mag_outline = has_magenta_team * gameplay_mid * _smoothstep(0.14 / sens, 0.32 / sens, ym_thin[:, 1:2]) * mag_purity
        hbar_mag = has_magenta_team * gameplay_mid * _smoothstep(0.16 / sens, 0.34 / sens, ym_hbar[:, 1:2]) * mag_purity

        cb_outline = torch.maximum(yel_outline, mag_outline)
        hbar_cb = torch.maximum(hbar_yel, hbar_mag)

    healthbar_mask = torch.maximum(torch.maximum(hbar_red, hbar_cyan), hbar_cb)

    shift_px = max(3, int(round(14.0 * scale)))
    hbar_up = F.pad(healthbar_mask, (0, 0, 0, shift_px), mode="replicate")[:, :, shift_px:, :]
    healthbar_above_prior = _dilate_rect(
        hbar_up,
        _odd_kernel(15.0 * scale, minimum=5, maximum=27),
        _odd_kernel(21.0 * scale, minimum=7, maximum=37),
    )

    enemy_outline = torch.maximum(red_outline, cb_outline)
    raw_outline = torch.maximum(torch.maximum(enemy_outline, cyan_outline), healthbar_mask)

    k_out_dil = _odd_kernel((3.0 if not cfg.strict_mode else 5.0) * scale, minimum=3, maximum=7)
    outline_dil = _dilate_rect(raw_outline, k_out_dil, k_out_dil)

    outline_mask = outline_dil * viewport_mask * (1.0 - 0.95 * facecam_mask) * (1.0 - 0.85 * hud_static_mask)
    outline_mask = torch.maximum(outline_mask * 0.85, _gaussian_blur(outline_mask, sigma=max(0.6, 0.9 * scale))).clamp(0.0, 1.0)

    return outline_mask, enemy_outline, cyan_outline, healthbar_mask, healthbar_above_prior


# ---------------------------------------------------------------------------
# Public API: compute_hud_masks & HudMasker Module
# ---------------------------------------------------------------------------


def _normalize_input_frames(
    frames_window: torch.Tensor | np.ndarray | Sequence[torch.Tensor | np.ndarray],
    device: str | torch.device | None = None,
) -> tuple[torch.Tensor, str, bool]:
    """Normalize input tensor/ndarray/sequence to (B, T, 3, H, W) float32 in [0, 1].

    Supports:
        - ``torch.Tensor``: ``(B, T, 3, H, W)``, ``(T, 3, H, W)``, ``(3, H, W)``,
          or channels-last ``(T, H, W, 3)`` / ``(H, W, 3)``.
        - ``np.ndarray``: ``(T, H, W, 3)``, ``(H, W, 3)``, ``(T, 3, H, W)``,
          or ``(B, T, 3, H, W)``.
        - ``Sequence[np.ndarray | torch.Tensor]``: list/tuple of frames (e.g.
          ``pipeline.py``'s 5-frame list of ``(H, W, 3)`` float32 NumPy arrays).

    Returns:
        frames_5d: ``(B, T, 3, H, W)`` float32 tensor in ``[0, 1]``.
        input_layout: ``'5d'``, ``'4d_tchw'``, ``'3d_chw'``, or ``'np_hw'``.
        return_numpy: True if caller passed NumPy array(s) so outputs come back
            as CPU float32 ``np.ndarray``s (never breaking ``np.asarray`` on CUDA).
    """
    return_numpy = False

    if isinstance(frames_window, (list, tuple)):
        if len(frames_window) == 0:
            raise ValueError("frames_window sequence must not be empty")
        first = frames_window[0]
        if isinstance(first, np.ndarray):
            return_numpy = True
            arr = np.stack([np.asarray(f) for f in frames_window], axis=0)
            frames = torch.from_numpy(arr)
            if frames.ndim == 4 and frames.shape[-1] == 3 and frames.shape[1] != 3:
                frames = frames.permute(0, 3, 1, 2).contiguous()
            frames = frames.unsqueeze(0)
            layout = "np_hw"
        elif isinstance(first, torch.Tensor):
            stacked = torch.stack(list(frames_window), dim=0)
            if stacked.ndim == 4 and stacked.shape[-1] == 3 and stacked.shape[1] != 3:
                stacked = stacked.permute(0, 3, 1, 2).contiguous()
            frames = stacked.unsqueeze(0)
            layout = "4d_tchw"
        else:
            raise TypeError(f"Unsupported element type in frames_window: {type(first)!r}")
    elif isinstance(frames_window, np.ndarray):
        return_numpy = True
        frames = torch.from_numpy(frames_window)
        if frames.ndim == 3:
            if frames.shape[-1] == 3 and frames.shape[0] != 3:
                frames = frames.permute(2, 0, 1).contiguous()
            frames = frames.unsqueeze(0).unsqueeze(0)
            layout = "np_hw"
        elif frames.ndim == 4:
            if frames.shape[-1] == 3 and frames.shape[1] != 3:
                frames = frames.permute(0, 3, 1, 2).contiguous()
            frames = frames.unsqueeze(0)
            layout = "np_hw"
        elif frames.ndim == 5:
            if frames.shape[-1] == 3 and frames.shape[2] != 3:
                frames = frames.permute(0, 1, 4, 2, 3).contiguous()
            layout = "5d"
        else:
            raise ValueError(f"Unsupported numpy frames_window shape {frames_window.shape}")
    elif isinstance(frames_window, torch.Tensor):
        if frames_window.ndim == 5:
            frames = frames_window
            if frames.shape[-1] == 3 and frames.shape[2] != 3:
                frames = frames.permute(0, 1, 4, 2, 3).contiguous()
            layout = "5d"
        elif frames_window.ndim == 4:
            frames = frames_window
            if frames.shape[-1] == 3 and frames.shape[1] != 3:
                frames = frames.permute(0, 3, 1, 2).contiguous()
            frames = frames.unsqueeze(0)
            layout = "4d_tchw"
        elif frames_window.ndim == 3:
            frames = frames_window
            if frames.shape[-1] == 3 and frames.shape[0] != 3:
                frames = frames.permute(2, 0, 1).contiguous()
            frames = frames.unsqueeze(0).unsqueeze(0)
            layout = "3d_chw"
        else:
            raise ValueError(
                f"Expected frames_window with 3, 4, or 5 dims ((C,H,W), (T,C,H,W), or (B,T,C,H,W)), "
                f"got shape {tuple(frames_window.shape)}"
            )
    else:
        raise TypeError(
            f"frames_window must be a torch.Tensor, np.ndarray, or sequence of frames, "
            f"got {type(frames_window)!r}"
        )

    if frames.shape[2] != 3:
        raise ValueError(
            f"Expected 3 RGB channels, got normalized shape {tuple(frames.shape)}"
        )

    is_uint8 = frames.dtype == torch.uint8
    if device is not None:
        frames = frames.to(device=device)
    frames_f = frames.to(dtype=torch.float32)
    if is_uint8:
        frames_f = frames_f / 255.0
    elif frames_f.numel() > 0 and float(frames_f.amax().item()) > 2.0:
        frames_f = frames_f / 255.0

    frames_f = frames_f.clamp(0.0, 1.0)
    return frames_f, layout, return_numpy


@torch.no_grad()
def compute_hud_masks(
    frames_window: torch.Tensor | np.ndarray | Sequence[torch.Tensor | np.ndarray],
    *,
    center_idx: int | None = None,
    config: HudMaskConfig | None = None,
    output_size: tuple[int, int] | None = None,
    weights: dict[str, float] | None = None,
    device: str | torch.device | None = None,
    return_debug: bool = False,
) -> dict[str, Any]:
    """Compute Overwatch semantic HUD, killfeed/text, outline, and union masks.

    Args:
        frames_window: RGB ``torch.Tensor`` of shape ``(T, 3, H, W)``,
            ``(B, T, 3, H, W)``, or ``(3, H, W)``; OR NumPy array / sequence of
            ``(H, W, 3)`` frames (e.g. from ``pipeline.py``). Float ``[0, 1]`` or
            uint8 ``[0, 255]``.
        center_idx: Temporal index of the target center frame (defaults to ``T // 2``).
        config: Optional :class:`HudMaskConfig`.
        output_size: Optional ``(H_out, W_out)`` for sub-pixel aligned bilinear
            resampling (``align_corners=False``), e.g. ``(2*H, 2*W)`` for 2x fusion.
        weights: Optional dict overriding union weights: keys ``"static"``, ``"text"``,
            ``"outline"`` (also accepts ``"hud_static_mask"``, etc.).
        device: Optional execution device override (useful when passing NumPy frames).
        return_debug: If True, also include intermediate diagnostic masks
            (``viewport_mask``, ``facecam_mask``, ``crosshair_mask``,
            ``killfeed_mask``, ``enemy_outline_mask``, ``ally_outline_mask``,
            ``healthbar_mask``, ``temp_persistence``).

    Returns:
        Dictionary of float32 masks strictly in ``[0.0, 1.0]`` with keys:
        ``hud_static_mask``, ``hud_text_mask``, ``outline_mask``, ``hud_protect_mask``.
        Returns ``torch.Tensor`` when given ``torch.Tensor`` input, or CPU
        ``np.ndarray`` when given NumPy array(s).
    """
    cfg = config if config is not None else HudMaskConfig()
    frames, layout, return_numpy = _normalize_input_frames(frames_window, device=device)
    b, t, _, orig_h, orig_w = frames.shape

    c_idx = (t // 2) if center_idx is None else int(center_idx)
    if not (0 <= c_idx < t):
        raise ValueError(f"center_idx={c_idx} out of range for T={t}")

    # Optional working-resolution cap (<=1080p) so 1440p/4K stays super fast
    if cfg.max_work_height > 0 and orig_h > cfg.max_work_height:
        work_h = int(cfg.max_work_height)
        work_w = max(16, int(round(orig_w * (work_h / float(orig_h)))))
        frames_bt = frames.reshape(b * t, 3, orig_h, orig_w)
        frames = F.interpolate(
            frames_bt, size=(work_h, work_w), mode="bilinear", align_corners=False, antialias=True
        ).reshape(b, t, 3, work_h, work_w)
    h, w = frames.shape[-2], frames.shape[-1]

    center = frames[:, c_idx]  # (B, 3, H, W)
    luma_seq = _rgb_to_luma(frames)  # (B, T, 1, H, W)
    luma = luma_seq[:, c_idx]  # (B, 1, H, W)

    # Step 0: Active viewport detection (handles letterboxed & pillarboxed montages)
    boxes, viewport_mask = _detect_active_viewport(luma_seq, enable=cfg.detect_letterbox)
    priors = _cached_prior_bank(tuple(boxes), h, w, str(center.device), center.dtype)

    # Resolution scale factor based on active viewport height (reference: 1080p)
    avg_active_h = sum(y1 - y0 for _, y0, _, y1 in boxes) / max(len(boxes), 1)
    scale = max(avg_active_h / 1080.0, 0.30)

    # Shared chromatic & morphological features on center frame
    max_rgb = center.amax(dim=1, keepdim=True)
    min_rgb = center.amin(dim=1, keepdim=True)
    sat = (max_rgb - min_rgb) / (max_rgb + 1e-5)

    dx_rgb, dy_rgb = _sobel_xy(center)
    grad_x_maxc = dx_rgb.abs().amax(dim=1, keepdim=True)
    grad_y_maxc = dy_rgb.abs().amax(dim=1, keepdim=True)
    grad_mag = torch.sqrt(dx_rgb * dx_rgb + dy_rgb * dy_rgb + 1e-8).amax(dim=1, keepdim=True)

    # Multi-channel (R, G, B, Y) fused bi-polar morphological top-hat for thin UI strokes
    rgby = torch.cat([center, luma], dim=1)  # (B, 4, H, W)
    k_fine = _odd_kernel(5.0 * scale, minimum=3, maximum=11)
    k_med = _odd_kernel(9.0 * scale, minimum=5, maximum=17)
    tophat_fine = _bipolar_tophat_maxc(rgby, k_fine)
    tophat_med = _bipolar_tophat_maxc(rgby, k_med)
    tophat_any = torch.maximum(tophat_fine, 0.85 * tophat_med)

    k_range = _odd_kernel(5.0 * scale, minimum=3, maximum=9)
    local_range = (_dilate_rect(rgby, k_range, k_range) - _erode_rect(rgby, k_range, k_range)).amax(dim=1, keepdim=True)

    # Step 1: Cut-aware temporal persistence
    temp_persistence, temp_diff, global_motion, has_temporal = _compute_temporal_persistence(
        frames, c_idx, viewport_mask, priors, cfg
    )

    # Step 2: Facecam inset detector (cut/motion pinned + stacked handcam aware)
    facecam_mask = _detect_facecam_mask(
        center, luma, temp_diff, global_motion, has_temporal, boxes, enable=cfg.suppress_facecam
    )

    # Step 3: Static Overwatch HUD mask (priors + UI evidence + temporal persistence)
    hud_static_mask, crosshair_mask, spectator_prior = _compute_hud_static_mask(
        center=center,
        luma=luma,
        sat=sat,
        min_rgb=min_rgb,
        max_rgb=max_rgb,
        grad_mag=grad_mag,
        tophat_any=tophat_any,
        temp_persistence=temp_persistence,
        has_temporal=has_temporal,
        viewport_mask=viewport_mask,
        facecam_mask=facecam_mask,
        priors=priors,
        boxes=boxes,
        scale=scale,
        cfg=cfg,
    )

    # Step 4: Enemy red outlines, ally cyan outlines, & floating healthbars
    (
        outline_mask,
        enemy_outline_mask,
        ally_outline_mask,
        healthbar_mask,
        healthbar_above_prior,
    ) = _compute_outline_mask(
        center=center,
        luma=luma,
        sat=sat,
        min_rgb=min_rgb,
        max_rgb=max_rgb,
        viewport_mask=viewport_mask,
        facecam_mask=facecam_mask,
        hud_static_mask=hud_static_mask,
        priors=priors,
        scale=scale,
        cfg=cfg,
    )

    # Step 5: Dynamic killfeed, elimination names & crisp UI glyphs
    hud_text_mask, killfeed_mask = _compute_hud_text_mask(
        center=center,
        luma=luma,
        sat=sat,
        max_rgb=max_rgb,
        tophat_fine=tophat_fine,
        tophat_med=tophat_med,
        grad_x_maxc=grad_x_maxc,
        grad_y_maxc=grad_y_maxc,
        local_range=local_range,
        temp_persistence=temp_persistence,
        has_temporal=has_temporal,
        viewport_mask=viewport_mask,
        facecam_mask=facecam_mask,
        hud_static_mask=hud_static_mask,
        spectator_prior=spectator_prior,
        healthbar_above_prior=healthbar_above_prior,
        priors=priors,
        scale=scale,
        cfg=cfg,
    )

    # Step 6: Clean, peak-preserving feathered union mask (`hud_protect_mask`)
    merged_weights: dict[str, float] = {
        "static": cfg.static_weight,
        "text": cfg.text_weight,
        "outline": cfg.outline_weight,
    }
    merged_weights.update(cfg.extra_weights)
    if weights:
        for k, val in weights.items():
            if k in ("static", "hud_static", "hud_static_mask"):
                merged_weights["static"] = float(val)
            elif k in ("text", "hud_text", "hud_text_mask"):
                merged_weights["text"] = float(val)
            elif k in ("outline", "outline_mask"):
                merged_weights["outline"] = float(val)

    w_s = max(0.0, merged_weights["static"])
    w_t = max(0.0, merged_weights["text"])
    w_o = max(0.0, merged_weights["outline"])

    # Exclude tight center crosshair from wide union dilation/blur so 1px 1080p
    # crosshair arms stay razor-tight without bloating a halo onto aimed targets!
    static_no_xh = (hud_static_mask * (1.0 - priors["reticle_zone"])).clamp(0.0, 1.0)
    weighted_union = torch.maximum(
        torch.maximum(w_s * static_no_xh, w_t * hud_text_mask),
        w_o * outline_mask,
    ).clamp(0.0, 1.0)

    # Peak-preserving dilation + Gaussian feathering so thin 2px glyphs/outlines
    # maintain >=0.85 core protection while producing smooth C-inf blend aprons.
    k_core = _odd_kernel(max(1.0, cfg.core_dilate_1080p * 2.0 * scale + 1.0), minimum=3, maximum=11)
    sigma_f = max(0.6, cfg.feather_sigma_1080p * scale)
    union_dil = _dilate_rect(weighted_union, k_core, k_core)
    hud_protect_mask = _gaussian_blur(union_dil, sigma=sigma_f)
    # Lock peak + merge surgical sub-pixel crosshair protection without wide bloat
    hud_protect_mask = torch.maximum(weighted_union, hud_protect_mask)
    hud_protect_mask = torch.maximum(hud_protect_mask, (w_s * crosshair_mask * viewport_mask).clamp(0.0, 1.0))

    # Skin-aware soft facecam protection floor applied ONLY on `hud_protect_mask`
    # (keeps `hud_static_mask=0` inside facecam so moving heads/mouths never ghost
    # under temporal flow, while capping Real-ESRGAN porcelain-clay skin collapse!).
    if cfg.facecam_protect_floor > 0.0:
        fc_floor = float(cfg.facecam_protect_floor)
        r_f, g_f, b_f = center[:, 0:1], center[:, 1:2], center[:, 2:3]
        # Illumination-invariant BT.709 YCbCr human skin manifold (handles BOTH
        # warm tungsten room lighting like `honda` AND cool blue-monitor lighting
        # like `drose`, gated strictly inside `facecam_mask` so gameplay is untouched).
        cb_f = (b_f - luma) / 1.8556 + 0.5
        cr_f = (r_f - luma) / 1.5748 + 0.5
        skin_hue = (
            _smoothstep(0.503, 0.518, cr_f)
            * (1.0 - _smoothstep(0.68, 0.76, cr_f))
            * _smoothstep(0.28, 0.34, cb_f)
            * (1.0 - _smoothstep(0.520, 0.542, cb_f))
            * _smoothstep(0.008, 0.032, r_f - g_f)
            * _smoothstep(0.16, 0.28, luma)
            * (1.0 - _smoothstep(0.84, 0.94, luma))
            * (1.0 - _smoothstep(0.55, 0.78, sat))
        )
        skin_smooth = _gaussian_blur(
            skin_hue * (1.0 - _smoothstep(0.07, 0.18, grad_mag)),
            sigma=max(1.5, 2.5 * scale),
        ).clamp(0.0, 1.0)
        # Base dark room gets 0.80*floor (cleans webcam blocks); smooth skin gets up to 1.25*floor (<=0.55)
        fc_map = facecam_mask * (fc_floor * (0.80 + 0.45 * skin_smooth)).clamp(0.0, 0.55)
        hud_protect_mask = torch.maximum(hud_protect_mask, fc_map)

    hud_protect_mask = hud_protect_mask.clamp(0.0, 1.0)

    out: dict[str, torch.Tensor] = {
        "hud_static_mask": hud_static_mask.clamp(0.0, 1.0),
        "hud_text_mask": hud_text_mask.clamp(0.0, 1.0),
        "outline_mask": outline_mask.clamp(0.0, 1.0),
        "hud_protect_mask": hud_protect_mask.clamp(0.0, 1.0),
    }

    if return_debug:
        out.update(
            {
                "viewport_mask": viewport_mask.clamp(0.0, 1.0),
                "facecam_mask": facecam_mask.clamp(0.0, 1.0),
                "crosshair_mask": crosshair_mask.clamp(0.0, 1.0),
                "killfeed_mask": killfeed_mask.clamp(0.0, 1.0),
                "enemy_outline_mask": enemy_outline_mask.clamp(0.0, 1.0),
                "ally_outline_mask": ally_outline_mask.clamp(0.0, 1.0),
                "healthbar_mask": healthbar_mask.clamp(0.0, 1.0),
                "temp_persistence": temp_persistence.clamp(0.0, 1.0),
            }
        )

    # Sub-pixel aligned resize back to original or requested output_size
    target_hw = (int(output_size[0]), int(output_size[1])) if output_size is not None else (orig_h, orig_w)
    if target_hw != (h, w):
        out = {
            k: F.interpolate(m, size=target_hw, mode="bilinear", align_corners=False).clamp(0.0, 1.0)
            for k, m in out.items()
        }

    # Format output shape/type matching caller convention
    if return_numpy:
        if layout == "np_hw":
            return {k: m[0, 0].detach().cpu().numpy().astype(np.float32, copy=False) for k, m in out.items()}
        return {k: m.detach().cpu().numpy().astype(np.float32, copy=False) for k, m in out.items()}

    if layout == "3d_chw":
        out = {k: m.squeeze(0) for k, m in out.items()}

    return out


class HUDProtector(nn.Module):
    """Configurable PyTorch module wrapper around :func:`compute_hud_masks`.

    Matches ``pipeline.py`` instantiation kwargs (``device``, ``static_weight``,
    ``text_weight``, ``outline_weight``, ``feather_px``) and works seamlessly on
    both PyTorch tensors and NumPy frame windows.
    """

    def __init__(
        self,
        config: HudMaskConfig | None = None,
        *,
        device: str | torch.device | None = None,
        static_weight: float | None = None,
        text_weight: float | None = None,
        outline_weight: float | None = None,
        feather_px: float | None = None,
        strict_mode: bool | None = None,
        facecam_protect_floor: float | None = None,
    ) -> None:
        super().__init__()
        cfg = HudMaskConfig() if config is None else HudMaskConfig(**config.__dict__)
        if static_weight is not None:
            cfg.static_weight = float(static_weight)
        if text_weight is not None:
            cfg.text_weight = float(text_weight)
        if outline_weight is not None:
            cfg.outline_weight = float(outline_weight)
        if feather_px is not None:
            cfg.feather_sigma_1080p = max(0.5, float(feather_px) * 0.70)
        if strict_mode is not None:
            cfg.strict_mode = bool(strict_mode)
        if facecam_protect_floor is not None:
            cfg.facecam_protect_floor = max(0.0, min(1.0, float(facecam_protect_floor)))
        self.config = cfg
        self.device = torch.device(device) if device is not None else None

    def compute_hud_masks(
        self,
        frames_window: torch.Tensor | np.ndarray | Sequence[torch.Tensor | np.ndarray],
        *,
        center_idx: int | None = None,
        output_size: tuple[int, int] | None = None,
        weights: dict[str, float] | None = None,
        return_debug: bool = False,
    ) -> dict[str, Any]:
        return compute_hud_masks(
            frames_window,
            center_idx=center_idx,
            config=self.config,
            output_size=output_size,
            weights=weights,
            device=self.device,
            return_debug=return_debug,
        )

    def forward(
        self,
        frames_window: torch.Tensor | np.ndarray | Sequence[torch.Tensor | np.ndarray],
        *,
        center_idx: int | None = None,
        output_size: tuple[int, int] | None = None,
        weights: dict[str, float] | None = None,
        return_debug: bool = False,
    ) -> dict[str, Any]:
        return self.compute_hud_masks(
            frames_window,
            center_idx=center_idx,
            output_size=output_size,
            weights=weights,
            return_debug=return_debug,
        )


# Ergonomic aliases for downstream callers & pipeline auto-discovery
HUDMasker = HUDProtector
HudMasker = HUDProtector
OverwatchHUDMasker = HUDProtector


def make_mask_overlay_rgb(
    frame_rgb: torch.Tensor,
    masks: dict[str, torch.Tensor],
    alpha: float = 0.55,
) -> torch.Tensor:
    """Create a color-coded RGB visualization overlay of the semantic masks.

    Color coding:
        - Blue  (0.15, 0.55, 1.00): ``hud_static_mask``
        - Green (0.10, 1.00, 0.35): ``hud_text_mask``
        - Red   (1.00, 0.15, 0.25): ``outline_mask``
        - White contour tint:       ``hud_protect_mask`` outer edge

    Args:
        frame_rgb: ``(3, H, W)`` or ``(1, 3, H, W)`` float tensor in ``[0, 1]``.
        masks: Output dict from :func:`compute_hud_masks`.
        alpha: Overlay blend strength in ``[0, 1]``.

    Returns:
        ``(3, H, W)`` float32 RGB overlay tensor in ``[0, 1]``.
    """
    img = frame_rgb.detach().to(dtype=torch.float32)
    if img.ndim == 4:
        img = img[0]
    if img.numel() > 0 and float(img.amax().item()) > 2.0:
        img = img / 255.0
    img = img.clamp(0.0, 1.0)
    _, h, w = img.shape

    def _get_2d(key: str) -> torch.Tensor:
        m = masks[key].detach().to(device=img.device, dtype=torch.float32)
        while m.ndim < 4:
            m = m.unsqueeze(0)
        if m.shape[-2:] != (h, w):
            m = F.interpolate(m, size=(h, w), mode="bilinear", align_corners=False)
        return m[0, 0].clamp(0.0, 1.0)

    ms = _get_2d("hud_static_mask")
    mt = _get_2d("hud_text_mask")
    mo = _get_2d("outline_mask")
    mp = _get_2d("hud_protect_mask")

    overlay_color = torch.zeros_like(img)
    # Blue for static HUD
    overlay_color[0] += 0.15 * ms
    overlay_color[1] += 0.55 * ms
    overlay_color[2] += 1.00 * ms
    # Green for text / killfeed
    overlay_color[0] += 0.10 * mt
    overlay_color[1] += 1.00 * mt
    overlay_color[2] += 0.35 * mt
    # Red for outlines & floating healthbars
    overlay_color[0] += 1.00 * mo
    overlay_color[1] += 0.15 * mo
    overlay_color[2] += 0.25 * mo

    overlay_color = overlay_color.clamp(0.0, 1.0)
    strength = (alpha * mp).clamp(0.0, 0.85).unsqueeze(0)
    blended = img * (1.0 - strength) + overlay_color * strength
    return blended.clamp(0.0, 1.0)


__all__ = [
    "HudMaskConfig",
    "HUDProtector",
    "HUDMasker",
    "HudMasker",
    "OverwatchHUDMasker",
    "compute_hud_masks",
    "make_mask_overlay_rgb",
]

"""Optional GPU supervision features from the input video."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import sys
import time
from typing import Any, Dict, Literal, Optional, Tuple, Union

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

THIS_DIR = Path(__file__).resolve().parent
WORKSPACE_ROOT = THIS_DIR.parent
SRC_DIR = WORKSPACE_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from ow_denoise.perception.degradation import (  # noqa: E402
    DegradationConfig,
    OverwatchDegradationEstimator,
    _smoothstep,
)
from ow_denoise.perception.hud_mask import (  # noqa: E402
    HUDProtector,
    HudMaskConfig,
)

AUX_CHANNEL_NAMES_4CH: Tuple[str, ...] = (
    "blockiness",
    "dark_block",
    "hud_protect",
    "outline",
)
AUX_CHANNEL_NAMES_6CH: Tuple[str, ...] = (
    "blockiness",
    "dark_block",
    "hud_protect",
    "outline",
    "motion_blur",
    "vfx_entropy",
)

HudMode = Literal["auto", "full_frame", "patch"]
BaseHudPolicy = Literal["keep", "union", "gpu_only"]


@dataclass(frozen=True)
class V4AuxGTConfig:
    """Configuration for :class:`V4AuxGTGenerator`."""

    color_matrix: str = "bt709"
    # Patch-resolution thresholds enabling rescaled P=24 (720p->1080p 16x16) and
    # P=9.6 (900p->1080p 1.2x) all the way down to 128x128 / 192x192 training crops.
    min_patch_for_24px: int = 96
    min_patch_for_900p: int = 96
    # Dark-block synthesis (Weber-Fechner shadow macroblocks + 5-6-bit banding).
    dark_blk_gain: float = 1.35
    dark_band_threshold_lo: float = 0.32
    dark_band_threshold_hi: float = 0.72
    dark_band_weight: float = 0.85
    # HUD masker configuration: STRICT facecam_protect_floor=0.0 (#189/#191)!
    hud_mode: HudMode = "auto"
    base_hud_policy: BaseHudPolicy = "keep"
    facecam_protect_floor: float = 0.0
    detect_letterbox: bool = False
    suppress_facecam: bool = True
    enable_colorblind_outlines: bool = True
    # CUDA Graph acceleration for static training batch shapes on GPU (no-op on CPU).
    use_cuda_graph: bool = True
    max_cuda_graphs: int = 4


def _normalize_window_5d(
    lr_input: torch.Tensor,
    *,
    device: Optional[torch.device] = None,
) -> Tuple[torch.Tensor, bool]:
    """Normalize input tensor to `(B, T, 3, H, W)` float32 in `[0, 1]` with zero CPU sync.

    Accepted input shapes:
      - `(B, T, 3, H, W)` -> `(B, T, 3, H, W)`
      - `(B, 15, H, W)`   -> `(B, 5, 3, H, W)` (5-frame `OWVSRStudentV4` stack)
      - `(B, 21, H, W)`   -> `(B, 7, 3, H, W)` (7-frame rollout stack)
      - `(B, 3, H, W)`    -> `(B, 1, 3, H, W)`
      - `(3, H, W)`       -> `(1, 1, 3, H, W)` (returns `was_3d=True`)
    """
    was_3d = False
    x = lr_input
    if device is not None and x.device != device:
        x = x.to(device=device, non_blocking=True)

    is_u8 = x.dtype == torch.uint8
    if x.ndim == 3:
        if x.shape[0] != 3:
            raise ValueError(f"Expected 3D input (3, H, W), got {tuple(x.shape)}")
        x = x.unsqueeze(0).unsqueeze(0)
        was_3d = True
    elif x.ndim == 4:
        b, c, h, w = x.shape
        if c == 3:
            x = x.unsqueeze(1)
        elif c % 3 == 0 and c in (9, 15, 21):
            x = x.reshape(b, c // 3, 3, h, w)
        else:
            raise ValueError(
                f"Expected 4D input (B, 3|9|15|21, H, W), got {tuple(x.shape)}"
            )
    elif x.ndim == 5:
        if x.shape[2] != 3:
            raise ValueError(f"Expected 5D input (B, T, 3, H, W), got {tuple(x.shape)}")
    else:
        raise ValueError(f"Expected 3D/4D/5D tensor, got {tuple(x.shape)}")

    x_f = x.to(dtype=torch.float32)
    if is_u8:
        x_f = x_f * (1.0 / 255.0)
    else:
        # Branchless 0..255 auto-scaling (zero CPU-GPU sync, CUDAGraph-safe!)
        scale = torch.where(
            x_f.amax() > 2.0,
            x_f.new_tensor(1.0 / 255.0),
            x_f.new_tensor(1.0),
        )
        x_f = x_f * scale
    x_f = torch.nan_to_num(x_f, nan=0.0, posinf=1.0, neginf=0.0).clamp_(0.0, 1.0)
    return x_f, was_3d


def _dilate2d(x: torch.Tensor, kh: int, kw: int) -> torch.Tensor:
    out = x
    if kw > 1:
        out = F.max_pool2d(out, kernel_size=(1, kw), stride=1, padding=(0, kw // 2))
    if kh > 1:
        out = F.max_pool2d(out, kernel_size=(kh, 1), stride=1, padding=(kh // 2, 0))
    return out


def _erode2d(x: torch.Tensor, kh: int, kw: int) -> torch.Tensor:
    return -_dilate2d(-x, kh, kw)


def _open2d(x: torch.Tensor, kh: int, kw: int) -> torch.Tensor:
    return _dilate2d(_erode2d(x, kh, kw), kh, kw)


def _white_tophat(x: torch.Tensor, k: int) -> torch.Tensor:
    return (x - _open2d(x, k, k)).clamp_min(0.0)


def _bipolar_tophat_maxc(x: torch.Tensor, k: int) -> torch.Tensor:
    opened = _open2d(x, k, k)
    closed = _erode2d(_dilate2d(x, k, k), k, k)
    wth = (x - opened).clamp_min(0.0)
    bth = (closed - x).clamp_min(0.0)
    return torch.maximum(wth, bth).amax(dim=1, keepdim=True)


class V4AuxGTGenerator(nn.Module):
    """Fast batched GPU/CPU `aux_gt` supervisor for `OWVSR-v4-Ultra-25M` training.

    Wraps:
      1. :class:`OverwatchDegradationEstimator` (calibrated HD `P=8/16/12/24/9.6`
         blockiness, Weber-Fechner dark-wall sensitivity, psychovisual interior-
         texture masking, `<= 0.003` clean floor, dark banding).
      2. :class:`HUDProtector` with ``facecam_protect_floor=0.0`` (OW1 & OW2 HUD,
         killfeed, solid 7x7 crosshair, 4-palette colorblind outlines) for full
         frames + a zero-sync shift-equivariant batched GPU patch path for square
         training crops (`128x128`, `192x192`).
    """

    def __init__(
        self,
        config: Optional[V4AuxGTConfig] = None,
        *,
        device: Optional[Union[str, torch.device]] = None,
    ) -> None:
        super().__init__()
        cfg = V4AuxGTConfig() if config is None else config
        if cfg.facecam_protect_floor != 0.0:
            raise ValueError(
                "V4AuxGTGenerator requires facecam_protect_floor=0.0 per #189/#191 "
                "so dark streamer webcams remain deblockable under hud_safe."
            )
        self.config = cfg

        deg_cfg = DegradationConfig(
            color_matrix=cfg.color_matrix,
            block_periods=(8, 12, 16),
            enable_24px_macroblock=True,
            enable_900p_fractional=True,
            use_cuda_graph=False,  # V4AuxGTGenerator manages its own fused graph!
        )
        self.deg_estimator = OverwatchDegradationEstimator(deg_cfg).eval()
        for p in self.deg_estimator.parameters():
            p.requires_grad_(False)

        hud_cfg = HudMaskConfig(
            facecam_protect_floor=0.0,
            detect_letterbox=cfg.detect_letterbox,
            suppress_facecam=cfg.suppress_facecam,
            enable_colorblind_outlines=cfg.enable_colorblind_outlines,
        )
        self.hud_masker = HUDProtector(hud_cfg).eval()
        for p in self.hud_masker.parameters():
            p.requires_grad_(False)

        # Static-shape CUDA Graph cache for zero-overhead batched GPU training
        self._cuda_graphs: Dict[Tuple[Any, ...], Any] = {}

        if device is not None:
            self.to(device)

    @staticmethod
    def _combine_xy(
        rx: torch.Tensor,
        ry: torch.Tensor,
        *,
        strict_2d: bool = False,
        pure_2d: bool = False,
    ) -> torch.Tensor:
        if pure_2d:
            # Rescaled grids on tiny patches (<384px, e.g. only 8 blocks for P=24) must
            # coincide along BOTH X and Y axes so a single 1D pillar never triggers an FP.
            return torch.sqrt((rx * ry).clamp_min(0.0) + 1e-12)
        if strict_2d:
            return 0.10 * 0.5 * (rx + ry) + 0.90 * torch.sqrt((rx * ry).clamp_min(0.0) + 1e-12)
        return 0.38 * 0.5 * (rx + ry) + 0.62 * torch.sqrt((rx * ry).clamp_min(0.0) + 1e-12)

    def _compute_blockiness_all_scales_half(
        self,
        y: torch.Tensor,
        dx_y: torch.Tensor,
        dy_y: torch.Tensor,
        dx_c: torch.Tensor,
        dy_c: torch.Tensor,
        g_mag: torch.Tensor,
        active_half: torch.Tensor,
        half_hw: Tuple[int, int],
    ) -> torch.Tensor:
        """Compute exact calibrated blockiness at native half-res `(H/2, W/2)`.

        At `min(H, W) >= 720`, executes the exact same operations as
        `OverwatchDegradationEstimator._compute_blockiness` (bit-exact parity).
        For training patches (`96 <= min(H, W) < 720`, e.g. `128x128` / `192x192`),
        also activates the rescaled `P = 24` (`720p -> 1080p` 16x16) and `P = 9.6`
        (`900p -> 1080p` 1.2x) branches using `deg_estimator._axis_period_blockiness`.
        """
        deg = self.deg_estimator
        dcfg = deg.config
        h, w = dx_y.shape[-2], dx_y.shape[-1]
        min_dim = min(h, w)

        if min_dim >= 720:
            return deg._compute_blockiness(
                y, dx_y, dy_y, dx_c, dy_c, g_mag, active_half, half_hw
            )

        # Identical preprocessing to OverwatchDegradationEstimator._compute_blockiness
        dark_gain = 1.0 + dcfg.dark_block_boost * (
            _smoothstep(y, 0.012, 0.045) * (1.0 - _smoothstep(y, 0.08, 0.38))
        )
        edge_amp = torch.maximum(
            F.max_pool2d(g_mag, 3, stride=1, padding=1),
            F.max_pool2d(torch.maximum(dx_y, dy_y), 3, stride=1, padding=1),
        )
        g_scaled = edge_amp * (1.0 / 0.24)
        g_sq2 = g_scaled * g_scaled
        not_huge = 1.0 / (1.0 + g_sq2 * g_sq2)
        gx = ((dx_y * dark_gain + 0.85 * dx_c) * not_huge).clamp_(max=0.25)
        gy = ((dy_y * dark_gain + 0.85 * dy_c) * not_huge).clamp_(max=0.25)

        best_ratio = torch.zeros(
            (dx_y.shape[0], 1, half_hw[0], half_hw[1]),
            device=dx_y.device,
            dtype=dx_y.dtype,
        )

        strict_2d_patch = min_dim < 384

        # Native P=8, P=16 and rescaled P=12 (720p->1080p 8x8)
        for p in dcfg.block_periods:
            is_resc = p not in (8, 16)
            rx = deg._axis_period_blockiness(gx, p, "x", half_hw, is_rescaled=is_resc)
            ry = deg._axis_period_blockiness(gy, p, "y", half_hw, is_rescaled=is_resc)
            best_ratio = torch.maximum(
                best_ratio,
                self._combine_xy(rx, ry, strict_2d=strict_2d_patch, pure_2d=(strict_2d_patch and is_resc)),
            )

        # Rescaled P=24 (720p->1080p 16x16 macroblocks): active down to min_patch_for_24px (96px)
        if dcfg.enable_24px_macroblock and min_dim >= self.config.min_patch_for_24px:
            gxy2 = F.avg_pool2d(torch.cat([gx, gy], dim=1), 2, stride=2, ceil_mode=True)
            rx24 = deg._axis_period_blockiness(gxy2[:, 0:1], 12, "x", half_hw, is_rescaled=True)
            ry24 = deg._axis_period_blockiness(gxy2[:, 1:2], 12, "y", half_hw, is_rescaled=True)
            best_ratio = torch.maximum(
                best_ratio, self._combine_xy(rx24, ry24, pure_2d=strict_2d_patch)
            )

        # Rescaled P=9.6 (900p->1080p 1.2x fractional 8x8): active down to min_patch_for_900p (96px)
        if dcfg.enable_900p_fractional and min_dim >= self.config.min_patch_for_900p:
            h9 = max(24, int(round(h * 5.0 / 6.0)))
            w9 = max(24, int(round(w * 5.0 / 6.0)))
            gx_strip = F.avg_pool2d(gx, kernel_size=(4, 1), stride=(4, 1), ceil_mode=True)
            gx9 = F.interpolate(
                gx_strip, size=(gx_strip.shape[-2], w9), mode="bilinear", align_corners=False
            )
            gy_strip = F.avg_pool2d(gy, kernel_size=(1, 4), stride=(1, 4), ceil_mode=True)
            gy9 = F.interpolate(
                gy_strip, size=(h9, gy_strip.shape[-1]), mode="bilinear", align_corners=False
            )
            rx9 = deg._axis_period_blockiness(
                gx9, 8, "x", half_hw, pre_pooled=True, is_rescaled=True
            )
            ry9 = deg._axis_period_blockiness(
                gy9, 8, "y", half_hw, pre_pooled=True, is_rescaled=True
            )
            best_ratio = torch.maximum(
                best_ratio, 0.92 * self._combine_xy(rx9, ry9, pure_2d=strict_2d_patch)
            )

        smooth = deg._gauss_blur(best_ratio * active_half, dcfg.smooth_sigma_half)
        return (1.0 - torch.exp(-smooth / max(dcfg.blockiness_scale, 1e-4))).clamp(0.0, 1.0)

    def _compute_dark_block_half(
        self,
        y_half: torch.Tensor,
        blockiness_half: torch.Tensor,
        dark_banding_half: torch.Tensor,
        active_half: torch.Tensor,
    ) -> torch.Tensor:
        """Synthesize `ch 1` (`dark_block`): dark-wall macroblocks + strong dark banding.

        Design invariants:
          - Pure-black letterbox (`Y < 0.012`) -> `0.0`.
          - Bright gameplay (`Y > 0.38`) -> `0.0` (never leaks bright blocks into dark-wall slack).
          - Clean high-bitrate HD textures -> `<= 0.005`.
          - Dark 8/12/16/24/9.6 macroblocks (`skimask`, `PHEROMONES hs4/hs6`) -> `0.50-1.00`.
          - Severe 5-6-bit dark shadow banding (`dark_banding > 0.50`) -> `0.40-0.85`.
        """
        cfg = self.config
        dark_luma = (
            _smoothstep(y_half, 0.012, 0.045)
            * (1.0 - _smoothstep(y_half, 0.20, 0.38))
            * active_half
        )
        dark_blk_core = (blockiness_half * (cfg.dark_blk_gain * dark_luma)).clamp(0.0, 1.0)
        # Only severe posterization/banding plateaus activate without DCT block seams
        # so clean uncompressed subtle shadows stay near 0.0!
        band_strong = (
            _smoothstep(dark_banding_half, cfg.dark_band_threshold_lo, cfg.dark_band_threshold_hi)
            * cfg.dark_band_weight
            * dark_luma
        )
        return torch.maximum(dark_blk_core, band_strong).clamp(0.0, 1.0)

    def _compute_patch_hud_and_outline_half(
        self,
        frames_5d: torch.Tensor,
        c_idx: int,
        y_center: torch.Tensor,
        half_hw: Tuple[int, int],
    ) -> Tuple[torch.Tensor, torch.Tensor]:
        """Zero-sync shift-equivariant batched GPU HUD-glyph & 5-palette outline detector.

        Used strictly on cropped training patches (`hud_mode="patch"`) where full-frame
        16:9 layout priors (`kf_zone`, `bottom_hud`, `center_crosshair`) do not apply.
        Enforces `facecam_protect_floor = 0.0` (zero false protection on smooth skin).
        """
        b, t, _, h, w = frames_5d.shape
        center = frames_5d[:, c_idx]  # (B, 3, H, W)
        r, g, b_ch = center[:, 0:1], center[:, 1:2], center[:, 2:3]
        max_rgb = torch.maximum(torch.maximum(r, g), b_ch)
        min_rgb = torch.minimum(torch.minimum(r, g), b_ch)
        sat = (max_rgb - min_rgb) / (max_rgb + 1e-5)

        # --- 1. 5-Palette OW1/OW2 Thin-Contour Outline Detector (ch 3) ---
        # Red (default enemy), Cyan (default ally), Yellow/Magenta/Green (OW2 colorblind)
        not_white = 1.0 - _smoothstep(min_rgb, 0.62, 0.82)
        c_red = (r - 0.78 * g - 0.22 * b_ch).clamp_min(0.0)
        c_cyan = (0.50 * g + 0.50 * b_ch - r).clamp_min(0.0)
        c_yel = (torch.minimum(r, g) - b_ch).clamp_min(0.0)
        c_mag = (torch.minimum(r, b_ch) - g).clamp_min(0.0)
        c_grn = (g - 0.60 * r - 0.40 * b_ch).clamp_min(0.0)

        # Single batched 5-channel white top-hat (k=7 rejects large solid walls!)
        c5 = torch.cat([c_red, c_cyan, c_yel, c_mag, c_grn], dim=1)
        th5 = _white_tophat(c5, k=7)

        red_o = (
            _smoothstep(th5[:, 0:1], 0.062, 0.18)
            * _smoothstep(r, 0.22, 0.38)
            * _smoothstep(r - g, 0.11, 0.24)
            * _smoothstep(c_red, 0.095, 0.22)
            * _smoothstep(sat, 0.22, 0.44)
            * not_white
        )
        cyan_o = (
            _smoothstep(th5[:, 1:2], 0.10, 0.25)
            * _smoothstep(torch.maximum(g, b_ch), 0.28, 0.50)
            * _smoothstep(torch.minimum(g, b_ch) - r, 0.08, 0.22)
            * _smoothstep(sat, 0.30, 0.54)
            * not_white
        )
        yel_o = (
            _smoothstep(th5[:, 2:3], 0.15, 0.34)
            * _smoothstep(r, 0.64, 0.84)
            * _smoothstep(g, 0.58, 0.80)
            * (1.0 - _smoothstep(b_ch, 0.24, 0.44))
            * _smoothstep(sat, 0.55, 0.78)
            * not_white
        )
        mag_o = (
            _smoothstep(th5[:, 3:4], 0.13, 0.30)
            * _smoothstep(r, 0.58, 0.80)
            * _smoothstep(b_ch, 0.44, 0.68)
            * (1.0 - _smoothstep(g, 0.32, 0.50))
            * _smoothstep(sat, 0.46, 0.72)
            * not_white
        )
        grn_o = (
            _smoothstep(th5[:, 4:5], 0.14, 0.32)
            * _smoothstep(g, 0.50, 0.76)
            * _smoothstep(g - torch.maximum(r, b_ch), 0.14, 0.30)
            * _smoothstep(sat, 0.45, 0.72)
            * not_white
        )
        outline_full = torch.maximum(
            torch.maximum(torch.maximum(red_o, cyan_o), torch.maximum(yel_o, mag_o)),
            grn_o,
        ).clamp(0.0, 1.0)

        # --- 2. Shift-Equivariant Thin-Glyph + Temporal-Persistence HUD Detector (ch 2) ---
        rgby = torch.cat([center, y_center], dim=1)
        tophat_fine = _bipolar_tophat_maxc(rgby, k=5)
        local_rng = (_dilate2d(rgby, 5, 5) - _erode2d(rgby, 5, 5)).amax(dim=1, keepdim=True)
        crisp_glyph = _smoothstep(tophat_fine, 0.14, 0.32) * _smoothstep(local_rng, 0.24, 0.48)

        # Horizontal word/pill coherence: distinguishes text lines from isolated map speckle
        glyph_density = F.avg_pool2d(crisp_glyph, kernel_size=(3, 15), stride=1, padding=(1, 7))
        text_line = crisp_glyph * _smoothstep(glyph_density, 0.06, 0.20)

        if t >= 3:
            # Cut-aware temporal persistence across the window (motion-gated so static
            # walls in frozen camera patches never get mislabeled as HUD!).
            luma_w = (
                0.2126 * frames_5d[:, :, 0:1]
                + 0.7152 * frames_5d[:, :, 1:2]
                + 0.0722 * frames_5d[:, :, 2:3]
            )  # (B, T, 1, H, W)
            diff_c = (luma_w - y_center.unsqueeze(1)).abs()  # (B, T, 1, H, W)
            # Exclude hard cuts per-neighbor (branchless, zero .item() sync!)
            frame_mad = diff_c.mean(dim=(-2, -1), keepdim=True)
            not_cut = (1.0 - _smoothstep(frame_mad, 0.16, 0.26))
            # Zero out center index weight
            eye_mask = torch.ones((1, t, 1, 1, 1), device=frames_5d.device, dtype=frames_5d.dtype)
            eye_mask[:, c_idx] = 0.0
            w_nb = not_cut * eye_mask
            w_sum = w_nb.sum(dim=1).clamp_min(1e-5)
            mean_diff = (diff_c * w_nb).sum(dim=1) / w_sum  # (B, 1, H, W)
            # Global patch motion: only boost temporal static HUD when background actually moves
            patch_motion = (frame_mad * w_nb).sum(dim=1) / w_sum  # (B, 1, 1, 1)
            has_motion = _smoothstep(patch_motion, 0.018, 0.055)
            static_persist = (1.0 - _smoothstep(mean_diff, 0.012, 0.045)) * has_motion
            hud_static_glyph = crisp_glyph * static_persist
            hud_full = torch.maximum(text_line, hud_static_glyph)
        else:
            hud_full = text_line

        hud_full = torch.maximum(hud_full, 0.85 * outline_full)
        # Peak-preserving 3x3 dilation + half-res pool matching OWVSRStudentV4 aux_head
        hud_dil = _dilate2d(hud_full, 3, 3)
        out_dil = _dilate2d(outline_full, 3, 3)
        hud_half = F.interpolate(
            torch.cat([hud_dil, out_dil], dim=1),
            size=half_hw,
            mode="bilinear",
            align_corners=False,
        ).clamp(0.0, 1.0)
        return hud_half[:, 0:1], hud_half[:, 1:2]

    def _compute_core_eager(
        self,
        frames_5d: torch.Tensor,
        *,
        center_idx: int,
        base_aux_gt: Optional[torch.Tensor],
        use_full_frame_hud: bool,
        return_extra: bool,
    ) -> Tuple[torch.Tensor, Optional[Dict[str, torch.Tensor]]]:
        """Pure-PyTorch float32 eager core returning `((B, 4, H2, W2), extra_dict)`."""
        deg = self.deg_estimator
        cfg = self.config
        cm = "bt601" if cfg.color_matrix.lower() in ("bt601", "601", "smpte170m", "bt470bg") else "bt709"

        b, t, _, h, w = frames_5d.shape
        h2, w2 = (h + 1) // 2, (w + 1) // 2
        half_hw = (h2, w2)
        center = frames_5d[:, center_idx]  # (B, 3, H, W)

        # Shared BT.709/BT.601 YCbCr + 1st diffs + Sobel on center frame (native float32)
        ycc = deg._rgb_to_ycc(center, cm)
        y = ycc[:, 0:1]
        v_max = center.amax(dim=1, keepdim=True)
        y_half = F.avg_pool2d(y, 2, stride=2, ceil_mode=True)

        v_max_half = F.max_pool2d(v_max, 2, stride=2, ceil_mode=True)
        active_half = _smoothstep(F.max_pool2d(v_max_half, 5, stride=1, padding=2), 0.012, 0.035)

        d_x = F.pad((ycc[:, :, :, 1:] - ycc[:, :, :, :-1]).abs(), (0, 1, 0, 0), mode="replicate")
        d_y = F.pad((ycc[:, :, 1:, :] - ycc[:, :, :-1, :]).abs(), (0, 0, 0, 1), mode="replicate")
        dx_y, dx_c = d_x[:, 0:1], d_x[:, 1:2] + d_x[:, 2:3]
        dy_y, dy_c = d_y[:, 0:1], d_y[:, 1:2] + d_y[:, 2:3]

        if return_extra:
            y_s1 = deg._gauss_blur(y, 1.1)
            gx_both, gy_both = deg._sobel(torch.cat([y, y_s1], dim=1))
            gx, gy = gx_both[:, 0:1], gy_both[:, 0:1]
            gx1, gy1 = gx_both[:, 1:2], gy_both[:, 1:2]
            g_raw_sq = gx * gx + gy * gy
            g_s1_sq = gx1 * gx1 + gy1 * gy1
            g_mag = torch.sqrt(g_raw_sq + 1e-10)
        else:
            gx, gy = deg._sobel(y)
            g_mag = torch.sqrt(gx * gx + gy * gy + 1e-10)

        # ch 0: exact calibrated blockiness (P=8/16/12/24/9.6 at ALL resolutions >= 96px!)
        blockiness_h = self._compute_blockiness_all_scales_half(
            y, dx_y, dy_y, dx_c, dy_c, g_mag, active_half, half_hw
        )
        # dark_banding_h at native half-res -> ch 1: dark_block
        dark_banding_h = deg._compute_dark_banding(
            y_half, dx_y, dy_y, g_mag, blockiness_h, active_half
        )
        dark_block_h = self._compute_dark_block_half(
            y_half, blockiness_h, dark_banding_h, active_half
        )

        # ch 2 & ch 3: HUD protect (facecam_protect_floor=0.0) & 5-palette outline
        if base_aux_gt is not None and cfg.base_hud_policy == "keep":
            base_f = base_aux_gt.to(device=center.device, dtype=torch.float32)
            if base_f.ndim == 3:
                base_f = base_f.unsqueeze(0)
            ch23 = base_f[:, 2:4] if base_f.shape[1] >= 4 else base_f[:, 0:2]
            if ch23.shape[-2:] != half_hw:
                ch23 = F.interpolate(ch23, size=half_hw, mode="bilinear", align_corners=False)
            hud_h = ch23[:, 0:1].clamp(0.0, 1.0)
            outline_h = ch23[:, 1:2].clamp(0.0, 1.0)
        else:
            if use_full_frame_hud:
                hm = self.hud_masker(frames_5d, center_idx=center_idx, output_size=half_hw)
                hud_h = hm["hud_protect_mask"].to(device=center.device, dtype=torch.float32)
                outline_h = hm["outline_mask"].to(device=center.device, dtype=torch.float32)
            else:
                hud_h, outline_h = self._compute_patch_hud_and_outline_half(
                    frames_5d, center_idx, y, half_hw
                )

            if base_aux_gt is not None and cfg.base_hud_policy == "union":
                base_f = base_aux_gt.to(device=center.device, dtype=torch.float32)
                if base_f.ndim == 3:
                    base_f = base_f.unsqueeze(0)
                ch23 = base_f[:, 2:4] if base_f.shape[1] >= 4 else base_f[:, 0:2]
                if ch23.shape[-2:] != half_hw:
                    ch23 = F.interpolate(ch23, size=half_hw, mode="bilinear", align_corners=False)
                hud_h = torch.maximum(hud_h, ch23[:, 0:1].clamp(0.0, 1.0))
                outline_h = torch.maximum(outline_h, ch23[:, 1:2].clamp(0.0, 1.0))

        aux_4ch = torch.cat([blockiness_h, dark_block_h, hud_h, outline_h], dim=1)
        aux_4ch = torch.nan_to_num(aux_4ch, nan=0.0, posinf=1.0, neginf=0.0).clamp_(0.0, 1.0)

        if not return_extra:
            return aux_4ch, None

        # Optional extra calibrated maps at native half-res (zero 2x upsample waste!)
        imm_ycc = deg._immerkaer_hp(ycc).abs()
        prev_ycc = deg._rgb_to_ycc(frames_5d[:, center_idx - 1], cm) if center_idx > 0 else None
        next_ycc = deg._rgb_to_ycc(frames_5d[:, center_idx + 1], cm) if center_idx + 1 < t else None
        noise_h, sigma_est_h, vfx_innov_h = deg._compute_noise(
            ycc, g_s1_sq, imm_ycc, active_half, prev_ycc, next_ycc, None, None, half_hw
        )
        motion_blur_h, _ = deg._compute_motion_blur(
            y, y_s1, g_raw_sq, g_s1_sq, y_half, sigma_est_h, active_half
        )
        chroma = v_max - center.amin(dim=1, keepdim=True)
        vfx_h = deg._compute_vfx_entropy(
            ycc, v_max, chroma, gx, gy, dy_y + dy_c, active_half, vfx_innov_h, hud_h
        )
        extra = {
            "blockiness_map": blockiness_h,
            "dark_block_map": dark_block_h,
            "dark_banding_map": torch.nan_to_num(dark_banding_h, nan=0.0, posinf=1.0, neginf=0.0).clamp(0.0, 1.0),
            "hud_protect_mask": hud_h,
            "outline_mask": outline_h,
            "motion_blur_map": torch.nan_to_num(motion_blur_h, nan=0.0, posinf=1.0, neginf=0.0).clamp(0.0, 1.0),
            "vfx_entropy_map": torch.nan_to_num(vfx_h, nan=0.0, posinf=1.0, neginf=0.0).clamp(0.0, 1.0),
            "noise_map": torch.nan_to_num(noise_h, nan=0.0, posinf=1.0, neginf=0.0).clamp(0.0, 1.0),
        }
        return aux_4ch, extra

    def _run_with_cuda_graph(
        self,
        frames_5d: torch.Tensor,
        *,
        center_idx: int,
        base_aux_gt: Optional[torch.Tensor],
        return_extra: bool,
    ) -> Optional[torch.Tensor]:
        """Replay cached static-shape CUDA Graph for `<0.4 ms/batch` GPU supervision."""
        if not (
            self.config.use_cuda_graph
            and frames_5d.is_cuda
            and not return_extra
            and not torch.cuda.is_current_stream_capturing()
        ):
            return None
        dev = frames_5d.device
        if base_aux_gt is not None and base_aux_gt.device != dev:
            return None

        key = (
            dev.index,
            tuple(frames_5d.shape),
            center_idx,
            None if base_aux_gt is None else (tuple(base_aux_gt.shape), base_aux_gt.dtype),
            self.config.base_hud_policy,
        )
        entry = self._cuda_graphs.get(key)
        if key in self._cuda_graphs and entry is None:
            return None

        if entry is None:
            if len(self._cuda_graphs) >= max(1, self.config.max_cuda_graphs):
                oldest = next(iter(self._cuda_graphs))
                del self._cuda_graphs[oldest]
            try:
                buf_x = frames_5d.detach().clone()
                buf_base = None if base_aux_gt is None else base_aux_gt.detach().clone()
                s = torch.cuda.Stream(device=dev)
                s.wait_stream(torch.cuda.current_stream(dev))
                with torch.cuda.stream(s):
                    for _ in range(2):
                        self._compute_core_eager(
                            buf_x,
                            center_idx=center_idx,
                            base_aux_gt=buf_base,
                            use_full_frame_hud=False,
                            return_extra=False,
                        )
                torch.cuda.current_stream(dev).wait_stream(s)
                g = torch.cuda.CUDAGraph()
                with torch.cuda.graph(g):
                    buf_out, _ = self._compute_core_eager(
                        buf_x,
                        center_idx=center_idx,
                        base_aux_gt=buf_base,
                        use_full_frame_hud=False,
                        return_extra=False,
                    )
                entry = (g, buf_x, buf_base, buf_out)
                self._cuda_graphs[key] = entry
            except Exception:
                self._cuda_graphs[key] = None
                return None

        g, buf_x, buf_base, buf_out = entry
        buf_x.copy_(frames_5d)
        if buf_base is not None and base_aux_gt is not None:
            buf_base.copy_(base_aux_gt)
        g.replay()
        return buf_out.clone()

    def _resolve_full_frame_hud(self, h: int, w: int) -> bool:
        mode = self.config.hud_mode
        if mode == "full_frame":
            return True
        if mode == "patch":
            return False
        # Auto: full 16:9 / wide HD frames use full Overwatch layout priors;
        # square / small training crops (`128x128`, `192x192`, `256x256`) use
        # the zero-sync shift-equivariant GPU patch detector!
        return (w >= 320) and (h >= 180) and (float(w) / float(max(h, 1)) >= 1.40)

    @torch.no_grad()
    def forward(
        self,
        lr_window: torch.Tensor,
        *,
        center_idx: Optional[int] = None,
        base_aux_gt: Optional[torch.Tensor] = None,
        return_extra: bool = False,
    ) -> Union[torch.Tensor, Tuple[torch.Tensor, Dict[str, torch.Tensor]]]:
        """Generate `(B, 4, (H+1)//2, (W+1)//2)` float32 `aux_gt` in `[0, 1]`.

        Args:
            lr_window: `(B, T, 3, H, W)`, `(B, 15|21, H, W)`, `(B, 3, H, W)`, or
                `(3, H, W)` RGB tensor in `[0, 1]` (or `[0, 255]`).
            center_idx: Index of target center frame (defaults to `T // 2`).
            base_aux_gt: Optional `(B, 4, H/2, W/2)` (or `(B, 2, H/2, W/2)`) tensor
                from CPU dataloader whose `ch 2:4` (`hud_protect`, `outline`) can be
                kept or unioned according to `config.base_hud_policy`.
            return_extra: If True, returns `(aux_4ch, extra_maps_dict)` including
                `motion_blur_map`, `vfx_entropy_map`, `dark_banding_map`, `noise_map`.
        """
        frames_5d, was_3d = _normalize_window_5d(lr_window)
        _, t, _, h, w = frames_5d.shape
        c_idx = (t // 2) if center_idx is None else int(center_idx)
        if not (0 <= c_idx < t):
            raise ValueError(f"center_idx={c_idx} out of range for T={t}")

        use_full_hud = self._resolve_full_frame_hud(h, w)
        # Note: Full-frame HUDProtector contains Python box checks (incompatible with
        # CUDAGraph), whereas patch & base_aux_gt replace_ch01 paths are 100% graph-safe!
        graph_eligible = (not use_full_hud) or (
            base_aux_gt is not None and self.config.base_hud_policy == "keep"
        )

        aux_4ch: Optional[torch.Tensor] = None
        extra: Optional[Dict[str, torch.Tensor]] = None
        if graph_eligible and frames_5d.is_cuda and not return_extra:
            aux_4ch = self._run_with_cuda_graph(
                frames_5d,
                center_idx=c_idx,
                base_aux_gt=base_aux_gt,
                return_extra=False,
            )

        if aux_4ch is None:
            aux_4ch, extra = self._compute_core_eager(
                frames_5d,
                center_idx=c_idx,
                base_aux_gt=base_aux_gt,
                use_full_frame_hud=use_full_hud,
                return_extra=return_extra,
            )

        if was_3d:
            aux_4ch = aux_4ch.squeeze(0)
            if extra is not None:
                extra = {k: v.squeeze(0) for k, v in extra.items()}

        if return_extra:
            assert extra is not None
            return aux_4ch, extra
        return aux_4ch

    @torch.no_grad()
    def forward_6ch(
        self,
        lr_window: torch.Tensor,
        *,
        center_idx: Optional[int] = None,
        base_aux_gt: Optional[torch.Tensor] = None,
    ) -> torch.Tensor:
        """Return `(B, 6, H/2, W/2)` `[blockiness, dark_block, hud_protect, outline, motion_blur, vfx_entropy]`."""
        aux_4ch, extra = self.forward(
            lr_window, center_idx=center_idx, base_aux_gt=base_aux_gt, return_extra=True
        )
        ch_dim = -3
        return torch.cat(
            [aux_4ch, extra["motion_blur_map"], extra["vfx_entropy_map"]],
            dim=ch_dim,
        ).clamp(0.0, 1.0)


# Ergonomic aliases matching training scripts & tests
AuxGTGenerator = V4AuxGTGenerator
HudMaskGenerator = HUDProtector


@torch.no_grad()
def compute_v4_aux_gt(
    lr_window: torch.Tensor,
    *,
    center_idx: Optional[int] = None,
    base_aux_gt: Optional[torch.Tensor] = None,
    config: Optional[V4AuxGTConfig] = None,
    return_extra: bool = False,
) -> Union[torch.Tensor, Tuple[torch.Tensor, Dict[str, torch.Tensor]]]:
    """Functional convenience wrapper around :class:`V4AuxGTGenerator`."""
    gen = V4AuxGTGenerator(config=config, device=lr_window.device)
    return gen(
        lr_window,
        center_idx=center_idx,
        base_aux_gt=base_aux_gt,
        return_extra=return_extra,
    )


# ---------------------------------------------------------------------------
# 100% CPU Self-Test & Multi-Grid / Clean-Floor / HUD-Contract Verification
# ---------------------------------------------------------------------------


def _make_clean_hd_texture(h: int, w: int) -> torch.Tensor:
    """Synthetic crisp clean HD Overwatch-like scene (smooth sky + bricks + diagonal)."""
    yy = torch.linspace(0.0, 1.0, h).view(1, 1, h, 1).expand(1, 1, h, w)
    xx = torch.linspace(0.0, 1.0, w).view(1, 1, 1, w).expand(1, 1, h, w)
    # Smooth gradient + diagonal tiles + non-DCT architectural detail
    diag = 0.08 * torch.sin((xx * w + yy * h) * (2.0 * np.pi / 13.0))
    wave = 0.06 * torch.cos((xx * w * 0.7 - yy * h * 1.1) * (2.0 * np.pi / 19.0))
    r = (0.38 + 0.25 * xx + diag + wave).clamp(0.05, 0.95)
    g = (0.40 + 0.20 * yy + diag * 0.8 - wave * 0.5).clamp(0.05, 0.95)
    b = (0.45 + 0.22 * (1.0 - xx) + wave).clamp(0.05, 0.95)
    return torch.cat([r, g, b], dim=1)


def _make_block_grid_image(
    h: int,
    w: int,
    period: float,
    *,
    dark: bool = False,
    step: float = 0.09,
    seed: int = 7,
) -> torch.Tensor:
    """Create a realistic piecewise-constant DCT macroblock grid at arbitrary period P.

    Handles native `P = 8, 16` AND rescaled `P = 12, 24` (`720p -> 1080p`) AND
    fractional `P = 9.6` (`900p -> 1080p` 1.2x upscale from native `P = 8`).
    """
    gen = torch.Generator().manual_seed(seed)
    base_luma = 0.14 if dark else 0.50

    if abs(period - round(period)) > 1e-3:
        # True 900p->1080p rescale: generate native 8x8 blocks at 5/6 resolution, then bicubic 1.2x
        h_src = max(32, int(round(h * 5.0 / 6.0)))
        w_src = max(32, int(round(w * 5.0 / 6.0)))
        nb_h = (h_src + 7) // 8
        nb_w = (w_src + 7) // 8
        vals = base_luma + (torch.rand((1, 3, nb_h, nb_w), generator=gen) - 0.5) * 2.0 * step
        src_blk = F.interpolate(vals, size=(nb_h * 8, nb_w * 8), mode="nearest")[:, :, :h_src, :w_src]
        return F.interpolate(src_blk, size=(h, w), mode="bilinear", align_corners=False).clamp(0.02, 0.95)

    p_i = int(round(period))
    nb_h = (h + p_i - 1) // p_i
    nb_w = (w + p_i - 1) // p_i
    vals = base_luma + (torch.rand((1, 3, nb_h, nb_w), generator=gen) - 0.5) * 2.0 * step
    if dark:
        # Dark-red / dark-blue 4:2:0 chroma macroblock realism (skimask / Volskaya)
        vals[:, 0:1] = (vals[:, 0:1] * 1.15).clamp(0.04, 0.28)
        vals[:, 1:2] = (vals[:, 1:2] * 0.65).clamp(0.02, 0.18)
        vals[:, 2:3] = (vals[:, 2:3] * 0.80).clamp(0.03, 0.22)
    return F.interpolate(vals, size=(nb_h * p_i, nb_w * p_i), mode="nearest")[:, :, :h, :w].clamp(0.02, 0.95)


def run_cpu_self_test() -> Dict[str, Any]:
    """Comprehensive 100% CPU self-test (zero CUDA touch)."""
    from PIL import Image

    t0 = time.perf_counter()
    device = torch.device("cpu")
    gen = V4AuxGTGenerator(V4AuxGTConfig(use_cuda_graph=False), device=device)

    # 1. Verify strict facecam_protect_floor == 0.0 invariant (#189/#191)
    assert gen.hud_masker.config.facecam_protect_floor == 0.0
    try:
        V4AuxGTGenerator(V4AuxGTConfig(facecam_protect_floor=0.35))
        raise AssertionError("Expected ValueError when facecam_protect_floor != 0.0")
    except ValueError:
        pass

    # 2. Multi-shape & dtype contract tests: (B, 4, H/2, W/2), finite, in [0, 1], 0 NaNs
    for shape in [(2, 7, 3, 192, 192), (2, 5, 3, 128, 128), (2, 15, 64, 64), (1, 3, 32, 32)]:
        x = torch.rand(shape, dtype=torch.float32)
        out = gen(x)
        h, w = shape[-2], shape[-1]
        exp = (shape[0], 4, (h + 1) // 2, (w + 1) // 2)
        assert tuple(out.shape) == exp, f"shape mismatch: {tuple(out.shape)} != {exp}"
        assert out.dtype == torch.float32
        assert bool(torch.isfinite(out).all()), f"Non-finite values on shape {shape}"
        assert float(out.min()) >= 0.0 and float(out.max()) <= 1.0

    # Verify BF16/FP16 & adversarial OOD inputs (zeros, ones, flat neon-purple) -> 0 NaNs
    for name, adv in [
        ("zeros", torch.zeros(1, 3, 192, 192)),
        ("ones", torch.ones(1, 3, 192, 192)),
        ("neon_purple", torch.tensor([0.68, 0.22, 0.92]).view(1, 3, 1, 1).expand(1, 3, 192, 192).clone()),
        ("bf16_rand", torch.rand(1, 5, 3, 128, 128).to(torch.bfloat16)),
        ("fp16_rand", torch.rand(1, 5, 3, 128, 128).to(torch.float16)),
    ]:
        out_a = gen(adv)
        assert bool(torch.isfinite(out_a).all()), f"Non-finite on adversarial input {name}"
        assert float(out_a.min()) >= 0.0 and float(out_a.max()) <= 1.0

    # 3. Clean floor verification (synthetic crisp texture + real clean 1080p GT if present)
    clean_192 = _make_clean_hd_texture(192, 192)
    aux_clean_192 = gen(clean_192)
    clean_synth_blk = float(aux_clean_192[:, 0].mean())
    clean_synth_dblk = float(aux_clean_192[:, 1].mean())
    assert clean_synth_blk <= 0.003, f"Clean synthetic 192x192 blk={clean_synth_blk:.5f} > 0.003"
    assert clean_synth_dblk <= 0.003, f"Clean synthetic 192x192 dark_blk={clean_synth_dblk:.5f} > 0.003"

    real_clean_gt_blk: Optional[float] = None
    real_clean_gt_192_blk: Optional[float] = None
    gt_candidates = [
        WORKSPACE_ROOT / "benchmarks" / "dataset" / "synthetic_fr" / "fr_vfx_motion_blur_crf32" / "gt_frames" / "frame_0000.png",
        WORKSPACE_ROOT / "benchmarks" / "dataset" / "hd_synthetic_fr" / "hd_fr_twitch_6mbps_1080p_red_outline" / "gt_frames" / "frame_0000.png",
    ]
    for gp in gt_candidates:
        if gp.is_file():
            arr = np.asarray(Image.open(gp).convert("RGB"), dtype=np.float32) / 255.0
            gt_t = torch.from_numpy(arr).permute(2, 0, 1).unsqueeze(0)
            aux_gt_1080 = gen(gt_t)
            real_clean_gt_blk = float(aux_gt_1080[:, 0].mean())
            assert real_clean_gt_blk <= 0.005, f"Real clean 1080p GT blk={real_clean_gt_blk:.5f}"
            # Also check center 192x192 patch crop from clean 1080p GT!
            ch_y, ch_x = gt_t.shape[-2] // 2 - 96, gt_t.shape[-1] // 2 - 96
            crop_gt = gt_t[:, :, ch_y : ch_y + 192, ch_x : ch_x + 192]
            real_clean_gt_192_blk = float(gen(crop_gt)[:, 0].mean())
            assert real_clean_gt_192_blk <= 0.005, f"Real clean 192 crop blk={real_clean_gt_192_blk:.5f}"
            break

    # 3b. Pure 5-bit dark shadow banding check (ch 1 fires without needing DCT seams!)
    grad_dark = torch.linspace(0.05, 0.22, 192).view(1, 1, 1, 192).expand(1, 3, 192, 192).clone()
    banded_5bit = torch.round(grad_dark * 31.0) / 31.0
    aux_band = gen(banded_5bit)
    dark_band_5bit_ch1 = float(aux_band[:, 1].mean())
    assert dark_band_5bit_ch1 >= 0.35, f"5-bit dark banding weak on ch 1: {dark_band_5bit_ch1:.4f}"

    # 3c. Optional real Overwatch facecam (drose) + dark-red wall (skimask f04) verification
    real_drose_fc_hud: Optional[float] = None
    real_skimask_dark_wall: Optional[Dict[str, float]] = None
    drose_dir = WORKSPACE_ROOT / "benchmarks" / "dataset" / "real" / "heavy_vfx_drose" / "source_frames"
    if (drose_dir / "frame_0000.png").is_file() and (drose_dir / "frame_0002.png").is_file():
        d_frames = []
        for fi in range(3):
            arr = np.asarray(Image.open(drose_dir / f"frame_{fi:04d}.png").convert("RGB"), dtype=np.float32) / 255.0
            d_frames.append(torch.from_numpy(arr).permute(2, 0, 1))
        d_win = torch.stack(d_frames, dim=0).unsqueeze(0)  # (1, 3, 3, H, W)
        aux_drose = gen(d_win, center_idx=1)
        hm_dbg = gen.hud_masker(d_win, center_idx=1, output_size=aux_drose.shape[-2:], return_debug=True)
        fc_m = hm_dbg["facecam_mask"] > 0.5
        if fc_m.any():
            real_drose_fc_hud = float(aux_drose[:, 2:3][fc_m].mean())
            fc_hud_safe = float((1.0 - (aux_drose[:, 2:3] / 0.35).clamp(0.0, 1.0))[fc_m].mean())
            assert real_drose_fc_hud < 0.08 and fc_hud_safe >= 0.85, (
                f"Facecam leaked into aux_gt ch2 despite floor=0.0: ch2={real_drose_fc_hud:.4f}, hud_safe={fc_hud_safe:.4f}"
            )

    skimask_f04 = WORKSPACE_ROOT / "benchmarks" / "dataset" / "real" / "heavy_vfx_skimask" / "source_frames" / "frame_0004.png"
    if skimask_f04.is_file():
        arr = np.asarray(Image.open(skimask_f04).convert("RGB"), dtype=np.float32) / 255.0
        sk_t = torch.from_numpy(arr).permute(2, 0, 1).unsqueeze(0)
        aux_sk = gen(sk_t)
        hh, ww = aux_sk.shape[-2], aux_sk.shape[-1]
        # Dark-red doorway wall on right side of skimask f04
        wall_blk = float(aux_sk[0, 0, int(hh * 0.35) : int(hh * 0.65), int(ww * 0.72) : int(ww * 0.92)].mean())
        wall_dblk = float(aux_sk[0, 1, int(hh * 0.35) : int(hh * 0.65), int(ww * 0.72) : int(ww * 0.92)].mean())
        real_skimask_dark_wall = {"blk": round(wall_blk, 4), "dark_blk": round(wall_dblk, 4)}
        assert wall_blk >= 0.30 and wall_dblk >= 0.40, f"skimask dark-red wall weak: {real_skimask_dark_wall}"

    # 4. Exact P = 8, 16, 12, 24, 9.6 multi-scale blockiness verification on 192x192 patches!
    grid_scores_192: Dict[str, float] = {}
    for p_label, p_val in [("P8", 8.0), ("P16", 16.0), ("P12", 12.0), ("P24", 24.0), ("P9.6", 9.6)]:
        img = _make_block_grid_image(192, 192, p_val, dark=False, step=0.10)
        aux = gen(img)
        blk_m = float(aux[:, 0].mean())
        dblk_m = float(aux[:, 1].mean())
        grid_scores_192[p_label] = round(blk_m, 4)
        assert blk_m >= 0.45, f"Grid {p_label} failed on 192x192 patch: blk={blk_m:.4f}"
        # Bright blocks MUST NOT leak into ch 1 (dark_block)!
        assert dblk_m <= 0.05, f"Bright {p_label} leaked into dark_block: {dblk_m:.4f}"

    # 5. Dark-wall 16x16 macroblock detection (ch 0 & ch 1 both strong!)
    dark_16 = _make_block_grid_image(192, 192, 16.0, dark=True, step=0.07)
    aux_dark_16 = gen(dark_16)
    dark16_blk = float(aux_dark_16[:, 0].mean())
    dark16_dblk = float(aux_dark_16[:, 1].mean())
    assert dark16_blk >= 0.50 and dark16_dblk >= 0.50, (
        f"Dark 16x16 weak: blk={dark16_blk:.4f}, dark_blk={dark16_dblk:.4f}"
    )

    # 6. Full-frame 720p parity with OverwatchDegradationEstimator (exact P=9.6 + P=24 + HUDProtector)
    img_720_p96 = _make_block_grid_image(720, 1280, 9.6, dark=False, step=0.10)
    aux_720 = gen(img_720_p96)
    deg_ref_720 = gen.deg_estimator(img_720_p96)
    # Exact half-res parity check (compare directly against deg_estimator._compute_blockiness)
    ref_720_mean = float(deg_ref_720["blockiness_map"].mean())
    v4_720_mean = float(aux_720[:, 0].mean())
    parity_720_diff = abs(ref_720_mean - v4_720_mean)
    assert v4_720_mean >= 0.45, f"720p P9.6 weak: {v4_720_mean:.4f}"
    assert parity_720_diff < 0.005, f"720p parity drift: {parity_720_diff:.5f}"

    # 7. Patch 5-palette colorblind outline check + base_aux_gt ch2:4 replace_ch01 check
    outline_patch = torch.full((1, 3, 192, 192), 0.18, dtype=torch.float32)
    outline_patch[:, 0, 40:120, 30:33] = 0.95  # red 3px vertical outline
    outline_patch[:, 1, 40:120, 30:33] = 0.08
    outline_patch[:, 2, 40:120, 30:33] = 0.08
    outline_patch[:, 0, 40:120, 90:93] = 0.95  # yellow 3px colorblind outline
    outline_patch[:, 1, 40:120, 90:93] = 0.92
    outline_patch[:, 2, 40:120, 90:93] = 0.08
    outline_patch[:, 0, 40:120, 150:153] = 0.92  # magenta 3px colorblind outline
    outline_patch[:, 1, 40:120, 150:153] = 0.10
    outline_patch[:, 2, 40:120, 150:153] = 0.88
    aux_outl = gen(outline_patch)
    outl_red_pk = float(aux_outl[0, 3, 25:55, 12:20].max())
    outl_yel_pk = float(aux_outl[0, 3, 25:55, 42:50].max())
    outl_mag_pk = float(aux_outl[0, 3, 25:55, 72:80].max())
    assert min(outl_red_pk, outl_yel_pk, outl_mag_pk) >= 0.70, (
        f"Colorblind outline peaks too low: red={outl_red_pk:.3f}, yel={outl_yel_pk:.3f}, mag={outl_mag_pk:.3f}"
    )

    # Verify base_aux_gt keep policy preserves ch 2:4 bit-exact while replacing ch 0:2
    base_fake = torch.zeros((1, 4, 96, 96), dtype=torch.float32)
    base_fake[:, 0:2] = 0.99  # corrupted proxy that MUST be overwritten
    base_fake[:, 2] = 0.42
    base_fake[:, 3] = 0.77
    aux_merged = gen(clean_192, base_aux_gt=base_fake)
    assert float(aux_merged[:, 0].mean()) <= 0.003
    assert float((aux_merged[:, 2] - 0.42).abs().max()) == 0.0
    assert float((aux_merged[:, 3] - 0.77).abs().max()) == 0.0

    # 8. Optional 6-ch & return_extra check
    aux_6 = gen.forward_6ch(torch.rand(2, 5, 3, 128, 128))
    assert tuple(aux_6.shape) == (2, 6, 64, 64)
    assert bool(torch.isfinite(aux_6).all())

    # 8b. CPU speedup benchmark vs calling full 6-map OverwatchDegradationEstimator on (4, 7, 3, 192, 192)
    bench_x = torch.rand(4, 7, 3, 192, 192, dtype=torch.float32)
    bench_base = torch.rand(4, 4, 96, 96, dtype=torch.float32)
    _ = gen(bench_x, base_aux_gt=bench_base)
    _ = gen.deg_estimator(bench_x[:, 3], bench_x[:, 2], bench_x[:, 4])
    t_b0 = time.perf_counter()
    for _ in range(3):
        _ = gen(bench_x, base_aux_gt=bench_base)
    fast_ms = (time.perf_counter() - t_b0) * 1000.0 / 3.0
    t_b1 = time.perf_counter()
    for _ in range(3):
        _ = gen.deg_estimator(bench_x[:, 3], bench_x[:, 2], bench_x[:, 4])
    full_ms = (time.perf_counter() - t_b1) * 1000.0 / 3.0
    speedup_vs_full = full_ms / max(fast_ms, 1e-6)

    # 9. Verify zero CUDA initialization during CPU self-test!
    assert not torch.cuda.is_initialized(), "CPU self-test must NEVER initialize CUDA!"

    elapsed_s = time.perf_counter() - t0
    return {
        "status": "PASS",
        "cuda_initialized": torch.cuda.is_initialized(),
        "facecam_protect_floor": gen.hud_masker.config.facecam_protect_floor,
        "clean_192_blk_mean": round(clean_synth_blk, 6),
        "clean_192_dark_blk_mean": round(clean_synth_dblk, 6),
        "real_clean_1080p_gt_blk_mean": None if real_clean_gt_blk is None else round(real_clean_gt_blk, 6),
        "real_clean_192_crop_blk_mean": None if real_clean_gt_192_blk is None else round(real_clean_gt_192_blk, 6),
        "dark_band_5bit_ch1_mean": round(dark_band_5bit_ch1, 4),
        "real_drose_facecam_ch2_mean": None if real_drose_fc_hud is None else round(real_drose_fc_hud, 4),
        "real_skimask_dark_wall": real_skimask_dark_wall,
        "patch_192_grid_scores": grid_scores_192,
        "dark_16x16_192_scores": {"blk": round(dark16_blk, 4), "dark_blk": round(dark16_dblk, 4)},
        "full_720p_P9.6_mean": round(v4_720_mean, 4),
        "full_720p_parity_diff": round(parity_720_diff, 6),
        "colorblind_outline_peaks": {
            "red": round(outl_red_pk, 4),
            "yellow": round(outl_yel_pk, 4),
            "magenta": round(outl_mag_pk, 4),
        },
        "cpu_b4_192_fast_ms": round(fast_ms, 1),
        "cpu_b4_192_full6_ms": round(full_ms, 1),
        "speedup_vs_full_deg_est": round(speedup_vs_full, 2),
        "elapsed_sec": round(elapsed_s, 3),
    }


def main() -> None:
    p = argparse.ArgumentParser(description="OWVSR-v4 batched GPU aux_gt perception supervisor.")
    p.add_argument("--self-test", action="store_true", help="Run 100% CPU self-test (zero CUDA).")
    args = p.parse_args()
    if args.self_test:
        res = run_cpu_self_test()
        print("V4_AUX_GT_GPU_CPU_SELFTEST_PASS:", json.dumps(res, indent=2))
    else:
        p.print_help()


if __name__ == "__main__":
    main()

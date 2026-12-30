"""FPSSynthNetv5. Five frames in temporal order, 2x RGB center frame out."""
from __future__ import annotations

import argparse
import copy
from dataclasses import asdict, dataclass
from pathlib import Path
import sys
from typing import Any, Dict, Optional, Tuple, Union

import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.utils.checkpoint import checkpoint as grad_ckpt

THIS_DIR = Path(__file__).resolve().parent
if str(THIS_DIR) not in sys.path:
    sys.path.insert(0, str(THIS_DIR))

from layers import (
    FastSiLU,
    LayerNorm1dLast,
    LayerNorm2d,
    MDTAGDFNBlock,
    PLKNAFBlock,
    RVRTLiteWindowAttnBlock,
    SimpleGate,
    ZeroPhaseBicubic2x,
    _safe_pad_2d,
    haar_dwt_2d,
    rgb_to_ycbcr_bt709,
    ycbcr_to_rgb_gamut_safe_bt709,
)


# ---------------------------------------------------------------------------
# V5 Multi-Scale Motion-Aligned Temporal Primitives
# ---------------------------------------------------------------------------


def _spatial_shift_8dir(x: torch.Tensor, radius: int) -> torch.Tensor:
    """Zero-FLOP 8-directional grouped spatial shift on `x` (ONNX-17 & TRT-10.16 native).

    Splits `C` into 9 chunks: chunk 0 stays centered, chunks 1..8 shift by `±radius`
    along cardinal and diagonal directions using pure replicate-pad + slice (zero static
    H/W shape baking in dynamic ONNX!).
    """
    c = int(x.shape[1])
    g = c // 9
    if g <= 0 or radius <= 0:
        return x
    rem = c - g * 9
    r = int(radius)
    xp = F.pad(x, (r, r, r, r), mode="replicate")
    # Slicing with `2*r` from padded ends preserves exact symbolic (H, W) in ONNX!
    h_end = xp.shape[2]
    w_end = xp.shape[3]
    # Use split on channel dim before slicing so ONNX graph stays clean & fusible
    sizes = [g + rem] + [g] * 8
    chunks = torch.split(xp, sizes, dim=1)
    # offsets (dy, dx) in {0, -r, +r}: slice start = r + d, end = dim - r + d
    offsets = (
        (0, 0),
        (-r, 0),
        (r, 0),
        (0, -r),
        (0, r),
        (-r, -r),
        (-r, r),
        (r, -r),
        (r, r),
    )
    out = []
    for ch, (dy, dx) in zip(chunks, offsets):
        y0 = r + dy
        x0 = r + dx
        y1 = h_end - r + dy
        x1 = w_end - r + dx
        out.append(ch[:, :, y0:y1, x0:x1])
    return torch.cat(out, dim=1)


class MultiDilationAlignUnit(nn.Module):
    """Correlation-gated multi-dilation spatial alignment between neighbor `fn` and center `fc`.

    Combines zero-FLOP multi-radius directional shift with parallel depthwise convolutions
    at dilations `{1, 2, 4}` to align moving textures without brittle optical-flow warping.
    """

    def __init__(self, channels: int, shift_radius: int = 2) -> None:
        super().__init__()
        self.channels = channels
        self.shift_radius = shift_radius
        c_half = channels // 2
        self.c_shift = c_half
        self.c_keep = channels - c_half

        # Parallel multi-dilation depthwise alignment branches on neighbor features
        c_d1 = channels // 2
        c_d2 = channels // 4
        c_d4 = channels - c_d1 - c_d2
        self.c_splits = (c_d1, c_d2, c_d4)
        self.dw_d1 = nn.Conv2d(c_d1, c_d1, kernel_size=3, padding=1, dilation=1, groups=c_d1, bias=True)
        self.dw_d2 = nn.Conv2d(c_d2, c_d2, kernel_size=3, padding=2, dilation=2, groups=c_d2, bias=True)
        self.dw_d4 = nn.Conv2d(c_d4, c_d4, kernel_size=3, padding=4, dilation=4, groups=c_d4, bias=True)
        self.align_pw = nn.Conv2d(channels, channels, kernel_size=1, bias=True)

        # Correlation + occlusion gate: [fc, fn_aligned, |fc - fn_aligned|, fc * fn_aligned]
        self.gate = nn.Sequential(
            nn.Conv2d(channels * 4, channels, kernel_size=1, bias=True),
            FastSiLU(),
            nn.Conv2d(channels, channels, kernel_size=3, padding=1, groups=channels, bias=True),
            nn.Sigmoid(),
        )

    def forward(self, fc: torch.Tensor, fn: torch.Tensor) -> torch.Tensor:
        fn_s, fn_k = torch.split(fn, [self.c_shift, self.c_keep], dim=1)
        fn_shifted = torch.cat([_spatial_shift_8dir(fn_s, self.shift_radius), fn_k], dim=1)
        a1, a2, a4 = torch.split(fn_shifted, self.c_splits, dim=1)
        fn_aligned = self.align_pw(torch.cat([self.dw_d1(a1), self.dw_d2(a2), self.dw_d4(a4)], dim=1))
        # Clamp product input in FP16 to prevent quadratic overflow
        fc_p = fc.clamp(-128.0, 128.0) if fc.dtype == torch.float16 else fc
        fn_p = fn_aligned.clamp(-128.0, 128.0) if fn_aligned.dtype == torch.float16 else fn_aligned
        corr = fc_p * fn_p
        if corr.dtype == torch.float16:
            corr = corr.clamp(-240.0, 240.0)
        g = self.gate(torch.cat([fc, fn_aligned, (fc - fn_aligned).abs(), corr], dim=1))
        return g * fn_aligned + (1.0 - g) * fc


class MultiScaleAlignedTemporalStem(nn.Module):
    """V5 5-frame Haar-DWT encoder with BOTH H/2 fine alignment and H/4 coarse alignment.

    Returns:
      - `fused_h2` : (B, c1, H/2, W/2) fine motion-aligned temporal feature for Level 1
      - `fc_h2`    : (B, c_frame, H/2, W/2) center-frame skip for HR head
      - `fused_h4` : (B, c2, H/4, W/4) coarse ±16..±32 LR-px aligned temporal context for Level 2
    """

    def __init__(self, c_frame: int, c_t2: int, c1: int, c2: int) -> None:
        super().__init__()
        self.c_frame = c_frame
        self.c_t2 = c_t2

        # Shared H/2 Haar-DWT frame encoder
        self.enc_h2 = nn.Sequential(
            nn.Conv2d(12, c_frame, kernel_size=3, padding=1, bias=True),
            FastSiLU(),
            nn.Conv2d(c_frame, c_frame, kernel_size=3, padding=1, bias=True),
            FastSiLU(),
            nn.Conv2d(c_frame, c_frame, kernel_size=3, padding=1, bias=True),
        )
        # Fine H/2 motion alignment (shift radius=2 -> ±4 LR px + d=4 DW -> ±16 LR px)
        self.align_h2 = MultiDilationAlignUnit(c_frame, shift_radius=2)
        self.fuse_h2 = nn.Conv2d(c_frame * 5, c1, kernel_size=3, padding=1, bias=True)

        # Nyquist-safe H/2 -> H/4 per-frame temporal encoder for fast-motion coarse alignment
        self.down_t2 = nn.Sequential(
            nn.Conv2d(c_frame, c_t2 // 4, kernel_size=3, padding=1, bias=False),
            nn.PixelUnshuffle(2),
            FastSiLU(),
            nn.Conv2d(c_t2, c_t2, kernel_size=3, padding=1, bias=True),
        )
        # Coarse H/4 motion alignment (shift radius=4 at H/4 -> ±16 LR px + d=4 DW -> ±32 LR px!)
        self.align_h4 = MultiDilationAlignUnit(c_t2, shift_radius=4)
        self.fuse_h4 = nn.Conv2d(c_t2 * 5, c2, kernel_size=3, padding=1, bias=False)
        self.h4_scale = nn.Parameter(torch.zeros(1, c2, 1, 1))

    def forward(self, x5: torch.Tensor) -> Tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        # Pure dynamic-HW safe 5-frame unpack (zero static H/W baking in ONNX!)
        frames = torch.chunk(x5, 5, dim=1)
        x_dwt = haar_dwt_2d(torch.cat(frames, dim=0))
        feats_h2 = self.enc_h2(x_dwt)
        f2_list = torch.chunk(feats_h2, 5, dim=0)
        fc2 = f2_list[2]

        aligned_h2 = [fc2 if idx == 2 else self.align_h2(fc2, f2_list[idx]) for idx in range(5)]
        fused_h2 = self.fuse_h2(torch.cat(aligned_h2, dim=1))

        # Coarse H/4 temporal alignment across all 5 frames
        feats_h4 = self.down_t2(feats_h2)
        f4_list = torch.chunk(feats_h4, 5, dim=0)
        fc4 = f4_list[2]
        aligned_h4 = [fc4 if idx == 2 else self.align_h4(fc4, f4_list[idx]) for idx in range(5)]
        fused_h4 = self.fuse_h4(torch.cat(aligned_h4, dim=1)) * self.h4_scale
        return fused_h2, fc2, fused_h4


# ---------------------------------------------------------------------------
# Main OWVSRStudentV5 Configuration & Network
# ---------------------------------------------------------------------------


@dataclass
class OWVSRv5Config:
    """Configuration for OWVSRStudentV5 multi-game 5-frame archival VSR student."""

    preset: str = "archival_50m"
    c_frame: int = 80
    c_t2: int = 128
    c1: int = 192
    c2: int = 384
    c3: int = 512
    enc1_n: int = 5       # PLKNAFBlock (k_large=11 -> 22x22 LR macroblock field)
    enc2_plk: int = 4     # H/4 PLKNAFBlock
    enc2_mdta: int = 2    # H/4 Restormer MDTA/GDFN (6 heads x 64)
    mid_plk: int = 4      # H/8 PLKNAFBlock
    mid_mdta: int = 3     # H/8 Restormer MDTA/GDFN (8 heads x 64)
    mid_attn: int = 6     # H/8 alternating regular/shifted 8x8 RVRT-Lite (8 heads x 64)
    dec2_plk: int = 4
    dec2_mdta: int = 2
    dec1_n: int = 5       # SFT-conditioned PLKNAFBlock on 4-ch aux_maps
    c_hr: int = 48
    c_hr_refine: int = 24
    h4_heads: int = 6
    h8_heads: int = 8
    max_rgb_residual: float = 0.25
    envelope_base_margin: float = 0.0010
    envelope_edge_slack: float = 0.006
    envelope_dark_flat_slack: float = 0.022
    envelope_block_slack: float = 0.028
    hud_strict_thresh: float = 0.35
    max_luma_drift: float = 0.35 / 255.0
    chroma_base_cap: float = 0.035
    chroma_outline_boost: float = 0.045
    chroma_flat_slack: float = 0.025
    chroma_edge_slack: float = 0.180

    @classmethod
    def from_preset(cls, name: str) -> "OWVSRv5Config":
        key = name.strip().lower()
        if key in ("archival_50m", "archival", "50m", "v5_50m", "ultra_50m"):
            return cls(
                preset="archival_50m",
                c_frame=80,
                c_t2=128,
                c1=192,
                c2=384,
                c3=512,
                enc1_n=5,
                enc2_plk=4,
                enc2_mdta=2,
                mid_plk=4,
                mid_mdta=3,
                mid_attn=6,
                dec2_plk=4,
                dec2_mdta=2,
                dec1_n=5,
                c_hr=48,
                c_hr_refine=24,
                h4_heads=6,
                h8_heads=8,
            )
        if key in ("fast_30m", "30m", "v5_30m", "base_30m"):
            return cls(
                preset="fast_30m",
                c_frame=64,
                c_t2=96,
                c1=160,
                c2=288,
                c3=448,
                enc1_n=4,
                enc2_plk=3,
                enc2_mdta=2,
                mid_plk=3,
                mid_mdta=2,
                mid_attn=4,
                dec2_plk=3,
                dec2_mdta=2,
                dec1_n=4,
                c_hr=32,
                c_hr_refine=16,
                h4_heads=6,
                h8_heads=8,
            )
        if key in ("proto_8m", "proto", "8m", "smoke"):
            return cls(
                preset="proto_8m",
                c_frame=40,
                c_t2=64,
                c1=96,
                c2=160,
                c3=256,
                enc1_n=2,
                enc2_plk=2,
                enc2_mdta=1,
                mid_plk=2,
                mid_mdta=1,
                mid_attn=2,
                dec2_plk=2,
                dec2_mdta=1,
                dec1_n=2,
                c_hr=24,
                c_hr_refine=16,
                h4_heads=4,
                h8_heads=4,
            )
        raise ValueError(
            f"Unknown OWVSRv5 preset: {name!r} (expected 'proto_8m', 'fast_30m', or 'archival_50m')"
        )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class OWVSRStudentV5(nn.Module):
    """Standalone single-pass 5-frame Multi-Game Archival 2x VSR & Denoiser Student (~50M)."""

    def __init__(self, cfg: Optional[OWVSRv5Config] = None) -> None:
        super().__init__()
        self.cfg = cfg if cfg is not None else OWVSRv5Config.from_preset("archival_50m")
        self.grad_checkpointing = False
        c = self.cfg

        self.base_up2x = ZeroPhaseBicubic2x(channels=3, a=-0.75)
        self.stem = MultiScaleAlignedTemporalStem(c.c_frame, c.c_t2, c.c1, c.c2)

        # Level 1 (H/2 x W/2): PLK-NAF with 11x11 partial large kernel (= 22x22 LR macroblock field)
        self.enc1 = nn.ModuleList([PLKNAFBlock(c.c1, k_large=11) for _ in range(c.enc1_n)])
        self.down1 = nn.Sequential(
            nn.Conv2d(c.c1, c.c2 // 4, kernel_size=3, padding=1, bias=False),
            nn.PixelUnshuffle(2),
        )

        # Level 2 (H/4 x W/4): PLK-NAF + dual Restormer MDTA/GDFN
        self.enc2 = nn.ModuleList(
            [PLKNAFBlock(c.c2, k_large=7) for _ in range(c.enc2_plk)]
            + [MDTAGDFNBlock(c.c2, num_heads=c.h4_heads, ffn_expand=2) for _ in range(c.enc2_mdta)]
        )
        self.down2 = nn.Sequential(
            nn.Conv2d(c.c2, c.c3 // 4, kernel_size=3, padding=1, bias=False),
            nn.PixelUnshuffle(2),
        )

        # Bottleneck Level 3 (H/8 x W/8): PLK-NAF + MDTA/GDFN + RVRT-Lite 8x8 shifted window attention
        self.mid_plk = nn.ModuleList([PLKNAFBlock(c.c3, k_large=7) for _ in range(c.mid_plk)])
        self.mid_mdta = nn.ModuleList(
            [MDTAGDFNBlock(c.c3, num_heads=c.h8_heads, ffn_expand=2) for _ in range(c.mid_mdta)]
        )
        self.mid_attn = nn.ModuleList(
            [
                RVRTLiteWindowAttnBlock(c.c3, num_heads=c.h8_heads, window_size=8, shift=(i % 2 == 1))
                for i in range(c.mid_attn)
            ]
        )

        # Decoder Level 2 (H/4 x W/4)
        self.up2 = nn.Sequential(nn.Conv2d(c.c3, c.c2 * 4, kernel_size=1, bias=False), nn.PixelShuffle(2))
        self.fuse2 = nn.Conv2d(c.c2 * 2, c.c2, kernel_size=1, bias=True)
        self.dec2 = nn.ModuleList(
            [PLKNAFBlock(c.c2, k_large=7) for _ in range(c.dec2_plk)]
            + [MDTAGDFNBlock(c.c2, num_heads=c.h4_heads, ffn_expand=2) for _ in range(c.dec2_mdta)]
        )

        # Decoder Level 1 (H/2 x W/2) + Implicit 4-ch Perception Head + Self-SFT
        self.up1 = nn.Sequential(nn.Conv2d(c.c2, c.c1 * 4, kernel_size=1, bias=False), nn.PixelShuffle(2))
        self.fuse1 = nn.Conv2d(c.c1 * 2, c.c1, kernel_size=1, bias=True)
        self.aux_head = nn.Sequential(
            nn.Conv2d(c.c1, 48, kernel_size=3, padding=1, bias=True),
            FastSiLU(),
            nn.Conv2d(48, 4, kernel_size=1, bias=True),
            nn.Sigmoid(),
        )
        # Anti-dead-zone bias init: step-0 sigmoid(-3.0)=0.047 << 0.35 (never locks out HUD rail!)
        with torch.no_grad():
            self.aux_head[2].bias.copy_(torch.tensor([-2.0, -2.0, -3.0, -2.5]))

        self.dec1 = nn.ModuleList(
            [PLKNAFBlock(c.c1, k_large=11, cond_channels=4) for _ in range(c.dec1_n)]
        )

        # Two-step zero-phase PixelShuffle HR head + post-PixelShuffle refinement conv
        self.up_to_lr = nn.Sequential(
            nn.Conv2d(c.c1 + c.c_frame, c.c_hr * 4, kernel_size=3, padding=1, bias=True),
            nn.PixelShuffle(2),
            FastSiLU(),
        )
        self.hr_head = nn.Sequential(
            nn.Conv2d(c.c_hr, c.c_hr, kernel_size=3, padding=1, bias=True),
            FastSiLU(),
            nn.Conv2d(c.c_hr, c.c_hr_refine * 4, kernel_size=3, padding=1, bias=True),
            nn.PixelShuffle(2),
            FastSiLU(),
            nn.Conv2d(c.c_hr_refine, 4, kernel_size=3, padding=1, bias=True),
        )
        nn.init.zeros_(self.hr_head[-1].weight)
        nn.init.zeros_(self.hr_head[-1].bias)

    def set_grad_checkpointing(self, enabled: bool = True) -> None:
        """Toggle activation checkpointing on heavy stages (Credit Saver #1 for 50M on A100-40GB)."""
        self.grad_checkpointing = bool(enabled)

    def _run_block(self, blk: nn.Module, x: torch.Tensor, cond: Optional[torch.Tensor] = None) -> torch.Tensor:
        if self.grad_checkpointing and self.training and (not torch.onnx.is_in_onnx_export()):
            if cond is not None:
                return grad_ckpt(blk, x, cond, use_reentrant=False)
            return grad_ckpt(blk, x, use_reentrant=False)
        return blk(x, cond) if cond is not None else blk(x)

    def _apply_natural_v3_rail(
        self,
        base_2x: torch.Tensor,
        x_center_lr: torch.Tensor,
        raw_out: torch.Tensor,
        aux_maps_half: torch.Tensor,
        *,
        crop_hw: Optional[Tuple[int, int]] = None,
    ) -> torch.Tensor:
        """FP32 BT.709 Monitor-Truth Natural-v3 Rail (identical hard guarantees to V4)."""
        out_dtype = base_2x.dtype
        base_f = base_2x.float()
        raw_f = raw_out.float()
        aux_f = aux_maps_half.float()
        src_nn = F.interpolate(x_center_lr.float(), scale_factor=2.0, mode="nearest")

        rgb_res = self.cfg.max_rgb_residual * torch.tanh(raw_f[:, :3])
        slack_gate = torch.sigmoid(raw_f[:, 3:4])

        aux_hr = F.interpolate(aux_f, scale_factor=4.0, mode="bilinear", align_corners=False)
        if crop_hw is not None:
            aux_hr = aux_hr[:, :, : crop_hw[0], : crop_hw[1]]
        m_block = aux_hr[:, 0:1].clamp(0.0, 1.0)
        m_dark_block = aux_hr[:, 1:2].clamp(0.0, 1.0)
        m_hud = aux_hr[:, 2:3].clamp(0.0, 1.0)
        m_outline = aux_hr[:, 3:4].clamp(0.0, 1.0)

        hud_dil = F.max_pool2d(m_hud, kernel_size=5, stride=1, padding=2)
        hud_safe = (1.0 - hud_dil / self.cfg.hud_strict_thresh).clamp(0.0, 1.0)

        cand_rgb = (base_f + rgb_res).clamp(0.0, 1.0)
        base_ycc = rgb_to_ycbcr_bt709(base_f)
        cand_ycc = rgb_to_ycbcr_bt709(cand_rgb)
        nn_ycc = rgb_to_ycbcr_bt709(src_nn)

        y_nn = nn_ycc[:, 0:1]
        cand_y = cand_ycc[:, 0:1]
        low5 = -F.max_pool2d(-y_nn, kernel_size=5, stride=1, padding=2)
        high5 = F.max_pool2d(y_nn, kernel_size=5, stride=1, padding=2)
        span5 = (high5 - low5).clamp_min(0.0)

        flat_gate = 1.0 - (span5 / 0.08).clamp(0.0, 1.0)
        dyn_slack = (
            self.cfg.envelope_edge_slack * m_block
            + self.cfg.envelope_dark_flat_slack * m_dark_block * flat_gate
        ) * slack_gate
        slack_y = (self.cfg.envelope_base_margin + dyn_slack) * hud_safe
        y_clamped = torch.minimum(torch.maximum(cand_y, low5 - slack_y), high5 + slack_y)

        md = self.cfg.max_luma_drift
        if md > 0.0:
            y_drift = (y_clamped - y_nn).mean(dim=(2, 3), keepdim=True)
            excess = y_drift - md * torch.tanh(y_drift / (md + 1e-6))
            denom = hud_safe.mean(dim=(2, 3), keepdim=True).clamp_min(0.25)
            y_clamped = torch.minimum(
                torch.maximum(y_clamped - (excess / denom) * hud_safe, low5 - slack_y),
                high5 + slack_y,
            )

        c_cap = self.cfg.chroma_base_cap + self.cfg.chroma_outline_boost * torch.maximum(
            m_outline, 0.75 * m_hud
        )
        c_delta = cand_ycc[:, 1:3] - base_ycc[:, 1:3]
        c_prop = base_ycc[:, 1:3] + c_cap * torch.tanh(c_delta / (c_cap + 1e-6))

        slack_c = self.cfg.chroma_flat_slack + self.cfg.chroma_edge_slack * (span5 / 0.15).clamp(0.0, 1.0)
        cb_lo = -F.max_pool2d(-nn_ycc[:, 1:2], kernel_size=5, stride=1, padding=2)
        cb_hi = F.max_pool2d(nn_ycc[:, 1:2], kernel_size=5, stride=1, padding=2)
        cr_lo = -F.max_pool2d(-nn_ycc[:, 2:3], kernel_size=5, stride=1, padding=2)
        cr_hi = F.max_pool2d(nn_ycc[:, 2:3], kernel_size=5, stride=1, padding=2)
        cb_clamped = torch.minimum(torch.maximum(c_prop[:, 0:1], cb_lo - slack_c), cb_hi + slack_c)
        cr_clamped = torch.minimum(torch.maximum(c_prop[:, 1:2], cr_lo - slack_c), cr_hi + slack_c)

        out_rgb = ycbcr_to_rgb_gamut_safe_bt709(y_clamped, cb_clamped, cr_clamped)
        return out_rgb.to(out_dtype)

    def forward(
        self,
        x5: torch.Tensor,
        return_aux: bool = False,
        aux_gt: Optional[torch.Tensor] = None,
        aux_teacher_mix: Union[float, torch.Tensor] = 0.0,
    ) -> Union[torch.Tensor, Tuple[torch.Tensor, torch.Tensor]]:
        in_onnx = torch.onnx.is_in_onnx_export()
        if not in_onnx:
            h_i, w_i = int(x5.shape[2]), int(x5.shape[3])
            pad_h = (64 - h_i % 64) % 64
            pad_w = (64 - w_i % 64) % 64
            x_in = _safe_pad_2d(x5, pad_w, pad_h) if (pad_h > 0 or pad_w > 0) else x5
        else:
            pad_h, pad_w = 0, 0
            h_i, w_i = 0, 0
            x_in = x5

        x_center = x5[:, 6:9]
        base_2x = self.base_up2x(x_center).clamp(0.0, 1.0)

        h1, fc, t_h4 = self.stem(x_in)
        for blk in self.enc1:
            h1 = self._run_block(blk, h1)

        # Inject coarse ±16..±32 LR-px motion-aligned temporal features directly into Level 2!
        h2 = self.down1(h1) + t_h4
        for blk in self.enc2:
            h2 = self._run_block(blk, h2)

        h3 = self.down2(h2)
        for blk in self.mid_plk:
            h3 = self._run_block(blk, h3)
        for blk in self.mid_mdta:
            h3 = self._run_block(blk, h3)
        for blk in self.mid_attn:
            h3 = self._run_block(blk, h3)

        d2 = self.fuse2(torch.cat([self.up2(h3), h2], dim=1))
        for blk in self.dec2:
            d2 = self._run_block(blk, d2)

        d1 = self.fuse1(torch.cat([self.up1(d2), h1], dim=1))
        aux_maps = self.aux_head(d1)

        aux_for_cond = aux_maps
        if (not in_onnx) and aux_gt is not None:
            if isinstance(aux_teacher_mix, torch.Tensor):
                gt_resized = F.interpolate(
                    aux_gt.to(device=aux_maps.device, dtype=aux_maps.dtype),
                    size=aux_maps.shape[-2:],
                    mode="bilinear",
                    align_corners=False,
                ).clamp(0.0, 1.0)
                mix_t = aux_teacher_mix.to(device=aux_maps.device, dtype=aux_maps.dtype)
                aux_for_cond = (1.0 - mix_t) * aux_maps + mix_t * gt_resized
            elif aux_teacher_mix > 0.0:
                gt_resized = F.interpolate(
                    aux_gt.to(device=aux_maps.device, dtype=aux_maps.dtype),
                    size=aux_maps.shape[-2:],
                    mode="bilinear",
                    align_corners=False,
                ).clamp(0.0, 1.0)
                aux_for_cond = (1.0 - aux_teacher_mix) * aux_maps + aux_teacher_mix * gt_resized

        for blk in self.dec1:
            d1 = self._run_block(blk, d1, aux_for_cond)

        raw = self.hr_head(self.up_to_lr(torch.cat([d1, fc], dim=1)))
        if not in_onnx and (pad_h > 0 or pad_w > 0):
            raw = raw[:, :, : h_i * 2, : w_i * 2]
            crop_hw: Optional[Tuple[int, int]] = (h_i * 2, w_i * 2)
            aux_ret = aux_maps[:, :, : (h_i + 1) // 2, : (w_i + 1) // 2]
        else:
            crop_hw = None
            aux_ret = aux_maps

        out = self._apply_natural_v3_rail(base_2x, x_center, raw, aux_for_cond, crop_hw=crop_hw)
        if return_aux:
            return out, aux_ret
        return out

    def count_parameters(self) -> int:
        return sum(p.numel() for p in self.parameters())


class _ONNXExportWrapperV5(nn.Module):
    def __init__(self, model: OWVSRStudentV5, fp16_internal: bool = False) -> None:
        super().__init__()
        self.fp16_internal = fp16_internal
        self.model = model.half() if fp16_internal else model.float()

    def forward(self, x5: torch.Tensor) -> torch.Tensor:
        if self.fp16_internal:
            return self.model(x5.half(), return_aux=False).float()
        return self.model(x5, return_aux=False)


def export_onnx_v5(
    model: OWVSRStudentV5,
    out_path: Union[str, Path],
    *,
    height: int = 64,
    width: int = 64,
    opset: int = 17,
    dynamic_hw: bool = True,
    fp16: bool = True,
) -> Path:
    """Export OWVSRStudentV5 to dynamic-HW ONNX opset 17 (FP16-internal w/ FP32 I/O)."""
    if height % 64 != 0 or width % 64 != 0:
        raise ValueError(f"ONNX dummy (height, width) must be mult-64, got ({height}, {width})")
    out_file = Path(out_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    export_model = copy.deepcopy(model).eval().cpu().to(memory_format=torch.contiguous_format)
    export_model.set_grad_checkpointing(False)
    wrapper = _ONNXExportWrapperV5(export_model, fp16_internal=fp16)
    dummy = torch.zeros((1, 15, height, width), dtype=torch.float32)
    dynamic_axes = (
        {"input": {2: "height", 3: "width"}, "output": {2: "out_height", 3: "out_width"}}
        if dynamic_hw
        else {}
    )
    try:
        import onnx  # noqa: F401

        torch.onnx.export(
            wrapper,
            dummy,
            str(out_file),
            opset_version=opset,
            input_names=["input"],
            output_names=["output"],
            dynamic_axes=dynamic_axes or None,
            do_constant_folding=True,
            dynamo=False,
        )
    except ModuleNotFoundError:
        import importlib
        from torch.onnx._internal.torchscript_exporter import _globals, utils as onnx_utils

        for v in range(9, opset + 1):
            try:
                importlib.import_module(f"torch.onnx._internal.torchscript_exporter.symbolic_opset{v}")
            except ModuleNotFoundError:
                pass
        _globals.GLOBALS.export_onnx_opset_version = opset
        _globals.GLOBALS.operator_export_type = torch.onnx.OperatorExportTypes.ONNX
        _globals.GLOBALS.in_onnx_export = True
        try:
            with onnx_utils.exporter_context(wrapper, torch.onnx.TrainingMode.EVAL, False):
                graph, params_dict, _ = onnx_utils._model_to_graph(
                    wrapper,
                    (dummy,),
                    verbose=False,
                    input_names=["input"],
                    output_names=["output"],
                    operator_export_type=torch.onnx.OperatorExportTypes.ONNX,
                    do_constant_folding=True,
                    dynamic_axes=dynamic_axes or None,
                )
                torch._C._jit_pass_dce_allow_deleting_nodes_with_side_effects(graph)
                params_dict = torch._C._jit_pass_onnx_deduplicate_initializers(graph, params_dict, False)
                torch._C._jit_pass_onnx_assign_scoped_names_for_node_and_value(graph)
                proto, _, _, _ = graph._export_onnx(
                    params_dict,
                    opset,
                    dynamic_axes,
                    False,
                    torch.onnx.OperatorExportTypes.ONNX,
                    True,
                    False,
                    {},
                    True,
                    "",
                    {},
                )
                out_file.write_bytes(proto)
        finally:
            _globals.GLOBALS.in_onnx_export = False
    return out_file


def _verify_v5_invariants(model: OWVSRStudentV5) -> Dict[str, Any]:
    """Verify all V5 pre-flight invariants (zero-phase, HUD rail, FP16 MDTA, purple VFX, alignment)."""
    model.eval()
    stats: Dict[str, Any] = {}

    # 1. Impulse centroid shift (< 0.01 px)
    lr = torch.zeros((1, 3, 32, 32), dtype=torch.float32)
    lr[:, :, 16, 16] = 1.0
    with torch.no_grad():
        out = model(lr.repeat(1, 5, 1, 1), return_aux=False)
    ref = F.interpolate(lr, size=(64, 64), mode="bicubic", align_corners=False).clamp(0.0, 1.0)

    def centroid(t: torch.Tensor) -> Tuple[float, float]:
        m = t[0].mean(dim=0).double().clamp_min(0.0)
        ys = torch.arange(m.shape[0], dtype=torch.float64)[:, None]
        xs = torch.arange(m.shape[1], dtype=torch.float64)[None, :]
        s = m.sum().clamp_min(1e-12)
        return float((m * xs).sum() / s), float((m * ys).sum() / s)

    dx, dy = centroid(out)[0] - centroid(ref)[0], centroid(out)[1] - centroid(ref)[1]
    assert max(abs(dx), abs(dy)) < 0.01, f"Sub-pixel shift too high: ({dx}, {dy})"
    stats["subpixel_shift_px"] = [round(dx, 6), round(dy, 6)]

    # 2. Separable LSCA corner preservation == 1.0000
    ones = torch.ones((1, model.cfg.c1, 32, 32), dtype=torch.float32)
    corner_val = float(model.enc1[0].lsca[:2](ones)[0, 0, 0, 0])
    assert abs(corner_val - 1.0) < 1e-5, f"LSCA corner bug: {corner_val}"
    stats["lsca_corner_response"] = round(corner_val, 6)

    # 3. Step-0 aux HUD probability << 0.35 + feathered HUD overshoot == 0.000/255 + 1px crosshair == 1.0
    with torch.no_grad():
        _, aux0 = model(torch.rand((1, 15, 64, 64)), return_aux=True)
        hud0 = float(aux0[:, 2].mean())
        assert hud0 < 0.15, f"Step-0 aux HUD lockout: {hud0}"
        stats["step0_aux_hud_mean"] = round(hud0, 4)

        x_lr = torch.rand((1, 3, 32, 32), dtype=torch.float32)
        base_2x = model.base_up2x(x_lr).clamp(0.0, 1.0)
        src_nn = F.interpolate(x_lr, scale_factor=2.0, mode="nearest")
        raw_ext = torch.cat([torch.full((1, 3, 64, 64), 10.0), torch.full((1, 1, 64, 64), 10.0)], dim=1)
        aux_h45 = torch.zeros((1, 4, 16, 16), dtype=torch.float32)
        aux_h45[:, 0:2] = 1.0
        aux_h45[:, 2] = 0.45
        out_h = model._apply_natural_v3_rail(base_2x, x_lr, raw_ext, aux_h45)
        ny = rgb_to_ycbcr_bt709(src_nn)[:, 0:1]
        oy = rgb_to_ycbcr_bt709(out_h)[:, 0:1]
        lo5 = -F.max_pool2d(-ny, 5, 1, 2)
        hi5 = F.max_pool2d(ny, 5, 1, 2)
        ov_hud = float((F.relu(oy - hi5) + F.relu(lo5 - oy)).max() * 255.0)
        assert ov_hud <= 1e-3, f"Feathered HUD overshoot: {ov_hud}/255"
        stats["feathered_hud45_overshoot_255"] = round(ov_hud, 6)

        ch_lr = torch.zeros((1, 3, 32, 32), dtype=torch.float32)
        ch_lr[:, :, 16, 16] = 1.0
        ch_out = model._apply_natural_v3_rail(
            model.base_up2x(ch_lr).clamp(0.0, 1.0),
            ch_lr,
            torch.cat([torch.full((1, 3, 64, 64), 5.0), torch.zeros((1, 1, 64, 64))], dim=1),
            torch.cat([torch.zeros((1, 2, 16, 16)), torch.ones((1, 1, 16, 16)), torch.zeros((1, 1, 16, 16))], dim=1),
        )
        ch_peak = float(ch_out[:, :, 32:34, 32:34].max())
        assert ch_peak > 0.99, f"1px crosshair dimmed to {ch_peak}"
        stats["crosshair_1px_peak"] = round(ch_peak, 5)

    # 4. 1080p H/4 (272x480 = 130,560 tokens) FP16 MDTA INF check (uses CUDA if available for speed)
    with torch.no_grad():
        mdta_dev = torch.device("cuda:0") if torch.cuda.is_available() else torch.device("cpu")
        mdta_fp16 = copy.deepcopy(model.enc2[-1]).eval().to(mdta_dev).half()
        mdta_fp16.beta.fill_(0.25)
        mdta_fp16.gamma.fill_(0.25)
        y_mdta = mdta_fp16(torch.randn((1, model.cfg.c2, 272, 480), device=mdta_dev, dtype=torch.float16) * 2.0)
        assert torch.isfinite(y_mdta).all(), "1080p H/4 MDTA FP16 INF!"
        stats["mdta_1080p_h4_fp16_finite"] = True
        del mdta_fp16, y_mdta

    # 5. Flat neon-purple VFX OOD check
    with torch.no_grad():
        p_vec = torch.tensor([0.68, 0.22, 0.92], dtype=torch.float32).view(1, 3, 1, 1)
        out_p = model(p_vec.expand(1, 3, 64, 64).repeat(1, 5, 1, 1), return_aux=False)
        dy_p = float(
            (rgb_to_ycbcr_bt709(out_p)[:, 0] - rgb_to_ycbcr_bt709(p_vec.expand(1, 3, 128, 128))[:, 0]).abs().mean()
            * 255.0
        )
        assert dy_p < 0.5, f"Purple VFX drift: {dy_p}/255"
        stats["flat_purple_vfx_abs_dy_255"] = round(dy_p, 6)

    return stats


def run_v5_smoke(preset: str, *, run_onnx: bool = True, test_grad_ckpt: bool = True) -> Dict[str, Any]:
    cfg = OWVSRv5Config.from_preset(preset)
    model = OWVSRStudentV5(cfg)
    n_params = model.count_parameters()

    # Forward + backward with grad checkpointing on non-mult-64 size (40x48 -> 80x96)
    model.train()
    model.set_grad_checkpointing(test_grad_ckpt)
    x = torch.rand((1, 15, 40, 48), dtype=torch.float32)
    out, aux = model(x, return_aux=True)
    assert out.shape == (1, 3, 80, 96) and aux.shape == (1, 4, 20, 24)
    assert torch.isfinite(out).all() and torch.isfinite(aux).all()
    (out.mean() + 0.1 * aux.mean()).backward()
    grads_ok = sum(1 for p in model.parameters() if p.grad is not None and torch.isfinite(p.grad).all())
    assert grads_ok > 0

    model.eval()
    model.set_grad_checkpointing(False)
    inv = _verify_v5_invariants(model)

    res: Dict[str, Any] = {
        "preset": cfg.preset,
        "params": n_params,
        "params_m": round(n_params / 1e6, 3),
        "fp16_mb": round(n_params * 2 / 1e6, 2),
        "grads_finite_tensors": grads_ok,
        **inv,
    }

    if run_onnx:
        import tempfile
        import onnxruntime as ort

        with tempfile.TemporaryDirectory() as td:
            onnx_p = Path(td) / f"owvsr_v5_{cfg.preset}_fp16.onnx"
            export_onnx_v5(model, onnx_p, height=64, width=64, opset=17, dynamic_hw=True, fp16=True)
            sess = ort.InferenceSession(str(onnx_p), providers=["CPUExecutionProvider"])
            diffs: Dict[str, float] = {}
            for th, tw in ((64, 64), (64, 128), (128, 128)):
                xt = torch.rand((1, 15, th, tw), dtype=torch.float32)
                with torch.no_grad():
                    y_pt = model(xt, return_aux=False).numpy()
                y_ort = sess.run(None, {"input": xt.numpy()})[0]
                assert y_ort.shape == (1, 3, th * 2, tw * 2)
                d = float(abs(y_pt - y_ort).max())
                assert d < 2e-2, f"Dynamic FP16 ORT diff too high at {th}x{tw}: {d}"
                diffs[f"{th}x{tw}"] = round(d, 6)
            res["onnx_fp16_bytes"] = onnx_p.stat().st_size
            res["onnx_dynamic_hw_max_diffs"] = diffs
    return res


def main() -> None:
    p = argparse.ArgumentParser(description="OWVSRStudentV5 (~50M) verification & dynamic-HW ONNX opset 17 export.")
    p.add_argument("--preset", choices=["proto_8m", "fast_30m", "archival_50m", "all"], default="archival_50m")
    p.add_argument("--onnx-smoke", action="store_true")
    args = p.parse_args()
    presets = ["proto_8m", "fast_30m", "archival_50m"] if args.preset == "all" else [args.preset]
    for name in presets:
        res = run_v5_smoke(name, run_onnx=args.onnx_smoke)
        print(f"PASS [{name}]: {res}", flush=True)


if __name__ == "__main__":
    main()

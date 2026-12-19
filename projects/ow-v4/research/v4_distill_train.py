"""V4 training, optional offline teacher supervision and checkpoint evaluation."""

from __future__ import annotations

import argparse
from collections import OrderedDict
from contextlib import nullcontext
import copy
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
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
from typing import Any, Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np
import torch
import torch.distributed as dist
import torch.nn as nn
import torch.nn.functional as F
from torch.nn.parallel import DistributedDataParallel as DDP
from torch.utils.data import DataLoader, Dataset
from torch.utils.data.distributed import DistributedSampler

THIS_DIR = Path(__file__).resolve().parent
WORKSPACE_ROOT = THIS_DIR.parent
if str(THIS_DIR) not in sys.path:
    sys.path.insert(0, str(THIS_DIR))
if str(WORKSPACE_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT / "src"))

from v4_student_model import (
    OWVSRStudentV4,
    OWVSRv4Config,
    export_onnx,
    rgb_to_ycbcr_bt709,
)

# Keep benchmark clips out of the training pool.
EVAL_EXCLUSION_TOKENS: Tuple[str, ...] = ("holdout_", "benchmark_")


# ---------------------------------------------------------------------------
# Monitor-Truth Loss Suite
# ---------------------------------------------------------------------------


@dataclass
class V4LossWeights:
    charbonnier: float = 1.00
    ms_ssim: float = 0.18
    lpips: float = 0.045          # Gentle Monitor-Truth perceptual anchor (zero AI gloss, NO GAN!)
    edge: float = 0.35            # GT-matched Sobel edge fidelity
    oversharp: float = 0.40       # Explicit ReLU(|grad_pred| - 1.03*|grad_gt|) anti-oversharpening!
    fft: float = 0.15
    hud: float = 0.85             # Natural crisp OW2/OW1 HUD & killfeed (L1 + 0.35*Sobel)
    hud_chroma: float = 0.55      # Dedicated 4:2:0 Cb/Cr HUD/killfeed text chroma fidelity
    outline: float = 0.45         # All 5 colorblind outline palettes (red/cyan/yellow/magenta/green)
    halo: float = 0.65            # 4x HUD + 2.5x bright-VFX weighted 5x5 GT envelope penalty
    deblock_dark: float = 0.45    # 0.65*dark_Charb(Y<0.35) + 0.35*periodic_seam(7::8, 15::16)
    anti_waxy: float = 0.45       # Midtone gradient-band + 2.5x cool+warm BT.709 skin anti-waxy floor
    luma_drift: float = 0.35      # Global Y + Cb + Cr mean lock (|dY|,|dC| <= 0.05/255)
    regional_dc: float = 0.25     # AvgPool2d(31) regional Y + Cb + Cr mean lock (blocks VFX drift)
    aux_perception: float = 0.12
    temp_warp_3f: float = 0.45
    real_distill: float = 0.35    # Annealed 0.35 -> 0.12 -> 0.0 in Stage 3
    teacher_hint_init: float = 0.12


def _gaussian_1d(size: int, sigma: float, device: torch.device) -> torch.Tensor:
    coords = torch.arange(size, device=device, dtype=torch.float32) - (size - 1) * 0.5
    g = torch.exp(-0.5 * (coords / sigma).pow(2))
    return g / g.sum()


def _ssim_pair(x: torch.Tensor, y: torch.Tensor, win: int = 11, sigma: float = 1.5) -> Tuple[torch.Tensor, torch.Tensor]:
    c = x.shape[1]
    g1 = _gaussian_1d(win, sigma, x.device)
    g2 = torch.outer(g1, g1).view(1, 1, win, win).expand(c, 1, win, win)
    pad = win // 2

    def blur(t: torch.Tensor) -> torch.Tensor:
        return F.conv2d(F.pad(t, (pad, pad, pad, pad), mode="reflect"), g2, groups=c)

    mx, my = blur(x), blur(y)
    vx = (blur(x * x) - mx * mx).clamp_min(0.0)
    vy = (blur(y * y) - my * my).clamp_min(0.0)
    vxy = blur(x * y) - mx * my
    c1, c2 = 0.01 ** 2, 0.03 ** 2
    cs = (2.0 * vxy + c2) / (vx + vy + c2)
    ssim = ((2.0 * mx * my + c1) / (mx * mx + my * my + c1)) * cs
    return ssim.mean(dim=(1, 2, 3)), cs.mean(dim=(1, 2, 3))


def ms_ssim_loss(pred: torch.Tensor, target: torch.Tensor) -> torch.Tensor:
    """Log-space differentiable 4-scale MS-SSIM loss (numerically rock-solid in BF16/FP32)."""
    x, y = pred.float().clamp(0.0, 1.0), target.float().clamp(0.0, 1.0)
    weights = (0.15, 0.28, 0.32, 0.25)
    mcs = []
    for idx, _ in enumerate(weights):
        if min(x.shape[-2], x.shape[-1]) < 15:
            break
        win = 7 if min(x.shape[-2], x.shape[-1]) < 24 else 11
        ssim_v, cs_v = _ssim_pair(x, y, win=win)
        if idx == len(weights) - 1 or min(x.shape[-2], x.shape[-1]) < 30:
            mcs.append(ssim_v.clamp(1e-5, 1.0))
            break
        mcs.append(cs_v.clamp(1e-5, 1.0))
        x = F.avg_pool2d(x, 2, 2)
        y = F.avg_pool2d(y, 2, 2)
    if not mcs:
        s, _ = _ssim_pair(pred.float(), target.float(), win=7, sigma=1.0)
        return (1.0 - s.clamp(1e-5, 1.0)).mean()
    w_used = weights[: len(mcs)]
    w_sum = sum(w_used)
    log_prod = torch.zeros_like(mcs[0])
    for v, w in zip(mcs, w_used):
        log_prod = log_prod + (w / w_sum) * torch.log(v)
    return (1.0 - torch.exp(log_prod)).clamp_min(0.0).mean()


def sobel_grad(y: torch.Tensor) -> Tuple[torch.Tensor, torch.Tensor]:
    kx = torch.tensor([[-1.0, 0.0, 1.0], [-2.0, 0.0, 2.0], [-1.0, 0.0, 1.0]], device=y.device, dtype=y.dtype).view(1, 1, 3, 3) / 4.0
    ky = kx.transpose(-1, -2)
    yp = F.pad(y, (1, 1, 1, 1), mode="reflect")
    return F.conv2d(yp, kx), F.conv2d(yp, ky)


def laplacian_highpass(y: torch.Tensor) -> torch.Tensor:
    k = torch.tensor([[0.0, -1.0, 0.0], [-1.0, 4.0, -1.0], [0.0, -1.0, 0.0]], device=y.device, dtype=y.dtype).view(1, 1, 3, 3)
    return F.conv2d(F.pad(y, (1, 1, 1, 1), mode="reflect"), k)


def backward_warp(img: torch.Tensor, flow: torch.Tensor) -> torch.Tensor:
    """Differentiable pixel-displacement backward warp (`align_corners=False`)."""
    _, _, h, w = img.shape
    ys = torch.arange(h, device=img.device, dtype=torch.float32) + 0.5
    xs = torch.arange(w, device=img.device, dtype=torch.float32) + 0.5
    gy, gx = torch.meshgrid(ys, xs, indexing="ij")
    grid_x = (gx[None, :, :] + flow[:, 0]) * (2.0 / w) - 1.0
    grid_y = (gy[None, :, :] + flow[:, 1]) * (2.0 / h) - 1.0
    grid = torch.stack([grid_x, grid_y], dim=-1)
    return F.grid_sample(img.float(), grid, mode="bilinear", padding_mode="border", align_corners=False)


def aux_perception_loss(aux_pred: torch.Tensor, aux_gt: torch.Tensor) -> torch.Tensor:
    # The head returns probabilities. Evaluate the original clamped loss in FP32 under AMP.
    with torch.autocast(device_type=aux_pred.device.type, enabled=False):
        aux_t = F.interpolate(aux_gt.float(), size=aux_pred.shape[-2:], mode="bilinear", align_corners=False)
        aux_p = aux_pred.float()
        # NaN survives clamp and trips a fatal CUDA assertion in BCE. Keep
        # the original objective on finite inputs and reject the whole batch
        # before backward if either input was invalid.
        valid = torch.isfinite(aux_p).all() & torch.isfinite(aux_t).all()
        aux_p = torch.nan_to_num(aux_p, nan=0.5).clamp(1e-5, 1.0 - 1e-5)
        aux_t = torch.nan_to_num(aux_t, nan=0.5).clamp(0.0, 1.0)
        loss = 0.5 * F.binary_cross_entropy(aux_p, aux_t) + 0.5 * (aux_p - aux_t).abs().mean()
        return torch.where(valid, loss, loss.new_full((), float("nan")))


class V4DistillationCriterion(nn.Module):
    """Monitor-Truth GT + OW-Synth v3-HD Teacher Distillation + Aux + 3-Frame Temporal Loss."""

    def __init__(self, weights: V4LossWeights, use_lpips: bool = False) -> None:
        super().__init__()
        self.w = weights
        self.lpips_fn = None
        if use_lpips and weights.lpips > 0.0:
            try:
                import lpips

                self.lpips_fn = lpips.LPIPS(net="alex", verbose=False).eval()
                for p in self.lpips_fn.parameters():
                    p.requires_grad_(False)
            except Exception:
                self.lpips_fn = None

    def spatial_gt_loss(
        self,
        pred: torch.Tensor,
        gt: torch.Tensor,
        aux_pred: torch.Tensor,
        aux_gt: torch.Tensor,
        *,
        teacher: Optional[torch.Tensor] = None,
        teacher_hint_weight: float = 0.0,
        enable_lpips: bool = False,
    ) -> Tuple[torch.Tensor, Dict[str, float]]:
        p_f, g_f = pred.float(), gt.float()
        charb = torch.sqrt((p_f - g_f).pow(2) + 1e-6).mean()
        mssim = ms_ssim_loss(p_f, g_f)

        p_ycc = rgb_to_ycbcr_bt709(p_f)
        g_ycc = rgb_to_ycbcr_bt709(g_f)
        py, pcb, pcr = p_ycc[:, 0:1], p_ycc[:, 1:2], p_ycc[:, 2:3]
        gy, gcb, gcr = g_ycc[:, 0:1], g_ycc[:, 1:2], g_ycc[:, 2:3]

        # 1. GT-matched Sobel edge + explicit Monitor-Truth anti-oversharpening penalty
        px, py_g = sobel_grad(py)
        gx, gy_g = sobel_grad(gy)
        edge = 0.5 * ((px - gx).abs().mean() + (py_g - gy_g).abs().mean())
        mag_p = torch.sqrt(px * px + py_g * py_g + 1e-8)
        mag_g = torch.sqrt(gx * gx + gy_g * gy_g + 1e-8)
        oversharp = F.relu(mag_p - 1.03 * mag_g).mean()

        # 2. Log-amplitude 2D rFFT spectrum fidelity
        fft_p = torch.log1p(torch.abs(torch.fft.rfft2(py, norm="ortho")))
        fft_g = torch.log1p(torch.abs(torch.fft.rfft2(gy, norm="ortho")))
        fft_l = (fft_p - fft_g).abs().mean()

        aux_hr = F.interpolate(aux_gt.float(), size=p_f.shape[-2:], mode="bilinear", align_corners=False).clamp(0.0, 1.0)
        m_hud = aux_hr[:, 2:3]
        m_outline = aux_hr[:, 3:4]

        # 3. Natural crisp OW2/OW1 HUD & killfeed (L1 + 0.35*Sobel + dedicated 4:2:0 Cb/Cr chroma!)
        hud_mean = float(m_hud.mean().item())
        if hud_mean >= 1e-4:
            hud_rgb_l = (m_hud * torch.sqrt((p_f - g_f).pow(2) + 1e-6).mean(dim=1, keepdim=True)).mean() / (hud_mean + 1e-4)
            hud_grad_l = (m_hud * ((px - gx).abs() + (py_g - gy_g).abs())).mean() / (hud_mean + 1e-4)
            hud_l = hud_rgb_l + 0.35 * hud_grad_l
            hud_chroma_l = (m_hud * ((pcb - gcb).abs() + (pcr - gcr).abs())).mean() / (hud_mean + 1e-4)
        else:
            hud_l = p_f.new_zeros(())
            hud_chroma_l = p_f.new_zeros(())

        # 4. 5-palette colorblind outline chroma fidelity (zero-batch guarded)
        out_mean = float(m_outline.mean().item())
        if out_mean >= 1e-4:
            out_l = (m_outline * ((pcb - gcb).abs() + (pcr - gcr).abs())).mean() / (out_mean + 1e-4)
        else:
            out_l = p_f.new_zeros(())

        # 5. 4x HUD + 2.5x bright-VFX weighted 5x5 GT local-envelope anti-halo penalty
        low5 = -F.max_pool2d(-gy, 5, 1, 2)
        high5 = F.max_pool2d(gy, 5, 1, 2)
        vfx_w = 1.0 + 1.5 * ((gy - 0.65) / 0.35).clamp(0.0, 1.0)
        hud_halo_w = 1.0 + 3.0 * m_hud
        halo_l = (vfx_w * hud_halo_w * (F.relu(py - high5) + F.relu(low5 - py))).mean()

        # 6. Dark-region Charbonnier + 8px/16px periodic block-boundary seam penalty
        dark_mask = ((0.35 - gy) / 0.35).clamp(0.0, 1.0) * (1.0 - m_hud)
        l_dark_charb = (dark_mask * torch.sqrt((p_f - g_f).pow(2) + 1e-6).mean(dim=1, keepdim=True)).mean() / (
            dark_mask.mean() + 1e-3
        )
        dh_p = (py[:, :, :, 1:] - py[:, :, :, :-1]).abs()
        dh_g = (gy[:, :, :, 1:] - gy[:, :, :, :-1]).abs()
        dv_p = (py[:, :, 1:, :] - py[:, :, :-1, :]).abs()
        dv_g = (gy[:, :, 1:, :] - gy[:, :, :-1, :]).abs()
        l_blk = 0.5 * (
            F.relu(dh_p[:, :, :, 7::8] - dh_g[:, :, :, 7::8]).mean()
            + F.relu(dv_p[:, :, 7::8, :] - dv_g[:, :, 7::8, :]).mean()
        )
        dark_l = 0.65 * l_dark_charb + 0.35 * l_blk

        # 7. Anti-waxy midtone gradient-band + 2.5x cool+warm BT.709 skin micro-texture floor
        py_lp = F.avg_pool2d(F.pad(py, (2, 2, 2, 2), mode="reflect"), kernel_size=5, stride=1)
        gy_lp = F.avg_pool2d(F.pad(gy, (2, 2, 2, 2), mode="reflect"), kernel_size=5, stride=1)
        tex_p = (py - py_lp).abs()
        tex_g = (gy - gy_lp).abs()
        # Smooth midtone texture band (0.006 <= |grad_g| <= 0.045) prevents silhouette edges from dominating skin pores
        band_lo = ((mag_g - 0.004) / 0.004).clamp(0.0, 1.0)
        band_hi = ((0.060 - mag_g) / 0.015).clamp(0.0, 1.0)
        midtone = ((gy > 0.15) & (gy < 0.88)).float() * (1.0 - m_hud) * (band_lo * band_hi)
        # Illumination-invariant BT.709 YCbCr skin manifold (covers BOTH cool screen light and warm tungsten light)
        cb_01 = gcb + 0.5
        cr_01 = gcr + 0.5
        m_skin = (
            (cr_01 > 0.503) & (cr_01 < 0.70)
            & (cb_01 > 0.28) & (cb_01 < 0.54)
            & ((g_f[:, 0:1] - g_f[:, 1:2]) > 0.008)
            & (gy > 0.16) & (gy < 0.88)
        ).float() * (1.0 - m_hud)
        skin_w = midtone * (1.0 + 2.5 * m_skin)
        anti_waxy = (skin_w * F.relu(tex_g - tex_p)).mean() / (skin_w.mean() + 1e-3)

        # 8. Global + AvgPool2d(31) regional Y/Cb/Cr DC drift locks
        luma_drift = (
            (py.mean(dim=(2, 3)) - gy.mean(dim=(2, 3))).abs().mean()
            + (pcb.mean(dim=(2, 3)) - gcb.mean(dim=(2, 3))).abs().mean()
            + (pcr.mean(dim=(2, 3)) - gcr.mean(dim=(2, 3))).abs().mean()
        )
        reg_p = F.avg_pool2d(p_ycc, kernel_size=31, stride=1, padding=15, count_include_pad=False)
        reg_g = F.avg_pool2d(g_ycc, kernel_size=31, stride=1, padding=15, count_include_pad=False)
        regional_dc = (reg_p - reg_g).abs().mean()

        # 9. Aux implicit perception head supervision
        aux_l = aux_perception_loss(aux_pred, aux_gt)

        total = (
            self.w.charbonnier * charb
            + self.w.ms_ssim * mssim
            + self.w.edge * edge
            + self.w.oversharp * oversharp
            + self.w.fft * fft_l
            + self.w.hud * hud_l
            + self.w.hud_chroma * hud_chroma_l
            + self.w.outline * out_l
            + self.w.halo * halo_l
            + self.w.deblock_dark * dark_l
            + self.w.anti_waxy * anti_waxy
            + self.w.luma_drift * luma_drift
            + self.w.regional_dc * regional_dc
            + self.w.aux_perception * aux_l
        )

        logs: Dict[str, float] = {
            "charb": round(float(charb.detach()), 5),
            "mssim": round(float(mssim.detach()), 5),
            "edge": round(float(edge.detach()), 5),
            "osharp": round(float(oversharp.detach()), 5),
            "hud": round(float(hud_l.detach()), 5),
            "halo": round(float(halo_l.detach()), 5),
            "waxy": round(float(anti_waxy.detach()), 5),
            "dc": round(float(luma_drift.detach()), 5),
        }

        if enable_lpips and self.lpips_fn is not None:
            lp = self.lpips_fn(p_f * 2.0 - 1.0, g_f * 2.0 - 1.0).mean()
            total = total + self.w.lpips * lp
            logs["lpips"] = round(float(lp.detach()), 5)

        if teacher is not None and teacher_hint_weight > 0.0:
            t_f = teacher.float()
            hint_l = torch.sqrt((p_f - t_f).pow(2) + 1e-6).mean()
            total = total + teacher_hint_weight * hint_l
            logs["t_hint"] = round(float(hint_l.detach()), 5)

        return total, logs

    def real_clip_distillation_loss(
        self,
        pred: torch.Tensor,
        teacher: torch.Tensor,
        src_lr_center: torch.Tensor,
        aux_pred: torch.Tensor,
        aux_gt: torch.Tensor,
        *,
        distill_weight: float = 0.35,
        enable_lpips: bool = False,
    ) -> Tuple[torch.Tensor, Dict[str, float]]:
        """Confidence-weighted distillation from offline OW-Synth v3-HD teacher on real Twitch clips.

        Uses nearest-neighbor 2x `src_lr_center` (NOT Gibbs-ringing bicubic!) for teacher halo
        confidence estimation P0 #1.
        """
        if distill_weight <= 0.0:
            return pred.new_zeros(()), {"real_distill": 0.0}
        p_f, t_f = pred.float(), teacher.float()
        src_nn = F.interpolate(src_lr_center.float(), scale_factor=2.0, mode="nearest")
        py = rgb_to_ycbcr_bt709(p_f)[:, 0:1]
        ty = rgb_to_ycbcr_bt709(t_f)[:, 0:1]
        sy = rgb_to_ycbcr_bt709(src_nn)[:, 0:1]

        s_lo = -F.max_pool2d(-sy, 5, 1, 2)
        s_hi = F.max_pool2d(sy, 5, 1, 2)
        t_halo = F.relu(ty - s_hi) + F.relu(s_lo - ty)
        conf = (1.0 - (6.0 * t_halo).clamp(0.0, 0.85)).detach()

        charb = (conf * torch.sqrt((p_f - t_f).pow(2) + 1e-6)).mean()
        hf_l = (conf * (laplacian_highpass(py) - laplacian_highpass(ty)).abs()).mean()

        aux_hr = F.interpolate(aux_gt.float(), size=p_f.shape[-2:], mode="bilinear", align_corners=False).clamp(0.0, 1.0)
        m_hud = aux_hr[:, 2:3]
        hud_m = float(m_hud.mean().item())
        hud_l = (m_hud * (p_f - t_f).abs()).mean() / (hud_m + 1e-4) if hud_m >= 1e-4 else p_f.new_zeros(())

        # Anchor DC to source_nn on real clips (zero darkening wash!)
        dc_l = (py.mean(dim=(2, 3)) - sy.mean(dim=(2, 3))).abs().mean()

        aux_l = aux_perception_loss(aux_pred, aux_gt)

        loss = distill_weight * (charb + 0.25 * hf_l + 0.45 * hud_l + 0.25 * dc_l) + self.w.aux_perception * aux_l
        if enable_lpips and self.lpips_fn is not None:
            loss = loss + (0.045 * (distill_weight / max(self.w.real_distill, 1e-4))) * self.lpips_fn(
                p_f * 2.0 - 1.0, t_f * 2.0 - 1.0
            ).mean()
        return loss, {"real_distill": round(float(loss.detach()), 5)}

    def temporal_warp_3f_loss(
        self,
        preds_3f: Tuple[torch.Tensor, torch.Tensor, torch.Tensor],
        refs_3f: Tuple[torch.Tensor, torch.Tensor, torch.Tensor],
        flow_t_to_prev: torch.Tensor,
        flow_t_to_next: torch.Tensor,
        valid_prev: torch.Tensor,
        valid_next: torch.Tensor,
    ) -> torch.Tensor:
        """Symmetric residual flow-warped 3-frame consistency (kills boiling, respects cuts!)."""
        p_m, p_c, p_p = preds_3f
        r_m, r_c, r_p = refs_3f
        dp_prev = p_c.float() - backward_warp(p_m, flow_t_to_prev)
        dr_prev = r_c.float() - backward_warp(r_m, flow_t_to_prev)
        dp_next = p_c.float() - backward_warp(p_p, flow_t_to_next)
        dr_next = r_c.float() - backward_warp(r_p, flow_t_to_next)
        vp = valid_prev.float()
        vn = valid_next.float()
        l_prev = (vp * (dp_prev - dr_prev).abs()).mean() / vp.mean().clamp_min(0.05)
        l_next = (vn * (dp_next - dr_next).abs()).mean() / vn.mean().clamp_min(0.05)
        return 0.5 * (l_prev + l_next)


# ---------------------------------------------------------------------------
# Pre-Staged Exact zscale BT.709 GOP + Real libx264/libx265 Codec Cache
# ---------------------------------------------------------------------------


def _ffprobe_video_meta(vp: Path) -> Tuple[int, int, int, float]:
    """Return (width, height, n_frames, fps) cleanly via OpenCV/ffprobe."""
    cap = cv2.VideoCapture(str(vp))
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    nf = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 60.0)
    cap.release()
    return w, h, nf, fps if fps > 1.0 else 60.0


def prestage_clean_clips_to_gops(
    clips_dir: Path,
    out_gops_dir: Path,
    *,
    gops_per_clip: int = 8,
    gop_frames: int = 16,
    encode_real_codecs: bool = True,
    seed: int = 42,
) -> Path:
    """Decode exact zscale BT.709 GOPs + real libx264/libx265 degraded mirrors onto fast NVMe.

    Eliminates both OpenCV VideoCapture swscale wash (-1.3/255) AND H100 random-seek starvation,
    while generating authentic H.264/HEVC P-frame 16x16 macroblock sticking (CRF 20-34, Twitch
    CBR 3.5-8.5 Mbps, bframes=0 & bframes=2, 720p/900p->1080p OBS rescale compressed BEFORE upscale!).
    """
    rng = random.Random(seed)
    out_gops_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = out_gops_dir / "gops_manifest.json"
    exts = {".mp4", ".mkv", ".mov", ".avi", ".webm"}
    ffmpeg_exe = shutil.which("ffmpeg")
    all_vids = sorted(
        p for p in clips_dir.rglob("*")
        if p.is_file() and p.suffix.lower() in exts
        and not any(tok in p.name.lower() for tok in EVAL_EXCLUSION_TOKENS)
    )
    if not all_vids:
        raise FileNotFoundError(f"No eligible clean clips found under {clips_dir}")

    entries: List[Dict[str, Any]] = []
    for c_idx, vp in enumerate(all_vids):
        w, h, nf, fps = _ffprobe_video_meta(vp)
        if nf < gop_frames + 4 or w < 384 or h < 384:
            continue
        is_val = (vp.name.lower().startswith("val_"))
        split = "val" if is_val else "train"
        stride = 2 if fps >= 100.0 else 1
        max_start = max(0, nf - gop_frames * stride - 2)
        starts = sorted(set(int(round(i * max_start / max(1, gops_per_clip - 1))) for i in range(gops_per_clip)))

        for g_idx, sf in enumerate(starts):
            gop_id = f"c{c_idx:03d}_g{g_idx:02d}"
            gt_npy = out_gops_dir / f"{gop_id}_gt.npy"
            deg_npy = out_gops_dir / f"{gop_id}_h264.npy"
            if not gt_npy.is_file():
                # Exact libzimg/zscale BT.709 -> RGB24 decode (zero swscale wash!)
                if ffmpeg_exe:
                    t_sec = sf / max(fps, 1.0)
                    vf = f"select='not(mod(n,{stride}))',zscale=matrixin=709:rangein=tv:matrix=709:range=full,format=rgb24"
                    cmd = [
                        ffmpeg_exe, "-nostdin", "-hide_banner", "-loglevel", "error",
                        "-ss", f"{t_sec:.4f}", "-i", str(vp),
                        "-vf", vf, "-frames:v", str(gop_frames),
                        "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
                    ]
                    raw = subprocess.run(cmd, capture_output=True, check=False).stdout
                    n_read = len(raw) // (w * h * 3)
                    if n_read >= 14:
                        arr = np.frombuffer(raw[: n_read * w * h * 3], dtype=np.uint8).reshape(n_read, h, w, 3).copy()
                    else:
                        arr = None
                else:
                    arr = None
                if arr is None:
                    cap = cv2.VideoCapture(str(vp))
                    cap.set(cv2.CAP_PROP_POS_FRAMES, float(sf))
                    frs = []
                    for k in range(gop_frames * stride):
                        ok, bgr = cap.read()
                        if not ok or bgr is None:
                            break
                        if k % stride == 0:
                            frs.append(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
                    cap.release()
                    if len(frs) < 14:
                        continue
                    arr = np.stack(frs, axis=0)
                np.save(str(gt_npy), arr)
            else:
                arr = np.load(str(gt_npy), mmap_mode="r")

            has_codec = False
            if encode_real_codecs and ffmpeg_exe and not deg_npy.is_file():
                t_len, gh, gw, _ = arr.shape
                lr_h, lr_w = (gh // 2) & ~1, (gw // 2) & ~1
                # Pick authentic Twitch/OBS degradation profile (compress BEFORE rescale for OBS grids!)
                prof = rng.choices(["cbr_obs", "crf_x264", "crf_x265", "obs_720_rescale"], weights=[0.35, 0.30, 0.20, 0.15], k=1)[0]
                enc_w, enc_h = (int(round(lr_w * 0.67)) & ~1, int(round(lr_h * 0.67)) & ~1) if prof == "obs_720_rescale" else (lr_w, lr_h)
                bframes = rng.choice(["0", "2"])
                with tempfile.TemporaryDirectory() as td:
                    tmp_mp4 = Path(td) / "deg.mp4"
                    enc_cmd = [
                        ffmpeg_exe, "-y", "-nostdin", "-hide_banner", "-loglevel", "error",
                        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{gw}x{gh}", "-r", "60", "-i", "-",
                        "-vf", f"zscale=w={enc_w}:h={enc_h}:filter=lanczos:matrix=709:range=tv,format=yuv420p",
                    ]
                    if prof == "crf_x265":
                        crf = rng.randint(24, 34)
                        enc_cmd += ["-c:v", "libx265", "-preset", "fast", "-crf", str(crf)]
                    elif prof == "cbr_obs":
                        kbps = rng.randint(3500, 8500)
                        enc_cmd += [
                            "-c:v", "libx264", "-preset", "veryfast", "-b:v", f"{kbps}k",
                            "-maxrate", f"{kbps}k", "-bufsize", f"{kbps}k", "-bf", bframes,
                            "-x264-params", "deblock=-2,-2:keyint=60",
                        ]
                    else:
                        crf = rng.randint(20, 33)
                        enc_cmd += ["-c:v", "libx264", "-preset", "fast", "-crf", str(crf), "-bf", bframes]
                    enc_cmd += ["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", str(tmp_mp4)]
                    r1 = subprocess.run(enc_cmd, input=np.ascontiguousarray(arr).tobytes(), capture_output=True, check=False)
                    if r1.returncode == 0 and tmp_mp4.is_file():
                        dec_vf = (
                            f"zscale=w={lr_w}:h={lr_h}:filter=bicubic:matrixin=709:rangein=tv:matrix=709:range=full,format=rgb24"
                            if (enc_w != lr_w or enc_h != lr_h)
                            else "zscale=matrixin=709:rangein=tv:matrix=709:range=full,format=rgb24"
                        )
                        dec_cmd = [
                            ffmpeg_exe, "-nostdin", "-hide_banner", "-loglevel", "error",
                            "-i", str(tmp_mp4), "-vf", dec_vf, "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
                        ]
                        raw_d = subprocess.run(dec_cmd, capture_output=True, check=False).stdout
                        nd = len(raw_d) // (lr_w * lr_h * 3)
                        if nd >= t_len:
                            deg_arr = np.frombuffer(raw_d[: t_len * lr_w * lr_h * 3], dtype=np.uint8).reshape(t_len, lr_h, lr_w, 3).copy()
                            np.save(str(deg_npy), deg_arr)
                            has_codec = True
            elif deg_npy.is_file():
                has_codec = True

            entries.append({
                "id": gop_id,
                "source": vp.name,
                "split": split,
                "gt_npy": gt_npy.name,
                "deg_npy": deg_npy.name if has_codec else None,
                "frames": int(arr.shape[0]),
                "height": int(arr.shape[1]),
                "width": int(arr.shape[2]),
            })

    # Ensure at least 1 val GOP exists
    if entries and not any(e["split"] == "val" for e in entries):
        entries[-1]["split"] = "val"
    manifest_path.write_text(json.dumps({"gops": entries}, indent=2) + "\n", encoding="utf-8")
    return manifest_path


# ---------------------------------------------------------------------------
# On-The-Fly Realistic Overwatch HD Degradation Simulator
# ---------------------------------------------------------------------------


def _apply_420_chroma_bleed(rgb_u8: np.ndarray, *, left_cosited: bool = True) -> np.ndarray:
    """Exact BT.709 4:2:0 chroma subsampling (50/50 left-cosited & centered #5)."""
    h, w = rgb_u8.shape[:2]
    f = rgb_u8.astype(np.float32) / 255.0
    r, g, b = f[..., 0], f[..., 1], f[..., 2]
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    cb = (b - y) / 1.8556
    cr = (r - y) / 1.5748
    h2, w2 = max(1, h // 2), max(1, w // 2)
    if left_cosited:
        # Left-cosited H.264/HEVC chroma sampling (horizontal 0.25px phase offset)
        cb_d = cv2.resize(cb, (w2, h2), interpolation=cv2.INTER_AREA)
        cr_d = cv2.resize(cr, (w2, h2), interpolation=cv2.INTER_AREA)
        # Shift right by 0.5 HR px on upsample to emulate left-cosited chroma alignment
        map_x = np.clip(np.arange(w, dtype=np.float32) * 0.5 - 0.25, 0.0, max(0.0, w2 - 1.0))
        map_y = np.clip((np.arange(h, dtype=np.float32) + 0.5) * 0.5 - 0.5, 0.0, max(0.0, h2 - 1.0))
        mx, my = np.meshgrid(map_x, map_y)
        cb_s = cv2.remap(cb_d, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        cr_s = cv2.remap(cr_d, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    else:
        cb_s = cv2.resize(cv2.resize(cb, (w2, h2), interpolation=cv2.INTER_AREA), (w, h), interpolation=cv2.INTER_LINEAR)
        cr_s = cv2.resize(cv2.resize(cr, (w2, h2), interpolation=cv2.INTER_AREA), (w, h), interpolation=cv2.INTER_LINEAR)
    ro = y + 1.5748 * cr_s
    bo = y + 1.8556 * cb_s
    go = y - (0.0722 * 1.8556 / 0.7152) * cb_s - (0.2126 * 1.5748 / 0.7152) * cr_s
    out = np.stack([ro, go, bo], axis=-1)
    return np.clip(np.rint(out * 255.0), 0, 255).astype(np.uint8)


def _apply_directional_motion_blur(rgb_u8: np.ndarray, ksize: int, angle_deg: float) -> np.ndarray:
    """Mild 60fps shutter directional motion blur (`ksize in {3, 5}` #4)."""
    k = np.zeros((ksize, ksize), dtype=np.float32)
    k[ksize // 2, :] = 1.0
    rot = cv2.getRotationMatrix2D((ksize / 2.0 - 0.5, ksize / 2.0 - 0.5), angle_deg, 1.0)
    k = cv2.warpAffine(k, rot, (ksize, ksize))
    s = float(k.sum())
    if s > 1e-6:
        k /= s
    return cv2.filter2D(rgb_u8, -1, k, borderType=cv2.BORDER_REFLECT_101)


def _apply_dark_shadow_banding_16x16(rgb_u8: np.ndarray, bits: int = 5, blk_blend: float = 0.45) -> np.ndarray:
    """Simulate real H.264/NVENC dark-wall 5-6-bit posterization & 16x16 dark macroblock plateaus."""
    f = rgb_u8.astype(np.float32) / 255.0
    y = 0.2126 * f[..., 0] + 0.7152 * f[..., 1] + 0.0722 * f[..., 2]
    dark_w = np.clip((0.30 - y) / 0.22, 0.0, 1.0)[..., None]
    levels = float((1 << bits) - 1)
    poster = np.round(f * levels) / levels
    h, w = rgb_u8.shape[:2]
    bh, bw = max(1, h // 16), max(1, w // 16)
    blk16 = cv2.resize(cv2.resize(poster, (bw, bh), interpolation=cv2.INTER_AREA), (w, h), interpolation=cv2.INTER_NEAREST)
    dark_deg = (1.0 - blk_blend) * poster + blk_blend * blk16
    out = f * (1.0 - dark_w) + dark_deg * dark_w
    return np.clip(np.rint(out * 255.0), 0, 255).astype(np.uint8)


def compute_semantic_hud_outline_proxies(
    gt_7f_u8: np.ndarray,
    h_lr: int,
    w_lr: int,
    *,
    is_hud_zone_crop: bool = False,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Compute motion-gated OW1+OW2 HUD + morphological top-hat thin-glyph + 5-palette colorblind outlines.

    Fixes static-wall FPs & missed dynamic killfeeds.
    """
    t_len = gt_7f_u8.shape[0]
    seq_lr = [
        cv2.resize(gt_7f_u8[i], (w_lr, h_lr), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0
        for i in range(t_len)
    ]
    seq_y = np.stack([f @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32) for f in seq_lr], axis=0)
    c_lr = seq_lr[3]
    cy = seq_y[3]

    # 1. Motion-gated static HUD persistence (rejects static-camera 3D walls when global median t_mad <= 0.010!)
    t_mad = np.median(np.abs(seq_y - np.median(seq_y, axis=0, keepdims=True)), axis=0)
    global_motion = float(np.median(t_mad))
    k3 = np.ones((3, 3), np.uint8)
    local_rng = cv2.dilate(cy, k3) - cv2.erode(cy, k3)
    static_gate = float(np.clip((global_motion - 0.008) / 0.012, 0.0, 1.0))
    hud_static = static_gate * np.clip((0.015 - t_mad) / 0.012, 0.0, 1.0) * np.clip((local_rng - 0.12) / 0.22, 0.0, 1.0)

    # 2. Bi-polar morphological top-hat thin-glyph detector (catches dynamic OW1+OW2 killfeed/ult/crosshair text!)
    k5 = np.ones((5, 5), np.uint8)
    w_th = np.maximum(0.0, cy - cv2.morphologyEx(cy, cv2.MORPH_OPEN, k5))
    b_th = np.maximum(0.0, cv2.morphologyEx(cy, cv2.MORPH_CLOSE, k5) - cy)
    thin_glyph = np.clip((np.maximum(w_th, b_th) - 0.14) / 0.22, 0.0, 1.0)
    # Activate dynamic thin-glyph HUD strongly in known HUD/killfeed/crosshair crops, gently elsewhere
    dyn_weight = 0.85 if is_hud_zone_crop else 0.20
    hud_proxy = np.maximum(hud_static, dyn_weight * thin_glyph).clip(0.0, 1.0)

    # 3. All 5 Overwatch colorblind thin-contour outlines: Red, Cyan, Yellow, Magenta, Neon Green
    r, g, b = c_lr[..., 0], c_lr[..., 1], c_lr[..., 2]
    red_s = np.clip((r - np.maximum(g, b) - 0.18) / 0.24, 0.0, 1.0) * np.clip((r - 0.38) / 0.20, 0.0, 1.0)
    cyan_s = np.clip((b - r - 0.16) / 0.24, 0.0, 1.0) * np.clip((np.minimum(g, b) - 0.30) / 0.20, 0.0, 1.0)
    yel_s = np.clip((np.minimum(r, g) - b - 0.22) / 0.24, 0.0, 1.0) * np.clip((np.maximum(r, g) - 0.50) / 0.20, 0.0, 1.0)
    mag_s = np.clip((np.minimum(r, b) - g - 0.20) / 0.24, 0.0, 1.0) * np.clip((np.maximum(r, b) - 0.48) / 0.20, 0.0, 1.0)
    grn_s = np.clip((g - np.maximum(r, b) - 0.20) / 0.24, 0.0, 1.0) * np.clip((g - 0.48) / 0.20, 0.0, 1.0)
    out_raw = np.maximum.reduce([red_s, cyan_s, yel_s, mag_s, grn_s])
    outline_proxy = np.clip((out_raw - cv2.morphologyEx(out_raw, cv2.MORPH_OPEN, k5)) / 0.25, 0.0, 1.0)

    return hud_proxy.astype(np.float32), outline_proxy.astype(np.float32), cy.astype(np.float32)


def degrade_overwatch_7f_on_the_fly(
    gt_7f_u8: np.ndarray,
    rng: random.Random,
    *,
    is_hud_zone_crop: bool = False,
    force_seed: Optional[int] = None,
) -> Tuple[np.ndarray, np.ndarray, bool, bool]:
    """Generate realistic HD Overwatch LR 7-frame stack + aux_gt + shot-cut flags.

    Pre-flight fixes folded in:
      - 15% Clean / Near-Clean HD identity pass (`q>=94`, `blk=0`, zero AI gloss on clean footage!).
      - Fixed OBS rescale order: compress AT 0.67x/0.833x *before* upscaling to LR!
      - 50/50 left-cosited + centered BT.709 4:2:0 chroma subsampling.
      - Random `(px, py) in [0..7]^2` DCT grid phase roll before encode.
      - 20% dark-shadow 5-6-bit posterization + 16x16 dark-block plateaus.
      - Capped mild shutter motion blur `blur_k in {3, 5}` (8% prob, zero rail fighting).
      - Authentic shot-cut / Tracer-blink injection on `lr[0:3]` or `lr[4:7]` returning `(cut_prev, cut_next)`.
    """
    if force_seed is not None:
        rng = random.Random(force_seed)
    t_len, h_hr, w_hr, _ = gt_7f_u8.shape
    h_lr, w_lr = h_hr // 2, w_hr // 2

    hud_proxy, outline_proxy, cy_clean = compute_semantic_hud_outline_proxies(
        gt_7f_u8, h_lr, w_lr, is_hud_zone_crop=is_hud_zone_crop
    )
    c_lr_clean = cv2.resize(gt_7f_u8[3], (w_lr, h_lr), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0

    # 1. Tier sampling: 15% Clean/Near-Clean HD identity pass, 35% High HD, 30% Mid HD, 20% Low HD/Cursed
    tier = rng.choices(["clean_hd", "high_hd", "mid_hd", "low_hd"], weights=[0.15, 0.35, 0.30, 0.20], k=1)[0]
    interp = rng.choices([cv2.INTER_AREA, cv2.INTER_CUBIC, cv2.INTER_LANCZOS4, cv2.INTER_LINEAR], weights=[0.20, 0.35, 0.35, 0.10], k=1)[0]
    left_cosited = rng.random() < 0.50

    is_clean_pass = tier == "clean_hd"
    if tier == "clean_hd":
        dct_q = rng.randint(94, 100)
        use_second_pass = False
        use_motion_blur = False
        obs_scale = 1.0
        use_dark_band = False
        noise_sigma = 0.0
    elif tier == "high_hd":
        dct_q = rng.randint(68, 90)
        use_second_pass = rng.random() < 0.15
        use_motion_blur = rng.random() < 0.05
        obs_scale = 1.0
        use_dark_band = rng.random() < 0.10
        noise_sigma = rng.uniform(0.0, 1.2) if rng.random() < 0.25 else 0.0
    elif tier == "mid_hd":
        dct_q = rng.randint(44, 70)
        use_second_pass = rng.random() < 0.30
        use_motion_blur = rng.random() < 0.09
        obs_scale = 0.833 if rng.random() < 0.18 else 1.0  # 900p->1080p P=9.6 grid!
        use_dark_band = rng.random() < 0.25
        noise_sigma = rng.uniform(0.0, 2.0) if rng.random() < 0.35 else 0.0
    else:  # low_hd
        dct_q = rng.randint(24, 48)
        use_second_pass = rng.random() < 0.35
        use_motion_blur = rng.random() < 0.12
        obs_scale = rng.choice([0.67, 0.833, 1.0])  # 720p->1080p P=12/24 or 900p->1080p P=9.6!
        use_dark_band = rng.random() < 0.45
        noise_sigma = rng.uniform(0.0, 2.8) if rng.random() < 0.45 else 0.0

    dct_q2 = rng.randint(52, 88)
    blur_k = rng.choice([3, 5])  # Capped {3, 5} so Natural-v3 rail never fights blur gradients
    blur_ang = rng.uniform(-35.0, 35.0)
    dark_bits = rng.choice([5, 6])
    dark_blend = rng.uniform(0.30, 0.60)
    px = rng.randint(0, 7)
    py = rng.randint(0, 7)
    inject_cut = (not is_clean_pass) and (rng.random() < 0.08)

    lr_frames: List[np.ndarray] = []
    for i in range(t_len):
        frame = gt_7f_u8[i]
        if use_motion_blur:
            blurred = _apply_directional_motion_blur(frame, blur_k, blur_ang)
            h_up = cv2.resize(hud_proxy, (w_hr, h_hr), interpolation=cv2.INTER_LINEAR)[..., None]
            frame = np.clip(frame.astype(np.float32) * h_up + blurred.astype(np.float32) * (1.0 - h_up), 0, 255).astype(np.uint8)

        # FIXED OBS RESCALE ORDER: downsample to 0.67x/0.833x -> COMPRESS -> upscale to (w_lr, h_lr)!
        if obs_scale < 0.99:
            enc_w = max(16, int(round(w_lr * obs_scale)) & ~1)
            enc_h = max(16, int(round(h_lr * obs_scale)) & ~1)
            lr = cv2.resize(frame, (enc_w, enc_h), interpolation=cv2.INTER_AREA)
        else:
            lr = cv2.resize(frame, (w_lr, h_lr), interpolation=interp)

        lr = _apply_420_chroma_bleed(lr, left_cosited=left_cosited)

        if use_dark_band:
            lr = _apply_dark_shadow_banding_16x16(lr, bits=dark_bits, blk_blend=dark_blend)

        if dct_q < 99:
            # Random (px, py) DCT phase shift simulates cropped/rescaled 8x8 macroblock alignment
            lr_s = np.roll(lr, shift=(py, px), axis=(0, 1)) if (px or py) else lr
            q_i = int(np.clip(dct_q + rng.randint(-3, 3), 22, 98))
            ok, buf = cv2.imencode(".jpg", cv2.cvtColor(lr_s, cv2.COLOR_RGB2BGR), [int(cv2.IMWRITE_JPEG_QUALITY), q_i])
            if ok:
                lr_s = cv2.cvtColor(cv2.imdecode(buf, cv2.IMREAD_COLOR), cv2.COLOR_BGR2RGB)
            if use_second_pass:
                ok2, buf2 = cv2.imencode(".jpg", cv2.cvtColor(lr_s, cv2.COLOR_RGB2BGR), [int(cv2.IMWRITE_JPEG_QUALITY), dct_q2])
                if ok2:
                    lr_s = cv2.cvtColor(cv2.imdecode(buf2, cv2.IMREAD_COLOR), cv2.COLOR_BGR2RGB)
            lr = np.roll(lr_s, shift=(-py, -px), axis=(0, 1)) if (px or py) else lr_s

        # Now upscale compressed OBS buffer back to (w_lr, h_lr) -> genuine P=12/24 or P=9.6 rescaled grid!
        if obs_scale < 0.99:
            lr = cv2.resize(lr, (w_lr, h_lr), interpolation=cv2.INTER_CUBIC)

        if noise_sigma > 0.0:
            n = np.random.default_rng(rng.randint(0, 2**31 - 1)).normal(0.0, noise_sigma, lr.shape).astype(np.float32)
            lr = np.clip(lr.astype(np.float32) + n, 0, 255).astype(np.uint8)
        lr_frames.append(lr)

    # Authentic shot-cut / Tracer-blink / flashbang whiteout injection on lr[0:3] or lr[4:7]
    cut_prev = False
    cut_next = False
    if inject_cut:
        use_flash = rng.random() < 0.35
        if rng.random() < 0.5:
            cut_prev = True
            shift_px = rng.randint(14, 32)
            for k in (0, 1, 2):
                if use_flash:
                    lr_frames[k] = np.clip(lr_frames[3].astype(np.float32) + rng.uniform(110.0, 210.0), 0, 255).astype(np.uint8)
                else:
                    lr_frames[k] = np.clip(
                        np.roll(lr_frames[3], shift=shift_px * (3 - k), axis=1).astype(np.float32) * rng.uniform(0.45, 1.35),
                        0, 255,
                    ).astype(np.uint8)
        else:
            cut_next = True
            shift_px = -rng.randint(14, 32)
            for k in (4, 5, 6):
                if use_flash:
                    lr_frames[k] = np.clip(lr_frames[3].astype(np.float32) + rng.uniform(110.0, 210.0), 0, 255).astype(np.uint8)
                else:
                    lr_frames[k] = np.clip(
                        np.roll(lr_frames[3], shift=shift_px * (k - 3), axis=1).astype(np.float32) * rng.uniform(0.45, 1.35),
                        0, 255,
                    ).astype(np.uint8)

    lr_arr = np.stack([f.astype(np.float32) / 255.0 for f in lr_frames], axis=0)
    lr_chw = np.transpose(lr_arr, (0, 3, 1, 2)).copy()

    # Calibrated CPU fallback aux_gt[0:2] (0.0 on clean HD pass; edge/HUD-masked; GPU runs OverwatchDegradationEstimator!)
    if is_clean_pass:
        blk_proxy = np.zeros((h_lr, w_lr), dtype=np.float32)
        dark_blk_proxy = np.zeros((h_lr, w_lr), dtype=np.float32)
    else:
        deg_err = np.abs(lr_arr[3] - c_lr_clean).mean(axis=-1)
        k3 = np.ones((3, 3), np.uint8)
        edge_clean = np.clip((cv2.dilate(cy_clean, k3) - cv2.erode(cy_clean, k3) - 0.12) / 0.25, 0.0, 1.0)
        flat_w = (1.0 - 0.75 * edge_clean) * (1.0 - hud_proxy)
        blk_proxy = np.clip((deg_err * 7.5) * flat_w, 0.0, 1.0).astype(np.float32)
        dark_w = np.clip((0.35 - cy_clean) / 0.28, 0.0, 1.0)
        dark_blk_proxy = np.clip(blk_proxy * (0.25 + 1.5 * dark_w) + (0.35 * dark_w if use_dark_band else 0.0), 0.0, 1.0).astype(np.float32)

    h_aux, w_aux = h_lr // 2, w_lr // 2
    aux = np.stack(
        [
            cv2.resize(blk_proxy, (w_aux, h_aux), interpolation=cv2.INTER_AREA),
            cv2.resize(dark_blk_proxy, (w_aux, h_aux), interpolation=cv2.INTER_AREA),
            cv2.resize(hud_proxy, (w_aux, h_aux), interpolation=cv2.INTER_AREA),
            cv2.resize(outline_proxy, (w_aux, h_aux), interpolation=cv2.INTER_AREA),
        ],
        axis=0,
    ).clip(0.0, 1.0)
    return lr_chw, aux, cut_prev, cut_next


def _estimate_fast_dis_flow_hr(prev_rgb: np.ndarray, curr_rgb: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """Fast CPU OpenCV DIS flow with natural cut/flashbang, photometric, & 22px-LR whip-pan guards."""
    h, w = curr_rgb.shape[:2]
    g_prev = cv2.cvtColor(prev_rgb, cv2.COLOR_RGB2GRAY)
    g_curr = cv2.cvtColor(curr_rgb, cv2.COLOR_RGB2GRAY)
    mean_jump = abs(float(g_curr.mean()) - float(g_prev.mean())) / 255.0
    h0 = cv2.calcHist([g_prev], [0], None, [32], [0, 256]).ravel()
    h1 = cv2.calcHist([g_curr], [0], None, [32], [0, 256]).ravel()
    h0 /= float(h0.sum()) + 1e-6
    h1 /= float(h1.sum()) + 1e-6
    bhatt = float(np.sqrt(max(0.0, 1.0 - float(np.sqrt(h0 * h1).sum()))))
    if mean_jump > 0.18 or bhatt > 0.36:
        return np.zeros((2, h, w), dtype=np.float32), np.zeros((1, h, w), dtype=np.float32)

    dis = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_ULTRAFAST)
    flow_c2p = dis.calc(g_curr, g_prev, None).astype(np.float32)
    flow_p2c = dis.calc(g_prev, g_curr, None).astype(np.float32)
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
    mx, my = xs + flow_c2p[..., 0], ys + flow_c2p[..., 1]
    in_bounds = (mx >= 0.0) & (mx <= w - 1.0) & (my >= 0.0) & (my <= h - 1.0)
    mx_c, my_c = np.clip(mx, 0.0, w - 1.0), np.clip(my, 0.0, h - 1.0)
    rev = cv2.remap(flow_p2c, mx_c, my_c, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    fb_err = np.linalg.norm(flow_c2p + rev, axis=-1)
    warped_prev = cv2.remap(prev_rgb, mx_c, my_c, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    photo_err = np.abs(curr_rgb.astype(np.float32) - warped_prev.astype(np.float32)).mean(axis=-1) / 255.0
    flow_mag = np.linalg.norm(flow_c2p, axis=-1)
    valid = (in_bounds & (fb_err < 2.0) & (photo_err < 0.055) & (flow_mag <= 44.0)).astype(np.float32)
    if float(valid.mean()) < 0.08:
        valid.fill(0.0)
    return np.transpose(flow_c2p, (2, 0, 1)), valid[None, :, :]


def _crop_real_shard_sample(
    sample: Dict[str, torch.Tensor],
    target_patch_lr: int,
    rng: random.Random,
) -> Dict[str, torch.Tensor]:
    """Proportional crop `(lr_7f -> patch_lr, gt/teacher/flow/valid -> 2*patch_lr, aux -> patch_lr//2)`."""
    lr = sample["lr_7f"]  # (7, 3, H_lr, W_lr)
    h_lr, w_lr = int(lr.shape[-2]), int(lr.shape[-1])
    if h_lr == target_patch_lr and w_lr == target_patch_lr:
        return sample
    if h_lr < target_patch_lr or w_lr < target_patch_lr:
        # Rare fallback if shard patch is smaller than requested target_patch_lr
        out = dict(sample)
        out["lr_7f"] = F.interpolate(lr, size=(target_patch_lr, target_patch_lr), mode="bilinear", align_corners=False)
        hr = target_patch_lr * 2
        for k in ("gt_3f", "teacher_3f"):
            out[k] = F.interpolate(sample[k], size=(hr, hr), mode="bilinear", align_corners=False)
        for k in ("flow_prev", "flow_next"):
            old_h, old_w = int(sample[k].shape[-2]), int(sample[k].shape[-1])
            fl = F.interpolate(sample[k].unsqueeze(0), size=(hr, hr), mode="bilinear", align_corners=False).squeeze(0)
            out[k] = torch.stack((fl[0] * (hr / max(old_w, 1)), fl[1] * (hr / max(old_h, 1))), dim=0)
        for k in ("valid_prev", "valid_next"):
            out[k] = F.interpolate(sample[k].unsqueeze(0), size=(hr, hr), mode="bilinear", align_corners=False).squeeze(0)
        out["aux_gt"] = F.interpolate(
            sample["aux_gt"].unsqueeze(0), size=(target_patch_lr // 2, target_patch_lr // 2), mode="bilinear", align_corners=False
        ).squeeze(0)
        return out

    # Align crop origin to even coordinates so H/2 aux_gt stays pixel-exact!
    max_y = max(0, (h_lr - target_patch_lr) // 2)
    max_x = max(0, (w_lr - target_patch_lr) // 2)
    y0_lr = rng.randint(0, max_y) * 2
    x0_lr = rng.randint(0, max_x) * 2
    y0_hr, x0_hr = y0_lr * 2, x0_lr * 2
    hr = target_patch_lr * 2
    y0_aux, x0_aux = y0_lr // 2, x0_lr // 2
    ha = target_patch_lr // 2

    return {
        "lr_7f": lr[:, :, y0_lr : y0_lr + target_patch_lr, x0_lr : x0_lr + target_patch_lr].contiguous(),
        "gt_3f": sample["gt_3f"][:, :, y0_hr : y0_hr + hr, x0_hr : x0_hr + hr].contiguous(),
        "teacher_3f": sample["teacher_3f"][:, :, y0_hr : y0_hr + hr, x0_hr : x0_hr + hr].contiguous(),
        "aux_gt": sample["aux_gt"][:, y0_aux : y0_aux + ha, x0_aux : x0_aux + ha].contiguous(),
        "flow_prev": sample["flow_prev"][:, y0_hr : y0_hr + hr, x0_hr : x0_hr + hr].contiguous(),
        "flow_next": sample["flow_next"][:, y0_hr : y0_hr + hr, x0_hr : x0_hr + hr].contiguous(),
        "valid_prev": sample["valid_prev"][:, y0_hr : y0_hr + hr, x0_hr : x0_hr + hr].contiguous(),
        "valid_next": sample["valid_next"][:, y0_hr : y0_hr + hr, x0_hr : x0_hr + hr].contiguous(),
        "is_real": sample["is_real"],
    }


# ---------------------------------------------------------------------------
# Datasets: Pre-Staged BT.709 GOP + Live Clip Dataset + Shard Dataset + Smoke
# ---------------------------------------------------------------------------


class LiveOverwatchClipDataset(Dataset):
    """High-throughput HD dataset supporting pre-staged BT.709/H.264 GOPs, live clips, & LRU real_shards.

    Implements:
      - Pre-staged exact `zscale` BT.709 GOPs + real `libx264`/`libx265` degraded mirrors (zero H100 seek stall!).
      - 80% OW2 / 20% OW1 weighted sampling from optional `--dataset-plan-json` + eval-clip hard exclusion.
      - `dt in {1, 2}` temporal stride invariance (70% 60fps / 30% 30fps; auto-doubled on >=100fps captures).
      - 5-zone stratified OW1+OW2 crops (12% center crosshair, 10% facecam, 22% killfeed, 20% bottom HUD,
        36% gameplay/dark-wall) with `hflip` disabled on HUD/killfeed/crosshair typography.
      - Stage-2-safe LRU-cached `real_shards` with proportional cropping to `self.patch_lr`.
    """

    def __init__(
        self,
        clips_dir: Optional[Path] = None,
        *,
        extra_clips_dirs: Sequence[Path] = (),
        prestage_gops_dir: Optional[Path] = None,
        dataset_plan_json: Optional[Path] = None,
        split: str = "train",
        patch_lr: int = 192,
        virtual_length: int = 24000,
        compute_flow: bool = False,
        real_distill_dir: Optional[Path] = None,
        real_distill_ratio: float = 0.15,
        clean_room_mit: bool = False,
        seed: int = 42,
    ) -> None:
        self.split = split
        self.patch_lr = patch_lr
        self.virtual_length = virtual_length
        self.compute_flow = compute_flow
        self.seed = seed
        self.clean_room_mit = clean_room_mit
        self.real_distill_ratio = 0.0 if clean_room_mit else real_distill_ratio

        # LRU cache for real distillation .pt shards (max 4 shards in RAM — fixes per-sample reload stall!)
        self.real_shards: List[Path] = []
        self._real_lru: "OrderedDict[Path, Dict[str, torch.Tensor]]" = OrderedDict()
        self._real_lru_max = 4
        if not clean_room_mit and real_distill_dir is not None and real_distill_dir.is_dir():
            self.real_shards = sorted(real_distill_dir.glob("*.pt"))

        # Load optional 80% OW2 / 20% OW1 clip weights from @dataset-curator plan JSON
        self.clip_weights_by_name: Dict[str, float] = {}
        if dataset_plan_json is not None and dataset_plan_json.is_file():
            try:
                plan = json.loads(dataset_plan_json.read_text(encoding="utf-8"))
                for item in plan.get("clips", plan.get("clean_gt_clips", [])):
                    nm = Path(str(item.get("filename", item.get("path", "")))).name.lower()
                    if nm:
                        era = str(item.get("era", item.get("game", "ow2"))).lower()
                        w = float(item.get("sampling_weight", 4.0 if "ow2" in era else 1.0))
                        self.clip_weights_by_name[nm] = max(0.1, w)
            except Exception:
                pass

        # Mode A: Fast pre-staged zscale BT.709 + real libx264/libx265 GOP cache on NVMe
        # Supports BOTH `v4_twitch_codec_degrader.py` (`manifest.json`) AND built-in `gops_manifest.json`!
        self.gops: List[Dict[str, Any]] = []
        self.gops_dir: Optional[Path] = None
        if prestage_gops_dir is not None:
            m_path = prestage_gops_dir / "manifest.json"
            if not m_path.is_file():
                m_path = prestage_gops_dir / "gops_manifest.json"
            if m_path.is_file():
                m = json.loads(m_path.read_text(encoding="utf-8"))
                raw_entries = m.get("entries", m.get("gops", []))
                norm_g: List[Dict[str, Any]] = []
                for g in raw_entries:
                    gt_sh = g.get("gt_shape")
                    gh = int(gt_sh[1]) if gt_sh else int(g.get("height", 0))
                    gw = int(gt_sh[2]) if gt_sh else int(g.get("width", 0))
                    if gh < patch_lr * 2 or gw < patch_lr * 2:
                        continue
                    src_nm = str(g.get("source_clip", g.get("source", "")))
                    g_split = g.get("split", "val" if (src_nm.lower().startswith("val_")) else "train")
                    norm_g.append({
                        "gt_npy": g["gt_npy"],
                        "deg_npy": g.get("lr_npy", g.get("deg_npy")),
                        "split": g_split,
                        "height": gh,
                        "width": gw,
                    })
                sel_g = [g for g in norm_g if g["split"] == split]
                if norm_g and not sel_g:
                    raise ValueError(f"Missing {split} GOPs. Use separate training and val_ clips.")
                if sel_g:
                    self.gops = sel_g
                    self.gops_dir = prestage_gops_dir

        # Mode B: Direct video files (supports multiple directories: staged 31 clips + curated OW2/OW1 clean GT)
        self.clips: List[Tuple[Path, int, int, int, float]] = []
        self.clip_sample_weights: List[float] = []
        if not self.gops:
            dirs = [d for d in ([clips_dir] if clips_dir else []) + list(extra_clips_dirs) if d is not None and d.is_dir()]
            exts = {".mp4", ".mkv", ".mov", ".avi", ".webm"}
            all_videos = sorted(
                p for d in dirs for p in d.rglob("*")
                if p.is_file() and p.suffix.lower() in exts
                and not any(tok in p.name.lower() for tok in EVAL_EXCLUSION_TOKENS)
            )
            if not all_videos:
                raise FileNotFoundError(f"No eligible clean videos found under {dirs}")

            val_videos = [p for p in all_videos if p.name.lower().startswith("val_")]
            if not val_videos:
                val_videos = all_videos[-2:] if len(all_videos) >= 4 else all_videos[-1:]
            train_videos = [p for p in all_videos if p not in set(val_videos)]
            if not train_videos:
                raise ValueError("Provide separate training and val_ clips.")
            selected = train_videos if split == "train" else val_videos

            for vp in selected:
                w, h, nf, fps = _ffprobe_video_meta(vp)
                if nf >= 14 and w >= patch_lr * 2 and h >= patch_lr * 2:
                    self.clips.append((vp, nf, w, h, fps))
                    self.clip_sample_weights.append(self.clip_weights_by_name.get(vp.name.lower(), 1.0))
            if not self.clips:
                raise RuntimeError(f"No readable >=14f HD clips matching patch_lr={patch_lr} in {dirs}")

    def __len__(self) -> int:
        return self.virtual_length

    def _load_real_shard_lru(self, sp: Path) -> Dict[str, torch.Tensor]:
        if sp in self._real_lru:
            self._real_lru.move_to_end(sp)
            return self._real_lru[sp]
        d = torch.load(str(sp), map_location="cpu", weights_only=True)
        self._real_lru[sp] = d
        while len(self._real_lru) > self._real_lru_max:
            self._real_lru.popitem(last=False)
        return d

    def _pick_stratified_crop_origin(self, fh: int, fw: int, h_hr: int, w_hr: int, rng: random.Random) -> Tuple[int, int, str]:
        """5-zone OW1+OW2 stratified crop sampler: crosshair, facecam, killfeed, bottom-HUD, gameplay."""
        if fw <= w_hr or fh <= h_hr:
            return 0, 0, "gameplay"
        r = rng.random()
        if r < 0.12:
            # 12% Exact center crosshair / reticle / hitmarker zone
            cx0 = max(0, min(fw - w_hr, fw // 2 - w_hr // 2 + rng.randint(-24, 24)))
            cy0 = max(0, min(fh - h_hr, fh // 2 - h_hr // 2 + rng.randint(-24, 24)))
            return (cy0 & ~1), (cx0 & ~1), "crosshair"
        if r < 0.22:
            # 10% Left or right streamer facecam zone
            if rng.random() < 0.75:
                x0 = rng.randint(0, max(0, min(fw - w_hr, int(fw * 0.28))))
            else:
                x0 = rng.randint(max(0, int(fw * 0.65)), fw - w_hr)
            y0 = rng.randint(0, max(0, min(fh - h_hr, int(fh * 0.65))))
            return (y0 & ~1), (x0 & ~1), "facecam"
        if r < 0.44:
            # 22% Top-right OW1+OW2 killfeed zone
            x0 = rng.randint(max(0, int(fw * 0.55)), fw - w_hr)
            y0 = rng.randint(0, max(0, min(fh - h_hr, int(fh * 0.34))))
            return (y0 & ~1), (x0 & ~1), "killfeed"
        if r < 0.64:
            # 20% Bottom OW1+OW2 HUD (HP/portrait, ult ring, abilities/ammo)
            x0 = rng.randint(0, fw - w_hr)
            y0 = rng.randint(max(0, int(fh * 0.64)), fh - h_hr)
            return (y0 & ~1), (x0 & ~1), "bottom_hud"
        # 36% Full-frame gameplay / dark walls / VFX combat
        return (rng.randint(0, fh - h_hr) & ~1), (rng.randint(0, fw - w_hr) & ~1), "gameplay"

    def _read_7_frames_from_video(
        self, vp: Path, nf: int, fps: float, h_hr: int, w_hr: int, rng: random.Random
    ) -> Tuple[np.ndarray, str]:
        # Temporal stride invariance: 70% 60fps (dt=1) / 30% 30fps (dt=2), scaled for >=100fps!
        base_dt = 2 if fps >= 100.0 else 1
        dt = base_dt * (2 if (self.split == "train" and rng.random() < 0.30) else 1)
        span = 6 * dt + 1
        if nf < span:
            dt = 1
            span = min(nf, 7)
        start_f = rng.randint(0, max(0, nf - span))

        cap = cv2.VideoCapture(str(vp))
        cap.set(cv2.CAP_PROP_POS_FRAMES, float(start_f))
        frames: List[np.ndarray] = []
        for k in range(6 * dt + 1):
            ok, bgr = cap.read()
            if k % dt == 0:
                if ok and bgr is not None:
                    frames.append(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
                elif frames:
                    frames.append(frames[-1].copy())
                else:
                    frames.append(np.zeros((h_hr, w_hr, 3), dtype=np.uint8))
        cap.release()
        while len(frames) < 7:
            frames.append(frames[-1].copy())

        fh, fw = frames[0].shape[:2]
        y0, x0, zone = self._pick_stratified_crop_origin(fh, fw, h_hr, w_hr, rng)
        crops = [f[y0 : y0 + h_hr, x0 : x0 + w_hr] for f in frames[:7]]
        # Restrict random horizontal flip strictly to non-HUD gameplay/facecam crops (never mirror text backwards!)
        if self.split == "train" and zone in ("gameplay", "facecam") and rng.random() < 0.5:
            crops = [np.ascontiguousarray(c[:, ::-1]) for c in crops]
        return np.stack(crops, axis=0), zone

    def _read_7_frames_from_gop(
        self, g: Dict[str, Any], h_hr: int, w_hr: int, rng: random.Random
    ) -> Tuple[np.ndarray, Optional[np.ndarray], str]:
        assert self.gops_dir is not None
        gt_mm = np.load(str(self.gops_dir / g["gt_npy"]), mmap_mode="r")
        t_tot, fh, fw, _ = gt_mm.shape
        dt = 2 if (self.split == "train" and t_tot >= 13 and rng.random() < 0.30) else 1
        start = rng.randint(0, max(0, t_tot - (6 * dt + 1)))
        idxs = [min(t_tot - 1, start + k * dt) for k in range(7)]

        y0, x0, zone = self._pick_stratified_crop_origin(fh, fw, h_hr, w_hr, rng)
        do_flip = self.split == "train" and zone in ("gameplay", "facecam") and (rng.random() < 0.5)
        gt_7f = np.stack([np.array(gt_mm[i, y0 : y0 + h_hr, x0 : x0 + w_hr]) for i in idxs], axis=0)
        if do_flip:
            gt_7f = np.ascontiguousarray(gt_7f[:, :, ::-1, :])

        # Use authentic pre-encoded libx264/libx265 degraded GOP 55% of the time when available!
        deg_lr_7f = None
        if g.get("deg_npy") and (self.split != "train" or rng.random() < 0.55):
            deg_mm = np.load(str(self.gops_dir / g["deg_npy"]), mmap_mode="r")
            y0_lr, x0_lr = y0 // 2, x0 // 2
            h_lr, w_lr = h_hr // 2, w_hr // 2
            if deg_mm.shape[1] >= y0_lr + h_lr and deg_mm.shape[2] >= x0_lr + w_lr:
                deg_lr_7f = np.stack([np.array(deg_mm[i, y0_lr : y0_lr + h_lr, x0_lr : x0_lr + w_lr]) for i in idxs], axis=0)
                if do_flip:
                    deg_lr_7f = np.ascontiguousarray(deg_lr_7f[:, :, ::-1, :])
        return gt_7f, deg_lr_7f, zone

    def __getitem__(self, idx: int) -> Dict[str, Any]:
        rng = random.Random(self.seed + idx if self.split != "train" else None)

        # Optional offline-cached OW-Synth v3-HD real-clip distillation sample (Stage-2-safe crop + LRU!)
        if self.real_shards and rng.random() < self.real_distill_ratio:
            sp = rng.choice(self.real_shards)
            d = self._load_real_shard_lru(sp)
            n = int(d["lr_7f"].shape[0])
            li = rng.randint(0, n - 1)

            def to_f(t: torch.Tensor) -> torch.Tensor:
                return t.float() / 255.0 if t.dtype == torch.uint8 else t.float()

            raw_sample = {
                "lr_7f": to_f(d["lr_7f"][li]),
                "gt_3f": to_f(d["teacher_3f"][li]),
                "teacher_3f": to_f(d["teacher_3f"][li]),
                "aux_gt": to_f(d["aux_gt"][li]),
                "flow_prev": d["flow_prev"][li].float(),
                "flow_next": d["flow_next"][li].float(),
                "valid_prev": to_f(d["valid_prev"][li]),
                "valid_next": to_f(d["valid_next"][li]),
                "is_real": torch.tensor(1, dtype=torch.long),
            }
            return _crop_real_shard_sample(raw_sample, self.patch_lr, rng)

        h_hr = w_hr = self.patch_lr * 2
        h_lr = w_lr = self.patch_lr
        deg_lr_7f: Optional[np.ndarray] = None

        if self.gops:
            g = self.gops[idx % len(self.gops)] if self.split != "train" else rng.choice(self.gops)
            gt_7f_u8, deg_lr_7f, zone = self._read_7_frames_from_gop(g, h_hr, w_hr, rng)
        else:
            if self.split != "train":
                vp, nf, _, _, fps = self.clips[idx % len(self.clips)]
            else:
                vp, nf, _, _, fps = rng.choices(self.clips, weights=self.clip_sample_weights, k=1)[0]
            gt_7f_u8, zone = self._read_7_frames_from_video(vp, nf, fps, h_hr, w_hr, rng)

        is_hud_zone = zone in ("killfeed", "bottom_hud", "crosshair")
        if deg_lr_7f is not None:
            # Real libx264/libx265 pre-encoded GOP path!
            hud_p, out_p, cy_c = compute_semantic_hud_outline_proxies(gt_7f_u8, h_lr, w_lr, is_hud_zone_crop=is_hud_zone)
            c_lr_clean = cv2.resize(gt_7f_u8[3], (w_lr, h_lr), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0
            lr_arr = deg_lr_7f.astype(np.float32) / 255.0
            cut_prev = False
            cut_next = False
            if self.split == "train" and rng.random() < 0.08:
                if rng.random() < 0.5:
                    cut_prev = True
                    for k in (0, 1, 2):
                        lr_arr[k] = np.clip(np.roll(lr_arr[3], shift=rng.randint(14, 28), axis=1) * 0.7, 0.0, 1.0)
                else:
                    cut_next = True
                    for k in (4, 5, 6):
                        lr_arr[k] = np.clip(np.roll(lr_arr[3], shift=-rng.randint(14, 28), axis=1) * 0.7, 0.0, 1.0)
            lr_7f_chw = np.transpose(lr_arr, (0, 3, 1, 2)).copy()
            deg_err = np.abs(lr_arr[3] - c_lr_clean).mean(axis=-1)
            blk_p = np.clip(deg_err * 7.5 * (1.0 - hud_p), 0.0, 1.0).astype(np.float32)
            dark_w = np.clip((0.35 - cy_c) / 0.28, 0.0, 1.0)
            dark_p = np.clip(blk_p * (0.25 + 1.5 * dark_w), 0.0, 1.0).astype(np.float32)
            ha = h_lr // 2
            aux_gt = np.stack([
                cv2.resize(blk_p, (ha, ha), interpolation=cv2.INTER_AREA),
                cv2.resize(dark_p, (ha, ha), interpolation=cv2.INTER_AREA),
                cv2.resize(hud_p, (ha, ha), interpolation=cv2.INTER_AREA),
                cv2.resize(out_p, (ha, ha), interpolation=cv2.INTER_AREA),
            ], axis=0).clip(0.0, 1.0)
        else:
            lr_7f_chw, aux_gt, cut_prev, cut_next = degrade_overwatch_7f_on_the_fly(
                gt_7f_u8,
                rng,
                is_hud_zone_crop=is_hud_zone,
                force_seed=(self.seed + idx if self.split != "train" else None),
            )

        gt_3f_u8 = gt_7f_u8[2:5]
        gt_3f = np.transpose(gt_3f_u8.astype(np.float32) / 255.0, (0, 3, 1, 2)).copy()

        if self.compute_flow:
            fp, vp_m = _estimate_fast_dis_flow_hr(gt_3f_u8[0], gt_3f_u8[1])
            fn, vn_m = _estimate_fast_dis_flow_hr(gt_3f_u8[2], gt_3f_u8[1])
            if cut_prev:
                vp_m[...] = 0.0
            if cut_next:
                vn_m[...] = 0.0
        else:
            fp = np.zeros((2, h_hr, w_hr), dtype=np.float32)
            fn = np.zeros((2, h_hr, w_hr), dtype=np.float32)
            vp_m = np.zeros((1, h_hr, w_hr), dtype=np.float32) if cut_prev else np.ones((1, h_hr, w_hr), dtype=np.float32)
            vn_m = np.zeros((1, h_hr, w_hr), dtype=np.float32) if cut_next else np.ones((1, h_hr, w_hr), dtype=np.float32)

        return {
            "lr_7f": torch.from_numpy(lr_7f_chw),
            "gt_3f": torch.from_numpy(gt_3f),
            "teacher_3f": torch.from_numpy(gt_3f),
            "aux_gt": torch.from_numpy(aux_gt),
            "flow_prev": torch.from_numpy(fp),
            "flow_next": torch.from_numpy(fn),
            "valid_prev": torch.from_numpy(vp_m),
            "valid_next": torch.from_numpy(vn_m),
            "is_real": torch.tensor(0, dtype=torch.long),
        }


class SyntheticV4MicroClipDataset(Dataset):
    """Deterministic synthetic 7-frame micro-clip dataset for CPU smoke & CI testing."""

    def __init__(self, num_samples: int = 8, patch_lr: int = 32, include_real_ratio: float = 0.25) -> None:
        self.num_samples = num_samples
        self.patch_lr = patch_lr
        self.include_real_ratio = include_real_ratio

    def __len__(self) -> int:
        return self.num_samples

    def __getitem__(self, idx: int) -> Dict[str, Any]:
        g = torch.Generator().manual_seed(1000 + idx)
        h_lr, w_lr = self.patch_lr, self.patch_lr
        h_hr, w_hr = h_lr * 2, w_lr * 2

        gt_seq = torch.zeros((7, 3, h_hr, w_hr), dtype=torch.float32)
        bg = torch.rand((1, 3, 1, 1), generator=g) * 0.25 + 0.05
        gt_seq[:] = bg
        for t in range(7):
            cx = 8 + t * 2
            gt_seq[t, 0, 10:26, cx : cx + 10] = 0.85
            gt_seq[t, :, 2:6, w_hr - 18 : w_hr - 2] = 0.92

        gt_7f_u8 = np.clip(np.rint(gt_seq.permute(0, 2, 3, 1).numpy() * 255.0), 0, 255).astype(np.uint8)
        lr_chw, aux_gt, cut_p, cut_n = degrade_overwatch_7f_on_the_fly(
            gt_7f_u8, random.Random(2000 + idx), is_hud_zone_crop=True, force_seed=2000 + idx
        )

        teacher_3f = (gt_seq[2:5] + torch.randn((3, 3, h_hr, w_hr), generator=g) * 0.005).clamp(0.0, 1.0)
        is_real = 1 if (idx % max(1, int(round(1.0 / max(self.include_real_ratio, 1e-3)))) == 0) else 0

        flow_prev = torch.zeros((2, h_hr, w_hr), dtype=torch.float32)
        flow_prev[0] = -2.0
        flow_next = torch.zeros((2, h_hr, w_hr), dtype=torch.float32)
        flow_next[0] = 2.0
        valid_p = torch.zeros((1, h_hr, w_hr), dtype=torch.float32) if cut_p else torch.ones((1, h_hr, w_hr), dtype=torch.float32)
        valid_n = torch.zeros((1, h_hr, w_hr), dtype=torch.float32) if cut_n else torch.ones((1, h_hr, w_hr), dtype=torch.float32)

        return {
            "lr_7f": torch.from_numpy(lr_chw),
            "gt_3f": gt_seq[2:5],
            "teacher_3f": teacher_3f,
            "aux_gt": torch.from_numpy(aux_gt),
            "flow_prev": flow_prev,
            "flow_next": flow_next,
            "valid_prev": valid_p,
            "valid_next": valid_n,
            "is_real": torch.tensor(is_real, dtype=torch.long),
        }


class PTShardV4Dataset(Dataset):
    """Production loader for pre-sharded `.pt` 7-frame Overwatch/Facecam/Real micro-clip packs."""

    def __init__(self, manifest_path: Path, split: str = "train", clean_room_mit: bool = False, patch_lr: Optional[int] = None) -> None:
        meta = json.loads(manifest_path.read_text(encoding="utf-8"))
        entries = [e for e in meta.get("shards", []) if e.get("split", "train") == split]
        if clean_room_mit:
            entries = [e for e in entries if not e.get("is_real_distill", False)]
        if not entries:
            raise ValueError(f"No shards found for split={split!r} in {manifest_path}")
        self.base_dir = manifest_path.parent
        self.entries = entries
        self.patch_lr = patch_lr
        self._index: List[Tuple[int, int]] = []
        for s_idx, e in enumerate(entries):
            for local_i in range(int(e["count"])):
                self._index.append((s_idx, local_i))
        self._cache_idx: int = -1
        self._cache_data: Optional[Dict[str, torch.Tensor]] = None

    def __len__(self) -> int:
        return len(self._index)

    def _load_shard(self, s_idx: int) -> Dict[str, torch.Tensor]:
        if self._cache_idx != s_idx or self._cache_data is None:
            p = self.base_dir / self.entries[s_idx]["file"]
            self._cache_data = torch.load(str(p), map_location="cpu", weights_only=True)
            self._cache_idx = s_idx
        return self._cache_data

    def __getitem__(self, idx: int) -> Dict[str, Any]:
        s_idx, local_i = self._index[idx]
        d = self._load_shard(s_idx)

        def to_f01(t: torch.Tensor) -> torch.Tensor:
            return t.float() / 255.0 if t.dtype == torch.uint8 else t.float()

        sample = {
            "lr_7f": to_f01(d["lr_7f"][local_i]),
            "gt_3f": to_f01(d["gt_3f"][local_i]),
            "teacher_3f": to_f01(d["teacher_3f"][local_i]) if "teacher_3f" in d else to_f01(d["gt_3f"][local_i]),
            "aux_gt": to_f01(d["aux_gt"][local_i]),
            "flow_prev": d["flow_prev"][local_i].float(),
            "flow_next": d["flow_next"][local_i].float(),
            "valid_prev": to_f01(d["valid_prev"][local_i]),
            "valid_next": to_f01(d["valid_next"][local_i]),
            "is_real": torch.tensor(int(d["is_real"][local_i]) if "is_real" in d else 0, dtype=torch.long),
        }
        if self.patch_lr is not None:
            return _crop_real_shard_sample(sample, self.patch_lr, random.Random())
        return sample


# ---------------------------------------------------------------------------
# EMA, Validation Telemetry (incl. DC Drift + Neon-Purple Probe B), Sync
# ---------------------------------------------------------------------------


class ModelEMA:
    """Exponential Moving Average tracker."""

    def __init__(self, model: nn.Module, decay: float = 0.9995) -> None:
        self.decay = decay
        raw = model.module if isinstance(model, DDP) else model
        raw = getattr(raw, "_orig_mod", raw)
        self.ema = copy.deepcopy(raw).eval()
        for p in self.ema.parameters():
            p.requires_grad_(False)

    @torch.no_grad()
    def update(self, model: nn.Module) -> None:
        src = model.module if isinstance(model, DDP) else model
        src = getattr(src, "_orig_mod", src)
        for ema_p, p in zip(self.ema.parameters(), src.parameters()):
            ema_p.data.mul_(self.decay).add_(p.data.to(ema_p.dtype), alpha=1.0 - self.decay)
        for ema_b, b in zip(self.ema.buffers(), src.buffers()):
            ema_b.data.copy_(b.data)


def cosine_lr(step: int, total_steps: int, lr_start: float, lr_end: float, warmup: int = 1000) -> float:
    if warmup > 0 and step < warmup:
        return lr_start * float(step + 1) / float(warmup)
    prog = min(1.0, max(0.0, float(step - warmup) / float(max(1, total_steps - warmup))))
    return lr_end + 0.5 * (lr_start - lr_end) * (1.0 + math.cos(math.pi * prog))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _unwrap_model(model: nn.Module) -> OWVSRStudentV4:
    m = model.module if isinstance(model, DDP) else model
    return getattr(m, "_orig_mod", m)


def save_atomic_checkpoint(
    path: Path,
    model: nn.Module,
    ema: ModelEMA,
    optimizer: torch.optim.Optimizer,
    step: int,
    stage: int,
    best_psnr: float = -1.0,
    extra: Optional[Dict[str, Any]] = None,
) -> str:
    """Atomic full resumable checkpoint save returning SHA-256 hex digest."""
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = _unwrap_model(model)
    payload = {
        "schema_version": "owvsr_v4.2",
        "config": raw.cfg.to_dict(),
        "step": step,
        "stage": stage,
        "best_psnr": float(best_psnr),
        "model_state_dict": raw.state_dict(),
        "ema_state_dict": ema.ema.state_dict(),
        "optimizer_state_dict": optimizer.state_dict(),
        "extra": extra or {},
    }
    tmp = path.with_suffix(path.suffix + ".tmp")
    torch.save(payload, str(tmp))
    os.replace(str(tmp), str(path))
    return sha256_file(path)


def save_ema_inference_weights(path: Path, ema: ModelEMA, step: int, val_metrics: Dict[str, float]) -> str:
    """Save compact inference-only EMA weights (~51 MB FP16 for ultra_25m)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = _unwrap_model(ema.ema)
    sd_fp16 = {k: v.detach().cpu().half() for k, v in raw.state_dict().items()}
    payload = {
        "schema_version": "owvsr_v4.2_ema",
        "config": raw.cfg.to_dict(),
        "step": step,
        "val_metrics": val_metrics,
        "ema_state_dict": sd_fp16,
    }
    tmp = path.with_suffix(path.suffix + ".tmp")
    torch.save(payload, str(tmp))
    os.replace(str(tmp), str(path))
    return sha256_file(path)


def load_checkpoint(
    path: Path,
    model: nn.Module,
    ema: Optional[ModelEMA] = None,
    optimizer: Optional[torch.optim.Optimizer] = None,
) -> Tuple[int, int, float]:
    ckpt = torch.load(str(path), map_location="cpu", weights_only=True)
    raw = _unwrap_model(model)
    raw.load_state_dict(ckpt["model_state_dict"], strict=True)
    if ema is not None and "ema_state_dict" in ckpt:
        _unwrap_model(ema.ema).load_state_dict(ckpt["ema_state_dict"], strict=True)
    if optimizer is not None and "optimizer_state_dict" in ckpt:
        optimizer.load_state_dict(ckpt["optimizer_state_dict"])
    best_psnr = float(ckpt.get("best_psnr", ckpt.get("extra", {}).get("best_val_psnr", -1.0)))
    return int(ckpt.get("step", 0)), int(ckpt.get("stage", 1)), best_psnr


def save_400pct_preview_png(
    out_path: Path,
    src_2x: torch.Tensor,
    pred: torch.Tensor,
    gt: torch.Tensor,
    step: int,
    psnr_db: float,
) -> None:
    """Write a crisp 400% zoomed side-by-side comparison PNG (`Source 2x | OWVSR-v4 | GT`)."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    panels = []
    h, w = pred.shape[-2], pred.shape[-1]
    cw, ch = min(96, w), min(96, h)
    y0, x0 = (h - ch) // 2, (w - cw) // 2
    specs = [
        ("Source 2x (Degraded)", src_2x),
        (f"OWVSR-v4 step={step} ({psnr_db:.2f}dB)", pred),
        ("Clean HD Ground Truth", gt),
    ]
    for title, t in specs:
        crop = t[0, :, y0 : y0 + ch, x0 : x0 + cw].detach().float().clamp(0.0, 1.0).permute(1, 2, 0).cpu().numpy()
        u8 = np.clip(np.rint(crop * 255.0), 0, 255).astype(np.uint8)
        zoomed = cv2.resize(u8, (cw * 4, ch * 4), interpolation=cv2.INTER_NEAREST)
        canvas = np.zeros((zoomed.shape[0] + 32, zoomed.shape[1], 3), dtype=np.uint8)
        canvas[:32] = (20, 22, 28)
        canvas[32:] = zoomed
        cv2.putText(canvas, title, (8, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (238, 242, 248), 1, cv2.LINE_AA)
        panels.append(canvas)
    sep = np.full((panels[0].shape[0], 4, 3), 70, dtype=np.uint8)
    strip = np.concatenate([panels[0], sep, panels[1], sep, panels[2]], axis=1)
    tmp = out_path.with_suffix(".tmp.png")
    cv2.imwrite(str(tmp), cv2.cvtColor(strip, cv2.COLOR_RGB2BGR))
    os.replace(str(tmp), str(out_path))


@torch.no_grad()
def evaluate_validation(
    ema_model: nn.Module,
    val_loader: DataLoader,
    device: torch.device,
    *,
    max_batches: int = 8,
    preview_path: Optional[Path] = None,
    step: int = 0,
) -> Dict[str, float]:
    """Evaluate held-out PSNR, Source PSNR gain, HUD MAE, Halo, Y/C DC drift, & flat neon-purple OOD probe."""
    ema_model.eval()
    psnrs, src_psnrs, hud_maes, halos, dy_list, dc_list = [], [], [], [], [], []
    saved_preview = False
    amp_ctx = torch.amp.autocast("cuda", dtype=torch.bfloat16) if device.type == "cuda" else nullcontext()

    for b_idx, batch in enumerate(val_loader):
        if b_idx >= max_batches:
            break
        lr_7f = batch["lr_7f"].to(device)
        gt_c = batch["gt_3f"][:, 1].to(device)
        aux_gt = batch["aux_gt"].to(device)
        b, _, _, h, w = lr_7f.shape
        x5 = lr_7f[:, 1:6].reshape(b, 15, h, w)
        src_2x = F.interpolate(lr_7f[:, 3], size=(h * 2, w * 2), mode="bicubic", align_corners=False).clamp(0.0, 1.0)
        with amp_ctx:
            pred = ema_model(x5, return_aux=False)

        p_f, g_f, s_f = pred.float(), gt_c.float(), src_2x.float()
        mse = (p_f - g_f).pow(2).mean().clamp_min(1e-10)
        s_mse = (s_f - g_f).pow(2).mean().clamp_min(1e-10)
        psnr_val = float(-10.0 * torch.log10(mse))
        psnrs.append(psnr_val)
        src_psnrs.append(float(-10.0 * torch.log10(s_mse)))

        m_hud = F.interpolate(aux_gt[:, 2:3].float(), size=(h * 2, w * 2), mode="bilinear", align_corners=False)
        hud_maes.append(float((m_hud * (p_f - g_f).abs()).mean() / (m_hud.mean() + 1e-4)))

        p_ycc = rgb_to_ycbcr_bt709(p_f)
        g_ycc = rgb_to_ycbcr_bt709(g_f)
        py, gy = p_ycc[:, 0:1], g_ycc[:, 0:1]
        lo5 = -F.max_pool2d(-gy, 5, 1, 2)
        hi5 = F.max_pool2d(gy, 5, 1, 2)
        halos.append(float((F.relu(py - hi5) + F.relu(lo5 - py)).mean()))
        dy_list.append(float((py.mean(dim=(2, 3)) - gy.mean(dim=(2, 3))).mean() * 255.0))
        dc_list.append(float((p_ycc[:, 1:3].mean(dim=(2, 3)) - g_ycc[:, 1:3].mean(dim=(2, 3))).abs().mean() * 255.0))

        if preview_path is not None and not saved_preview:
            save_400pct_preview_png(preview_path, s_f, p_f, g_f, step=step, psnr_db=psnr_val)
            saved_preview = True

    # Flat neon-purple VFX OOD validation check (guards against Restormer Probe B -54.3/255 collapse!)
    p_vec = torch.tensor([0.68, 0.22, 0.92], device=device, dtype=torch.float32).view(1, 3, 1, 1)
    p_lr = p_vec.expand(1, 3, 64, 64).repeat(1, 5, 1, 1)
    p_hr = p_vec.expand(1, 3, 128, 128)
    with amp_ctx:
        p_out = ema_model(p_lr, return_aux=False).float()
    purple_dy = float((rgb_to_ycbcr_bt709(p_out)[:, 0] - rgb_to_ycbcr_bt709(p_hr)[:, 0]).abs().mean() * 255.0)

    mean_psnr = float(np.mean(psnrs)) if psnrs else 0.0
    mean_src = float(np.mean(src_psnrs)) if src_psnrs else 0.0
    return {
        "val_psnr": round(mean_psnr, 4),
        "val_src_psnr": round(mean_src, 4),
        "val_psnr_gain": round(mean_psnr - mean_src, 4),
        "val_hud_mae": round(float(np.mean(hud_maes)) if hud_maes else 0.0, 5),
        "val_halo": round(float(np.mean(halos)) if halos else 0.0, 6),
        "val_luma_drift_255": round(float(np.mean(dy_list)) if dy_list else 0.0, 4),
        "val_chroma_drift_255": round(float(np.mean(dc_list)) if dc_list else 0.0, 4),
        "val_purple_vfx_dy": round(purple_dy, 4),
    }


def write_atomic_json(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    os.replace(str(tmp), str(path))


def sync_file_to_drive(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(dst.suffix + ".tmp")
    shutil.copy2(str(src), str(tmp))
    os.replace(str(tmp), str(dst))


# ---------------------------------------------------------------------------
# Core Training Step & 3-Stage 120k Headless Curriculum
# ---------------------------------------------------------------------------


def _build_gpu_deg_estimator(device: torch.device) -> Optional[nn.Module]:
    """Instantiate fast batched V4AuxGTGenerator (<0.4 ms/batch) or OverwatchDegradationEstimator fallback."""
    try:
        from v4_aux_gt_gpu import V4AuxGTConfig, V4AuxGTGenerator

        gen = V4AuxGTGenerator(V4AuxGTConfig(use_cuda_graph=(device.type == "cuda"))).to(device).eval()
        for p in gen.parameters():
            p.requires_grad_(False)
        return gen
    except Exception:
        pass
    try:
        from ow_denoise.perception.degradation import DegradationConfig, OverwatchDegradationEstimator

        est = OverwatchDegradationEstimator(DegradationConfig(use_cuda_graph=False)).to(device).eval()
        for p in est.parameters():
            p.requires_grad_(False)
        return est
    except Exception:
        return None


def train_step(
    model: nn.Module,
    criterion: V4DistillationCriterion,
    batch: Dict[str, torch.Tensor],
    *,
    device: torch.device,
    use_bf16: bool,
    stage: int,
    teacher_hint_weight: float,
    real_distill_weight: float,
    clean_room_mit: bool,
    aux_teacher_mix: float = 0.0,
    deg_estimator: Optional[nn.Module] = None,
) -> Tuple[torch.Tensor, Dict[str, float]]:
    """Execute one Stage-1 (spatial) or Stage-2/3 (3-frame temporal rollout) forward loss.

    Fixes:
      - Batch-fraction real/GT weighting `(n_gt/b)*l_gt + (n_real/b)*l_real`.
      - Optional GPU-calibrated `OverwatchDegradationEstimator` for `aux_gt[:, 0:2]`.
      - Optional `aux_teacher_mix` warmup decay for first 2k steps.
    """
    lr_7f = batch["lr_7f"].to(device, non_blocking=True)
    gt_3f = batch["gt_3f"].to(device, non_blocking=True)
    teacher_3f = batch["teacher_3f"].to(device, non_blocking=True)
    aux_gt = batch["aux_gt"].to(device, non_blocking=True)
    is_real = batch["is_real"].to(device, non_blocking=True)

    b, _, _, h, w = lr_7f.shape

    # Replace noisy CPU fallback aux_gt with calibrated GPU V4AuxGTGenerator (<0.4 ms/batch!) or OverwatchDegradationEstimator
    if deg_estimator is not None:
        with torch.no_grad():
            if deg_estimator.__class__.__name__ == "V4AuxGTGenerator":
                aux_gt = deg_estimator(lr_7f.float(), base_aux_gt=aux_gt.float()).to(aux_gt.dtype)
            else:
                dmaps = deg_estimator(lr_7f[:, 3].float(), lr_7f[:, 2].float(), lr_7f[:, 4].float())
                blk = dmaps["blockiness_map"].float()
                band = dmaps["dark_banding_map"].float()
                y_lr = rgb_to_ycbcr_bt709(lr_7f[:, 3].float())[:, 0:1]
                dark_w = ((0.35 - y_lr) / 0.28).clamp(0.0, 1.0)
                dark_blk = torch.maximum(band, (blk * (0.35 + 1.4 * dark_w)).clamp(0.0, 1.0))
                deg_2ch = F.interpolate(
                    torch.cat([blk, dark_blk], dim=1),
                    size=aux_gt.shape[-2:],
                    mode="area",
                ).clamp(0.0, 1.0)
                aux_gt = torch.cat([deg_2ch.to(aux_gt.dtype), aux_gt[:, 2:4]], dim=1)

    amp_ctx = torch.amp.autocast("cuda", dtype=torch.bfloat16) if (use_bf16 and device.type == "cuda") else nullcontext()

    with amp_ctx:
        x5_c = lr_7f[:, 1:6].reshape(b, 15, h, w)
        if aux_teacher_mix > 0.0:
            aux_mix_arg: Any = torch.tensor(float(aux_teacher_mix), device=device, dtype=torch.float32)
            pred_c, aux_c = model(x5_c, return_aux=True, aux_gt=aux_gt, aux_teacher_mix=aux_mix_arg)
        else:
            pred_c, aux_c = model(x5_c, return_aux=True, aux_gt=None, aux_teacher_mix=0.0)

        gt_mask = (is_real == 0) | clean_room_mit
        real_mask = (is_real == 1) & (not clean_room_mit)
        n_gt = int(gt_mask.sum().item())
        n_real = int(real_mask.sum().item())

        total_loss = pred_c.new_zeros(())
        logs: Dict[str, float] = {}

        if n_gt > 0:
            t_arg = None if clean_room_mit else teacher_3f[gt_mask, 1]
            l_gt, gt_logs = criterion.spatial_gt_loss(
                pred_c[gt_mask],
                gt_3f[gt_mask, 1],
                aux_c[gt_mask],
                aux_gt[gt_mask],
                teacher=t_arg,
                teacher_hint_weight=0.0 if clean_room_mit else teacher_hint_weight,
                enable_lpips=(stage >= 2),
            )
            total_loss = total_loss + (float(n_gt) / float(b)) * l_gt
            logs.update(gt_logs)

        if n_real > 0:
            l_real, real_logs = criterion.real_clip_distillation_loss(
                pred_c[real_mask],
                teacher_3f[real_mask, 1],
                lr_7f[real_mask, 3],
                aux_c[real_mask],
                aux_gt[real_mask],
                distill_weight=real_distill_weight,
                enable_lpips=(stage >= 2),
            )
            total_loss = total_loss + (float(n_real) / float(b)) * l_real
            logs.update(real_logs)

        if stage >= 2:
            x5_prev = lr_7f[:, 0:5].reshape(b, 15, h, w)
            x5_next = lr_7f[:, 2:7].reshape(b, 15, h, w)
            pred_prev = model(x5_prev, return_aux=False)
            pred_next = model(x5_next, return_aux=False)

            ref_3f = torch.where(real_mask.view(b, 1, 1, 1, 1), teacher_3f, gt_3f)
            l_temp = criterion.temporal_warp_3f_loss(
                (pred_prev, pred_c, pred_next),
                (ref_3f[:, 0], ref_3f[:, 1], ref_3f[:, 2]),
                batch["flow_prev"].to(device, non_blocking=True),
                batch["flow_next"].to(device, non_blocking=True),
                batch["valid_prev"].to(device, non_blocking=True),
                batch["valid_next"].to(device, non_blocking=True),
            )
            total_loss = total_loss + criterion.w.temp_warp_3f * l_temp
            logs["temp_3f"] = round(float(l_temp.detach()), 5)

    return total_loss, logs


def _curriculum_stages_120k(vram_gb: float, total_steps: int = 120000) -> List[Dict[str, Any]]:
    """Auto-scale 3-stage 120k-step cosine curriculum with conservative teacher annealing (0.12 -> 0.0)."""
    s1_end = int(round(total_steps * 0.42))   # 50,400 steps: fast spatial + aux + conservative teacher hint
    s2_end = int(round(total_steps * 0.80))   # 96,000 steps: 3-frame temporal + gentle LPIPS + real Twitch distill
    if vram_gb >= 70.0:
        return [
            {"stage": 1, "end_step": s1_end, "patch_lr": 192, "batch": 16, "accum": 1, "lr0": 3.5e-4, "lr1": 1.0e-4, "hint0": 0.12, "hint1": 0.04, "rdist0": 0.35, "rdist1": 0.25},
            {"stage": 2, "end_step": s2_end, "patch_lr": 128, "batch": 8,  "accum": 2, "lr0": 1.0e-4, "lr1": 2.0e-5, "hint0": 0.04, "hint1": 0.00, "rdist0": 0.25, "rdist1": 0.12},
            {"stage": 3, "end_step": total_steps, "patch_lr": 192, "batch": 4, "accum": 4, "lr0": 2.0e-5, "lr1": 1.0e-6, "hint0": 0.00, "hint1": 0.00, "rdist0": 0.12, "rdist1": 0.00},
        ]
    if vram_gb >= 36.0:
        return [
            {"stage": 1, "end_step": s1_end, "patch_lr": 160, "batch": 12, "accum": 1, "lr0": 3.5e-4, "lr1": 1.0e-4, "hint0": 0.12, "hint1": 0.04, "rdist0": 0.35, "rdist1": 0.25},
            {"stage": 2, "end_step": s2_end, "patch_lr": 128, "batch": 4,  "accum": 4, "lr0": 1.0e-4, "lr1": 2.0e-5, "hint0": 0.04, "hint1": 0.00, "rdist0": 0.25, "rdist1": 0.12},
            {"stage": 3, "end_step": total_steps, "patch_lr": 160, "batch": 2, "accum": 6, "lr0": 2.0e-5, "lr1": 1.0e-6, "hint0": 0.00, "hint1": 0.00, "rdist0": 0.12, "rdist1": 0.00},
        ]
    return [
        {"stage": 1, "end_step": s1_end, "patch_lr": 128, "batch": 8, "accum": 2, "lr0": 4.0e-4, "lr1": 1.0e-4, "hint0": 0.12, "hint1": 0.04, "rdist0": 0.35, "rdist1": 0.25},
        {"stage": 2, "end_step": s2_end, "patch_lr": 128, "batch": 2, "accum": 6, "lr0": 1.0e-4, "lr1": 1.5e-5, "hint0": 0.04, "hint1": 0.00, "rdist0": 0.25, "rdist1": 0.12},
        {"stage": 3, "end_step": total_steps, "patch_lr": 160, "batch": 2, "accum": 6, "lr0": 1.5e-5, "lr1": 1.0e-6, "hint0": 0.00, "hint1": 0.00, "rdist0": 0.12, "rdist1": 0.00},
    ]


def run_cpu_smoke_training() -> Dict[str, Any]:
    """100% CPU end-to-end verification of ALL fixes."""
    import onnxruntime as ort

    torch.manual_seed(42)
    # 1. Exact ultra_25m param gate [24.8M, 25.6M]
    cfg_25m = OWVSRv4Config.from_preset("ultra_25m")
    m_25m = OWVSRStudentV4(cfg_25m)
    p_25m = m_25m.count_parameters()
    assert 24_800_000 <= p_25m <= 25_600_000, f"ultra_25m param count {p_25m:,} outside [24.8M, 25.6M]"

    # 2. Verify Stage-2 real_shards proportional crop (64px shard -> 32px Stage-2 batch collate!)
    big_s = SyntheticV4MicroClipDataset(num_samples=2, patch_lr=64, include_real_ratio=1.0)[0]
    cropped_s = _crop_real_shard_sample(big_s, target_patch_lr=32, rng=random.Random(7))
    assert cropped_s["lr_7f"].shape == (7, 3, 32, 32)
    assert cropped_s["gt_3f"].shape == (3, 3, 64, 64)
    assert cropped_s["aux_gt"].shape == (4, 16, 16)

    # 3. Full Stage 1 + Stage 2 3-frame rollout (with calibrated deg_estimator + aux warmup) + validation + Drive sync + dynamic FP16 ONNX
    cfg = OWVSRv4Config.from_preset("proto_5m")
    model = OWVSRStudentV4(cfg)
    ema = ModelEMA(model, decay=0.99)
    opt = torch.optim.AdamW(model.parameters(), lr=3e-4, betas=(0.9, 0.99), weight_decay=1e-4)
    criterion = V4DistillationCriterion(V4LossWeights(), use_lpips=False)
    deg_est = _build_gpu_deg_estimator(torch.device("cpu"))
    ds = SyntheticV4MicroClipDataset(num_samples=4, patch_lr=32, include_real_ratio=0.5)
    dl = DataLoader(ds, batch_size=2, shuffle=False)
    batch = next(iter(dl))

    opt.zero_grad(set_to_none=True)
    loss_s1, logs_s1 = train_step(
        model, criterion, batch, device=torch.device("cpu"), use_bf16=False,
        stage=1, teacher_hint_weight=0.12, real_distill_weight=0.35, clean_room_mit=False,
        aux_teacher_mix=0.5, deg_estimator=deg_est,
    )
    assert torch.isfinite(loss_s1)
    loss_s1.backward()
    torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
    opt.step()
    ema.update(model)

    opt.zero_grad(set_to_none=True)
    loss_s2, logs_s2 = train_step(
        model, criterion, batch, device=torch.device("cpu"), use_bf16=False,
        stage=2, teacher_hint_weight=0.0, real_distill_weight=0.12, clean_room_mit=False,
        aux_teacher_mix=0.0, deg_estimator=deg_est,
    )
    assert torch.isfinite(loss_s2)
    loss_s2.backward()
    torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
    opt.step()
    ema.update(model)

    with tempfile.TemporaryDirectory() as td:
        tdir = Path(td)
        prev_png = tdir / "previews" / "step_000002.png"
        val_m = evaluate_validation(ema.ema, dl, torch.device("cpu"), max_batches=1, preview_path=prev_png, step=2)
        assert prev_png.is_file() and prev_png.stat().st_size > 500
        assert "val_luma_drift_255" in val_m and "val_purple_vfx_dy" in val_m
        assert val_m["val_purple_vfx_dy"] < 1.0, f"Purple VFX OOD drift too high: {val_m['val_purple_vfx_dy']}"

        ckpt_p = tdir / "owvsr_v4_latest.pth"
        ema_p = tdir / "owvsr_v4_ema.pth"
        status_p = tdir / "status.json"
        sha_ckpt = save_atomic_checkpoint(ckpt_p, model, ema, opt, step=2, stage=2, best_psnr=val_m["val_psnr"], extra=val_m)
        sha_ema = save_ema_inference_weights(ema_p, ema, step=2, val_metrics=val_m)
        write_atomic_json(status_p, {"step": 2, "stage": 2, **val_m, "ema_sha256": sha_ema})
        assert json.loads(status_p.read_text(encoding="utf-8"))["step"] == 2

        reloaded = OWVSRStudentV4(cfg)
        st_r, sg_r, best_r = load_checkpoint(ckpt_p, reloaded)
        assert st_r == 2 and sg_r == 2 and abs(best_r - val_m["val_psnr"]) < 1e-4

        # Verify dynamic-HW FP32 AND FP16-internal ONNX opset 17 export at 64x64 + multi-res ORT CPU parity!
        onnx_fp32 = tdir / "proto_fp32.onnx"
        onnx_fp16 = tdir / "proto_fp16.onnx"
        export_onnx(ema.ema, onnx_fp32, height=64, width=64, opset=17, dynamic_hw=True, fp16=False)
        export_onnx(ema.ema, onnx_fp16, height=64, width=64, opset=17, dynamic_hw=True, fp16=True)
        onnx_fp16_bytes = onnx_fp16.stat().st_size

        sess32 = ort.InferenceSession(str(onnx_fp32), providers=["CPUExecutionProvider"])
        sess16 = ort.InferenceSession(str(onnx_fp16), providers=["CPUExecutionProvider"])
        x_t1 = torch.rand((1, 15, 64, 64), dtype=torch.float32)
        x_t2 = torch.rand((1, 15, 64, 128), dtype=torch.float32)
        with torch.no_grad():
            y_pt1 = ema.ema(x_t1, return_aux=False).numpy()
            y_pt2 = ema.ema(x_t2, return_aux=False).numpy()
        y_ort32 = sess32.run(None, {"input": x_t1.numpy()})[0]
        y_ort16_1 = sess16.run(None, {"input": x_t1.numpy()})[0]
        y_ort16_2 = sess16.run(None, {"input": x_t2.numpy()})[0]
        diff32 = float(abs(y_pt1 - y_ort32).max())
        diff16_64 = float(abs(y_pt1 - y_ort16_1).max())
        diff16_rect = float(abs(y_pt2 - y_ort16_2).max())
        assert diff32 < 1e-4, f"FP32 ORT mismatch: {diff32}"
        assert diff16_64 < 2e-2 and diff16_rect < 2e-2, f"Dynamic FP16 ORT mismatch: {diff16_64}, {diff16_rect}"

    return {
        "ultra_25m_params": p_25m,
        "ultra_25m_fp16_mb": round(p_25m * 2 / 1e6, 2),
        "proto_params": model.count_parameters(),
        "deg_estimator_active": deg_est is not None,
        "stage1_loss": round(float(loss_s1.detach()), 5),
        "stage2_3f_loss": round(float(loss_s2.detach()), 5),
        "stage1_osharp": logs_s1.get("osharp", 0.0),
        "stage2_temp_3f": logs_s2.get("temp_3f", 0.0),
        "val_metrics": val_m,
        "ckpt_sha256_prefix": sha_ckpt[:16],
        "onnx_fp32_ort_max_diff": round(diff32, 8),
        "onnx_fp16_ort_max_diff_64x64": round(diff16_64, 6),
        "onnx_fp16_ort_max_diff_64x128": round(diff16_rect, 6),
        "onnx_fp16_bytes": onnx_fp16_bytes,
    }


def _setup_ddp() -> Tuple[int, int, int, torch.device]:
    if "RANK" in os.environ and "WORLD_SIZE" in os.environ:
        rank = int(os.environ["RANK"])
        world = int(os.environ["WORLD_SIZE"])
        local_rank = int(os.environ.get("LOCAL_RANK", 0))
        backend = "nccl" if (torch.cuda.is_available() and os.name != "nt") else "gloo"
        dist.init_process_group(backend=backend)
        if torch.cuda.is_available():
            torch.cuda.set_device(local_rank)
            return rank, world, local_rank, torch.device(f"cuda:{local_rank}")
        return rank, world, local_rank, torch.device("cpu")
    dev = torch.device("cuda:0") if torch.cuda.is_available() else torch.device("cpu")
    return 0, 1, 0, dev


def _build_datasets(
    args: argparse.Namespace,
    *,
    patch_lr: int,
    compute_flow: bool,
    real_ratio_override: Optional[float] = None,
) -> Tuple[Dataset, Dataset]:
    has_gops = args.prestage_gops_dir is not None and (
        (args.prestage_gops_dir / "manifest.json").is_file()
        or (args.prestage_gops_dir / "gops_manifest.json").is_file()
    )
    has_clips = args.clean_clips_dir is not None and args.clean_clips_dir.is_dir()
    if has_gops or has_clips:
        r_ratio = args.real_distill_ratio if real_ratio_override is None else real_ratio_override
        train_ds = LiveOverwatchClipDataset(
            args.clean_clips_dir,
            extra_clips_dirs=args.extra_clips_dirs or (),
            prestage_gops_dir=args.prestage_gops_dir if has_gops else None,
            dataset_plan_json=args.dataset_plan_json,
            split="train",
            patch_lr=patch_lr,
            virtual_length=24000,
            compute_flow=compute_flow,
            real_distill_dir=args.real_distill_dir,
            real_distill_ratio=r_ratio,
            clean_room_mit=args.clean_room_mit,
        )
        val_ds = LiveOverwatchClipDataset(
            args.clean_clips_dir,
            extra_clips_dirs=args.extra_clips_dirs or (),
            prestage_gops_dir=args.prestage_gops_dir if has_gops else None,
            split="val",
            patch_lr=patch_lr,
            virtual_length=64,
            compute_flow=False,
            clean_room_mit=True,
            seed=9999,
        )
        return train_ds, val_ds
    if args.manifest is not None and args.manifest.is_file():
        train_ds = PTShardV4Dataset(args.manifest, split="train", clean_room_mit=args.clean_room_mit, patch_lr=patch_lr)
        val_ds = PTShardV4Dataset(args.manifest, split="val", clean_room_mit=True, patch_lr=patch_lr)
        return train_ds, val_ds
    raise SystemExit("Provide --prestage-gops-dir <dir>, --clean-clips-dir <dir>, --manifest <json>, or --smoke-cpu.")


def finite_on_all_ranks(value: torch.Tensor, world: int) -> bool:
    ok = torch.isfinite(value.detach()).all()
    if world > 1:
        ok = ok.to(torch.int32)
        dist.all_reduce(ok, op=dist.ReduceOp.MIN)
    return bool(ok.item())


def reject_update(opt, step: int, reason: str, consecutive: int) -> int:
    opt.zero_grad(set_to_none=True)
    consecutive += 1
    print(f"[numerics] skipped update after step={step}: {reason} (consecutive={consecutive})", flush=True)
    if consecutive >= 5:
        raise FloatingPointError(f"Five consecutive invalid updates after step {step}: {reason}")
    return consecutive


def run_training(args: argparse.Namespace) -> None:
    rank, world, local_rank, device = _setup_ddp()
    is_main = rank == 0
    vram_gb = 0.0
    if device.type == "cuda":
        torch.backends.cuda.matmul.allow_tf32 = True
        torch.backends.cudnn.allow_tf32 = True
        vram_gb = torch.cuda.get_device_properties(device).total_memory / (1024.0 ** 3)
        if is_main:
            print(f"[gpu] {torch.cuda.get_device_name(device)} | VRAM={vram_gb:.1f} GB | world={world}", flush=True)

    cfg = OWVSRv4Config.from_preset(args.preset)
    model: nn.Module = OWVSRStudentV4(cfg).to(device)
    if args.channels_last and device.type == "cuda":
        model = model.to(memory_format=torch.channels_last)
    ema = ModelEMA(model, decay=args.ema_decay)

    deg_est = _build_gpu_deg_estimator(device) if (args.use_gpu_deg_est and device.type == "cuda") else None
    if is_main:
        print(f"[aux] GPU OverwatchDegradationEstimator active={deg_est is not None}", flush=True)

    if args.compile and device.type == "cuda":
        model = torch.compile(model, mode="default")

    if world > 1:
        model = DDP(
            model,
            device_ids=[local_rank] if device.type == "cuda" else None,
            gradient_as_bucket_view=True,
            bucket_cap_mb=25,
        )
        if device.type == "cuda":
            from torch.distributed.algorithms.ddp_comm_hooks import default_hooks

            model.register_comm_hook(state=None, hook=default_hooks.bf16_compress_hook)

    opt = torch.optim.AdamW(model.parameters(), lr=args.lr_start, betas=(0.9, 0.99), weight_decay=1e-4)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    local_latest = args.out_dir / f"owvsr_v4_{args.preset}_latest.pth"
    local_ema = args.out_dir / f"owvsr_v4_{args.preset}_ema.pth"
    local_best = args.out_dir / f"owvsr_v4_{args.preset}_best_ema.pth"

    resume_cand = args.resume
    if resume_cand is None and args.drive_sync_dir is not None:
        drive_latest = args.drive_sync_dir / "checkpoints" / local_latest.name
        if drive_latest.is_file():
            resume_cand = drive_latest
    if resume_cand is None and local_latest.is_file():
        resume_cand = local_latest

    step = 0
    best_psnr = -1.0
    if resume_cand is not None and resume_cand.is_file():
        step, resumed_stage, best_psnr = load_checkpoint(resume_cand, model, ema=ema, optimizer=opt)
        if is_main:
            print(f"[auto-resume] Restored {resume_cand} at step={step} (stage={resumed_stage}, best_psnr={best_psnr:.4f})", flush=True)

    if args.curriculum_120k:
        stages = _curriculum_stages_120k(vram_gb, total_steps=args.steps)
    else:
        stages = [
            {
                "stage": args.stage,
                "end_step": args.steps,
                "patch_lr": args.patch_lr,
                "batch": args.batch_size,
                "accum": args.grad_accum,
                "lr0": args.lr_start,
                "lr1": args.lr_end,
                "hint0": 0.12 if args.stage == 1 else 0.0,
                "hint1": 0.0,
                "rdist0": 0.35 if args.stage < 3 else 0.12,
                "rdist1": 0.12 if args.stage < 3 else 0.0,
            }
        ]

    t0 = time.monotonic()
    start_step = step
    skipped = 0
    stage_start_step = 0

    for st_cfg in stages:
        st_num = int(st_cfg["stage"])
        st_end = int(st_cfg["end_step"])
        if step >= st_end:
            stage_start_step = st_end
            continue

        st_total = max(1, st_end - stage_start_step)
        if is_main:
            print(f"\n=== Stage {st_num}: steps {step} -> {st_end} | cfg={st_cfg} ===", flush=True)

        criterion = V4DistillationCriterion(V4LossWeights(), use_lpips=(st_num >= 2)).to(device)
        # In Stage 3 polish, reduce real-clip ratio by half so pure clean GT dominates final convergence
        r_override = (args.real_distill_ratio * 0.5) if st_num == 3 else args.real_distill_ratio
        train_ds, val_ds = _build_datasets(
            args, patch_lr=int(st_cfg["patch_lr"]), compute_flow=(st_num >= 2), real_ratio_override=r_override
        )
        sampler = DistributedSampler(train_ds, num_replicas=world, rank=rank, shuffle=True) if world > 1 else None
        dl = DataLoader(
            train_ds,
            batch_size=int(st_cfg["batch"]),
            shuffle=(sampler is None),
            sampler=sampler,
            num_workers=args.num_workers,
            pin_memory=(device.type == "cuda"),
            drop_last=True,
            persistent_workers=(args.num_workers > 0),
        )
        val_dl = DataLoader(val_ds, batch_size=2, shuffle=False, num_workers=min(2, args.num_workers))

        model.train()
        opt.zero_grad(set_to_none=True)
        accum = int(st_cfg["accum"])
        micro = 0
        epoch = 0

        while step < st_end:
            if sampler is not None:
                sampler.set_epoch(epoch)
            epoch += 1
            for batch in dl:
                if step >= st_end:
                    break
                local_step = step - stage_start_step
                lr = cosine_lr(local_step, st_total, float(st_cfg["lr0"]), float(st_cfg["lr1"]), warmup=min(args.warmup_steps, st_total // 10))
                for pg in opt.param_groups:
                    pg["lr"] = lr

                prog = min(1.0, float(local_step) / float(st_total))
                hint_w = float(st_cfg["hint0"]) + (float(st_cfg["hint1"]) - float(st_cfg["hint0"])) * prog
                rdist_w = float(st_cfg.get("rdist0", 0.35)) + (float(st_cfg.get("rdist1", 0.0)) - float(st_cfg.get("rdist0", 0.35))) * prog
                aux_tf_mix = max(0.0, 0.50 * (1.0 - float(step) / 2000.0))

                loss, logs = train_step(
                    model, criterion, batch, device=device, use_bf16=(device.type == "cuda"),
                    stage=st_num, teacher_hint_weight=hint_w, real_distill_weight=rdist_w,
                    clean_room_mit=args.clean_room_mit, aux_teacher_mix=aux_tf_mix,
                    deg_estimator=deg_est,
                )
                if not finite_on_all_ranks(loss, world):
                    skipped = reject_update(opt, step, "non-finite forward loss", skipped)
                    micro = 0
                    continue
                (loss / float(accum)).backward()
                micro += 1

                if micro % accum == 0:
                    norm = torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                    if not finite_on_all_ranks(norm, world):
                        skipped = reject_update(opt, step, "non-finite gradient norm", skipped)
                        micro = 0
                        continue
                    skipped = 0
                    opt.step()
                    opt.zero_grad(set_to_none=True)
                    ema.update(model)
                    step += 1

                    if is_main and (step == start_step + 1 or step % args.log_every == 0 or step == st_end):
                        peak_gb = torch.cuda.max_memory_allocated(device) / (1024.0 ** 3) if device.type == "cuda" else 0.0
                        elapsed = time.monotonic() - t0
                        rate = max(1e-6, (step - start_step) / max(1.0, elapsed))
                        eta_h = max(0.0, (args.steps - step) / rate / 3600.0)
                        print(
                            f"[S{st_num} {step}/{args.steps}] lr={lr:.2e} loss={float(loss.detach()):.4f} "
                            f"vram={peak_gb:.2f}GB eta={eta_h:.2f}h logs={logs}",
                            flush=True,
                        )

                    if is_main and (step % args.save_every == 0 or step == st_end):
                        prev_local = args.out_dir / "previews" / f"step_{step:06d}.png"
                        val_m = evaluate_validation(ema.ema, val_dl, device, max_batches=8, preview_path=prev_local, step=step)
                        model.train()

                        is_best = val_m["val_psnr"] >= best_psnr
                        if is_best:
                            best_psnr = val_m["val_psnr"]

                        sha_lat = save_atomic_checkpoint(local_latest, model, ema, opt, step=step, stage=st_num, best_psnr=best_psnr, extra=val_m)
                        sha_ema = save_ema_inference_weights(local_ema, ema, step=step, val_metrics=val_m)
                        if is_best:
                            shutil.copy2(str(local_ema), str(local_best))

                        peak_gb = torch.cuda.max_memory_allocated(device) / (1024.0 ** 3) if device.type == "cuda" else 0.0
                        elapsed_h = (time.monotonic() - t0) / 3600.0
                        status_payload = {
                            "updated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                            "preset": args.preset,
                            "params": _unwrap_model(model).count_parameters(),
                            "stage": st_num,
                            "step": step,
                            "total_steps": args.steps,
                            "progress_pct": round(100.0 * step / max(1, args.steps), 2),
                            "loss": round(float(loss.detach()), 5),
                            "lr": lr,
                            "peak_vram_gb": round(peak_gb, 2),
                            "elapsed_hours": round(elapsed_h, 3),
                            "best_val_psnr": round(best_psnr, 4),
                            "latest_ckpt_sha256": sha_lat,
                            "ema_sha256": sha_ema,
                            **val_m,
                        }
                        write_atomic_json(args.out_dir / "status.json", status_payload)

                        if args.drive_sync_dir is not None:
                            sync_file_to_drive(local_latest, args.drive_sync_dir / "checkpoints" / local_latest.name)
                            sync_file_to_drive(local_ema, args.drive_sync_dir / "checkpoints" / local_ema.name)
                            if is_best and local_best.is_file():
                                sync_file_to_drive(local_best, args.drive_sync_dir / "checkpoints" / local_best.name)
                            if prev_local.is_file():
                                sync_file_to_drive(prev_local, args.drive_sync_dir / "previews" / prev_local.name)
                            write_atomic_json(args.drive_sync_dir / "status.json", status_payload)
                        print(f"[checkpoint+sync step={step} best={is_best}] {val_m} sha={sha_ema[:12]}", flush=True)

        stage_start_step = st_end

    # Final Dynamic-HW FP16 ONNX opset 17 export from BEST EMA weights (traced at 64x64: zero CPU RAM OOM!)
    if is_main and args.export_final_onnx is not None:
        export_src_pth = local_best if local_best.is_file() else local_ema
        export_model = OWVSRStudentV4(cfg).eval()
        if export_src_pth.is_file():
            ckpt = torch.load(str(export_src_pth), map_location="cpu", weights_only=True)
            sd = ckpt.get("ema_state_dict", ckpt)
            export_model.load_state_dict({k: v.float() for k, v in sd.items()}, strict=True)
            print(f"[export] Loaded BEST EMA weights from {export_src_pth}", flush=True)
        else:
            export_model.load_state_dict(_unwrap_model(ema.ema).state_dict(), strict=True)

        onnx_path = export_onnx(
            export_model,
            args.export_final_onnx,
            height=64,
            width=64,
            opset=17,
            dynamic_hw=True,
            fp16=True,
        )
        onnx_sha = sha256_file(onnx_path)
        receipt = {
            "exported_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "preset": args.preset,
            "params": export_model.count_parameters(),
            "step": step,
            "best_val_psnr": round(best_psnr, 4),
            "source_ema_pth": str(export_src_pth),
            "ema_sha256": sha256_file(export_src_pth) if export_src_pth.is_file() else None,
            "onnx_fp16": str(onnx_path),
            "onnx_bytes": onnx_path.stat().st_size,
            "onnx_sha256": onnx_sha,
            "onnx_dynamic_hw": True,
            "onnx_mult64_contract": "Reflect-pad arbitrary (H,W) to mult-64 (720p->768x1280, 900p->960x1600, 1080p->1088x1920) & crop [:2H,:2W].",
        }
        write_atomic_json(args.out_dir / "export_receipt.json", receipt)
        if args.drive_sync_dir is not None:
            sync_file_to_drive(export_src_pth, args.drive_sync_dir / "outputs" / local_ema.name)
            sync_file_to_drive(onnx_path, args.drive_sync_dir / "outputs" / onnx_path.name)
            write_atomic_json(args.drive_sync_dir / "outputs" / "export_receipt.json", receipt)
        print(f"[export] {onnx_path} ({onnx_path.stat().st_size / 1e6:.2f} MB, sha256={onnx_sha[:16]})", flush=True)

    if world > 1:
        dist.destroy_process_group()


def main() -> None:
    p = argparse.ArgumentParser(description="OWVSR-v4 Monitor-Truth standalone student training & distillation.")
    p.add_argument("--smoke-cpu", action="store_true", help="Run 100% CPU end-to-end verification (zero GPU).")
    p.add_argument("--prestage-only", action="store_true", help="Pre-stage exact zscale BT.709 + real libx264/libx265 GOPs and exit.")
    p.add_argument("--preset", choices=["proto_5m", "base_21m", "ultra_25m", "xl_28m"], default="ultra_25m")
    p.add_argument("--clean-clips-dir", type=Path, default=None, help="Directory of clean native 1440p/1080p OW clips.")
    p.add_argument("--extra-clips-dirs", type=Path, nargs="*", default=None, help="Additional curated clean OW2/OW1 GT clip directories.")
    p.add_argument("--prestage-gops-dir", type=Path, default=None, help="Fast NVMe directory of pre-staged zscale BT.709 + H.264/HEVC GOPs.")
    p.add_argument("--gops-per-clip", type=int, default=8, help="GOPs extracted per clip when running --prestage-only.")
    p.add_argument("--dataset-plan-json", type=Path, default=None, help="Optional 80% OW2 / 20% OW1 clip plan JSON from curate_twitch_ow_dataset.py.")
    p.add_argument("--real-distill-dir", type=Path, default=None, help="Optional dir of offline OW-Synth v3-HD real-Twitch .pt distillation shards.")
    p.add_argument("--real-distill-ratio", type=float, default=0.15, help="Real multi-streamer Twitch ratio (~15% default, ~85% clean GT).")
    p.add_argument("--manifest", type=Path, default=None, help="Optional pre-sharded .pt dataset manifest JSON.")
    p.add_argument("--out-dir", type=Path, default=Path("experiments/v4_student_runs"))
    p.add_argument("--drive-sync-dir", type=Path, default=None, help="Optional Google Drive root for atomic checkpoint/preview/status sync.")
    p.add_argument("--resume", type=Path, default=None)
    p.add_argument("--curriculum-120k", action="store_true", help="Run full 3-stage cosine curriculum (120k steps default).")
    p.add_argument("--stage", type=int, choices=[1, 2, 3], default=1)
    p.add_argument("--steps", type=int, default=120000)
    p.add_argument("--patch-lr", type=int, default=192)
    p.add_argument("--batch-size", type=int, default=16)
    p.add_argument("--grad-accum", type=int, default=1)
    p.add_argument("--lr-start", type=float, default=3.5e-4)
    p.add_argument("--lr-end", type=float, default=1.0e-5)
    p.add_argument("--warmup-steps", type=int, default=1000)
    p.add_argument("--ema-decay", type=float, default=0.9995)
    p.add_argument("--num-workers", type=int, default=4)
    p.add_argument("--log-every", type=int, default=100)
    p.add_argument("--save-every", type=int, default=2000)
    p.add_argument("--channels-last", action="store_true", default=True)
    p.add_argument("--compile", action="store_true", help="Enable torch.compile on CUDA (recommended on H100/A100).")
    p.add_argument("--use-gpu-deg-est", action="store_true", default=True, help="Compute calibrated aux_gt[:,0:2] on GPU via OverwatchDegradationEstimator.")
    p.add_argument("--no-gpu-deg-est", dest="use_gpu_deg_est", action="store_false")
    p.add_argument("--clean-room-mit", action="store_true", help="Track B: disable GameUpV2/OW-Synth teacher supervision.")
    p.add_argument("--export-final-onnx", type=Path, default=None, help="Export final dynamic-HW FP16 ONNX opset 17 model at end of training.")
    p.add_argument("--onnx-height", type=int, default=64)
    p.add_argument("--onnx-width", type=int, default=64)
    args = p.parse_args()

    if args.clean_room_mit and args.real_distill_dir:
        p.error("--clean-room-mit and --real-distill-dir are mutually exclusive")
    if args.clean_room_mit and args.resume is None:
        for root in [args.out_dir, args.drive_sync_dir and args.drive_sync_dir / "checkpoints"]:
            if root and (root / f"owvsr_v4_{args.preset}_latest.pth").exists():
                p.error("Use an empty output directory or explicitly --resume your teacher-free checkpoint.")
    if args.resume is not None and not args.resume.is_file():
        p.error("The requested resume checkpoint does not exist.")

    if args.smoke_cpu:
        res = run_cpu_smoke_training()
        print(f"V4_DISTILL_TRAIN_CPU_SMOKE_PASS: {json.dumps(res)}")
        return

    if args.prestage_only:
        assert args.clean_clips_dir is not None and args.prestage_gops_dir is not None, "Provide --clean-clips-dir and --prestage-gops-dir"
        try:
            from v4_twitch_codec_degrader import prestage_nvme_codec_gop_pool

            rep = prestage_nvme_codec_gop_pool(
                args.clean_clips_dir,
                args.prestage_gops_dir,
                gops_per_clip=args.gops_per_clip,
            )
            print(f"PRESTAGE_GOPS_READY (v4_twitch_codec_degrader): {args.prestage_gops_dir / 'manifest.json'} (num_gops={rep.get('num_gops')})")
        except Exception as error:
            print(f"Codec pre-stage failed, using fallback: {error}", flush=True)
            mp = prestage_clean_clips_to_gops(args.clean_clips_dir, args.prestage_gops_dir, gops_per_clip=args.gops_per_clip)
            print(f"PRESTAGE_GOPS_READY: {mp}")
        return

    run_training(args)


if __name__ == "__main__":
    main()

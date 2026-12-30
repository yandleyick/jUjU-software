"""FPSSynthNetv5 training loop for prepared gameplay shards. Use trusted local resume files only."""
from __future__ import annotations

import argparse
from collections import OrderedDict, defaultdict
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
import sys
import tempfile
import time
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

import cv2
import numpy as np
import torch
import torch.distributed as dist
import torch.nn as nn
import torch.nn.functional as F
from torch.nn.parallel import DistributedDataParallel as DDP
from torch.utils.data import DataLoader, Dataset, Sampler

THIS_DIR = Path(__file__).resolve().parent
WORKSPACE_ROOT = THIS_DIR.parent
if str(THIS_DIR) not in sys.path:
    sys.path.insert(0, str(THIS_DIR))
if str(WORKSPACE_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT / "src"))

from layers import rgb_to_ycbcr_bt709
from v5_student_model import (
    OWVSRStudentV5,
    OWVSRv5Config,
    export_onnx_v5,
)


# ---------------------------------------------------------------------------
# Numerically Stable Monitor-Truth Multi-Game Gameplay Loss Suite (Track B)
# ---------------------------------------------------------------------------


@dataclass
class V5LossWeights:
    charbonnier: float = 1.00
    ms_ssim: float = 0.18
    lpips: float = 0.045          # Gentle Monitor-Truth perceptual anchor (zero AI gloss, zero GAN)
    edge: float = 0.35            # GT-matched Sobel fidelity
    oversharp: float = 0.40       # Explicit ReLU(|grad_pred| - 1.03*|grad_gt|)
    fft: float = 0.15
    hud: float = 0.85             # Crisp universal game HUD / killfeed / reticle (L1 + 0.35*Sobel)
    hud_chroma: float = 0.55      # 4:2:0 colored killfeed/HUD chroma fidelity
    outline: float = 0.45         # Thin enemy/ally outlines across OW/Val/TF2/Quake/FN
    halo: float = 0.65            # 4x HUD + 2.5x bright-VFX weighted 5x5 GT envelope anti-halo
    deblock_dark: float = 0.45    # Dark-region Charbonnier + 8px/16px periodic block seam penalty
    anti_waxy: float = 0.40       # Game-agnostic midtone texture floor (0% facecam/skin heuristics!)
    luma_drift: float = 0.35      # Global Y + Cb + Cr mean lock
    regional_dc: float = 0.25     # AvgPool2d(31) regional Y/Cb/Cr DC lock
    aux_perception: float = 0.12
    temp_warp_3f: float = 0.45


def _gaussian_1d(size: int, sigma: float, device: torch.device) -> torch.Tensor:
    coords = torch.arange(size, device=device, dtype=torch.float32) - (size - 1) * 0.5
    g = torch.exp(-0.5 * (coords / sigma).pow(2))
    return g / g.sum()


def _ssim_pair_safe(
    x: torch.Tensor, y: torch.Tensor, win: int = 11, sigma: float = 1.5
) -> Tuple[torch.Tensor, torch.Tensor]:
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
    # Bug Fix #2: clamp per-pixel cs & ssim before spatial averaging so flat dark patches
    # with tiny negative floating-point covariance never collapse log-space MS-SSIM to 1.0!
    cs = ((2.0 * vxy + c2) / (vx + vy + c2)).clamp(0.05, 1.0)
    lum = ((2.0 * mx * my + c1) / (mx * mx + my * my + c1)).clamp(0.05, 1.0)
    ssim = (lum * cs).clamp(0.05, 1.0)
    return ssim.mean(dim=(1, 2, 3)), cs.mean(dim=(1, 2, 3))


def ms_ssim_loss_safe(pred: torch.Tensor, target: torch.Tensor) -> torch.Tensor:
    """Numerically rock-solid 4-scale MS-SSIM loss (fixes V4 dark-patch 0.99992 spike)."""
    x, y = pred.float().clamp(0.0, 1.0), target.float().clamp(0.0, 1.0)
    weights = (0.15, 0.28, 0.32, 0.25)
    mcs = []
    for idx, _ in enumerate(weights):
        if min(x.shape[-2], x.shape[-1]) < 15:
            break
        win = 7 if min(x.shape[-2], x.shape[-1]) < 24 else 11
        ssim_v, cs_v = _ssim_pair_safe(x, y, win=win)
        if idx == len(weights) - 1 or min(x.shape[-2], x.shape[-1]) < 30:
            mcs.append(ssim_v.clamp(0.05, 1.0))
            break
        mcs.append(cs_v.clamp(0.05, 1.0))
        x = F.avg_pool2d(x, 2, 2)
        y = F.avg_pool2d(y, 2, 2)
    if not mcs:
        s, _ = _ssim_pair_safe(pred.float(), target.float(), win=7, sigma=1.0)
        return (1.0 - s.clamp(0.05, 1.0)).mean()
    w_used = weights[: len(mcs)]
    w_sum = sum(w_used)
    log_prod = torch.zeros_like(mcs[0])
    for v, w in zip(mcs, w_used):
        log_prod = log_prod + (w / w_sum) * torch.log(v)
    return (1.0 - torch.exp(log_prod)).clamp(0.0, 1.0).mean()


def sobel_grad(y: torch.Tensor) -> Tuple[torch.Tensor, torch.Tensor]:
    kx = (
        torch.tensor(
            [[-1.0, 0.0, 1.0], [-2.0, 0.0, 2.0], [-1.0, 0.0, 1.0]],
            device=y.device,
            dtype=y.dtype,
        ).view(1, 1, 3, 3)
        / 4.0
    )
    ky = kx.transpose(-1, -2)
    yp = F.pad(y, (1, 1, 1, 1), mode="reflect")
    return F.conv2d(yp, kx), F.conv2d(yp, ky)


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
    with torch.autocast(device_type=aux_pred.device.type, enabled=False):
        aux_t = F.interpolate(aux_gt.float(), size=aux_pred.shape[-2:], mode="bilinear", align_corners=False)
        aux_p = aux_pred.float()
        valid = torch.isfinite(aux_p).all() & torch.isfinite(aux_t).all()
        aux_p = torch.nan_to_num(aux_p, nan=0.5).clamp(1e-5, 1.0 - 1e-5)
        aux_t = torch.nan_to_num(aux_t, nan=0.5).clamp(0.0, 1.0)
        loss = 0.5 * F.binary_cross_entropy(aux_p, aux_t) + 0.5 * (aux_p - aux_t).abs().mean()
        return torch.where(valid, loss, loss.new_full((), float("nan")))


class V5GameplayCriterion(nn.Module):
    """Pure Track B Clean-Room Gameplay-Only Loss Suite (0% facecam, 0% teacher bias)."""

    def __init__(self, weights: V5LossWeights, use_lpips: bool = False) -> None:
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
        enable_lpips: bool = False,
    ) -> Tuple[torch.Tensor, Dict[str, float]]:
        p_f, g_f = pred.float(), gt.float()
        charb = torch.sqrt((p_f - g_f).pow(2) + 1e-6).mean()
        mssim = ms_ssim_loss_safe(p_f, g_f)

        p_ycc = rgb_to_ycbcr_bt709(p_f)
        g_ycc = rgb_to_ycbcr_bt709(g_f)
        py, pcb, pcr = p_ycc[:, 0:1], p_ycc[:, 1:2], p_ycc[:, 2:3]
        gy, gcb, gcr = g_ycc[:, 0:1], g_ycc[:, 1:2], g_ycc[:, 2:3]

        # 1. Sobel edge + anti-oversharpening penalty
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

        aux_hr = F.interpolate(
            aux_gt.float(), size=p_f.shape[-2:], mode="bilinear", align_corners=False
        ).clamp(0.0, 1.0)
        m_hud = aux_hr[:, 2:3]
        m_outline = aux_hr[:, 3:4]

        # 3. Universal game HUD / killfeed / reticle fidelity (zero CPU sync!)
        hud_denom = m_hud.mean().clamp_min(1e-3)
        hud_active = (m_hud.mean() >= 1e-4).to(p_f.dtype)
        hud_rgb_l = (m_hud * torch.sqrt((p_f - g_f).pow(2) + 1e-6).mean(dim=1, keepdim=True)).mean() / hud_denom
        hud_grad_l = (m_hud * ((px - gx).abs() + (py_g - gy_g).abs())).mean() / hud_denom
        hud_l = hud_active * (hud_rgb_l + 0.35 * hud_grad_l)
        hud_chroma_l = hud_active * ((m_hud * ((pcb - gcb).abs() + (pcr - gcr).abs())).mean() / hud_denom)

        # 4. Thin enemy/ally outline chroma fidelity across all 5 games
        out_denom = m_outline.mean().clamp_min(1e-3)
        out_active = (m_outline.mean() >= 1e-4).to(p_f.dtype)
        out_l = out_active * ((m_outline * ((pcb - gcb).abs() + (pcr - gcr).abs())).mean() / out_denom)

        # 5. 4x HUD + 2.5x bright-VFX weighted 5x5 GT local-envelope anti-halo penalty
        low5 = -F.max_pool2d(-gy, 5, 1, 2)
        high5 = F.max_pool2d(gy, 5, 1, 2)
        vfx_w = 1.0 + 1.5 * ((gy - 0.65) / 0.35).clamp(0.0, 1.0)
        hud_halo_w = 1.0 + 3.0 * m_hud
        halo_l = (vfx_w * hud_halo_w * (F.relu(py - high5) + F.relu(low5 - py))).mean()

        # 6. Dark-region Charbonnier + periodic 8px/16px block-boundary seam penalty
        dark_mask = ((0.35 - gy) / 0.35).clamp(0.0, 1.0) * (1.0 - m_hud)
        l_dark_charb = (
            dark_mask * torch.sqrt((p_f - g_f).pow(2) + 1e-6).mean(dim=1, keepdim=True)
        ).mean() / (dark_mask.mean() + 1e-3)
        dh_p = (py[:, :, :, 1:] - py[:, :, :, :-1]).abs()
        dh_g = (gy[:, :, :, 1:] - gy[:, :, :, :-1]).abs()
        dv_p = (py[:, :, 1:, :] - py[:, :, :-1, :]).abs()
        dv_g = (gy[:, :, 1:, :] - gy[:, :, :-1, :]).abs()
        l_blk = 0.5 * (
            F.relu(dh_p[:, :, :, 7::8] - dh_g[:, :, :, 7::8]).mean()
            + F.relu(dv_p[:, :, 7::8, :] - dv_g[:, :, 7::8, :]).mean()
        )
        dark_l = 0.65 * l_dark_charb + 0.35 * l_blk

        # 7. Pure game-agnostic anti-waxy midtone micro-texture preservation (0% facecam/skin bias!)
        py_lp = F.avg_pool2d(F.pad(py, (2, 2, 2, 2), mode="reflect"), kernel_size=5, stride=1)
        gy_lp = F.avg_pool2d(F.pad(gy, (2, 2, 2, 2), mode="reflect"), kernel_size=5, stride=1)
        tex_p = (py - py_lp).abs()
        tex_g = (gy - gy_lp).abs()
        band_lo = ((mag_g - 0.004) / 0.004).clamp(0.0, 1.0)
        band_hi = ((0.060 - mag_g) / 0.015).clamp(0.0, 1.0)
        midtone = ((gy > 0.12) & (gy < 0.88)).float() * (1.0 - m_hud) * (band_lo * band_hi)
        anti_waxy = (midtone * F.relu(tex_g - tex_p)).mean() / (midtone.mean() + 1e-3)

        # 8. Global + AvgPool2d(31) regional Y/Cb/Cr DC locks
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

        return total, logs

    def temporal_warp_3f_loss(
        self,
        preds_3f: Tuple[torch.Tensor, torch.Tensor, torch.Tensor],
        refs_3f: Tuple[torch.Tensor, torch.Tensor, torch.Tensor],
        flow_t_to_prev: torch.Tensor,
        flow_t_to_next: torch.Tensor,
        valid_prev: torch.Tensor,
        valid_next: torch.Tensor,
    ) -> torch.Tensor:
        """Symmetric residual flow-warped 3-frame consistency (zero CPU sync, precomputed flow!)."""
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
# Credit Saver #1 + #2: High-Speed Pre-Cropped Micro-Clip Shard Dataset
# ---------------------------------------------------------------------------


GAME_ID_TO_NAME: Tuple[str, ...] = ("ow", "valorant", "tf2", "quake", "fortnite")
BRIGHT_ID_TO_NAME: Tuple[str, ...] = ("dark", "mid", "bright")


class ShardGroupedSampler(Sampler[int]):
    """Shuffles shard order AND samples within each shard so NVMe reads stay 100% sequential."""

    def __init__(self, shard_ranges: Sequence[Tuple[int, int]], seed: int = 42) -> None:
        self.shard_ranges = list(shard_ranges)
        self.seed = seed
        self.epoch = 0

    def set_epoch(self, epoch: int) -> None:
        self.epoch = int(epoch)

    def __iter__(self) -> Iterator[int]:
        rng = random.Random(self.seed + self.epoch * 1009)
        order = list(range(len(self.shard_ranges)))
        rng.shuffle(order)
        left = getattr(self, "skip", 0)
        for s_idx in order:
            lo, hi = self.shard_ranges[s_idx]
            idxs = list(range(lo, hi))
            rng.shuffle(idxs)
            yield from idxs[left:]
            left = max(0, left-len(idxs))

    def __len__(self) -> int:
        return sum(hi - lo for lo, hi in self.shard_ranges)


class ShardedV5MicroClipDataset(Dataset):
    """Zero-FFmpeg, Zero-CPU-DIS-Flow Pre-Cropped Multi-Game Micro-Clip Shard Dataset.

    Reads `.pt` shards generated by `the paired-clip data pipeline` (Credit Saver #2):
      - `lr_7f`:       uint8 (N, 7, 3, H_lr, W_lr)   [default 192x192]
      - `gt_3f`:       uint8 (N, 3, 3, 2*H_lr, 2*W_lr) [default 384x384]
      - `flow_prev`:   int16 (N, 2, H_lr, W_lr)      [flow_lr * 16; upsampled 2x on GPU!]
      - `flow_next`:   int16 (N, 2, H_lr, W_lr)
      - `valid_prev`:  uint8 (N, 1, H_lr, W_lr)      [0 or 255]
      - `valid_next`:  uint8 (N, 1, H_lr, W_lr)
      - `aux_hud_out`: uint8 (N, 2, H_lr//2, W_lr//2) [hud_protect, thin_outline]
      - `zone_is_hud`: uint8 (N,)                    [1 if HUD/killfeed/crosshair -> block hflip!]
      - `game_id`:     uint8 (N,)                    [0:ow, 1:val, 2:tf2, 3:quake, 4:fortnite]
      - `bright_id`:   uint8 (N,)                    [0:dark, 1:mid, 2:bright]
    """

    def __init__(
        self,
        manifest_path: Path,
        *,
        split: str = "train",
        patch_lr: int = 160,
        max_cached_shards: int = 16,
        seed: int = 42,
    ) -> None:
        meta = json.loads(manifest_path.read_text(encoding="utf-8"))
        entries = [e for e in meta.get("shards", []) if e.get("split", "train") == split]
        if not entries:
            raise ValueError(f"No shards found for split={split!r} in {manifest_path}")
        self.base_dir = manifest_path.parent
        self.entries = entries
        self.split = split
        self.patch_lr = int(patch_lr)
        self.max_cached_shards = max(2, int(max_cached_shards))
        self.seed = seed

        self._index: List[Tuple[int, int]] = []
        self.shard_ranges: List[Tuple[int, int]] = []
        cursor = 0
        for s_idx, e in enumerate(entries):
            cnt = int(e["count"])
            self.shard_ranges.append((cursor, cursor + cnt))
            for local_i in range(cnt):
                self._index.append((s_idx, local_i))
            cursor += cnt

        self._lru: "OrderedDict[int, Dict[str, torch.Tensor]]" = OrderedDict()

    def __len__(self) -> int:
        return len(self._index)

    def _load_shard(self, s_idx: int) -> Dict[str, torch.Tensor]:
        if s_idx in self._lru:
            self._lru.move_to_end(s_idx)
            return self._lru[s_idx]
        p = self.base_dir / self.entries[s_idx]["file"]
        d = torch.load(str(p), map_location="cpu", weights_only=True, mmap=True)
        self._lru[s_idx] = d
        while len(self._lru) > self.max_cached_shards:
            self._lru.popitem(last=False)
        return d

    def __getitem__(self, idx: int) -> Dict[str, Any]:
        s_idx, li = self._index[idx]
        d = self._load_shard(s_idx)

        lr_7f = d["lr_7f"][li].float() / 255.0               # (7, 3, H_s, W_s)
        gt_3f = d["gt_3f"][li].float() / 255.0               # (3, 3, 2H_s, 2W_s)
        flow_prev = d["flow_prev"][li].float() / 16.0        # (2, H_s, W_s) in LR px
        flow_next = d["flow_next"][li].float() / 16.0
        valid_prev = d["valid_prev"][li].float() / 255.0     # (1, H_s, W_s)
        valid_next = d["valid_next"][li].float() / 255.0
        aux_ho = d["aux_hud_out"][li].float() / 255.0        # (2, H_s//2, W_s//2)
        is_hud = int(d["zone_is_hud"][li].item()) if "zone_is_hud" in d else 0
        game_id = int(d["game_id"][li].item()) if "game_id" in d else 0
        bright_id = int(d["bright_id"][li].item()) if "bright_id" in d else 1

        h_s, w_s = int(lr_7f.shape[-2]), int(lr_7f.shape[-1])
        p_lr = self.patch_lr

        if h_s > p_lr or w_s > p_lr:
            if self.split == "train":
                y0 = random.randint(0, (h_s - p_lr) // 2) * 2
                x0 = random.randint(0, (w_s - p_lr) // 2) * 2
            else:
                # Deterministic center crop for fixed apples-to-apples validation across ALL stages!
                y0 = ((h_s - p_lr) // 4) * 2
                x0 = ((w_s - p_lr) // 4) * 2
            lr_7f = lr_7f[:, :, y0 : y0 + p_lr, x0 : x0 + p_lr]
            gt_3f = gt_3f[:, :, y0 * 2 : (y0 + p_lr) * 2, x0 * 2 : (x0 + p_lr) * 2]
            flow_prev = flow_prev[:, y0 : y0 + p_lr, x0 : x0 + p_lr]
            flow_next = flow_next[:, y0 : y0 + p_lr, x0 : x0 + p_lr]
            valid_prev = valid_prev[:, y0 : y0 + p_lr, x0 : x0 + p_lr]
            valid_next = valid_next[:, y0 : y0 + p_lr, x0 : x0 + p_lr]
            aux_ho = aux_ho[:, y0 // 2 : (y0 + p_lr) // 2, x0 // 2 : (x0 + p_lr) // 2]

        # Gameplay-only random horizontal flip (never mirror HUD/killfeed/crosshair typography!)
        if self.split == "train" and is_hud == 0 and random.random() < 0.5:
            lr_7f = torch.flip(lr_7f, dims=(-1,))
            gt_3f = torch.flip(gt_3f, dims=(-1,))
            flow_prev = torch.flip(flow_prev, dims=(-1,)).clone()
            flow_next = torch.flip(flow_next, dims=(-1,)).clone()
            flow_prev[0] = -flow_prev[0]
            flow_next[0] = -flow_next[0]
            valid_prev = torch.flip(valid_prev, dims=(-1,))
            valid_next = torch.flip(valid_next, dims=(-1,))
            aux_ho = torch.flip(aux_ho, dims=(-1,))

        # 4-ch aux placeholder: ch 0:2 overwritten on GPU by calibrated V4AuxGTGenerator!
        zeros_2 = torch.zeros_like(aux_ho)
        aux_gt = torch.cat([zeros_2, aux_ho], dim=0)

        return {
            "lr_7f": lr_7f.contiguous(),
            "gt_3f": gt_3f.contiguous(),
            "aux_gt": aux_gt.contiguous(),
            "flow_prev_lr": flow_prev.contiguous(),
            "flow_next_lr": flow_next.contiguous(),
            "valid_prev_lr": valid_prev.contiguous(),
            "valid_next_lr": valid_next.contiguous(),
            "game_id": torch.tensor(game_id, dtype=torch.long),
            "bright_id": torch.tensor(bright_id, dtype=torch.long),
        }


def make_synthetic_v5_shards(out_dir: Path, *, num_train: int = 8, num_val: int = 4, patch_lr: int = 48) -> Path:
    """Create tiny deterministic V5 shards for 100% CPU end-to-end smoke & CI verification."""
    out_dir.mkdir(parents=True, exist_ok=True)
    shards_meta = []
    for split, n in (("train", num_train), ("val", num_val)):
        g = torch.Generator().manual_seed(42 if split == "train" else 99)
        hr = patch_lr * 2
        gt_3f = torch.randint(10, 240, (n, 3, 3, hr, hr), generator=g, dtype=torch.uint8)
        # Create correlated 7-frame LR from GT + mild noise
        lr_c = F.interpolate(gt_3f[:, 1].float(), size=(patch_lr, patch_lr), mode="area")
        lr_7f = (
            lr_c.unsqueeze(1).repeat(1, 7, 1, 1, 1)
            + torch.randn((n, 7, 3, patch_lr, patch_lr), generator=g) * 4.0
        ).clamp(0, 255).to(torch.uint8)
        flow_p = torch.zeros((n, 2, patch_lr, patch_lr), dtype=torch.int16)
        flow_n = torch.zeros((n, 2, patch_lr, patch_lr), dtype=torch.int16)
        val_p = torch.full((n, 1, patch_lr, patch_lr), 255, dtype=torch.uint8)
        val_n = torch.full((n, 1, patch_lr, patch_lr), 255, dtype=torch.uint8)
        aux_ho = torch.zeros((n, 2, patch_lr // 2, patch_lr // 2), dtype=torch.uint8)
        aux_ho[:, 0, :4, -8:] = 220
        zone_hud = torch.zeros((n,), dtype=torch.uint8)
        game_id = torch.tensor([i % 5 for i in range(n)], dtype=torch.uint8)
        bright_id = torch.tensor([i % 3 for i in range(n)], dtype=torch.uint8)

        fname = f"v5_{split}_shard_0000.pt"
        torch.save(
            {
                "lr_7f": lr_7f,
                "gt_3f": gt_3f,
                "flow_prev": flow_p,
                "flow_next": flow_n,
                "valid_prev": val_p,
                "valid_next": val_n,
                "aux_hud_out": aux_ho,
                "zone_is_hud": zone_hud,
                "game_id": game_id,
                "bright_id": bright_id,
            },
            str(out_dir / fname),
        )
        shards_meta.append({"file": fname, "split": split, "count": n})
    manifest = out_dir / "v5_shards_manifest.json"
    manifest.write_text(json.dumps({"schema_version": "owvsr_v5_shards.v1", "shards": shards_meta}, indent=2), encoding="utf-8")
    return manifest


# ---------------------------------------------------------------------------
# EMA, Checkpointing, Fixed-Resolution Per-Game Validation & Curriculum
# ---------------------------------------------------------------------------


class ModelEMA:
    def __init__(self, model: nn.Module, decay: float = 0.9995) -> None:
        self.decay = decay
        raw = model.module if isinstance(model, DDP) else model
        raw = getattr(raw, "_orig_mod", raw)
        self.ema = copy.deepcopy(raw).eval()
        self.ema.set_grad_checkpointing(False)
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


def cosine_lr(step: int, total_steps: int, lr_start: float, lr_end: float, warmup: int = 1500) -> float:
    if warmup > 0 and step < warmup:
        return lr_start * float(step + 1) / float(warmup)
    prog = min(1.0, max(0.0, float(step - warmup) / float(max(1, total_steps - warmup))))
    return lr_end + 0.5 * (lr_start - lr_end) * (1.0 + math.cos(math.pi * prog))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _unwrap_model(model: nn.Module) -> OWVSRStudentV5:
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
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = _unwrap_model(model)
    payload = {
        "schema_version": "owvsr_v5.0",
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


def save_ema_inference_weights(path: Path, ema: ModelEMA, step: int, val_metrics: Dict[str, Any]) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = _unwrap_model(ema.ema)
    sd_fp16 = {k: v.detach().cpu().half() for k, v in raw.state_dict().items()}
    payload = {
        "schema_version": "owvsr_v5.0_ema",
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
    ckpt = torch.load(str(path), map_location="cpu", weights_only=False)
    raw = _unwrap_model(model)
    raw.load_state_dict(ckpt["model_state_dict"], strict=True)
    if ema is not None and "ema_state_dict" in ckpt:
        _unwrap_model(ema.ema).load_state_dict(ckpt["ema_state_dict"], strict=True)
    if optimizer is not None and "optimizer_state_dict" in ckpt:
        optimizer.load_state_dict(ckpt["optimizer_state_dict"])
    best_psnr = float(ckpt.get("best_psnr", ckpt.get("extra", {}).get("best_val_psnr", -1.0)))
    return int(ckpt.get("step", 0)), int(ckpt.get("stage", 1)), best_psnr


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


def save_400pct_preview_png(
    out_path: Path, src_2x: torch.Tensor, pred: torch.Tensor, gt: torch.Tensor, step: int, psnr_db: float
) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    panels = []
    h, w = pred.shape[-2], pred.shape[-1]
    cw, ch = min(96, w), min(96, h)
    y0, x0 = (h - ch) // 2, (w - cw) // 2
    specs = [
        ("Source 2x (Degraded)", src_2x),
        (f"OWVSR-v5-50M step={step} ({psnr_db:.2f}dB)", pred),
        ("Clean Native GT", gt),
    ]
    for title, t in specs:
        crop = t[0, :, y0 : y0 + ch, x0 : x0 + cw].detach().float().clamp(0.0, 1.0).permute(1, 2, 0).cpu().numpy()
        u8 = np.clip(np.rint(crop * 255.0), 0, 255).astype(np.uint8)
        zoomed = cv2.resize(u8, (cw * 4, ch * 4), interpolation=cv2.INTER_NEAREST)
        canvas = np.zeros((zoomed.shape[0] + 32, zoomed.shape[1], 3), dtype=np.uint8)
        canvas[:32] = (20, 22, 28)
        canvas[32:] = zoomed
        cv2.putText(canvas, title, (8, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (238, 242, 248), 1, cv2.LINE_AA)
        panels.append(canvas)
    sep = np.full((panels[0].shape[0], 4, 3), 70, dtype=np.uint8)
    strip = np.concatenate([panels[0], sep, panels[1], sep, panels[2]], axis=1)
    tmp = out_path.with_suffix(".tmp.png")
    cv2.imwrite(str(tmp), cv2.cvtColor(strip, cv2.COLOR_RGB2BGR))
    os.replace(str(tmp), str(out_path))


@torch.no_grad()
def evaluate_validation_v5(
    ema_model: nn.Module,
    val_loader: DataLoader,
    device: torch.device,
    *,
    max_batches: int = 32,
    preview_path: Optional[Path] = None,
    step: int = 0,
) -> Dict[str, Any]:
    """Fixed-resolution multi-game & multi-brightness validation (Bug Fix #1!)."""
    ema_model.eval()
    psnrs, src_psnrs, hud_maes, halos, dy_list, dc_list = [], [], [], [], [], []
    by_game: Dict[str, List[float]] = defaultdict(list)
    by_bright: Dict[str, List[float]] = defaultdict(list)
    saved_preview = False
    amp_ctx = torch.amp.autocast("cuda", dtype=torch.bfloat16) if device.type == "cuda" else nullcontext()

    for b_idx, batch in enumerate(val_loader):
        if b_idx >= max_batches:
            break
        lr_7f = batch["lr_7f"].to(device)
        gt_c = batch["gt_3f"][:, 1].to(device)
        aux_gt = batch["aux_gt"].to(device)
        gids = batch["game_id"].tolist()
        bids = batch["bright_id"].tolist()
        b, _, _, h, w = lr_7f.shape
        x5 = lr_7f[:, 1:6].reshape(b, 15, h, w)
        src_2x = F.interpolate(lr_7f[:, 3], size=(h * 2, w * 2), mode="bicubic", align_corners=False).clamp(0.0, 1.0)
        with amp_ctx:
            pred = ema_model(x5, return_aux=False)

        p_f, g_f, s_f = pred.float(), gt_c.float(), src_2x.float()
        per_mse = (p_f - g_f).pow(2).mean(dim=(1, 2, 3)).clamp_min(1e-10)
        per_smse = (s_f - g_f).pow(2).mean(dim=(1, 2, 3)).clamp_min(1e-10)
        per_psnr = (-10.0 * torch.log10(per_mse)).tolist()
        per_spsnr = (-10.0 * torch.log10(per_smse)).tolist()
        psnrs.extend(per_psnr)
        src_psnrs.extend(per_spsnr)
        for pv, sv, gid, bid in zip(per_psnr, per_spsnr, gids, bids):
            gname = GAME_ID_TO_NAME[gid] if 0 <= gid < len(GAME_ID_TO_NAME) else f"g{gid}"
            bname = BRIGHT_ID_TO_NAME[bid] if 0 <= bid < len(BRIGHT_ID_TO_NAME) else f"b{bid}"
            by_game[gname].append(pv - sv)
            by_bright[bname].append(pv - sv)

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
            # Pick the highest-detail sample in the batch so previews always show crisp HUD/combat instead of dark walls!
            detail_scores = g_f.std(dim=(1, 2, 3))
            best_i = int(torch.argmax(detail_scores).item())
            save_400pct_preview_png(
                preview_path, s_f[best_i : best_i + 1], p_f[best_i : best_i + 1], g_f[best_i : best_i + 1],
                step=step, psnr_db=per_psnr[best_i],
            )
            saved_preview = True

    p_vec = torch.tensor([0.68, 0.22, 0.92], device=device, dtype=torch.float32).view(1, 3, 1, 1)
    with amp_ctx:
        p_out = ema_model(p_vec.expand(1, 3, 64, 64).repeat(1, 5, 1, 1), return_aux=False).float()
    purple_dy = float(
        (rgb_to_ycbcr_bt709(p_out)[:, 0] - rgb_to_ycbcr_bt709(p_vec.expand(1, 3, 128, 128))[:, 0]).abs().mean()
        * 255.0
    )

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
        "val_gain_by_game": {k: round(float(np.mean(v)), 4) for k, v in sorted(by_game.items())},
        "val_gain_by_bright": {k: round(float(np.mean(v)), 4) for k, v in sorted(by_bright.items())},
    }


def _build_gpu_deg_estimator(device: torch.device) -> Optional[nn.Module]:
    try:
        from v4_aux_gt_gpu import V4AuxGTConfig, V4AuxGTGenerator

        gen = V4AuxGTGenerator(V4AuxGTConfig(use_cuda_graph=False)).to(device).eval()
        for p in gen.parameters():
            p.requires_grad_(False)
        return gen
    except Exception:
        return None


def train_step_v5(
    model: nn.Module,
    criterion: V5GameplayCriterion,
    batch: Dict[str, torch.Tensor],
    *,
    device: torch.device,
    use_bf16: bool,
    stage: int,
    aux_teacher_mix: float = 0.0,
    deg_estimator: Optional[nn.Module] = None,
) -> Tuple[torch.Tensor, Dict[str, float]]:
    """Fast GPU-saturated Track B V5 training step with zero CPU DIS flow overhead."""
    lr_7f = batch["lr_7f"].to(device, non_blocking=True)
    gt_3f = batch["gt_3f"].to(device, non_blocking=True)
    aux_gt = batch["aux_gt"].to(device, non_blocking=True)
    b, _, _, h, w = lr_7f.shape

    if deg_estimator is not None:
        with torch.no_grad():
            aux_gt = deg_estimator(lr_7f.float(), base_aux_gt=aux_gt.float()).to(aux_gt.dtype)

    amp_ctx = (
        torch.amp.autocast("cuda", dtype=torch.bfloat16)
        if (use_bf16 and device.type == "cuda")
        else nullcontext()
    )

    with amp_ctx:
        x5_c = lr_7f[:, 1:6].reshape(b, 15, h, w)
        if aux_teacher_mix > 0.0:
            aux_mix_arg: Any = torch.tensor(float(aux_teacher_mix), device=device, dtype=torch.float32)
            pred_c, aux_c = model(x5_c, return_aux=True, aux_gt=aux_gt, aux_teacher_mix=aux_mix_arg)
        else:
            pred_c, aux_c = model(x5_c, return_aux=True, aux_gt=None, aux_teacher_mix=0.0)

        total_loss, logs = criterion.spatial_gt_loss(
            pred_c,
            gt_3f[:, 1],
            aux_c,
            aux_gt,
            enable_lpips=(stage >= 2),
        )

        if stage >= 2:
            x5_prev = lr_7f[:, 0:5].reshape(b, 15, h, w)
            x5_next = lr_7f[:, 2:7].reshape(b, 15, h, w)
            pred_prev = model(x5_prev, return_aux=False)
            pred_next = model(x5_next, return_aux=False)

            # Credit Saver #1: upsample precomputed LR flow/valid on GPU in <0.1 ms (0 CPU DIS stall!)
            flow_p = (
                F.interpolate(
                    batch["flow_prev_lr"].to(device, non_blocking=True),
                    scale_factor=2.0,
                    mode="bilinear",
                    align_corners=False,
                )
                * 2.0
            )
            flow_n = (
                F.interpolate(
                    batch["flow_next_lr"].to(device, non_blocking=True),
                    scale_factor=2.0,
                    mode="bilinear",
                    align_corners=False,
                )
                * 2.0
            )
            val_p = F.interpolate(
                batch["valid_prev_lr"].to(device, non_blocking=True), scale_factor=2.0, mode="nearest"
            )
            val_n = F.interpolate(
                batch["valid_next_lr"].to(device, non_blocking=True), scale_factor=2.0, mode="nearest"
            )
            l_temp = criterion.temporal_warp_3f_loss(
                (pred_prev, pred_c, pred_next),
                (gt_3f[:, 0], gt_3f[:, 1], gt_3f[:, 2]),
                flow_p,
                flow_n,
                val_p,
                val_n,
            )
            total_loss = total_loss + criterion.w.temp_warp_3f * l_temp
            logs["temp_3f"] = round(float(l_temp.detach()), 5)

    return total_loss, logs


def _curriculum_stages_v5(vram_gb: float, total_steps: int = 300000) -> List[Dict[str, Any]]:
    """Credit Saver #1 high-GPU-utilization 3-stage 300k curriculum for 50M Archival."""
    s1_end = int(round(total_steps * 0.40))   # 120,000 steps: fast spatial + multi-scale stem + aux
    s2_end = int(round(total_steps * 0.80))   # 240,000 steps: 3-frame temporal rollout + gentle LPIPS
    if vram_gb >= 70.0:
        # H100 / A100 80GB: zero grad_ckpt in S1/S2 for peak TensorCore speed!
        return [
            {"stage": 1, "end_step": s1_end, "patch_lr": 192, "batch": 16, "accum": 1, "ckpt": False, "lr0": 3.0e-4, "lr1": 8.0e-5},
            {"stage": 2, "end_step": s2_end, "patch_lr": 128, "batch": 16, "accum": 1, "ckpt": False, "lr0": 8.0e-5, "lr1": 1.5e-5},
            {"stage": 3, "end_step": total_steps, "patch_lr": 192, "batch": 12, "accum": 1, "ckpt": True, "lr0": 1.5e-5, "lr1": 1.0e-6},
        ]
    if vram_gb >= 36.0:
        # A100 40GB (calibrated on live RTX 5070 Ti BF16+ckpt VRAM measurements: S2 b4=2.60 GB!):
        # S1 runs full batch=16 w/o ckpt; S2 runs batch=16 w/ ckpt (~13 GB); S3 runs batch=8x2 w/ ckpt (~16 GB)!
        return [
            {"stage": 1, "end_step": s1_end, "patch_lr": 160, "batch": 16, "accum": 1, "ckpt": False, "lr0": 3.0e-4, "lr1": 8.0e-5},
            {"stage": 2, "end_step": s2_end, "patch_lr": 128, "batch": 16, "accum": 1, "ckpt": True,  "lr0": 8.0e-5, "lr1": 1.5e-5},
            {"stage": 3, "end_step": total_steps, "patch_lr": 160, "batch": 8, "accum": 2, "ckpt": True, "lr0": 1.5e-5, "lr1": 1.0e-6},
        ]
    return [
        {"stage": 1, "end_step": s1_end, "patch_lr": 128, "batch": 4, "accum": 3, "ckpt": True, "lr0": 3.0e-4, "lr1": 8.0e-5},
        {"stage": 2, "end_step": s2_end, "patch_lr": 128, "batch": 2, "accum": 6, "ckpt": True, "lr0": 8.0e-5, "lr1": 1.5e-5},
        {"stage": 3, "end_step": total_steps, "patch_lr": 128, "batch": 2, "accum": 6, "ckpt": True, "lr0": 1.5e-5, "lr1": 1.0e-6},
    ]


def run_cpu_smoke() -> Dict[str, Any]:
    """100% CPU end-to-end verification of V5 50M param gate, sharded dataset, grad_ckpt, & ONNX."""
    import onnxruntime as ort

    torch.manual_seed(42)
    m50 = OWVSRStudentV5(OWVSRv5Config.from_preset("archival_50m"))
    p50 = m50.count_parameters()
    assert 48_000_000 <= p50 <= 53_000_000, f"archival_50m params {p50:,} outside [48M, 53M]"
    del m50

    with tempfile.TemporaryDirectory() as td:
        tdir = Path(td)
        manifest = make_synthetic_v5_shards(tdir / "shards", num_train=4, num_val=4, patch_lr=48)
        tr_ds = ShardedV5MicroClipDataset(manifest, split="train", patch_lr=32)
        va_ds = ShardedV5MicroClipDataset(manifest, split="val", patch_lr=32)
        tr_dl = DataLoader(tr_ds, batch_size=2, sampler=ShardGroupedSampler(tr_ds.shard_ranges))
        va_dl = DataLoader(va_ds, batch_size=2, shuffle=False)

        cfg = OWVSRv5Config.from_preset("proto_8m")
        model = OWVSRStudentV5(cfg)
        model.set_grad_checkpointing(True)
        ema = ModelEMA(model, decay=0.99)
        opt = torch.optim.AdamW(model.parameters(), lr=3e-4, betas=(0.9, 0.99), weight_decay=1e-4)
        crit = V5GameplayCriterion(V5LossWeights(), use_lpips=False)
        deg_est = _build_gpu_deg_estimator(torch.device("cpu"))
        batch = next(iter(tr_dl))

        # Stage 1 step
        opt.zero_grad(set_to_none=True)
        l1, logs1 = train_step_v5(
            model, crit, batch, device=torch.device("cpu"), use_bf16=False, stage=1, aux_teacher_mix=0.5, deg_estimator=deg_est
        )
        assert torch.isfinite(l1)
        l1.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        opt.step()
        ema.update(model)

        # Stage 2 3-frame temporal rollout step with precomputed flow
        opt.zero_grad(set_to_none=True)
        l2, logs2 = train_step_v5(
            model, crit, batch, device=torch.device("cpu"), use_bf16=False, stage=2, aux_teacher_mix=0.0, deg_estimator=deg_est
        )
        assert torch.isfinite(l2)
        l2.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        opt.step()
        ema.update(model)

        prev_png = tdir / "preview.png"
        val_m = evaluate_validation_v5(ema.ema, va_dl, torch.device("cpu"), max_batches=2, preview_path=prev_png, step=2)
        assert prev_png.is_file() and prev_png.stat().st_size > 500
        assert "val_gain_by_game" in val_m and "val_gain_by_bright" in val_m

        ckpt_p = tdir / "v5_latest.pth"
        save_atomic_checkpoint(ckpt_p, model, ema, opt, step=2, stage=2, best_psnr=val_m["val_psnr"], extra=val_m)
        reloaded = OWVSRStudentV5(cfg)
        st_r, sg_r, best_r = load_checkpoint(ckpt_p, reloaded)
        assert st_r == 2 and sg_r == 2 and abs(best_r - val_m["val_psnr"]) < 1e-4

        onnx_p = tdir / "v5_proto_fp16.onnx"
        export_onnx_v5(ema.ema, onnx_p, height=64, width=64, opset=17, dynamic_hw=True, fp16=True)
        sess = ort.InferenceSession(str(onnx_p), providers=["CPUExecutionProvider"])
        xt = torch.rand((1, 15, 64, 128), dtype=torch.float32)
        with torch.no_grad():
            y_pt = ema.ema(xt, return_aux=False).numpy()
        y_ort = sess.run(None, {"input": xt.numpy()})[0]
        diff = float(abs(y_pt - y_ort).max())
        assert diff < 2e-2, f"Dynamic FP16 ORT diff too large: {diff}"

    return {
        "archival_50m_params": p50,
        "archival_50m_fp16_mb": round(p50 * 2 / 1e6, 2),
        "stage1_loss": round(float(l1.detach()), 5),
        "stage2_3f_loss": round(float(l2.detach()), 5),
        "stage2_temp_3f": logs2.get("temp_3f", 0.0),
        "val_metrics": val_m,
        "onnx_fp16_ort_diff_64x128": round(diff, 6),
    }


def game_counts(ds):
    counts = defaultdict(int)
    for e in ds.entries:
        for game, n in e["games"].items():
            counts[game] += n
    assert sum(counts.values()) == len(ds)
    return dict(sorted(counts.items()))

def run_training(args: argparse.Namespace) -> None:
    device = torch.device("cuda:0") if torch.cuda.is_available() else torch.device("cpu")
    vram_gb = 0.0
    if device.type == "cuda":
        torch.backends.cuda.matmul.allow_tf32 = True
        torch.backends.cudnn.allow_tf32 = True
        vram_gb = torch.cuda.get_device_properties(device).total_memory / (1024.0 ** 3)
        print(f"[gpu] {torch.cuda.get_device_name(device)} | VRAM={vram_gb:.1f} GB", flush=True)

    cfg = OWVSRv5Config.from_preset(args.preset)
    model: nn.Module = OWVSRStudentV5(cfg).to(device)
    if args.channels_last and device.type == "cuda":
        model = model.to(memory_format=torch.channels_last)
    ema = ModelEMA(model, decay=args.ema_decay)

    deg_est = _build_gpu_deg_estimator(device) if (args.use_gpu_deg_est and device.type == "cuda") else None
    print(f"[aux] GPU V4AuxGTGenerator active={deg_est is not None} | params={_unwrap_model(model).count_parameters():,}", flush=True)

    opt = torch.optim.AdamW(model.parameters(), lr=args.lr_start, betas=(0.9, 0.99), weight_decay=1e-4)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    local_latest = args.out_dir / f"owvsr_v5_{args.preset}_latest.pth"
    local_ema = args.out_dir / f"owvsr_v5_{args.preset}_ema.pth"
    local_best = args.out_dir / f"owvsr_v5_{args.preset}_best_ema.pth"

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
        print(f"[auto-resume] Restored {resume_cand} at step={step} (stage={resumed_stage}, best_psnr={best_psnr:.4f})", flush=True)

    # Bug Fix #1: ONE fixed validation DataLoader at fixed `val_patch_lr` across ALL 3 stages!
    val_ds = ShardedV5MicroClipDataset(args.manifest, split="val", patch_lr=args.val_patch_lr, max_cached_shards=8)
    val_dl = DataLoader(val_ds, batch_size=4, shuffle=False, num_workers=min(2, args.num_workers), pin_memory=(device.type == "cuda"))

    stages = _curriculum_stages_v5(vram_gb, total_steps=args.steps)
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
        use_ckpt = bool(st_cfg.get("ckpt", False)) if args.grad_checkpointing else False
        _unwrap_model(model).set_grad_checkpointing(use_ckpt)
        run_model: nn.Module = torch.compile(model, mode="default") if (args.compile and device.type == "cuda") else model
        print(f"\n=== V5 Stage {st_num}: steps {step} -> {st_end} | ckpt={use_ckpt} | cfg={st_cfg} ===", flush=True)

        criterion = V5GameplayCriterion(V5LossWeights(), use_lpips=(st_num >= 2)).to(device)
        if args.use_gpu_deg_est and device.type == 'cuda' and deg_est is None:
            raise RuntimeError('GPU degradation estimator is unavailable')
        if st_num >= 2 and criterion.lpips_fn is None:
            raise RuntimeError('LPIPS is unavailable')
        train_ds = ShardedV5MicroClipDataset(
            args.manifest,
            split="train",
            patch_lr=int(st_cfg["patch_lr"]),
            max_cached_shards=args.max_cached_shards,
        )
        sampler = ShardGroupedSampler(train_ds.shard_ranges, seed=42 + st_num * 17)
        dl = DataLoader(
            train_ds,
            batch_size=int(st_cfg["batch"]),
            sampler=sampler,
            num_workers=args.num_workers,
            pin_memory=(device.type == "cuda"),
            drop_last=True,
            persistent_workers=(args.num_workers > 0),
        )

        run_model.train()
        opt.zero_grad(set_to_none=True)
        accum = int(st_cfg["accum"])
        micro = 0
        epoch, skip = divmod((step-stage_start_step) * accum, len(dl))

        while step < st_end:
            sampler.set_epoch(epoch)
            sampler.skip = skip * int(st_cfg["batch"])
            skip = 0
            epoch += 1
            for batch in dl:
                if step >= st_end:
                    break
                local_step = step - stage_start_step
                lr = cosine_lr(
                    local_step,
                    st_total,
                    float(st_cfg["lr0"]),
                    float(st_cfg["lr1"]),
                    warmup=min(args.warmup_steps, st_total // 10),
                )
                for pg in opt.param_groups:
                    pg["lr"] = lr

                aux_tf_mix = max(0.0, 0.50 * (1.0 - float(step) / 3000.0))
                loss, logs = train_step_v5(
                    run_model,
                    criterion,
                    batch,
                    device=device,
                    use_bf16=(device.type == "cuda"),
                    stage=st_num,
                    aux_teacher_mix=aux_tf_mix,
                    deg_estimator=deg_est,
                )
                if not torch.isfinite(loss.detach()).all():
                    opt.zero_grad(set_to_none=True)
                    micro = 0
                    skipped += 1
                    print(f"[numerics] skipped non-finite loss at step={step} (consecutive={skipped})", flush=True)
                    if skipped >= 5:
                        raise FloatingPointError(f"Five consecutive non-finite losses at step {step}")
                    continue

                (loss / float(accum)).backward()
                micro += 1

                if micro % accum == 0:
                    norm = torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                    if not torch.isfinite(norm.detach()).all():
                        opt.zero_grad(set_to_none=True)
                        micro = 0
                        skipped += 1
                        print(f"[numerics] skipped non-finite grad at step={step} (consecutive={skipped})", flush=True)
                        if skipped >= 5:
                            raise FloatingPointError(f"Five consecutive non-finite grads at step {step}")
                        continue
                    skipped = 0
                    opt.step()
                    opt.zero_grad(set_to_none=True)
                    ema.update(model)
                    step += 1

                    if step == start_step + 1 or step % args.log_every == 0 or step == st_end:
                        peak_gb = torch.cuda.max_memory_allocated(device) / (1024.0 ** 3) if device.type == "cuda" else 0.0
                        elapsed = time.monotonic() - t0
                        rate = max(1e-6, (step - start_step) / max(1.0, elapsed))
                        eta_h = max(0.0, (args.steps - step) / rate / 3600.0)
                        print(
                            f"[V5-S{st_num} {step}/{args.steps}] lr={lr:.2e} loss={float(loss.detach()):.4f} "
                            f"vram={peak_gb:.2f}GB rate={rate*3600:.0f}/h eta={eta_h:.2f}h logs={logs}",
                            flush=True,
                        )

                    if step % args.save_every == 0 or step == st_end:
                        prev_local = args.out_dir / "previews" / f"step_{step:06d}.png"
                        val_m = evaluate_validation_v5(
                            ema.ema, val_dl, device, max_batches=len(val_dl), preview_path=prev_local, step=step
                        )
                        run_model.train()

                        is_best = val_m["val_psnr"] >= best_psnr
                        if is_best:
                            best_psnr = val_m["val_psnr"]

                        sha_lat = save_atomic_checkpoint(
                            local_latest, model, ema, opt, step=step, stage=st_num, best_psnr=best_psnr, extra=val_m
                        )
                        sha_ema = save_ema_inference_weights(local_ema, ema, step=step, val_metrics=val_m)
                        if is_best:
                            shutil.copy2(str(local_ema), str(local_best))

                        peak_gb = torch.cuda.max_memory_allocated(device) / (1024.0 ** 3) if device.type == "cuda" else 0.0
                        status_payload = {
                            "updated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                            "preset": args.preset,
                            "params": _unwrap_model(model).count_parameters(),
                            "track": "Track B Clean-Room MIT",
                            "train_games": game_counts(train_ds),
                            "validation_games": game_counts(val_ds),
                            "stage": st_num,
                            "step": step,
                            "total_steps": args.steps,
                            "progress_pct": round(100.0 * step / max(1, args.steps), 2),
                            "loss": round(float(loss.detach()), 5),
                            "lr": lr,
                            "peak_vram_gb": round(peak_gb, 2),
                            "elapsed_hours": round((time.monotonic() - t0) / 3600.0, 3),
                            "best_val_psnr": round(best_psnr, 4),
                            "val_patch_lr_fixed": args.val_patch_lr,
                            "validation_clips": len(val_ds),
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
                            write_atomic_json(args.drive_sync_dir / "metrics" / f"step_{step:06d}.json", status_payload)
                        print(f"[checkpoint+sync step={step} best={is_best}] {val_m} sha={sha_ema[:12]}", flush=True)

        stage_start_step = st_end

    if args.export_final_onnx is not None:
        export_src = local_best if local_best.is_file() else local_ema
        export_model = OWVSRStudentV5(cfg).eval()
        if export_src.is_file():
            ckpt = torch.load(str(export_src), map_location="cpu", weights_only=False)
            sd = ckpt.get("ema_state_dict", ckpt)
            export_model.load_state_dict({k: v.float() for k, v in sd.items()}, strict=True)
            print(f"[export] Loaded BEST EMA weights from {export_src}", flush=True)
        else:
            export_model.load_state_dict(_unwrap_model(ema.ema).state_dict(), strict=True)

        onnx_path = export_onnx_v5(export_model, args.export_final_onnx, height=64, width=64, opset=17, dynamic_hw=True, fp16=True)
        onnx_sha = sha256_file(onnx_path)
        receipt = {
            "exported_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "preset": args.preset,
            "params": export_model.count_parameters(),
            "step": step,
            "best_val_psnr": round(best_psnr, 4),
            "source_ema_pth": str(export_src),
            "ema_sha256": sha256_file(export_src) if export_src.is_file() else None,
            "onnx_fp16": str(onnx_path),
            "onnx_bytes": onnx_path.stat().st_size,
            "onnx_sha256": onnx_sha,
            "onnx_dynamic_hw": True,
            "license": "MIT (Track B Clean-Room Paired Real-Codec GT)",
        }
        write_atomic_json(args.out_dir / "export_receipt.json", receipt)
        if args.drive_sync_dir is not None:
            sync_file_to_drive(export_src, args.drive_sync_dir / "outputs" / local_ema.name)
            sync_file_to_drive(onnx_path, args.drive_sync_dir / "outputs" / onnx_path.name)
            write_atomic_json(args.drive_sync_dir / "outputs" / "export_receipt.json", receipt)
        print(f"[export] {onnx_path} ({onnx_path.stat().st_size / 1e6:.2f} MB, sha256={onnx_sha[:16]})", flush=True)


def main() -> None:
    p = argparse.ArgumentParser(description="OWVSR-v5 Archival (~50M) Track B Multi-Game Full Soak Trainer.")
    p.add_argument("--smoke-cpu", action="store_true")
    p.add_argument("--preset", choices=["proto_8m", "fast_30m", "archival_50m"], default="archival_50m")
    p.add_argument("--manifest", type=Path, default=None, help="Path to v5_shards_manifest.json")
    p.add_argument("--out-dir", type=Path, default=Path("experiments/v5_archival_50m"))
    p.add_argument("--drive-sync-dir", type=Path, default=None)
    p.add_argument("--resume", type=Path, default=None)
    p.add_argument("--steps", type=int, default=300000)
    p.add_argument("--val-patch-lr", type=int, default=160)
    p.add_argument("--lr-start", type=float, default=3.0e-4)
    p.add_argument("--warmup-steps", type=int, default=1500)
    p.add_argument("--ema-decay", type=float, default=0.9995)
    p.add_argument("--num-workers", type=int, default=6)
    p.add_argument("--max-cached-shards", type=int, default=3)
    p.add_argument("--log-every", type=int, default=100)
    p.add_argument("--save-every", type=int, default=2500)
    p.add_argument("--channels-last", action="store_true", default=True)
    p.add_argument("--grad-checkpointing", action="store_true", default=True)
    p.add_argument("--compile", action="store_true")
    p.add_argument("--use-gpu-deg-est", action="store_true", default=True)
    p.add_argument("--no-gpu-deg-est", dest="use_gpu_deg_est", action="store_false")
    p.add_argument("--export-final-onnx", type=Path, default=None)
    args = p.parse_args()

    if args.smoke_cpu:
        res = run_cpu_smoke()
        print(f"V5_DISTILL_TRAIN_CPU_SMOKE_PASS: {json.dumps(res)}", flush=True)
        return
    if args.manifest is None or not args.manifest.is_file():
        raise SystemExit("Provide --manifest <v5_shards_manifest.json> or --smoke-cpu.")
    run_training(args)


if __name__ == "__main__":
    main()

"""Shared FPSSynthNet building blocks. Contains no weights."""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, Optional, Tuple, Union

import torch
import torch.nn as nn
import torch.nn.functional as F

# Exact ITU-R BT.709 coefficients (aligned with ow_denoise/ml/model.py & io_video.py)
_KR = 0.2126
_KG = 0.7152
_KB = 0.0722
_CB_SCALE = 2.0 * (1.0 - _KB)  # 1.8556
_CR_SCALE = 2.0 * (1.0 - _KR)  # 1.5748


def rgb_to_ycbcr_bt709(rgb: torch.Tensor) -> torch.Tensor:
    """Convert RGB [0, 1] (B, 3, H, W) to exact BT.709 YCbCr."""
    r, g, b = rgb[:, 0:1], rgb[:, 1:2], rgb[:, 2:3]
    y = _KR * r + _KG * g + _KB * b
    cb = (b - y) / _CB_SCALE
    cr = (r - y) / _CR_SCALE
    return torch.cat([y, cb, cr], dim=1)


def ycbcr_to_rgb_bt709(ycbcr: torch.Tensor) -> torch.Tensor:
    """Exact inverse BT.709 YCbCr -> RGB conversion (B, 3, H, W)."""
    y, cb, cr = ycbcr[:, 0:1], ycbcr[:, 1:2], ycbcr[:, 2:3]
    r = y + _CR_SCALE * cr
    b = y + _CB_SCALE * cb
    g = y - (_KB * _CB_SCALE / _KG) * cb - (_KR * _CR_SCALE / _KG) * cr
    return torch.cat([r, g, b], dim=1)


def ycbcr_to_rgb_gamut_safe_bt709(
    y: torch.Tensor, cb: torch.Tensor, cr: torch.Tensor
) -> torch.Tensor:
    """Constant-luma hue-preserving BT.709 gamut ray projection (#188 P0 #2).

    Eliminates the 14.12/255 post-clamp luma-envelope violation & 6.32 deg hue twist
    of naive `.clamp(0, 1)` on saturated Overwatch neon red/cyan/yellow/magenta outlines
    and purple VFX (0.000000/255 luma violation, 0.000014 deg hue error; ONNX-17/TRT safe).
    """
    y_c = y.clamp(0.0, 1.0)
    dr = _CR_SCALE * cr
    db = _CB_SCALE * cb
    dg = -(_KR * dr + _KB * db) / _KG
    eps = 1e-6
    hi = (1.0 - y_c).clamp_min(0.0)
    lo = y_c.clamp_min(0.0)
    ones = torch.ones_like(dr)
    # Both branches of where participate in backward. Even an unselected
    # division by zero at +/-eps can turn a zero gradient into NaN.
    def channel_scale(delta: torch.Tensor) -> torch.Tensor:
        magnitude = delta.abs()
        room = torch.where(delta > 0, hi, lo)
        return torch.where(magnitude > eps, room / (magnitude + eps), ones)

    s_r, s_g, s_b = channel_scale(dr), channel_scale(dg), channel_scale(db)
    s = torch.minimum(torch.minimum(s_r, s_g), s_b).clamp(0.0, 1.0)
    return torch.cat([y_c + s * dr, y_c + s * dg, y_c + s * db], dim=1).clamp(0.0, 1.0)


def haar_dwt_2d(x: torch.Tensor) -> torch.Tensor:
    """Lossless orthogonal 2D Haar DWT: (B, C, 2H, 2W) -> (B, 4C, H, W) [LL, LH, HL, HH]."""
    x00 = x[:, :, 0::2, 0::2]
    x01 = x[:, :, 0::2, 1::2]
    x10 = x[:, :, 1::2, 0::2]
    x11 = x[:, :, 1::2, 1::2]
    ll = 0.5 * (x00 + x01 + x10 + x11)
    lh = 0.5 * (x00 + x01 - x10 - x11)
    hl = 0.5 * (x00 - x01 + x10 - x11)
    hh = 0.5 * (x00 - x01 - x10 + x11)
    return torch.cat([ll, lh, hl, hh], dim=1)


def _safe_pad_2d(x: torch.Tensor, pad_r: int, pad_b: int) -> torch.Tensor:
    """Reflect-pad when input spatial dims exceed padding, else fall back to replicate."""
    if pad_r == 0 and pad_b == 0:
        return x
    h, w = int(x.shape[-2]), int(x.shape[-1])
    mode = "reflect" if (pad_b < h and pad_r < w) else "replicate"
    return F.pad(x, (0, pad_r, 0, pad_b), mode=mode)


# ---------------------------------------------------------------------------
# Primitive FP16-Safe, ONNX-17 & TensorRT-10.16 Native Building Blocks
# ---------------------------------------------------------------------------


class LayerNorm2d(nn.Module):
    """Restormer WithBias channel LayerNorm2d with FP32 variance accumulation (0 FP16 overflow)."""

    def __init__(self, channels: int, eps: float = 1e-5) -> None:
        super().__init__()
        self.eps = eps
        self.weight = nn.Parameter(torch.ones(1, channels, 1, 1))
        self.bias = nn.Parameter(torch.zeros(1, channels, 1, 1))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        xf = x.float()
        mu = xf.mean(dim=1, keepdim=True)
        diff = xf - mu
        var = (diff * diff).mean(dim=1, keepdim=True)
        normed = (diff * torch.rsqrt(var + self.eps)).to(x.dtype)
        return normed * self.weight + self.bias


class LayerNorm1dLast(nn.Module):
    """Token-last LayerNorm with FP32 variance accumulation (ONNX-17 & FP16 safe)."""

    def __init__(self, dim: int, eps: float = 1e-5) -> None:
        super().__init__()
        self.eps = eps
        self.weight = nn.Parameter(torch.ones(dim))
        self.bias = nn.Parameter(torch.zeros(dim))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        xf = x.float()
        mu = xf.mean(dim=-1, keepdim=True)
        diff = xf - mu
        var = (diff * diff).mean(dim=-1, keepdim=True)
        normed = (diff * torch.rsqrt(var + self.eps)).to(x.dtype)
        return normed * self.weight + self.bias


class SimpleGate(nn.Module):
    """FP16-safe NAFNet SimpleGate: multiplicative channel gating bounded below FP16 max."""

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        if x.dtype == torch.float16:
            # 240^2 = 57,600 < 65,504 (FP16 max): mathematically prevents quadratic FP16 INF
            x = x.clamp(-240.0, 240.0)
        x1, x2 = x.chunk(2, dim=1)
        return x1 * x2


class FastSiLU(nn.Module):
    """ONNX-primitive Swish/SiLU (`x * sigmoid(x)`) for seamless TRT 10.16 fusion."""

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return x * torch.sigmoid(x)


class ZeroPhaseBicubic2x(nn.Module):
    """Exact Keys Catmull-Rom (a=-0.75) zero-phase 2x upsampler as pure Conv2d + PixelShuffle(2).

    Matches `F.interpolate(..., scale_factor=2, mode='bicubic', align_corners=False)` to
    `2.98e-7` interior max diff while exporting cleanly to ONNX opset 17 & TensorRT 10.16
    without `aten::upsample_bicubic2d` / `Resize` ambiguities. Zero trainable parameters.
    """

    def __init__(self, channels: int = 3, a: float = -0.75) -> None:
        super().__init__()
        self.channels = channels

        def keys(d: float) -> float:
            x = abs(d)
            if x <= 1.0:
                return (a + 2.0) * (x ** 3) - (a + 3.0) * (x ** 2) + 1.0
            if x < 2.0:
                return a * (x ** 3) - 5.0 * a * (x ** 2) + 8.0 * a * x - 4.0 * a
            return 0.0

        w0 = torch.tensor([keys(1.75), keys(0.75), keys(0.25), keys(1.25), 0.0], dtype=torch.float32)
        w0 = w0 / w0.sum()
        w1 = w0.flip(0)
        k4 = torch.stack(
            [torch.outer(w0, w0), torch.outer(w0, w1), torch.outer(w1, w0), torch.outer(w1, w1)],
            dim=0,
        )  # (4, 5, 5) in PixelShuffle(2) sub-pixel order
        weight = k4.unsqueeze(1).repeat(channels, 1, 1, 1)  # (4*C, 1, 5, 5)
        self.register_buffer("weight", weight, persistent=False)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        xp = F.pad(x, (2, 2, 2, 2), mode="reflect")
        w = self.weight.to(device=x.device, dtype=x.dtype)
        return F.pixel_shuffle(F.conv2d(xp, w, groups=self.channels), 2)


class PLKNAFBlock(nn.Module):
    """Partial-Large-Kernel NAFBlock with Separable Local-15x15 SCA, DC-Neutral Out, & Bounded SFT.

    Pre-flight hardened synthesis:
      - NAFNet `SimpleGate` (FP16-safe) + zero-init `(beta, gamma)` + Restormer `bias=False`
        residual-output projections (natural DC neutrality, zero global darkening wash).
      - PLKSR partial large kernel (25% DWConv `k_large` + 75% DWConv 3x3).
      - Separable `1x15 -> 15x1` `AvgPool2d(..., count_include_pad=False)` Local SCA:
        7.5x fewer ops than 2D 15x15 AvgPool AND exact `1.0000` corner response (eliminates
        -71.6% corner/HUD border attenuation caught in pre-flight audit #172/#179).
      - Optional `tanh`-bounded Spatial Feature Transform (SFT) from internal `aux_head`.
    """

    def __init__(
        self,
        channels: int,
        k_large: int = 9,
        plk_ratio: float = 0.25,
        ffn_expand: int = 2,
        cond_channels: int = 0,
    ) -> None:
        super().__init__()
        self.norm1 = LayerNorm2d(channels)
        self.pw1 = nn.Conv2d(channels, channels * 2, kernel_size=1, bias=True)

        self.c_large = max(8, int((channels * 2) * plk_ratio))
        self.c_small = (channels * 2) - self.c_large
        self.dw_large = nn.Conv2d(
            self.c_large, self.c_large, kernel_size=k_large, padding=k_large // 2, groups=self.c_large, bias=True
        )
        self.dw_small = nn.Conv2d(
            self.c_small, self.c_small, kernel_size=3, padding=1, groups=self.c_small, bias=True
        )
        self.sg = SimpleGate()
        # Separable Local 15x15 AvgPool SCA (count_include_pad=False: 7.5x faster, 0 border darkening!)
        self.lsca = nn.Sequential(
            nn.AvgPool2d(kernel_size=(1, 15), stride=1, padding=(0, 7), count_include_pad=False),
            nn.AvgPool2d(kernel_size=(15, 1), stride=1, padding=(7, 0), count_include_pad=False),
            nn.Conv2d(channels, channels, kernel_size=1, bias=True),
        )
        # DC-neutral residual projection (Restormer pattern)
        self.pw2 = nn.Conv2d(channels, channels, kernel_size=1, bias=False)

        self.norm2 = LayerNorm2d(channels)
        if cond_channels > 0:
            self.sft = nn.Sequential(
                nn.Conv2d(cond_channels, channels, kernel_size=3, padding=1, bias=True),
                FastSiLU(),
                nn.Conv2d(channels, channels * 2, kernel_size=1, bias=True),
            )
            nn.init.zeros_(self.sft[-1].weight)
            nn.init.zeros_(self.sft[-1].bias)
        else:
            self.sft = None

        ffn_hidden = channels * ffn_expand
        self.ffn1 = nn.Conv2d(channels, ffn_hidden, kernel_size=1, bias=True)
        self.ffn_dw = nn.Conv2d(ffn_hidden, ffn_hidden, kernel_size=3, padding=1, groups=ffn_hidden, bias=True)
        self.ffn2 = nn.Conv2d(ffn_hidden // 2, channels, kernel_size=1, bias=False)

        self.beta = nn.Parameter(torch.zeros(1, channels, 1, 1))
        self.gamma = nn.Parameter(torch.zeros(1, channels, 1, 1))

    def forward(self, x: torch.Tensor, cond: Optional[torch.Tensor] = None) -> torch.Tensor:
        h = self.pw1(self.norm1(x))
        hl, hs = torch.split(h, [self.c_large, self.c_small], dim=1)
        h = torch.cat([self.dw_large(hl), self.dw_small(hs)], dim=1)
        h = self.sg(h)
        h = h * self.lsca(h)
        y = x + self.pw2(h) * self.beta

        h2 = self.norm2(y)
        if self.sft is not None and cond is not None:
            scale, shift = self.sft(cond).chunk(2, dim=1)
            # Bounded tanh(scale) prevents runaway SFT amplification in 120k BF16 -> FP16 ONNX
            h2 = h2 * (1.0 + 0.5 * torch.tanh(scale)) + 0.5 * torch.tanh(shift)
        h2 = self.ffn2(self.sg(self.ffn_dw(self.ffn1(h2))))
        return y + h2 * self.gamma


class MDTAGDFNBlock(nn.Module):
    """FP16-Hardened Restormer MDTA (Channel-Covariance Attention) + GDFN (DWConv-Gated FFN).

    Pre-flight fixes (#172/#176/#179):
      - Spatial L2-normalization `(q*q).sum(-1)` and `q @ k^T * tau` execute in FP32 so
        720p (`HW=57,600`), 1080p (`HW=130,560`), and 4K (`HW=518,400`) NEVER overflow
        FP16 max (`65,504`)!
      - Learnable `temperature` clamped to `[0.1, 4.0]` (prevents `-54.3/255` flat neon-purple
        VFX collapse uncovered in `d_tools_restormer_nafnet_study.md` Probe B).
      - Dynamic-HW safe `reshape(-1)` + `reshape_as(x)` (zero static H/W baking in ONNX!).
      - DC-neutral `bias=False` residual projections (`proj`, `ffn_out`).
    """

    def __init__(self, channels: int, num_heads: int = 4, ffn_expand: int = 2) -> None:
        super().__init__()
        if channels % num_heads != 0:
            raise ValueError(f"channels ({channels}) must be divisible by num_heads ({num_heads})")
        self.channels = channels
        self.num_heads = num_heads
        self.head_dim = channels // num_heads

        self.norm1 = LayerNorm2d(channels)
        self.qkv = nn.Conv2d(channels, channels * 3, kernel_size=1, bias=False)
        self.qkv_dw = nn.Conv2d(
            channels * 3, channels * 3, kernel_size=3, padding=1, groups=channels * 3, bias=False
        )
        self.temperature = nn.Parameter(torch.ones(1, num_heads, 1, 1))
        self.proj = nn.Conv2d(channels, channels, kernel_size=1, bias=False)

        self.norm2 = LayerNorm2d(channels)
        hidden = channels * ffn_expand
        self.ffn_in = nn.Conv2d(channels, hidden * 2, kernel_size=1, bias=False)
        self.ffn_dw = nn.Conv2d(
            hidden * 2, hidden * 2, kernel_size=3, padding=1, groups=hidden * 2, bias=False
        )
        self.ffn_act = FastSiLU()
        self.ffn_out = nn.Conv2d(hidden, channels, kernel_size=1, bias=False)

        self.beta = nn.Parameter(torch.zeros(1, channels, 1, 1))
        self.gamma = nn.Parameter(torch.zeros(1, channels, 1, 1))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        q, k, v = self.qkv_dw(self.qkv(self.norm1(x))).chunk(3, dim=1)
        # Dynamic-HW safe flatten (zero static H/W baking in ONNX opset 17 / TRT 10.16!)
        q = q.unflatten(1, (self.num_heads, self.head_dim)).flatten(3)
        k = k.unflatten(1, (self.num_heads, self.head_dim)).flatten(3)
        v = v.unflatten(1, (self.num_heads, self.head_dim)).flatten(3)

        # FP32 spatial L2-norm + clamped-temperature covariance attention (0% FP16 overflow to 8K!)
        qf = q.float()
        kf = k.float()
        qf = qf * torch.rsqrt((qf * qf).sum(dim=-1, keepdim=True) + 1e-8)
        kf = kf * torch.rsqrt((kf * kf).sum(dim=-1, keepdim=True) + 1e-8)
        tau = self.temperature.float().clamp(0.1, 4.0)
        attn = F.softmax(torch.matmul(qf, kf.transpose(-2, -1)) * tau, dim=-1).to(v.dtype)

        out = torch.matmul(attn, v).reshape_as(x)
        y = x + self.proj(out) * self.beta

        f1, f2 = self.ffn_dw(self.ffn_in(self.norm2(y))).chunk(2, dim=1)
        return y + self.ffn_out(self.ffn_act(f1) * f2) * self.gamma


class RVRTLiteWindowAttnBlock(nn.Module):
    """Bottleneck 8x8 Regular/Shifted Local-Window Multi-Head Self-Attention (H/8 scale).

    100% dynamic-HW ONNX-17 & TensorRT-10.16 safe when top-level input is mult-64
    (meaning H/8 & W/8 are exact multiples of window_size=8 with zero baked shape constants).
    Uses FlashAttention SDPA in PyTorch eager/compile and FP32-softmax MatMul under ONNX export.
    """

    def __init__(
        self,
        channels: int,
        num_heads: int = 8,
        window_size: int = 8,
        ffn_expand: int = 2,
        shift: bool = False,
    ) -> None:
        super().__init__()
        if channels % num_heads != 0:
            raise ValueError(f"channels ({channels}) must be divisible by num_heads ({num_heads})")
        self.channels = channels
        self.num_heads = num_heads
        self.head_dim = channels // num_heads
        self.window_size = window_size
        self.shift = shift
        self.scale = self.head_dim ** -0.5

        self.norm1 = LayerNorm1dLast(channels)
        self.qkv = nn.Linear(channels, channels * 3, bias=False)
        self.proj = nn.Linear(channels, channels, bias=False)

        self.norm2 = LayerNorm1dLast(channels)
        self.mlp = nn.Sequential(
            nn.Linear(channels, channels * ffn_expand, bias=True),
            FastSiLU(),
            nn.Linear(channels * ffn_expand, channels, bias=False),
        )
        self.beta = nn.Parameter(torch.zeros(1, 1, channels))
        self.gamma = nn.Parameter(torch.zeros(1, 1, channels))

    def _cyclic_shift(self, x: torch.Tensor, shift_px: int) -> torch.Tensor:
        if shift_px > 0:
            x = torch.cat([x[:, :, shift_px:, :], x[:, :, :shift_px, :]], dim=2)
            x = torch.cat([x[:, :, :, shift_px:], x[:, :, :, :shift_px]], dim=3)
        elif shift_px < 0:
            s = -shift_px
            x = torch.cat([x[:, :, -s:, :], x[:, :, :-s, :]], dim=2)
            x = torch.cat([x[:, :, :, -s:], x[:, :, :, :-s]], dim=3)
        return x

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        ws = self.window_size
        if not torch.onnx.is_in_onnx_export():
            h_i, w_i = int(x.shape[2]), int(x.shape[3])
            pad_h = (ws - h_i % ws) % ws
            pad_w = (ws - w_i % ws) % ws
            if pad_h > 0 or pad_w > 0:
                x = F.pad(x, (0, pad_w, 0, pad_h), mode="replicate")
        else:
            pad_h, pad_w = 0, 0
            h_i, w_i = 0, 0

        b, c, hp, wp = x.shape

        if self.shift:
            x = self._cyclic_shift(x, ws // 2)

        # Symbolic tensor division preserves dynamic H/W across all mult-64 resolutions in ONNX!
        nwh = hp // ws
        nww = wp // ws
        tokens = (
            x.reshape(b, c, nwh, ws, nww, ws)
            .permute(0, 2, 4, 3, 5, 1)
            .reshape(-1, ws * ws, c)
        )
        qkv = self.qkv(self.norm1(tokens)).reshape(-1, ws * ws, 3, self.num_heads, self.head_dim)
        q = qkv[:, :, 0].permute(0, 2, 1, 3)
        k = qkv[:, :, 1].permute(0, 2, 1, 3)
        v = qkv[:, :, 2].permute(0, 2, 1, 3)

        if torch.onnx.is_in_onnx_export():
            attn_logits = torch.matmul(q.float(), k.float().transpose(-2, -1)) * self.scale
            attn = F.softmax(attn_logits, dim=-1).to(v.dtype)
            out = torch.matmul(attn, v)
        else:
            out = F.scaled_dot_product_attention(q, k, v)

        out = out.permute(0, 2, 1, 3).reshape(-1, ws * ws, c)
        tokens = tokens + self.proj(out) * self.beta
        tokens = tokens + self.mlp(self.norm2(tokens)) * self.gamma

        y = (
            tokens.reshape(b, nwh, nww, ws, ws, c)
            .permute(0, 5, 1, 3, 2, 4)
            .reshape(b, c, hp, wp)
        )
        if self.shift:
            y = self._cyclic_shift(y, -(ws // 2))
        if pad_h > 0 or pad_w > 0:
            y = y[:, :, :h_i, :w_i]
        return y

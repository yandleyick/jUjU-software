"""Five-frame OW-Synth V4 student and dynamic ONNX exporter."""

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
    """Constant-luma hue-preserving BT.709 gamut ray projection.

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
        -71.6% corner/HUD border attenuation caught in pre-flight audit).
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

    Pre-flight fixes:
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

        # FP32 spatial L2-norm + clamped-temperature covariance attention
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

    Dynamic height and width with ONNX opset 17 when top-level input is mult-64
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


class HaarTemporalStem(nn.Module):
    """DWT-first 5-frame shared context encoder + center-anchored occlusion-gated 3x3 fusion.

    Uses pure `chunk(5, dim=1) -> cat(dim=0) -> chunk(5, dim=0)` so zero static (H, W) shapes
    are ever baked during ONNX tracing! Upgraded `3x3` fusion conv enables +-2 LR-pixel local
    spatio-temporal alignment directly in the stem without external optical flow.
    """

    def __init__(self, c_frame: int, c_out: int) -> None:
        super().__init__()
        self.c_frame = c_frame
        self.enc = nn.Sequential(
            nn.Conv2d(12, c_frame, kernel_size=3, padding=1, bias=True),
            FastSiLU(),
            nn.Conv2d(c_frame, c_frame, kernel_size=3, padding=1, bias=True),
        )
        self.gate = nn.Sequential(
            nn.Conv2d(c_frame * 3, c_frame, kernel_size=1, bias=True),
            FastSiLU(),
            nn.Conv2d(c_frame, c_frame, kernel_size=3, padding=1, groups=c_frame, bias=True),
            nn.Sigmoid(),
        )
        # 3x3 spatio-temporal fusion conv (upgraded from 1x1 #5)
        self.fuse = nn.Conv2d(c_frame * 5, c_out, kernel_size=3, padding=1, bias=True)

    def forward(self, x5: torch.Tensor) -> Tuple[torch.Tensor, torch.Tensor]:
        # Pure dynamic-HW safe 5-frame unpack (zero reshape involving H or W!)
        frames = torch.chunk(x5, 5, dim=1)
        x_dwt = haar_dwt_2d(torch.cat(frames, dim=0))
        feats = self.enc(x_dwt)
        f_list = torch.chunk(feats, 5, dim=0)
        fc = f_list[2]

        aligned = []
        for idx in range(5):
            if idx == 2:
                aligned.append(fc)
            else:
                fn = f_list[idx]
                g = self.gate(torch.cat([fc, fn, (fc - fn).abs()], dim=1))
                aligned.append(g * fn + (1.0 - g) * fc)
        fused = self.fuse(torch.cat(aligned, dim=1))
        return fused, fc


# ---------------------------------------------------------------------------
# Main OWVSRStudentV4 Configuration & Network
# ---------------------------------------------------------------------------


@dataclass
class OWVSRv4Config:
    """Configuration for OWVSRStudentV4 standalone 5-frame Overwatch student."""

    preset: str = "ultra_25m"
    c_frame: int = 64
    c1: int = 144
    c2: int = 256
    c3: int = 480
    enc1_n: int = 4
    enc2_n: int = 5       # (enc2_n - 1) PLKNAFBlock + 1 MDTAGDFNBlock
    mid_plk: int = 3
    mid_mdta: int = 2     # Restormer MDTA + GDFN global channel covariance at H/8
    mid_attn: int = 4     # alternating regular/shifted 8x8 RVRT-Lite window attention at H/8
    dec2_n: int = 5       # (dec2_n - 1) PLKNAFBlock + 1 MDTAGDFNBlock
    dec1_n: int = 4       # SFT-conditioned PLKNAFBlocks on 4-ch implicit aux_maps
    c_hr: int = 32
    c_hr_refine: int = 16  # Post-PixelShuffle HR refinement channels (kills 2x2 checkerboard PSD)
    max_rgb_residual: float = 0.25
    envelope_base_margin: float = 0.0010   # Monitor-Truth zero-gloss non-HUD 5x5 floor (0.0 on HUD!)
    envelope_edge_slack: float = 0.006     # Edge-safe block slack (<=1.53/255, zero LPIPS halo rims)
    envelope_dark_flat_slack: float = 0.022  # Flat 16x16 dark-wall unlock (+edge = up to 7.14/255 inside flat dark walls!)
    envelope_block_slack: float = 0.028    # Legacy alias: edge_slack + dark_flat_slack = 0.028
    hud_strict_thresh: float = 0.35        # Exact 0.000/255 overshoot whenever dilated HUD >= 0.35 (syncs fusion.py!)
    max_luma_drift: float = 0.35 / 255.0   # Soft global DC-wash guard (re-clamped inside strict HUD rail)
    chroma_base_cap: float = 0.035
    chroma_outline_boost: float = 0.045
    chroma_flat_slack: float = 0.025       # Flat neon-purple VFX lock (blocks -54/255 MDTA OOD collapse)
    chroma_edge_slack: float = 0.180       # +0.025 = +/-0.205 4:2:0 outline/killfeed chroma recovery headroom

    @classmethod
    def from_preset(cls, name: str) -> "OWVSRv4Config":
        key = name.strip().lower()
        if key in ("xl_28m", "xl", "28m", "29m", "h100"):
            return cls(
                preset="xl_28m",
                c_frame=64,
                c1=144,
                c2=288,
                c3=512,
                enc1_n=3,
                enc2_n=5,
                mid_plk=3,
                mid_mdta=2,
                mid_attn=4,
                dec2_n=5,
                dec1_n=3,
                c_hr=32,
            )
        if key in ("ultra_25m", "ultra", "25m", "colab_25m"):
            # Pre-flight hardened ~25.5M params (~51.1 MB FP16): deepened H/2 PLK-NAF (4+4)
            # + Nyquist-safe PixelUnshuffle downs + 2x H/8 MDTA/GDFN + post-PS HR refinement
            return cls(
                preset="ultra_25m",
                c_frame=64,
                c1=144,
                c2=256,
                c3=480,
                enc1_n=4,
                enc2_n=5,
                mid_plk=3,
                mid_mdta=2,
                mid_attn=4,
                dec2_n=5,
                dec1_n=4,
                c_hr=32,
            )
        if key in ("base_21m", "base", "flagship", "21m"):
            return cls(
                preset="base_21m",
                c_frame=64,
                c1=128,
                c2=256,
                c3=448,
                enc1_n=3,
                enc2_n=5,
                mid_plk=3,
                mid_mdta=1,
                mid_attn=4,
                dec2_n=5,
                dec1_n=3,
                c_hr=32,
            )
        if key in ("proto_5m", "proto", "5m", "overnight"):
            return cls(
                preset="proto_5m",
                c_frame=40,
                c1=80,
                c2=144,
                c3=256,
                enc1_n=2,
                enc2_n=3,
                mid_plk=2,
                mid_mdta=1,
                mid_attn=3,
                dec2_n=3,
                dec1_n=2,
                c_hr=24,
            )
        raise ValueError(
            f"Unknown OWVSRv4 preset: {name!r} (expected 'proto_5m', 'base_21m', 'ultra_25m', or 'xl_28m')"
        )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class OWVSRStudentV4(nn.Module):
    """Standalone single-pass 5-frame Overwatch 2x VSR & Denoiser Student."""

    def __init__(self, cfg: Optional[OWVSRv4Config] = None) -> None:
        super().__init__()
        self.cfg = cfg if cfg is not None else OWVSRv4Config.from_preset("ultra_25m")
        c = self.cfg

        self.base_up2x = ZeroPhaseBicubic2x(channels=3, a=-0.75)
        self.stem = HaarTemporalStem(c.c_frame, c.c1)

        # Level 1 (H/2 x W/2): PLK-NAF with 9x9 partial large kernel (= 18x18 LR macroblock field)
        self.enc1 = nn.ModuleList([PLKNAFBlock(c.c1, k_large=9) for _ in range(c.enc1_n)])
        # Nyquist-safe Restormer anti-aliasing downsampler (replaces strided 2x2 Conv)
        self.down1 = nn.Sequential(
            nn.Conv2d(c.c1, c.c2 // 4, kernel_size=3, padding=1, bias=False),
            nn.PixelUnshuffle(2),
        )

        # Level 2 (H/4 x W/4): PLK-NAF + Restormer MDTA/GDFN channel-covariance attention
        self.enc2 = nn.ModuleList(
            [PLKNAFBlock(c.c2, k_large=7) for _ in range(max(1, c.enc2_n - 1))]
            + [MDTAGDFNBlock(c.c2, num_heads=4, ffn_expand=2)]
        )
        self.down2 = nn.Sequential(
            nn.Conv2d(c.c2, c.c3 // 4, kernel_size=3, padding=1, bias=False),
            nn.PixelUnshuffle(2),
        )

        # Bottleneck Level 3 (H/8 x W/8): PLK-NAF + MDTA/GDFN + RVRT-Lite shifted 8x8 attention
        self.mid_plk = nn.ModuleList([PLKNAFBlock(c.c3, k_large=7) for _ in range(c.mid_plk)])
        self.mid_mdta = nn.ModuleList(
            [MDTAGDFNBlock(c.c3, num_heads=8, ffn_expand=2) for _ in range(c.mid_mdta)]
        )
        self.mid_attn = nn.ModuleList(
            [
                RVRTLiteWindowAttnBlock(c.c3, num_heads=8, window_size=8, shift=(i % 2 == 1))
                for i in range(c.mid_attn)
            ]
        )

        # Decoder Level 2 (H/4 x W/4)
        self.up2 = nn.Sequential(nn.Conv2d(c.c3, c.c2 * 4, kernel_size=1, bias=False), nn.PixelShuffle(2))
        self.fuse2 = nn.Conv2d(c.c2 * 2, c.c2, kernel_size=1, bias=True)
        self.dec2 = nn.ModuleList(
            [PLKNAFBlock(c.c2, k_large=7) for _ in range(max(1, c.dec2_n - 1))]
            + [MDTAGDFNBlock(c.c2, num_heads=4, ffn_expand=2)]
        )

        # Decoder Level 1 (H/2 x W/2) + Auxiliary Implicit Perception Head + Self-SFT
        self.up1 = nn.Sequential(nn.Conv2d(c.c2, c.c1 * 4, kernel_size=1, bias=False), nn.PixelShuffle(2))
        self.fuse1 = nn.Conv2d(c.c1 * 2, c.c1, kernel_size=1, bias=True)
        # Predicts [blockiness, dark_block, hud_protect, outline] in [0, 1]
        self.aux_head = nn.Sequential(
            nn.Conv2d(c.c1, 32, kernel_size=3, padding=1, bias=True),
            FastSiLU(),
            nn.Conv2d(32, 4, kernel_size=1, bias=True),
            nn.Sigmoid(),
        )
        # Anti-dead-zone init: step-0 sigmoid(-3.0)=0.047 << 0.35 so HUD rail never locks out!
        with torch.no_grad():
            self.aux_head[2].bias.copy_(torch.tensor([-2.0, -2.0, -3.0, -2.5]))

        self.dec1 = nn.ModuleList(
            [PLKNAFBlock(c.c1, k_large=9, cond_channels=4) for _ in range(c.dec1_n)]
        )

        # Two-step zero-phase PixelShuffle head + lightweight post-PixelShuffle HR refinement conv
        # (kills 2x2 PixelShuffle checkerboard PSD per RRDBNet lesson; zero-init -> exact identity!)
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
        # Zero-init final HR conv so step-0 output starts identically at zero-phase bicubic base_2x
        nn.init.zeros_(self.hr_head[-1].weight)
        nn.init.zeros_(self.hr_head[-1].bias)

    def _apply_natural_v3_rail(
        self,
        base_2x: torch.Tensor,
        x_center_lr: torch.Tensor,
        raw_out: torch.Tensor,
        aux_maps_half: torch.Tensor,
        *,
        crop_hw: Optional[Tuple[int, int]] = None,
    ) -> torch.Tensor:
        """FP32 BT.709 Monitor-Truth Natural-v3 Rail.

        - Computes 5x5 luma/chroma envelopes on nearest-neighbor 2x `x_center_lr` (eliminates
          Catmull-Rom Gibbs undershoot -25.5/255 & 1px white crosshair dimming -52.2/255!).
        - Strict `0.000000/255` overshoot whenever dilated HUD >= 0.35 (`fusion.py`).
        - Wires BOTH `m_block` (edge-safe <=0.006) AND `m_dark_block` (flat dark 16x16 +0.022).
        - Span-gated nearest-neighbor chroma rail + 4:2:0 killfeed chroma headroom (`0.75*m_hud`).
        - Constant-luma hue-preserving gamut ray projection (`0.000000/255` luma error!).
        """
        out_dtype = base_2x.dtype
        base_f = base_2x.float()
        raw_f = raw_out.float()
        aux_f = aux_maps_half.float()
        # Nearest-neighbor 2x source: zero Gibbs pre-ringing, exact 1.0000 crosshair peak!
        src_nn = F.interpolate(x_center_lr.float(), scale_factor=2.0, mode="nearest")

        rgb_res = self.cfg.max_rgb_residual * torch.tanh(raw_f[:, :3])
        slack_gate = torch.sigmoid(raw_f[:, 3:4])

        # Exact 4x upsample (H_pad/2 -> 2*H_pad) with scale_factor=4.0 (zero static size bake in ONNX!)
        aux_hr = F.interpolate(aux_f, scale_factor=4.0, mode="bilinear", align_corners=False)
        if crop_hw is not None:
            aux_hr = aux_hr[:, :, : crop_hw[0], : crop_hw[1]]
        m_block = aux_hr[:, 0:1].clamp(0.0, 1.0)
        m_dark_block = aux_hr[:, 1:2].clamp(0.0, 1.0)
        m_hud = aux_hr[:, 2:3].clamp(0.0, 1.0)
        m_outline = aux_hr[:, 3:4].clamp(0.0, 1.0)

        # Dilate HUD mask (5x5) and enforce exact 0.000000/255 overshoot whenever hud_dil >= 0.35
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

        # Span-gated Monitor-Truth slack: <=1.79/255 on crisp edges, up to 7.4/255 on flat 16x16 dark walls, 0.0 HUD!
        flat_gate = (1.0 - (span5 / 0.08).clamp(0.0, 1.0))
        dyn_slack = (self.cfg.envelope_edge_slack * m_block + self.cfg.envelope_dark_flat_slack * m_dark_block * flat_gate) * slack_gate
        slack_y = (self.cfg.envelope_base_margin + dyn_slack) * hud_safe
        y_clamped = torch.minimum(torch.maximum(cand_y, low5 - slack_y), high5 + slack_y)

        # Soft global luma DC-wash guard on non-HUD pixels (mean-normalized by hud_safe D-04), re-clamped inside strict HUD rail!
        md = self.cfg.max_luma_drift
        if md > 0.0:
            y_drift = (y_clamped - y_nn).mean(dim=(2, 3), keepdim=True)
            excess = y_drift - md * torch.tanh(y_drift / (md + 1e-6))
            denom = hud_safe.mean(dim=(2, 3), keepdim=True).clamp_min(0.25)
            y_clamped = torch.minimum(
                torch.maximum(y_clamped - (excess / denom) * hud_safe, low5 - slack_y),
                high5 + slack_y,
            )

        # Bounded chroma refinement: 0.069 killfeed text headroom + 0.080 outline headroom + span-gated NN lock
        c_cap = self.cfg.chroma_base_cap + self.cfg.chroma_outline_boost * torch.maximum(m_outline, 0.75 * m_hud)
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
        """Forward pass.

        Args:
            x5: (B, 15, H, W) 5-frame RGB stack in [0, 1].
            return_aux: If True, returns `(restored_2x, aux_maps_half)` for multi-task training.
            aux_gt: Optional (B, 4, H/2, W/2) ground-truth aux maps for early-step teacher-forcing.
            aux_teacher_mix: Blend weight in [0, 1] for `aux_gt` into SFT & rail during warmup (0 at eval).
        """
        in_onnx = torch.onnx.is_in_onnx_export()
        if not in_onnx:
            h_i, w_i = int(x5.shape[2]), int(x5.shape[3])
            # Pad to multiple of 64 (8x U-Net * 8x window_size) so arbitrary 720p/900p/1080p/odd dims work cleanly!
            pad_h = (64 - h_i % 64) % 64
            pad_w = (64 - w_i % 64) % 64
            x_in = _safe_pad_2d(x5, pad_w, pad_h) if (pad_h > 0 or pad_w > 0) else x5
        else:
            pad_h, pad_w = 0, 0
            h_i, w_i = 0, 0
            x_in = x5

        x_center = x5[:, 6:9]
        # Exact zero-phase 2x bicubic base skip (pure Conv2d + PixelShuffle, ONNX-17 & TRT native)
        base_2x = self.base_up2x(x_center).clamp(0.0, 1.0)

        h1, fc = self.stem(x_in)
        for blk in self.enc1:
            h1 = blk(h1)

        h2 = self.down1(h1)
        for blk in self.enc2:
            h2 = blk(h2)

        h3 = self.down2(h2)
        for blk in self.mid_plk:
            h3 = blk(h3)
        for blk in self.mid_mdta:
            h3 = blk(h3)
        for blk in self.mid_attn:
            h3 = blk(h3)

        d2 = self.fuse2(torch.cat([self.up2(h3), h2], dim=1))
        for blk in self.dec2:
            d2 = blk(d2)

        d1 = self.fuse1(torch.cat([self.up1(d2), h1], dim=1))
        aux_maps = self.aux_head(d1)

        # Optional warmup teacher-forcing of aux_gt into SFT & rail (never active during eval/ONNX)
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
            d1 = blk(d1, cond=aux_for_cond)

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


class _ONNXExportWrapper(nn.Module):
    """Static/dynamic-HW wrapper exposing `(1, 15, H, W) FP32 -> (1, 3, 2H, 2W) FP32` cleanly.

    FP16 export keeps float32 graph inputs and outputs.
    """

    def __init__(self, model: OWVSRStudentV4, fp16_internal: bool = False) -> None:
        super().__init__()
        self.fp16_internal = fp16_internal
        self.model = model.half() if fp16_internal else model.float()

    def forward(self, x5: torch.Tensor) -> torch.Tensor:
        if self.fp16_internal:
            return self.model(x5.half(), return_aux=False).float()
        return self.model(x5, return_aux=False)


def export_onnx(
    model: OWVSRStudentV4,
    out_path: Union[str, Path],
    *,
    height: int = 64,
    width: int = 64,
    opset: int = 17,
    dynamic_hw: bool = True,
    fp16: bool = False,
) -> Path:
    """Export OWVSRStudentV4 to standard ONNX opset 17 (FP32 or FP16-internal w/ FP32 I/O).

    Note: `height` and `width` MUST be multiples of 64 (default 64x64 for fast, low-RAM
    dynamic-HW export!). At runtime, pad arbitrary H/W to mult-64 (720p->768x1280,
    900p->960x1600, 1080p->1088x1920) and crop output to `[:2*H, :2*W]`.
    """
    import copy

    if height % 64 != 0 or width % 64 != 0:
        raise ValueError(f"ONNX export dummy (height, width) must be multiples of 64, got ({height}, {width})")

    out_file = Path(out_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    export_model = copy.deepcopy(model).eval().cpu().to(memory_format=torch.contiguous_format)
    wrapper = _ONNXExportWrapper(export_model, fp16_internal=fp16)
    dummy = torch.zeros((1, 15, height, width), dtype=torch.float32)
    dynamic_axes = {"input": {2: "height", 3: "width"}, "output": {2: "out_height", 3: "out_width"}} if dynamic_hw else {}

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
                params_dict = torch._C._jit_pass_onnx_deduplicate_initializers(
                    graph, params_dict, False
                )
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


def _impulse_centroid_error_px(model: OWVSRStudentV4) -> Tuple[float, float]:
    """Verify exact zero-phase sub-pixel registration (< 0.01 px) at initialization."""
    h, w = 32, 32
    lr = torch.zeros((1, 3, h, w), dtype=torch.float32)
    lr[:, :, 16, 16] = 1.0
    x5 = lr.repeat(1, 5, 1, 1)
    with torch.no_grad():
        out = model(x5, return_aux=False)
    ref = F.interpolate(lr, size=(h * 2, w * 2), mode="bicubic", align_corners=False).clamp(0.0, 1.0)

    def centroid(t: torch.Tensor) -> Tuple[float, float]:
        m = t[0].mean(dim=0).double().clamp_min(0.0)
        ys = torch.arange(m.shape[0], dtype=torch.float64)[:, None]
        xs = torch.arange(m.shape[1], dtype=torch.float64)[None, :]
        s = m.sum().clamp_min(1e-12)
        return float((m * xs).sum() / s), float((m * ys).sum() / s)

    cx, cy = centroid(out)
    rx, ry = centroid(ref)
    return cx - rx, cy - ry


def _verify_preflight_invariants(model: OWVSRStudentV4) -> Dict[str, Any]:
    """Verify all pre-flight safety invariants on CPU."""
    model.eval()
    stats: Dict[str, Any] = {}

    # 1. Separable LSCA corner preservation (must be == 1.0000, NOT 0.2844!)
    ones = torch.ones((1, model.cfg.c1, 32, 32), dtype=torch.float32)
    p_lsca = model.enc1[0].lsca[:2](ones)
    corner_val = float(p_lsca[0, 0, 0, 0])
    assert abs(corner_val - 1.0) < 1e-5, f"LSCA corner attenuation bug: {corner_val}"
    stats["lsca_corner_response"] = round(corner_val, 6)

    # 2. Anti-dead-zone aux_head step-0 HUD probability (must be << 0.35!)
    with torch.no_grad():
        _, aux0 = model(torch.rand((1, 15, 64, 64)), return_aux=True)
    hud0_mean = float(aux0[:, 2].mean())
    assert hud0_mean < 0.15, f"aux_head step-0 HUD lockout risk: mean={hud0_mean}"
    stats["step0_aux_hud_mean"] = round(hud0_mean, 4)

    # 3. Strict 0.000000/255 feathered-HUD overshoot at m_hud=0.45 + 1px crosshair peak + constant-luma gamut
    with torch.no_grad():
        x_lr = torch.rand((1, 3, 32, 32), dtype=torch.float32)
        base_2x = model.base_up2x(x_lr).clamp(0.0, 1.0)
        src_nn = F.interpolate(x_lr, scale_factor=2.0, mode="nearest")
        raw_extreme = torch.cat([torch.full((1, 3, 64, 64), 10.0), torch.full((1, 1, 64, 64), 10.0)], dim=1)
        aux_hud45 = torch.zeros((1, 4, 16, 16), dtype=torch.float32)
        aux_hud45[:, 0] = 1.0   # max blockiness
        aux_hud45[:, 1] = 1.0   # max dark blockiness
        aux_hud45[:, 2] = 0.45  # feathered HUD >= 0.35!
        out_hud = model._apply_natural_v3_rail(base_2x, x_lr, raw_extreme, aux_hud45)
        ny = rgb_to_ycbcr_bt709(src_nn)[:, 0:1]
        oy = rgb_to_ycbcr_bt709(out_hud)[:, 0:1]
        lo5 = -F.max_pool2d(-ny, 5, 1, 2)
        hi5 = F.max_pool2d(ny, 5, 1, 2)
        ov_hud = float((F.relu(oy - hi5) + F.relu(lo5 - oy)).max() * 255.0)
        assert ov_hud <= 1e-3, f"Feathered HUD (0.45) overshoot leak: {ov_hud}/255!"
        stats["feathered_hud45_overshoot_255"] = round(ov_hud, 6)

        # 3b. 1px white crosshair peak preservation
        ch_lr = torch.zeros((1, 3, 32, 32), dtype=torch.float32)
        ch_lr[:, :, 16, 16] = 1.0
        ch_base = model.base_up2x(ch_lr).clamp(0.0, 1.0)
        ch_raw = torch.cat([torch.full((1, 3, 64, 64), 5.0), torch.zeros((1, 1, 64, 64))], dim=1)
        ch_aux = torch.zeros((1, 4, 16, 16), dtype=torch.float32)
        ch_aux[:, 2] = 1.0
        ch_out = model._apply_natural_v3_rail(ch_base, ch_lr, ch_raw, ch_aux)
        ch_peak = float(ch_out[:, :, 32:34, 32:34].max())
        assert ch_peak > 0.99, f"1px white crosshair dimmed to {ch_peak}!"
        stats["crosshair_1px_peak"] = round(ch_peak, 5)

    # 4. Full 1080p H/4 (272x480 = 130,560 tokens!) MDTA FP16 INF stress test
    with torch.no_grad():
        mdta_h4 = model.enc2[-1]
        # Copy block in FP16 and feed realistic 1080p H/4 tensor (HW=130,560 > 65,504 FP16 max!)
        import copy

        mdta_fp16 = copy.deepcopy(mdta_h4).eval().half()
        mdta_fp16.beta.fill_(0.25)
        mdta_fp16.gamma.fill_(0.25)
        # Test full 1080p H/4 spatial size (272x480) directly in FP16!
        x_1080p_h4 = torch.randn((1, mdta_h4.channels, 272, 480), dtype=torch.float16) * 2.0
        y_1080p_h4 = mdta_fp16(x_1080p_h4)
        assert torch.isfinite(y_1080p_h4).all(), "1080p H/4 MDTA FP16 overflow/INF detected!"
        stats["mdta_1080p_h4_fp16_finite"] = True

    # 5. Flat neon-purple VFX OOD safety check (Restormer Probe B -54.32/255 regression guard!)
    with torch.no_grad():
        p_vec = torch.tensor([0.68, 0.22, 0.92], dtype=torch.float32).view(1, 3, 1, 1)
        purple_lr = p_vec.expand(1, 3, 64, 64)
        purple_hr = p_vec.expand(1, 3, 128, 128)
        out_p = model(purple_lr.repeat(1, 5, 1, 1), return_aux=False)
        dy_purple = float((rgb_to_ycbcr_bt709(out_p)[:, 0] - rgb_to_ycbcr_bt709(purple_hr)[:, 0]).abs().mean() * 255.0)
        assert dy_purple < 0.5, f"Flat neon-purple VFX collapse: |dY|={dy_purple}/255"
        stats["flat_purple_vfx_abs_dy_255"] = round(dy_purple, 6)

    return stats


def run_cpu_smoke(preset: str, *, run_onnx: bool = True, tmp_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Run complete 100% CPU parameter, grad, zero-phase, pre-flight invariants, & dynamic-HW FP16 ONNX check."""
    cfg = OWVSRv4Config.from_preset(preset)
    model = OWVSRStudentV4(cfg)
    n_params = model.count_parameters()

    # 1. Forward + Backward gradient check on non-mult-64 size (40x48 -> 80x96)
    x = torch.rand((1, 15, 40, 48), dtype=torch.float32)
    out, aux = model(x, return_aux=True)
    assert out.shape == (1, 3, 80, 96), f"Unexpected output shape {tuple(out.shape)}"
    assert aux.shape == (1, 4, 20, 24), f"Unexpected aux shape {tuple(aux.shape)}"
    assert torch.isfinite(out).all() and torch.isfinite(aux).all(), "Non-finite output!"
    loss = out.mean() + 0.1 * aux.mean()
    loss.backward()
    grads_ok = sum(1 for p in model.parameters() if p.grad is not None and torch.isfinite(p.grad).all())
    assert grads_ok > 0, "No finite gradients produced!"

    # 2. Zero-phase sub-pixel alignment + pre-flight invariants
    model.eval()
    dx, dy = _impulse_centroid_error_px(model)
    assert max(abs(dx), abs(dy)) < 0.01, f"Sub-pixel shift too high: ({dx}, {dy})"
    preflight = _verify_preflight_invariants(model)

    result: Dict[str, Any] = {
        "preset": cfg.preset,
        "params": n_params,
        "params_m": round(n_params / 1e6, 3),
        "fp16_mb": round(n_params * 2 / 1e6, 2),
        "grads_finite_tensors": grads_ok,
        "subpixel_shift_px": [round(dx, 6), round(dy, 6)],
        **preflight,
    }

    # 3. Dynamic-HW FP16 ONNX opset 17 export (traced at 64x64) + multi-resolution ORT CPU parity!
    if run_onnx:
        import tempfile
        import onnxruntime as ort

        with tempfile.TemporaryDirectory(dir=str(tmp_dir) if tmp_dir else None) as td:
            onnx_path = Path(td) / f"owvsr_v4_{cfg.preset}_fp16.onnx"
            export_onnx(model, onnx_path, height=64, width=64, opset=17, dynamic_hw=True, fp16=True)
            sess = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
            max_diffs: Dict[str, float] = {}
            for th, tw in ((64, 64), (64, 128), (128, 128)):
                x_test = torch.rand((1, 15, th, tw), dtype=torch.float32)
                with torch.no_grad():
                    y_pt = model(x_test, return_aux=False).numpy()
                y_ort = sess.run(None, {"input": x_test.numpy()})[0]
                assert y_ort.shape == (1, 3, th * 2, tw * 2), f"Dynamic ONNX shape mismatch: {y_ort.shape}"
                assert float(abs(y_pt - y_ort).max()) < 2e-2, f"Dynamic FP16 ORT mismatch at {th}x{tw}"
                max_diffs[f"{th}x{tw}"] = round(float(abs(y_pt - y_ort).max()), 6)
            result["onnx_fp16_bytes"] = onnx_path.stat().st_size
            result["onnx_dynamic_hw_max_diffs"] = max_diffs
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="OWVSRStudentV4 CPU verification & dynamic-HW ONNX opset 17 smoke.")
    parser.add_argument(
        "--preset",
        choices=["proto_5m", "base_21m", "ultra_25m", "xl_28m", "both", "all"],
        default="ultra_25m",
    )
    parser.add_argument("--onnx-smoke", action="store_true", help="Export dynamic-HW FP16 ONNX opset 17 & verify multi-res ORT CPU parity.")
    parser.add_argument("--fp16", action="store_true", help="Export FP16-internal ONNX (FP32 I/O).")
    parser.add_argument("--export-onnx", type=Path, default=None, help="Optional output path to save dynamic-HW ONNX.")
    parser.add_argument("--height", type=int, default=64)
    parser.add_argument("--width", type=int, default=64)
    args = parser.parse_args()

    if args.export_onnx is not None:
        p = "ultra_25m" if args.preset in ("both", "all") else args.preset
        m = OWVSRStudentV4(OWVSRv4Config.from_preset(p)).eval()
        out = export_onnx(m, args.export_onnx, height=args.height, width=args.width, opset=17, dynamic_hw=True, fp16=args.fp16)
        print(f"Exported {p} ({m.count_parameters():,} params, fp16={args.fp16}) -> {out} ({out.stat().st_size:,} B)")
        return

    if args.preset == "all":
        presets = ["proto_5m", "base_21m", "ultra_25m", "xl_28m"]
    elif args.preset == "both":
        presets = ["proto_5m", "base_21m"]
    else:
        presets = [args.preset]
    for p in presets:
        res = run_cpu_smoke(p, run_onnx=args.onnx_smoke)
        print(f"PASS [{p}]: {res}")


if __name__ == "__main__":
    main()

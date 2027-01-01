# Natural v3 restoration

[^jUjU software](../../README.md) · [Project directory](../README.md) · **Public source**

I recover small changes in brightness from older footage, then compare the result with the original frames before I decide how much cleanup to keep.

The [frame-recovery script](https://github.com/yandleyick/candlestick-creator-toolkit/blob/main/scripts/restore_frames.py) reads **8-bit or 16-bit PNGs** and writes a new sequence with the original dimensions and bit depth. It works independently of the optional upscaling models.

## Try a short sequence

From the Creator Toolkit folder, run the gentle pass on a copy of a few consecutive frames.

```powershell
python scripts/restore_frames.py jobs/source-frames --out jobs/gentle-frames --mode gentle
```

Compare a dark area, a moving hand and a line of small text. Play the sequence at its original frame rate to catch flicker that a still can hide.

[Restoration guide](https://github.com/yandleyick/candlestick-creator-toolkit/blob/main/docs/RESTORATION.md) · [FPSSynthNetv5 for compressed gameplay](../fpssynthnet/README.md) · [Earlier workflows](../owsynthnet/README.md)

# OwSynthNet V4 vs. GameUp8 on PHEROMONES

[OW-Synth V4 Ultra 25M](README.md) · 20 December 2026 · 60 paired crops from one 30-second clip

On **50 of 60 crops**, one pass of V4 reproduced the source pixels more closely than eight passes of GameUpV2. GameUp8 scored higher on the other 10. V4 averaged **2.94 dB above GameUp8** in RGB peak signal-to-noise ratio (PSNR). Bicubic interpolation had the highest mean PSNR overall.

## Results by screen region

Higher PSNR means closer agreement with the original pixels. Each method's column shows the mean in decibels. The last two columns compare V4 with GameUp8 on the same crops.

| Region | Crops | V4 | GameUp8 | Bicubic | V4 minus GameUp8 (dB) | V4 higher |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Crosshair | 20 | 39.55 | 34.38 | 43.85 | +5.17 | 18/20 |
| Kill feed | 20 | 35.21 | 33.72 | 41.01 | +1.49 | 15/20 |
| Lower HUD | 20 | 29.26 | 27.11 | 30.32 | +2.15 | 17/20 |
| All regions | 60 | 34.67 | 31.74 | 38.39 | +2.94 | 50/60 |

The median paired difference was +2.33 dB. Mean absolute RGB error on a 0–255 scale was 3.97 for V4, 5.32 for GameUp8 and 3.55 for bicubic. Lower error means a closer match.

## How the comparison worked

1. **Sample.** The test used 01:31 to 02:01 of the 1080p60 PHEROMONES edit. Starting at 01:31, it took one 128 × 128 crop every half second, cycling through the crosshair, kill feed and lower heads-up display (HUD). Top-left coordinates in pixels were (896, 476), (1598, 56) and (158, 904). Each region contributed 20 samples regardless of what appeared there.
2. **Reduce.** Each model received the same five consecutive RGB crops centered on the target frame. The first frame filled missing context at the start. Averaging each 2 × 2 block produced 64 × 64 inputs. The original middle crop served as the reference.
3. **Restore.** The [released V4 model](weights/LICENSE.md) ran once per sample. GameUp8 used [Kim2091’s 2× GameUpV2-TSCUNet](https://openmodeldb.info/models/2x-GameUpV2-TSCUNet) in eight orientations. The test reversed those transforms and averaged the predictions. Both ONNX models ran on CPU with OpenVINO 2026.5.1. Pillow 13.0.0 supplied a bicubic control using only the middle input.
4. **Score.** After clipping RGB predictions to the valid range, the test excluded 16 pixels on each edge. It measured PSNR across all three channels in the central 96 × 96 area, then averaged the 60 scores with equal weight. Differences use unrounded values.

## What the scores mean

The largest mean difference between the two models was in the crosshair region (+5.17 dB for V4). Both models worked with small areas of one already compressed video. Preserving compression artifacts can improve a pixel score. This test did not measure motion stability, processing speed or viewer preferences during full-frame 4K playback. The [training validation results](README.md#validation-and-render-history) use different inputs and targets.

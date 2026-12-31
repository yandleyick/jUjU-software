# Which restorer came closest to the gameplay reference?

**FPSSynthNetv5 at step 240,000 led the five methods tested.** It had the best mean pixel accuracy, structural similarity and perceptual distance in each of the five games. On the Overwatch motion subset it also made the smallest average error in how the picture changed from frame to frame.

That makes V5 my first choice for these clips. The recommendation gets narrower when an editor cares about one specific detail. In [nine small reticle crops from a different experiment](../REPORT.md#where-the-average-hides-a-problem), V4 preserved the center of the crosshair better on average. There is no viewer study or native 4K master for the [public montage comparison](https://yandleyick.com/FPSSynthNetv5#three-games).

## Results on the same samples

Each row reports a mean across 1,024 paired examples. The last column uses the 256 Overwatch examples with valid motion estimates.

| Method | RGB PSNR, dB ↑ | Luma SSIM ↑ | LPIPS ↓ | Aligned change error ↓ |
| --- | ---: | ---: | ---: | ---: |
| **FPSSynthNetv5** | **36.978** | **0.95160** | **0.09553** | **1.90214** |
| V4 Ultra 25M | 35.623 | 0.94902 | 0.11281 | 2.06379 |
| GameUpV2 TSCUNet, one pass | 34.204 | 0.93320 | 0.14076 | 2.48442 |
| Bicubic | 35.126 | 0.94181 | 0.15006 | 2.18361 |
| Real-ESRGAN x2plus | 32.925 | 0.92964 | 0.14827 | 2.68279 |

### How often did each method finish first?

| Method | PSNR | SSIM | LPIPS | Motion |
| --- | ---: | ---: | ---: | ---: |
| FPSSynthNetv5 | 924 | 837 | 814 | 199 |
| V4 | 62 | 177 | 71 | 52 |
| GameUpV2 | 20 | 6 | 108 | 3 |
| Bicubic | 17 | 3 | 11 | 2 |
| Real-ESRGAN x2plus | 1 | 1 | 20 | 0 |
| **Total** | **1,024** | **1,024** | **1,024** | **256** |

The five-way result answers a different question from the four-way comparison in the original release. V5 beat V4, GameUpV2 and bicubic simultaneously on 925 examples by PSNR. Adding Real-ESRGAN reduced that count to **924**. On Overwatch sample [225](methods.csv#L226), Real-ESRGAN scored 30.759 dB to V5’s 30.496 dB. There were no ties for first.

### Where do the metrics agree?

The last column counts examples where V5 finished first on **all three** image measurements on the same sample. Motion is separate.

| Game | Samples | V5 first by PSNR | V5 first by SSIM | V5 first by LPIPS | All three |
| --- | ---: | ---: | ---: | ---: | ---: |
| Overwatch | 352 | 312 | 296 | 270 | 227 |
| Team Fortress 2 | 176 | 165 | 161 | 157 | 140 |
| Valorant | 224 | 209 | 186 | 138 | 115 |
| Fortnite | 160 | 139 | 106 | 152 | 96 |
| Quake | 112 | 99 | 88 | 97 | 73 |
| **All** | **1,024** | **924** | **837** | **814** | **651** |

Valorant illustrates why the metric matters. V5 came closest in pixel error in 209 of 224 examples. It led by perceptual distance in 138. A whole-frame score can still hide a poor reconstruction of a few pixels in the HUD.

## How I ran it

- I used the validation split used for checkpoint selection. Each example has degraded input frames and a corresponding higher-resolution reference. Several patches can come from the same recording. Counts describe this collection and do not represent independent viewer votes.
- V5, V4 and GameUpV2 use five consecutive 192 × 192 RGB frames. Bicubic and the official [Real-ESRGAN x2plus](https://github.com/xinntao/Real-ESRGAN/releases/tag/v0.2.1) operate on the same middle frame. All five produce a 384 × 384 image. I scored its central 320 × 320 region after clipping RGB to [0, 1]. I added no sharpening or export encode.
- The video networks ran on CPU through OpenVINO 2026.5.1 with an FP32 inference hint. I used PyTorch 2.11.0 for bicubic interpolation with `align_corners=False` and for the FP32 x2plus EMA weights. I checked the x2plus implementation against the BasicSR RRDBNet architecture on a separate random input. Maximum absolute difference was below 0.000002 on a 0–1 scale.
- PSNR is the mean of per-example RGB scores in dB. SSIM uses BT.709 luma, an 11 × 11 Gaussian window with σ = 1.5, valid pixels only and constants 0.01² and 0.03². [LPIPS](https://github.com/richzhang/PerceptualSimilarity) uses AlexNet v0.1, package 0.1.4, with RGB rescaled to [−1, 1]. V5 used an AlexNet LPIPS loss during training. The score therefore has a direct connection to the training objective. Viewer preference remains untested.
- For motion I used the [release protocol](../REPORT.md#motion-and-interface-details). Three consecutive predictions were compared with changes in the reference after motion alignment. At least 5% of pixels had to be valid in both directions. I reused the four published motion columns and ran x2plus on all three center frames with the matching flow fields and masks. The unit is an error on a 0–255 scale. Excluded areas can still flicker.
- Real-ESRGAN is a general single-image baseline. The comparison does not cover every modern video model, specialist settings, commercial tools, throughput or viewer preference. The [repeated-center experiment](README.md) isolates the input change within V5.

## Check the tables

Run `python evaluation/check.py` from the [project directory](..) with Python 3.10 or later. It checks the sample IDs, game labels, motion coverage and the four pre-existing model columns against [validation.csv](../validation.csv). All 4,096 remeasured PSNR values matched the earlier scores. It also prints results by game and the number of wins over each comparison method.

[Download the per-example results](methods.csv). Blank motion fields indicate an unscored sample. The measurements let readers recompute the tables. They do not include the source footage, private training data or third-party model weights.

| File | SHA-256 |
| --- | --- |
| FPSSynthNetv5 ONNX | `c3e9c3f99fd281becf50dcf4e28ab4bffd786eccf88b582d8c71ec1ee7015a16` |
| V4 Ultra ONNX | `602719f3f7e1bed7e7d6df3d8138eec25c9f6a190ccce350948641e8e2542ebc` |
| GameUpV2 ONNX | `129fb702ee4bcae8b21ce7860513630830c3ae2d0348dc8c16138106fef070c0` |
| RealESRGAN_x2plus.pth | `49fafd45f8fd7aa8d31ab2a22d14d91b536c34494a5cfe31eb5d89c2fa266abb` |

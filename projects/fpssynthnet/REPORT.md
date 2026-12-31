# FPSSynthNetv5 · Release report

**Julian McLendon (candlestick)** · [^jUjU software](https://yandleyick.com/) · [ORCID](https://orcid.org/0009-0003-6214-6929) · December 30, 2026

[Compare original and restored frames](https://yandleyick.com/FPSSynthNetv5#compare) · [Run in Colab](https://colab.research.google.com/github/yandleyick/jUjU-software/blob/main/projects/fpssynthnet/Restore.ipynb) · [Code and weights](https://github.com/yandleyick/jUjU-software/tree/main/projects/fpssynthnet)

**I chose step 240,000 for the first public release.** On 1,024 paired validation samples, it scored 36.978 dB and beat V4 on 961 samples. Its clearest weakness was a detail that matters to players. V4 matched small visible reticles more closely on average in a separate test.

## What happens to an original recording?

[Would You Still Love Me?](https://yandleyick.com/FPSSynthNetv5#watch) is my Overwatch montage. The comparison covers 00:32–00:47. The input is a compressed 1920 × 1080 recording at 60 fps. FPSSynthNetv5 produced one 3840 × 2160 frame for each of the 900 original frames. Both cuts use the same audio excerpt. The web copy of the input is re-encoded for precise timing. The original stills are decoded directly from the source file.

| Source time | Detail to inspect | Unrestored | FPSSynthNetv5 |
| --- | --- | --- | --- |
| 00:35.000 | White letter edges against the blue shield | [1080p](https://yandleyick.com/fps-v5/stick-a.webp) | [2160p](https://yandleyick.com/fps-v5/stick-b.webp) |
| 00:42.500 | Hit marker, player outlines and the kill feed | [1080p](https://yandleyick.com/fps-v5/burst-a.webp) | [2160p](https://yandleyick.com/fps-v5/burst-b.webp) |
| 00:44.500 | The bright gap between columns and the moving target | [1080p](https://yandleyick.com/fps-v5/ruins-a.webp) | [2160p](https://yandleyick.com/fps-v5/ruins-b.webp) |

The model kept much of this input close to a conventional enlargement. Across 60 equally spaced frames, the mean absolute RGB difference from a bicubic enlargement was **0.549** on a 0–255 scale before encoding. Individual frame means ranged from 0.157 to 0.711. The model ran once with a fixed 1920 × 1088 input, four reflected rows above and below, then an eight-row trim at each output edge. The video uses H.264. The restored stills include that encode.

There is no native 4K master for this comparison. Those differences measure how much changed. They cannot tell us which details were present in the game engine. Use the paired tests below to measure reconstruction against a known target.

## Five games, one test

In the original comparison, each learned model receives the same five consecutive RGB frames, each 192 × 192 pixels. A single pass restores the middle frame at 384 × 384. The score compares its central 320 × 320 region to the corresponding native reference. Bicubic uses only the center frame. The test keeps surrounding pixels and applies no sharpening. OpenVINO 2026.5.1 ran the ONNX graphs on CPU with a float32 inference hint.

The table reports the arithmetic mean of individual RGB peak signal-to-noise ratios (PSNR) in dB. Higher scores mean a closer pixel match. The last column counts samples where V5 beat V4. The overall row weights each sample equally.

| Game | Samples | V5 · 240k | V4 Ultra 25M | GameUpV2 | Bicubic | Wins vs V4 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Overwatch | 352 | 38.109 | 36.141 | 34.372 | 35.685 | 333 |
| Team Fortress 2 | 176 | 37.026 | 35.677 | 34.713 | 34.729 | 171 |
| Valorant | 224 | 36.323 | 35.497 | 34.316 | 34.849 | 213 |
| Fortnite | 160 | 35.052 | 33.852 | 31.955 | 33.974 | 142 |
| Quake | 112 | 37.411 | 36.691 | 35.863 | 36.200 | 102 |
| **All games** | 1024 | 36.978 | 35.623 | 34.204 | 35.126 | 961 |

Across all games the paired mean advantages were **+1.355 dB** over V4, **+2.775 dB** over one-pass GameUpV2 TSCUNet and **+1.852 dB** over bicubic. The corresponding medians were +0.720, +1.113 and +1.377 dB. V5 beat GameUpV2 on 1,003 samples and bicubic on 1,004. Its smallest average advantage over V4 was in Quake (+0.720 dB). Its largest was in Overwatch (+1.968 dB).

## What changes with an independent image upscaler?

I added Real-ESRGAN x2plus and measured all five methods on the same samples. V5 led all five games by average RGB PSNR, luma SSIM and AlexNet LPIPS. It ranked first in **924 of 1,024** examples by PSNR and **651 of 1,024** on all three image measures together. On the Overwatch motion subset V5 had the lowest error in **199 of 256** examples. V5 training used an AlexNet LPIPS loss, so that score reflects part of the training objective. I have not run a blind viewer study.

[Compare the five methods, review the exceptions and download the scores](evaluation/methods.md)

## Do the surrounding frames help?

I replaced the four neighbors with copies of the middle frame while keeping V5 and its target fixed. Real neighbors raised average PSNR by **0.046 dB** and won **729 of 1,024** comparisons. The gain was small. On the 256 Overwatch motion tests they reduced aligned change error by **0.74%**. This isolates the effect of changing the input to V5. It leaves open how well a model trained on single frames would do.

[Read the five-frame experiment and check the scores](evaluation/)

## Motion and interface details

For 256 of the 352 Overwatch samples, at least 5% of the flow mask was valid in both directions. We restored three successive frames and measured how closely their changes followed the reference changes after alignment. All models used the same optical flow and masks. Lower errors are better. Masking unreliable pixels can miss visible flicker.

| Method | Aligned change error, 0–255 | V5 had less error |
| --- | ---: | ---: |
| V5 · 240k | 1.9021 | — |
| V4 Ultra 25M | 2.0638 | 204 / 256 |
| GameUpV2 | 2.4844 | 247 / 256 |
| Bicubic | 2.1836 | 244 / 256 |

Compared with V4 the mean error fell 7.8%. Compared with GameUpV2 it fell 23.4%. On all 352 Overwatch samples, mean luma SSIM was 0.9629 for V5, 0.9604 for V4 and 0.9477 for GameUpV2. Mean absolute HUD error fell from 11.898 with V4 to 9.775 with V5.

### Where the average hides a problem

The [earlier compressed-edit test](https://github.com/yandleyick/jUjU-software/blob/main/projects/ow-v4/GAMEUP8.md) samples 30 seconds at half-second intervals. It cycles through the crosshair position, kill feed and lower HUD, giving 20 crops per region. Five 128 × 128 frames are reduced to 64 × 64 by averaging 2 × 2 blocks. Each score compares the central 96 × 96 pixels after restoration with the edit before downsampling. The first frame supplies missing context at the start. A screen position can be empty.

V5 averaged **37.945 dB**, V4 scored 34.672, GameUpV2 scored 30.884 and its eight-orientation ensemble scored 31.735. Bicubic scored **38.391** and won on the mean despite V5 winning 33 of 60 pairs. Matching an already compressed target can reward keeping its artifacts.

Nine samples contain a clearly visible reticle, five white dots and four colored marks. V4 had higher mean PSNR at every measured size. The 16 × 16 center region scored **27.00 dB for V4** and **26.22 dB for V5**. At 48 × 48 the corresponding scores were 33.23 and 32.69. These small crops include background pixels. Inspect the reticle in motion before trusting a restoration for aim analysis.

## Why step 240,000?

| EMA checkpoint | Five-game ONNX PSNR ↑ | Overwatch motion error ↓ | Compressed edit PSNR ↑ |
| --- | ---: | ---: | ---: |
| 82,500 | 36.93296 | 1.87400 | 36.32777 |
| 222,500 | 36.97743 | 1.89989 | 37.94548 |
| **240,000** | **36.97828** | 1.90214 | **37.94483** |
| 260,000 | 36.96786 | 1.89988 | 36.81179 |
| 300,000 | — | — | 36.51991 |

The trainer completed 300,000 steps. Its own validation uses a tighter 160 × 160 input crop and different precision. It selected 260,000 at 36.9465 dB, ahead of 240,000 at 36.8986 and the last save at 36.9369. Dashes indicate comparisons that were never run with the matched ONNX protocol.

Step 240,000 closes the second training stage. It narrowly led the matched five-game mean and beat 260,000 on 55 of 60 edit crops. The five-game margin over 260,000 was only 0.0104 dB and 518 of 1,024 pairs. The gap to 222,500 was less than 0.001 dB, with 492 wins. Treat 222,500 as effectively tied. The earlier 82,500 checkpoint had the lowest motion error. This is a selection from repeated validation, so an independent collection could change that ranking.

## How the model learns

FPSSynthNetv5 is a supervised video super-resolution network with a U-Net-style encoder and decoder. It combines convolutional blocks with Transformer attention. Each prediction uses a fixed five-frame window. It carries no recurrent state into the next window.

1. **Find corresponding features.** A Haar wavelet transform separates coarse structure and directional detail. Shared convolutions extract features from each frame. Learned filters with different dilation rates align the four neighbors to the middle frame at half and quarter resolution.
2. **Combine local and wider context.** The encoder mixes large-kernel convolutions and channel attention. Six attention blocks in the bottleneck alternate fixed and shifted 8 × 8 windows. Skip connections carry fine features into the decoder.
3. **Reconstruct the center.** PixelShuffle moves features into higher spatial resolution. The output head predicts a bounded correction to a bicubic enlargement. Local brightness limits and color constraints help keep that correction close to the source.
4. **Learn from errors.** During training, the loss compares predictions with paired high-resolution targets. It includes reconstruction, structural similarity, edge and oversharpening terms, HUD color, outline and halo penalties. From stage two onward, the trainer also compares changes across three consecutive predictions after motion alignment. Training uses reference flow for this test. The exported model does its own feature alignment.
5. **Update the weights.** The [training loop](https://github.com/yandleyick/jUjU-software/blob/main/projects/fpssynthnet/research/train.py#L1098-L1145) calls backward on the scaled loss, accumulates gradients across microbatches, clips the gradient norm to 1.0, applies AdamW, clears gradients and updates a moving average of weights. AdamW uses betas of 0.9 and 0.99 and weight decay of 0.0001. The learning rate follows a warmup and cosine schedule within each stage.

The final training record shows step 300,000, loss 0.11908 and a learning rate of about 0.000001. Training loss combines several terms and cannot be compared directly with validation PSNR. The released EMA supplies weights for inference and fine-tuning. Exact training continuation needs the full training checkpoint, including the optimizer state.

## Training and release checks

The training split contains 32,000 gameplay samples from five games. Overwatch contributed 16,008, Fortnite 4,256, Quake 3,984, Team Fortress 2 3,976 and Valorant 3,776. The 1,024 validation samples are separate. The model learned from paired degraded gameplay and native references. The released checkpoint has 51,727,400 parameters.

All 674 tensors in the safetensors export matched the saved exponential moving average (EMA). Four small-window ONNX smoke tests gave finite outputs. The largest absolute difference against PyTorch across those tests was 0.00218 on a 0–1 scale. Different GPU kernels and encoders can change pixels. The published evaluation covers the exact ONNX file identified in the checksum list.

[Per-sample results](https://github.com/yandleyick/jUjU-software/blob/main/projects/fpssynthnet/validation.csv) · [Edit scores](https://github.com/yandleyick/jUjU-software/blob/main/projects/fpssynthnet/edit.csv) · [Reticle scores](https://github.com/yandleyick/jUjU-software/blob/main/projects/fpssynthnet/reticle.csv) · [Model hashes and aggregate measurements](https://github.com/yandleyick/jUjU-software/blob/main/projects/fpssynthnet/evaluation.json) · [SHA-256](https://github.com/yandleyick/jUjU-software/blob/main/projects/fpssynthnet/SHA256SUMS)

The score files let readers recalculate means and paired counts. The source recordings, training shards and third-party models are excluded. The MIT license applies to FPSSynthNetv5 code and weights. Prior releases and third-party material retain their own terms.

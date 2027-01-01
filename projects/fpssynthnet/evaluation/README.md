# Does V5 use the four surrounding frames?

**Yes, with a small average gain.** Feeding FPSSynthNetv5 real neighbors improved the middle frame’s PSNR in 729 of 1,024 cases. The other 295 favored the repeated frame. The average advantage was 0.046 dB, with a median of 0.019 dB. In 814 cases the two results were within 0.10 dB of each other.

## How the comparisons differ

Each row uses the same 1,024 references. A win means a higher RGB PSNR against the reference.

| Comparison | What changed | V5 wins |
| --- | --- | ---: |
| [Real neighbors or five copies of the center](frame-context.csv) | Only the input to V5 | 729 |
| [V5 against V4](../validation.csv) | The restoration model | 961 |
| [All five methods](methods.md) | V5 had to beat V4, GameUpV2, bicubic and Real-ESRGAN x2plus together | 924 |

## One change to the input

On each example I ran the released step 240,000 model twice. The first run used the original five consecutive frames. For the control, I put the same middle frame in all five slots. The middle image, reference, weights, crop and inference settings stayed fixed.

```python
# x holds five RGB frames in chronological order, shaped [5, 3, 192, 192].
neighbors = x
repeated = x[2:3].expand(5, -1, -1, -1).contiguous()
# Pack each window as [1, 15, 192, 192] for the ONNX graph.
```

| Validation set | Pairs | Real frames, dB | Repeated, dB | Mean change, dB | Real frames won |
| --- | ---: | ---: | ---: | ---: | ---: |
| Fortnite | 160 | 35.052 | 35.010 | +0.043 | 129 |
| Overwatch | 352 | 38.109 | 38.049 | +0.060 | 243 |
| Quake | 112 | 37.411 | 37.403 | +0.009 | 70 |
| Team Fortress 2 | 176 | 37.026 | 36.958 | +0.068 | 141 |
| Valorant | 224 | 36.323 | 36.294 | +0.029 | 146 |
| **All** | **1,024** | **36.978** | **36.932** | **+0.046** | **729** |

Mean change uses unrounded scores. Higher PSNR indicates closer agreement with a known reference. It cannot tell you which version you would prefer to watch.

## Motion in Overwatch

I used the same 256 samples as the [release report](../REPORT.md#motion-and-interface-details). For each, I restored three successive middle frames from three overlapping windows. In the control, each window repeated **its own** middle frame, so the three predictions could still move. I compared changes in the predictions against changes in the references after alignment, using the same flow fields and masks for both conditions.

| Input | Mean aligned error on a 0–255 scale ↓ | Cases with lower error |
| --- | ---: | ---: |
| Real neighbors | 1.90214 | 217 |
| Repeated center | 1.91638 | 39 |

The mean fell by 0.743%. Both directions had to retain at least 5% valid pixels. This test leaves out unreliable areas where a player might still notice flicker.

## Scope and limitations

Five-frame video restoration has precedents, including [EDVR (2019)](https://arxiv.org/pdf/1905.02716#page=7). The question here is how much the surrounding frames contribute to this particular restoration model. Repeating a frame creates an unusual input. A network trained specifically for a single image could behave differently. This test cannot establish the best window length or attribute the full improvement over earlier releases to temporal context.

These are developer measurements on the validation data used for checkpoint selection. Patches from a recording can be related. The counts describe this set and do not estimate a population-wide win rate. For an example where the earlier model did better, see the [reticle test](../REPORT.md#where-the-average-hides-a-problem).

## Check the numbers

Run `python evaluation/check.py` from the [FPSSynthNet project folder](..) with Python 3.10 or later. The script uses only the standard library. It joins each row to [validation.csv](../validation.csv) by sample number and checks every real-window PSNR and reported motion score. Recomputing the summaries requires no download of footage or weights. The original gameplay and training shards remain private, so the tables support score verification only.

- [Frame results](frame-context.csv) include the game, the two RGB PSNR values, the original published PSNR and the mean absolute pixel change between predictions on a 0–255 scale.
- [Motion results](motion-context.csv) include both errors, the published error and the reduction from using real neighbors. Positive values favor real neighbors.
- The release ONNX file has [SHA-256](../SHA256SUMS) `c3e9c3f99fd281becf50dcf4e28ab4bffd786eccf88b582d8c71ec1ee7015a16`. The evaluation used OpenVINO 2026.5.1 on CPU with FP32 inference. I scored the central 320 × 320 RGB area of each 384 × 384 prediction using the reference on a 0–1 scale. Per-sample PSNR is −10 log₁₀ of mean squared error, with a floor of 10⁻¹⁰ on the error.

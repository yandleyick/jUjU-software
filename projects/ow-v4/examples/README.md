# OW-Synth V4 and bicubic on two moving patterns

Can a higher score hide a dimmer crosshair? On this test, yes. [OW-Synth V4](../README.md) produced a closer match across the grid, but bicubic kept the one-pixel white cross brighter. Both methods blurred the tiny moving numbers.

![Original, bicubic and OW-Synth V4 crops of a white cross over a moving ring, followed by the moving counter 084/100. The thin cross fades and the smallest digits blur in both reconstructions.](comparison.png)

The top row shows a stationary cross as a ring moves through it. The bottom row shows the same counter at heights of five and ten pixels. Each panel uses the middle frame (index 4) enlarged 6× with nearest-neighbor sampling. The scores cover five frames per pattern.

| Pattern | Method | RGB PSNR, higher is closer | Mean absolute error, lower is closer | Error on white detail, lower is closer |
| --- | --- | ---: | ---: | ---: |
| [Moving grid](grid.json) | Bicubic | 20.42 dB | 14.87 | 103.57 |
| Moving grid | OW-Synth V4 | 21.06 dB | 12.80 | 110.95 |
| [Moving counter](hud.json) | Bicubic | 22.25 dB | 6.96 | 109.93 |
| Moving counter | OW-Synth V4 | 23.08 dB | 5.52 | 102.08 |

On the grid, V4 improved overall PSNR by 0.64 dB while the error on white detail rose from 103.57 to 110.95. To see how that tradeoff plays out on gameplay, compare [V5 and V4 on small reticles](../../fpssynthnet/reticle.csv) alongside the [five-game results](../../fpssynthnet/REPORT.md).

The last column measures the 37 white pixels of the cross or the 71 white pixels in the smaller counter on each reference frame. It counts only those locations. It misses stray marks in the background and cannot tell whether someone can read the digits. We checked the white detail after seeing the overall result.

## Run on a CPU

Start in `projects/ow-v4` in a checkout containing the [ONNX parts](../weights/OWVSR_v4_Ultra_25M_fp16.onnx). Use a Python 3.12 virtual environment. These commands use one ONNX Runtime CPU thread. No PyTorch, GPU, FFmpeg or external footage is needed for the two generated tests.

```sh
python -m pip install -r examples/requirements.txt
python examples/compare_v4.py --out v4-grid
python examples/compare_v4.py --hud --out v4-hud
python examples/make_figure.py v4-grid v4-hud comparison.png
```

Choose fresh output paths. Omit `--out` for scores alone. Each output directory holds the reference and degraded PNGs, both reconstructions and `scores.json`. The first run uses [weights.py](../weights.py) to assemble and verify the 51.6 MB ONNX file in `models/`. The [source](../LICENSE) and [noncommercial model weights](../weights/LICENSE.md) have separate licenses.

## How it works

1. Generate nine 128 × 128 RGB frames. Average every 2 × 2 block, rounding half up, then encode each 64 × 64 frame separately as JPEG at quality 40 with 4:2:0 chroma subsampling. Decode back to RGB.
2. Reconstruct frames 2 through 6. Pillow bicubic resizes each center frame. V4 uses that frame and its two neighbors on each side, in chronological order. Both outputs are 8-bit RGB.
3. Compare each reconstruction with the original, before degradation. Ignore 16 pixels around all four edges. Pool the central 96 × 96 RGB values across all five frames. PSNR is `10 × log10(255² / pooled mean squared error)`. Absolute errors use the 0–255 channel scale.

The JSON files record package versions and SHA-256 digests of the model and both nine-frame sequences in raw RGB order. Compare those first if scores differ. JPEG libraries, processors and inference runtimes can change the final pixels.

This is a small synthetic check. It uses independent JPEG frames, unlike most recorded gameplay. It cannot establish performance on a full video, temporal stability, viewing preferences or real-time speed. The [PHEROMONES test](../GAMEUP8.md) used different data and scoring. Bicubic had the highest average PSNR there.

## Try your own frames

Use nine consecutive 128 × 128 RGB PNGs named `frame00.png` through `frame08.png`. For example, with FFmpeg and an SDR clip at least 128 pixels in both dimensions, extract a central crop into a new folder.

```sh
mkdir sample
ffmpeg -n -loglevel error -i my-clip.mp4 -vf "crop=128:128" -frames:v 9 -fps_mode passthrough -pix_fmt rgb24 -start_number 0 sample/frame%02d.png
python examples/compare_v4.py --frames sample --out v4-custom
```

The script treats these crops as references and degrades them again. Existing artifacts can therefore count as details to preserve. Custom scores omit the white-detail column. Frames stay on your computer.

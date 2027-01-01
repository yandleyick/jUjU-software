# OW-Synth V4 Ultra 25M

**Current model · [FPSSynthNetv5](../fpssynthnet/README.md)** · [Compare three games](https://yandleyick.com/FPSSynthNetv5#three-games) · [V5 results and crosshair tests](../fpssynthnet/REPORT.md)

Use the notebook and weights below to run the earlier model I called OWSynthNet v4 in *LOCAL ATLANTA RESIDENT*.

For a new edit, start with V5 and check the HUD. V5 matched the reference more closely on [961 of 1,024 samples](../fpssynthnet/validation.csv) by RGB PSNR. V4 scored higher on average at all four crop sizes in a [separate test of nine visible reticles](../fpssynthnet/reticle.csv).

[Open in Colab](https://colab.research.google.com/github/yandleyick/jUjU-software/blob/main/projects/ow-v4/Restore.ipynb) · [Run locally](#run-locally) · [Train from scratch](TRAINING.md) · [Model files](weights/LICENSE.md) · [Project directory](../README.md)

I’m [Julian McLendon (candlestick)](https://yandleyick.com/). I built this video restoration model at [^jUjU software](../../README.md).

**Restore compressed gameplay at twice the width and height, frame for frame.** OW-Synth V4 uses the two frames before and after each picture to reduce compression artifacts. Thin crosshairs can still fade and small text can blur. [See where V4 loses detail](#what-happens-to-a-one-pixel-crosshair). A 1920 × 1080 recording at 60 fps comes out at 3840 × 2160 at 60 fps.

[Watch the V4 comparison on YouTube](https://www.youtube.com/watch?v=iL5T6Tskrsg) or [inspect 60 crops from *PHEROMONES*](GAMEUP8.md). The footage includes flashing lights and fast camera movement.

The [code is MIT licensed](LICENSE). The [pretrained weights are CC BY-NC-SA 4.0](weights/LICENSE.md) for noncommercial use. Both the PyTorch checkpoint and ONNX export are included in Git. No account, external model host, V3 installation or Drive mount is needed for local inference.

## Try it on Colab

Open [Restore.ipynb](https://colab.research.google.com/github/yandleyick/jUjU-software/blob/main/projects/ow-v4/Restore.ipynb), select a GPU and run the cells in order. The default demo generates a short test pattern. Uncheck **demo** to upload your own clip. The notebook checks the connected GPU, verifies both model files and offers the finished MP4 for download. Save it before the temporary runtime expires.

## Run locally

Use Python 3.11 or 3.12, a CUDA build of PyTorch, and FFmpeg 6 or newer with `ffprobe`, `setts` and either HEVC NVENC or 10-bit libx265. A GPU with enough memory for the full input frame is recommended. Install [PyTorch for your GPU](https://pytorch.org/get-started/locally/) in a virtual environment first.

```sh
git clone --depth 1 https://github.com/yandleyick/jUjU-software.git
cd jUjU-software/projects/ow-v4
python -m pip install -r requirements.txt
python restore.py input.mp4 restored.mp4
```

The first run assembles the PyTorch model in `models/` and checks its SHA-256. To get both standalone model files, run `python weights.py`. The [weight manifest](weights/LICENSE.md) lists their sizes, checksums and attribution.

| Option | Use |
| --- | --- |
| `--encoder auto` | Probe NVENC first, then try libx265. Inference stays on the selected device. |
| `--segment 300` | Verify and save progress every 300 frames. Use a smaller number for shorter recovery intervals. |
| `--compile` | Try PyTorch graph compilation on CUDA. Keep the graph only if it is faster and close to the eager result on the first input. |
| `--weights path/to/ema.pth` | Run a compatible V4 checkpoint from your own training run. |
| `--device cpu --encoder x265` | Run small checks without CUDA. Full-resolution CPU inference is slow. |

**Recovery.** Repeat the same command after an interruption. Verified segments live in a folder such as `restored.mp4.owv4/`. The renderer checks the source and model hashes, resumes at the first incomplete segment and reads the two preceding frames for context. Keep that folder until you've checked the final video. Allow room for both the segments and the joined output. Existing output files are protected.

**Input.** Use progressive, constant-rate video starting at zero, square pixels, even dimensions of at least 64 × 64 and 8-bit YUV 4:2:0. The renderer assumes SDR BT.709 limited range and left-sited chroma when tags are missing. Convert HDR, rotated, interlaced or variable-rate material before use. The first audio stream must be MP4-compatible, such as AAC. Additional audio, chapters and subtitles are omitted.

**Output.** HEVC Main 10, 4:2:0, limited-range BT.709 with the first audio track copied. Output fps describes playback speed. Processing is offline. Look closely at fast cuts, thin text and particles, especially on footage with heavy compression. Predicted detail can differ from the original scene.

## What the model sees

```text
     t−2        t−1         t         t+1        t+2
      │          │          │          │          │
      └──────────┴──────────┼──────────┴──────────┘
                shared Haar feature encoder
                            │
                 center-guided temporal fusion
                            │
                multiscale restoration network
                            │
           2× residual + color and edge constraints
                            │
                  restored center frame
```

The [25,567,136-parameter model](research/v4_student_model.py) processes five RGB frames in chronological order. The [renderer](restore.py) repeats the nearest picture at the start and end. It preserves the original timeline without frame interpolation.

For ONNX, use opset 17 with float32 input `input` shaped `[1, 15, H, W]` in the range [0, 1]. Concatenate RGB channels in time order. Reflect-pad the right and bottom to multiples of 64. The model uses FP16 internally and returns float32 `output` of shape `[1, 3, 2H, 2W]`. Crop back to twice the original dimensions. A 1080-line frame is padded to 1088 lines and cropped to 2160 after inference.

## Validation and render history

The training run finished at **120,000 steps**. The released exponential moving average (EMA) weights come from **step 70,000**, which had the highest recorded validation PSNR.

| Checkpoint | Bicubic RGB PSNR | V4 RGB PSNR | Gain |
| --- | ---: | ---: | ---: |
| Selected · 70,000 | 31.8071 dB | 33.0430 dB | +1.2358 dB |
| Final · 120,000 | 31.6749 dB | 32.7955 dB | +1.1206 dB |

Each row compares predictions with bicubic upsampling on that validation pass. The trainer averages batch PSNR against paired targets. Sampled patches vary between passes. These are internal measurements from the private training run.

The selected model processed **11,546 frames** of a 1080p60 gameplay edit on Colab L4 hardware. The 4K60 master passed a full decode, matched the source video and audio timestamps and preserved the AAC payload byte for byte. That run used the original production renderer. This portable CLI uses the same network and weights, with configurable dimensions, frame rate and recovery.

[Compare V4 with GameUp8 on PHEROMONES](GAMEUP8.md) · A separate test measures how closely V4, eight-pass GameUpV2 and bicubic interpolation reconstruct 60 downsampled crops of the crosshair, kill feed and lower HUD.

## What happens to a one-pixel crosshair?

[Run two synthetic examples on a CPU](examples/README.md) with the released ONNX model. On a moving grid, V4 had higher overall PSNR than bicubic, but the thin white cross came out darker. In the separate [PHEROMONES gameplay test](GAMEUP8.md), bicubic had the highest average PSNR. These first-party checks measure pixel differences. They can’t tell you which clip looks best in motion.

[![Original, bicubic and OW-Synth V4 crops of a one-pixel crosshair and moving digits](examples/comparison.png)](examples/README.md)

To cite or repeat these tests, use [OW-Synth V4 at commit `cf4ad23`](https://github.com/yandleyick/jUjU-software/tree/cf4ad235542c66c845d1448ebdde6025491b6a77/projects/ow-v4). This snapshot fixes the model files, test scripts and reference scores to the same version.

## Test and extend

```sh
python -m unittest -v test_release
```

The tests cover short clips, temporal boundaries, damaged-segment recovery, fractional frame rates, audio integrity and model hashes. The video test uses libx264 and libx265. Install `onnxruntime` to include the PyTorch/ONNX comparison. See the [training guide](TRAINING.md) for the CPU training check, dataset layout, teacher-free training and ONNX export.

This distribution covers the V4 source and model files in this directory. Recordings, music, private training data and the [V3 workflow](../owsynthnet/README.md) are separate. Third-party software remains under its own terms. This is an independent project, unaffiliated with Blizzard Entertainment.

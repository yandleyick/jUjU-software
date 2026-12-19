# Training OW-Synth V4

[Back to the project](README.md) · [Model](research/v4_student_model.py) · [Trainer](research/v4_distill_train.py) · [Codec simulation](research/v4_twitch_codec_degrader.py)

## Start with your own recordings

Use Python 3.11 or newer, a CUDA build of PyTorch and FFmpeg with libx264, libx265 and zscale. Run commands from `projects/ow-v4`. Keep recordings and cached tensors out of version control.

```sh
python -m pip install -r requirements-train.txt
python research/v4_distill_train.py --smoke-cpu
```

The CPU check uses generated samples and a smaller network. It exercises backpropagation, temporal loss, validation, checkpoint reload and ONNX export. A full training run needs considerably more compute.

For a first run, put two or more high-quality recordings you have permission to use in `data/clean`. Aim for native 1080p or 1440p gameplay with camera turns, dark walls, thin outlines, small UI text and fast effects. Use at least 30 consecutive frames per clip. Keep entire matches in one split, including alternate exports of the same match.

```text
data/clean/
  match_01.mp4
  match_02.mp4
  val_match_03.mp4
```

Prefix validation files with `val_`. Keep your final test footage outside this directory. If you use the direct video loader without a validation prefix, it reserves the last one or two clips in sorted order. The pre-staged workflow expects explicit validation clips.

## Train from scratch without a teacher

Use a fresh output directory. The following command does one update with the smaller preset and saves a checkpoint. It is a quick way to check the data path.

```sh
python research/v4_distill_train.py --clean-room-mit --clean-clips-dir data/clean --out-dir runs/check --preset proto_5m --steps 1 --patch-lr 64 --batch-size 1 --num-workers 0 --save-every 1 --log-every 1
```

For the full model, precompute compressed groups of pictures (GOPs) on fast storage. This caches both high-resolution targets and low-resolution inputs. Start with one GOP per clip to estimate disk space. Choose a larger pool for training.

```sh
python research/v4_distill_train.py --prestage-only --clean-clips-dir data/clean --prestage-gops-dir data/gops --gops-per-clip 8
python research/v4_distill_train.py --preset ultra_25m --clean-room-mit --prestage-gops-dir data/gops --out-dir runs/clean --curriculum-120k --steps 120000 --ema-decay 0.9995 --num-workers 2 --save-every 2000 --export-final-onnx runs/clean/model.onnx
```

- The trainer adjusts batch and patch sizes to available GPU memory. Stages switch at steps 50,400 and 96,000. Stage one emphasizes spatial reconstruction. The later stages evaluate three consecutive predictions, with a lower learning rate for the final stage.
- `--clean-room-mit` disables teacher supervision and excludes real distillation shards. It does not grant rights to any recordings, pretrained features or prior checkpoints. LPIPS can fetch pretrained AlexNet parameters on first use. Check the terms of your inputs and dependencies for your use case.
- To resume a teacher-free run, repeat its training command with `--resume runs/clean/owvsr_v4_ultra_25m_latest.pth`. Keep the dataset, split and output directory the same. The latest checkpoint carries the optimizer state. Use only trusted checkpoints and datasets.
- The best EMA checkpoint is selected by validation PSNR. Use it with `python restore.py input.mp4 output.mp4 --weights runs/clean/owvsr_v4_ultra_25m_best_ema.pth`. Inspect motion, outlines, text and skin texture on new clips before choosing an export.

## How the published run differs

The released model completed 120,000 updates with the Ultra 25M preset on a Colab A100. Training used paired clean/degraded samples and an offline pool of 261 examples across nine shards from an OW-Synth v3-HD teacher. The configured real-clip sampling probability was 15% in stages one and two, then 7.5% in stage three. The teacher loss weight decayed to zero. The best recorded EMA was at step 70,000.

The private clips, teacher pipeline, cached targets and optimizer history are excluded from this distribution. The commands above train a new model on your data. Exact reproduction of the published weights would require the original training inputs and run state. See the [weight terms and attribution](weights/LICENSE.md).

For experiments with your own offline teacher, omit `--clean-room-mit` and provide a directory of trusted tensor shards with `--real-distill-dir`. The loader and crop rules are in `LiveOverwatchClipDataset` in the [trainer](research/v4_distill_train.py). The five-frame network runs on its own at inference time.

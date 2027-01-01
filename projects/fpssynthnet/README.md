# FPSSynthNetv5

**2× video restoration for compressed FPS gameplay** · 240,000-step EMA · 51,727,400 parameters · [MIT](LICENSE)

Five consecutive RGB frames go in. The model restores the middle frame at twice the width and height. A 1080p60 recording becomes 4K60 with the original frame timing. The model does no frame interpolation.

[Watch the comparison](https://yandleyick.com/FPSSynthNetv5) · [Read the release report](https://github.com/yandleyick/jUjU-software/blob/main/projects/fpssynthnet/REPORT.md) · [Open in Colab](https://colab.research.google.com/github/yandleyick/jUjU-software/blob/main/projects/fpssynthnet/Restore.ipynb)

![Would You Still Love Me? A frame from the 4K60 restoration](https://yandleyick.com/fps-v5/v5-share.jpg)

[Compare the original 1080p recording with the 4K output](https://yandleyick.com/FPSSynthNetv5#compare) at three matching moments from *Would You Still Love Me?* by candlestick. The input is already compressed. Inspect the hit marker and the outlines of moving players at high zoom.

## Download

[Get both weights on Hugging Face](https://huggingface.co/yandleyick/FPSSynthNet/tree/main) or use the direct downloads below. For questions about a restoration, [join the release discussion](https://huggingface.co/yandleyick/FPSSynthNet/discussions/1) with a game and timestamp.

| File | Size | Use |
| --- | ---: | --- |
| [FPSSynthNetv5_2x_fp16.onnx](https://yandleyick.com/FPSSynthNetv5/downloads/FPSSynthNetv5_2x_fp16.onnx) | 103.99 MB | Dynamic ONNX graph, opset 17, float32 input and output, internal FP16 operations |
| [model.safetensors](https://yandleyick.com/FPSSynthNetv5/downloads/model.safetensors) | 103.52 MB | Averaged PyTorch state dictionary for the archival_50m architecture |
| [SHA256SUMS](https://github.com/yandleyick/jUjU-software/blob/main/projects/fpssynthnet/SHA256SUMS) | | Published file hashes |

## Run a five-frame example

Use Python 3.11 or 3.12. Download the ONNX file into the example directory or use the verified download command in the [GitHub project](https://github.com/yandleyick/jUjU-software/tree/main/projects/fpssynthnet). Supply five consecutive frames from one shot, all the same size. The output corresponds to the third input.

```sh
python -m pip install -r requirements.txt
python download.py onnx
python restore_frame.py 0001.png 0002.png 0003.png 0004.png 0005.png -o restored.png
```

For CUDA, install a compatible GPU build of ONNX Runtime in place of its CPU package and add `--cuda`. Try a small crop first. Full-resolution inference uses substantial memory and can take a long time on CPU.

## Restore video or use PyTorch

From this project directory, run the following after installing the dependencies. The downloader checks the SHA-256 digest before installing a file. The video example needs FFmpeg and ffprobe on PATH. It handles SDR, constant-frame-rate clips and copies the timeline of the first audio stream into an AAC track. Run one shot at a time where practical. The command below limits processing to 30 frames. Omit `--frames 30` for the entire file.

```sh
python download.py onnx
python restore_video.py gameplay.mp4 preview.mp4 --frames 30 --cuda
```

For PyTorch, install a suitable PyTorch build and safetensors. Run `python download.py torch`, then use `from model import load_model` and `net = load_model()`. Call `net(x, return_aux=False)` under `torch.inference_mode()` using the input described above. The [Colab example](Restore.ipynb) uses the PyTorch weights and requests one local upload without mounting Drive.

## Benchmark TensorRT

Run [the optional Colab benchmark](Benchmark.ipynb) on an idle GPU with at least seven frames of your own 16:9 SDR footage. It compares PyTorch and TensorRT with CUDA graphs, fixed 1080p inputs, the same padding and the same 240k weights. It reports engine build time, mean and maximum pixel differences and inference time. A speedup only helps a full job when the saved time exceeds the engine build cost. The benchmark excludes decoding, encoding and uploads. This is an experimental tool. The [NVIDIA benchmarking guide](https://docs.nvidia.com/deeplearning/tensorrt/latest/performance/benchmarking.html) describes timing GPU workloads.

## Research files

[Architecture](architecture.json) · [Network](research/v5_student_model.py) · [Layers](research/layers.py) · [Training loop](research/train.py) · [Scores](evaluation.json)

The training code expects prepared shards. The included synthetic test checks the pipeline without private recordings. Use only trusted shard and resume files.

```sh
python -m pip install -r requirements-research.txt
python research/train.py --smoke-cpu
```

## Model contract

Concatenate the frames from oldest to newest as R,G,B triples in the range [0,1]. The input named `input` has shape `[1,15,H,W]`. Reflect-pad both axes to multiples of 64, sharing the padding across opposite edges. The `output` has shape `[1,3,2H,2W]`. Trim twice each padding amount and clamp to [0,1]. For 1080p, pad four rows above and below, then trim eight output rows at each edge. Repeat boundary frames when temporal context is missing.

## Results and limits

V5 scored higher than V4 on **961 of 1,024** paired examples by RGB PSNR. It ranked first among [all five methods](evaluation/methods.md) on **924**. The [frame context experiment](evaluation/README.md) asks a different question. How much does V5 gain when the four surrounding frames contain real motion?

Across 1,024 paired validation samples from five games, the released ONNX scored **36.978 dB** mean RGB PSNR. V4 averaged 35.623 dB, single-pass GameUpV2 averaged 34.204 dB and bicubic averaged 35.126 dB. The full [report](https://github.com/yandleyick/jUjU-software/blob/main/projects/fpssynthnet/REPORT.md) gives per-game results, coverage, sample counts, checkpoint selection and failure cases.

Thin reticles, fine text and rapidly changing effects can soften or shift. Check rapid cuts for frames borrowed from the previous shot. Keep the original file when exact HUD text, aim position or other evidence matters. The model estimates missing detail. It cannot recover an authoritative native 4K image.

## Author and license

[Julian McLendon (candlestick)](https://yandleyick.com/) · [^jUjU software](https://github.com/yandleyick/jUjU-software/tree/main/projects/fpssynthnet) · [ORCID](https://orcid.org/0009-0003-6214-6929)

The [MIT license](LICENSE) covers this V5 source code and these V5 weights. Games, sample recordings, soundtracks, dependencies, earlier models and third-party material retain their own terms. Training videos and optimizer state are excluded.


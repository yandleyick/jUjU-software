---
license: cc-by-nc-sa-4.0
library_name: pytorch
tags:
  - ow-synth
  - video-super-resolution
  - super-resolution
  - video-upscaling
  - video-restoration
  - overwatch
  - onnx
---

# Julian McLendon — OW-Synth V4 Ultra 25M

**[Julian McLendon (candlestick)](https://yandleyick.com/) · ^jUjU software · [ORCID](https://orcid.org/0009-0003-6214-6929)**

OW-Synth V4 restores compressed gameplay at twice the width and height. A 1920 × 1080 recording at 60 fps becomes 3840 × 2160 at 60 fps. Each output frame keeps the timestamp of its source frame. Rendering runs offline.

[Current model · FPSSynthNetv5](https://github.com/yandleyick/jUjU-software/tree/main/projects/fpssynthnet) · [Watch the V4 comparison](https://www.youtube.com/watch?v=iL5T6Tskrsg) · [Code and setup](https://github.com/yandleyick/jUjU-software/tree/main/projects/ow-v4) · [Run in Colab](https://colab.research.google.com/github/yandleyick/jUjU-software/blob/main/projects/ow-v4/Restore.ipynb)

## How it works

For each frame, the network reads two earlier frames, the current frame and two later frames. A shared Haar encoder extracts features from each. The center frame guides how the network combines them. A multiscale network predicts corrections at 2× resolution. The renderer repeats the nearest frame at the boundaries.

The model has **25,567,136 parameters**. It works best as a starting point for restoring SDR gameplay edits. Check the original alongside the render, especially at cuts and around fast motion. Thin crosshairs can fade, small text can blur and new texture can be inaccurate. Keep the source for any decision that depends on exact pixels or legible text.

## Choose a file

| File | Use | Bytes |
| --- | --- | ---: |
| `owvsr_v4_ultra_25m_best_ema.pth` | PyTorch checkpoint for the video renderer | 51,301,531 |
| `OWVSR_v4_Ultra_25M_fp16.onnx` | ONNX graph, opset 17, FP16 internally | 51,642,475 |

For a whole clip, follow the [local setup](https://github.com/yandleyick/jUjU-software/tree/main/projects/ow-v4#run-locally). With the checkpoint in the project directory, run the following command there.

```sh
python restore.py input.mp4 restored.mp4 --weights owvsr_v4_ultra_25m_best_ema.pth
```

Use progressive, constant-rate SDR footage with square pixels and 8-bit 4:2:0 input. The renderer writes 10-bit HEVC and copies the first compatible audio stream. See the linked setup for the full media requirements.

### Restore one frame with ONNX Runtime

Install NumPy and ONNX Runtime. Place the ONNX file in the working directory. Pass five RGB frames in chronological order as a uint8 array of shape `[5, H, W, 3]`, with H and W at least 64.

```python
import numpy as np
import onnxruntime as ort

session = ort.InferenceSession(
    "OWVSR_v4_Ultra_25M_fp16.onnx", providers=["CPUExecutionProvider"]
)

def restore_center(frames):
    _, h, w, _ = frames.shape
    x = frames.transpose(0, 3, 1, 2).reshape(1, 15, h, w)
    x = np.pad(x, ((0, 0), (0, 0), (0, -h % 64), (0, -w % 64)), mode="reflect")
    y = session.run(["output"], {"input": x.astype(np.float32) / 255.0})[0]
    rgb = y[0, :, :2*h, :2*w].transpose(1, 2, 0)
    return np.rint(np.clip(rgb, 0, 1) * 255).astype(np.uint8)
```

Both graph endpoints use float32. Padding a 1080-line input to 1088 produces 2176 output lines. The crop keeps the first 2160.

## Training and evaluation

The [training run](https://github.com/yandleyick/jUjU-software/blob/main/projects/ow-v4/TRAINING.md) used paired clean and degraded samples plus 261 cached examples from the OW-Synth v3-HD teacher pipeline. Teacher supervision tapered to zero. Training ended at 120,000 steps. The released exponential moving average (EMA) checkpoint came from step 70,000, the highest recorded validation score. Private clips, teacher targets and optimizer state are excluded.

| Test | V4 RGB PSNR | Bicubic RGB PSNR |
| --- | ---: | ---: |
| Internal validation at step 70,000 | 33.0430 dB | 31.8071 dB |
| [60 gameplay crops from one edit](https://github.com/yandleyick/jUjU-software/blob/main/projects/ow-v4/GAMEUP8.md) | 34.67 dB | 38.39 dB |

Higher PSNR means a closer pixel match. Compare methods within each row. The two tests use different targets and averaging methods. On a [synthetic moving grid](https://github.com/yandleyick/jUjU-software/tree/main/projects/ow-v4/examples), V4 improved the overall score while making a one-pixel crosshair dimmer. These tests leave motion stability and viewer preference open.

## File integrity

The [original manifest](https://github.com/yandleyick/jUjU-software/blob/main/projects/ow-v4/weights/LICENSE.md) lists these SHA-256 digests.

```text
5a3e9b2d3e75ec5188880fe95674ed384001dce374d29219306095c82c1d9bb0  owvsr_v4_ultra_25m_best_ema.pth
602719f3f7e1bed7e7d6df3d8138eec25c9f6a190ccce350948641e8e2542ebc  OWVSR_v4_Ultra_25M_fp16.onnx
```

## License and credit

© 2026 yandleyick. The checkpoint and ONNX export are licensed under [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/) for noncommercial use. Credit OW-Synth V4 Ultra 25M by [yandleyick](https://github.com/yandleyick/jUjU-software/tree/main/projects/ow-v4), retain attribution and license links, identify changes and share adaptations under the same license. The [V4 source and documentation](https://github.com/yandleyick/jUjU-software/blob/main/projects/ow-v4/LICENSE) use the MIT license.

The v3-HD teacher pipeline used [2× GameUpV2-TSCUNet by Kim2091](https://openmodeldb.info/models/2x-GameUpV2-TSCUNet) under [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/). V4 is a separately trained student with its own architecture and parameters. The ONNX export converts the selected EMA checkpoint. No teacher model, gameplay footage or music is distributed with these weights. This independent project has no affiliation with Blizzard Entertainment or endorsement from the teacher model's creator.

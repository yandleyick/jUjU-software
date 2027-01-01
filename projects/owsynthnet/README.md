# OwSynthNet

[^jUjU software](../../README.md) · [Project directory](../README.md) · **[FPSSynthNetv5](../fpssynthnet/README.md) · OW-Synth V4 · Private V3**

I’m [Julian McLendon (candlestick)](https://yandleyick.com/). My current model, [FPSSynthNetv5](../fpssynthnet/README.md), restores compressed gameplay at twice the width and height with the original frame timing. [Compare three games](https://yandleyick.com/FPSSynthNetv5#three-games) or [try V5 in Colab](https://colab.research.google.com/github/yandleyick/jUjU-software/blob/main/projects/fpssynthnet/Restore.ipynb).

A fast turn can smear a thin red outline. Sharpening the whole frame can put a bright edge around every letter in the kill feed. I want to clean up the first problem without introducing the second.

## Compare the footage

Both V4 and V5 take five frames. I tested [how much the surrounding frames help V5](../fpssynthnet/evaluation/README.md) by repeating the center frame five times. Real neighbors raised mean RGB PSNR by 0.046 dB and helped on 729 of the 1,024 examples.

[Inspect a V5 restoration](https://yandleyick.com/FPSSynthNetv5#compare) from *Would You Still Love Me?* Select **Hit marker** at 00:42.500 and drag the divider over the kill feed. V5 outscored V4 on 961 of 1,024 validation samples by RGB PSNR, while V4 scored higher on average in a separate test of nine visible reticles. [Read the report](../fpssynthnet/REPORT.md).

[Watch the earlier Overwatch comparison](https://www.youtube.com/watch?v=iL5T6Tskrsg) for the V4 restoration of Cursed’s *PHEROMONES*. [Run V4](../ow-v4/README.md) or [try the CPU test](../ow-v4/examples/README.md).

I also compared V4, GameUp8 and bicubic interpolation on [60 crops from one clip](../ow-v4/GAMEUP8.md). V4 matched the source pixels more closely than GameUp8 on 50 crops. Bicubic had the highest average score across all three methods.

## How V3 works

OwSynthNet is the neural network in my **OW-Synth v3-HD** restoration workflow for 720p and 1080p gameplay. It compares an enlarged source frame with versions processed by GameUp and Real-ESRGAN. It learns how much detail and color to take from each version in different parts of the picture.

I limit how far the result can move from local brightness and color values. The rules are tighter around the HUD and kill feed. On a short test render I check three things before processing a full edit.

1. Can I still read the smallest text when the camera moves?
2. Does an enemy outline stay the same width as the player crosses the frame?
3. Does texture stay in place when I play the shot at full speed?

## Published restoration tools

[FPSSynthNetv5 code and weights](../fpssynthnet/README.md) use the [MIT license](../fpssynthnet/LICENSE). [Download PyTorch or ONNX](https://huggingface.co/yandleyick/FPSSynthNet/tree/main).

I keep the V3 network and its weights private. [Natural v3](../natural/README.md) covers the frame recovery code I published in the Creator Toolkit.

I released [OW-Synth V4 Ultra 25M](../ow-v4/README.md) as a standalone model. It takes five consecutive frames and restores the middle one at twice the width and height. A 1080p60 recording comes out at 4K60.

The V4 code uses the MIT license. The [PyTorch and ONNX weights](../ow-v4/weights/LICENSE.md) use CC BY-NC-SA 4.0.

[Run V4 locally](../ow-v4/README.md#run-locally) · [Open in Colab](https://colab.research.google.com/github/yandleyick/jUjU-software/blob/main/projects/ow-v4/Restore.ipynb) · [Validation results](../ow-v4/README.md#validation-and-render-history)

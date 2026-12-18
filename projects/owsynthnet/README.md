# OwSynthNet

[^jUjU software](../../README.md) · [Project directory](../README.md) · **In development**

A fast turn can turn a thin red outline into a smear. Sharpening the whole frame can put a bright edge around every letter in the kill feed. I want to clean up the first problem without introducing the second.

## How it works

OwSynthNet is the neural network in my **OW-Synth v3-HD** restoration workflow for 720p and 1080p gameplay. It compares an enlarged source frame with versions processed by GameUp and Real-ESRGAN. It learns how much detail and color to take from each version in different parts of the picture.

I limit how far the result can move from local brightness and color values. The rules are tighter around the HUD and kill feed. On a short test render I check three things before processing a full edit.

1. Can I still read the smallest text when the camera moves?
2. Does an enemy outline stay the same width as the player crosses the frame?
3. Does texture stay in place when I play the shot at full speed?

## Development

The network and weights are private. [Natural v3](../natural/README.md) covers the published frame-recovery code. [V4 research](../ow-v4/README.md) explores whether one model can take over more of the restoration process.

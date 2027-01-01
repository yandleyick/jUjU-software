# Adjustable audio limiter

[^jUjU software](../../README.md) · [Project directory](../README.md) · **Private build**

I built a browser player to hear when turning up game audio starts to flatten the loudest moments. It shows output peak and gain reduction while a clip plays.

## How I compare levels

1. Pick a clip and start with **0 dB** of input gain. Replay a quiet lead-in followed by a loud hit.
2. Raise the input in **0.5 dB** steps. Watch how much gain the limiter takes back during the hit.
3. Use **Restart** to compare the same passage. **Save limited WAV** exports the processed audio.

The input control covers 0 to +40 dB. The stereo channels share a gain adjustment, with 5 ms of lookahead, an 80 ms release and a fixed **−10 dBFS sample ceiling**.

## What the ten-clip test checked

At the **+10 dB** preset, the saved report shows all ten clips peaking at −10 dBFS to the displayed precision. A sample peak tells me where the loudest sample landed. I still listen for pumping, changes in the stereo image and whether the hit cuts through the mix.

The player and source recordings stay in my private audio archive.

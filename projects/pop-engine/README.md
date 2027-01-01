# Doomfist rollout · overlay engine

[^jUjU software](../../README.md) · [Project directory](../README.md) · **Private build**

I built a browser presentation to explain a Doomfist movement sequence. The overlay renderer handles the graphics that sit on top of the gameplay. Its timing data lets me check when a caption appears, when a chapter changes and where a sound cue belongs.

## One frame clock for picture and sound

The version 7 timing sheet spans **nine acts** and **75,600 frames** at 60 fps, exactly **21 minutes**. It lists **77 markers** across the timeline, 35 chapter cuts and 42 caption entries.

At 48 kHz, one video frame corresponds to **800 audio samples**. If I move a caption by three frames, a cue tied to that caption moves by 2,400 samples. I can check the alignment against the frame numbers before choosing a sound.

This timing pass used a silent audio track. The 77 markers count visual timing events. The separate audio renderer handles audible effects.

[How I time an edit](../automatic-editing-agents/README.md) · [How I check transitions](../scene-player/README.md)

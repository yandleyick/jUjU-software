# [Mahasamadhi](https://yandleyick.com/mahasamadhi/?via=github-software)

[^jUjU software](../../README.md) · [Project directory](../README.md) · **Live site**

Mahasamadhi is an interactive 3D film about Gandalf’s death and return. It follows him from the fire beneath the bridge of Khazad-dûm to the snow on Zirakzigil, over Mordor and back to the Fellowship in a forest clearing. You can let the camera carry you through all four scenes like a film, or take control and explore them from your own angle.

*When Gandalf the Grey returns as Gandalf the White, how much of him is still the same?*

## How I optimized the artwork

The entrance loads stills first. WebGL starts when you choose **Enter 3D**. The artwork selects a graphics preset for your device and can switch to **Lite** if the frame rate is low at startup. You can also change the preset yourself.

Lite draws fewer particles, uses lower-resolution shadows and loads lighter versions of all eight Fellowship figures. Together, those eight model files take **4.7 MiB in Lite mode** and **42.8 MiB at full detail**. That saves about **89%** of the model data for those figures.

Choose the recorded soundtrack, live synth or silence before you enter.

## Choose a view

| View | What opens |
| --- | --- |
| [Stills](https://yandleyick.com/mahasamadhi/?via=github-software#stills) | Pick a scene and inspect a single frame before loading any 3D graphics. |
| [Interactive artwork](https://yandleyick.com/mahasamadhi/?via=github-software) | Explore the scenes in the browser or follow the automatic camera moves. |
| [Watch the tour](https://yandleyick.com/mahasamadhi/watch/?via=github-software) | Play the full 13-minute, 54-second film in HD at 30 fps or 4K at 120 fps without running WebGL. |

The film features all six tracks from *HATE* by Bruxely! It contains explicit lyrics. The artwork and film both have flashing lights and rapid camera movement. The 3D version still needs WebGL 2 and can use a lot of GPU memory. The first scene may take a minute to open. Choose the stills to skip the motion and 3D rendering.

## After the film

At the end, choose **Continue in 3D** for the [Chicago Midway reader](../midway/README.md) or **Read without 3D** for the text version of *The last flight home*.

[About the site](../site/README.md) · [Website / App Design](../website-app-design/README.md)

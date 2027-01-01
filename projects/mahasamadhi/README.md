# [Mahasamadhi](https://yandleyick.com/mahasamadhi/)

[^jUjU software](../../README.md) · [Project directory](../README.md) · **Live site**

Mahasamadhi is an interactive 3D film about Gandalf’s death and return. It follows him from the fire beneath the bridge of Khazad-dûm to the snow on Zirakzigil, over Mordor and back to the Fellowship in a forest clearing. You can let the camera carry you through all four scenes like a film, or take control and explore them from your own angle.

*When Gandalf the Grey returns as Gandalf the White, how much of him is still the same?*

## Real-time cinematography

Mahasamadhi is a specialized WebGL 2 graphics engine built on Three.js. Its strongest work is in the wide shots. On the bridge, the Balrog fills the cavern with fire, yet the small white light at the tip of Gandalf’s staff gives him equal weight in the frame.

<p align="center">
  <a href="https://yandleyick.com/exhibit/stills/summit.webp"><img width="49%" src="https://yandleyick.com/exhibit/stills/summit-small.webp" alt="On Zirakzigil, fine gold rings surround Gandalf in the snow."></a>
  <a href="https://yandleyick.com/exhibit/stills/return.webp"><img width="49%" src="https://yandleyick.com/exhibit/stills/return-small.webp" alt="In the clearing, the Fellowship forms a circle around Gandalf."></a>
</p>

On Zirakzigil, gold rings turn around a solitary figure. The clearing repeats that composition with the Fellowship standing in a circle. The shape is almost the same. What felt like isolation now feels like belonging.

That change is where the engine earns its place among cinematic uses of WebGL. Each scene has its own camera path, color grade and glow. The figures look simpler up close, but from the guided camera even a point of light can carry the scene.

## Shader Lab

On desktop, [enter Mahasamadhi](https://yandleyick.com/mahasamadhi/) and continue through the prologue. Choose **Shader Lab** in the top bar or press **F**. You can work with the pointer alone. Most of the controls are labeled in Korean.

Try it on the summit. Turn on **잉크 분출** (Ink burst) and move the pointer across the gold rings. **대칭 잠금** (Symmetry lock) mirrors the two halves of the inkblot. Switch from **오버레이** (Overlay) to **굴절** (Refraction) and watch the rings bend as the ink passes over them. **단독** (Solo) shows the ink by itself.

| Effect | What to try |
| --- | --- |
| Glitch | Under **datamosh?**, try **버스트** (Burst). The seven presets mix twelve channels, including VHS tracking, RGB separation and CRT effects. |
| Foil | Under **holo?**, choose one of four finishes and press **스윕** (Sweep) to send a band of iridescent light across the image. |

Press **F** again to hide the panel and watch the effects with the moving camera. To return to the original image, scroll down in the panel and choose **전체 끄기** (All off).

## How I optimized the artwork

The entrance loads stills first. WebGL starts when you choose **Enter 3D**. The artwork selects a graphics preset for your device and can switch to **Lite** if the frame rate is low at startup. You can also change the preset yourself.

Lite draws fewer particles, uses lower-resolution shadows and loads lighter versions of all eight Fellowship figures. Together, those eight model files take **4.7 MiB in Lite mode** and **42.8 MiB at full detail**. That saves about **89%** of the model data for those figures. [How I counted the files](../../PROVENANCE.md#mahasamadhi)

Choose the recorded soundtrack, live synth or silence before you enter.

## Choose a view

| View | What opens |
| --- | --- |
| [Stills](https://yandleyick.com/mahasamadhi/#stills) | Pick a scene and inspect a single frame before loading any 3D graphics. |
| [Interactive artwork](https://yandleyick.com/mahasamadhi/) | Explore the scenes in the browser or follow the automatic camera moves. |
| [Watch the tour](https://yandleyick.com/mahasamadhi/watch/) | Play the full 13-minute, 54-second film in HD at 30 fps or 4K at 120 fps without running WebGL. |

The film features all six tracks from *HATE* by Bruxely! It contains explicit lyrics. The artwork and film both have flashing lights and rapid camera movement. The 3D version still needs WebGL 2 and can use a lot of GPU memory. The first scene may take a minute to open. Choose the stills to skip the motion and 3D rendering.

## After the film

At the end, choose **Continue in 3D** for the [Chicago Midway reader](../midway/README.md) or **Read without 3D** for the text version of *The last flight home*.

[About the site](../site/README.md) · [Website / App Design](../website-app-design/README.md)

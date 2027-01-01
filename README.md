# ^jUjU software

I’m [Julian McLendon](https://yandleyick.com/portfolio/#about), known as candlestick in Overwatch and yandleyick on GitHub. I founded ^jUjU software on November 16, 2026. I build games, cut montages and write the tools I use to find a few seconds of footage in hundreds of hours of recordings.

**[All 49 project guides](projects/README.md)** · [Portfolio](https://yandleyick.com/portfolio/) · [Guide to yandleyick.com](projects/site/README.md) · [Editing and review](#editing-and-review) · [Archive history](#archive-provenance-and-ownership) · [Counts and sources](PROVENANCE.md)

## [FPSSynthNetv5](https://yandleyick.com/FPSSynthNetv5) · 2× gameplay restoration

[Compare 1080p60 and 4K60 in Valorant, Overwatch and Team Fortress 2](https://yandleyick.com/FPSSynthNetv5#three-games). Each pair shows the same minute of gameplay before and after restoration. For a closer look, [inspect Tracer’s hit marker at 00:42.500](https://yandleyick.com/FPSSynthNetv5#compare) in my montage *Would You Still Love Me?*

FPSSynthNetv5 uses five consecutive frames to restore the middle one at twice the width and height. It keeps the original frame rate. I released the 240,000-step checkpoint with [MIT-licensed code and weights](projects/fpssynthnet/LICENSE).

V5 scored higher than [OW-Synth V4](projects/ow-v4/README.md) on **961 of 1,024** validation samples across five games. Mean RGB PSNR rose from 35.62 to 36.98 dB. In a separate test of nine visible reticles, V4 matched the reference more closely on average at all four crop sizes. [Read the results and limitations](projects/fpssynthnet/REPORT.md).

[Source and setup](projects/fpssynthnet/README.md) · [Run in Colab](https://colab.research.google.com/github/yandleyick/jUjU-software/blob/main/projects/fpssynthnet/Restore.ipynb) · [Download ONNX or PyTorch weights](https://huggingface.co/yandleyick/FPSSynthNet/tree/main)

<p align="center">
  <a href="https://yandleyick.com/FPSSynthNetv5#compare"><img src="https://yandleyick.com/fps-v5/v5-share.jpg" alt="FPSSynthNetv5 · Inspect the same Tracer pulse bomb in 1080p and 4K" width="24%"></a>
  <a href="https://yandleyick.com/mahasamadhi/"><img src="projects/site/images/mahasamadhi.webp" alt="Mahasamadhi · The Balrog at the bridge of Khazad-dûm" width="26%"></a>
  <a href="https://yandleyick.com/aimgod/"><img src="projects/site/images/aim-god.webp" alt="AIM GOD · A duel with twin pistols" width="22%"></a>
  <a href="https://yandleyick.com/movie-night/"><img src="projects/site/images/movie-night.webp" alt="FRAME &amp; movie night · A lighthouse at dusk" width="22%"></a>
</p>

## Released on Windows

| Download | What you can do | On GitHub |
| --- | --- | --- |
| **[AIM GOD](https://yandleyick.com/aimgod/)** · Free alpha | Pick from 43 fighters and 26 arenas. Practice against a bot or duel online. First to 20 eliminations wins. | [First duel](projects/aimgod/README.md) |
| **[Harmony](https://yandleyick.com/harmony/)** · 0.4 Beta | Join a voice room, share just the audio from an app or share your screen at 1080p. [Host a server](https://yandleyick.com/harmony/#server-downloads). | [Setup](projects/harmony/README.md) · [Source](https://github.com/yandleyick/harmony) |
| **[FRAME](https://yandleyick.com/movie-night/)** · 0.5.1 | An all-in-one torrent player with RuTracker integration. Search the catalog, download with qBittorrent and play finished videos in FRAME. | [Guide](projects/frame/README.md) · [Source](projects/movie-night/source/) |

FRAME’s catalog uses your RuTracker sign-in. Local files play without an account. You can also [watch in sync](https://yandleyick.com/movie-night/#demo) with friends using FRAME or [movie night for Mac](https://yandleyick.com/movie-night/#mac). [Mac preview notes](projects/movie-night/README.md)

## Interactive projects

### [Mahasamadhi](https://yandleyick.com/mahasamadhi/)

Mahasamadhi is an interactive 3D film about Gandalf’s death and return. It follows him from the fire beneath the bridge of Khazad-dûm to the snow on Zirakzigil, over Mordor and back to the Fellowship in a forest clearing. You can let the camera carry you through all four scenes like a film, or take control and explore them from your own angle.

*When Gandalf the Grey returns as Gandalf the White, how much of him is still the same?*

Mahasamadhi stands out as a WebGL 2 engine for real-time cinematography. In two of its strongest shots, the camera pulls far enough back to show what surrounds Gandalf. On Zirakzigil it’s a set of gold rings. In the clearing it’s his friends.

Open [Shader Lab](projects/mahasamadhi/README.md#shader-lab) with **F** on desktop. Try drawing ink across the summit, then switch to refraction to see the rings bend through the ink. You can layer glitch effects and holographic foil over the same shot.

The renderer builds on Three.js. The film picks a graphics preset at startup. Lite mode draws fewer particles, simplifies shadows and cuts the combined size of the eight Fellowship models by **about 89%**, from **42.8 MiB to 4.7 MiB**.

[Enter 3D](https://yandleyick.com/mahasamadhi/) · [Watch the film](https://yandleyick.com/mahasamadhi/watch/) · [View stills](https://yandleyick.com/mahasamadhi/#stills) · [Inside the graphics engine](projects/mahasamadhi/README.md#real-time-cinematography)

### [Freestyle Vault](https://yandleyick.com/freestyle-vault/)

I turned the Vault into a five-round minigame. Each round pairs a candlestick freestyle with a Juice WRLD performance. Listen to both, pick a winner or call a draw, then compare your vote with the panel and other listeners. **Score all five rounds to unlock the collection.**

The Vault has **293 entries**, including 49 full takes. I can trace 251 of its selections to timed words in the original recordings. A single session can supply several cuts. [How I counted them](PROVENANCE.md#freestyle-transcripts)

[Play Five on Five](https://yandleyick.com/freestyle-vault/) · [How voting works](projects/vault/README.md)

## More on [yandleyick.com](https://yandleyick.com/portfolio/)

| Project | What to try |
| --- | --- |
| **[Creator Toolkit](https://yandleyick.com/creator-toolkit/)** | Browse 120 tools and resources or [build an FFmpeg command](https://yandleyick.com/creator-toolkit/#trim). [Toolkit guide](projects/toolkit/README.md) · [Source](https://github.com/yandleyick/candlestick-creator-toolkit) |
| **[MERCY MAIN DOXBIN](https://yandleyick.com/og-mercy-meta-analysis/)** | Sort 1,081 distinct Overwatch BattleTags by post date. [Project history](projects/og-mercy/README.md) |
| **[DIDsluts · 18+](https://yandleyick.com/DIDsluts)** | Read four fictional stories or choose replies in a simulated date. [Story gallery](projects/didsluts/README.md) |
| **[Yandleyick Wiki](https://yandleyick.com/wiki/Main_Page)** | Open the [Overwatch iceberg](https://yandleyick.com/wiki/Overwatch_iceberg) and follow a reference to its sources. [Archive guide](projects/wiki/README.md) |

I use [ILYFFMPEG](https://ilyffmpeg.yandleyick.com/) for YouTube links and [ILYMFFMPEG](https://ilymffmpeg.yandleyick.com/) for video embedded in a page. The [site guide](projects/site/README.md) covers both tools and the [Chicago Midway reader](projects/midway/README.md) at the end of Mahasamadhi.

## Editing and review

To make a montage, I start with [clipping agents](projects/automatic-clipping-agents/README.md) that flag fights in hours of recordings. My [grading agents](projects/automatic-grading-agents/README.md) give each pick a timestamp and a reason. I use [editing agents](projects/automatic-editing-agents/README.md) to line the best moments up with the music.

You can run [FPSSynthNetv5](projects/fpssynthnet/README.md) on your own footage. I also write about [building plugins](projects/plugin-creation/README.md) and [designing websites and apps](projects/website-app-design/README.md).

## candlestick Creator Toolkit

I’ve built many tools and workflows. Seven of them are published in the [candlestick Creator Toolkit](https://yandleyick.com/creator-toolkit/). I also curated a list of 120 third-party tools and resources. The Windows installer sets up 40 portable packages and checks each download. [Toolkit on GitHub](https://github.com/yandleyick/candlestick-creator-toolkit) · [Windows setup](https://github.com/yandleyick/candlestick-creator-toolkit/blob/main/docs/SETUP.md)

| What I made | How I use it |
| --- | --- |
| [Konr Wings](https://github.com/yandleyick/candlestick-creator-toolkit/tree/main/tools/konr-wings) | I built a wing-shaped Windows crosshair for Overwatch. It stays centered when I move the game between monitors, and I can switch between Rainbow and Deep Black with a hotkey. |
| [ILYFFMPEG](https://ilyffmpeg.yandleyick.com/) | I turn a YouTube link into a video file for my timeline, or save just the audio when a song was uploaded with a still image. |
| [ILYMFFMPEG](https://ilymffmpeg.yandleyick.com/) | When a clip is embedded in a webpage, I paste the page link into this tool. It finds the main video player and saves the source video for editing. |
| [Freestyle editor](https://github.com/yandleyick/candlestick-creator-toolkit/blob/main/docs/FREESTYLE.md) | I use a timestamped transcript to find a passage, watch it back, and set the cut from the setup through the payoff. I can then export the clip with editable captions. |
| [Rate Freestyle](https://github.com/yandleyick/candlestick-creator-toolkit/blob/main/docs/RATE-FREESTYLE.md) | I built a Codex plugin to find standout writing in long practice transcripts and compare verses head to head. It gives me timestamps and explains where a rhyme, callback, or later bar develops an earlier idea. |
| [Overwatch scanner](https://github.com/yandleyick/candlestick-creator-toolkit/blob/main/docs/OVERWATCH.md) | I built a kill-feed scanner to flag stretches where Tracer may have landed several final blows in one life. I jump to those timestamps, watch the whole fight, and pick the montage clips. |
| [Restoration workflow](https://github.com/yandleyick/candlestick-creator-toolkit/blob/main/docs/RESTORATION.md) | I wrote the frame-recovery step for my Natural v3 workflow. I use it to bring back fine brightness detail, compare the result with the original footage, and decide which older Overwatch clips to denoise or upscale for a montage. |

## Single-player game in development

I’m developing a [story-driven, single-player first-person shooter](projects/story-fps/README.md) that doubles as an aim trainer. Aim practice is part of playing through the story.

## Archive provenance and ownership

My digital archive goes back to my first PC, which I got at age 10, and to the creation of my Google account. I consider that history part of ^jUjU software. The company treats the archive, its indexes, the intellectual property I own or create going forward, and all data I collect going forward as proprietary company assets. That includes the records I keep of where files came from and how I used them. When I save someone else’s video or screenshot, the original creator’s rights and any license terms still apply.

### Archive size

On December 31, 2026, I counted **10,676 distinct video files** in the local folders I checked. My main Google Drive held **4,664 image files**, including computer backups. Some of those files also live on my SSDs. [What I counted and where the collections overlap](PROVENANCE.md#personal-media)

My [Twitch history](https://twitchtracker.com/candlestick/statistics) spans **5,728 hours streamed** on **934 active days**. I found **1,520 public clips** and **2,692 distinct post IDs** in the [Wayback index for my Twitter account](https://web.archive.org/web/*/https://twitter.com/yandleyick/status/*). [Broadcasts, clips and archived posts](PROVENANCE.md#broadcasts-and-posts)

## Musical & Prose Provenance

I have transcripts for **at least 201 distinct source recordings** covering **21 hours, 36 minutes and 47 seconds** of recorded sessions. You can hear several cuts from a single session in the [Freestyle Vault](https://yandleyick.com/freestyle-vault/). I matched **251 of its 293 entries** to timed transcripts, including **all 49 full takes**. [How I counted the recordings](PROVENANCE.md#freestyle-transcripts)

I estimate I’ve spent about **12,000 hours** freestyling over my lifetime. That’s a personal estimate. The recordings also contain conversation, music and breaks.

The [Julian + Tale](https://antiantipsychotics.com/) collection has **161 entries**, including **81 freestyles**. My 2022–2026 songwriting document contains **4,483 words across 444 nonempty lines**, including notes and links. For an example of my prose, see [my October 10, 2026 best man speech](https://docs.google.com/document/d/19AIkVD9Wr8d7Fxna0IIFksfW2MOna-AEpvcD3OpQ9MU/edit?usp=drivesdk&ouid=114981278100370352414).

## Project notes

Keep each project in its own folder under `projects/`. In its README, record what’s being built, where the source files live, and the next step. Link to the shared original for large recordings, videos, and design files.

Use a separate ChatGPT Project chat for each topic and copy decisions that affect the work into the project README. For code changes, open a pull request with a summary and how the change was checked.


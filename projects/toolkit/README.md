# candlestick Creator Toolkit

[^jUjU software](../../README.md) · [Project directory](../README.md) · **Tool list · public source**

I keep a [searchable list of 120 third-party tools and resources](https://yandleyick.com/creator-toolkit/) for editing, restoring and reviewing footage. The list also includes seven workflows I made and four related projects.

## Try a short clip

The site has seven task guides. Set the input filename and options, then copy the generated command to run on your PC. Make a [contact sheet](https://yandleyick.com/creator-toolkit/#sheet) to find a shot, [trim the clip](https://yandleyick.com/creator-toolkit/#trim) and [save a frame](https://yandleyick.com/creator-toolkit/#frame) to check detail.

For compressed gameplay, [FPSSynthNetv5](../fpssynthnet/README.md) is a separate release. It restores 1080p60 footage at 4K60. [Compare three games](https://yandleyick.com/FPSSynthNetv5#three-games) before choosing a workflow.

## Install on Windows

Extract the [installer ZIP](https://github.com/yandleyick/candlestick-creator-toolkit/archive/refs/heads/main.zip) to a short path on Windows x64. Follow the [setup guide](https://github.com/yandleyick/candlestick-creator-toolkit/blob/main/docs/SETUP.md) to download **40 portable packages** totaling **2.13 GB** before extraction. The installer checks the size and SHA-256 of each file. Open `apps\Start Here.html` to find the installed commands.

[Toolkit source](https://github.com/yandleyick/candlestick-creator-toolkit) · [Versions and checksums](https://github.com/yandleyick/candlestick-creator-toolkit/blob/main/catalog/fmhy-package-lock.json) · [Tool catalog](https://github.com/yandleyick/candlestick-creator-toolkit/blob/main/catalog/tools.json)

## My seven workflows

- [Konr Wings](../overlay/README.md) and the [Overwatch scanner](../overwatch-scanner/README.md) cover aiming and gameplay review.
- [ILYFFMPEG](../ily/README.md) and [ILYMFFMPEG](../ilym/README.md) bring source clips into the edit.
- The [Freestyle editor](../freestyle-editor/README.md) and [Rate Freestyle](../rate-freestyle/README.md) help me find a passage and decide where to cut it.
- [Natural v3](../natural/README.md) recovers detail in older recordings.

## Check the installation

In PowerShell, run `python scripts/toolkit_runtime.py ffmpeg -version` from the extracted toolkit folder. The December 27, 2026 release includes FFmpeg 9.1. [See what the installer tests](https://github.com/yandleyick/candlestick-creator-toolkit/blob/main/docs/RELEASE.md#verification).

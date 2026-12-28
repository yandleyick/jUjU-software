# [FRAME 0.5.1 for Windows](https://yandleyick.com/movie-night/?via=github-software)

[^jUjU software](../../README.md) · [Project directory](../README.md) · [Open source under GPL-3.0-or-later](../movie-night/source/Frame/LICENSE)

**FRAME combines a torrent client and video player in one Windows app.** I built it so I could invite a friend on a Mac and pause for both of us without counting down over a call. Each person opens a matching copy. The host controls the timeline and each viewer controls their own audio and subtitles.

**[Download the Windows release](https://yandleyick.com/movie-night/?via=github-software#windows)** · [Try the sync demo](https://yandleyick.com/movie-night/?via=github-software#demo) · [Windows source](../movie-night/source/Frame/) · [Shared room code](../movie-night/source/Shared/) · [Mac companion](../movie-night/README.md)

## Windows 11 x64

**Windows publisher · Julian McLendon**

I signed FRAME 0.5.1 using Microsoft Artifact Signing. Before you run the installer or the extracted `Frame.exe`, right-click it, choose **Properties → Digital Signatures**, select **Julian McLendon** and open **Details**. Windows should report that the signature is OK. Keep SmartScreen and antivirus protection on. A new download may still trigger a warning.

| File | What it contains |
| --- | --- |
| [Installer](https://yandleyick.com/movie-night/downloads/2026-12-26/Frame-Setup-0.5.1.exe) | Per-user setup. It needs internet access for verified native component downloads. |
| [Portable ZIP](https://yandleyick.com/movie-night/downloads/2026-12-26/Frame-win-x64-0.5.1.zip) | Extract the entire folder and open `Frame-win-x64\Frame.exe`. WebView2 is needed for the shared panel. |
| [Source ZIP](https://yandleyick.com/movie-night/downloads/2026-12-26/Frame-source-0.5.1.zip) | The matching source, tests, installer instructions and dependency manifest. |

[Check a file in your browser](https://frame-movie-night.jpodjuju.chatgpt.site/) · [Signed checksums and reports](../movie-night/release/) · [Native dependencies and source links](../movie-night/source/Frame/docs/DEPENDENCIES.md)

[![FRAME for Windows playing the official Midsommar trailer, with Watch together and subtitle controls](https://yandleyick.com/movie-night/frame-player.jpg)](https://yandleyick.com/movie-night/?via=github-software)

*FRAME playing the official [Midsommar trailer from A24](https://a24films.com/films/midsommar). The film isn’t included.*

## Download or open a video

Sign in to RuTracker to download a title from the catalog. Follow the transfer under **Downloads**. FRAME uses qBittorrent and adds completed videos to **My library**. BitTorrent can upload pieces to other peers and expose your IP address to them. Only download and share material you have permission to use. Local playback works without a catalog account.

## Start a room

Open a movie with Ctrl+O or import a video you have permission to save with Ctrl+Y. Use Ctrl+I to add a friend. Start a room with Ctrl+T and invite that friend. Once everyone opens the same cut, play, pause and seek from the host player.

## Build and test

Start with [the source guide](../movie-night/source/README.md). The Windows project and its [build instructions](../movie-night/source/Frame/README.md) live beside the shared code and local relay tests so both players can be built from one checkout.

The [verification record](../movie-night/release/verification-record.txt) identifies the signing certificate for each Windows file. You can build FRAME locally without signing credentials.

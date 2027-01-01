# [FRAME 0.5.1 for Windows](https://yandleyick.com/movie-night/)

[^jUjU software](../../README.md) · [Project directory](../README.md) · [Open source under GPL-3.0-or-later](../movie-night/source/Frame/LICENSE)

**FRAME is an all-in-one torrent player with RuTracker integration.** Find a movie in **Discover**, follow its download and play it from **My library** without switching apps. FRAME uses qBittorrent for downloads and plays videos in its built-in player.

**[Download FRAME for Windows](https://yandleyick.com/movie-night/#windows)** · [Windows source](../movie-night/source/Frame/) · [Apple silicon preview](../movie-night/source/MovieNight/README.md)

Already have a movie? Press **Ctrl+O** to open the file. Local playback works offline without a RuTracker account. For a shared screening, [start a watch room](#optional-watch-rooms).

## From RuTracker to playback

1. **Find a movie.** Sign in to RuTracker inside FRAME. Browse or search in **Discover** and select a poster to see the details.
2. **Download.** Choose **Download** and track progress in **Downloads**. FRAME can download two movies at once and keeps running in the system tray when you close the window.
3. **Play.** When the transfer finishes, press **Play** in **Downloads** or open the video from **My library**. Choose your audio track and subtitles in the player.

FRAME looks for one main movie and its subtitles. If it reports **This version has no single movie file**, try a single-film release. The [file selector](../movie-night/source/Frame/src/Frame.Core/DownloadCoordinator.cs) skips samples and rejects collections with two similarly sized main videos.

Only download and share material you have permission to use. BitTorrent can upload pieces to peers and expose your IP address to them.

## Windows 11 x64

**Windows publisher · Julian McLendon**

I signed FRAME 0.5.1 using Microsoft Artifact Signing. Before you run the installer or the extracted `Frame.exe`, right-click it, choose **Properties → Digital Signatures**, select **Julian McLendon** and open **Details**. Windows should report that the signature is OK. Keep SmartScreen and antivirus protection on. A new download may still trigger a warning.

| File | What it contains |
| --- | --- |
| [Installer · 69.5 MB](https://yandleyick.com/movie-night/downloads/2026-12-26/Frame-Setup-0.5.1.exe) | Per-user setup. It needs internet access to fetch and verify native components. |
| [Portable ZIP · 151.9 MB](https://yandleyick.com/movie-night/downloads/2026-12-26/Frame-win-x64-0.5.1.zip) | Extract the entire folder and open `Frame-win-x64\Frame.exe`. The player and download engine are included. WebView2 is needed for the shared panel, catalog and YouTube. |
| [Source ZIP](https://yandleyick.com/movie-night/downloads/2026-12-26/Frame-source-0.5.1.zip) | The matching source, tests, installer instructions and dependency manifest. |

[Check a file in your browser](https://frame-movie-night.jpodjuju.chatgpt.site/) · [Signed checksums and reports](../movie-night/release/) · [Native dependencies and source links](../movie-night/source/Frame/docs/DEPENDENCIES.md)

[![FRAME for Windows playing the official Midsommar trailer, with Watch together and subtitle controls](https://yandleyick.com/movie-night/frame-player.jpg)](https://yandleyick.com/movie-night/)

*FRAME playing the official [Midsommar trailer from A24](https://a24films.com/films/midsommar). The film isn’t included.*

## Optional watch rooms

Invite a friend on Windows or Mac to watch the same cut. Each person plays their own copy. The host controls play, pause and seeking, and everyone chooses their own audio and subtitles.

Open a movie, or press **Ctrl+Y** to import a YouTube video you have permission to save. Use **Ctrl+I** to add a friend, then **Ctrl+T** to start a room. Send a room invitation once your friend accepts the friend request.

If a guest sees **Choose video**, check that you both opened the same cut. Use **Resync** for a timing problem after the copies match. Closing the player leaves the room. To keep watching while you hide the controls, close just the **Watch together** panel.

[Try the sync demo](https://yandleyick.com/movie-night/#demo) · [Shared room code](../movie-night/source/Shared/Watch/WatchHub.cs) · [Mac guide](../movie-night/source/MovieNight/README.md)

## Build and test

Start with [the source guide](../movie-night/source/README.md). The Windows project and its [build instructions](../movie-night/source/Frame/README.md) live beside the shared code and local relay tests so both players can be built from one checkout.

The [verification record](../movie-night/release/verification-record.txt) identifies the signing certificate for each Windows file. You can build FRAME locally without signing credentials.

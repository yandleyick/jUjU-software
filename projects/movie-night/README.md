# [FRAME & movie night](https://yandleyick.com/movie-night/?via=github-software)

[^jUjU software](../../README.md) · [Project directory](../README.md) · [Source code](source/) · [GPL-3.0-or-later](source/LICENSE)

**[FRAME](https://yandleyick.com/movie-night/?via=github-software) is an all-in-one torrent player with RuTracker integration.** Search the catalog, manage qBittorrent downloads and play completed videos from your library in one Windows app. [movie night](https://yandleyick.com/movie-night/?via=github-software#mac) brings the same workflow to Mac.

**[Download for Windows and Mac](https://yandleyick.com/movie-night/?via=github-software#downloads)** · [From torrent to playback](#from-torrent-to-playback) · [Check a downloaded file](https://frame-movie-night.jpodjuju.chatgpt.site/)

[![FRAME for Windows playing the official Midsommar trailer, with Watch together and subtitle controls](https://yandleyick.com/movie-night/frame-player.jpg)](https://yandleyick.com/movie-night/?via=github-software)

*FRAME playing the official [Midsommar trailer from A24](https://a24films.com/films/midsommar). The film isn’t included.*

## Windows release and Mac preview · December 26, 2026

Both players are open source. The catalog requires a RuTracker account. Local playback works without one.

| Player | Platform | Download | Matching source |
| --- | --- | --- | --- |
| [FRAME 0.5.1](../frame/README.md) | Windows 11 x64 | [Installer](https://yandleyick.com/movie-night/downloads/2026-12-26/Frame-Setup-0.5.1.exe) or [portable ZIP](https://yandleyick.com/movie-night/downloads/2026-12-26/Frame-win-x64-0.5.1.zip) | [Browse](source/Frame/) · [ZIP](https://yandleyick.com/movie-night/downloads/2026-12-26/Frame-source-0.5.1.zip) |
| [movie night 1.1.0](source/MovieNight/README.md) | Apple silicon, macOS 14 or later | [App ZIP](https://yandleyick.com/movie-night/downloads/2026-12-26/movie-night-1.1.0-apple-silicon.zip) | [Browse](source/MovieNight/) · [ZIP with upstream sources](https://yandleyick.com/movie-night/downloads/2026-12-26/movie-night-1.1.0-source.zip) |

**Before installing** read the [release notes and checksums](release/README.md). The FRAME 0.5.1 installer and the app inside the portable ZIP are signed by **Julian McLendon** using Microsoft Artifact Signing. Check the Windows publisher under **Properties → Digital Signatures**. The Mac app has an ad hoc signature, lacks Apple notarization and has yet to be tested on macOS. Gatekeeper may block it. Leave system protections enabled.

## From torrent to playback

Sign in to RuTracker inside the app and choose a title. Track progress while qBittorrent downloads the video. When it finishes, play it from the transfer list or find it later in your library.

BitTorrent can share pieces of your download and expose your IP address to peers independently of the private watch room. Only download and share material you have permission to use.

| movie night · Transfers | movie night · Library |
| --- | --- |
| [![Transfer speeds, progress bars and Play buttons](https://yandleyick.com/movie-night/movie-night-transfers.jpg)](https://yandleyick.com/movie-night/movie-night-transfers.jpg) | [![Midsommar selected in the movie night library](https://yandleyick.com/movie-night/movie-night-library.jpg)](https://yandleyick.com/movie-night/movie-night-library.jpg) |
| Follow each download and play a finished transfer. | Select a poster to see the details and play the movie. |

The Mac screenshots show the bundled interface in a browser preview with sample data. [Screenshots and film credits](https://yandleyick.com/movie-night/?via=github-software#screens) include A24’s *Midsommar* poster and the Blender open movie artwork.

## Watch together

FRAME and movie night also offer invite-only watch rooms. [Try the sync demo](https://yandleyick.com/movie-night/?via=github-software#demo) to see how the host controls playback on both screens.

1. Add a friend by sharing a link directly or through Discord. Link your own devices to use one friends list in both apps.
2. Open a movie, start a room and invite the friends you want to join. A friend link alone never grants room access.
3. Each person opens a matching local file or imports the same public YouTube video with permission to save it.
4. The host plays, pauses and seeks. Each viewer chooses their own volume, audio track and subtitles. A guest can resync if playback drifts.

The room service coordinates invitations and playback. It receives display names, the media title, an identifier, duration, timing and player state. The title can come from the filename. The video plays locally and the room never carries the movie file.

## On a Mac

Extract the app ZIP in Finder and move **movie night** to Applications. Use ⌘O to open a file, ⌘K for Friends, ⌘R to start a room and ⌘U for YouTube. See the [Mac guide](source/MovieNight/README.md) for storage, optional components and build instructions.

## Build and contribute

The [combined source tree](source/README.md) contains both players, shared watch code, the relay with local test settings and release verification tools. See the [Windows notices](source/Frame/THIRD-PARTY-NOTICES.txt) and [Mac notices](source/MovieNight/Packaging/THIRD-PARTY-NOTICES.txt) for third-party terms.

The next step for the Mac build is to test native playback on Apple silicon, then complete Developer ID signing and notarization.

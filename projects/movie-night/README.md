# FRAME & movie night

[^jUjU software](../../README.md) · [Project directory](../README.md) · [Source code](source/) · [GPL-3.0-or-later](source/LICENSE)

**[Download for Windows and Mac](https://yandleyick.com/movie-night/?via=github-software#downloads)** · [Try the sync demo](https://yandleyick.com/movie-night/?via=github-software#demo) · [Check a downloaded file](https://frame-movie-night.jpodjuju.chatgpt.site/)

I made two desktop players so friends on Windows and Mac can watch together. When one of us needs a break, the host pauses the room. When we come back, everyone picks up at the same moment.

![The lighthouse at sunset from the playback demo](https://yandleyick.com/movie-night/lighthouse.jpg)

## December 20, 2026 preview

Both players are open source. Rooms stay invite-only.

| Player | Platform | Download | Matching source |
| --- | --- | --- | --- |
| [FRAME 0.5.0](../frame/README.md) | Windows 11 x64 | [Installer](https://yandleyick.com/movie-night/downloads/2026-12-20/Frame-Setup-0.5.0.exe) or [portable ZIP](https://yandleyick.com/movie-night/downloads/2026-12-20/Frame-win-x64-0.5.0.zip) | [Browse](source/Frame/) · [ZIP](https://yandleyick.com/movie-night/downloads/2026-12-20/Frame-source-0.5.0.zip) |
| [movie night 1.1.0](source/MovieNight/README.md) | Apple silicon, macOS 14 or later | [App ZIP](https://yandleyick.com/movie-night/downloads/2026-12-20/movie-night-1.1.0-apple-silicon.zip) | [Browse](source/MovieNight/) · [ZIP with upstream sources](https://yandleyick.com/movie-night/downloads/2026-12-20/movie-night-1.1.0-source.zip) |

**Before installing** read the [release notes and checksums](release/README.md). Windows builds use a self-signed certificate and may show an unknown publisher. The Mac app has an ad hoc signature, lacks Apple notarization and has yet to be tested on macOS. Gatekeeper may block it. Leave system protections enabled.

## Watch together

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

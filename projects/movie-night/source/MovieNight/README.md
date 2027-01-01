# movie night 1.1.0 · Apple silicon preview

movie night targets Apple silicon Macs with macOS 14 or later. It brings local playback, RuTracker browsing, qBittorrent transfers and YouTube imports into one app. It shares the [friends list and room controls](../Shared/Web/together.js) with [FRAME for Windows](../Frame/README.md).

**This preview was built on Windows and still needs native testing on a Mac.** The [December release checks](../../release/verification-record.txt) covered 296 app entries and six symbolic links. The app has an ad hoc signature. It lacks Apple Developer ID signing and notarization, so Gatekeeper may block it.

[Mac download](https://yandleyick.com/movie-night/#mac) · [Release checks](../../release/README.md) · [Build on a Mac](#build-on-an-apple-silicon-mac)

## Install and check the app

Compare the app ZIP’s SHA-256 digest with the `movie night - Apple silicon.zip` entry in [SHA256SUMS.txt](../../release/SHA256SUMS.txt). Run this in Terminal from the folder containing the ZIP, using the filename your browser saved.

```sh
shasum -a 256 "movie night - Apple silicon.zip"
```

Double-click the ZIP in Finder and move **movie night.app** to Applications. A matching checksum confirms that you have the same bytes as the sender. It cannot verify the sender’s identity. Leave Gatekeeper enabled. See [Apple’s guidance for an unidentified developer](https://support.apple.com/guide/mac-help/mh40616/mac).

## Start a watch party

1. Open **Friends** with ⌘K and choose a display name. To use your FRAME friends, choose **Link an existing device** and enter the private device code from your profile on the other computer. Keep device codes private.
2. Share a **friend link** by copying it, saving a plain-text invitation or opening Discord. You choose the recipient and send it yourself. Your friend uses **Add friend** and you accept their request.
3. Open a movie with ⌘O or choose a title in **Library**. Press ⌘R and start a room, then invite the friends you want to watch with. They must accept the room invitation.
4. Each guest opens a matching copy on their own computer. If the filenames differ, the app can still recognize identical content. Confirm an alternate copy only when you know the timing and cut match.

The host controls play, pause and seeking. Space toggles playback, the left and right arrows skip five seconds and F toggles full screen. Audio tracks, subtitles and volume stay local. The player keeps the room connected when you close the Friends panel. **Sync now** requests a fresh correction. Closing the player, hiding the app or minimizing its main window leaves the room.

The room service receives the display name, selected title, a media identifier, timing and playback status. Each viewer supplies their own video. A local file's title defaults to its filename without the extension, so choose a title you are comfortable sharing.

## Video sources and storage

**YouTube** opens with ⌘U. Paste a single public video link that you have permission to save. The optional tools are installed separately after confirmation. Setup checks downloaded files against pinned hashes. A saved video opens in the native player and stays in **Library**. Reopening a complete saved copy works offline. See the [import guide](../Shared/YouTubeTools/README.md), also included at `Shared/YouTubeTools/README.md` in the source ZIP.

**Browse** uses a separate RuTracker sign-in for catalog listings and transfers. Track the download in **Transfers**, then choose the finished movie in **Library**. Only download and share material you have permission to use. You can use local playback, Friends and YouTube without signing into RuTracker.

Movies go under `~/Movies/movie night/`. The local library, transfer records, qBittorrent profile, private device key and optional video tools live under `~/Library/Application Support/movie night/`. WebKit keeps the catalog sign-in separate from the Friends panel.

## Build on an Apple silicon Mac

Install Xcode Command Line Tools, .NET SDK 10.0.404, Python 3.11 or newer and the `rcodesign` executable from [apple-codesign 0.29.0](https://github.com/indygreg/apple-platform-rs/releases/tag/apple-codesign%2F0.29.0). Run the [build script](Packaging/build-on-mac.sh) from `MovieNight` in the combined checkout or `movie night source` in the extracted source ZIP.

```sh
sh Packaging/build-on-mac.sh
```

The build downloads two version-pinned upstream binary archives, checks their SHA-256 digests, compiles the Objective-C host and publishes a self-contained `osx-arm64` .NET service. NuGet restores in locked mode. The two ZIPs are written under `dist/`. The build checks both archives against the source and prints their SHA-256 digests. Installations include qBittorrent-nox and VLCKit inside the app. Both helpers and the playback framework load from relative bundle paths.

To inspect a build with Apple's own tools on macOS, unpack it with Archive Utility or `ditto`, which preserves the framework links.

```sh
mkdir -p build/inspection
ditto -x -k "dist/movie night - Apple silicon.zip" build/inspection
codesign --verify --deep --strict --verbose=4 "build/inspection/movie night.app"
file "build/inspection/movie night.app/Contents/MacOS/movie-night"
python3 Packaging/verify_release.py dist
cc -std=c11 -Wall -Wextra Tests/transport.c -lm -o build/transport
build/transport
```

The [archive verifier](Packaging/verify_release.py) checks the arm64 slices, deployment targets, dynamic library load commands, executable permissions, framework links, code-page hashes and the signed resource manifest. The [transport test](Tests/transport.c) checks how [playback controls](Native/Transport.h) handle a seek while the player is opening or buffering.

Native testing still needs to cover launch, Gatekeeper, sign-in, transfers, audio and video output, and hardware decoding. A useful first playback check is to open a local file, pause it, seek and resume. Then join a Windows host with a matching copy and try **Sync now**.

## Sources and licenses

The original application source is GPL-3.0-or-later. See [LICENSE](LICENSE) and [third-party notices](Packaging/THIRD-PARTY-NOTICES.txt). Native dependency URLs and digests are in [dependencies.py](Packaging/dependencies.py). The `upstream-sources/` directory in the source ZIP contains the qBittorrent packager's corresponding-source bundle and the VLC and VLCKit source snapshots. The VLC tree includes its contributed-library recipes and patches. The managed service's project specifies its NuGet dependencies.

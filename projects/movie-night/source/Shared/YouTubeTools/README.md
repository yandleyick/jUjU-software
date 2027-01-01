# YouTube imports

Use **Ctrl+Y** in [FRAME for Windows](../../Frame/README.md) or **⌘U** in the [movie night Mac preview](../../MovieNight/README.md). When you join a room showing a YouTube video, choose **Open YouTube import** in the room panel to use the host’s video ID.

Open **YouTube** and paste a link to one video you have permission to save. A watch link with a playlist or a timestamp imports the full selected video only. Short links, Shorts, embedded videos, archived streams and 11-character video IDs also work. YouTube must make the video and audio available without signing in. Live events, scheduled premieres, playlists and protected content are unsupported.

Each viewer imports their own copy. The importer turns a link into a video ID, discards tracking parameters and sends a clean watch URL to yt-dlp. It ignores local yt-dlp configuration and plugins, leaves browser data alone and uses no account or cookies from the user. Tool installation and a new video import each require an explicit action.

## Set up a new computer

The app looks for yt-dlp, Deno, and FFmpeg with ffprobe beside it. Approve setup to download the missing tools for this user. Repair installs verified private copies if existing tools have become incompatible. Neither action changes PATH or replaces an unrelated installation.

| Computer | Full download, approximately | Private tool directory |
| --- | ---: | --- |
| Windows x64 | 175 MB | `%LOCALAPPDATA%\Frame\YouTubeTools` |
| Apple silicon Mac | 152 MB | `~/Library/Application Support/movie night/YouTubeTools` |
| Intel Mac toolchain | 162 MB | `~/Library/Application Support/movie night/YouTubeTools` |

The distributed movie night app targets Apple silicon on macOS 14 or later. The shared importer also has tool definitions for an Intel build.

If GitHub downloads are unavailable, use a trusted installation on PATH or place the four programs directly in the private tool directory. Keep ffmpeg and ffprobe in the same folder. The Mac app also checks Homebrew's standard `/opt/homebrew/bin` and `/usr/local/bin` directories. Restart the app after changing PATH.

On macOS with Homebrew, use `brew install yt-dlp ffmpeg deno`. On Windows, the following WinGet packages provide the tools.

```powershell
winget install --exact --id yt-dlp.yt-dlp
winget install --exact --id yt-dlp.FFmpeg
winget install --exact --id DenoLand.Deno
```

If a new YouTube change requires newer tools than the app's pinned versions, close the app, move its versioned private tool folder aside, then install updated upstream tools. Keep the [yt-dlp JavaScript support requirements](https://github.com/yt-dlp/yt-dlp/wiki/EJS) in mind when using third-party packages. The official standalone yt-dlp builds include the companion scripts. A sign-in or access prompt from YouTube requires a different available video.

## Saved media

The importer selects the highest-ranked available video and audio streams. It uses a combined version if separate streams are unavailable. FFmpeg puts the encoded streams into a Matroska file without transcoding. FFprobe checks for video, audio and a finite positive duration before the file enters the library. Allow extra space for the original streams during the merge.

The movie folder contains `YouTube/<hex-encoded video ID>/video.mkv` and `metadata.json`. Hex encoding preserves distinct IDs on case-insensitive disks. Keep the two files together. Concurrent requests for the same ID share the completed result. Cancelling stops the helper processes and removes the temporary download.

If the app asks to import a video you already saved, check whether the movie or its metadata moved. The [importer](../Watch/YouTubeImporter.cs) checks the video ID, file size and modification time before reusing a saved copy. A complete copy opens offline. A missing file, a changed timestamp or unreadable metadata can trigger a fresh import. You can also open a playable MKV directly as a local file.

## Tool sources and licenses

The apps use the tools as separate programs. The installer fetches published release files directly from GitHub. [YouTubeTools.cs](../Watch/YouTubeTools.cs) lists exact release URLs, sizes and SHA-256 digests for all three platforms. Setup checks every download before installation and separately verifies each extracted executable. The importer checks the installed managed executables again before a new download. Independent programs on PATH or directly in the private directory are trusted local installations.

| Tool | Release and source | Upstream notices |
| --- | --- | --- |
| yt-dlp | [2026.12.12](https://github.com/yt-dlp/yt-dlp/releases/tag/2026.12.12) · [source](https://github.com/yt-dlp/yt-dlp/tree/2026.12.12) | [Standalone binary licensing, GPLv3 or later](https://github.com/yt-dlp/yt-dlp/blob/2026.12.12/README.md#licensing) · [third-party licenses](https://github.com/yt-dlp/yt-dlp/blob/2026.12.12/THIRD_PARTY_LICENSES.txt) |
| FFmpeg and ffprobe on Windows | [Shaka Project n8.1.2-2](https://github.com/shaka-project/static-ffmpeg-binaries/releases/tag/n8.1.2-2) · [build recipes](https://github.com/shaka-project/static-ffmpeg-binaries/tree/n8.1.2-2) · [FFmpeg source](https://github.com/FFmpeg/FFmpeg/tree/n8.1.2) | [Shaka build licensing, GPL](https://github.com/shaka-project/static-ffmpeg-binaries#license) · [FFmpeg notices](https://github.com/FFmpeg/FFmpeg/blob/n8.1.2/LICENSE.md) |
| FFmpeg and ffprobe on macOS | [FFmpegBin 9.1](https://github.com/Tyrrrz/FFmpegBin/releases/tag/9.1) · [build recipes](https://github.com/Tyrrrz/FFmpegBin/tree/9.1) · [FFmpeg source](https://github.com/FFmpeg/FFmpeg/tree/n9.1) | Upstream uses `--enable-nonfree`. Keep these binaries out of app packages and mirrors. See [FFmpeg notices](https://github.com/FFmpeg/FFmpeg/blob/n9.1/LICENSE.md). |
| Deno | [2.9.9](https://github.com/denoland/deno/releases/tag/v2.9.9) · [source](https://github.com/denoland/deno/tree/v2.9.9) | [MIT license](https://github.com/denoland/deno/blob/v2.9.9/LICENSE.md) |

## Verify the importer

Run from [`projects/movie-night/source`](../../README.md) in the GitHub checkout with the .NET 10 SDK. The [default suite](../../Tests/YouTube/Program.cs) uses local fixtures. It checks link parsing, cancelled imports, cache repairs and two simultaneous requests for the same video. It runs independently of the watch room relay.

```sh
dotnet run --project Tests/YouTube/YouTube.Tests.csproj
```

The [optional tests](../../Tests/YouTube/RealTools.cs) use real tools or downloaded assets. Choose one command for the check you need.

```sh
dotnet run --project Tests/YouTube/YouTube.Tests.csproj -- --media "<trusted tool folder>"
dotnet run --project Tests/YouTube/YouTube.Tests.csproj -- --public "<trusted tool folder>"
dotnet run --project Tests/YouTube/YouTube.Tests.csproj -- --setup
dotnet run --project Tests/YouTube/YouTube.Tests.csproj -- --assets "<release download folder>"
```

- `--media` generates two small video renditions and an audio track. A test-only launcher feeds these local fixtures to real yt-dlp. It checks the selected resolution, compares encoded stream hashes before and after merging, and exercises the live-event filter. The app accepts only YouTube IDs and links.
- `--public` requests the [Sintel trailer](https://www.youtube.com/watch?v=HOfdboHvshg) from YouTube, checks the title, ID, media and cache, then clears its temporary copy. This optional network test depends on YouTube allowing anonymous access. © copyright Blender Foundation | [durian.blender.org](https://durian.blender.org/sharing/), [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/).
- `--setup` downloads the tools into a disposable test folder, checks cancellation and repair, then runs the media suite. This requires internet access and downloads about 230–245 MB including the repair.
- `--assets` checks a folder containing the original published assets for all three platforms. It verifies archive and executable hashes, checks the Mach-O architecture and minimum macOS target, and checks for the Apple silicon signature load command. Native launch and playback still need a Mac.

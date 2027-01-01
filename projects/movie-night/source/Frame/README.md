# FRAME 0.5.1 for Windows

FRAME brings RuTracker search, qBittorrent transfers and movie playback into one Windows app. Press **Ctrl+O** to open a local movie offline, **Ctrl+Y** to import a video you have permission to save or **Ctrl+T** to watch with a friend. Each person plays their own copy. The host controls play, pause and seeking. Everyone chooses their own audio, subtitles, volume and fullscreen mode.

[Windows downloads](https://yandleyick.com/movie-night/#windows) · [Release checks](../../release/README.md) · [Apple silicon preview](../MovieNight/README.md) · [Local tests](#tests)

## Install or run from a folder

Windows 11 x64 is required. Quit any earlier copy from the notification area before updating.

- **Frame-Setup-0.5.1.exe** installs for your Windows account and adds Frame to the Start menu. Setup verifies the downloads for its native components and installs the Microsoft Edge WebView2 Runtime if missing. Keep an internet connection during setup.
- **Frame-win-x64-0.5.1.zip** contains the player, download engine and .NET runtime. Extract the entire ZIP and open **Frame.exe** inside **Frame-win-x64**. Local playback works offline. The Watch together panel, YouTube and catalog require [Microsoft Edge WebView2](https://developer.microsoft.com/microsoft-edge/webview2/).
- **Frame-source-0.5.1.zip** contains the matching editable source. Both Windows distributions include that ZIP under **source**. Compare a download's SHA-256 against the release manifest from a trusted source before opening it.

```powershell
Get-FileHash -Algorithm SHA256 -LiteralPath .\Frame-Setup-0.5.1.exe
```

## Check the download

Open [the FRAME file checker](https://frame-movie-night.jpodjuju.chatgpt.site/) before opening an installer or extracting a ZIP. The checker runs in the browser and compares the file to a signed release list. A match confirms the exact bytes for this build. It cannot guarantee safety.

For the publisher's 0.5.1 release, check **Properties → Digital Signatures → Details** on the installer or on **Frame.exe** in a fresh portable extraction. Check for a valid timestamped signature from the individual publisher listed on the [download page](https://yandleyick.com/movie-night/#windows). Locally compiled copies use your own build settings. Leave Windows security and root certificate settings enabled. A signature verifies a publisher and file integrity. It cannot guarantee safety.

## Start a movie night

1. Choose **Open a movie** or **YouTube**. A movie catalog account is optional. Check the file starts playing, then pause at the place you want to begin.
2. Open **Friends**. Set up a Movie Night profile or link an existing device. Share your friend invitation privately. The recipient can paste the link or code and send a request. Accept it in **Friends**. The badge counts incoming requests and room invitations.
3. On the player, choose **Watch together**, start a room and invite the friends you want. A friend invitation alone does not grant access to a room. The Discord option opens your browser. Choose the intended recipient there before sharing an invitation.
4. Guests open **Friends**, accept the room invitation and choose their own copy of the same movie or import the same YouTube video. A renamed file can match automatically. A different file stays paused unless the app offers confirmation and the viewer confirms the same cut. Check the running time and edition first.
5. The host can play, pause or seek from the normal player. Guests can choose **Resync** in the player or **Sync now** in the shared panel to catch up. Closing the Watch together panel keeps the room open. **Leave room** disconnects a guest. **End room** ends the session for everyone when the host selects it. Closing the main window pauses the movie, leaves the room and keeps downloads running in the tray.

The relay coordinates friend requests, invitations and playback. It receives a media identifier, the displayed title, duration and timing for a hosted room. A local file title defaults to its filename without the extension. Frame never sends the movie file to the room. Share friend codes and device-linking codes only as intended. Device codes grant access to your own profile.

## Your library

**My library** remembers opened files, finished catalog downloads and imported videos. **Player** or **Room** in the top bar returns to the current video. Frame accepts MKV, MP4, M4V, MOV, WebM, AVI, TS and M2TS on a local drive. Ordinary files can play without language tags or an audio track.

**YouTube** accepts a link to one video you have permission to save. The app can install missing import tools on request. Tool setup and first-time imports require internet access. Each completed video appears in the library and plays offline. A public video may be unavailable, require sign-in or disallow access. The app does not use your browser session. See the [tool guide](../Shared/YouTubeTools/README.md), also available as `docs/YouTube.md` in the app and `Shared/YouTubeTools/README.md` in the source ZIP.

**Discover** also supports a separate RuTracker catalog. Sign in through the catalog's embedded browser to browse and search. Open a poster to view details and choose **Download** only for material you have permission to download. **Downloads** shows progress for up to two active transfers. Finished movies appear in **My library**. An arriving download cannot take over a room. Catalog selections retain their original-audio and English subtitle preferences.

If a transfer reports **This version has no single movie file**, check the release contents. The [download coordinator](src/Frame.Core/DownloadCoordinator.cs) skips sample clips, chooses the largest supported movie and includes subtitle files. It rejects a pack when the second movie is more than half the size of the first. The [transfer tests](tests/Frame.Tests/Program.cs) cover the selection rules and interrupted downloads.

Change the movie folder under **Settings**. The default is **Videos\Frame**. Settings, library records, isolated web profiles, the local friend cache and the download engine profile live under **%LOCALAPPDATA%\Frame**. The private device key is protected for the current Windows account. Use **Quit** in the tray to exit. Uninstalling the app preserves the profile and movie files.

| Shortcut | Action |
| --- | --- |
| Ctrl+O | Open a local movie |
| Ctrl+I | Friends and invitations |
| Ctrl+T | Watch together |
| Ctrl+Y | Import from YouTube |
| Space | Play or pause when the player has focus |
| Left or right arrow | Seek ten seconds when the player has focus |
| Esc | Exit fullscreen |

## Build from source

Use PowerShell 7.4 or later, the .NET 10.0.404 x64 SDK and Inno Setup 6.7.4 on Windows 11 x64. Extract the source ZIP and run the following in its **Frame-source** directory. In the combined Windows and Mac checkout, use the **Frame** directory beside **Shared**.

```powershell
.\scripts\Build.ps1 -Iscc 'C:\Program Files (x86)\Inno Setup 6\ISCC.exe'
```

Pass the actual compiler path for a per-user installation. Options include `-Dotnet` for a private SDK, `-Cache` for downloaded components and intermediates, `-OutputDirectory` for the release location and `-PublishOnly` to skip Inno Setup. The defaults are **.build-cache** and **dist**. The build makes a clean source snapshot, restores NuGet dependencies, compiles a self-contained app from the snapshot, verifies native components, creates the portable ZIP and writes **Frame-SHA256.txt**.

Signing is optional for source builds. To sign the three FRAME binaries, Setup and its uninstaller, pass `-SignTool` with a Windows SDK SignTool path and `-SigningThumbprint` with the thumbprint of a code-signing certificate in the current user's personal store. Test certificates require `-AllowSelfSigned`. The build requests RFC 3161 timestamps. Keep private keys outside this directory and never distribute them.

For a Microsoft Artifact Signing Public Trust build, use a new empty output directory and pass `-UsePublicSigning` with `-PublisherKit` and `-PublisherProfile`. The kit holds the pinned Microsoft signing client, its runtime and the original package. Keep your profile configuration outside the source tree. The normal browser sign-in can be replaced by an already authenticated Azure CLI using the explicit `AzureCli` credential setting in the private profile. The build checks the publisher, certificate usage, timestamp and Windows trust before creating release files. The source ZIP contains no publisher credentials.

For development, download the pinned engines and run a local profile with catalog access disabled.

```powershell
.\scripts\Get-Native.ps1
dotnet run --project src/Frame.App/Frame.App.csproj -- --profile "$env:TEMP\Frame-development" --no-catalog
```

The `--no-catalog` flag bypasses catalog sign-in and downloads for this session. Movie Night and YouTube still use the network when requested. Pass `--open-file` with a fully qualified local movie path to start playback at launch.

## Tests

For a change to search or ranking, start with [Frame.SourceChecks](tests/Frame.SourceChecks/Program.cs). It uses synthetic catalog pages. For a change to file selection or transfer state, start with [Frame.Tests](tests/Frame.Tests/Program.cs). It uses a [simulated download engine](tests/Frame.Tests/Fakes.cs). Run these commands from the Windows source folder.

```powershell
dotnet run --project tests/Frame.SourceChecks/Frame.SourceChecks.csproj
dotnet run --project tests/Frame.CarouselChecks/Frame.CarouselChecks.csproj
dotnet run --project tests/Frame.GooglePlayChecks/Frame.GooglePlayChecks.csproj
dotnet run --project tests/Frame.NewMovieChecks/Frame.NewMovieChecks.csproj
dotnet run --project tests/Frame.ListingChecks/Frame.ListingChecks.csproj
dotnet run --project tests/Frame.Tests/Frame.Tests.csproj
.\tests\Run-WindowsChecks.ps1
```

The Windows checks use a fresh profile, FFmpeg-generated fixtures, muted offscreen playback, a separate WebView2 session and a temporary output directory. Pass `-Ffmpeg` if ffmpeg is outside PATH. A local test relay implementing Movie Night's API can be supplied with `-TestRelay http://127.0.0.1:47813/` to exercise native host and guest behavior. Test relay mode accepts only loopback. It never loads a saved user profile.

For a release, run [Verify-WindowsRelease.ps1](tests/Verify-WindowsRelease.ps1) to compare each source entry to the checkout and the portable ZIP to the published app. Point it at a build made from the same checkout. The comparison includes documentation, so later README edits also count as changes. Add `-TestInstaller` to run Setup in a fresh extraction directory and compare every payload file. Extraction mode leaves the Start menu and uninstall registry alone. This requires internet for the pinned component downloads.

To check a trusted copy of the Mac companion alongside Windows, add both `-TestRelay http://127.0.0.1:47813/` and `-SintelWithMac 'C:\path\to\movie-night-service.dll'` to Run-WindowsChecks.ps1. This optional check independently imports the Blender Foundation's public Sintel trailer into two temporary movie folders. It tests service interoperability using two muted Windows playback engines. Native macOS rendering still needs a Mac.

Frame application code, original assets, installer recipe and build scripts are available under GPL-3.0-or-later. See [LICENSE](LICENSE), [third-party notices](THIRD-PARTY-NOTICES.txt) and [dependency sources](docs/DEPENDENCIES.md).

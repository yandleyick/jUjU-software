# Dependency sources for Frame 0.5.1

The installer contains Frame, its source ZIP, the .NET runtime, WebView2 SDK assemblies, and Microsoft's signed WebView2 bootstrapper. During setup, it retrieves the three original upstream archives listed below. It verifies each archive and the extracted executables before copying the player and download engine into Frame. The temporary decoder and archives are discarded. Building and running the development app uses the same pinned downloads.

The portable ZIP includes the verified player and download engine. A Windows installation of the WebView2 Runtime is needed for the catalog and Watch together panel. Local playback can start independently. The app compiles the shared watch code into Frame.dll and embeds the three local panel assets. The shared panel has no remote script, font or frame dependencies.

Optional YouTube imports can use yt-dlp, Deno, FFmpeg and ffprobe. Their source releases and notices appear in docs/YouTube.md in the app, or Shared/YouTubeTools/README.md in the source ZIP. The binaries for those optional programs are absent from both Windows packages.

| Component | Binary release | Source and build information |
| --- | --- | --- |
| qBittorrent 5.3.0, x64 default libtorrent variant | [Project release](https://github.com/qbittorrent/qBittorrent/releases/tag/release-5.3.0) | [Release source tarball](https://github.com/qbittorrent/qBittorrent/releases/download/release-5.3.0/qbittorrent-5.3.0.tar.xz), [tagged source and build instructions](https://github.com/qbittorrent/qBittorrent/tree/release-5.3.0) |
| libmpv, generic x86-64 build from November 11, 2026 | [Windows packager release](https://github.com/shinchiro/mpv-winbuild-cmake/releases/tag/20261111) | [mpv revision bcde6b93](https://github.com/mpv-player/mpv/tree/bcde6b93cca4d128d84e1a60d1a6db2cd81c889e), [FFmpeg revision cd4e96eb3](https://github.com/FFmpeg/FFmpeg/tree/cd4e96eb3), [packaging recipes and patches](https://github.com/shinchiro/mpv-winbuild-cmake/tree/bda10a2816ce9908d419b3f4b564227330457e76), [packager workflow run](https://github.com/shinchiro/mpv-winbuild-cmake/actions/runs/42927840447) |
| 7-Zip 26.06 x64, temporary archive decoder | [Project release](https://github.com/ip7z/7zip/releases/tag/26.06) | [7-Zip 26.06 source archive](https://github.com/ip7z/7zip/releases/download/26.06/7z2606-src.7z) |
| .NET 10.0.404 SDK and 10.0.15 runtime | [Microsoft .NET 10 downloads](https://dotnet.microsoft.com/en-us/download/dotnet/10.0) | [Microsoft build revision](https://github.com/dotnet/dotnet/tree/8e0f8ed2312954727f8919d7d1c2f78b483b4ee7) |
| Microsoft.Web.WebView2 1.0.4314.35 | [SDK package](https://www.nuget.org/packages/Microsoft.Web.WebView2/1.0.4314.35) | [Evergreen Runtime distribution](https://learn.microsoft.com/microsoft-edge/webview2/concepts/distribution) |
| Microsoft.Data.Sqlite 10.0.15 | [NuGet package](https://www.nuget.org/packages/Microsoft.Data.Sqlite/10.0.15) | [EF Core 10.0.15](https://github.com/dotnet/efcore/tree/v10.0.15) |
| SQLitePCLRaw 2.1.13 and SQLite | [NuGet package](https://www.nuget.org/packages/SQLitePCLRaw.bundle_e_sqlite3/2.1.13) | [SQLitePCLRaw](https://github.com/ericsink/SQLitePCL.raw), [SQLite source](https://www.sqlite.org/src/) |
| HtmlAgilityPack 1.11.72 | [NuGet package](https://www.nuget.org/packages/HtmlAgilityPack/1.11.72) | [Tagged source](https://github.com/zzzprojects/html-agility-pack/tree/v1.11.72) |
| Inno Setup 6.7.4 | [Compiler release](https://github.com/jrsoftware/issrc/releases/tag/is-6_7_4) | [Tagged compiler source](https://github.com/jrsoftware/issrc/tree/is-6_7_4) |

The exact download URLs and SHA-256 digests that this release verifies are in [scripts/dependencies.json](../scripts/dependencies.json). The self-contained Windows build includes its runtime license materials in `docs/licenses`. The source ZIP contains the application's preferred form for editing, including tests, build scripts, installer source, assets, native notices and the dependency manifest. The original native runtime binaries and their full transitive source trees are obtained from their respective distributors separately.

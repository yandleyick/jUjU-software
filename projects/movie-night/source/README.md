# Build FRAME and movie night

[FRAME](https://yandleyick.com/movie-night/) is an all-in-one torrent player with RuTracker integration. On Windows, the [RuTracker provider](Frame/src/Frame.Core/RuTrackerProvider.cs) finds matching releases. The [download coordinator](Frame/src/Frame.Core/DownloadCoordinator.cs) manages transfers through [qBittorrent](Frame/src/Frame.Core/QBitDownloadEngine.cs) and adds finished videos to the library.

[movie night](https://yandleyick.com/movie-night/#mac) is the Apple silicon preview. Both apps share a friends list, invitation protocol and playback clock for optional watch rooms. The [release checks](../release/README.md) cover FRAME 0.5.1 and movie night 1.1.0. The Mac build still needs a native playback test.

| Directory | Purpose |
| --- | --- |
| [Frame](Frame/README.md) | Windows 11 x64 torrent player, RuTracker integration, WPF interface, native dependency pins, installer and tests |
| [MovieNight](MovieNight/README.md) | Apple silicon Mac player, AppKit host, playback framework integration, .NET service and packaging |
| [Shared](Shared/) | Clock corrections, media matching, profile storage, optional [YouTube tools](Shared/YouTubeTools/README.md) and the shared Friends panel |
| [Relay](Relay/README.md) | Room service, empty database schema, in-memory test host and mocked Discord tests |
| [Tests](Tests/) | Cross-platform room and YouTube import tests |
| [Verification](Verification/README.md) | File verifier, release tooling and integrity tests. The [public key](../release/release-key.pem) is in the release folder. |

## Follow a room from the host to a guest

1. The [Windows player](Frame/src/Frame.App/WatchTogether.cs) and the [Mac service](MovieNight/Service/WatchBridge.cs) send playback samples to the same [WatchHub](Shared/Watch/WatchHub.cs).
2. The [relay](Relay/worker/relay.ts) tracks invitations and host position. Each computer reads its own movie file.
3. The guest’s [playback clock](Shared/Watch/WatchClock.cs) accounts for the age of the host’s update and ignores older samples. It pauses when the copy doesn’t match or the host stops reporting. The [client tests](Tests/Watch/Program.cs) cover late joins, renamed files, pauses and reconnection.

## Get the project

Use a Git client with sparse checkout support if you only want the players from the portfolio.

```sh
git clone --filter=blob:none --sparse https://github.com/yandleyick/jUjU-software.git
cd jUjU-software
git sparse-checkout set projects/movie-night projects/frame
cd projects/movie-night/source
```

For the exact files shipped in December 2026, including the original guides, use the [FRAME 0.5.1 source ZIP](https://yandleyick.com/movie-night/downloads/2026-12-26/Frame-source-0.5.1.zip) or [movie night 1.1.0 source ZIP](https://yandleyick.com/movie-night/downloads/2026-12-26/movie-night-1.1.0-source.zip). Each archive includes its own `Shared` directory. This checkout keeps one copy beside the two app folders and includes the relay and cross-platform tests.

The Mac source ZIP also includes the qBittorrent packager’s source bundle and matching VLC and VLCKit snapshots. [Windows native dependency sources and build information](Frame/docs/DEPENDENCIES.md) are listed separately.

## Try the local tests

Use Node.js 26 and .NET SDK 10.0.404. These tests use local fixtures and a temporary in-memory database. They require no production room, account, video library or Discord token. The [YouTube importer tests](Tests/YouTube/Program.cs) can run on their own with the last command below.

In one terminal, from this folder, run the relay tests and start the local test server.

```sh
cd Relay
node tests/relay.mjs
node tests/local.mjs serve 47813
```

In a second terminal, start from `projects/movie-night/source` and run the client tests.

```sh
dotnet run --project Tests/Watch/Watch.csproj
dotnet run --project Tests/YouTube/YouTube.Tests.csproj
```

The watch tests expect `127.0.0.1:47813`. If they report a connection error, check the first terminal for the local relay address. Stop the server with Ctrl+C. The [native bridge notes](Bridge.md) describe how each shell uses the shared clock.

Start a Windows build from [Frame](Frame/README.md#build-from-source) or a Mac build from [MovieNight](MovieNight/README.md#build-on-an-apple-silicon-mac). Personal signing credentials are unnecessary for development.

The desktop clients use the hosted relay for watch parties by default. The [local relay guide](Relay/README.md) describes the loopback override. Optional catalog and video import features can contact external services. Only save and share material you have permission to use.

## License

The original code and project assets in this source tree are available under the [GNU General Public License, version 3 or later](LICENSE), without warranty. This grant covers the two players, shared code, test relay, tests and verification tools. Other portfolio projects and private archives are outside this grant. Third-party components retain their own terms. See the [Windows](Frame/THIRD-PARTY-NOTICES.txt) and [Mac](MovieNight/Packaging/THIRD-PARTY-NOTICES.txt) notices.

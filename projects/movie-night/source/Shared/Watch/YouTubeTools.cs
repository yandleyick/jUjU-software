using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Net.Http;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Threading;
using System.Threading.Tasks;

namespace Frame.Together;

internal sealed class YouTubeTools
{
    internal sealed record Paths(string Downloader, string FFmpeg, string FFprobe, string Deno);
    internal sealed record Asset(string Tool, string Url, int Bytes, string Hash,
        int UnzippedBytes = 0, string? UnzippedHash = null);

    private const string Yt = "https://github.com/yt-dlp/yt-dlp/releases/download/2026.12.12/";
    private const string Ff = "https://github.com/shaka-project/static-ffmpeg-binaries/releases/download/n8.1.2-2/";
    // These builds target macOS 11 (arm64) and 10.13 (x64). Some newer prebuilt tools require macOS 26.
    private const string MacArm = "https://github.com/Tyrrrz/FFmpegBin/releases/download/9.1/ffmpeg-osx-arm64.zip";
    private const string MacIntel = "https://github.com/Tyrrrz/FFmpegBin/releases/download/9.1/ffmpeg-osx-x64.zip";
    private const string MacArmHash = "e22de2bf6a30b68fbb919f8764a6d3f6648d46be942417f07da9b70d9a7ecadc";
    private const string MacIntelHash = "6dc585a673aec570fc190d8dd024aa20f206ac0e043527078ce8ee1c7723948e";
    private const string Js = "https://github.com/denoland/deno/releases/download/v2.9.9/";
    private static readonly Asset MacYt = new("yt-dlp", Yt + "yt-dlp_macos", 37929376,
        "1f5896e8d8f6a29c97ce1b9831923284cbe852d086a52b9d7286065e5bbed619");

    // For ZIP releases, pin both the archive and every executable used from it.
    internal static Asset[] Releases(string platform) => platform switch
    {
        "win-x64" => [
            new("yt-dlp", Yt + "yt-dlp.exe", 23676803, "4ecf269cf8d492df9a1e5c8b52658a2b531bb18cb7739045229707fa3d8c76b6"),
            new("ffmpeg", Ff + "ffmpeg-win-x64.exe", 53738496, "e86f2793c73ae6ab4256428a7b5a75a3d323fcd743a7272a948e77f916a87da0"),
            new("ffprobe", Ff + "ffprobe-win-x64.exe", 53534208, "ec5099f30ff7b151ef6db4b2d4e7fcc97660c8b82a184567daa4c8eb6ed2eb5a"),
            new("deno", Js + "deno-x86_64-pc-windows-msvc.zip", 44360302,
                "efdeb5d780faba02b4af2dddaaae6b360c188f97f0e43774df56e0240b7aeade",
                101419296, "0c4af03c7512cd49fb3133539a75d4df13359ea4dc60fbf0029c8303ec061b88")
        ],
        "osx-arm64" => [
            MacYt,
            new("ffmpeg", MacArm, 73841224, MacArmHash, 54105848, "780b5c6597318766c15d97a90219f4ac5f31e242f49c63a0d9b288ed7f4e211d"),
            new("ffprobe", MacArm, 73841224, MacArmHash, 53897800, "6e9b3b7797f4786fa28f3099d2ec81c39327d04c15662c3f8970f5f898961de8"),
            new("deno", Js + "deno-aarch64-apple-darwin.zip", 39730351,
                "09a92f9c78ae8f6215631156dd5585f038aa81f9e20d185d6f8a7dcfe925e17f",
                84147312, "ae2721a7c8ab143131475fe3c28f36ac8b8a0fc0570821cb441e39e2f9e7f98d")
        ],
        "osx-x64" => [
            MacYt,
            new("ffmpeg", MacIntel, 79664786, MacIntelHash, 67080064, "3582a90737b0dfe875392b44e27024783d6803a158001c0167947c8504ed3b70"),
            new("ffprobe", MacIntel, 79664786, MacIntelHash, 66869456, "6e273302d00648fe05c531c6910436afcecdb2278eda809fb1d35f927c7ffa73"),
            new("deno", Js + "deno-x86_64-apple-darwin.zip", 44261942,
                "a9b39ef1fb1839eb3a5c37573f3967ce43be4ea0cc0592cacec7a924b2f9e6cb",
                102636688, "020cfa102189d8da4f8d4f0b74490edec1d8211033a55af2eba144740b51a9f1")
        ],
        _ => []
    };

    private static readonly HttpClient Http = new(new HttpClientHandler { UseCookies = false });
    private static readonly string Platform = OperatingSystem.IsWindows() ? "win-x64" :
        !OperatingSystem.IsMacOS() ? "other" :
        RuntimeInformation.OSArchitecture == Architecture.Arm64 ? "osx-arm64" : "osx-x64";
    private static readonly string Home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
    private static readonly string DefaultRoot = OperatingSystem.IsMacOS()
        ? Path.Combine(Home, "Library", "Application Support", "movie night", "YouTubeTools")
        : Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Frame", "YouTubeTools");
    private static readonly string[] Names = ["yt-dlp", "ffmpeg", "ffprobe", "deno"];

    private readonly string _root;
    private readonly string _managed;

    internal YouTubeTools(string? root)
    {
        _root = Path.GetFullPath(root ?? DefaultRoot);
        _managed = Path.Combine(_root, "2026.12.12-" + Platform);
    }

    private static string FileName(string tool) => OperatingSystem.IsWindows() ? tool + ".exe" : tool;
    private string Managed(string tool) => Path.Combine(_managed, FileName(tool));

    private IEnumerable<string> Folders()
    {
        yield return _managed;
        yield return _root;
        foreach (var field in (Environment.GetEnvironmentVariable("PATH") ?? "").Split(Path.PathSeparator))
        {
            var folder = field.Trim().Trim('"');
            // A desktop app can be started in an untrusted working directory. Never search ".".
            if (Path.IsPathFullyQualified(folder) && !folder.StartsWith(@"\\", StringComparison.Ordinal))
                yield return folder;
        }
        yield return Path.Combine(Home, ".deno", "bin");
        if (OperatingSystem.IsWindows())
            yield return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Microsoft", "WinGet", "Links");
        else
        {
            yield return "/opt/homebrew/bin";
            yield return "/usr/local/bin";
            yield return "/opt/local/bin";
            yield return Path.Combine(Home, ".local", "bin");
        }
    }

    private static bool Executable(string path)
    {
        if (!File.Exists(path)) return false;
        if (OperatingSystem.IsWindows()) return true;
        try { return (File.GetUnixFileMode(path) & (UnixFileMode.UserExecute | UnixFileMode.GroupExecute | UnixFileMode.OtherExecute)) != 0; }
        catch (IOException) { return false; }
        catch (UnauthorizedAccessException) { return false; }
    }

    private Dictionary<string, string> Find()
    {
        var found = new Dictionary<string, string>();
        foreach (var folder in Folders().Distinct())
        {
            foreach (var name in Names)
            {
                if (found.ContainsKey(name) || name == "ffprobe") continue;
                var file = Path.Combine(folder, FileName(name));
                if (!Executable(file)) continue;
                if (name == "ffmpeg")
                {
                    // yt-dlp expects ffprobe beside ffmpeg when --ffmpeg-location is supplied.
                    var probe = Path.Combine(folder, FileName("ffprobe"));
                    if (!Executable(probe)) continue;
                    found.Add("ffprobe", probe);
                }
                found.Add(name, file);
            }
            if (found.Count == Names.Length) break;
        }
        return found;
    }

    private static string[] Missing(Dictionary<string, string> found) =>
        Names.Where(n => !found.ContainsKey(n) && n != "ffprobe")
            .Select(n => n switch { "ffmpeg" => "FFmpeg", "deno" => "Deno", _ => n }).ToArray();
    internal string[] Missing() => Missing(Find());

    internal async Task<Paths> ResolveAsync(CancellationToken ct)
    {
        var found = Find();
        if (Missing(found) is { Length: > 0 } missing)
            throw new InvalidOperationException($"Install the missing YouTube tools first ({string.Join(", ", missing)}).");
        foreach (var asset in Releases(Platform))
        {
            var file = found[asset.Tool];
            if (file == Managed(asset.Tool) && !await MatchesAsync(file, asset.UnzippedHash ?? asset.Hash, ct).ConfigureAwait(false))
                throw new InvalidDataException($"The installed copy of {asset.Tool} failed verification. Repair the YouTube tools and try again.");
        }
        return new(found["yt-dlp"], found["ffmpeg"], found["ffprobe"], found["deno"]);
    }

    private static async Task<bool> MatchesAsync(string path, string expected, CancellationToken ct)
    {
        await using var input = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read, 131072,
            FileOptions.Asynchronous | FileOptions.SequentialScan);
        var hash = await SHA256.HashDataAsync(input, ct).ConfigureAwait(false);
        return Convert.ToHexStringLower(hash) == expected;
    }

    internal async Task InstallAsync(bool repair, IProgress<YouTubeProgress>? progress, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        var assets = Releases(Platform);
        if (assets.Length == 0)
            throw new PlatformNotSupportedException("Install yt-dlp, FFmpeg with ffprobe, and Deno on PATH.");
        Directory.CreateDirectory(_managed);
        using var lease = await YouTubeImporter.AcquireAsync(_managed, "setup", ct).ConfigureAwait(false);
        var found = Find();
        var pending = new List<Asset>();
        foreach (var asset in assets)
        {
            if (found.TryGetValue(asset.Tool, out var file))
            {
                if (file != Managed(asset.Tool) && !repair) continue;
                if (file == Managed(asset.Tool) && await MatchesAsync(file, asset.UnzippedHash ?? asset.Hash, ct).ConfigureAwait(false))
                    continue;
            }
            pending.Add(asset);
        }
        using var stage = new YouTubeImporter.StagingFolder(_managed);
        var groups = pending.GroupBy(a => a.Url).ToArray();
        var total = groups.Sum(g => (long)g.First().Bytes);
        long completed = 0;
        foreach (var group in groups)
        {
            var asset = group.First();
            var download = Path.Combine(stage.Path, FileName(asset.Tool) + (asset.UnzippedHash is null ? "" : ".zip"));
            var message = $"Downloading {asset.Tool}";
            progress?.Report(new(message, (double)completed / total));
            await DownloadAssetAsync(asset, download, bytes =>
                progress?.Report(new(message, (double)(completed + bytes) / total)), ct).ConfigureAwait(false);
            progress?.Report(new($"Verifying {asset.Tool}", null));
            if (!await MatchesAsync(download, asset.Hash, ct).ConfigureAwait(false))
                throw new InvalidDataException($"The {asset.Tool} download failed verification. Try installing again.");
            foreach (var tool in group)
            {
                var file = Path.Combine(stage.Path, FileName(tool.Tool));
                if (tool.UnzippedHash != null)
                    await ExtractAsync(tool, download, file, ct).ConfigureAwait(false);
                if (!OperatingSystem.IsWindows())
                    File.SetUnixFileMode(file, UnixFileMode.UserRead | UnixFileMode.UserWrite | UnixFileMode.UserExecute);
            }
            completed += asset.Bytes;
        }
        ct.ThrowIfCancellationRequested();
        foreach (var asset in pending)
            File.Move(Path.Combine(stage.Path, FileName(asset.Tool)), Managed(asset.Tool), true);
        await ResolveAsync(ct).ConfigureAwait(false);
        progress?.Report(new("YouTube tools are ready", 1));
    }

    internal static async Task ExtractAsync(Asset asset, string download, string file, CancellationToken ct)
    {
        using var archive = ZipFile.OpenRead(download);
        var entry = archive.GetEntry(Path.GetFileName(file));
        if (entry?.Length != asset.UnzippedBytes || asset.UnzippedHash == null)
            throw new InvalidDataException($"Unexpected {asset.Tool} archive.");
        await using (var input = await entry.OpenAsync(ct).ConfigureAwait(false))
        await using (var output = File.Create(file))
            await input.CopyToAsync(output, ct).ConfigureAwait(false);
        if (!await MatchesAsync(file, asset.UnzippedHash, ct).ConfigureAwait(false))
            throw new InvalidDataException($"The {asset.Tool} executable failed verification.");
    }

    private static async Task DownloadAssetAsync(Asset asset, string target, Action<long> report, CancellationToken ct)
    {
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(ct);
        var limit = TimeSpan.FromSeconds(60);
        timeout.CancelAfter(limit);
        try
        {
            using var response = await Http.GetAsync(asset.Url, HttpCompletionOption.ResponseHeadersRead, timeout.Token).ConfigureAwait(false);
            response.EnsureSuccessStatusCode();
            if (response.Content.Headers.ContentLength is { } size && size != asset.Bytes)
                throw new InvalidDataException($"Unexpected download size for {asset.Tool}.");
            await using var input = await response.Content.ReadAsStreamAsync(timeout.Token).ConfigureAwait(false);
            await using var output = File.Create(target);
            var buffer = new byte[131072];
            long bytes = 0, last = 0;
            while (await input.ReadAsync(buffer, timeout.Token).ConfigureAwait(false) is var n && n > 0)
            {
                timeout.CancelAfter(limit);
                bytes += n;
                if (bytes > asset.Bytes) throw new InvalidDataException($"Unexpected download size for {asset.Tool}.");
                await output.WriteAsync(buffer.AsMemory(0, n), timeout.Token).ConfigureAwait(false);
                if (bytes - last > 1024 * 1024) { report(bytes); last = bytes; }
            }
            if (bytes != asset.Bytes) throw new InvalidDataException($"Incomplete {asset.Tool} download. Try installing again.");
        }
        catch (Exception e) when (!ct.IsCancellationRequested && e is HttpRequestException or OperationCanceledException)
        {
            throw new IOException($"Could not download {asset.Tool} from GitHub. Check your connection or install the tools manually.", e);
        }
    }
}

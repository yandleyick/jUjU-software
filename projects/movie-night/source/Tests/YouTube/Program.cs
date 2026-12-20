using System;
using System.Buffers.Binary;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using Frame.Together;

internal static partial class Program
{
    private const string Id = "AbCdEf123_-";
    private const string Title = "An \"original\" & a cat 🐈";
    private static int _checks;
    private static string Binary(string name) => OperatingSystem.IsWindows() ? name + ".exe" : name;

    private static async Task<int> Main(string[] args)
    {
        // The test apphost is also the controllable offline stand-in for external command-line programs.
        var executable = Path.GetFileNameWithoutExtension(Environment.ProcessPath);
        if (executable is "ffprobe" or "yt-dlp") return Child(executable, args);
        var work = Directory.CreateTempSubdirectory("YouTube checks ");
        try
        {
            switch (args)
            {
                case []: await OfflineAsync(work.FullName); break;
                case ["--assets", var folder]: await VerifyAssetsAsync(folder, work.FullName); break;
                case ["--media", var folder]: await MediaAsync(work.FullName, Path.GetFullPath(folder)); break;
                case ["--public", var folder]: await PublicVideoAsync(work.FullName, Path.GetFullPath(folder)); break;
                case ["--setup"]: await SetupAsync(work.FullName); break;
                default: throw new ArgumentException("Run with no flags, --media DIR, --public DIR, --setup or --assets DIR.");
            }
            Console.WriteLine($"{_checks} YouTube checks passed.");
            return 0;
        }
        finally { work.Delete(true); }
    }

    private static async Task PublicVideoAsync(string work, string tools)
    {
        // Blender Foundation's Sintel trailer, CC BY 3.0. No credentials or authentication fallbacks.
        const string trailer = "HOfdboHvshg";
        var importer = new YouTubeImporter(work, tools);
        using var timeout = new CancellationTokenSource(TimeSpan.FromMinutes(3));
        var reports = new Reports(p => Console.WriteLine($"{p.Fraction:P0} {p.Message}"));
        var result = await importer.ImportAsync(YouTubeImporter.CanonicalUrl(trailer), reports, timeout.Token);
        Check(!result.FromCache && result.Id == trailer && result.Title.Contains("Sintel", StringComparison.OrdinalIgnoreCase),
            "Blender Foundation video metadata");
        Check(new FileInfo(result.FilePath).Length > 0, "playable movie");
        Check((await importer.ImportAsync(trailer)).FromCache, "offline replay");
        Console.WriteLine(result.Title);
    }

    private static void Check(bool ok, string message)
    {
        if (!ok) throw new InvalidOperationException("Check failed: " + message);
        _checks++;
    }

    private static async Task<T> ThrowsAsync<T>(Func<Task> task) where T : Exception
    {
        try { await task(); }
        catch (T e) { _checks++; return e; }
        throw new InvalidOperationException("Expected " + typeof(T).Name);
    }

    private static void Links()
    {
        foreach (var value in new[]
        {
            Id, $"  {Id}\n", $"https://youtube.com/watch?v={Id}", $"http://www.YouTube.com/watch/?v={Id}",
            $"m.youtube.com/watch?app=m&v={Id}&list=123#t=30", $"music.youtube.com/watch?v={Id}",
            $"youtu.be/{Id}", $"https://youtu.be/{Id}/?si=456", $"https://www.youtube.com/shorts/{Id}#abc",
            $"youtube.com/embed/{Id}", $"www.youtube-nocookie.com/embed/{Id}?autoplay=1",
            $"youtube.com/v/{Id}", $"youtube.com/live/{Id}", "youtube.com/watch?v=AbCdEf123%5F-"
        }) Check(YouTubeImporter.TryGetId(value, out var result) && result == Id, value);
        foreach (var value in new[]
        {
            null, "", " ", "short", Id + "X", "AbCdEf123$-", "AbCdÉf123_-", "ytsearch:test",
            $"https://youtube.com.evil.com/watch?v={Id}", $"https://youtube.com@evil.com/watch?v={Id}",
            $"https://example.net@youtube.com/watch?v={Id}", $"https://youtube.com:8080/watch?v={Id}",
            $"file:///youtube.com/watch?v={Id}", $"javascript:youtube.com/watch?v={Id}",
            $"www.youtube-nocooKie.com/embed/{Id}", $"https://\tyoutube.com/watch?v={Id}",
            $"http://youtu.be/{Id}/../{Id}", $"https://youtube.com/playlist?list={Id}",
            $"youtube.com/watch?v={Id}&%76={Id}", $"https://youtube.com/watch#v={Id}",
            $"youtube.com/watch?v={Id}%0a", $"https://youtube.com/watch?v=invalid\\?v={Id}",
            $"youtu.be/{Id}?v=00000000000", $"youtube.com/shorts/{Id}/more", $"youtube-nocookie.com/shorts/{Id}",
            $"youtu.be//{Id}", $"https://youtu.be/{Id} --exec=echo", new string('a', 4100)
        }) Check(!YouTubeImporter.TryGetId(value, out var result) && result == "", value ?? "<null>");
        Check(YouTubeImporter.CanonicalUrl(Id) == $"https://www.youtube.com/watch?v={Id}", "canonical link");
        Check(YouTubeImporter.TryGetId("--CdEf123_-", out _), "leading hyphens are valid in the ID");
    }

    private static void MakeProxy(string folder, params string[] tools)
    {
        Directory.CreateDirectory(folder);
        var local = AppContext.BaseDirectory;
        foreach (var suffix in new[] { ".dll", ".runtimeconfig.json", ".deps.json" })
            File.Copy(Path.Combine(local, "YouTube.Tests" + suffix), Path.Combine(folder, "YouTube.Tests" + suffix));
        foreach (var name in tools)
            File.Copy(Path.Combine(local, Binary("YouTube.Tests")), Path.Combine(folder, Binary(name)));
    }

    private static int Child(string exe, string[] args)
    {
        if (exe == "ffprobe")
        {
            Console.WriteLine("video");
            if (!File.ReadAllText("video.mkv").StartsWith('M')) Console.WriteLine("audio");
            Console.WriteLine("2.500");
            return 0;
        }
        string[] required = ["--ignore-config", "--no-plugin-dirs", "--no-remote-components", "--no-cookies",
            "--no-geo-bypass", "--no-playlist", "--abort-on-unavailable-fragments", "--no-simulate", "--remux-video"];
        if (required.Any(x => !args.Contains(x)) || args.Contains("--enable-file-urls") || args.Contains("--exec") ||
            args.Contains("--cookies-from-browser") || args.Contains("--recode-video") || args[^2] != "--" ||
            !YouTubeImporter.TryGetId(args[^1], out var id) || args[^1] != YouTubeImporter.CanonicalUrl(id)) return 88;
        if (Environment.GetEnvironmentVariable("FRAME_TEST_FIXTURE") is { } fixture)
            return ForwardToRealDownloader(args, fixture);

        if (id.StartsWith('E'))
        {
            Console.Error.WriteLine("ERROR: Sign in to confirm. Use --cookies-from-browser. Private: secret://redact");
            return 1;
        }
        if (id.StartsWith('L')) return 0;
        File.WriteAllText("video.mkv", id);
        Console.WriteLine("PLAN:{\"format_id\":\"137+140\",\"width\":3840,\"height\":2160}");
        Console.WriteLine("DATA:137|45|NA|349000|downloading|4|10");
        if (id.StartsWith('C'))
        {
            using var unfinished = File.Create("video.part");
            Thread.Sleep(30000);
            return 1;
        }
        if (id.StartsWith('P')) return 1;
        Console.WriteLine("DATA:137|80|80|1100000|finished|NA|NA");
        Console.WriteLine("DATA:140|10|20|NA|downloading|NA|NA");
        Console.WriteLine("MUX:" + id);
        Console.WriteLine("DONE:" + JsonSerializer.Serialize(new
        {
            id = id.StartsWith('W') ? Id : id,
            title = Title,
            live_status = id.StartsWith('S') ? "is_live" : "not_live"
        }));
        return 0;
    }

    private sealed class Reports(Action<YouTubeProgress>? callback = null) : IProgress<YouTubeProgress>
    {
        public readonly List<YouTubeProgress> Values = new();
        public void Report(YouTubeProgress value) { Values.Add(value); callback?.Invoke(value); }

        public void Verify()
        {
            var fractions = Values.Select(p => p.Fraction).OfType<double>().ToArray();
            Check(fractions.Length > 3 && fractions.SequenceEqual(fractions.Order()) && fractions.Last() == 1, "progress advances");
            Check(Values.Any(p => p.Message.StartsWith("Combining")), "merge phase");
            Check(Values.Any(p => p.Message.StartsWith("Downloading audio")), "audio phase");
            Check(Values.Any(p => p.Message.StartsWith("Downloading audio") && p.Fraction > .85), "audio advances progress");
            Check(Values.Where(p => p.Message.Contains("video") && p.Message.StartsWith("Downloading")).All(p => p.Fraction is null or <= .85),
                "video reserves audio progress");
        }
    }

    private static async Task OfflineAsync(string work)
    {
        Links();
        var tools = Path.Combine(work, "Tool path & names");
        var movies = Path.Combine(work, "Movies & videos");
        MakeProxy(tools, "yt-dlp", "ffmpeg", "ffprobe", "deno");
        var importer = new YouTubeImporter(movies, tools);
        Check(importer.MissingTools().Length == 0, "manual discovery");
        await ThrowsAsync<ArgumentException>(() => importer.ImportAsync("--exec whoami"));
        Check(!Directory.Exists(movies), "invalid input made no changes");
        var reports = new Reports();
        var video = await importer.ImportAsync($"https://youtu.be/{Id}?si=remove&list=remove", reports);
        Check(video.Id == Id && video.Title == Title && !video.FromCache, "title and ID survive");
        Check(File.ReadAllText(video.FilePath) == Id, "completed file");
        reports.Verify();
        Check(reports.Values.Any(p => p.Message.Contains("3840 × 2160") && p.Fraction > .3 && p.Fraction < .4), "fragment progress");
        var cached = await importer.ImportAsync(Id);
        Check(cached == video with { FromCache = true }, "cache hit");
        var movieFolder = Path.GetDirectoryName(video.FilePath)!;
        Check(Directory.GetFiles(movieFolder).Length == 2 && !Directory.EnumerateFiles(movies).Any(), "only complete library entries");
        var key = Path.GetFileName(movieFolder);
        using (await YouTubeImporter.AcquireAsync(Path.Combine(movies, ".imports"), key, CancellationToken.None))
        using (var wait = new CancellationTokenSource(1000))
            Check((await importer.ImportAsync(Id, cancellationToken: wait.Token)).FromCache, "cached playback needs no write lock");
        var other = await importer.ImportAsync(Id.ToLowerInvariant());
        Check(!other.FromCache && !string.Equals(video.FilePath, other.FilePath, StringComparison.OrdinalIgnoreCase),
            "case-sensitive keys on case-insensitive filesystems");
        var extra = Path.Combine(movieFolder, "my notes.txt");
        File.WriteAllText(extra, "leave this alone");
        File.WriteAllText(video.FilePath, "");
        Check(!(await importer.ImportAsync(Id)).FromCache, "repair truncated video");
        Check(File.ReadAllText(extra) == "leave this alone", "repair preserves unrelated files");
        File.SetLastWriteTimeUtc(video.FilePath, DateTime.UtcNow.AddHours(-1));
        Check(!(await importer.ImportAsync(Id)).FromCache, "repair file with changed timestamp");
        File.WriteAllText(Path.Combine(Path.GetDirectoryName(video.FilePath)!, "metadata.json"), "{broken");
        Check(!(await importer.ImportAsync(Id)).FromCache, "repair invalid sidecar");
        var pair = await Task.WhenAll(importer.ImportAsync("DbCdEf123_-"), new YouTubeImporter(movies, tools).ImportAsync("DbCdEf123_-"));
        Check(pair.Count(x => x.FromCache) == 1 && pair[0].FilePath == pair[1].FilePath, "concurrent deduplication");
        var count = Directory.GetFiles(movies, "*.mkv", SearchOption.AllDirectories).Length;
        var error = await ThrowsAsync<InvalidOperationException>(() => importer.ImportAsync("EbCdEf123_-"));
        Check(error.Message.Contains("sign-in") && !error.Message.Contains("secret") && !error.Message.Contains("cookies"), "sanitized diagnostics");
        foreach (var prefix in new[] { 'W', 'L', 'S', 'M' })
            await ThrowsAsync<InvalidDataException>(() => importer.ImportAsync(prefix + Id[1..]));
        await ThrowsAsync<InvalidOperationException>(() => importer.ImportAsync("PbCdEf123_-"));
        using var cancel = new CancellationTokenSource(TimeSpan.FromSeconds(8));
        var timer = Stopwatch.StartNew();
        var cancellable = new Reports(p => { if (p.Fraction > 0) cancel.Cancel(); });
        await ThrowsAsync<OperationCanceledException>(() => importer.ImportAsync("CbCdEf123_-", cancellable, cancel.Token));
        Check(timer.Elapsed.TotalSeconds < 7, "cancellation kills active child");
        await ThrowsAsync<OperationCanceledException>(() => importer.ImportAsync(Id, cancellationToken: cancel.Token));
        await ThrowsAsync<OperationCanceledException>(() => importer.InstallMissingToolsAsync(cancellationToken: cancel.Token));
        Check(Directory.GetFiles(movies, "*.mkv", SearchOption.AllDirectories).Length == count, "failures never commit");
        Check(!Directory.EnumerateDirectories(movies, ".import-*", SearchOption.AllDirectories).Any(), "staging cleanup");
        using var held = await YouTubeImporter.AcquireAsync(movies, "test", CancellationToken.None);
        using var impatient = new CancellationTokenSource(100);
        await ThrowsAsync<OperationCanceledException>(() => YouTubeImporter.AcquireAsync(movies, "test", impatient.Token));
    }

    private static async Task VerifyAssetsAsync(string folder, string work)
    {
        foreach (var platform in new[] { "osx-arm64", "osx-x64", "win-x64" })
        foreach (var asset in YouTubeTools.Releases(platform))
        {
            var file = Path.Combine(folder, Path.GetFileName(asset.Url));
            using var input = File.OpenRead(file);
            Check(input.Length == asset.Bytes && Convert.ToHexStringLower(SHA256.HashData(input)) == asset.Hash, asset.Url);
            var executable = file;
            if (asset.UnzippedHash != null)
            {
                executable = Path.Combine(work, asset.Tool + (platform == "win-x64" ? ".exe" : ""));
                await YouTubeTools.ExtractAsync(asset, file, executable, CancellationToken.None);
                Check(new FileInfo(executable).Length == asset.UnzippedBytes, asset.Url + " binary");
            }
            if (platform != "win-x64") CheckMacBinary(executable, platform);
        }
    }

    // A hash match alone cannot detect a provider raising its minimum macOS version.
    private static void CheckMacBinary(string path, string platform)
    {
        using var stream = File.OpenRead(path);
        using var reader = new BinaryReader(stream);
        var cpu = platform == "osx-arm64" ? 0x0100000cU : 0x01000007U;
        long slice = 0;
        uint BigEndian() => BinaryPrimitives.ReverseEndianness(reader.ReadUInt32());
        if (BigEndian() == 0xcafebabe)
        {
            var count = BigEndian();
            for (var index = 0; index < count; index++)
            {
                stream.Position = 8 + 20 * index;
                if (BigEndian() != cpu) continue;
                stream.Position += 4;
                slice = BigEndian();
                break;
            }
        }
        stream.Position = slice;
        Check(reader.ReadUInt32() == 0xfeedfacf && reader.ReadUInt32() == cpu, platform + " " + path);
        stream.Position = slice + 16;
        var commands = reader.ReadUInt32();
        stream.Position = slice + 32;
        uint version = uint.MaxValue;
        var signature = false;
        for (var i = 0; i < commands; i++)
        {
            var offset = stream.Position;
            var kind = reader.ReadUInt32();
            var size = reader.ReadUInt32();
            if (kind == 0x1d) signature = true; // LC_CODE_SIGNATURE, required for Apple silicon
            if (kind == 0x32) { reader.ReadUInt32(); version = reader.ReadUInt32(); } // LC_BUILD_VERSION
            if (kind == 0x24) version = reader.ReadUInt32(); // LC_VERSION_MIN_MACOSX
            stream.Position = offset + size;
        }
        Check(version <= 14 << 16, "deployment target no newer than macOS 14.0");
        if (platform == "osx-arm64") Check(signature, "arm64 signature load command");
    }
}

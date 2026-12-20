using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using Frame.Together;

internal static partial class Program
{
    private static async Task SetupAsync(string work)
    {
        var folder = Path.Combine(work, "Tools");
        var importer = new YouTubeImporter(Path.Combine(work, "Movies"), folder);
        using var cancel = new CancellationTokenSource();
        var interrupted = new Reports(p => { if (p.Fraction > 0) cancel.Cancel(); });
        await ThrowsAsync<OperationCanceledException>(() => importer.InstallToolsAsync(interrupted, cancel.Token));
        Check(!Directory.GetFiles(folder, "*", SearchOption.AllDirectories).Any(f => !f.EndsWith(".lock")), "cancelled setup clean");
        await importer.InstallToolsAsync();
        var paths = await new YouTubeTools(folder).ResolveAsync(CancellationToken.None);
        Check(importer.MissingTools().Length == 0 && paths.Downloader.StartsWith(folder) && paths.FFprobe.StartsWith(folder),
            "private tools take priority");
        var unchanged = new Reports();
        await importer.InstallMissingToolsAsync(unchanged);
        Check(unchanged.Values.Count == 1 && unchanged.Values[0].Fraction == 1, "idempotent install");
        Check(Run(paths.Deno, "--version").Contains("2.9.9"), "Deno starts");
        Check(Run(paths.Downloader, "--ignore-config", "--no-plugin-dirs", "--version").Contains("2026.12.12"), "yt-dlp starts");
        File.WriteAllBytes(paths.FFprobe, [0, 1, 2, 3]);
        await ThrowsAsync<InvalidDataException>(() => new YouTubeTools(folder).ResolveAsync(CancellationToken.None));
        await importer.InstallMissingToolsAsync();
        Check(Run(paths.FFprobe, "-version").Contains("ffprobe version"), "verified repair");
        await MediaAsync(work, folder);
    }

    // Only this separate test project substitutes a local fixture for yt-dlp's YouTube extraction step.
    // The production importer always passes a canonical URL and never enables file:// inputs.
    private static int ForwardToRealDownloader(string[] args, string fixture)
    {
        var downloader = Environment.GetEnvironmentVariable("FRAME_TEST_DOWNLOADER")!;
        var start = new ProcessStartInfo(downloader) { UseShellExecute = false };
        foreach (var arg in args[..^2]) start.ArgumentList.Add(arg);
        start.ArgumentList.Add("--enable-file-urls");
        start.ArgumentList.Add("--load-info-json");
        start.ArgumentList.Add(fixture);
        using var process = Process.Start(start)!;
        process.WaitForExit();
        return process.ExitCode;
    }

    private static string Run(string program, params string[] args)
    {
        var start = new ProcessStartInfo(program)
        {
            UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true
        };
        foreach (var argument in args) start.ArgumentList.Add(argument);
        using var process = Process.Start(start)!;
        var stdout = process.StandardOutput.ReadToEndAsync();
        var stderr = process.StandardError.ReadToEndAsync();
        if (!process.WaitForExit(30000))
        {
            process.Kill(true);
            throw new TimeoutException(program);
        }
        if (process.ExitCode != 0) throw new InvalidDataException(stderr.Result);
        return stdout.Result.Trim();
    }

    private static async Task MediaAsync(string work, string toolDirectory)
    {
        var paths = await new YouTubeTools(toolDirectory).ResolveAsync(CancellationToken.None);
        string Create(string name, string source, params string[] options)
        {
            var file = Path.Combine(work, name);
            Run(paths.FFmpeg, ["-v", "error", "-f", "lavfi", "-i", source, .. options, file]);
            return file;
        }
        var video = Create("original.mp4", "testsrc2=s=320x180:r=24:d=2", "-an", "-c:v", "libx264");
        var lower = Create("lower.mp4", "testsrc2=s=160x90:r=24:d=2", "-an", "-c:v", "libx264");
        var audio = Create("original.m4a", "sine=f=440:d=2", "-vn", "-c:a", "aac", "-b:a", "128k");
        var fixture = Path.Combine(work, "fixture.json");
        var proxy = Path.Combine(work, "Proxy");
        MakeProxy(proxy, "yt-dlp");
        var importer = new YouTubeImporter(Path.Combine(work, "Local media"), proxy);
        var environment = Environment.GetEnvironmentVariable("PATH");
        Environment.SetEnvironmentVariable("PATH", string.Join(Path.PathSeparator, Path.GetDirectoryName(paths.FFmpeg),
            Path.GetDirectoryName(paths.Deno), environment));
        Environment.SetEnvironmentVariable("FRAME_TEST_FIXTURE", fixture);
        Environment.SetEnvironmentVariable("FRAME_TEST_DOWNLOADER", paths.Downloader);
        try
        {
            object Track(string file, string id, int width, int height) => new
            {
                format_id = id, width, height, url = new Uri(file).AbsoluteUri, filesize = new FileInfo(file).Length,
                ext = "mp4", acodec = "none", vcodec = "avc1", fps = 24
            };
            var metadata = new
            {
                id = Id, title = Title, live_status = "not_live", extractor = "youtube", extractor_key = "Youtube",
                duration = 2, webpage_url = YouTubeImporter.CanonicalUrl(Id),
                formats = new[]
                {
                    Track(video, "137", 320, 180), Track(lower, "134", 160, 90),
                    new { format_id = "140", url = new Uri(audio).AbsoluteUri, filesize = new FileInfo(audio).Length,
                        ext = "m4a", acodec = "aac", vcodec = "none" }
                }
            };
            File.WriteAllText(fixture, JsonSerializer.Serialize(metadata));
            var reports = new Reports();
            var movie = await importer.ImportAsync(Id, reports);
            reports.Verify();
            Check(movie.Title == Title && movie.Id == Id && !movie.FromCache, "real metadata");
            string Hash(string file, string stream) => Run(paths.FFmpeg, "-v", "error", "-i", file, "-map", stream,
                "-c", "copy", "-f", "streamhash", "-hash", "sha256", "-");
            Check(Hash(video, "0:v") == Hash(movie.FilePath, "0:v"), "highest resolution and identical video stream");
            Check(Hash(audio, "0:a") == Hash(movie.FilePath, "0:a"), "identical audio stream");
            Check((await importer.ImportAsync(Id)).FromCache, "real cache hit");
            var combined = Path.Combine(work, "combined.mp4");
            Run(paths.FFmpeg, "-v", "error", "-i", video, "-i", audio, "-c", "copy", combined);
            var archiveId = "R" + Id[1..];
            File.WriteAllText(fixture, JsonSerializer.Serialize(metadata with
            {
                id = archiveId, live_status = "was_live", webpage_url = YouTubeImporter.CanonicalUrl(archiveId),
                formats = [
                    new { format_id = "18", url = new Uri(combined).AbsoluteUri, filesize = new FileInfo(combined).Length,
                        ext = "mp4", width = 320, height = 180, acodec = "aac", vcodec = "avc1", fps = 24 }
                ]
            }));
            var archive = await importer.ImportAsync("https://youtube.com/live/" + archiveId);
            Check(archive.Id == archiveId && !archive.FromCache, "archived stream with a single combined source");
            Check(Hash(combined, "0:v") == Hash(archive.FilePath, "0:v"), "combined video preserved");
            Check(Hash(combined, "0:a") == Hash(archive.FilePath, "0:a"), "combined audio preserved");
            foreach (var live in new[] { "is_live", "is_upcoming", "post_live" })
            {
                var unavailable = "Z" + Id[1..];
                File.WriteAllText(fixture, JsonSerializer.Serialize(metadata with { id = unavailable, live_status = live }));
                await ThrowsAsync<InvalidDataException>(() => importer.ImportAsync(unavailable));
            }
        }
        finally
        {
            Environment.SetEnvironmentVariable("FRAME_TEST_FIXTURE", null);
            Environment.SetEnvironmentVariable("FRAME_TEST_DOWNLOADER", null);
            Environment.SetEnvironmentVariable("PATH", environment);
        }
    }
}

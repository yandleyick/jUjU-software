using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;

namespace Frame.Together;

public sealed partial class YouTubeImporter
{
    internal static string[] DownloadArguments(string id, YouTubeTools.Paths tools) =>
    [
        "--ignore-config", "--no-plugin-dirs", "--no-remote-components", "--no-update",
        "--no-cache-dir", "--no-cookies", "--no-geo-bypass", "--no-playlist",
        "--use-extractors", "youtube", "--no-js-runtimes", "--js-runtimes", "deno:" + tools.Deno,
        "--ffmpeg-location", tools.FFmpeg, "--socket-timeout", "20", "--retries", "3",
        "--fragment-retries", "3", "--abort-on-unavailable-fragments",
        "--match-filters", "id = " + id + " & live_status ~= ^(not_live|was_live)$",
        // Separate original streams first. A combined A/V rendition is the fallback.
        "--format", "bv+ba/b", "--format-sort", "res,fps,hdr:12,lang,quality,channels,vcodec,acodec,br",
        "--merge-output-format", "mkv", "--remux-video", "mkv", "--output", "video.%(ext)s",
        "--encoding", "UTF-8", "--color", "never", "--no-simulate", "--newline", "--progress",
        "--progress-delta", "0.3",
        "--print", "before_dl:PLAN:%(.{format_id,width,height})j",
        "--progress-template", "download:DATA:%(info.format_id)s|%(progress.downloaded_bytes)s|%(progress.total_bytes)s|%(progress.speed)s|%(progress.status)s|%(progress.fragment_index)s|%(progress.fragment_count)s",
        "--print", "post_process:MUX:%(id)s",
        "--print", "after_move:DONE:%(.{id,title,live_status})j",
        "--", CanonicalUrl(id)
    ];

    private static async Task<string> DownloadAsync(string id, string directory, YouTubeTools.Paths tools,
        IProgress<YouTubeProgress>? progress, CancellationToken ct)
    {
        progress?.Report(new("Checking available video and audio", null));
        var status = new DownloadStatus(id, progress);
        string? error = null;
        var exit = await RunAsync(tools.Downloader, DownloadArguments(id, tools), directory, status.Output,
            line => error = ExplainError(line) ?? error, TimeSpan.FromMinutes(15), ct).ConfigureAwait(false);
        if (exit != 0)
            throw new InvalidOperationException(error ?? "YouTube import failed. Check your connection and available space, or repair the YouTube tools.");
        return status.Title ?? throw new InvalidDataException("Choose a single available video. Live and upcoming streams cannot be imported.");
    }

    // Never surface raw downloader diagnostics. They can contain signed URLs, local paths or account instructions.
    internal static string? ExplainError(string line)
    {
        var text = line.ToLowerInvariant();
        if (text.Contains("sign in") || text.Contains("private video") || text.Contains("members-only") ||
            text.Contains("age-restricted") || text.Contains("requires payment"))
            return "YouTube requires sign-in or additional access for this video. Choose a video available without an account.";
        if (text.Contains("no space left") || text.Contains("disk full") || text.Contains("not enough space"))
            return "There is not enough disk space to import and merge the video. Free some space and try again.";
        if (text.Contains("not available in your country") || text.Contains("geo-restricted"))
            return "This video is unavailable in your region.";
        if (text.Contains("video unavailable") || text.Contains("video has been removed") || text.Contains("drm protected"))
            return "YouTube did not make this video available for import.";
        if (text.Contains("http error 429") || text.Contains("rate-limit"))
            return "YouTube has temporarily limited requests. Try again later.";
        if (text.Contains("timed out") || text.Contains("network is unreachable") || text.Contains("getaddrinfo failed"))
            return "Could not reach YouTube. Check your connection and try again.";
        if (text.Contains("requested format is not available") || text.Contains("no video formats") ||
            text.Contains("challenge solving failed") || text.Contains("no such option") || text.Contains("ffmpeg not found"))
            return "No usable video and audio pair was available. Repair the YouTube tools or try another video.";
        return null;
    }

    private sealed class DownloadStatus(string id, IProgress<YouTubeProgress>? progress)
    {
        private double _fraction;
        private bool _separate;
        private string _video = "";
        private string _resolution = "";
        public string? Title { get; private set; }

        public void Output(string line)
        {
            if (line.Length > 16384) return;
            if (line == "MUX:" + id) { progress?.Report(new("Combining video and audio", .95)); return; }
            if (line.StartsWith("DATA:", StringComparison.Ordinal)) { Data(line[5..]); return; }
            if (!line.StartsWith("PLAN:", StringComparison.Ordinal) && !line.StartsWith("DONE:", StringComparison.Ordinal)) return;
            try
            {
                using var document = JsonDocument.Parse(line[5..]);
                var root = document.RootElement;
                if (line.StartsWith("PLAN:", StringComparison.Ordinal))
                {
                    var formats = (root.GetProperty("format_id").GetString() ?? "").Split('+');
                    _video = formats[0];
                    _separate = formats.Length > 1;
                    if (root.TryGetProperty("height", out var height) && height.TryGetInt32(out var h) && h > 0)
                        _resolution = root.TryGetProperty("width", out var width) && width.TryGetInt32(out var w) && w > 0
                            ? $"{w} × {h} " : $"{h}p ";
                    progress?.Report(new($"Downloading {_resolution}video", 0));
                }
                else if (root.GetProperty("id").GetString() == id &&
                         root.GetProperty("live_status").GetString() is "not_live" or "was_live" &&
                         root.GetProperty("title").GetString() is { Length: > 0 and <= 1024 } title)
                {
                    var clean = new string(title.Where(c => !char.IsControl(c)).ToArray()).Trim();
                    if (clean.Length > 0) Title = clean;
                }
            }
            catch (Exception e) when (e is JsonException or KeyNotFoundException or InvalidOperationException)
            {
                // A malformed or missing DONE record never authorizes a cache write.
            }
        }

        private void Data(string line)
        {
            if (line.Split('|') is not [var format, var downloaded, var total, var speed, var state, var index, var count]) return;
            var audio = _separate && format != _video;
            var track = audio ? "audio" : _resolution + "video";
            var message = $"Downloading {track}";
            if (double.TryParse(speed, NumberStyles.Float, CultureInfo.InvariantCulture, out var rate) && rate > 0 && double.IsFinite(rate))
                message += rate >= 1048576 ? $" · {rate / 1048576:F1} MiB/s" : $" · {rate / 1024:F0} KiB/s";
            // YouTube can report an aggregate estimate that includes only one of the requested tracks.
            // Follow actual per-stream bytes or fragment counts and reserve room for audio and remuxing.
            static double? Ratio(string part, string whole) =>
                long.TryParse(part, NumberStyles.None, CultureInfo.InvariantCulture, out var n) &&
                long.TryParse(whole, NumberStyles.None, CultureInfo.InvariantCulture, out var d) && d > 0
                    ? Math.Min((double)n / d, 1) : null;
            var ratio = state == "finished" ? 1 : Ratio(downloaded, total) ?? Ratio(index, count);
            if (ratio.HasValue)
            {
                var start = audio ? .85 : 0;
                var end = _separate && !audio ? .85 : .94;
                _fraction = Math.Max(_fraction, start + (end - start) * ratio.Value);
            }
            progress?.Report(new(message, _fraction > 0 ? _fraction : null));
        }
    }

    private static async Task VerifyMediaAsync(string directory, YouTubeTools.Paths tools, CancellationToken ct)
    {
        bool audio = false, video = false, duration = false;
        var exit = await RunAsync(tools.FFprobe,
            ["-v", "error", "-protocol_whitelist", "file", "-f", "matroska", "-show_entries",
             "stream=codec_type:format=duration", "-of", "csv=p=0", "-i", Movie], directory, line =>
            {
                audio |= line == "audio";
                video |= line == "video";
                duration |= double.TryParse(line, NumberStyles.Float, CultureInfo.InvariantCulture, out var value)
                    && double.IsFinite(value) && value > 0;
            }, _ => { }, TimeSpan.FromMinutes(1), ct).ConfigureAwait(false);
        if (exit != 0 || !audio || !video || !duration)
            throw new InvalidDataException("The imported file is missing playable video, audio or duration. Try importing it again.");
    }

    private static async Task<int> RunAsync(string program, string[] arguments, string directory,
        Action<string> output, Action<string> error, TimeSpan idleLimit, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        var start = new ProcessStartInfo(program)
        {
            WorkingDirectory = directory, UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
        };
        foreach (var argument in arguments) start.ArgumentList.Add(argument);
        start.Environment["YTDLP_NO_PLUGINS"] = "1";
        start.Environment["DENO_NO_UPDATE_CHECK"] = "1";
        using var process = new Process { StartInfo = start };
        try { process.Start(); }
        catch (Win32Exception e)
        {
            throw new InvalidOperationException($"Could not run {Path.GetFileName(program)}. Check permissions or repair the YouTube tools.", e);
        }
        process.StandardInput.Close();
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(ct);
        timeout.CancelAfter(idleLimit);
        async Task ReadAsync(StreamReader reader, Action<string> onLine)
        {
            while (await reader.ReadLineAsync(timeout.Token).ConfigureAwait(false) is { } line)
            {
                timeout.CancelAfter(idleLimit);
                onLine(line);
            }
        }

        var done = Task.WhenAll(ReadAsync(process.StandardOutput, output), ReadAsync(process.StandardError, error),
            process.WaitForExitAsync());
        try
        {
            await done.WaitAsync(timeout.Token).ConfigureAwait(false);
            ct.ThrowIfCancellationRequested();
            return process.ExitCode;
        }
        catch
        {
            try { if (!process.HasExited) process.Kill(entireProcessTree: true); }
            catch (Exception e) when (e is Win32Exception or InvalidOperationException or AggregateException) { }
            try { await done.WaitAsync(TimeSpan.FromSeconds(5)).ConfigureAwait(false); } catch { }
            ct.ThrowIfCancellationRequested();
            if (timeout.IsCancellationRequested)
                throw new TimeoutException("YouTube import stopped responding. Check your connection and try again.");
            throw;
        }
    }
}

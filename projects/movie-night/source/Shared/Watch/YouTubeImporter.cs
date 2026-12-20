using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;

namespace Frame.Together;

public sealed record YouTubeProgress(string Message, double? Fraction);
public sealed record YouTubeVideo(string Id, string Title, string FilePath, bool FromCache);

/// <summary>Imports one user-selected video. No setup, account access, or network work on construction.</summary>
public sealed partial class YouTubeImporter
{
    private readonly string _cache;
    private readonly YouTubeTools _tools;
    private const string Movie = "video.mkv";
    private const string Metadata = "metadata.json";
    private sealed record Entry(string Id, string Title, long Length, long ModifiedUtc);

    public YouTubeImporter(string cacheDirectory, string? toolsDirectory = null)
    {
        _cache = Path.GetFullPath(cacheDirectory);
        _tools = new YouTubeTools(toolsDirectory);
    }

    public string[] MissingTools() => _tools.Missing();

    /// <summary>Call only from an explicit setup action. Existing tools can remain on PATH.</summary>
    public Task InstallMissingToolsAsync(IProgress<YouTubeProgress>? progress = null, CancellationToken cancellationToken = default) =>
        _tools.InstallAsync(false, progress, cancellationToken);

    /// <summary>Install or repair pinned private copies, leaving the system's installations unchanged.</summary>
    public Task InstallToolsAsync(IProgress<YouTubeProgress>? progress = null, CancellationToken cancellationToken = default) =>
        _tools.InstallAsync(true, progress, cancellationToken);

    private static bool ValidId(string? s) =>
        s is { Length: 11 } && s.All(c => char.IsAsciiLetterOrDigit(c) || c is '-' or '_');

    public static string CanonicalUrl(string id) => ValidId(id)
        ? "https://www.youtube.com/watch?v=" + id
        : throw new ArgumentException("Expected an 11-character YouTube video ID.", nameof(id));

    // Only the ID crosses this boundary. Never give a pasted URL, playlist, search, or options to a child.
    public static bool TryGetId(string? input, out string id)
    {
        id = "";
        if (input is null || input.Length > 4096) return false;
        var text = input.Trim();
        if (ValidId(text)) { id = text; return true; }
        if (text.Any(c => char.IsControl(c) || char.IsWhiteSpace(c) || c == '\\')) return false;

        if (text.StartsWith("https://", StringComparison.OrdinalIgnoreCase)) text = text[8..];
        else if (text.StartsWith("http://", StringComparison.OrdinalIgnoreCase)) text = text[7..];
        var slash = text.IndexOf('/');
        if (slash < 1 || !text[..slash].All(char.IsAscii)) return false;
        var host = text[..slash].ToLowerInvariant();
        var shortLink = host is "youtu.be" or "www.youtu.be";
        var embedOnly = host is "youtube-nocookie.com" or "www.youtube-nocookie.com";
        if (!shortLink && !embedOnly &&
            host is not ("youtube.com" or "www.youtube.com" or "m.youtube.com" or "music.youtube.com")) return false;

        var resource = text[(slash + 1)..].Split('#', 2)[0].Split('?', 2);
        var path = resource[0];
        if (path.EndsWith('/')) path = path[..^1];
        string? queryId = null;
        if (resource.Length == 2)
        {
            foreach (var field in resource[1].Split('&'))
            {
                var pair = field.Split('=', 2);
                if (Uri.UnescapeDataString(pair[0]) != "v") continue;
                if (queryId != null || pair.Length != 2) return false;
                queryId = Uri.UnescapeDataString(pair[1]);
            }
        }
        string? candidate;
        if (shortLink) candidate = path;
        else if (path == "watch" && !embedOnly) candidate = queryId;
        else if (path.Split('/') is [var type, var key] &&
                 (type == "embed" || !embedOnly && type is "shorts" or "v" or "live")) candidate = key;
        else return false;
        if (!ValidId(candidate) || queryId != null && queryId != candidate) return false;
        id = candidate!;
        return true;
    }

    public async Task<YouTubeVideo> ImportAsync(string input, IProgress<YouTubeProgress>? progress = null,
        CancellationToken cancellationToken = default)
    {
        cancellationToken.ThrowIfCancellationRequested();
        if (!TryGetId(input, out var id))
            throw new ArgumentException("Paste a link to one YouTube video or its 11-character ID.");
        // Both common target filesystems fold case. The YouTube ID does not.
        var key = Convert.ToHexString(Encoding.ASCII.GetBytes(id));
        var destination = Path.Combine(_cache, key);
        var movie = Path.Combine(destination, Movie);
        var metadata = Path.Combine(destination, Metadata);
        async Task<YouTubeVideo?> CachedAsync()
        {
            if (!Directory.Exists(destination)) return null;
            if (IsLink(destination)) throw new IOException("The YouTube cache folder must be a regular directory.");
            var cached = await ReadEntryAsync(metadata, movie, id, cancellationToken).ConfigureAwait(false);
            if (cached == null) return null;
            cancellationToken.ThrowIfCancellationRequested();
            progress?.Report(new("Ready from your library", 1));
            return new(id, cached.Title, movie, true);
        }
        // Play an existing movie offline, including from a read-only library. Recheck after waiting for a writer.
        if (await CachedAsync().ConfigureAwait(false) is { } existing) return existing;
        var work = Directory.CreateDirectory(Path.Combine(_cache, ".imports"));
        if (IsLink(work.FullName)) throw new IOException("The YouTube work folder must be a regular directory.");
        if (OperatingSystem.IsWindows() && !work.Attributes.HasFlag(FileAttributes.Hidden))
            work.Attributes |= FileAttributes.Hidden;
        using var lease = await AcquireAsync(work.FullName, key, cancellationToken).ConfigureAwait(false);
        if (await CachedAsync().ConfigureAwait(false) is { } completed) return completed;

        progress?.Report(new("Checking YouTube tools", null));
        var tools = await _tools.ResolveAsync(cancellationToken).ConfigureAwait(false);
        using var stage = new StagingFolder(work.FullName);
        var source = Path.Combine(stage.Path, Movie);
        var title = await DownloadAsync(id, stage.Path, tools, progress, cancellationToken).ConfigureAwait(false);
        cancellationToken.ThrowIfCancellationRequested();
        if (!File.Exists(source) || IsLink(source))
            throw new InvalidDataException("YouTube did not produce a complete movie file.");
        progress?.Report(new("Checking video and audio", .98));
        await VerifyMediaAsync(stage.Path, tools, cancellationToken).ConfigureAwait(false);
        var info = new FileInfo(source);
        var entry = new Entry(id, title, info.Length, info.LastWriteTimeUtc.Ticks);
        var ready = Directory.CreateDirectory(Path.Combine(stage.Path, "ready")).FullName;
        var sidecar = Path.Combine(ready, Metadata);
        await File.WriteAllTextAsync(sidecar, JsonSerializer.Serialize(entry), cancellationToken).ConfigureAwait(false);
        cancellationToken.ThrowIfCancellationRequested();
        if (!Directory.Exists(destination))
        {
            // Publish only the validated video and sidecar, together in a single same-volume rename.
            File.Move(source, Path.Combine(ready, Movie));
            Directory.Move(ready, destination);
        }
        else
        {
            // Repair an incomplete entry in place, preserving any unrelated files added to this folder.
            if (IsLink(destination)) throw new IOException("The YouTube cache directory changed during import.");
            File.Move(source, movie, true);
            File.Move(sidecar, metadata, true);
        }
        progress?.Report(new("Ready to play", 1));
        return new(id, title, movie, false);
    }

    private static async Task<Entry?> ReadEntryAsync(string metadata, string movie, string id, CancellationToken ct)
    {
        try
        {
            var file = new FileInfo(movie);
            var json = new FileInfo(metadata);
            if (!file.Exists || !json.Exists || IsLink(movie) || IsLink(metadata) || json.Length > 16384) return null;
            var value = JsonSerializer.Deserialize<Entry>(await File.ReadAllTextAsync(metadata, ct).ConfigureAwait(false));
            if (value?.Id != id || string.IsNullOrWhiteSpace(value.Title) || value.Title.Length > 1024 ||
                value.Length < 1 || value.Length != file.Length || value.ModifiedUtc != file.LastWriteTimeUtc.Ticks)
                return null;
            return value;
        }
        catch (JsonException) { return null; }
        catch (FileNotFoundException) { return null; }
    }

    private static bool IsLink(string path) => File.GetAttributes(path).HasFlag(FileAttributes.ReparsePoint);

    // A stable zero-byte lock file also serializes a second window/process using the same library.
    internal static async Task<FileStream> AcquireAsync(string directory, string key, CancellationToken ct)
    {
        var path = Path.Combine(directory, "." + key + ".lock");
        while (true)
        {
            ct.ThrowIfCancellationRequested();
            try { return new FileStream(path, FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None); }
            catch (IOException e) when ((e.HResult & 0xffff) is 32 or 33 or 11 or 35)
            {
                await Task.Delay(200, ct).ConfigureAwait(false);
            }
        }
    }

    internal sealed class StagingFolder : IDisposable
    {
        private readonly DirectoryInfo _folder;
        public string Path => _folder.FullName;

        public StagingFolder(string parent)
        {
            _folder = Directory.CreateDirectory(System.IO.Path.Combine(parent, ".import-" + Guid.NewGuid().ToString("N")));
        }

        public void Dispose()
        {
            try { _folder.Delete(recursive: true); }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }
    }
}

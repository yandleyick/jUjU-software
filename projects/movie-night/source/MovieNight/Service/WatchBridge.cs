using System.Text.Json;
using Frame.App.Services;
using Frame.Together;

namespace MovieNight;

// Only the Objective-C host can register a local file or sample the player.
// The web panel gets a separate action namespace and no local paths.
internal sealed class WatchBridge(string support, string movies, AppStore store) : IAsyncDisposable
{
    private readonly WatchHub _hub = new(support, movies);
    private string _session = "";

    public WatchBadge Badge => _hub.Badge;

    public WatchBadge Media(JsonElement p)
    {
        string session = Text(p, "session");
        if (session.Length == 0)
        {
            _session = "";
            _hub.SetMedia(null);
            return Badge;
        }
        if (!Guid.TryParse(session, out _)) throw new ArgumentException("Invalid playback session.");
        string id = Text(p, "id");
        var item = id == "" ? null : store.LoadLibrary().FirstOrDefault(x => x.Id == id)
            ?? throw new ArgumentException("This video is no longer in the library.");
        string path = item?.MediaPath ?? Text(p, "path");
        if (!Path.IsPathFullyQualified(path) || !File.Exists(path))
            throw new ArgumentException("Choose a local movie file to watch together.");
        string? sourceId = item?.Movie.Id is string movie && movie.StartsWith("yt:", StringComparison.Ordinal)
            && VideoId(movie[3..]) ? movie[3..] : null;
        _hub.SetMedia(path, item?.Movie.Title ?? Path.GetFileNameWithoutExtension(path), sourceId);
        _session = session;
        return Badge;
    }

    public WatchTick Tick(JsonElement p)
    {
        if (_session.Length == 0 || Text(p, "session") != _session)
            throw new ArgumentException("That movie is no longer playing.");
        double duration = Number(p, "duration");
        double position = Math.Min(Number(p, "position"), duration);
        bool paused = p.GetProperty("paused").GetBoolean();
        bool ready = p.GetProperty("ready").GetBoolean() && duration > 0;
        return _hub.Tick(position, duration, paused, ready);
    }

    public async Task<object> ActionAsync(JsonElement p)
    {
        string action = Text(p, "action");
        if (action.Length is 0 or > 64 || p.GetRawText().Length > 256 * 1024 ||
            !p.TryGetProperty("args", out var args) || args.ValueKind != JsonValueKind.Object)
            throw new ArgumentException("Invalid movie night action.");
        object response = await _hub.HandleAsync(action, args);
        // Wrap ordinary action data. Only the hub's typed native results can
        // ask the host to launch a browser or open a media file.
        if (response is OpenExternal link)
        {
            if (!Uri.TryCreate(link.Url, UriKind.Absolute, out var uri) || uri.Scheme != Uri.UriSchemeHttps ||
                uri.Host != "discord.com" || !uri.IsDefaultPort || uri.UserInfo.Length != 0)
                throw new InvalidOperationException("The Discord link could not be verified.");
            return new { kind = "discord", url = uri.AbsoluteUri };
        }
        if (response is ImportedVideo video)
        {
            string path = Path.GetFullPath(video.FilePath);
            string relative = Path.GetRelativePath(movies, path);
            if (!VideoId(video.Id) || !File.Exists(path) || Path.IsPathRooted(relative) ||
                relative.StartsWith(".." + Path.DirectorySeparatorChar, StringComparison.Ordinal) ||
                Path.GetExtension(path).ToLowerInvariant() is not (".mp4" or ".m4v" or ".mov" or ".webm" or ".mkv" or ".avi" or ".ts" or ".m2ts"))
                throw new InvalidOperationException("The imported video could not be verified.");
            var item = store.ImportVideo(path, video.Title, video.Id);
            return new { kind = "imported", id = item.Id };
        }
        return new { kind = "result", value = response };
    }

    public ValueTask DisposeAsync() => _hub.DisposeAsync();

    private static bool VideoId(string id) => id.Length == 11 && id.All(c => char.IsAsciiLetterOrDigit(c) || c is '-' or '_');
    private static string Text(JsonElement p, string name) =>
        p.ValueKind == JsonValueKind.Object && p.TryGetProperty(name, out var node) && node.ValueKind == JsonValueKind.String
            ? node.GetString() ?? "" : "";
    private static double Number(JsonElement p, string name) =>
        p.TryGetProperty(name, out var node) && node.ValueKind == JsonValueKind.Number &&
        node.TryGetDouble(out double n) && double.IsFinite(n) && n >= 0 ? n : throw new ArgumentException("Invalid movie time.");
}

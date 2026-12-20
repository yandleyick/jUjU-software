namespace Frame.Core;

public sealed record Movie
{
    public string Id { get; init; } = Guid.NewGuid().ToString("N");
    public string Title { get; init; } = "";
    public int Year { get; init; }
    public string? ImdbId { get; init; }
    public string OriginalLanguage { get; init; } = "";
    public string PosterUrl { get; init; } = "";
    public string Overview { get; init; } = "";
    public List<string> AlternativeTitles { get; init; } = [];
    public string Identity => !string.IsNullOrWhiteSpace(ImdbId) ? ImdbId : $"{Title.Trim().ToLowerInvariant()}|{Year}";
    [System.Text.Json.Serialization.JsonIgnore]
    public string? YouTubeId => Id is { Length: 14 } && Id.StartsWith("yt:", StringComparison.Ordinal)
        && Id.AsSpan(3).IndexOfAnyExcept("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_") < 0
        ? Id[3..] : null;
    [System.Text.Json.Serialization.JsonIgnore]
    public bool IsYouTube => YouTubeId is not null;
}

public enum ReleaseSource { Unknown, WebRip, WebDl, BluRay, Remux }
public sealed record ReleaseCandidate
{
    public string Id { get; init; } = "";
    public string Title { get; init; } = "";
    public string PageUrl { get; init; } = "";
    public string? ImdbId { get; init; }
    public int Year { get; init; }
    public int Resolution { get; init; }
    public ReleaseSource Source { get; init; }
    public double VideoBitrate { get; init; }
    public int Seeders { get; init; }
    public long SizeBytes { get; init; }
    public bool HasOriginalAudio { get; init; }
    public List<string> AudioLanguages { get; init; } = [];
    public bool HasEnglishSubtitles { get; init; }
    public bool ForcedSubtitlesOnly { get; init; }
    public bool IsUnsupported { get; init; }
    public string MagnetUri { get; init; } = "";
    public string TorrentUrl { get; init; } = "";
}

public enum DownloadStatus { Finding, Queued, Downloading, Paused, Finishing, Done, Error, Cancelled }
public sealed class DownloadJob
{
    public string Id { get; set; } = Guid.NewGuid().ToString("N");
    public Movie Movie { get; set; } = new();
    public string TorrentHash { get; set; } = "";
    public string SavePath { get; set; } = "";
    public DownloadStatus Status { get; set; } = DownloadStatus.Queued;
    public double Progress { get; set; }
    public long DownloadSpeed { get; set; }
    public long RemainingBytes { get; set; }
    public long EtaSeconds { get; set; }
    public string MediaPath { get; set; } = "";
    public string Message { get; set; } = "";
    public bool CompletionHandled { get; set; }
    public bool FilesSelected { get; set; }
    public List<int> SelectedFileIndexes { get; set; } = [];
    public DateTimeOffset CreatedAt { get; set; } = DateTimeOffset.UtcNow;
}

public sealed class LibraryItem
{
    public string Id { get; set; } = Guid.NewGuid().ToString("N");
    public Movie Movie { get; set; } = new();
    public string MediaPath { get; set; } = "";
    public double PositionSeconds { get; set; }
    public double DurationSeconds { get; set; }
    public DateTimeOffset AddedAt { get; set; } = DateTimeOffset.UtcNow;
    [System.Text.Json.Serialization.JsonIgnore]
    public double ResumeProgress => DurationSeconds > 0 && PositionSeconds >= 2 && PositionSeconds < DurationSeconds - 10
        ? Math.Clamp(PositionSeconds / DurationSeconds, 0, 1) : 0;
}

public sealed record TorrentSnapshot(string Hash, string State, double Progress, long DownloadSpeed, long RemainingBytes, long EtaSeconds, string ContentPath, bool IsComplete, bool IsStopped);
public sealed record TorrentFile(int Index, string Name, long Size, double Progress);
public sealed record TorrentDescriptor(byte[]? Bytes, string? MagnetUri, string Name);
public interface IDownloadEngine : IAsyncDisposable
{
    Task StartAsync(CancellationToken ct = default);
    Task<string> AddAsync(TorrentDescriptor descriptor, string savePath, CancellationToken ct = default);
    Task<IReadOnlyList<TorrentSnapshot>> GetSnapshotsAsync(CancellationToken ct = default);
    Task<IReadOnlyList<TorrentFile>> GetFilesAsync(string hash, CancellationToken ct = default);
    Task SelectFilesAsync(string hash, IReadOnlyList<int> indexes, CancellationToken ct = default);
    Task ResumeAsync(string hash, CancellationToken ct = default);
    Task StopAsync(string hash, CancellationToken ct = default);
    Task RemoveAsync(string hash, bool deleteFiles, CancellationToken ct = default);
    Task ShutdownAsync(CancellationToken ct = default);
}

public interface ISourceBrowser
{
    Task<string> GetHtmlAsync(Uri uri, CancellationToken ct = default);
    Task<byte[]> GetBytesAsync(Uri uri, CancellationToken ct = default);
}
public interface IReleaseProvider
{
    Task<IReadOnlyList<ReleaseCandidate>> SearchAsync(Movie movie, CancellationToken ct = default);
    Task<TorrentDescriptor> ResolveAsync(ReleaseCandidate release, CancellationToken ct = default);
}
public class SourceSignInException(string message = "Sign in to continue.") : Exception(message);
public class SourceUnavailableException(string message = "This source is unavailable. Try again shortly.") : Exception(message);

public interface IAppRepository
{
    IReadOnlyList<DownloadJob> LoadJobs();
    void SaveJob(DownloadJob job);
    IReadOnlyList<LibraryItem> LoadLibrary();
    void SaveLibraryItem(LibraryItem item);
    void RemoveLibraryItem(string id);
}

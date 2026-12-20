using System.Collections.Concurrent;
using System.Text.RegularExpressions;

namespace Frame.Core;

public sealed class DownloadCoordinator
{
    private readonly IDownloadEngine _engine;
    private readonly IReleaseProvider _source;
    private readonly IAppRepository _store;
    private readonly Func<string, long> _freeSpace;
    private readonly SemaphoreSlim _beginGate = new(1, 1);
    private readonly SemaphoreSlim _transfers = new(1, 1);
    private readonly ConcurrentDictionary<string, int> _cancelRequests = new();
    private readonly Dictionary<string, int> _missingPolls = new();
    public List<DownloadJob> Jobs { get; }
    public event EventHandler? Changed;
    public event Action<LibraryItem>? MovieReady;

    public DownloadCoordinator(IDownloadEngine engine, IReleaseProvider source, IAppRepository store, Func<string, long>? freeSpace = null)
    {
        _engine = engine;
        _source = source;
        _store = store;
        _freeSpace = freeSpace ?? (path => new DriveInfo(Path.GetPathRoot(Path.GetFullPath(path))!).AvailableFreeSpace);
        Jobs = store.LoadJobs().ToList();
        foreach (var job in Jobs.Where(x => x.Status == DownloadStatus.Finding))
            SetStatus(job, DownloadStatus.Error, "Search was interrupted. Try again.");
    }

    private void Save(DownloadJob job)
    {
        _store.SaveJob(job);
        Changed?.Invoke(this, EventArgs.Empty);
    }

    private void SetStatus(DownloadJob job, DownloadStatus status, string message)
    {
        job.Status = status;
        job.Message = message;
        if (status is DownloadStatus.Paused or DownloadStatus.Error or DownloadStatus.Done or DownloadStatus.Cancelled)
            job.DownloadSpeed = 0;
        Save(job);
    }

    public async Task<DownloadJob> BeginAsync(Movie movie, string downloadFolder, CancellationToken ct = default)
    {
        if (string.IsNullOrWhiteSpace(movie.Title) || movie.Year is < 1888 or > 2200)
            throw new InvalidOperationException("Choose a movie and its release year.");
        string folder = Path.GetFullPath(downloadFolder);
        await _beginGate.WaitAsync(ct);
        DownloadJob? job = null;
        bool ownsTransfers = false;
        try
        {
            await _transfers.WaitAsync(ct);
            ownsTransfers = true;
            var existing = Jobs.FirstOrDefault(x => x.Movie.Identity == movie.Identity && x.Status is not (DownloadStatus.Cancelled or DownloadStatus.Error));
            if (existing is not null) return existing;
            job = Jobs.LastOrDefault(x => x.Movie.Identity == movie.Identity && x.Status == DownloadStatus.Error);
            if (job is null)
            {
                job = new DownloadJob { Movie = movie };
                Jobs.Add(job);
            }
            else if (job.TorrentHash.Length > 0)
            {
                await _engine.StartAsync(ct);
                await DetachAsync(job);
            }
            job.Movie = movie;
            job.SavePath = Path.Combine(folder, SafeName(movie.Title) + " (" + movie.Year + ") " + job.Id[..8]);
            job.FilesSelected = false;
            job.SelectedFileIndexes.Clear();
            job.MediaPath = "";
            job.Progress = 0;
            job.RemainingBytes = 0;
            job.EtaSeconds = -1;
            job.CompletionHandled = false;
            SetStatus(job, DownloadStatus.Finding, "Finding the best version…");
            _transfers.Release();
            ownsTransfers = false;

            // The signed-in source can take time to respond. Other transfers must keep polling and stopping meanwhile.
            var releases = ReleaseRanking.Rank(movie, await _source.SearchAsync(movie, ct));
            if (releases.Count == 0) throw new SourceUnavailableException("No matching version found.");
            var release = releases[0];
            var descriptor = await _source.ResolveAsync(release, ct);

            await _transfers.WaitAsync(ct);
            ownsTransfers = true;
            EnsureSpace(job, release.SizeBytes);
            job.RemainingBytes = Math.Max(0, release.SizeBytes);
            await _engine.StartAsync(ct);
            string hash = await _engine.AddAsync(descriptor, job.SavePath, ct);
            if (string.IsNullOrWhiteSpace(hash)) throw new IOException("The download engine did not return a release identifier.");
            if (Jobs.Any(x => x != job && x.Status != DownloadStatus.Cancelled && SameHash(x.TorrentHash, hash)))
                throw new InvalidOperationException("This release already belongs to another download.");
            job.TorrentHash = hash;
            SetStatus(job, DownloadStatus.Queued, "Getting ready…");
            ct.ThrowIfCancellationRequested();
            await PrepareAsync(job, ct);
            return job;
        }
        catch (Exception ex)
        {
            if (job is not null)
            {
                if (!ownsTransfers)
                {
                    await _transfers.WaitAsync();
                    ownsTransfers = true;
                }
                await EndAttemptAsync(job, ex, ct.IsCancellationRequested);
            }
            throw;
        }
        finally
        {
            if (ownsTransfers) _transfers.Release();
            _beginGate.Release();
        }
    }

    private static bool SameHash(string a, string b) => a.Equals(b, StringComparison.OrdinalIgnoreCase);

    private async Task DetachAsync(DownloadJob job)
    {
        if (job.TorrentHash.Length == 0) return;
        await _engine.StopAsync(job.TorrentHash, CancellationToken.None);
        await _engine.RemoveAsync(job.TorrentHash, false, CancellationToken.None);
        job.TorrentHash = "";
        _missingPolls.Remove(job.Id);
    }

    private async Task EndAttemptAsync(DownloadJob job, Exception reason, bool cancelled)
    {
        if (job.Status == DownloadStatus.Cancelled) return;
        var message = reason is SourceSignInException or SourceUnavailableException or IOException or InvalidOperationException
            ? reason.Message : "Could not start this download. Try again.";
        try { await DetachAsync(job); }
        catch (Exception cleanup)
        {
            SetStatus(job, DownloadStatus.Error, "Could not stop the download. Reconnect and try again.");
            throw new IOException(job.Message, new AggregateException(reason, cleanup));
        }
        SetStatus(job, cancelled ? DownloadStatus.Cancelled : DownloadStatus.Error, cancelled ? "Cancelled" : message);
    }

    private void EnsureSpace(DownloadJob job, long bytes)
    {
        const long reserve = 5L * 1024 * 1024 * 1024;
        string? volume = Path.GetPathRoot(job.SavePath);
        decimal reserved = Jobs.Where(x => x != job && x.Status is DownloadStatus.Queued or DownloadStatus.Downloading or DownloadStatus.Paused or DownloadStatus.Finishing)
            .Where(x => string.Equals(Path.GetPathRoot(x.SavePath), volume, StringComparison.OrdinalIgnoreCase))
            .Sum(x => (decimal)Math.Max(0, x.RemainingBytes));
        if (_freeSpace(job.SavePath) < reserved + Math.Max(0, bytes) + reserve)
            throw new IOException("Not enough space. Choose another download folder.");
    }

    // Native .torrent adds are stopped; magnet adds have a metadata-received stop condition.
    private async Task<bool> PrepareAsync(DownloadJob job, CancellationToken ct)
    {
        var files = await _engine.GetFilesAsync(job.TorrentHash, ct);
        if (files.Count == 0) return false;
        var selected = SelectMovieFiles(files);
        var byIndex = files.ToDictionary(f => f.Index);
        foreach (var index in selected) SafePayloadPath(job.SavePath, byIndex[index].Name);
        var bytes = selected.Sum(i => (decimal)byIndex[i].Size);
        if (bytes > long.MaxValue) throw new IOException("This release is too large.");
        EnsureSpace(job, (long)bytes);
        job.MediaPath = SafePayloadPath(job.SavePath, byIndex[selected[0]].Name);
        await _engine.SelectFilesAsync(job.TorrentHash, selected, ct);
        job.FilesSelected = true;
        job.SelectedFileIndexes = selected.ToList();
        job.RemainingBytes = (long)bytes;
        Save(job);
        await _engine.ResumeAsync(job.TorrentHash, ct);
        SetStatus(job, DownloadStatus.Downloading, "");
        return true;
    }

    private static readonly HashSet<string> VideoExtensions = new(StringComparer.OrdinalIgnoreCase) { ".mkv", ".mp4", ".m4v" };
    private static readonly HashSet<string> SubtitleExtensions = new(StringComparer.OrdinalIgnoreCase) { ".srt", ".ass", ".ssa", ".vtt", ".sub", ".idx" };
    public static IReadOnlyList<int> SelectMovieFiles(IReadOnlyList<TorrentFile> files)
    {
        if (files.Any(f => f.Index < 0 || f.Size < 0) || files.Select(f => f.Index).Distinct().Count() != files.Count)
            throw new InvalidOperationException("This version contains an invalid file list.");
        var videos = files.Where(f => f.Size > 0 && VideoExtensions.Contains(Path.GetExtension(f.Name)) &&
            !Regex.IsMatch(f.Name, @"(?i)(^|[\W_])sample([\W_]|$)")).OrderByDescending(f => f.Size).ToList();
        if (videos.Count == 0 || videos.Count > 1 && videos[1].Size > videos[0].Size / 2)
            throw new InvalidOperationException("This version has no single movie file.");
        return new[] { videos[0].Index }.Concat(files.Where(f => SubtitleExtensions.Contains(Path.GetExtension(f.Name))).Select(f => f.Index)).ToArray();
    }

    public static string SafePayloadPath(string folder, string name)
    {
        const string message = "This version contains an invalid file path.";
        var pieces = name.Replace('\\', '/').Split('/');
        if (Path.IsPathRooted(name) || pieces.Any(p => p.Length == 0 || p.EndsWith('.') || p.EndsWith(' ') ||
            p.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0 || p.Contains(':') ||
            Regex.IsMatch(p, @"^(CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)", RegexOptions.IgnoreCase)))
            throw new InvalidOperationException(message);
        var path = Path.GetFullPath(folder);
        // Reject links in Frame's per-movie directory, including links left by an earlier transfer.
        RejectLink(path);
        foreach (var piece in pieces)
        {
            path = Path.Combine(path, piece);
            RejectLink(path);
        }
        return path;

        static void RejectLink(string path)
        {
            try { if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0) throw new InvalidOperationException(message); }
            catch (FileNotFoundException) { }
            catch (DirectoryNotFoundException) { }
        }
    }

    private static string SafeName(string name)
    {
        foreach (var ch in Path.GetInvalidFileNameChars()) name = name.Replace(ch, '_');
        name = name.Trim().TrimEnd('.');
        return name[..Math.Min(name.Length, 100)];
    }

    public async Task PollAsync(CancellationToken ct = default)
    {
        if (!await _transfers.WaitAsync(0, ct)) return;
        try
        {
            var tracked = Jobs.Where(x => x.TorrentHash.Length > 0 && x.Status != DownloadStatus.Cancelled).ToArray();
            if (tracked.Length == 0) return;
            await _engine.StartAsync(ct);
            var snapshots = await _engine.GetSnapshotsAsync(ct);
            Exception? firstFailure = null;
            foreach (var job in tracked)
            {
                ct.ThrowIfCancellationRequested();
                if (_cancelRequests.ContainsKey(job.Id)) continue;
                try { await PollJobAsync(job, snapshots.FirstOrDefault(x => SameHash(x.Hash, job.TorrentHash)), ct); }
                catch (Exception ex) when (!ct.IsCancellationRequested) { firstFailure ??= ex; }
            }
            if (firstFailure is not null) System.Runtime.ExceptionServices.ExceptionDispatchInfo.Capture(firstFailure).Throw();
        }
        finally { _transfers.Release(); }
    }

    private async Task PollJobAsync(DownloadJob job, TorrentSnapshot? snapshot, CancellationToken ct)
    {
        if (snapshot is null)
        {
            if (job.Status is DownloadStatus.Done or DownloadStatus.Error) return;
            // Native session restoration can briefly return an incomplete queue at startup.
            _missingPolls.TryGetValue(job.Id, out int count);
            if ((_missingPolls[job.Id] = count + 1) >= 3)
            {
                // Retain ownership so a late native restore can still be stopped and detached before a retry.
                _missingPolls.Remove(job.Id);
                SetStatus(job, DownloadStatus.Error, "The download is missing from the engine. Try again.");
            }
            return;
        }
        _missingPolls.Remove(job.Id);
        if (job.Status is DownloadStatus.Done or DownloadStatus.Error)
        {
            if (!snapshot.IsStopped) await _engine.StopAsync(job.TorrentHash, ct);
            return;
        }
        if (snapshot.State is "error" or "missingFiles")
        {
            await EndAttemptAsync(job, new IOException("Check the download folder and available space."), false);
            return;
        }
        if (job.Status == DownloadStatus.Paused && !(job.FilesSelected && IsComplete(snapshot)))
        {
            if (!snapshot.IsStopped) await _engine.StopAsync(job.TorrentHash, ct);
            return;
        }
        if (!job.FilesSelected)
        {
            try { await PrepareAsync(job, ct); }
            catch (Exception ex) when (!ct.IsCancellationRequested) { await EndAttemptAsync(job, ex, false); }
            return;
        }

        job.Progress = snapshot.Progress;
        job.DownloadSpeed = snapshot.DownloadSpeed;
        job.RemainingBytes = Math.Max(0, snapshot.RemainingBytes);
        job.EtaSeconds = snapshot.EtaSeconds;
        if (IsComplete(snapshot))
        {
            await FinishAsync(job, ct);
            return;
        }
        if (snapshot.IsStopped)
        {
            // File selection is persisted before native start. A crash or delayed start acknowledgement
            // can leave an explicitly active job stopped. Only restart a known partial download.
            if (snapshot.State == "stoppedDL" && !snapshot.IsComplete && snapshot.Progress < 1 && snapshot.RemainingBytes > 0)
            {
                await _engine.ResumeAsync(job.TorrentHash, ct);
                SetStatus(job, DownloadStatus.Queued, "Getting ready…");
            }
            else SetStatus(job, DownloadStatus.Finishing, "Finishing…");
        }
        else if (snapshot.State.Contains("queued", StringComparison.OrdinalIgnoreCase)) SetStatus(job, DownloadStatus.Queued, "Queued");
        else SetStatus(job, DownloadStatus.Downloading, snapshot.State.Contains("stalled", StringComparison.OrdinalIgnoreCase) ? "Waiting for a connection…" : "");
    }

    private static bool IsComplete(TorrentSnapshot s) => s.IsComplete && s.Progress == 1 && s.RemainingBytes == 0 &&
        s.State is "stoppedUP" or "pausedUP" or "queuedUP" or "uploading" or "stalledUP" or "forcedUP";

    private async Task FinishAsync(DownloadJob job, CancellationToken ct)
    {
        SetStatus(job, DownloadStatus.Finishing, "Finishing…");
        await _engine.StopAsync(job.TorrentHash, ct);
        var confirmed = (await _engine.GetSnapshotsAsync(ct)).FirstOrDefault(s => SameHash(s.Hash, job.TorrentHash));
        if (confirmed is not { IsStopped: true, State: "stoppedUP" or "pausedUP" } || !IsComplete(confirmed)) return;
        var files = await _engine.GetFilesAsync(job.TorrentHash, ct);
        if (_cancelRequests.ContainsKey(job.Id) || job.SelectedFileIndexes.Count == 0) return;
        var selected = job.SelectedFileIndexes.Select(i => files.FirstOrDefault(f => f.Index == i)).ToArray();
        if (selected.Any(f => f is null || f.Progress != 1)) return;
        string[] paths;
        try { paths = selected.Select(f => SafePayloadPath(job.SavePath, f!.Name)).ToArray(); }
        catch (InvalidOperationException ex) { await EndAttemptAsync(job, ex, false); return; }
        if (paths.Any(p => !File.Exists(p)))
        {
            await EndAttemptAsync(job, new IOException("A selected movie or subtitle file could not be found."), false);
            return;
        }
        if (_cancelRequests.ContainsKey(job.Id)) return;
        job.MediaPath = paths[0];
        var item = _store.LoadLibrary().FirstOrDefault(x => x.Movie.Identity == job.Movie.Identity) ?? new LibraryItem { Movie = job.Movie };
        item.MediaPath = job.MediaPath;
        _store.SaveLibraryItem(item);
        var notify = !job.CompletionHandled;
        job.Progress = 1;
        job.RemainingBytes = 0;
        job.EtaSeconds = 0;
        job.CompletionHandled = true;
        job.DownloadSpeed = 0;
        job.Status = DownloadStatus.Done;
        job.Message = "Done";
        try { _store.SaveJob(job); }
        catch
        {
            // The library upsert is idempotent. Retry the unfinished job commit on the next poll.
            job.Status = DownloadStatus.Finishing;
            job.Message = "Finishing…";
            job.CompletionHandled = !notify;
            throw;
        }
        Changed?.Invoke(this, EventArgs.Empty);
        if (notify) MovieReady?.Invoke(item);
    }

    public async Task TogglePauseAsync(DownloadJob job, CancellationToken ct = default)
    {
        if (job.Status == DownloadStatus.Error)
        {
            await BeginAsync(job.Movie, Path.GetDirectoryName(job.SavePath)!, ct);
            return;
        }
        await _transfers.WaitAsync(ct);
        try
        {
            if (job.Status is not (DownloadStatus.Paused or DownloadStatus.Queued or DownloadStatus.Downloading) || job.TorrentHash.Length == 0) return;
            await _engine.StartAsync(ct);
            if (job.Status != DownloadStatus.Paused)
            {
                await _engine.StopAsync(job.TorrentHash, ct);
                SetStatus(job, DownloadStatus.Paused, "Paused");
                return;
            }
            if (!job.FilesSelected)
            {
                try
                {
                    // Metadata may already have arrived while the stop request was in flight.
                    if (await PrepareAsync(job, ct)) return;
                    await _engine.ResumeAsync(job.TorrentHash, ct);
                }
                catch (Exception ex) when (!ct.IsCancellationRequested) { await EndAttemptAsync(job, ex, false); throw; }
                SetStatus(job, DownloadStatus.Queued, "Getting ready…");
                return;
            }
            await _engine.ResumeAsync(job.TorrentHash, ct);
            SetStatus(job, DownloadStatus.Downloading, "");
        }
        finally { _transfers.Release(); }
    }

    public async Task<DownloadJob?> FindOwnedJobAsync(string id, CancellationToken ct)
    {
        await _transfers.WaitAsync(ct);
        try { return Jobs.FirstOrDefault(job => job.Id == id); }
        finally { _transfers.Release(); }
    }

    public async Task CancelAsync(DownloadJob job, CancellationToken ct = default)
    {
        // An in-flight completion poll must not publish a movie after the user requested cancellation.
        _cancelRequests.AddOrUpdate(job.Id, 1, (_, count) => count + 1);
        try
        {
            await _transfers.WaitAsync(ct);
            try
            {
                if (job.Status is DownloadStatus.Done or DownloadStatus.Cancelled) return;
                if (job.Status == DownloadStatus.Finding) throw new InvalidOperationException("Use Cancel search to stop finding this movie.");
                if (job.TorrentHash.Length > 0)
                {
                    await _engine.StartAsync(ct);
                    try { await DetachAsync(job); }
                    catch (Exception ex)
                    {
                        SetStatus(job, DownloadStatus.Error, "Could not cancel the download. Reconnect and try again.");
                        throw new IOException(job.Message, ex);
                    }
                }
                SetStatus(job, DownloadStatus.Cancelled, "Cancelled");
            }
            finally { _transfers.Release(); }
        }
        finally
        {
            int left = _cancelRequests.AddOrUpdate(job.Id, 0, (_, count) => count - 1);
            if (left == 0) _cancelRequests.TryRemove(new KeyValuePair<string, int>(job.Id, 0));
        }
    }
}



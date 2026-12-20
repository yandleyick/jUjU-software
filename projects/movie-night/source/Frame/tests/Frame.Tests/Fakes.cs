using System.Text.Json;
using Frame.Core;

namespace Frame.Tests;

// Serialize the fake store so every restart reads an independent copy, as the SQLite store does.
sealed class MemoryStore : IAppRepository
{
    readonly Dictionary<string, string> jobs = new();
    readonly Dictionary<string, string> library = new();
    public IReadOnlyList<DownloadJob> LoadJobs() => jobs.Values.Select(x => JsonSerializer.Deserialize<DownloadJob>(x)!).ToList();
    public IReadOnlyList<LibraryItem> LoadLibrary() => library.Values.Select(x => JsonSerializer.Deserialize<LibraryItem>(x)!).ToList();
    public bool FailNextDoneSave;
    public void SaveJob(DownloadJob job)
    {
        if (job.Status == DownloadStatus.Done && FailNextDoneSave)
        {
            FailNextDoneSave = false;
            throw new IOException("Injected store failure.");
        }
        jobs[job.Id] = JsonSerializer.Serialize(job);
    }
    public void SaveLibraryItem(LibraryItem item) => library[item.Id] = JsonSerializer.Serialize(item);
    public void RemoveLibraryItem(string id) => library.Remove(id);
}

sealed class FakeSource : IReleaseProvider
{
    public int Searches;
    public Func<CancellationToken, Task>? WaitForSearch;
    public long SizeBytes = 40;
    public async Task<IReadOnlyList<ReleaseCandidate>> SearchAsync(Movie movie, CancellationToken ct = default)
    {
        Searches++;
        if (WaitForSearch != null) await WaitForSearch(ct);
        ct.ThrowIfCancellationRequested();
        return [new ReleaseCandidate { Id = movie.Identity, Title = movie.Title, Year = movie.Year, Resolution = 1080,
            Source = ReleaseSource.WebDl, Seeders = 1, AudioLanguages = ["English"], SizeBytes = SizeBytes }];
    }

    public Task<TorrentDescriptor> ResolveAsync(ReleaseCandidate r, CancellationToken ct = default)
        => Task.FromResult(new TorrentDescriptor([42], null, r.Title));
}

sealed class FakeEngine : IDownloadEngine
{
    public const string Hash = "0123456789012345678901234567890123456789";
    public static readonly TorrentFile[] Payload = [new(4, "Film/Movie.MKV", 40, 0), new(6, "Film/English.srt", 2, 0),
        new(8, "Film/Sample/trailer.mp4", 30, 0), new(10, "Film/bonus.txt", 1, 0)];
    public List<string> Calls = [];
    public IReadOnlyList<int> Selected = [];
    public IReadOnlyList<TorrentFile> Files = Payload;
    public TorrentSnapshot Snapshot = new(Hash, "stoppedDL", 0, 0, 42, -1, "", false, true);
    public bool Present;
    public bool FailStop, FailSelection, FailResume, ConfirmStops = true;
    public Func<CancellationToken, Task>? WaitForSnapshots, WaitForFiles;
    public Action? AfterAdd;
    public int Adds, Resumes, Starts;
    public Task StartAsync(CancellationToken ct = default)
    {
        ct.ThrowIfCancellationRequested();
        Starts++;
        return Task.CompletedTask;
    }
    public Task<string> AddAsync(TorrentDescriptor descriptor, string path, CancellationToken ct = default)
    {
        Calls.Add("add");
        if (Present) throw new InvalidOperationException("This release is already registered.");
        Adds++;
        Present = true;
        Snapshot = Snapshot with { IsComplete = false, IsStopped = false, State = "metaDL", Progress = 0, RemainingBytes = 42 };
        AfterAdd?.Invoke();
        return Task.FromResult(Hash);
    }
    public async Task<IReadOnlyList<TorrentSnapshot>> GetSnapshotsAsync(CancellationToken ct = default)
    {
        var copy = Present ? new[] { Snapshot } : [];
        if (WaitForSnapshots != null) await WaitForSnapshots(ct);
        return copy;
    }
    public async Task<IReadOnlyList<TorrentFile>> GetFilesAsync(string hash, CancellationToken ct = default)
    {
        var copy = Files.ToArray();
        if (WaitForFiles != null) await WaitForFiles(ct);
        return copy;
    }
    public Task SelectFilesAsync(string hash, IReadOnlyList<int> indexes, CancellationToken ct = default)
    {
        Calls.Add("select");
        if (FailSelection) throw new IOException("Selected priorities were not confirmed.");
        Selected = indexes.ToArray();
        return Task.CompletedTask;
    }
    public Task ResumeAsync(string hash, CancellationToken ct = default)
    {
        Calls.Add("resume");
        if (FailResume) throw new IOException("Native start failed.");
        Resumes++;
        Snapshot = Snapshot with { IsStopped = false, State = Files.Count == 0 ? "metaDL" : "downloading" };
        return Task.CompletedTask;
    }
    public Task StopAsync(string hash, CancellationToken ct = default)
    {
        Calls.Add("stop");
        if (FailStop) throw new IOException("Stop failed.");
        if (ConfirmStops)
            Snapshot = Snapshot with { State = Snapshot.IsComplete ? "stoppedUP" : "stoppedDL", IsStopped = true };
        return Task.CompletedTask;
    }
    public Task RemoveAsync(string hash, bool deleteFiles, CancellationToken ct = default)
    {
        Calls.Add(deleteFiles ? "remove-delete" : "remove-keep");
        Present = false;
        return Task.CompletedTask;
    }
    public Task ShutdownAsync(CancellationToken ct = default) => Task.CompletedTask;
    public ValueTask DisposeAsync() => ValueTask.CompletedTask;

    public void Complete(DownloadJob job, bool materialize = true)
    {
        Snapshot = Snapshot with { State = "uploading", IsComplete = true, IsStopped = false, RemainingBytes = 0, Progress = 1 };
        Files = Files.Select(f => Selected.Contains(f.Index) ? f with { Progress = 1 } : f).ToArray();
        if (materialize)
            foreach (var file in Files.Where(f => Selected.Contains(f.Index)))
            {
                var path = DownloadCoordinator.SafePayloadPath(job.SavePath, file.Name);
                Directory.CreateDirectory(Path.GetDirectoryName(path)!);
                File.WriteAllBytes(path, new byte[checked((int)file.Size)]);
            }
    }
}

sealed class Fixture : IDisposable
{
    public const long Reserve = 5L * 1024 * 1024 * 1024;
    public readonly string DirectoryPath = Directory.CreateTempSubdirectory("Frame-Lifecycle-").FullName;
    public readonly Movie Film = new() { Title = "Fixture Film", Year = 2021, OriginalLanguage = "English" };
    public readonly FakeEngine Engine = new();
    public readonly FakeSource Source = new();
    public readonly MemoryStore Store = new();
    public long Free = 100 * Reserve;
    public DownloadCoordinator Coordinator;
    public Fixture() => Coordinator = Create();
    public DownloadCoordinator Create() => new(Engine, Source, Store, _ => Free);
    public Task<DownloadJob> Begin(CancellationToken ct = default) => Coordinator.BeginAsync(Film, DirectoryPath, ct);
    public void Dispose() => Directory.Delete(DirectoryPath, true);
}

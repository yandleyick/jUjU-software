using Frame.Core;
using Frame.Tests;

var checks = new (string Name, Func<Fixture, Task> Run)[]
{
    ("selects the main movie and subtitle indexes before resuming", async f =>
    {
        var job = await f.Begin();
        Check(f.Engine.Selected.SequenceEqual([4, 6]));
        Check(f.Engine.Calls.SequenceEqual(["add", "select", "resume"]));
        Check(job.FilesSelected && job.RemainingBytes == 42 && job.Status == DownloadStatus.Downloading);
        Check(f.Store.LoadJobs().Single().SelectedFileIndexes.SequenceEqual([4, 6]));
    }),
    ("rejects ambiguous packs, exhausted samples and invalid metadata", _ =>
    {
        foreach (TorrentFile[] files in new TorrentFile[][] {
            [new(0, "A.mp4", 30, 0), new(1, "B.mkv", 25, 0)], [new(0, "sample_1.mkv", 30, 0)],
            [new(0, "movie.mkv", 0, 0)], [new(0, "movie.mkv", 30, 0), new(0, "sub.srt", 1, 0)] })
            Throws<InvalidOperationException>(() => DownloadCoordinator.SelectMovieFiles(files));
        return Task.CompletedTask;
    }),
    ("blocks traversal, rooted paths, alternate streams and reserved device names", f =>
    {
        foreach (var name in new[]{ "../a.mkv", @"folder\..\a.mkv", @"C:\a.mkv", @"\\server\a.mkv",
            "sub/a.srt:stream", "con.srt", "sub./a.srt", "file.mkv ", "./a.mkv", "folder//a.mkv" })
            Throws<InvalidOperationException>(() => DownloadCoordinator.SafePayloadPath(f.DirectoryPath, name));
        Check(DownloadCoordinator.SafePayloadPath(f.DirectoryPath, "Film/Normal.srt") == Path.Combine(f.DirectoryPath, "Film", "Normal.srt"));
        return Task.CompletedTask;
    }),
    ("stops and removes a release with an escaping subtitle before resume", async f =>
    {
        f.Engine.Files = [FakeEngine.Payload[0], new(5, "../escape.srt", 1, 0)];
        await Rejects<InvalidOperationException>(() => f.Begin());
        Check(f.Engine.Resumes == 0 && !f.Engine.Present && f.Engine.Calls.Contains("remove-keep"));
        Check(f.Store.LoadJobs().Single() is { Status: DownloadStatus.Error, TorrentHash: "" });
    }),
    ("low space rejects before native add, including an extreme release size", async f =>
    {
        f.Free = Fixture.Reserve + 39;
        await Rejects<IOException>(() => f.Begin());
        Check(f.Engine.Adds == 0);
        f.Free = long.MaxValue;
        f.Source.SizeBytes = long.MaxValue;
        await Rejects<IOException>(() => f.Begin());
        Check(f.Engine.Adds == 0 && f.Store.LoadJobs().Count == 1);
    }),
    ("selection rechecks space and accounts for other transfers on the volume", async f =>
    {
        f.Store.SaveJob(new DownloadJob { SavePath = f.DirectoryPath, Status = DownloadStatus.Paused, RemainingBytes = 100,
            Movie = new Movie { Title = "Prior", Year = 2021 }, TorrentHash = "old" });
        f.Coordinator = f.Create();
        f.Free = Fixture.Reserve + 140;
        await Rejects<IOException>(() => f.Begin());
        Check(f.Engine.Adds == 1 && f.Engine.Resumes == 0 && !f.Engine.Present);
    }),
    ("failed native file selection stops, detaches, and retries the same job", async f =>
    {
        f.Engine.FailSelection = true;
        await Rejects<IOException>(() => f.Begin());
        var id = f.Store.LoadJobs().Single().Id;
        Check(!f.Engine.Present && f.Engine.Resumes == 0);
        f.Engine.FailSelection = false;
        var retry = await f.Begin();
        Check(retry.Id == id && f.Engine.Adds == 2 && f.Store.LoadJobs().Count == 1);
    }),
    ("a failed native resume detaches without deleting payload files", async f =>
    {
        f.Engine.FailResume = true;
        await Rejects<IOException>(() => f.Begin());
        Check(!f.Engine.Present && f.Engine.Calls.TakeLast(2).SequenceEqual(["stop", "remove-keep"]));
        Check(f.Store.LoadJobs().Single() is { Status: DownloadStatus.Error, TorrentHash: "" });
    }),
    ("double clicks share one native transfer", async f =>
    {
        var entered = Signal(); var release = Signal();
        f.Source.WaitForSearch = async ct => { entered.TrySetResult(); await release.Task.WaitAsync(ct); };
        var first = f.Begin(); await entered.Task;
        var second = f.Begin(); release.SetResult();
        var jobs = await Task.WhenAll(first, second);
        Check(jobs[0].Id == jobs[1].Id && f.Engine.Adds == 1 && f.Source.Searches == 1);
    }),
    ("cancelling the source search persists cancellation before any native add", async f =>
    {
        using var cancellation = new CancellationTokenSource();
        var entered = Signal();
        f.Source.WaitForSearch = async ct => { entered.TrySetResult(); await Task.Delay(Timeout.Infinite, ct); };
        var begin = f.Begin(cancellation.Token); await entered.Task;
        cancellation.Cancel();
        await Rejects<OperationCanceledException>(() => begin);
        Check(f.Store.LoadJobs().Single().Status == DownloadStatus.Cancelled && f.Engine.Adds == 0);
    }),
    ("cancelling after an accepted add cleans up the native identifier", async f =>
    {
        using var cancellation = new CancellationTokenSource();
        f.Engine.AfterAdd = cancellation.Cancel;
        await Rejects<OperationCanceledException>(() => f.Begin(cancellation.Token));
        Check(f.Store.LoadJobs().Single() is { Status: DownloadStatus.Cancelled, TorrentHash: "" });
        Check(f.Engine.Calls.SequenceEqual(["add", "stop", "remove-keep"]));
    }),
    ("pause survives stale engine state and resumes missing metadata", async f =>
    {
        f.Engine.Files = [];
        var job = await f.Begin();
        await f.Coordinator.TogglePauseAsync(job);
        f.Engine.Snapshot = f.Engine.Snapshot with { IsStopped = false, State = "metaDL" };
        await f.Coordinator.PollAsync();
        Check(job.Status == DownloadStatus.Paused && f.Engine.Resumes == 0 && f.Engine.Snapshot.IsStopped);
        await f.Coordinator.TogglePauseAsync(job);
        Check(job.Status == DownloadStatus.Queued && f.Engine.Resumes == 1 && f.Engine.Selected.Count == 0);
        f.Engine.Files = FakeEngine.Payload;
        await f.Coordinator.PollAsync();
        Check(job.FilesSelected && f.Engine.Resumes == 2 && f.Engine.Calls.TakeLast(2).SequenceEqual(["select","resume"]));
    }),
    ("metadata arriving during pause gets selected before any resume", async f =>
    {
        f.Engine.Files = [];
        var job = await f.Begin();
        await f.Coordinator.TogglePauseAsync(job);
        f.Engine.Files = FakeEngine.Payload;
        await f.Coordinator.TogglePauseAsync(job);
        Check(job.FilesSelected && f.Engine.Calls.SequenceEqual(["add", "stop", "select", "resume"]));
    }),
    ("requires matching complete state, bytes and progress", async f =>
    {
        var job = await f.Begin();
        f.Engine.Complete(job);
        var valid = f.Engine.Snapshot;
        foreach (var conflict in new [] { valid with { State = "checkingUP" }, valid with { State = "downloading" },
            valid with { RemainingBytes = 2 }, valid with { Progress = 0.98 }, valid with { IsComplete = false } })
        {
            f.Engine.Snapshot = conflict;
            await f.Coordinator.PollAsync();
            Check(job.Status != DownloadStatus.Done && f.Store.LoadLibrary().Count == 0 && !f.Engine.Calls.Contains("stop"));
        }
    }),
    ("stop failure and unconfirmed stops withhold readiness until a later poll", async f =>
    {
        var job = await f.Begin(); f.Engine.Complete(job);
        int events = 0; f.Coordinator.MovieReady += _ => events++;
        f.Engine.FailStop = true;
        await Rejects<IOException>(() => f.Coordinator.PollAsync());
        Check(job.Status == DownloadStatus.Finishing && events == 0 && f.Store.LoadLibrary().Count == 0);
        f.Engine.FailStop = false; f.Engine.ConfirmStops = false;
        await f.Coordinator.PollAsync();
        Check(job.Status == DownloadStatus.Finishing && events == 0);
        f.Engine.ConfirmStops = true;
        await f.Coordinator.PollAsync();
        Check(job.Status == DownloadStatus.Done && events == 1);
    }),
    ("rejects incomplete or absent selected subtitles despite aggregate completion", async f =>
    {
        var job = await f.Begin(); f.Engine.Complete(job);
        var complete = f.Engine.Files;
        f.Engine.Files = complete.Select(x => x.Index == 6 ? x with { Progress = .99 } : x).ToArray();
        await f.Coordinator.PollAsync();
        Check(f.Store.LoadLibrary().Count == 0);
        f.Engine.Files = complete.Where(x => x.Index != 6).ToArray();
        await f.Coordinator.PollAsync();
        Check(f.Store.LoadLibrary().Count == 0);
        f.Engine.Files = complete;
        await f.Coordinator.PollAsync();
        Check(job.Status == DownloadStatus.Done);
    }),
    ("missing selected media prevents Done and leaves a retryable error", async f =>
    {
        var job = await f.Begin(); f.Engine.Complete(job, false);
        await f.Coordinator.PollAsync();
        Check(job.Status == DownloadStatus.Error && f.Store.LoadLibrary().Count == 0 && !f.Engine.Present);
    }),
    ("publishes once after the persisted Done state and stays stopped after restart", async f =>
    {
        var job = await f.Begin(); f.Engine.Complete(job);
        int events = 0;
        f.Coordinator.MovieReady += item => {
            Check(f.Engine.Snapshot.IsStopped && f.Store.LoadJobs().Single() is { Status: DownloadStatus.Done, CompletionHandled: true });
            Check(f.Store.LoadLibrary().Single().MediaPath == item.MediaPath && File.Exists(item.MediaPath));
            events++;
        };
        await Task.WhenAll(f.Coordinator.PollAsync(), f.Coordinator.PollAsync());
        var restarted = f.Create();
        restarted.MovieReady += _ => events++;
        f.Engine.Snapshot = f.Engine.Snapshot with { IsStopped = false, State = "uploading" };
        await restarted.PollAsync();
        var existing = await restarted.BeginAsync(f.Film, f.DirectoryPath);
        Check(events == 1 && existing.Id == job.Id && existing.Status == DownloadStatus.Done && f.Engine.Snapshot.IsStopped);
        Check(f.Engine.Adds == 1 && f.Engine.Resumes == 1 && f.Store.LoadLibrary().Count == 1);
    }),
    ("cancel wins while a poll holds an earlier completion snapshot", async f =>
    {
        var job = await f.Begin(); f.Engine.Complete(job);
        var entered = Signal(); var release = Signal(); int events = 0;
        f.Coordinator.MovieReady += _ => events++;
        f.Engine.WaitForSnapshots = async ct => { entered.TrySetResult(); await release.Task.WaitAsync(ct); };
        var poll = f.Coordinator.PollAsync(); await entered.Task;
        var cancel = f.Coordinator.CancelAsync(job);
        release.SetResult(); await Task.WhenAll(poll, cancel);
        Check(events == 0 && job.Status == DownloadStatus.Cancelled && !f.Engine.Present && File.Exists(job.MediaPath));
        Check(f.Store.LoadLibrary().Count == 0);
    }),
    ("cancel wins while final file verification is pending", async f =>
    {
        var job = await f.Begin(); f.Engine.Complete(job);
        var entered = Signal(); var release = Signal();
        f.Engine.WaitForFiles = async ct => { entered.TrySetResult(); await release.Task.WaitAsync(ct); };
        var poll = f.Coordinator.PollAsync(); await entered.Task;
        var cancel = f.Coordinator.CancelAsync(job);
        release.SetResult(); await Task.WhenAll(poll, cancel);
        Check(job.Status == DownloadStatus.Cancelled && f.Store.LoadLibrary().Count == 0 && File.Exists(job.MediaPath));
    }),
    ("interrupted search and persistently missing native jobs are retryable", async f =>
    {
        f.Store.SaveJob(new DownloadJob { Movie = f.Film, Status = DownloadStatus.Finding, SavePath = f.DirectoryPath });
        f.Coordinator = f.Create();
        Check(f.Coordinator.Jobs.Single().Status == DownloadStatus.Error);
        var job = await f.Begin();
        f.Engine.Present = false; await f.Coordinator.PollAsync();
        Check(job.TorrentHash.Length > 0);
        f.Engine.Present = true; await f.Coordinator.PollAsync();
        f.Engine.Present = false;
        for (int i = 0; i < 3; i++) await f.Coordinator.PollAsync();
        Check(job.Status == DownloadStatus.Error && job.TorrentHash == FakeEngine.Hash);
        f.Engine.Present = true;
        await f.Coordinator.PollAsync();
        Check(f.Engine.Snapshot.IsStopped);
        var retry = await f.Begin();
        Check(retry.Id == job.Id && retry.Status == DownloadStatus.Downloading && f.Engine.Adds == 2);
    }),
    ("terminal native errors outrank a conflicting completion flag", async f =>
    {
        var job = await f.Begin(); f.Engine.Complete(job);
        f.Engine.Snapshot = f.Engine.Snapshot with { State = "missingFiles" };
        await f.Coordinator.PollAsync();
        Check(job.Status == DownloadStatus.Error && f.Store.LoadLibrary().Count == 0 && !f.Engine.Present);
    }),
    ("a cleanup stop failure stays visible and the original transfer can be retried", async f =>
    {
        f.Engine.FailSelection = true; f.Engine.FailStop = true;
        await Rejects<IOException>(() => f.Begin());
        var job = f.Coordinator.Jobs.Single();
        Check(job.Status == DownloadStatus.Error && job.TorrentHash == FakeEngine.Hash && f.Engine.Present);
        f.Engine.FailStop = false; f.Engine.FailSelection = false;
        await f.Coordinator.TogglePauseAsync(job);
        Check(job.Status == DownloadStatus.Downloading && f.Engine.Adds == 2 && f.Store.LoadJobs().Count == 1);
    }),
    ("a slow search leaves the current download free to finish", async f =>
    {
        var job = await f.Begin(); f.Engine.Complete(job);
        using var cancelled = new CancellationTokenSource();
        var entered = Signal();
        f.Source.WaitForSearch = async ct => { entered.TrySetResult(); await Task.Delay(Timeout.Infinite, ct); };
        var second = f.Coordinator.BeginAsync(f.Film with { Title = "Second Fixture" }, f.DirectoryPath, cancelled.Token);
        await entered.Task;
        await f.Coordinator.PollAsync();
        Check(job.Status == DownloadStatus.Done && f.Store.LoadLibrary().Count == 1);
        cancelled.Cancel();
        await Rejects<OperationCanceledException>(() => second);
        Check(f.Engine.Adds == 1);
    }),
    ("restart resumes a selected, partial job after a missed native start", async f =>
    {
        await f.Begin();
        f.Engine.Snapshot = f.Engine.Snapshot with { IsStopped = true, State = "stoppedDL" };
        f.Coordinator = f.Create();
        await f.Coordinator.PollAsync();
        Check(f.Engine.Resumes == 2 && f.Engine.Adds == 1 && f.Coordinator.Jobs.Single().Status == DownloadStatus.Queued);
        await f.Coordinator.PollAsync();
        Check(f.Coordinator.Jobs.Single().Status == DownloadStatus.Downloading);
    }),
    ("failed final job commit recovers without duplicate library entries or notification", async f =>
    {
        var job = await f.Begin(); f.Engine.Complete(job);
        f.Store.FailNextDoneSave = true;
        int events = 0; f.Coordinator.MovieReady += _ => events++;
        await Rejects<IOException>(() => f.Coordinator.PollAsync());
        Check(job.Status == DownloadStatus.Finishing && !job.CompletionHandled && events == 0);
        await f.Coordinator.PollAsync(); await f.Coordinator.PollAsync();
        Check(f.Store.LoadJobs().Single().Status == DownloadStatus.Done && f.Store.LoadLibrary().Count == 1 && events == 1);
    }),
    ("a failed cancellation never reappears as a completed library item", async f =>
    {
        var job = await f.Begin(); f.Engine.Complete(job); f.Engine.FailStop = true;
        await Rejects<IOException>(() => f.Coordinator.CancelAsync(job));
        Check(job.Status == DownloadStatus.Error && job.TorrentHash.Length > 0);
        f.Engine.FailStop = false; await f.Coordinator.PollAsync();
        Check(f.Engine.Snapshot.IsStopped && f.Store.LoadLibrary().Count == 0);
        await f.Coordinator.CancelAsync(job);
        Check(!f.Engine.Present && job.Status == DownloadStatus.Cancelled && File.Exists(job.MediaPath));
    })
};

int failures = 0;
foreach (var (name, run) in checks)
{
    using var fixture = new Fixture();
    try { await run(fixture).WaitAsync(TimeSpan.FromSeconds(12)); Console.WriteLine($"PASS  {name}"); }
    catch (Exception ex) { failures++; Console.Error.WriteLine($"FAIL  {name}\n{ex}"); }
}
Console.WriteLine($"{checks.Length-failures}/{checks.Length} lifecycle checks passed.");
return failures == 0 ? 0 : 1;

static TaskCompletionSource Signal() => new(TaskCreationOptions.RunContinuationsAsynchronously);
static void Check(bool result, [System.Runtime.CompilerServices.CallerArgumentExpression(nameof(result))] string? condition = null)
{
    if (!result) throw new InvalidOperationException("Assertion failed: " + condition);
}
static void Throws<T>(Action action) where T : Exception
{
    try { action(); } catch (T) { return; }
    throw new InvalidOperationException("Expected " + typeof(T).Name);
}
static async Task Rejects<T>(Func<Task> run) where T : Exception
{
    try { await run(); } catch (T) { return; }
    throw new InvalidOperationException("Expected " + typeof(T).Name);
}

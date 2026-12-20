using System.Collections.Concurrent;
using System.Text;
using System.Text.Json;
using Frame.App.Services;
using Frame.Core;
using MovieNight;

Console.InputEncoding = new UTF8Encoding(false);
Console.OutputEncoding = new UTF8Encoding(false);
Encoding.RegisterProvider(CodePagesEncodingProvider.Instance);
if (args.Length != 3) return 2;
var support = Path.GetFullPath(args[0]);
var movies = Path.GetFullPath(args[1]);
Directory.CreateDirectory(support);
using var stop = new CancellationTokenSource();
var pipe = new ServicePipe();
var store = new AppStore(Path.Combine(support, "movie-night.db"));
await using var watch = new WatchBridge(support, movies, store);
var provider = new RuTrackerProvider(pipe);
var catalog = new Catalog(provider);
await using var engine = new QBitDownloadEngine(Path.GetFullPath(args[2]), Path.Combine(support, "engine"));
var coordinator = new DownloadCoordinator(engine, provider, store);
var operations = new ConcurrentDictionary<string, Task>();
var attempts = new ConcurrentDictionary<string, CancellationTokenSource>();
coordinator.MovieReady += item => pipe.Send(new { eventName = "ready", payload = new { id = item.Id } });
var polls = Task.Run(async () => {
    using var timer = new PeriodicTimer(TimeSpan.FromSeconds(1));
    try
    {
        while (await timer.WaitForNextTickAsync(stop.Token))
        {
            try { await coordinator.PollAsync(stop.Token); }
            catch (OperationCanceledException) when (stop.IsCancellationRequested) { break; }
            catch (Exception) { /* The next poll retries the existing owned transfer. */ }
        }
    }
    catch (OperationCanceledException) when (stop.IsCancellationRequested) { }
});
try
{
    while (await Console.In.ReadLineAsync() is { } line)
    {
        if (line.Length > 42_000_000) continue;
        JsonElement message;
        try
        {
            using var json = JsonDocument.Parse(line);
            message = json.RootElement.Clone();
        }
        catch (JsonException) { continue; }
        if (message.ValueKind != JsonValueKind.Object) continue;
        if (message.TryGetProperty("fetchId", out _)) { pipe.Receive(message); continue; }
        string id = Text(message, "id");
        if (id.Length == 0 || id.Length > 90) continue;
        if (Text(message, "method") == "shutdown") break;
        if (operations.ContainsKey(id)) continue;
        var task = HandleAsync(id, message);
        operations[id] = task;
        _ = task.ContinueWith(completed => operations.TryRemove(id, out _), TaskScheduler.Default);
    }
}
finally
{
    stop.Cancel();
    // Stop pending imports and close the room before waiting for outstanding
    // RPCs. A long transfer should not outlive a quit request.
    await watch.DisposeAsync();
    try { await Task.WhenAll(operations.Values.Append(polls)).WaitAsync(TimeSpan.FromSeconds(8)); }
    catch (Exception) { }
    using var deadline = new CancellationTokenSource(TimeSpan.FromSeconds(8));
    try { await engine.ShutdownAsync(deadline.Token); } catch (Exception) { }
}
return 0;

async Task HandleAsync(string id, JsonElement message)
{
    try
    {
        var p = message.TryGetProperty("params", out var value) && value.ValueKind == JsonValueKind.Object ? value : default;
        var key = Text(p, "id");
        object result;
        switch (Text(message, "method"))
        {
            case "watchBadge":
                result = watch.Badge; break;
            case "watchMedia":
                result = watch.Media(p); break;
            case "watchTick":
                result = watch.Tick(p); break;
            case "together":
                result = await watch.ActionAsync(p); break;
            case "session":
                catalog.Session(Text(p, "account")); result = new {}; break;
            case "shelf":
                string query = Text(p, "query").Trim();
                if (query.Length > 180) throw new ArgumentException("Try a shorter movie title.");
                string filter = Text(p, "filter");
                if (filter is not ("newest" or "action" or "comedy" or "thriller" or "sci-fi" or "popular")) filter = "newest";
                result = await catalog.PageAsync(filter, query, p.TryGetProperty("reset", out var reset) && reset.ValueKind == JsonValueKind.True, stop.Token);
                break;
            case "download":
                var film = catalog.GetMovie(key);
                using (var attempt = CancellationTokenSource.CreateLinkedTokenSource(stop.Token))
                {
                    if (!attempts.TryAdd(film.Identity, attempt)) throw new InvalidOperationException("This movie is already being added.");
                    try { var job = await coordinator.BeginAsync(film, movies, attempt.Token); result = new { id = job.Id }; }
                    finally { attempts.TryRemove(film.Identity, out _); }
                }
                break;
            case "jobs":
                result = store.LoadJobs().OrderByDescending(j => j.CreatedAt).Select(j => new {
                    id = j.Id, movieId = j.Movie.Id, title = j.Movie.Title, year = j.Movie.Year, poster = j.Movie.PosterUrl,
                    status = j.Status.ToString().ToLowerInvariant(), progress = j.Progress, message = j.Message,
                    speedText = j.DownloadSpeed > 0 ? (j.DownloadSpeed / 1_000_000d).ToString("0.0") + " MB/s" : "",
                    canCancel = j.Status is DownloadStatus.Finding or DownloadStatus.Downloading or DownloadStatus.Paused or DownloadStatus.Queued
                }).ToArray(); break;
            case "cancel":
                var active = await coordinator.FindOwnedJobAsync(key, stop.Token) ?? throw new ArgumentException("The transfer could not be found.");
                if (active.Status == DownloadStatus.Finding && attempts.TryGetValue(active.Movie.Identity, out var search)) search.Cancel();
                else await coordinator.CancelAsync(active, stop.Token);
                result = new {}; break;
            case "library":
                result = store.LoadLibrary().OrderByDescending(i => i.AddedAt).Select(i => new {
                    id = i.Id, movieId = i.Movie.Id, title = i.Movie.Title, year = i.Movie.Year, poster = i.Movie.PosterUrl,
                    detail = i.Movie.Overview, duration = i.DurationSeconds,
                    progress = i.DurationSeconds > 0 ? i.PositionSeconds / i.DurationSeconds : 0
                }).ToArray(); break;
            case "play":
                var item = store.LoadLibrary().FirstOrDefault(x => x.Id == key || x.Movie.Id == key) ?? throw new ArgumentException("This movie is not in your library.");
                if (!File.Exists(item.MediaPath)) throw new FileNotFoundException("The movie file could not be found.");
                result = new { path = item.MediaPath, item.Id, title = item.Movie.Title, language = item.Movie.OriginalLanguage, position = item.PositionSeconds }; break;
            case "position":
                var entry = store.LoadLibrary().FirstOrDefault(x => x.Id == key);
                if (entry != null && p.TryGetProperty("duration", out var d) && d.TryGetDouble(out var duration) && duration > 0 && p.TryGetProperty("position", out var s) && s.TryGetDouble(out var seconds))
                {
                    entry.DurationSeconds = duration;
                    entry.PositionSeconds = duration - seconds < 10 ? 0 : Math.Clamp(seconds, 0, duration);
                    store.SaveLibraryItem(entry);
                }
                result = new {}; break;
            default: throw new ArgumentException("Unknown action.");
        }
        pipe.Send(new { id, result });
    }
    catch (Exception e) { pipe.Send(new { id, error = e is OperationCanceledException ? "The request was interrupted. Please try again." : e.Message }); }
}
static string Text(JsonElement el, string key) =>
    el.ValueKind == JsonValueKind.Object && el.TryGetProperty(key, out var node) && node.ValueKind == JsonValueKind.String ? node.GetString() ?? "" : "";

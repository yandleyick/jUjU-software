using Frame.Core;

internal static class ListedShelfChecks
{
    public static async Task Run(Action<bool, string> check)
    {
        static GoogleMovieCard Film(string title) => new(new Movie { Title = title, Year = 2026 }, "", "", "");
        var pages = new Queue<IReadOnlyList<GoogleMovieCard>>([
            [Film("First"), Film("Missing"), Film("Third")],
            [Film("First"), Film("Other missing")],
            [Film("Last")],
            []
        ]);
        bool interrupted = true;
        var shelf = new ListedMovieShelf(_ => Task.FromResult(pages.Dequeue()), (movie, ct) =>
        {
            ct.ThrowIfCancellationRequested();
            if (interrupted && movie.Title == "Third") throw new IOException("Source unavailable");
            return Task.FromResult(!movie.Title.Contains("missing", StringComparison.OrdinalIgnoreCase));
        });
        try { await shelf.NextBatchAsync(default); throw new Exception("Source error was swallowed"); }
        catch (IOException) { }
        interrupted = false;
        var hits = await shelf.NextBatchAsync(default);
        check(hits.Select(c => c.Movie.Title).SequenceEqual(["First", "Third"]), "retry retains confirmed order and omits a missing movie");
        check((await shelf.NextBatchAsync(default)).Count == 0 && !shelf.Exhausted, "a duplicate and an unlisted candidate do not exhaust paging");
        check((await shelf.NextBatchAsync(default)).Single().Movie.Title == "Last", "older confirmed movies still appear");
        check((await shelf.NextBatchAsync(default)).Count == 0 && shelf.Exhausted, "the source determines end of feed");

        using var cancel = new CancellationTokenSource();
        var pending = new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);
        var checking = new ListedMovieShelf(_ => Task.FromResult<IReadOnlyList<GoogleMovieCard>>([Film("Old query")]), (_, _) => pending.Task);
        var read = checking.NextBatchAsync(cancel.Token);
        cancel.Cancel();
        pending.SetResult(true);
        try { await read; throw new Exception("Stale query published a movie"); }
        catch (OperationCanceledException) { check(true, "a positive result cannot publish after query cancellation"); }
    }
}

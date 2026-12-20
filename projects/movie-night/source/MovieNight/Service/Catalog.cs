using System.Collections.Concurrent;
using System.Security.Cryptography;
using System.Text;
using Frame.Core;

namespace MovieNight;

internal sealed class Catalog(RuTrackerProvider tracker)
{
    private sealed record Cursor(string Key, ListedMovieShelf Shelf, CancellationTokenSource Cancellation)
    {
        public SemaphoreSlim Gate { get; } = new(1);
    }
    private readonly object _gate = new();
    private Cursor? _cursor;
    private readonly ConcurrentDictionary<string, Movie> _movies = new();
    private readonly ConcurrentDictionary<string, (DateTimeOffset At, bool Listed)> _checked = new();
    private string _account = "";
    public void Session(string user)
    {
        lock (_gate)
        {
            if (_account == user) return;
            _cursor?.Cancellation.Cancel(); _cursor = null;
            _movies.Clear(); _checked.Clear(); _account = user;
        }
    }
    public Movie GetMovie(string id) => _movies.TryGetValue(id, out var movie) ? movie : throw new ArgumentException("Choose a movie from the current catalog.");

    public async Task<object> PageAsync(string filter, string query, bool reset, CancellationToken shutdown)
    {
        var key = filter + "\n" + query;
        Cursor cursor;
        lock (_gate)
        {
            if (_account.Length == 0) throw new SourceSignInException("Sign in to RuTracker.");
            if (reset || _cursor?.Key != key)
            {
                _cursor?.Cancellation.Cancel();
                var feed = new NewMovieFeed(filter == "newest" ? "" : filter);
                bool readSearch = false;
                async Task<IReadOnlyList<GoogleMovieCard>> Next(CancellationToken ct)
                {
                    if (filter != "popular" && query.Length == 0) return await feed.NextPageAsync(ct);
                    if (readSearch) return [];
                    var list = query.Length > 0 ? await TitleSearch.FindAsync(query, ct) : await GooglePlayCatalog.GetCardsAsync("popular movies", ct);
                    readSearch = true;
                    return list;
                }
                _cursor = new Cursor(key, new ListedMovieShelf(Next, CheckAsync), CancellationTokenSource.CreateLinkedTokenSource(shutdown));
            }
            cursor = _cursor!;
        }
        var token = cursor.Cancellation.Token;
        await cursor.Gate.WaitAsync(token);
        try
        {
            IReadOnlyList<GoogleMovieCard> rows = [];
            for (int i = 0; i < 3 && rows.Count == 0 && !cursor.Shelf.Exhausted; i++)
                rows = await cursor.Shelf.NextBatchAsync(token);
            lock (_gate)
            {
                token.ThrowIfCancellationRequested();
                var cards = rows.Select(card =>
                {
                    string id = Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(card.Movie.Identity))).ToLowerInvariant();
                    _movies[id] = card.Movie with { Id = id };
                    return new { id, title = card.Movie.Title, year = card.Movie.Year, poster = card.Movie.PosterUrl, detail = card.Movie.Overview, date = card.ReleaseDate?.ToString("yyyy-MM-dd"), runtime = card.Runtime, rating = card.Rating };
                }).ToArray();
                return new { cards, more = !cursor.Shelf.Exhausted };
            }
        }
        finally { cursor.Gate.Release(); }
    }
    private async Task<bool> CheckAsync(Movie movie, CancellationToken token)
    {
        var now = DateTimeOffset.UtcNow;
        if (_checked.TryGetValue(movie.Identity, out var hit) && now - hit.At < TimeSpan.FromMinutes(5)) return hit.Listed;
        bool listed;
        try { listed = await tracker.HasListingAsync(movie, token); }
        catch (SourceListingInconclusiveException) { return false; }
        lock (_gate)
        {
            token.ThrowIfCancellationRequested();
            if (_checked.Count >= 1200) _checked.Clear();
            _checked[movie.Identity] = (now, listed);
        }
        return listed;
    }
}

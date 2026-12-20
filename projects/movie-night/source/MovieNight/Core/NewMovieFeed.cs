using System.Collections.Concurrent;
using System.Globalization;
using System.Net;
using System.Runtime.CompilerServices;
using System.Text.Json;
using System.Text.RegularExpressions;

[assembly: InternalsVisibleTo("Frame.NewMovieChecks")]

namespace Frame.Core;

/// <summary>A stable, newest-first cursor over the official Cinemeta movie catalog.</summary>
public sealed class NewMovieFeed
{
    private const int PageSize = 30;
    private static readonly HttpClient Http = new(new HttpClientHandler { AutomaticDecompression = DecompressionMethods.All, MaxConnectionsPerServer = 4 })
    { Timeout = TimeSpan.FromSeconds(15) };
    private static readonly CinemetaCatalog Catalog = new((uri, ct) => Http.GetByteArrayAsync(uri, ct));
    static NewMovieFeed() => Http.DefaultRequestHeaders.UserAgent.ParseAdd("Frame/1.0");

    private readonly CinemetaCatalog _catalog;
    private readonly DateOnly _asOf;
    private readonly string _genre;
    private readonly SemaphoreSlim _gate = new(1, 1);
    private readonly HashSet<string> _shown = new(StringComparer.Ordinal);
    private int[]? _years;
    private int _yearIndex;
    private IReadOnlyList<CinemetaEntry>? _entries;
    private int _position;

    public NewMovieFeed(string? genre = null) : this(Catalog, DateOnly.FromDateTime(DateTime.Now), genre) { }
    internal NewMovieFeed(CinemetaCatalog catalog, DateOnly asOf, string? genre = null)
    {
        _catalog = catalog;
        _asOf = asOf;
        _genre = NormalizeGenre(genre ?? "");
    }

    internal static string NormalizeGenre(string genre) => ReleaseRanking.Normalize(genre) switch
    {
        "" or "all" or "new" or "newest" or "for you" or "movies to watch" => "",
        "sci fi" or "science fiction" or "best science fiction movies" => "sci fi",
        "thrillers" or "best thriller movies" => "thriller",
        "best action movies" => "action",
        "best comedy movies" => "comedy",
        var value => value
    };

    public async Task<IReadOnlyList<GoogleMovieCard>> NextPageAsync(CancellationToken ct = default)
    {
        await _gate.WaitAsync(ct).ConfigureAwait(false);
        try
        {
            _years ??= (await _catalog.YearsAsync(ct).ConfigureAwait(false)).Where(y => y <= _asOf.Year).ToArray();
            // Advance only after a successful read. A cancelled/retried request cannot consume a portion of a page.
            int year = _yearIndex, position = _position;
            var entries = _entries;
            var ids = new HashSet<string>(StringComparer.Ordinal);
            var results = new List<GoogleMovieCard>(PageSize);
            while (year < _years.Length && results.Count < PageSize)
            {
                ct.ThrowIfCancellationRequested();
                entries ??= await _catalog.YearAsync(_years[year], ct).ConfigureAwait(false);
                while (position < entries.Count && results.Count < PageSize)
                {
                    var entry = entries[position++];
                    var card = entry.Card;
                    string id = card.Movie.ImdbId!;
                    if (card.ReleaseDate > _asOf || _genre.Length > 0 && !entry.Genres.Contains(_genre) ||
                        _shown.Contains(id) || !ids.Add(id)) continue;
                    results.Add(card);
                }
                if (position == entries.Count) { year++; entries = null; position = 0; }
            }
            ct.ThrowIfCancellationRequested();
            _yearIndex = year; _position = position; _entries = entries;
            _shown.UnionWith(ids);
            return results;
        }
        finally { _gate.Release(); }
    }
}

internal sealed record CinemetaEntry(GoogleMovieCard Card, HashSet<string> Genres);

internal sealed class CinemetaCatalog(Func<Uri, CancellationToken, Task<byte[]>> fetch)
{
    private const string Root = "https://v3-cinemeta.strem.io/";
    private const int NativePageSize = 50;
    private readonly SemaphoreSlim _manifestGate = new(1);
    private readonly ConcurrentDictionary<int, SemaphoreSlim> _yearGates = new();
    private readonly Dictionary<int, (DateTimeOffset Loaded, IReadOnlyList<CinemetaEntry> Entries)> _cache = new();
    private (DateTimeOffset Loaded, int[] Years)? _manifest;

    internal async Task<int[]> YearsAsync(CancellationToken ct)
    {
        await _manifestGate.WaitAsync(ct).ConfigureAwait(false);
        try
        {
            if (_manifest is { } cached && DateTimeOffset.UtcNow - cached.Loaded < TimeSpan.FromHours(6)) return cached.Years;
            using var doc = JsonDocument.Parse(await fetch(new Uri(Root + "manifest.json"), ct).ConfigureAwait(false));
            var source = doc.RootElement.GetProperty("catalogs").EnumerateArray().FirstOrDefault(n =>
                Value(n, "id") == "year" && Value(n, "type") == "movie");
            if (source.ValueKind != JsonValueKind.Object || !source.TryGetProperty("extra", out var extra))
                throw new InvalidDataException("The movie catalog has no release-year listing.");
            var filter = extra.EnumerateArray().FirstOrDefault(n => Value(n, "name") == "genre");
            if (filter.ValueKind != JsonValueKind.Object || !filter.TryGetProperty("options", out var options))
                throw new InvalidDataException("The movie catalog did not list its release years.");
            var years = options.EnumerateArray().Select(v => int.TryParse(v.ToString(), out int n) ? n : 0)
                .Where(y => y is >= 1888 and <= 2200).Distinct().OrderDescending().ToArray();
            if (years.Length == 0) throw new InvalidDataException("The movie catalog did not list its release years.");
            _manifest = (DateTimeOffset.UtcNow, years);
            return years;
        }
        finally { _manifestGate.Release(); }
    }

    internal async Task<IReadOnlyList<CinemetaEntry>> YearAsync(int year, CancellationToken ct)
    {
        var gate = _yearGates.GetOrAdd(year, _ => new SemaphoreSlim(1, 1));
        await gate.WaitAsync(ct).ConfigureAwait(false);
        try
        {
            lock (_cache)
                if (_cache.TryGetValue(year, out var c) && DateTimeOffset.UtcNow - c.Loaded < TimeSpan.FromHours(2)) return c.Entries;

            var entries = new Dictionary<string, CinemetaEntry>(StringComparer.Ordinal);
            var conflicts = new HashSet<string>(StringComparer.Ordinal);
            var pageKeys = new HashSet<string>(StringComparer.Ordinal);
            // Native pages can contain 49 records even when later offsets contain more. Only an empty page ends the year.
            for (int start = 0; ; start += 4 * NativePageSize)
            {
                var pages = await Task.WhenAll(Enumerable.Range(0, 4).Select(i => ReadPageAsync(year, start + i * NativePageSize, ct))).ConfigureAwait(false);
                bool end = false;
                foreach (var page in pages)
                {
                    if (page.Empty) { end = true; break; }
                    if (!pageKeys.Add(page.Key)) throw new InvalidDataException("The movie catalog repeated a page.");
                    foreach (var e in page.Entries)
                    {
                        var id = e.Card.Movie.ImdbId!;
                        if (entries.TryGetValue(id, out var old) &&
                            (old.Card.ReleaseDate != e.Card.ReleaseDate || old.Card.Movie.Title != e.Card.Movie.Title)) conflicts.Add(id);
                        else entries.TryAdd(id, e);
                    }
                }
                if (end) break;
            }
            foreach (var id in conflicts) entries.Remove(id);
            var ordered = entries.Values.OrderByDescending(e => e.Card.ReleaseDate).ThenBy(e => e.Card.Movie.ImdbId, StringComparer.Ordinal).ToArray();
            lock (_cache)
            {
                if (_cache.Count >= 5 && !_cache.ContainsKey(year)) _cache.Remove(_cache.MinBy(x => x.Value.Loaded).Key);
                _cache[year] = (DateTimeOffset.UtcNow, ordered);
            }
            return ordered;
        }
        finally { gate.Release(); }
    }

    private async Task<(bool Empty, string Key, List<CinemetaEntry> Entries)> ReadPageAsync(int year, int skip, CancellationToken ct)
    {
        var uri = new Uri($"{Root}catalog/movie/year/genre={year}&skip={skip}.json");
        using var doc = JsonDocument.Parse(await fetch(uri, ct).ConfigureAwait(false));
        if (!doc.RootElement.TryGetProperty("metas", out var metas) || metas.ValueKind != JsonValueKind.Array)
            throw new InvalidDataException("The movie catalog returned an unreadable page.");
        var entries = new List<CinemetaEntry>();
        var keys = new List<string>();
        foreach (var row in metas.EnumerateArray())
        {
            string id = Value(row, "id");
            keys.Add(id);
            var entry = ParseMovie(row, year, id);
            if (entry != null) entries.Add(entry);
        }
        return (keys.Count == 0, string.Join('|', keys), entries);
    }

    internal static CinemetaEntry? ParseMovie(JsonElement row, int year, string id)
    {
        if (Value(row, "type") != "movie" || !Regex.IsMatch(id, @"^tt\d{6,12}$")) return null;
        var claimed = Value(row, "imdb_id");
        if (claimed.Length > 0 && id != claimed) return null;
        var title = Value(row, "name").Trim();
        if (title.Length is < 1 or > 200) return null;
        string date = Value(row, "released");
        // A year alone or a missing date cannot establish the film's position in a chronological wall.
        if (date.Length < 10 || !DateOnly.TryParseExact(date[..10], "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var released) ||
            date.Length != 10 && !(date[10] == 'T' && DateTimeOffset.TryParse(date, CultureInfo.InvariantCulture, DateTimeStyles.RoundtripKind, out _)) ||
            released.Year != year) return null;
        foreach (var key in new[] { "year", "releaseInfo" })
            if (Value(row, key) is { Length: > 0 } stored && stored != year.ToString(CultureInfo.InvariantCulture)) return null;

        if (!Uri.TryCreate(Value(row, "poster"), UriKind.Absolute, out var poster) || poster.Scheme != "https" ||
            poster.UserInfo.Length > 0 || poster.IsLoopback || Value(row,"posterShape") is "landscape" or "square") return null;
        var genres = new HashSet<string>(StringComparer.Ordinal);
        if (row.TryGetProperty("genres", out var genreList) || row.TryGetProperty("genre", out genreList))
            if (genreList.ValueKind == JsonValueKind.Array)
                foreach (var g in genreList.EnumerateArray().Where(g => g.ValueKind == JsonValueKind.String))
                    genres.Add(NewMovieFeed.NormalizeGenre(g.GetString()!));
        string rating = Value(row, "imdbRating");
        var movie = new Movie { Id = id, ImdbId = id, Title = title, Year = released.Year, PosterUrl = poster.AbsoluteUri, Overview = Value(row, "description") };
        var card = new GoogleMovieCard(movie, Value(row,"runtime"), Value(row,"certification"),
            decimal.TryParse(rating, NumberStyles.AllowDecimalPoint, CultureInfo.InvariantCulture, out var score) && score is > 0 and <= 10 ? rating + "/10" : "")
            { ReleaseDate = released };
        return new CinemetaEntry(card, genres);
    }

    private static string Value(JsonElement item, string property) =>
        item.ValueKind == JsonValueKind.Object && item.TryGetProperty(property, out var v) && v.ValueKind is JsonValueKind.String or JsonValueKind.Number
            ? v.ToString() : "";
}

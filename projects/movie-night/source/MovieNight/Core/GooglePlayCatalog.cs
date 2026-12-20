using System.Globalization;
using System.Net;
using System.Runtime.CompilerServices;
using System.Text.RegularExpressions;
using HtmlAgilityPack;

[assembly: InternalsVisibleTo("Frame.GooglePlayChecks")]

namespace Frame.Core;

public static class GooglePlayCatalog
{
    private static readonly HttpClient Http = new(new HttpClientHandler { AutomaticDecompression = DecompressionMethods.All })
    { Timeout = TimeSpan.FromSeconds(9) };
    private static readonly GooglePlayProvider Provider = new((uri, ct) => Http.GetStringAsync(uri, ct));
    public static Task<IReadOnlyList<GoogleMovieCard>> GetCardsAsync(string query, CancellationToken ct = default) =>
        Provider.GetCardsAsync(query, ct);
}

internal sealed class GooglePlayProvider(Func<Uri, CancellationToken, Task<string>> fetch)
{
    private static readonly Uri Store = new("https://play.google.com");
    private const string Home = "/store/movies?hl=en&gl=US";
    private const int ShelfSize = 8;
    private const RegexOptions Ignore = RegexOptions.CultureInvariant | RegexOptions.IgnoreCase;
    private readonly SemaphoreSlim _requests = new(4, 4);
    private readonly Cache<IReadOnlyList<Candidate>> _lists = new(48, TimeSpan.FromMinutes(20));
    private readonly Cache<Detail> _details = new(320, TimeSpan.FromHours(8));
    private readonly Cache<IReadOnlyList<GoogleMovieCard>> _shelves = new(48, TimeSpan.FromMinutes(20));

    private sealed record Candidate(string Id, Uri Url, string Title, string Poster);
    private sealed record Detail(GoogleMovieCard Card, HashSet<string> Categories);
    private sealed record Genre(string Id, string Search);
    private static Genre? GenreFor(string q) => q switch
    {
        "best action movies" or "action" or "action movies" => new("1", "action movies"),
        "best comedy movies" or "comedy" or "comedy movies" => new("4", "comedy"),
        "best thriller movies" or "thrillers" or "thriller movies" => new("36", "thriller"),
        "best science fiction movies" or "sci fi" or "sci fi movies" or "science fiction movies" => new("13", "science fiction"),
        _ => null
    };

    internal async Task<IReadOnlyList<GoogleMovieCard>> GetCardsAsync(string query, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        string key = ReleaseRanking.Normalize(query ?? "");
        if (_shelves.TryGet(key, out var saved)) return saved;
        bool home = key is "" or "movies to watch" or "popular movies" or "for you";
        var genre = GenreFor(key);
        int year = 0;
        string term = key;
        if (!home && genre is null)
        {
            var dated = Regex.Match(term, @"^(.+) ((?:18[89]|19\d|20\d)\d)$");
            if (dated.Success) { term = dated.Groups[1].Value; year = int.Parse(dated.Groups[2].Value, CultureInfo.InvariantCulture); }
            if (term.Length is 0 or > 180) return [];
        }

        IEnumerable<Candidate> candidates;
        if (home) candidates = await ListingAsync(Home, ct).ConfigureAwait(false);
        else if (genre is not null)
        {
            // The genre charts are hydrated in the Play website. The public title pages expose the
            // actual genre tags. Blend popular titles and Play search, then require that detail tag.
            var popular = ListingAsync(Home, ct);
            var searched = ListingAsync(SearchUrl(genre.Search), ct);
            await Task.WhenAll(popular, searched).ConfigureAwait(false);
            var first = await popular.ConfigureAwait(false);
            var second = await searched.ConfigureAwait(false);
            var mixed = new List<Candidate>();
            for (int i = 0; i < Math.Max(first.Count, second.Count); i++)
            {
                if (i < first.Count) mixed.Add(first[i]);
                if (i < second.Count) mixed.Add(second[i]);
            }
            candidates = mixed;
        }
        else
        {
            var found = await ListingAsync(SearchUrl(term), ct).ConfigureAwait(false);
            candidates = found.Select(c => (Item: c, Name: ReleaseRanking.Normalize(c.Title)))
                .Where(x => TitleMatches(x.Name, term)).OrderByDescending(x => x.Name == term).Select(x => x.Item);
        }

        var cards = new List<GoogleMovieCard>();
        var identities = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (var batch in candidates.DistinctBy(c => c.Id).Take(40).Chunk(4))
        {
            ct.ThrowIfCancellationRequested();
            var matches = await Task.WhenAll(batch.Select(c => DetailAsync(c, ct))).ConfigureAwait(false);
            foreach (var result in matches)
            {
                if (result == null || genre != null && !result.Categories.Contains(genre.Id)) continue;
                var card = result.Card;
                if (year != 0 && card.Movie.Year != year || !identities.Add(card.Movie.Identity)) continue;
                cards.Add(card);
                if (cards.Count == ShelfSize) break;
            }
            if (cards.Count == ShelfSize) break;
        }
        if (cards.Count != 0) _shelves.Put(key, cards.ToArray());
        return cards;
    }

    private static bool TitleMatches(string name, string term) =>
        (" " + name + " ").Contains(" " + term + " ", StringComparison.Ordinal);

    private static string SearchUrl(string text) => "/store/search?c=movies&hl=en&gl=US&q=" + Uri.EscapeDataString(text);

    private async Task<IReadOnlyList<Candidate>> ListingAsync(string path, CancellationToken ct)
    {
        if (_lists.TryGet(path, out var hits)) return hits;
        string? html = await ReadAsync(new Uri(Store, path), ct).ConfigureAwait(false);
        if (string.IsNullOrEmpty(html)) return [];
        var doc = new HtmlDocument();
        doc.LoadHtml(html);
        var sections = doc.DocumentNode.Descendants("section").Select(n => (Node: n, Header: Text(n.Descendants("header").FirstOrDefault())));
        var section = path == Home ? sections.FirstOrDefault(s => s.Header.Contains("Most popular on Google TV", StringComparison.OrdinalIgnoreCase) ||
            s.Header.Equals("Top selling", StringComparison.OrdinalIgnoreCase)).Node : sections.FirstOrDefault(s => s.Header == "Movies").Node;
        if (section == null) return [];
        var list = new List<Candidate>();
        foreach (var anchor in section.Descendants("a"))
        {
            string href = WebUtility.HtmlDecode(anchor.GetAttributeValue("href", ""));
            if (!Uri.TryCreate(Store, href, out var url) || !IsDetailLink(url)) continue;
            string id = System.Web.HttpUtility.ParseQueryString(url.Query)["id"] ?? "";
            string title = Clean(anchor.Descendants().FirstOrDefault(n => n.Attributes["title"] != null)?.GetAttributeValue("title", ""));
            if (!Regex.IsMatch(id, @"^[A-Za-z0-9_.-]{1,120}$") || title.Length is 0 or > 170 || IsBundle(title)) continue;
            var poster = SafePoster(anchor.Descendants("img").FirstOrDefault(n => n.GetAttributeValue("itemprop","") == "image")?.GetAttributeValue("src",""));
            var detailUrl = new UriBuilder(url) { Query = "id=" + Uri.EscapeDataString(id) + "&hl=en&gl=US", Fragment = "" }.Uri;
            list.Add(new Candidate(id, detailUrl, title, poster));
        }
        var unique = list.DistinctBy(x => x.Id).ToArray();
        if (unique.Length > 0) _lists.Put(path, unique);
        return unique;
    }

    private static bool IsDetailLink(Uri uri) => uri.Scheme == "https" && uri.Host == "play.google.com" && uri.IsDefaultPort && uri.UserInfo.Length == 0 &&
        (uri.AbsolutePath == "/store/movies/details" || uri.AbsolutePath.StartsWith("/store/movies/details/", StringComparison.Ordinal));

    private static bool IsBundle(string name) => Regex.IsMatch(name,
        @"\b(?:bundle|box[ -]?set|double feature|trilogy|quadrilogy|(?:film|movie)[ -]collection|(?:\d+|two|three|four|five|six)[ -](?:films?|movies?|pack)|season\s+\d+)\b", Ignore);

    private async Task<Detail?> DetailAsync(Candidate candidate, CancellationToken ct)
    {
        if (_details.TryGet(candidate.Id, out var cached)) return cached;
        string? html = await ReadAsync(candidate.Url, ct).ConfigureAwait(false);
        if (string.IsNullOrEmpty(html)) return null;
        var doc = new HtmlDocument();
        doc.LoadHtml(html);
        var root = doc.DocumentNode;
        var canonical = root.SelectSingleNode("//link[@rel='canonical']")?.GetAttributeValue("href", "");
        if (!Uri.TryCreate(WebUtility.HtmlDecode(canonical), UriKind.Absolute, out var uri) || !IsDetailLink(uri) ||
            System.Web.HttpUtility.ParseQueryString(uri.Query)["id"] != candidate.Id) return null;
        if (!root.Descendants("h2").Any(n => Text(n).Equals("About this movie", StringComparison.OrdinalIgnoreCase))) return null;
        string title = Text(root.Descendants("h1").FirstOrDefault());
        if (title.Length is < 1 or > 170 || IsBundle(title) || ReleaseRanking.Normalize(title) != ReleaseRanking.Normalize(candidate.Title)) return null;

        var duration = root.SelectSingleNode("//meta[@itemprop='duration']");
        var header = duration?.ParentNode ?? root.Descendants("div").FirstOrDefault(n => n.HasClass("ulKokd"));
        var identity = Regex.Match(Text(header), @"^(?<year>18[89]\d|19\d\d|20\d\d)(?:\s*[•·]\s*(?<minutes>\d{1,4})\s*(?:min(?:ute)?s?))?$", Ignore);
        if (!identity.Success) return null;
        int year = int.Parse(identity.Groups["year"].Value, CultureInfo.InvariantCulture);
        if (year < 1888) return null;
        // A restored edition may list the storefront release year next to an older film year in its title.
        if (Regex.Matches(title, @"\((?<date>18[89]\d|19\d\d|20\d\d)\)").Any(m =>
            int.Parse(m.Groups["date"].Value, CultureInfo.InvariantCulture) != year)) return null;
        title = Regex.Replace(title, @"\s*\(" + year + @"\)\s*$", "").Trim();
        if (title.Length == 0) return null;

        string overview = Clean(root.SelectSingleNode("//meta[@property='og:description']")?.GetAttributeValue("content",""));
        var poster = SafePoster(root.SelectSingleNode("//meta[@property='og:image']")?.GetAttributeValue("content",""));
        if (poster.Length == 0) poster = candidate.Poster;
        string certificate = Text(root.SelectSingleNode("//*[@itemprop='contentRating']"));
        string stars = root.SelectSingleNode("//*[@itemprop='starRating']//*[@aria-label]")?.GetAttributeValue("aria-label","") ?? "";
        var rating = Regex.Match(stars, @"\bRated\s+(?<score>[0-5](?:[.]\d+)?)\s+stars? out of five", Ignore);
        string runtime = identity.Groups["minutes"].Value + " min";
        var originalTitle = Regex.Replace(title, @"\s*\((?:unrated|unrated version|extended (?:cut|edition)|director['’]s cut|original [\p{L} -]+ version|[\p{L} -]+ dub(?:bed)?)\)$", "", Ignore).Trim();
        var movie = new Movie { Title = title, Year = year, PosterUrl = poster, Overview = overview,
            AlternativeTitles = originalTitle.Length > 0 && originalTitle != title ? [originalTitle] : [] };
        var card = new GoogleMovieCard(movie, identity.Groups["minutes"].Success ? runtime : "", certificate,
            rating.Success ? rating.Groups["score"].Value + "/5" : "");
        var categories = root.Descendants("a").Select(n => Regex.Match(n.GetAttributeValue("href",""), @"^/store/movies/category/(\d+)(?:[/?#]|$)"))
            .Where(m => m.Success).Select(m => m.Groups[1].Value).ToHashSet(StringComparer.Ordinal);
        var detail = new Detail(card, categories);
        _details.Put(candidate.Id, detail);
        return detail;
    }

    private async Task<string?> ReadAsync(Uri uri, CancellationToken ct)
    {
        await _requests.WaitAsync(ct).ConfigureAwait(false);
        try { return await fetch(uri, ct).ConfigureAwait(false); }
        catch (HttpRequestException) { return null; }
        catch (OperationCanceledException) when (!ct.IsCancellationRequested) { return null; }
        finally { _requests.Release(); }
    }

    private static string SafePoster(string? value) => Uri.TryCreate(WebUtility.HtmlDecode(value), UriKind.Absolute, out var uri) &&
        uri.Scheme == "https" && uri.UserInfo.Length == 0 && uri.Host.EndsWith(".googleusercontent.com", StringComparison.OrdinalIgnoreCase)
        ? uri.AbsoluteUri : "";
    private static string Text(HtmlNode? node) => Clean(node?.InnerText);
    private static string Clean(string? value) => Regex.Replace(WebUtility.HtmlDecode(value ?? ""), @"\s+", " ").Trim();

    private sealed class Cache<T>(int capacity, TimeSpan ttl) where T : class
    {
        private readonly Dictionary<string, (DateTimeOffset Added, T Value)> _entries = new(StringComparer.Ordinal);
        public bool TryGet(string key, out T value)
        {
            lock (_entries)
            {
                if (_entries.TryGetValue(key, out var item) && DateTimeOffset.UtcNow - item.Added < ttl) { value = item.Value; return true; }
                _entries.Remove(key);
                value = null!;
                return false;
            }
        }
        public void Put(string key, T value)
        {
            lock (_entries)
            {
                if (!_entries.ContainsKey(key) && _entries.Count >= capacity)
                    _entries.Remove(_entries.MinBy(e => e.Value.Added).Key);
                _entries[key] = (DateTimeOffset.UtcNow, value);
            }
        }
    }
}

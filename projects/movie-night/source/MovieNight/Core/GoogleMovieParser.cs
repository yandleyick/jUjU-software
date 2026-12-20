using System.Net;
using System.Text.Json;
using System.Text.RegularExpressions;
using HtmlAgilityPack;

namespace Frame.Core;

public static class GoogleMovieParser
{
    private const RegexOptions Ignore = RegexOptions.IgnoreCase | RegexOptions.CultureInvariant;

    public static Movie? Parse(string html, Uri currentUri)
    {
        if (string.IsNullOrWhiteSpace(html) || !currentUri.IsAbsoluteUri || currentUri.Scheme != "https") return null;
        var isImdb = Regex.IsMatch(currentUri.Host, @"^(?:www\.|m\.)?imdb\.com$", Ignore) &&
            Regex.IsMatch(currentUri.AbsolutePath, @"^/(?:[a-z]{2}(?:-[a-z]{2})?/)?title/tt\d{6,12}/?$", Ignore);
        var isGoogle = Regex.IsMatch(currentUri.Host, @"^(?:www\.)?google\.(?:com|[a-z]{2}|(?:co|com)\.[a-z]{2})$", Ignore) &&
            currentUri.AbsolutePath.TrimEnd('/') == "/search";
        if (!isGoogle && !isImdb) return null;
        var doc = new HtmlDocument();
        doc.LoadHtml(html);
        var root = doc.DocumentNode;
        if (isImdb) return ImdbDetail(root, currentUri);
        var query = QueryValue(currentUri, "q");
        var panel = PanelMovie(root, query);
        var structured = StructuredMovies(root).Where(x => QueryMatches(query, x) ||
            (panel is not null && SameMovie(x, panel))).DistinctBy(x => (ReleaseRanking.Normalize(x.Title), x.Year)).ToList();
        if (structured.Count > 1) return null;
        if (panel is not null && structured.Count == 1 && !SameMovie(panel, structured[0])) return null;
        var organic = ImdbResults(root).Where(x => panel is not null ? SameMovie(panel, x) : QueryMatches(query, x))
            .DistinctBy(x => x.ImdbId).ToList();
        if (organic.Count > 1 && panel is null && structured.Count == 0) return null;
        var movie = panel ?? structured.SingleOrDefault() ?? organic.SingleOrDefault();
        if (movie is null) return null;
        var metadata = structured.FirstOrDefault();
        var ids = new[] { movie.ImdbId, metadata?.ImdbId, organic.Count == 1 && SameMovie(movie, organic[0]) ? organic[0].ImdbId : null }
            .Where(x => x is not null).Distinct(StringComparer.OrdinalIgnoreCase).ToList();
        if (ids.Count > 1) return null;
        return movie with
        {
            ImdbId = ids.FirstOrDefault(),
            OriginalLanguage = First(movie.OriginalLanguage, metadata?.OriginalLanguage),
            PosterUrl = First(movie.PosterUrl, metadata?.PosterUrl),
            Overview = First(movie.Overview, metadata?.Overview),
            AlternativeTitles = movie.AlternativeTitles.Concat(metadata?.AlternativeTitles ?? [])
                .Where(x => x != movie.Title).Distinct(StringComparer.OrdinalIgnoreCase).ToList()
        };
    }

    private static Movie? ImdbDetail(HtmlNode root, Uri currentUri)
    {
        var id = ImdbId(currentUri.AbsoluteUri);
        var entities = StructuredMovies(root).DistinctBy(x => (x.Title, x.Year, x.ImdbId)).ToList();
        if (id is null || entities.Count != 1) return null;
        var movie = entities[0];
        if (movie.ImdbId is not null && movie.ImdbId != id) return null;
        var canonical = Node(root, "//link[@rel='canonical']")?.GetAttributeValue("href", "");
        if (!string.IsNullOrWhiteSpace(canonical) && ImdbId(canonical) != id) return null;
        var languageRow = Node(root, "//*[@data-testid='title-details-languages']");
        var languageCodes = languageRow is null ? [] : Nodes(languageRow, ".//a").Select(x => Language(Text(x)))
            .Where(x => x.Length > 0).Distinct().ToArray();
        var original = Text(Node(root, "//*[@data-testid='hero-title-block__original-title']"));
        original = Regex.Replace(original, @"^Original title\s*:\s*", "", Ignore);
        return movie with
        {
            ImdbId = id,
            OriginalLanguage = First(movie.OriginalLanguage, languageCodes is [var single] ? single : ""),
            AlternativeTitles = movie.AlternativeTitles.Append(original).Where(x => x.Length > 0 && x != movie.Title).Distinct().ToList()
        };
    }

    private static Movie? PanelMovie(HtmlNode root, string query)
    {
        var titles = Nodes(root, "//*[@data-attrid='title' or @data-attrid='kc:/film/film:title' or contains(concat(' ',normalize-space(@class),' '),' kno-ecr-pt ')]");
        var movies = new List<Movie>();
        foreach (var node in titles)
        {
            if (InList(node)) continue;
            var heading = Text(node);
            if (heading.Length is < 1 or > 170) continue;
            // Google sometimes puts the panel header outside the right-hand facts column.
            var scope = node.AncestorsAndSelf().Take(10).FirstOrDefault(x =>
                x.NodeType == HtmlNodeType.Element && x.Name != "html" && x.Name != "body" &&
                Node(x, ".//*[@data-attrid='subtitle' or contains(@data-attrid,'film:release date') or contains(@data-attrid,'film:initial release date')]") is not null);
            if (scope is null) continue;
            var subtitle = Text(Node(scope, ".//*[@data-attrid='subtitle']"));
            var filmFacts = Nodes(scope, ".//*[starts-with(@data-attrid,'kc:/film/film:')]").ToArray();
            var releaseDate = ReadFact(filmFacts, "release date");
            var year = Year(subtitle);
            if (year == 0) year = Year(releaseDate);
            if (year == 0 || Regex.IsMatch(subtitle, @"\b(?:seasons?|episodes?|TV series|television series|video game|album|novel|book)\b", Ignore)) continue;
            var filmType = filmFacts.Length > 0 || Regex.IsMatch(subtitle,
                @"\b(?:film|movie|documentary|кинофильм|фильм)\b|\b\d{1,3}\s*(?:h|hrs?|mins?|minutes?)\b", Ignore);
            if (!filmType) continue;
            var broadPanel = node.AncestorsAndSelf().FirstOrDefault(x => x.Id == "rhs" || x.HasClass("kp-wholepage") ||
                x.HasClass("kp-wholepage-osrp") || x.HasClass("knowledge-panel"));
            if (broadPanel is not null && !ReferenceEquals(broadPanel, scope))
                filmFacts = Nodes(broadPanel, ".//*[starts-with(@data-attrid,'kc:/film/film:')]").Where(x => !InList(x)).ToArray();
            var language = ReadFact(filmFacts, "original language");
            var originalName = ReadFact(filmFacts, "original title");
            var poster = Node(scope, ".//*[@data-attrid='image' or contains(@data-attrid,'poster')]//img");
            poster ??= broadPanel is null ? null : Node(broadPanel, ".//*[@data-attrid='image' or contains(@data-attrid,'poster')]//img");
            var posterUrl = SafeImage(poster?.GetAttributeValue("src", ""));
            if (posterUrl.Length == 0)
            {
                var caption = "^" + @"(?:image of\s+)?" + Regex.Escape(heading) + @"\s*\(" + year + @"\)(?:\s|$)";
                posterUrl = Nodes(root, ".//img[@alt and @src]").Where(x => Regex.IsMatch(x.GetAttributeValue("alt",""), caption, Ignore))
                    .Select(x => SafeImage(x.GetAttributeValue("src",""))).FirstOrDefault(x => x.Length > 0) ?? "";
            }
            var links = Nodes(scope, ".//a[@href]").Where(x => !InList(x))
                .Select(x => ImdbId(x.GetAttributeValue("href", ""))).OfType<string>().Distinct().ToList();
            movies.Add(new Movie { Title = heading, Year = year, OriginalLanguage = Language(language),
                AlternativeTitles = originalName.Length > 0 ? [originalName] : [], ImdbId = links.Count == 1 ? links[0] : null,
                PosterUrl = posterUrl, Overview = ReadFact(filmFacts, "description") });
        }
        var unique = movies.DistinctBy(x => (ReleaseRanking.Normalize(x.Title), x.Year)).ToList();
        if (unique.Count <= 1) return unique.FirstOrDefault();
        var matching = unique.Where(x => QueryMatches(query, x)).ToList();
        return matching.Count == 1 ? matching[0] : null;
    }

    private static IEnumerable<Movie> StructuredMovies(HtmlNode root)
    {
        var result = new List<Movie>();
        foreach (var script in Nodes(root, "//script[@type='application/ld+json']"))
        {
            try
            {
                using var json = JsonDocument.Parse(script.InnerHtml);
                foreach (var entity in Entities(json.RootElement))
                {
                    var title = Property(entity, "name");
                    var year = Year(First(Property(entity, "dateCreated"), Property(entity, "datePublished"), Property(entity, "releaseDate")));
                    if (title.Length is < 1 or > 170 || year == 0) continue;
                    var ids = Strings(entity, "sameAs").Concat(Strings(entity, "@id")).Concat(Strings(entity, "url"))
                        .Select(ImdbId).OfType<string>().Distinct().ToList();
                    var language = Strings(entity, "inLanguage").Select(Language).Where(x => x.Length > 0).Distinct().ToArray();
                    result.Add(new Movie { Title = title, Year = year, ImdbId = ids.Count == 1 ? ids[0] : null,
                        OriginalLanguage = language.Length == 1 ? language[0] : "", PosterUrl = SafeImage(Property(entity, "image")),
                        AlternativeTitles = Strings(entity, "alternateName").ToList(), Overview = Property(entity, "description") });
                }
            }
            catch (JsonException) { /* Ignore an unrelated malformed block. */ }
        }
        return result;
    }

    private static IEnumerable<JsonElement> Entities(JsonElement entity)
    {
        if (entity.ValueKind == JsonValueKind.Array)
        {
            foreach (var child in entity.EnumerateArray())
                foreach (var movie in Entities(child)) yield return movie;
        }
        if (entity.ValueKind != JsonValueKind.Object) yield break;
        if (Strings(entity, "@type").Any(x => x.Equals("Movie", StringComparison.OrdinalIgnoreCase) || x == "https://schema.org/Movie"))
            yield return entity;
        foreach (var property in new[] { "@graph", "mainEntity" })
            if (entity.TryGetProperty(property, out var node))
                foreach (var movie in Entities(node)) yield return movie;
    }

    private static IEnumerable<string> Strings(JsonElement entity, string key)
    {
        if (!entity.TryGetProperty(key, out var value)) yield break;
        var children = value.ValueKind == JsonValueKind.Array ? value.EnumerateArray().ToArray() : [value];
        foreach (var child in children)
        {
            if (child.ValueKind == JsonValueKind.String) yield return Clean(child.GetString());
            if (child.ValueKind == JsonValueKind.Object)
                foreach (var prop in new[] { "url", "contentUrl", "name", "@value" })
                    if (child.TryGetProperty(prop, out var text) && text.ValueKind == JsonValueKind.String)
                    { yield return Clean(text.GetString()); break; }
        }
    }

    private static IEnumerable<Movie> ImdbResults(HtmlNode root)
    {
        foreach (var heading in Nodes(root, "//h3"))
        {
            if (InList(heading)) continue;
            var link = heading.Ancestors("a").FirstOrDefault() ?? heading.Descendants("a").FirstOrDefault();
            var id = ImdbId(link?.GetAttributeValue("href", ""));
            if (id is null) continue;
            var text = Text(heading);
            if (Regex.IsMatch(text, @"\b(?:episode|series|video game|podcast|short series)\b", Ignore)) continue;
            // An organic link only identifies a film when its title carries a single release year.
            var match = Regex.Match(text, @"^(?<title>.+?)\s*\((?:(?:TV Movie|Short|Video)\s+)?(?<year>18[89]\d|19\d\d|20\d\d)\)(?:\s|$|[|⭐★–—-])", Ignore);
            if (!match.Success) continue;
            yield return new Movie { Title = match.Groups["title"].Value.Trim(), Year = Year(match.Groups["year"].Value), ImdbId = id };
        }
    }

    private static bool InList(HtmlNode node) => node.AncestorsAndSelf().Any(x => x.Name is "g-scrolling-carousel" or "g-carousel" ||
        x.GetAttributeValue("role", "") == "listitem" || x.Name == "video" ||
        Regex.IsMatch(x.GetAttributeValue("data-attrid",""), "people_also_search|related|recommendations", Ignore));

    private static string ReadFact(IEnumerable<HtmlNode> facts, string suffix)
    {
        var field = facts.FirstOrDefault(x => x.GetAttributeValue("data-attrid","").EndsWith(suffix, StringComparison.OrdinalIgnoreCase));
        var text = Text(field);
        var colon = text.IndexOf(':');
        return colon >= 0 ? text[(colon+1)..].Trim() : text;
    }

    internal static string? ImdbId(string? url)
    {
        if (string.IsNullOrWhiteSpace(url)) return null;
        var raw = WebUtility.HtmlDecode(url);
        if (raw.StartsWith("/url?", StringComparison.Ordinal)) raw = "https://www.google.com" + raw;
        if (!Uri.TryCreate(raw, UriKind.Absolute, out var uri)) return null;
        if (uri.AbsolutePath == "/url" && Regex.IsMatch(uri.Host, @"^(www\.)?google\.", Ignore))
        {
            var target = First(QueryValue(uri, "url"), QueryValue(uri, "q"));
            if (!Uri.TryCreate(target, UriKind.Absolute, out uri)) return null;
        }
        if (uri.Scheme is not ("http" or "https") || !(uri.Host == "imdb.com" || uri.Host.EndsWith(".imdb.com", StringComparison.OrdinalIgnoreCase))) return null;
        var match = Regex.Match(uri.AbsolutePath, @"^/(?:[a-z]{2}(?:-[a-z]{2})?/)?title/(tt\d{6,12})(?:/|$)", Ignore);
        return match.Success ? match.Groups[1].Value.ToLowerInvariant() : null;
    }

    private static bool QueryMatches(string query, Movie movie)
    {
        var normalized = ReleaseRanking.Normalize(query);
        foreach (var title in movie.AlternativeTitles.Append(movie.Title))
        {
            var name = ReleaseRanking.Normalize(title);
            if (name.Length == 0) continue;
            // Remove only surrounding selectors so names such as "The Movie" or "1917" stay intact.
            if (Regex.IsMatch(normalized, @"^(?:(?:film|movie|watch|imdb|the film) )*" + Regex.Escape(name) +
                @"(?: (?:" + movie.Year + @"|film|movie|imdb|película|фильм))*$", Ignore)) return true;
        }
        return false;
    }

    private static bool SameMovie(Movie a, Movie b) => a.Year == b.Year && a.AlternativeTitles.Append(a.Title)
        .Select(ReleaseRanking.Normalize).Intersect(b.AlternativeTitles.Append(b.Title).Select(ReleaseRanking.Normalize)).Any();
    private static string Language(string value) => First(MovieLanguages.Code(value),
        MovieLanguages.Find(value).Distinct().Take(2).ToArray() is [var one] ? one : "");
    private static int Year(string text) => Regex.Match(text, @"\b(18[89]\d|19\d\d|20\d\d)\b") is { Success: true } m ? int.Parse(m.Value) : 0;
    private static string SafeImage(string? value) => Uri.TryCreate(WebUtility.HtmlDecode(value), UriKind.Absolute, out var uri) && uri.Scheme == "https" ? uri.AbsoluteUri : "";
    private static string QueryValue(Uri uri, string name) => System.Web.HttpUtility.ParseQueryString(uri.Query)[name] ?? "";
    private static string Property(JsonElement value, string name) => Strings(value, name).FirstOrDefault() ?? "";
    private static string First(params string?[] values) => values.FirstOrDefault(x => !string.IsNullOrWhiteSpace(x)) ?? "";
    private static HtmlNode? Node(HtmlNode root, string xpath) => root.SelectSingleNode(xpath);
    private static IEnumerable<HtmlNode> Nodes(HtmlNode root, string xpath) => (IEnumerable<HtmlNode>?)root.SelectNodes(xpath) ?? [];
    private static string Text(HtmlNode? node) => Clean(node?.InnerText);
    private static string Clean(string? text) => Regex.Replace(WebUtility.HtmlDecode(text ?? ""), @"\s+", " ").Trim();
}

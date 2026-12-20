using System.Buffers.Text;
using System.Globalization;
using System.Net;
using System.Text.RegularExpressions;
using HtmlAgilityPack;

namespace Frame.Core;

public sealed record GoogleMovieCard(Movie Movie, string Runtime, string Certificate, string Rating)
{
    public DateOnly? ReleaseDate { get; init; }
}

public static class GoogleCarouselParser
{
    private const RegexOptions Ignore = RegexOptions.CultureInvariant | RegexOptions.IgnoreCase;
    private static readonly Regex Duration = new(
        @"^(?:\d{1,2}\s*(?:h|hr|hrs|hours?)(?:\s*\d{1,2}\s*(?:m|mins?|minutes?))?|\d{1,3}\s*(?:m|mins?|minutes?))$", Ignore);
    private static readonly Regex Television = new(@"\b(?:seasons?|episodes?|(?:tv|television|limited)\s+(?:series|shows?)|series premiere|miniseries)\b", Ignore);

    public static IReadOnlyList<GoogleMovieCard> Parse(string html, Uri currentUri)
    {
        if (string.IsNullOrWhiteSpace(html) || !currentUri.IsAbsoluteUri || currentUri.Scheme != "https" ||
            !Regex.IsMatch(currentUri.Host, @"^(?:www\.)?google\.(?:com|[a-z]{2}|(?:co|com)\.[a-z]{2})$", Ignore) ||
            currentUri.AbsolutePath.TrimEnd('/') != "/search") return [];

        var document = new HtmlDocument();
        document.LoadHtml(html);
        var cards = new Dictionary<(string Title, int Year), GoogleMovieCard>();
        foreach (var node in document.DocumentNode.Descendants("div").Where(n => n.HasClass("W5Owqc")))
        {
            var card = ReadEntertainmentCard(node);
            if (card == null) continue;
            var key = (ReleaseRanking.Normalize(card.Movie.Title), card.Movie.Year);
            if (!cards.TryGetValue(key, out var earlier)) cards.Add(key, card);
            else if (earlier.Movie.PosterUrl.Length == 0 && card.Movie.PosterUrl.Length > 0)
                cards[key] = earlier with { Movie = earlier.Movie with { PosterUrl = card.Movie.PosterUrl } };
        }
        return cards.Values.ToArray();
    }

    private static GoogleMovieCard? ReadEntertainmentCard(HtmlNode node)
    {
        // Google's entertainment card also represents television. Keep the title, year, and type evidence
        // within one metadata block; an organic result or an adjacent card cannot supply a missing field.
        var facts = node.Descendants("div").Where(x => x.HasClass("Vod43d")).Take(2).ToArray();
        if (facts is not [var group]) return null;
        var titles = group.Descendants().Where(x => x.HasClass("UOyaYc")).Take(2).ToArray();
        var years = group.Descendants("span").Where(x => x.HasClass("pGLg7d")).Take(2).ToArray();
        if (titles is not [var titleNode] || years is not [var yearNode]) return null;
        string title = Text(titleNode);
        var yearText = Text(yearNode);
        if (title.Length is < 1 or > 170 || yearText.Length != 4 ||
            !int.TryParse(yearText, NumberStyles.None, CultureInfo.InvariantCulture, out var year) || year is < 1888 or > 2099) return null;

        var fields = yearNode.ParentNode.ChildNodes.Where(n => n.NodeType == HtmlNodeType.Element).Select(Text).ToArray();
        if (fields.Any(t => Television.IsMatch(t))) return null;
        string runtime = fields.FirstOrDefault(t => Duration.IsMatch(t)) ?? "";
        string certificate = Text(yearNode.ParentNode.Descendants().FirstOrDefault(x => x.HasClass("r4KZAb")));
        bool movieLabel = fields.Any(t => Regex.IsMatch(t, @"\b(?:film|movie|documentary)\b", Ignore));
        if (runtime.Length == 0 && !movieLabel && !Regex.IsMatch(certificate, "^(G|PG|PG-13|R|NC-17)$", Ignore)) return null;
        var rating = group.Descendants().Where(n => n.HasClass("JeWan")).Select(Text)
            .FirstOrDefault(t => Regex.IsMatch(t, @"^(?:10(?:\.0+)?|[0-9](?:\.[0-9]+)?)/10$")) ?? "";
        var movie = new Movie { Title = title, Year = year, PosterUrl = Poster(node) };
        return new GoogleMovieCard(movie, runtime, certificate, rating);
    }

    private static string Poster(HtmlNode card)
    {
        // Foreground artwork sits over a blurred background. Rating badges and service logos live in the metadata block.
        var art = card.Descendants("div").FirstOrDefault(n => n.HasClass("knDt6b"));
        if (art is null) return "";
        foreach (var img in art.Descendants("img").OrderByDescending(n => n.HasClass("HkNHyd")))
        {
            if (img.GetAttributeValue("aria-hidden", "") == "true" || img.HasClass("X09rvc")) continue;
            foreach (var attr in new[] { "data-src", "src" })
            {
                string value = WebUtility.HtmlDecode(img.GetAttributeValue(attr, "")).Trim();
                if (Uri.TryCreate(value, UriKind.Absolute, out var uri) && uri.Scheme == "https" && uri.UserInfo.Length == 0)
                    return uri.AbsoluteUri;
                if (value.Length is < 32 or > 1_400_000) continue;
                bool jpeg = value.StartsWith("data:image/jpeg;base64,/9j/", StringComparison.OrdinalIgnoreCase);
                bool png = value.StartsWith("data:image/png;base64,iVBORw0KGgo", StringComparison.OrdinalIgnoreCase);
                if ((jpeg || png) && Base64.IsValid(value.AsSpan(value.IndexOf(',') + 1))) return value;
            }
        }
        return "";
    }

    private static string Text(HtmlNode? node) => Regex.Replace(WebUtility.HtmlDecode(node?.InnerText ?? ""), @"\s+", " ").Trim();
}

using System.Globalization;
using System.Net;
using System.Text;
using System.Text.RegularExpressions;
using HtmlAgilityPack;

namespace Frame.Core;

public sealed class SourceListingInconclusiveException(string message) : Exception(message);

public sealed class RuTrackerProvider(ISourceBrowser browser) : IReleaseProvider
{
    private static readonly Uri Forum = new("https://rutracker.org/forum/");
    private const RegexOptions Ignore = RegexOptions.IgnoreCase | RegexOptions.CultureInvariant;
    private const int MaxPages = 3;
    private const int MaxDetails = 20;

    public async Task<IReadOnlyList<ReleaseCandidate>> SearchAsync(Movie movie, CancellationToken ct = default)
    {
        var rows = new Dictionary<string, ReleaseCandidate>();
        await foreach (var table in ResultTablesAsync(movie, ct))
            foreach (var row in ReadRows(table, movie, false))
                rows.TryAdd(row.Id, row);
        var topics = rows.Values.OrderByDescending(x => ReleaseRanking.TitleMatches(movie, x.Title))
            .ThenByDescending(x => x.Resolution).ThenByDescending(x => x.Source).ThenByDescending(x => x.Seeders).Take(MaxDetails);
        var details = new List<ReleaseCandidate>();
        var readFailures = 0;
        foreach (var row in topics)
        {
            ct.ThrowIfCancellationRequested();
            try
            {
                var doc = Document(await browser.GetHtmlAsync(new Uri(row.PageUrl), ct));
                CheckAccess(doc);
                var detail = ReadTopic(doc, row, movie);
                if (detail is null) readFailures++;
                else details.Add(detail);
            }
            catch (SourceUnavailableException) { readFailures++; }
            catch (HttpRequestException) { readFailures++; }
        }
        if (details.Count == 0 && readFailures > 0)
            throw new SourceUnavailableException("RuTracker release pages could not be read. Open the source and try again.");
        return ReleaseRanking.Rank(movie, details);
    }

    /// <summary>Checks for a verified, supported movie listing using only RuTracker search and topic HTML.</summary>
    public async Task<bool> HasListingAsync(Movie movie, CancellationToken ct = default)
    {
        ct.ThrowIfCancellationRequested();
        if (string.IsNullOrWhiteSpace(movie.Title) || movie.Year is < 1888 or > 2200) return false;
        var seen = new HashSet<string>(StringComparer.Ordinal);
        var knownIds = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        bool found = false;
        bool unreadable = false;
        await foreach (var table in ResultTablesAsync(movie, ct, requireComplete: true))
        {
            foreach (var row in ReadRows(table, movie, true))
            {
                if (!seen.Add(row.Id)) continue;
                if (seen.Count > MaxDetails)
                    throw new SourceListingInconclusiveException("RuTracker returned too many similar topics to verify this movie.");
                ct.ThrowIfCancellationRequested();
                var doc = Document(await browser.GetHtmlAsync(new Uri(row.PageUrl), ct));
                CheckAccess(doc);
                var detail = ReadTopic(doc, row, movie, listingOnly: true);
                if (detail is null) { unreadable = true; continue; }
                if (detail.IsUnsupported || detail.Year != movie.Year || detail.Resolution is <= 0 or > 2160 || NonFilmTitle(detail.Title, movie) ||
                    !ReleaseRanking.IdentityMatches(movie, detail)) continue;

                // Existence is independent of the current peer count and the download's audio/subtitle requirements.
                if (!string.IsNullOrWhiteSpace(movie.ImdbId)) return true;
                found = true;
                if (detail.ImdbId is not null) knownIds.Add(detail.ImdbId);
                if (knownIds.Count > 1)
                    throw new SourceListingInconclusiveException("Several movies share this title and release year on RuTracker.");
            }
        }
        if (unreadable) throw new SourceListingInconclusiveException("The topic did not identify a matching movie.");
        return found;
    }

    private async IAsyncEnumerable<HtmlNode> ResultTablesAsync(Movie movie,
        [System.Runtime.CompilerServices.EnumeratorCancellation] CancellationToken ct, bool requireComplete = false)
    {
        var queries = movie.AlternativeTitles.Prepend(movie.Title).Where(x => !string.IsNullOrWhiteSpace(x))
            .DistinctBy(ReleaseRanking.Normalize).Take(MaxPages);
        var pages = new Queue<Uri>(queries.Select(x => new Uri(Forum, "tracker.php?nm=" + EncodeSearch(x))));
        var visited = new HashSet<string>();
        while (visited.Count < MaxPages && pages.TryDequeue(out var page))
        {
            ct.ThrowIfCancellationRequested();
            if (!visited.Add(page.AbsoluteUri)) continue;
            var doc = Document(await browser.GetHtmlAsync(page, ct));
            CheckAccess(doc);
            var table = doc.SelectSingleNode("//table[@id='tor-tbl']");
            if (table is null)
            {
                if (NoResults(Plain(doc))) continue;
                throw new SourceUnavailableException("RuTracker’s search results could not be read. Open the source and check its response.");
            }
            yield return table;
            var currentStart = int.TryParse(System.Web.HttpUtility.ParseQueryString(page.Query)["start"], out var start) ? start : 0;
            var next = Nodes(doc, "//a[@href]").Select(a => TrustedLink(a, "tracker.php")).OfType<Uri>()
                .Select(uri => int.TryParse(System.Web.HttpUtility.ParseQueryString(uri.Query)["start"], out var offset) ? offset : 0)
                .Where(offset => offset > currentStart).DefaultIfEmpty().Min();
            if (next > 0)
            {
                var baseQuery = Regex.Replace(page.Query.TrimStart('?'), @"(?:^|&)start=\d+", "");
                pages.Enqueue(new Uri(Forum, $"tracker.php?{baseQuery}&start={next}"));
            }
        }
        if (requireComplete && pages.Any(page => !visited.Contains(page.AbsoluteUri)))
            throw new SourceListingInconclusiveException("RuTracker returned more search pages than could be verified for this movie.");
    }

    private static bool NoResults(string message)
    {
        // The optional "(max: 500)" is a search limit. Read only the number immediately after the count label.
        var counters = Regex.Matches(message, @"Результатов\s+поиска\s*:\s*(?<count>\d+)", Ignore);
        if (counters.Count > 0) return counters.All(m => m.Groups["count"].Value == "0");
        return Regex.IsMatch(message,
            @"поиск(?:а|у)?.{0,40}не найдено|ничего не найдено|торренты не найдены|(?:по (?:вашему )?запросу|раздач[аи]?|результат\w*)[^.!?]{0,95}не найден[оыа]?|no (?:search )?results", Ignore);
    }

    private static IEnumerable<ReleaseCandidate> ReadRows(HtmlNode table, Movie movie, bool lookup)
    {
        bool recognized = false;
        var rows = Nodes(table, ".//tr[td]").ToArray();
        foreach (var row in rows)
        {
            var link = Nodes(row, ".//a[@href]").FirstOrDefault(a =>
                TopicId(a.GetAttributeValue("href", "")) is not null &&
                (a.HasClass("tLink") || a.Ancestors("td").Any(t => t.HasClass("t-title-col"))));
            if (link is null) continue;
            recognized = true;
            var id = TopicId(link.GetAttributeValue("href", ""))!;
            var title = Plain(link);
            var year = ReleaseRanking.YearIn(title);
            if (ReleaseRanking.UnsupportedTitle(title, movie) || movie.Year > 0 && year > 0 && year != movie.Year) continue;
            if (lookup)
            {
                if (NonFilmTitle(title, movie) || Nodes(row, ".//a[@href]").Any(a =>
                    (TrustedLink(a, "viewforum.php") != null || TrustedLink(a, "tracker.php") is { } filter &&
                     System.Web.HttpUtility.ParseQueryString(filter.Query)["f"] != null) && NonFilm(Plain(a)))) continue;
                var ids = Nodes(row, ".//a[@href]").Select(a => GoogleMovieParser.ImdbId(a.GetAttributeValue("href","")))
                    .OfType<string>().Distinct(StringComparer.OrdinalIgnoreCase).ToArray();
                bool matchesRowId = ids is [var imdb] && string.Equals(imdb, movie.ImdbId, StringComparison.OrdinalIgnoreCase);
                if (ids.Length > 1 || ids.Length == 1 && movie.ImdbId != null && !matchesRowId ||
                    !matchesRowId && !ReleaseRanking.TitleMatches(movie, title)) continue;
            }
            var cells = row.SelectNodes("./td");
            var seedCell = cells?.Count >= 7 ? cells[6] : Nodes(row, ".//td").FirstOrDefault(x => x.HasClass("seedmed"));
            var sizeCell = Nodes(row, ".//td").FirstOrDefault(x => x.HasClass("tor-size"));
            long.TryParse(sizeCell?.GetAttributeValue("data-ts_text", ""), out var size);
            var seedText = Plain(seedCell?.SelectSingleNode(".//b") ?? seedCell);
            var seeds = Regex.IsMatch(seedText, @"^\d[\d\s,]*$") &&
                int.TryParse(Regex.Replace(seedText, @"[^0-9]", ""), out var count) ? count : 0;
            yield return new ReleaseCandidate { Id = id, Title = title, Year = year,
                PageUrl = new Uri(Forum, "viewtopic.php?t=" + id).AbsoluteUri,
                Resolution = ReleaseRanking.ResolutionIn(title), Source = ReleaseRanking.SourceIn(title), SizeBytes = size, Seeders = seeds };
        }
        // An authenticated empty search can retain the table's header/summary rows and put its count above the table.
        if (lookup && !recognized && !NoResults(Plain(table.OwnerDocument.DocumentNode)))
            throw new SourceUnavailableException("RuTracker’s result rows could not be recognized.");
    }

    private static bool NonFilmTitle(string heading, Movie movie)
    {
        foreach (var alias in movie.AlternativeTitles.Prepend(movie.Title).Where(x => x.Length > 0))
            heading = Regex.Replace(heading, @"(^|\s/\s)" + Regex.Escape(alias) + @"(?=\s*(?:/|\[|\(|$))", "$1", Ignore);
        return NonFilm(heading);
    }

    internal static bool NonFilm(string text) => Regex.IsMatch(text,
        @"\b(?:soundtracks?|OST|original (?:motion picture |film )?score|саундтрек\w*|саундтрэки?|саундтреки?|музык[аи]\s+(?:к|из)\s+(?:фильм\w*|кино)|trailers?|teasers?|featurettes?|трейлер\w*|тизер\w*|music videos?|видеоклип\w*|audiobooks?|аудиокниг\w*|TV\s*(?:series|episodes?|shows?)|television series|miniseries|episodes?|сериал\w*|сезон\w*|серии|S\d{1,2}(?:[ ._-]?E\d{1,3})?)\b", Ignore);

    public async Task<TorrentDescriptor> ResolveAsync(ReleaseCandidate release, CancellationToken ct = default)
    {
        ct.ThrowIfCancellationRequested();
        if (Uri.TryCreate(release.TorrentUrl, UriKind.Absolute, out var uri) && Trusted(uri, "dl.php") &&
            System.Web.HttpUtility.ParseQueryString(uri.Query)["t"] == release.Id)
        {
            var bytes = await browser.GetBytesAsync(uri, ct);
            if (bytes.Length > 3 && bytes[0] == (byte)'d' && bytes[^1] == (byte)'e')
                return new TorrentDescriptor(bytes, null, release.Title);
            var text = Encoding.UTF8.GetString(bytes, 0, Math.Min(bytes.Length, 256_000));
            CheckAccess(Document(text));
        }
        if (IsMagnet(release.MagnetUri))
            return new TorrentDescriptor(null, release.MagnetUri, release.Title);
        throw new SourceUnavailableException("The selected topic did not provide a usable torrent. Open RuTracker to check its release status.");
    }

    private static ReleaseCandidate? ReadTopic(HtmlNode doc, ReleaseCandidate row, Movie movie, bool listingOnly = false)
    {
        var post = doc.SelectSingleNode("(//*[contains(concat(' ',normalize-space(@class),' '),' post_body ')])[1]");
        if (post is null) return null;
        var fields = ReleaseTracks.Parse(post);
        var imdb = Nodes(post, ".//a[@href]").Select(x => GoogleMovieParser.ImdbId(x.GetAttributeValue("href", "")))
            .OfType<string>().Distinct().ToList();
        var title = Plain(doc.SelectSingleNode("//*[@id='topic-title']"));
        if (title.Length == 0) title = row.Title;
        var year = ReleaseRanking.YearIn(title);
        if (year == 0) year = fields.Year;
        if (year == 0) year = row.Year;
        var resolution = ReleaseRanking.ResolutionIn(title);
        if (resolution == 0) resolution = fields.Resolution;
        var source = ReleaseRanking.SourceIn(title);
        if (source == ReleaseSource.Unknown) source = fields.Source;
        var attach = doc.SelectSingleNode("(//table[contains(concat(' ', normalize-space(@class),' '),' attach ')])[1]");
        // The attachment block may be a sibling of the first post body.
        var area = attach ?? post.Ancestors().FirstOrDefault(x => x.HasClass("post_wrap")) ?? post;
        var magnet = Nodes(area, ".//a[@href]").Select(x => WebUtility.HtmlDecode(x.GetAttributeValue("href","")))
            .FirstOrDefault(IsMagnet) ?? "";
        var download = Nodes(area, ".//a[@href]").Select(x => TrustedLink(x, "dl.php")).OfType<Uri>()
            .FirstOrDefault(x => System.Web.HttpUtility.ParseQueryString(x.Query)["t"] == row.Id);
        // Some topic themes keep the attachment as its own row, beyond the post wrapper.
        download ??= Nodes(doc, "//a[@href]").Select(x => TrustedLink(x, "dl.php")).OfType<Uri>()
            .FirstOrDefault(x => System.Web.HttpUtility.ParseQueryString(x.Query)["t"] == row.Id);
        return row with { Title = title, Year = year, ImdbId = imdb.FirstOrDefault(), Resolution = resolution,
            Source = source, VideoBitrate = fields.Bitrate, HasOriginalAudio = fields.Original,
            HasEnglishSubtitles = fields.EnglishSubs, ForcedSubtitlesOnly = fields.EnglishForcedOnly,
            AudioLanguages = fields.AudioLanguages.ToList(), MagnetUri = magnet, TorrentUrl = download?.AbsoluteUri ?? "",
            IsUnsupported = fields.Unsupported || listingOnly && fields.NonFilmMedia || imdb.Count > 1 || ReleaseRanking.UnsupportedTitle(title, movie) ||
                (row.Year != 0 && year != row.Year) || (fields.Year != 0 && year != fields.Year) ||
                (magnet.Length == 0 && download is null) };
    }

    private static bool IsMagnet(string? uri) =>
        uri is not null && Regex.IsMatch(uri, @"^magnet:\?[^\s]*\bxt=urn:btih:(?:[a-f0-9]{40}|[a-z2-7]{32})(?:&|$)", Ignore);

    private static void CheckAccess(HtmlNode doc)
    {
        if (doc.SelectSingleNode("//input[@name='login_password' or @name='cap_sid']") is not null ||
            Regex.IsMatch(Plain(doc.SelectSingleNode("//title")), @"вход|авторизац|sign in|login", Ignore))
            throw new SourceSignInException("Sign in to RuTracker in the source window, then try again.");
        var title = Plain(doc.SelectSingleNode("//title"));
        if (Regex.IsMatch(title, @"(?:403|429|5\d\d)\b|access denied|forbidden|just a moment|too many requests|checking your browser", Ignore))
            throw new SourceUnavailableException("RuTracker restricted this request. Open its source window to see the response.");
    }

    private static string EncodeSearch(string title)
    {
        Encoding.RegisterProvider(CodePagesEncodingProvider.Instance);
        var encoding = Encoding.GetEncoding(1251, EncoderFallback.ExceptionFallback, DecoderFallback.ExceptionFallback);
        byte[] bytes;
        try { bytes = encoding.GetBytes(title); }
        catch (EncoderFallbackException) { bytes = Encoding.UTF8.GetBytes(title); }
        return string.Concat(bytes.Select(b => char.IsAsciiLetterOrDigit((char)b) ? ((char)b).ToString() : $"%{b:X2}"));
    }

    private static bool Trusted(Uri uri, string name) => uri.Scheme == "https" && uri.IsDefaultPort &&
        uri.Host.Equals(Forum.Host, StringComparison.OrdinalIgnoreCase) && uri.AbsolutePath == "/forum/" + name;
    private static Uri? TrustedLink(HtmlNode a, string name) =>
        Uri.TryCreate(Forum, WebUtility.HtmlDecode(a.GetAttributeValue("href","")), out var uri) && Trusted(uri, name) ? uri : null;
    private static string? TopicId(string href)
    {
        if (!Uri.TryCreate(Forum, WebUtility.HtmlDecode(href), out var uri) || !Trusted(uri,"viewtopic.php")) return null;
        var id = System.Web.HttpUtility.ParseQueryString(uri.Query)["t"];
        return id is not null && Regex.IsMatch(id, @"^\d{1,12}$") ? id : null;
    }
    private static HtmlNode Document(string html) { var doc = new HtmlDocument(); doc.LoadHtml(html); return doc.DocumentNode; }
    private static string Plain(HtmlNode? node) => Regex.Replace(WebUtility.HtmlDecode(node?.InnerText ?? ""), @"\s+", " ").Trim();
    private static IEnumerable<HtmlNode> Nodes(HtmlNode root, string xpath) => (IEnumerable<HtmlNode>?)root.SelectNodes(xpath) ?? [];
}


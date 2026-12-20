using Frame.Core;

if (args is [var pageUrl, var domFile])
{
    var captured = GoogleMovieParser.Parse(File.ReadAllText(domFile), new Uri(pageUrl));
    Console.WriteLine(captured is null ? "No selected movie." :
        $"{captured.Title} ({captured.Year}), IMDb {captured.ImdbId ?? "unknown"}, language {captured.OriginalLanguage}, poster available {captured.PosterUrl.Length > 0}");
    return captured is null ? 1 : 0;
}

// Offline synthetic pages. Neither a Google account nor a RuTracker session participates in these checks.
var checks = 0;
void Expect(bool condition, string name)
{
    if (!condition) throw new InvalidOperationException(name);
    checks++;
}

var current = new Uri("https://www.google.com/search?q=The+Glass+Wharf+2040+film");
var panel = """
<main id="rhs"><div data-attrid="title">The Glass Wharf</div><div data-attrid="subtitle">2040 ‧ Drama ‧ 1h 42m</div>
<div data-attrid="kc:/film/film:original language">Original language: French</div>
<div data-attrid="kc:/film/film:original title">Original title: Le quai de verre</div>
<div data-attrid="image"><img src="https://example.invalid/synthetic.jpg"></div></main>
<a href="https://www.imdb.com/title/tt999999901/"><h3>The Glass Wharf (2040) - IMDb</h3></a>
""";
var selected = GoogleMovieParser.Parse(panel, current);
Expect(selected is { Year: 2040, Title: "The Glass Wharf", ImdbId: "tt999999901", OriginalLanguage: "fr" }, "panel identity and matching IMDb result");
Expect(selected!.AlternativeTitles.Contains("Le quai de verre") && selected.PosterUrl.EndsWith("synthetic.jpg"), "localized title and poster");
var shortPanel = """<div><div data-attrid="title">Glass</div><div data-attrid="subtitle">PG 2040 ‧ Drama ‧ 14&nbsp;mins</div></div>""";
Expect(GoogleMovieParser.Parse(shortPanel, new Uri("https://www.google.com/search?q=Glass+2040+movie")) is { Title: "Glass", Year: 2040 }, "short film runtime in live Google wording");
Expect(GoogleMovieParser.Parse(panel, new Uri("https://google.com.evil.invalid/search?q=film")) is null, "non-Google page");
Expect(GoogleMovieParser.Parse(panel.Replace("2040 ‧ Drama ‧ 1h 42m", "2040 ‧ TV series ‧ 1 season").Replace("<h3>", "<span>").Replace("</h3>", "</span>"), current) is null, "television identity");
var imdbOnly = """<a href="/url?q=https%3A%2F%2Fwww.imdb.com%2Ftitle%2Ftt999999901%2F"><h3>The Glass Wharf (2040) - IMDb</h3></a>""";
Expect(GoogleMovieParser.Parse(imdbOnly, current)?.ImdbId == selected.ImdbId, "exact unambiguous organic movie link");
Expect(GoogleMovieParser.Parse(imdbOnly, new Uri("https://www.google.com/search?q=best+movies")) is null, "generic movie discovery has no selection");
Expect(GoogleMovieParser.Parse(imdbOnly + imdbOnly.Replace("tt999999901","tt999999902"), current) is null, "ambiguous organic identifiers");
var schema = """
<script type="application/ld+json">{"@graph":[{"@type":"Movie","name":"The Glass Wharf","dateCreated":"2040-04-01","sameAs":"https://www.imdb.com/title/tt999999901/","inLanguage":"fr","alternateName":["Le quai de verre"],"image":{"url":"https://example.invalid/poster.jpg"},"description":"A synthetic test film."}]}</script>
""";
Expect(GoogleMovieParser.Parse(schema, current) is { OriginalLanguage: "fr", Overview: "A synthetic test film." }, "Movie JSON-LD");
Expect(GoogleMovieParser.Parse(schema, new Uri("https://www.google.com/search?q=2040+movies")) is null, "standalone schema with generic query rejected");
Expect(GoogleMovieParser.Parse(schema.Replace("tt999999901","tt999999902") + panel, current) is null, "conflicting schema and organic IDs");
var detailUri = new Uri("https://www.imdb.com/title/tt999999901/");
Expect(GoogleMovieParser.Parse(schema, detailUri)?.ImdbId == "tt999999901", "clicked IMDb detail identity");
Expect(GoogleMovieParser.Parse(schema.Replace("tt999999901", "tt999999902"), detailUri) is null, "clicked IMDb canonical disagreement");
Expect(GoogleMovieParser.Parse(schema.Replace("Movie", "TVSeries"), detailUri) is null, "clicked IMDb TV page");

var good = new ReleaseCandidate { Id = "a", Title = "Стеклянная пристань / Le quai de verre [2040, Drama, WEB-DL 1080p]",
    Year = 2040, Resolution = 1080, Source = ReleaseSource.WebDl, Seeders = 1, AudioLanguages = ["French"], HasEnglishSubtitles = true };
int Count(Movie m, params ReleaseCandidate[] releases) => ReleaseRanking.Rank(m, releases).Count;
Expect(Count(selected, good) == 1, "exact bilingual alias");
Expect(Count(selected, good with { Seeders = 0 }) == 0, "release without reported availability is ineligible");
Expect(Count(selected, good with { Title = "Le quai de verre II [2040, WEB-DL 1080p]" }) == 0, "sequel mismatch");
Expect(Count(selected with { Title = "Glass Wharf 2049", AlternativeTitles = [] },
    good with { Title = "Glass Wharf 2049 [2040, WEB-DL, 1080p]" }) == 1, "year within the actual movie title");
Expect(Count(selected with { Title = "Cam", AlternativeTitles = [] },
    good with { Title = "Cam [2040, WEB-DL, 1080p]" }) == 1, "valid movie whose title matches a format marker");
Expect(Count(selected, good with { ImdbId = "tt999999902" }) == 0, "same title conflicting IMDb");
Expect(Count(selected, good with { ImdbId = selected.ImdbId, Title = "Релиз [2040, 1080p]" }) == 1, "IMDb permits another localized name");
Expect(Count(selected, good with { ImdbId = selected.ImdbId, Year = 2035 }) == 0, "identified film with conflicting year");
Expect(Count(selected, good with { AudioLanguages = ["English"] }) == 0, "dub only");
Expect(Count(selected, good with { ForcedSubtitlesOnly = true }) == 0, "forced-only English");
Expect(Count(selected with { OriginalLanguage = "en" }, good with { AudioLanguages = ["English"], HasEnglishSubtitles = false }) == 1, "English original with no subtitle requirement");
Expect(Count(selected with { OriginalLanguage = "" }, good) == 0, "unknown language with no explicit original audio");
Expect(Count(selected with { OriginalLanguage = "" }, good with { HasOriginalAudio = true }) == 1, "unknown language explicitly original with subtitles");
Expect(Count(selected with { OriginalLanguage = "" }, good with { HasOriginalAudio = true, HasEnglishSubtitles = false }) == 0, "unknown language missing English subtitles");
Expect(Count(selected with { ImdbId = null }, good with { ImdbId = "tt999999901" }, good with { ImdbId = "tt999999902" }) == 0, "ambiguous same-year identity");
foreach (var rejected in new[] { "CAMRip", "HDTS", "DVD-SCR", "Upscaled", "BDMV", "Blu-ray ISO", "Movie Pack", "Film Collection", "2040-2042", ".rar", "S01E01" })
    Expect(Count(selected, good with { Title = good.Title + " " + rejected }) == 0, rejected);
var ranked = ReleaseRanking.Rank(selected, [
    good with { Id = "d", Source = ReleaseSource.Remux, Seeders = 1_000 },
    good with { Id = "c", Resolution = 2160, Source = ReleaseSource.WebRip, Seeders = 500 },
    good with { Id = "b", Resolution = 2160, Source = ReleaseSource.Remux, VideoBitrate = 50_000_000, Seeders = 20 },
    good with { Id = "a", Resolution = 2160, Source = ReleaseSource.Remux, VideoBitrate = 50_000_000, Seeders = 40, SizeBytes = 120_000_000_000 },
    good with { Id = "e", Resolution = 4320 } ]);
Expect(string.Join("", ranked.Select(x => x.Id)) == "abcd", "resolution/source/bitrate/seeder ordering without size ceiling");

var tracker = new SyntheticTracker();
var provider = new RuTrackerProvider(tracker);
var results = await provider.SearchAsync(selected);
Expect(results.Count == 1, $"expected one eligible result, got {results.Count}");
var release = results.Single();
Expect(release is { Id: "7001", Resolution: 2160, Source: ReleaseSource.Remux, VideoBitrate: 55000000, Seeders: 27, SizeBytes: 120000000000 }, "detail and row metadata");
Expect(release is { HasEnglishSubtitles: true, HasOriginalAudio: true } && release.AudioLanguages.Contains("fr"), "original audio and an English full track");
Expect((await provider.ResolveAsync(release)).Bytes is { Length: 8 }, "torrent metadata preferred before payload transfer");
Expect((await provider.ResolveAsync(release with { TorrentUrl = "" })).MagnetUri?.StartsWith("magnet:") == true, "magnet descriptor fallback");
Expect((await provider.ResolveAsync(release with { MagnetUri = "" })).Bytes is { Length: 8 }, "authenticated browser byte transport");
Expect(tracker.Pages.Count(x => x.AbsolutePath.EndsWith("tracker.php")) == 3, "distinct aliases and pagination bound");
Expect(tracker.Pages.Count(x => x.AbsolutePath.EndsWith("viewtopic.php")) == 3, "deduplicated topics across searches");
var unknownLanguage = await new RuTrackerProvider(new SyntheticTracker()).SearchAsync(selected with { OriginalLanguage = "" });
Expect(unknownLanguage.Count == 1 && unknownLanguage[0].Id == "7001", "strict unknown language policy in full finder");
try { await new RuTrackerProvider(new SyntheticTracker { SignedOut = true }).SearchAsync(selected); throw new Exception("Sign-in failure not detected."); }
catch (SourceSignInException) { checks++; }
try { await provider.SearchAsync(selected, new CancellationToken(true)); throw new Exception("Cancellation not observed."); }
catch (OperationCanceledException) { checks++; }
Console.WriteLine($"{checks} offline movie selection, release ranking, and provider checks passed.");
return 0;

sealed class SyntheticTracker : ISourceBrowser
{
    public List<Uri> Pages { get; } = [];
    public bool SignedOut { get; init; }
    public Task<byte[]> GetBytesAsync(Uri uri, CancellationToken ct = default) => Task.FromResult("d1:ai1ee"u8.ToArray());
    public Task<string> GetHtmlAsync(Uri uri, CancellationToken ct = default)
    {
        Pages.Add(uri);
        if (SignedOut) return Task.FromResult("<form><input name='login_password'></form>");
        if (uri.AbsolutePath.EndsWith("tracker.php"))
        {
            var rows = string.Concat(new[] { 7001, 7002, 7003 }.Select(id => $"""
                <tr><td></td><td></td><td></td><td class="t-title-col"><div class="t-title"><a class="tLink" href="viewtopic.php?t={id}">Стеклянная пристань / Le quai de verre [2040, Drama, UHD BDRemux 2160p]</a></div></td>
                <td></td><td class="tor-size" data-ts_text="120000000000"></td><td><b>27</b></td></tr>
                """));
            return Task.FromResult($"<table id='tor-tbl'><tbody>{rows}</tbody></table><a href='tracker.php?nm=test&amp;start=50'>2</a>");
        }
        var id = System.Web.HttpUtility.ParseQueryString(uri.Query)["t"];
        var subs = id == "7001" ? "Русские (forced), Английские (полные)" : "Русские (полные), Английские (forced)";
        var filmId = id == "7003" ? "tt999999902" : "tt999999901";
        return Task.FromResult($"""
            <div class="post_wrap"><div class="post_body"><b>Год выпуска:</b> 2040<br>
            <b>Видео:</b> HEVC, 3840x2160, 55.0 Mbps<br>
            <b>Аудио 1:</b> Русский DTS<br><b>Аудио 2:</b> Французский (оригинал), DTS-HD MA<br>
            <b>Субтитры:</b> {subs}<br>
            <a href="https://www.imdb.com/title/{filmId}/">IMDb</a></div></div>
            <table class="attach"><tr><td><a class="magnet-link" href="magnet:?xt=urn:btih:0000000000000000000000000000000000000000">magnet</a>
            <a class="dl-link" href="dl.php?t={id}">torrent</a></td></tr></table>
            <div class="post_body"><a href="https://www.imdb.com/title/tt999999910/">A different film in a comment</a></div>
            """);
    }
}

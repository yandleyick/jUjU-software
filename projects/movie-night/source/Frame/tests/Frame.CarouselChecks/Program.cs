using Frame.Core;

if (args is [var origin, var file])
{
    var parsed = GoogleCarouselParser.Parse(File.ReadAllText(file), new Uri(origin));
    Console.WriteLine($"{parsed.Count} cards, {parsed.Count(c => c.Movie.PosterUrl.StartsWith("https://"))} remote posters, {parsed.Count(c => c.Movie.PosterUrl.StartsWith("data:image/"))} inline posters");
    foreach (var c in parsed) Console.WriteLine($"{c.Movie.Title} ({c.Movie.Year}) | {c.Runtime} | {c.Certificate} | {c.Rating}");
    return;
}

// Reproduce the rendered DOM roles with fictitious titles and image URLs. No Google artwork is bundled.
var page = new Uri("https://www.google.com/search?q=movies+to+watch");
const string lazy = """<img class="HkNHyd" data-src="https://example.invalid/poster.png" src="data:image/gif;base64,AAAA">""";
const string background = """<img class="X09rvc" aria-hidden="true" src="https://example.invalid/blurred.jpg">""";
static string Card(string name, string year, string runtime, string cert, string art = lazy, string rating = "8.4/10") => $$"""
<div class="W5Owqc"><div class="knDt6b">{{background}}{{art}}</div><div class="Vod43d">
 <div class="UOyaYc">{{name}}<!-- component title entity --></div>
 <div><span class="pGLg7d">{{year}}</span><span>·</span><span dir="auto">{{runtime}}</span><span>·</span><span class="r4KZAb">{{cert}}</span></div>
 <div><img src="https://example.invalid/service-logo.png"><span class="JeWan">{{rating}}</span></div>
 </div></div>
""";
int checks = 0;
void Verify(bool condition, string description)
{
    if (!condition) throw new InvalidOperationException(description);
    checks++;
}
IReadOnlyList<GoogleMovieCard> Parse(string x) => GoogleCarouselParser.Parse(x, page);

string one = Card("Rock &amp; Rain", "2024", "2h&nbsp;3m", "PG-13");
var item = Parse(one).Single();
Verify(item.Movie is { Title: "Rock & Rain", Year: 2024 }, "entity decoding and release year");
Verify(item is { Runtime: "2h 3m", Certificate: "PG-13", Rating: "8.4/10" }, "runtime, film certificate, displayed rating");
Verify(item.Movie.PosterUrl == "https://example.invalid/poster.png", "lazy foreground poster has priority over placeholder and blur");
Verify(Parse(Card("A", "2030", "2 hours", "", art: "")).Single().Movie.PosterUrl == "", "blur, rating, and streaming service images are excluded");
Verify(Parse(one + Card("Rock &amp; Rain", "1998", "95 minutes", "R") + one).Select(f => f.Movie.Year).SequenceEqual([2024,1998]), "keep separate remakes, deduplicate repeats and preserve order");
Verify(Parse(Card("A", "2030", "1h 10m","",art: "") + Card("A", "2030","1h 10m","")).Single().Movie.PosterUrl.EndsWith("poster.png"), "use an exact duplicate's available poster");
Verify(Parse(Card("1841", "2020", "90 mins", "R")).Single().Movie.Title == "1841", "year-like titles retain independent identity");
Verify(Parse(Card("Missing Year", "", "2h 33m", "R") + Card("", "2023", "1h 45m", "PG")).Count == 0, "adjacent cards cannot complete each other's identity");
Verify(Parse(Card("TV Fixture", "2026", "1 season", "") + Card("TV Fixture", "2026", "TV series", "PG") + Card("TV Fixture", "2026", "3 episodes", "R")).Count == 0, "explicit series, seasons and episodes excluded");
Verify(Parse(Card("A", "2026", "", "")).Count == 0, "untyped entertainment item needs movie evidence");
Verify(Parse(Card("A", "2026", "Film", "", art:"", rating:"")).Single() is { Certificate: "", Runtime: "", Rating: "" }, "explicit movie with unavailable optional metadata");
Verify(Parse(Card("A", "2032", "2h", "G", rating: "18/10")).Single().Rating == "", "ignore malformed rating");
Verify(Parse(one.Replace("class=\"pGLg7d\">2024", "class=\"pGLg7d\">2024–2026")).Count == 0, "year ranges excluded");
Verify(Parse(one.Replace("<span>·</span>","<span class=\"pGLg7d\">2001</span>")).Count == 0, "conflicting year fields rejected");
Verify(Parse("<article><h3>Rock &amp; Rain (2024) 2h 3m PG-13</h3><img src='https://example.invalid/unrelated'></article>").Count == 0, "organic titles, snippets and thumbnails excluded");
Verify(Parse(one.Replace(lazy, """<img class="HkNHyd" src="data:image/svg+xml;base64,abcd">""")).Single().Movie.PosterUrl == "", "scriptable image URLs rejected");
// Synthetic PNG signature bytes only; verifying the parser preserves the encoded poster field requires no real artwork.
const string fakePng = "data:image/png;base64,iVBORw0KGgoAAAAAAAAAAAAA";
Verify(Parse(one.Replace(lazy, $"<img class='HkNHyd' src='{fakePng}'>")).Single().Movie.PosterUrl == fakePng, "allow inline raster artwork on eager cards");
Verify(Parse(one.Replace(lazy, "<img class='HkNHyd' src='data:image/jpeg;base64,/9j/+++broken-not-an-image'>")).Single().Movie.PosterUrl == "", "reject malformed data encoding");
Verify(new[] { "http://www.google.com/search", "https://google.com.fake.invalid/search", "https://www.google.com/sorry/index", "https://www.google.com/maps" }
    .All(u => GoogleCarouselParser.Parse(one, new Uri(u)).Count == 0), "origin and search result path restricted");
Verify(GoogleCarouselParser.Parse(one, new Uri("https://www.google.co.uk/search?q=films")).Count == 1, "regional Google search host");
Verify(Parse("<html><form id='captcha-form'>Verify you are human</form></html>").Count == 0, "challenge page yields no movie cards");
Console.WriteLine($"{checks}/{checks} Google movie carousel checks passed.");

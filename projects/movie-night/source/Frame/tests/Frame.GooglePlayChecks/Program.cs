using System.Collections.Concurrent;
using System.Diagnostics;
using System.Net;
using Frame.Core;

if (args.Length != 0)
{
    foreach (var query in args)
    {
        var watch = Stopwatch.StartNew();
        var results = await GooglePlayCatalog.GetCardsAsync(query);
        Console.WriteLine($"{query}: {results.Count} movies in {watch.Elapsed.TotalSeconds:F2}s, {results.Count(x => x.Movie.PosterUrl.Length != 0)} posters, {results.Count(x => x.Runtime.Length != 0)} runtimes");
        Console.WriteLine(string.Join(" | ",results.Select(x => $"{x.Movie.Title} ({x.Movie.Year})")));
        if (results.Count == 0) Environment.ExitCode = 1;
    }
    return;
}

var calls = new ConcurrentQueue<Uri>();
var descriptions = new Dictionary<string,(string Title,string Category,int Year)>
{
    ["a"] = ("One Fixture", "1", 2019), ["b"] = ("Two Fixtures", "4", 2020), ["c"] = ("Third Fixture", "36", 2021),
    ["d"] = ("Fourth Fixture", "13", 1999), ["e"] = ("One Fixture", "4", 2023), ["f"] = ("Fixture Season 2", "1", 2000),
    ["g"] = ("2-Film Collection", "4", 2019), ["missing"] = ("Absent Fixture", "1", 0),
    ["mismatch"] = ("Changed Title", "4", 2023), ["unlinked"] = ("Unlinked", "4", 2023), ["tv"] = ("Television Fixture", "4", 2023),
    ["restored"] = ("Old Fixture (1950) (Newly Restored HD Version)", "1", 2026), ["dubbed"] = ("Echo (English Dub)", "13", 2010)
};
string Anchor(string id) => $"""<a href="/store/movies/details/Record?id={id}"><div title="{descriptions[id].Title}"></div><img itemprop="image" src="https://play-lh.googleusercontent.com/card.png"></a>""";
string Listing(string header, params string[] ids) => $"<section><header><span>{header}</span></header>{string.Join("",ids.Select(Anchor))}</section>";
int active = 0, peak = 0;
var provider = new GooglePlayProvider(async (url, ct) =>
{
    calls.Enqueue(url);
    int n = Interlocked.Increment(ref active);
    lock (calls) peak = Math.Max(peak,n);
    try
    {
        await Task.Delay(8,ct);
        if (url.AbsolutePath == "/store/movies") return Listing("New to buy or rent","e") +
            Listing("Top selling", "a","b","c","d","missing","mismatch","unlinked","tv","g","f","restored") + Listing("TV shows","e");
        if (url.AbsolutePath == "/store/search" && url.Query.Contains("q=echo")) return Listing("Movies","dubbed");
        if (url.AbsolutePath == "/store/search") return Listing("Movies","g","f","c","d","e","a","b","missing","unlinked") + Listing("TV episodes","tv");
        string id = System.Web.HttpUtility.ParseQueryString(url.Query)["id"]!;
        var movie = descriptions[id];
        return $$"""
            <link rel="canonical" href="https://play.google.com/store/movies/details/Record?id={{(id == "unlinked" ? "other" : id)}}">
            <meta property="og:description" content="Fixture overview."><meta property="og:image" content="https://play-lh.googleusercontent.com/artwork.png">
            <h1>{{(id == "mismatch" ? "Different Title" : movie.Title)}}</h1><div class="ulKokd">{{(movie.Year == 0 ? "" : movie.Year.ToString())}} • <span>104 minutes</span><meta itemprop="duration"></div>
            <h2>{{(id == "tv" ? "About this show" : "About this movie")}}</h2><p>Another review from 2024</p><a href="/store/movies/category/{{movie.Category}}">Genre</a>
            <span itemprop="contentRating">PG-13</span><div itemprop="starRating"><span aria-label="Rated 4.2 stars out of five stars"></span></div>
            """;
    }
    finally { Interlocked.Decrement(ref active); }
});

int checks = 0;
void Check(bool pass,string label) { if (!pass) throw new InvalidOperationException(label); checks++; }
var home = await provider.GetCardsAsync("movies to watch",default);
Check(home.Select(x => x.Movie.Year).SequenceEqual([2019,2020,2021,1999]),"popular shelf order and identity");
Check(home[0] is { Runtime: "104 min", Rating: "4.2/5", Certificate: "PG-13" }, "detail metadata and native rating scale");
Check(home[0].Movie.Overview == "Fixture overview." && home[0].Movie.PosterUrl.EndsWith("artwork.png"), "verified detail artwork and synopsis");
Check(home.All(x => x.Movie.OriginalLanguage == ""), "unknown original language remains unknown");
Check(calls.All(x => x.Host == "play.google.com" && x.Scheme == "https"),"only first-party detail requests");
Check(!calls.Any(x => x.Query.Contains("id=g&") || x.Query.Contains("id=f&")), "skip bundles and seasons before hydration");
Check(peak is >= 2 and <= 4,"bounded simultaneous requests");
int before = calls.Count;
await provider.GetCardsAsync("MOVIES to WATCH",default);
Check(calls.Count == before,"warm shelf cache reuses verified cards");
var comedy = await provider.GetCardsAsync("best comedy movies",default);
Check(comedy.Count == 2 && comedy.All(x => x.Movie.Year is 2020 or 2023),"comedy requires official comedy category");
var action = await provider.GetCardsAsync("best action movies",default);
Check(action.Count == 1 && action.Single().Movie.Year == 2019,"action requires official action category");
Check((await provider.GetCardsAsync("best thriller movies", default)).Single().Movie.Title == "Third Fixture","thriller category");
Check((await provider.GetCardsAsync("best science fiction movies",default)).Single().Movie.Title == "Fourth Fixture","sci-fi category");
Check(calls.Count(x => x.Query.Contains("id=a&"))==1,"details cached across shelves");
var title = await provider.GetCardsAsync("one fixture 2023",default);
Check(title.Count == 1 && title[0].Movie.Year == 2023,"title and explicit year verified together");
var none = await provider.GetCardsAsync("unrelated",default);
Check(none.Count == 0,"irrelevant search suggestions excluded");
Check(home.All(x => !x.Movie.Title.Contains("Restored")) && calls.Any(u => u.Query.Contains("id=restored&")), "conflicting film and restoration years excluded");
var version = (await provider.GetCardsAsync("echo",default)).Single();
Check(version.Movie.Title == "Echo (English Dub)" && version.Movie.AlternativeTitles.Contains("Echo"), "preserve credited edition title and searchable film identity");
using var cancellation = new CancellationTokenSource();
cancellation.Cancel();
try { await provider.GetCardsAsync("movies to watch",cancellation.Token); throw new Exception("ignored cancellation"); }
catch (OperationCanceledException) { Check(true,"cancelled requests stop even on cache hit"); }
var broken = new GooglePlayProvider((_,_)=>throw new HttpRequestException("temporary outage"));
Check((await broken.GetCardsAsync("movies to watch",default)).Count == 0,"unavailable storefront yields an empty shelf");
Console.WriteLine($"{checks}/{checks} Google Play fallback checks passed.");

using System.Collections.Concurrent;
using System.Diagnostics;
using System.Text;
using System.Text.Json;
using Frame.Core;

int checks = 0;
void Check(bool ok, string label) { if (!ok) throw new Exception(label); checks++; }
if (args.Contains("--live"))
{
    var clock = Stopwatch.StartNew();
    var feed = new NewMovieFeed();
    var loaded = new List<GoogleMovieCard>();
    var asOf = DateOnly.FromDateTime(DateTime.Now);
    for (int page = 1; page <= 5; page++)
    {
        var cards = await feed.NextPageAsync();
        Check(cards.Count == 30, "public catalog returned 30 cards");
        loaded.AddRange(cards);
        Console.WriteLine($"Page {page}: {cards.Count} titles, {cards.First().ReleaseDate:yyyy-MM-dd} – {cards.Last().ReleaseDate:yyyy-MM-dd}, {clock.Elapsed.TotalSeconds:F2}s.");
        if (page == 1) Console.WriteLine(string.Join(" | ",cards.Take(5).Select(c => c.Movie.Title)));
    }
    Check(loaded.Select(c => c.Movie.ImdbId).Distinct().Count() == 150,"150 different IMDb movie IDs");
    Check(loaded.SequenceEqual(loaded.OrderByDescending(c => c.ReleaseDate).ThenBy(c => c.Movie.ImdbId, StringComparer.Ordinal)), "stable full-date / ID ordering across five pages");
    Check(loaded.All(c => c.ReleaseDate <= asOf && c.Movie.Year == c.ReleaseDate.Value.Year && c.Movie.PosterUrl.StartsWith("https://")),"all 150 dated releases have a secure poster source");
    foreach (var genre in new[] {"Action","Comedy","Thriller","Sci-Fi"})
    {
        clock.Restart(); var cards = await new NewMovieFeed(genre).NextPageAsync();
        Check(cards.Count == 30 && cards.Select(c => c.Movie.ImdbId).Distinct().Count() == 30,"filtered page available: " + genre);
        Console.WriteLine($"{genre}: {cards.Count} titles, {cards[0].ReleaseDate:yyyy-MM-dd} – {cards[^1].ReleaseDate:yyyy-MM-dd}, {clock.Elapsed.TotalSeconds:F2}s.");
    }
    Console.WriteLine($"{checks} live checks passed.");
    return;
}

DateOnly now = new(2026,11,20);
const string manifest = """{"catalogs":[{"type":"movie","id":"year","extra":[{"name":"genre","options":["2025","2026","2027"]}]}]}""";
static Dictionary<string,object> Film(int index, int year)
{
    var day = new DateOnly(year,11,20).AddDays(-(index % 160));
    var id = "tt" + (10000000 + index + (year-2025)*10000);
    return new() { ["id"] = id, ["imdb_id"] = id, ["type"] = "movie", ["name"] = "Fixture " + index, ["released"] = day.ToString("yyyy-MM-dd") + "T00:00:00.000Z",
        ["year"] = year.ToString(), ["releaseInfo"] = year.ToString(), ["poster"] = "https://example.invalid/" + id + ".jpg", ["genres"] = new[] {index%2 == 0 ? "Sci-Fi" : "Comedy"},
        ["runtime"] = "93 min", ["imdbRating"] = "6.5" };
}
var data = new Dictionary<int,List<Dictionary<string,object>>>();
foreach (int year in new[] {2025, 2026})
    data[year] = Enumerable.Range(0,145).OrderBy(i => (i*57)%149).Select(i => Film(i,year)).ToList();
var invalid = new [] { ("type","series"),("poster",""),("year","2024"),("released","2026"),("released","2026-12-26"),("imdb_id","tt999999999"),("posterShape","landscape") };
for (int i=0;i<invalid.Length;i++)
{
    var r=Film(900+i,2026); r[invalid[i].Item1]=invalid[i].Item2; data[2026].Insert(i,r);
}
var duplicate = Film(0,2026); data[2026].Add(duplicate);
var conflict = Film(9010,2026); var altered = new Dictionary<string,object>(conflict) { ["released"] = "2026-01-01" }; data[2026].Add(conflict); data[2026].Add(altered);
bool failPastYear = false;
var requests = new ConcurrentQueue<string>();
var catalog = new CinemetaCatalog(async (uri, ct) => {
    await Task.Yield(); ct.ThrowIfCancellationRequested(); requests.Enqueue(uri.AbsolutePath);
    if (uri.AbsolutePath.EndsWith("manifest.json")) return Encoding.UTF8.GetBytes(manifest);
    var parts = uri.AbsolutePath.Split("genre=")[1].Replace(".json","").Split("&skip=");
    var year = int.Parse(parts[0]); var skip = int.Parse(parts[1]);
    if (failPastYear && year == 2025) throw new HttpRequestException("recoverable outage");
    var records = data[year].Skip(skip).Take(50).ToList();
    // The live service sometimes omits an entry from a non-final 50-slot block.
    if (skip == 50 && records.Count == 50) records.RemoveAt(17);
    return JsonSerializer.SerializeToUtf8Bytes(new { metas = records });
});
var cursor = new NewMovieFeed(catalog,now);
var all = new List<GoogleMovieCard>();
for (int i=0;i<4;i++) all.AddRange(await cursor.NextPageAsync());
Check(all.Count == 120 && all.Select(x=>x.Movie.ImdbId).Distinct().Count()==120,"four genuine pages with distinct titles");
Check(all.All(c=>c.ReleaseDate<=now && c.Movie.Year==2026),"full past dates with coherent years");
Check(all.SequenceEqual(all.OrderByDescending(c=>c.ReleaseDate).ThenBy(c=>c.Movie.ImdbId,StringComparer.Ordinal)),"unsorted native pages sorted globally, including boundary ties");
Check(all.All(c => c.Movie.Title != "Fixture 9010") && !all.Any(c => c.Movie.Title.StartsWith("Fixture 90") && c.Movie.Title.Length>10),"conflicting or ambiguous entries skipped");
Check(requests.Any(p=>p.Contains("skip=100")),"short non-final pages still advance");
Check(all[0].Rating=="6.5/10" && all[0].Runtime=="93 min","film metadata kept");
int fetched = requests.Count;
var filtered = await new NewMovieFeed(catalog,now,"Sci-Fi").NextPageAsync();
Check(filtered.Count==30 && filtered.All(c=>int.Parse(c.Movie.Title.Split(' ')[1])%2==0),"genre membership and page size");
Check(fetched==requests.Count,"genre reuses the same release-year snapshot");
failPastYear = true;
try { await cursor.NextPageAsync(); throw new Exception("missed failure"); } catch(HttpRequestException) { }
failPastYear = false;
all.AddRange(await cursor.NextPageAsync());
Check(all.Count == 150 && all.Select(x=>x.Movie.ImdbId).Distinct().Count()==150 && all[^1].Movie.Year==2025,"failure at year boundary preserves the unreturned page");
using var cancelled = new CancellationTokenSource(); cancelled.Cancel();
try { await cursor.NextPageAsync(cancelled.Token); throw new Exception("missed cancellation"); } catch(OperationCanceledException) { }
for (;;)
{
    var page = await cursor.NextPageAsync(); if(page.Count==0) break;
    all.AddRange(page);
}
Check(all.Count==288 && all.Select(x=>x.Movie.ImdbId).Distinct().Count()==288,"complete catalog across both years, including final partial page");
Check(all.SequenceEqual(all.OrderByDescending(c=>c.ReleaseDate).ThenBy(c=>c.Movie.ImdbId,StringComparer.Ordinal)),"cache, failure, cancellation, and year transitions preserve sorted results");
Check((await cursor.NextPageAsync()).Count==0,"exhausted catalog stays exhausted without repeating");
var concurrent = new NewMovieFeed(catalog,now);
var parallel = await Task.WhenAll(concurrent.NextPageAsync(),concurrent.NextPageAsync());
Check(parallel.SelectMany(p=>p).SequenceEqual(all.Take(60)),"concurrent requests get adjacent distinct pages");
await ListedShelfChecks.Run(Check);
Console.WriteLine($"{checks} chronological catalog checks passed.");

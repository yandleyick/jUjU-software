using Frame.Core;
using System.Net;

var movie = new Movie { Title="The Glass Wharf", Year=2001, ImdbId="tt9000001", OriginalLanguage="" };
const string heading="Стеклянная пристань / The Glass Wharf [2001, Drama, WEB-DL 1080p]";
const string noResults="<main>По вашему запросу раздач не найдено.</main>";
int checks=0;
void Check(bool ok,string label) { if(!ok) throw new Exception(label); checks++; }
static string Row(string id,string name,string category="Фильмы",string imdb="") => $"""
<tr><td><a href="tracker.php?f=10">{WebUtility.HtmlEncode(category)}</a></td><td class="t-title-col"><a class="tLink" href="viewtopic.php?t={id}">{WebUtility.HtmlEncode(name)}</a></td>
<td>{(imdb.Length==0?"":$"<a href='https://www.imdb.com/title/{imdb}/'>IMDb</a>")}</td><td class="tor-size" data-ts_text="12345"></td><td class="seedmed">0</td></tr>
""";
static string Table(params string[] rows) => $"<table id='tor-tbl'>{string.Join("",rows)}</table>";
static string Detail(string id, string title=heading,string imdb="tt9000001",string year="2001",string genre="Drama",bool attachment=true) => $"""
<h1 id="topic-title">{WebUtility.HtmlEncode(title)}</h1>
<div class="post_body"><b>Год выпуска:</b> {year}<br><b>Жанр:</b> {genre}<br><b>Видео:</b> AVC, 1920x1080<br>
{(imdb.Length>0?$"<a href='https://www.imdb.com/title/{imdb}/'>IMDb</a>":"")}
</div>{(attachment?$"<table class='attach'><tr><td><a href='dl.php?t={id}'>Torrent</a></td></tr></table>":"")}
""";
static async Task Throws<T>(Func<Task> run) where T:Exception
{
    try { await run(); } catch (T) { return; }
    throw new Exception("Expected "+typeof(T).Name);
}
var mixed = new Tracker((uri,_) => uri.AbsolutePath.EndsWith("tracker.php") ?
    Table(Row("10","A Different Film [2001, 1080p]"), Row("11",heading.Replace("2001","1991")),
        Row("12","The Glass Wharf II [2001, 1080p]"), Row("13",heading), Row("14",heading)) : Detail("13"));
Check(await mixed.Find(movie),"confirmed movie listing");
Check(mixed.Pages.Count==2 && mixed.Pages[1].Query=="?t=13","only first plausible and successful topic fetched");
Check(mixed.Pages.All(p => p.Host=="rutracker.org" && p.Scheme=="https") && mixed.Bytes==0,"only trusted read-only search/topic requests");
Check(await new RuTrackerProvider(mixed).SearchAsync(movie) is { Count: 0 },"unseeded or undocumented audio can exist independently of download eligibility");
var miss=new Tracker((_,_)=>noResults);
Check(!await miss.Find(movie with {Title="Made-up Title"}) && miss.Pages.Count==1,"genuine empty search, no detail request");
const string nativeCounter = """<p class="med">Результатов поиска: <b>0</b> (max: 500)</p>""";
const string nativeHeader = """<thead><tr><th>Форум</th><th>Тема</th></tr></thead><tbody><tr><td colspan="2">Страница 1</td></tr></tbody>""";
var zeroOutside = new Tracker((_,_) => "<html><body>" + nativeCounter + Table(nativeHeader) + "</body></html>");
Check(!await zeroOutside.Find(movie with { Title="I Play Rocky" }) && zeroOutside.Pages.Count==1,"authenticated zero count above a header table is a confirmed miss");
var zeroInside = new Tracker((_,_) => Table(nativeHeader + "<tfoot><tr><td colspan='2'>" + nativeCounter + "</td></tr></tfoot>"));
Check(!await zeroInside.Find(movie) && zeroInside.Pages.Count==1,"zero counter inside table is a confirmed miss");
foreach (string counter in new[] { "Результатов поиска: 10 (max: 500)", "Результатов поиска: 500 (max: 500)", "Результатов поиска: (max: 500)" })
{
    var nonempty = new Tracker((_,_) => "<p>" + counter + "</p>" + Table(nativeHeader));
    await Throws<SourceUnavailableException>(()=>nonempty.Find(movie)); Check(nonempty.Pages.Count==1,"nonzero or missing count is never an empty result: " + counter);
}
var contradictory = new Tracker((_,_) => nativeCounter + "<p>Результатов поиска: 2 (max: 500)</p>" + Table("<thead><tr><th>Тема</th></tr></thead>"));
await Throws<SourceUnavailableException>(()=>contradictory.Find(movie)); Check(true,"contradictory counters on a header-only table are indeterminate");
var falseRows=new Tracker((_,_)=>Table(Row("1","The Glass Wharf II [2001, 1080p]"),Row("2",heading.Replace("2001","2000")),
    Row("3",heading+" OST"),Row("4",heading+" Trailer"),Row("5",heading,"Зарубежные сериалы"),Row("6",heading,"Саундтреки"),
    Row("7",heading+" S01"),Row("8",heading.Replace("WEB-DL","CAMRip")),Row("9","Unrelated movie [2001, 2160p]")));
Check(!await falseRows.Find(movie) && falseRows.Pages.Count==1,"wrong year, keywords, sequel, music, trailers, shows, low quality excluded on the search page");
var conflict=new Tracker((u,_)=>u.AbsolutePath.EndsWith("tracker.php")? Table(Row("4",heading)) : Detail("4",imdb:"tt9000123"));
Check(!await conflict.Find(movie),"conflicting topic IMDb ID excluded");
var detailYear=new Tracker((u,_)=>u.AbsolutePath.EndsWith("tracker.php")? Table(Row("4",heading)) : Detail("4",year:"2003"));
Check(!await detailYear.Find(movie),"conflicting post-body year excluded");
var mediaType=new Tracker((u,_)=>u.AbsolutePath.EndsWith("tracker.php")? Table(Row("4",heading)) : Detail("4",genre:"Оригинальный саундтрек"));
Check(!await mediaType.Find(movie),"soundtrack declared only inside topic excluded");
var changedTitle=new Tracker((u,_)=>u.AbsolutePath.EndsWith("tracker.php")?Table(Row("4",heading)):Detail("4",title:heading+" Teaser"));
Check(!await changedTitle.Find(movie),"topic teaser metadata excluded");
var noPayload=new Tracker((u,_)=>u.AbsolutePath.EndsWith("tracker.php")? Table(Row("4",heading)) : Detail("4",attachment:false));
Check(!await noPayload.Find(movie),"discussion without a usable matching attachment excluded");
var exactNoImdb=new Tracker((u,_)=>u.AbsolutePath.EndsWith("tracker.php")? Table(Row("4",heading)) : Detail("4",imdb:""));
Check(await exactNoImdb.Find(movie),"exact bilingual title and corroborated year when first post omits IMDb");
const string translated="Стеклянная пристань [2001, WEB-DL 1080p]";
var translatedId=new Tracker((u,_)=>u.AbsolutePath.EndsWith("tracker.php")?Table(Row("4",translated,imdb:movie.ImdbId!)):Detail("4",title:translated));
Check(await translatedId.Find(movie),"localized title with trustworthy matching row and topic IMDb links");
var ambiguous=new Tracker((u,_)=>u.AbsolutePath.EndsWith("tracker.php")?Table(Row("1",heading),Row("2",heading)):
    u.Query=="?t=1"?Detail("1"):Detail("2",imdb:"tt9999911"));
await Throws<SourceListingInconclusiveException>(()=>ambiguous.Find(movie with { ImdbId=null })); Check(true,"same title and year identified as two different movies");
var badDoc=new Tracker((u,_)=>u.AbsolutePath.EndsWith("tracker.php")?Table(Row("4",heading)):"<html>upstream error</html>");
await Throws<SourceListingInconclusiveException>(()=>badDoc.Find(movie)); Check(true,"malformed topic is indeterminate");
var restricted=new Tracker((_,_)=>"<title>429 Too many requests</title>");
await Throws<SourceUnavailableException>(()=>restricted.Find(movie)); Check(true,"rate limit is indeterminate");
var unavailable=new Tracker((_,_)=>throw new HttpRequestException("offline"));
await Throws<HttpRequestException>(()=>unavailable.Find(movie)); Check(true,"search network errors propagated");
var login=new Tracker((_,_)=>"<form><input name='login_password'></form>");
await Throws<SourceSignInException>(()=>login.Find(movie)); Check(true,"sign-in request propagated");
var partial=new Tracker((u,_)=>u.AbsolutePath.EndsWith("tracker.php")?Table(Row("4",heading),Row("5",heading)):
    u.Query=="?t=4"?throw new HttpRequestException("topic refused"):Detail("5",imdb:"tt9900000"));
await Throws<HttpRequestException>(()=>partial.Find(movie)); Check(partial.Pages.Count==2,"topic transport failures propagate without another request");
var recovered=new Tracker((u,_)=>u.AbsolutePath.EndsWith("tracker.php")?Table(Row("4",heading),Row("5",heading)):
    u.Query=="?t=4"?"<html>topic body missing</html>":Detail("5"));
Check(await recovered.Find(movie),"a later readable topic can confirm availability after a malformed topic");
var malformed=new Tracker((_,_)=>"<table id='tor-tbl'><tr><td>Unexpected layout</td></tr></table>");
await Throws<SourceUnavailableException>(()=>malformed.Find(movie)); Check(true,"unrecognized table is indeterminate");
var limited=new Tracker((u,_)=>{int.TryParse(System.Web.HttpUtility.ParseQueryString(u.Query)["start"],out int offset);
    return Table(Row("1","An unrelated film [2000]"))+$"<a href='tracker.php?start={offset+50}'>Next</a>";});
await Throws<SourceListingInconclusiveException>(()=>limited.Find(movie)); Check(limited.Pages.Count==3,"capped search is indeterminate for this candidate alone");
var cappedTopics=new Tracker((u,_)=>u.AbsolutePath.EndsWith("tracker.php")?
    Table(Enumerable.Range(1,21).Select(i =>Row(i.ToString(),heading)).ToArray()) :
    Detail(System.Web.HttpUtility.ParseQueryString(u.Query)["t"]!,imdb:"tt9888888"));
await Throws<SourceListingInconclusiveException>(()=>cappedTopics.Find(movie)); Check(cappedTopics.Pages.Count==21,"similar-topic cap skips one candidate and never fetches a 21st topic");
var cooldown = new TestRateLimit(TimeSpan.FromMinutes(2));
var throttled = new Tracker((u,_)=>u.AbsolutePath.EndsWith("tracker.php")?Table(Row("4",heading),Row("5",heading)):throw cooldown);
try { await throttled.Find(movie); throw new Exception("Rate limit not observed"); }
catch (TestRateLimit ex) { Check(ReferenceEquals(ex,cooldown) && ex.RetryAfter.TotalMinutes == 2 && throttled.Pages.Count==2,"typed topic rate limit and retry interval preserved without retry"); }
var cancelled=new Tracker((_,_)=>throw new Exception("Should not read"));
await Throws<OperationCanceledException>(()=>cancelled.Find(movie,new CancellationToken(true))); Check(cancelled.Pages.Count==0,"cancel before first request");
var foreign=new Tracker((_,_)=>Table("<tr><td class='t-title-col'><a class='tLink' href='https://example.invalid/forum/viewtopic.php?t=4'>"+heading+"</a></td></tr>"));
await Throws<SourceUnavailableException>(()=>foreign.Find(movie)); Check(foreign.Pages.Count==1,"off-site links never fetched");
Console.WriteLine($"{checks} offline RuTracker availability checks passed.");
sealed class Tracker(Func<Uri,CancellationToken,string> reply):ISourceBrowser
{
    public List<Uri> Pages {get;}=[];
    public int Bytes;
    public Task<string> GetHtmlAsync(Uri uri,CancellationToken ct=default) {ct.ThrowIfCancellationRequested();Pages.Add(uri);return Task.FromResult(reply(uri,ct));}
    public Task<byte[]> GetBytesAsync(Uri uri,CancellationToken ct=default) {Bytes++;throw new Exception("Unexpected payload request");}
    public Task<bool> Find(Movie movie,CancellationToken ct=default) => new RuTrackerProvider(this).HasListingAsync(movie,ct);
}
sealed class TestRateLimit(TimeSpan retryAfter) : SourceUnavailableException("Rate limited") { public TimeSpan RetryAfter { get; } = retryAfter; }

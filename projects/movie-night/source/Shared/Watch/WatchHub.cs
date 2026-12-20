using System;
using System.IO;
using System.Linq;
using System.Net.Http;
using System.Text.Json;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;

namespace Frame.Together;

public sealed record ImportedVideo(string FilePath, string Title, string Id);
public sealed record OpenExternal(string Url);
public sealed record WatchBadge(int Count, string Status, bool InRoom, bool Guest);
public sealed record WatchTick(double? Seek, bool? Pause, WatchBadge Badge);

/// One instance per native player. No relay traffic until the user chooses a profile.
/// Network work never runs under the playback lock. A departed room cannot be
/// resurrected by a late response, even during fast switches and reconnections.
public sealed partial class WatchHub : IAsyncDisposable
{
    private sealed class Session(string id, string title, string media, double duration, bool guest, string name)
    {
        public readonly string Id=id, Title=title, Media=media, Name=name;
        public readonly double Duration=duration;
        public readonly bool Guest=guest;
        public readonly WatchClock Clock = new();
        public Seat[] Seats = [];
        public long Seq;
        public double LastAck = WatchClock.Now, Next, NextReady, HalfRtt;
        public bool? SentReady;
        public bool Dirty=true, Alternate;
    }

    private readonly object _gate = new();
    private readonly WatchStorage _store;
    private readonly string _toolsDirectory;
    private readonly CancellationTokenSource _lifetime = new();
    private readonly SemaphoreSlim _actions = new(1,1);
    private readonly SemaphoreSlim _wake = new(0,1);
    private readonly Task _worker;
    private string? _key;
    private Roster? _roster;
    private bool _online, _disposed, _pauseNext, _storageIssue;
    private double _nextRoster, _visibleTo;
    private long _revision, _fileNumber;
    private string _notice="", _title="", _media="", _mediaIssue="", _movies;
    private WatchClock.Sample _sample = WatchClock.Sample.Empty;
    private Session? _room;
    private CancellationTokenSource? _transfer;
    private TaskCompletionSource? _transferFinished;
    private YouTubeProgress? _progress;
    private string[]? _missing;
    private Task? _rosterJob;
    private static readonly object Empty = new { };
    private static double Now => WatchClock.Now;

    public WatchHub(string dataRoot, string moviesDirectory)
    {
        _movies = moviesDirectory;
        _store = new WatchStorage(dataRoot);
        _toolsDirectory = Path.Combine(dataRoot, "YouTubeTools");
        try
        {
            _key = _store.ReadKey();
            if (_key != null) _roster = _store.ReadCache();
        }
        catch (Exception)
        {
            _storageIssue = true;
            _notice = "Couldn’t read this device’s profile. Link your other device or connect again.";
        }
        _worker = Task.Run(LoopAsync);
    }
    public void SetMoviesDirectory(string path)
    {
        if (!Path.IsPathFullyQualified(path)) throw new ArgumentException("Choose a local folder.");
        lock (_gate) _movies = path;
    }
    private void Wake() { try { _wake.Release(); } catch (SemaphoreFullException) {} }
    public WatchBadge Badge { get { lock (_gate) return CurrentBadge(); } }
    private WatchBadge CurrentBadge()
    {
        int n = (_roster?.Friends.Count(x=>x.Status=="request")??0) +
            (_roster?.Invites.Count(x=>x.Id!=_room?.Id)??0);
        string label = _room switch
        {
            null => "",
            { Guest:true } r => r.Clock.Stalled(Now) ? "Reconnecting" : r.Clock.Status,
            { } r when Now-r.LastAck>7 => "Reconnecting",
            { } r => "Hosting · " + (1+r.Seats.Count(x=>x.Online==1))
        };
        return new(n,label,_room!=null,_room?.Guest==true);
    }
    public void SetMedia(string? path, string title = "", string? youtubeId = null)
    {
        long version;
        lock (_gate)
        {
            if (_disposed) return;
            if (_room is {Guest:false} host)
            {
                Detach("Room ended when the movie changed.");
                _ = LeaveQuietly(host.Id,_key);
            }
            version=++_fileNumber;
            _media=""; _mediaIssue="";
            _title = path==null ? "" : string.IsNullOrWhiteSpace(title) ? "Local movie" : title.Trim();
            _sample = WatchClock.Sample.Empty;
            if (_room!=null) { _room.Clock.Force(); _room.Alternate=false; }
            _pauseNext=false;
        }
        if (path==null) return;
        _ = Task.Run(() =>
        {
            string key="";
            try { key=WatchStorage.MediaId(path,youtubeId); }
            catch (Exception) { /* keep solo playback available */ }
            lock (_gate)
            {
                if (_disposed || version!=_fileNumber) return;
                _media=key;
                if (key.Length==0) _mediaIssue="Couldn’t match this file. Wait for it to finish saving and reopen it.";
                Wake();
            }
        });
    }
    private bool Matches(Session r) => _media.Length>0 && (_media==r.Media || r.Alternate)
        && (_sample.Duration<=0 || Math.Abs(_sample.Duration-r.Duration)<=2);
    private bool Alternative(Session r) => !Matches(r) && r.Media.StartsWith("file:",StringComparison.Ordinal)
        && _media.StartsWith("file:",StringComparison.Ordinal) && _sample.Ready && Math.Abs(_sample.Duration-r.Duration)<=1.25;

    public WatchTick Tick(double position, double duration, bool paused, bool ready)
    {
        lock (_gate)
        {
            var now=Now;
            var old=_sample;
            var valid=double.IsFinite(duration) && double.IsFinite(position) && duration>0 && duration<=86400;
            _sample=valid ? new(Math.Clamp(position,0,duration),duration,paused,ready,now)
                          : new(0,0,paused,false,now);
            if (_room is {Guest:false} && !_sample.Ready && old.Duration>0)
                _sample=new(old.Position,old.Duration,paused,false,now);
            double? seek=null;
            bool? pause=null;
            if (!_disposed && _room is { } r)
            {
                if (r.Guest)
                {
                    (seek,pause)=r.Clock.Correct(_sample,Matches(r),r.Alternate,now);
                    if (r.SentReady != (Matches(r) && _sample.Ready)) Wake();
                }
                else
                {
                    if (old.Paused!=paused || old.Ready!=_sample.Ready || Math.Abs(old.AtTime(now)-_sample.Position)>.48)
                    { r.Dirty=true; Wake(); }
                    if (!paused && now-r.LastAck>7) pause=true;
                }
            }
            else if (_pauseNext && !paused) pause=true;
            _pauseNext=false;
            return new(seek,pause,CurrentBadge());
        }
    }
    private void Detach(string notice)
    {
        if (_room?.Guest==true) _pauseNext=true;
        _room=null;
        _notice=notice;
        _revision++; _nextRoster=0;
        Wake();
    }
    private async Task LeaveQuietly(string room,string? key)
    {
        if(key==null)return;
        try
        {
            using var timeout=new CancellationTokenSource(TimeSpan.FromSeconds(2.5));
            await _store.Post<JsonElement>("leave",new { room },key,timeout.Token).ConfigureAwait(false);
        }
        catch(Exception) { /* the server also expires rooms after a missed heartbeat */ }
    }
    private void ClearProfile(string reason)
    {
        _key=null; _roster=null; _online=false;
        Detach(reason);
        try { _store.Clear(); _storageIssue=false; }
        catch (Exception) { _storageIssue=true; }
    }
    private void Offline(string key, Exception ex)
    {
        lock (_gate)
        {
            if (_key!=key || _disposed) return;
            if (ex is RelayError { Status:401 }) { ClearProfile(ex.Message); return; }
            _online=false;
        }
    }
    private async Task RefreshAsync(string key, long rev)
    {
        try
        {
            var result=await _store.Post<Roster>("state",Empty,key,_lifetime.Token).ConfigureAwait(false);
            lock (_gate)
            {
                if (_disposed || _key!=key || rev!=_revision) return;
                _roster=result; _online=true;
                try { _store.SaveCache(result); _storageIssue=false; }
                catch(Exception) { _storageIssue=true; }
            }
        }
        catch(Exception ex) { Offline(key,ex); }
    }

    private async Task LoopAsync()
    {
        var ct=_lifetime.Token;
        try
        {
            while (!ct.IsCancellationRequested)
            {
                Session? session; string? key; double now=Now;
                lock (_gate)
                {
                    key=_key;
                    if (key!=null && now>=_nextRoster && (_rosterJob==null||_rosterJob.IsCompleted))
                    {
                        _nextRoster=now+(now<_visibleTo?3:15);
                        _rosterJob=RefreshAsync(key,_revision);
                    }
                    session=_room;
                    if (session!=null && !session.Dirty && now<session.Next) session=null;
                }
                if (session!=null && key!=null) await ClockAsync(session,key,ct).ConfigureAwait(false);
                int wait;
                lock (_gate)
                {
                    var until=_key==null?60:Math.Clamp(_nextRoster-Now,.1,15);
                    if (_room is { } current) until=current.Dirty ? .01 : Math.Min(until,current.Next-Now);
                    wait=(int)Math.Clamp(until*1000,10,60000);
                }
                await _wake.WaitAsync(wait,ct).ConfigureAwait(false);
            }
        }
        catch (OperationCanceledException) when (ct.IsCancellationRequested) { }
    }

    private async Task ClockAsync(Session r,string key,CancellationToken ct)
    {
        var start=Now;
        bool ready;
        bool report;
        object payload;
        lock (_gate)
        {
            if (_room!=r) return;
            r.Dirty=false;
            ready=Matches(r) && _sample.Ready && start-_sample.At<2;
            report=r.SentReady!=ready || start>=r.NextReady;
            if (r.Guest) payload=new {room=r.Id,ready=report ? (bool?)ready : null};
            else
            {
                var paused=_sample.Paused || !ready;
                var position=ready ? _sample.AtTime(start+(paused?0:r.HalfRtt)) : _sample.Position;
                payload=new {room=r.Id,position,paused,seq=++r.Seq};
            }
        }
        try
        {
            using var timeout=CancellationTokenSource.CreateLinkedTokenSource(ct);
            timeout.CancelAfter(TimeSpan.FromSeconds(3.7));
            if(r.Guest)
            {
                var response=await _store.Post<RoomSample>("follow",payload,key,timeout.Token).ConfigureAwait(false);
                lock (_gate)
                {
                    if (_room!=r) return;
                    var now=Now;
                    r.Clock.Update(response,now,now-start);
                    if (report) { r.SentReady=ready; r.NextReady=now+4; }
                    r.LastAck=now; r.Next=Math.Max(now+.08,start+.48);
                    _online=true;
                }
            }
            else
            {
                var response=await _store.Post<PulseResult>("pulse",payload,key,timeout.Token).ConfigureAwait(false);
                lock (_gate)
                {
                    if (_room!=r) return;
                    var now=Now;
                    r.Seats=response.Seats; r.LastAck=now; r.Next=now+1.55;
                    var delay=Math.Clamp((now-start)/2,0,.35);
                    r.HalfRtt=r.HalfRtt==0?delay:r.HalfRtt*.8+delay*.2;
                    _online=true;
                }
            }
        }
        catch (Exception e)
        {
            lock (_gate)
            {
                if (_room!=r || _disposed) return;
                if (e is RelayError { Status:410 or 403 or 404 }) Detach("This room has ended.");
                else { Offline(key,e); r.Next=Now+1.2; }
            }
        }
    }
    private sealed record PulseResult(Seat[] Seats);

    private object Snapshot()
    {
        lock (_gate)
        {
            var now=Now;
            if (_visibleTo<now && _key!=null) { _nextRoster=0; Wake(); }
            _visibleTo=now+4;
            var r=_room;
            return new {
                signedIn=_key!=null,me=_roster?.Me,friends=_roster?.Friends??[],invites=_roster?.Invites.Where(i=>i.Id!=r?.Id).ToArray()??[],
                devices=_roster?.Devices??[],online=_online,notice=_notice,storageIssue=_storageIssue,badge=CurrentBadge(),
                media=new { title=_title, ready=_sample.Ready && _media.Length>0, position=_sample.Position,
                    duration=_sample.Duration, paused=_sample.Paused, issue=_mediaIssue, youtube=_media.StartsWith("yt:",StringComparison.Ordinal) },
                room=r==null ? null : new { r.Id,r.Name,r.Title,r.Duration,r.Guest,seats=r.Seats,match=Matches(r),
                    alternate=r.Alternate,canConfirm=Alternative(r),youtube=r.Media.StartsWith("yt:",StringComparison.Ordinal)?r.Media[3..]:null,
                    drift=r.Clock.Drift,position=r.Guest?r.Clock.Host.AtTime(now):_sample.Position,
                    paused=r.Guest?r.Clock.Host.Paused:_sample.Paused,stalled=r.Guest?r.Clock.Stalled(now):now-r.LastAck>7 },
                progress=_progress,missing=_missing,origin=WatchStorage.Origin
            };
        }
    }
    private sealed record Access(string Key);
    private sealed record Started(string Id);
    private sealed record Link(string Url);
    private static string Field(JsonElement args,string name) =>
        args.ValueKind==JsonValueKind.Object && args.TryGetProperty(name,out var node) && node.ValueKind==JsonValueKind.String
            ? node.GetString()??"" : "";

    public async Task<object> HandleAsync(string action, JsonElement args)
    {
        if (_disposed) throw new InvalidOperationException("Movie Night is closing.");
        if (action=="state") return Snapshot();
        if (action=="cancelImport") { lock (_gate) _transfer?.Cancel(); return Empty; }
        if (action is "import" or "tools" or "install" or "repair") return await VideoAsync(action,args).ConfigureAwait(false);
        if (action=="dismiss") { lock (_gate) _notice=""; return Empty; }
        if (action=="discord") return new OpenExternal("https://discord.com/channels/@me");
        if (action=="discordFriend")
        {
            lock (_gate)
            {
                var friend=_roster?.Friends.FirstOrDefault(f=>f.Id==Field(args,"person") && f.Status=="friend");
                if (friend?.DiscordId is string discord && Regex.IsMatch(discord,@"^[0-9]{16,22}$"))
                    return new OpenExternal("https://discord.com/users/"+discord);
                return new OpenExternal("https://discord.com/channels/@me");
            }
        }
        await _actions.WaitAsync(_lifetime.Token).ConfigureAwait(false);
        try
        {
            return await ActionAsync(action,args,_lifetime.Token).ConfigureAwait(false);
        }
        catch (Exception e) when (e is TaskCanceledException or HttpRequestException or JsonException)
        { throw new InvalidOperationException("The relay is taking too long. Check your connection and try again."); }
        catch (RelayError e) when (e.Status==401)
        { lock (_gate) ClearProfile(e.Message); throw; }
        finally { _actions.Release(); }
    }
    private async Task<object> ActionAsync(string action,JsonElement args,CancellationToken ct)
    {
        string? key; Session? r;
        lock (_gate) { key=_key; r=_room; }
        if (action=="resync" || action=="confirmCut")
        {
            lock (_gate)
            {
                if (r==null || r!=_room) throw new InvalidOperationException("Join a room to sync.");
                if (action=="confirmCut")
                {
                    if (!r.Guest || !Alternative(r)) throw new InvalidOperationException("Choose the same cut of the movie.");
                    r.Alternate=true;
                }
                r.Clock.Force(); r.Dirty=true; Wake();
            }
            return Empty;
        }
        if (action=="leave")
        {
            if (r==null) return Empty;
            lock (_gate) if (_room==r) Detach("");
            await LeaveQuietly(r.Id,key).ConfigureAwait(false);
            return Empty;
        }
        if (action is "register" or "claim")
        {
            if (key!=null) throw new InvalidOperationException("This device already has a profile.");
            var access=await _store.Post<Access>(action,new {name=action=="register"?Field(args,"name"):"",
                code=action=="claim"?PrivateCode(args,16):"",
                platform=OperatingSystem.IsMacOS()?"Mac":"Windows"},null,ct).ConfigureAwait(false);
            lock (_gate)
            {
                if (_disposed) throw new OperationCanceledException();
                _store.SaveKey(access.Key);
                _key=key=access.Key; _notice="";
            }
        }
        if (key==null) throw new InvalidOperationException("Create a profile or link your device first.");
        if (r!=null && action is "connect" or "verify" or "erase" or "logout" or "switchPair")
            throw new InvalidOperationException("Leave the room before changing accounts.");
        object result=Empty;
        string person=Field(args,"person"), roomId=Field(args,"room");
        if (action=="host")
        {
            string title,media; WatchClock.Sample local;
            long version;
            lock (_gate) { title=_title; media=_media; local=_sample; version=_fileNumber; }
            if(r!=null) throw new InvalidOperationException("Leave your current room first.");
            if(!local.Ready || media.Length==0 || Now-local.At>3) throw new InvalidOperationException("Open a video and wait for playback to load.");
            var created=await _store.Post<Started>("host",new {title,media,local.Duration,local.Position,local.Paused},key,ct).ConfigureAwait(false);
            lock (_gate)
            {
                if (_disposed || _fileNumber!=version || _key!=key)
                {
                    _=LeaveQuietly(created.Id,key);
                    throw new InvalidOperationException("The video changed. Start a new room.");
                }
                _room=new(created.Id,title,media,local.Duration,false,_roster?.Me.Name??"Host");
                _notice=""; Wake();
            }
        }
        else if (action=="join")
        {
            if(r!=null) throw new InvalidOperationException("Leave your current room first.");
            double start=Now;
            var joined=await _store.Post<RoomSample>("join",new {room=roomId},key,ct).ConfigureAwait(false);
            lock (_gate)
            {
                if (_disposed || _key!=key) throw new OperationCanceledException();
                _room=new(joined.Id,joined.Title,joined.Media,joined.Duration,true,joined.Name);
                _room.Clock.Update(joined,Now,Now-start);
                _notice=""; Wake();
            }
        }
        else if (action=="connect")
        {
            var link=await _store.Post<Link>("connect",Empty,key,ct).ConfigureAwait(false);
            if(!link.Url.StartsWith("https://discord.com/oauth2/authorize?",StringComparison.Ordinal))
                throw new InvalidOperationException("Check the Discord sign-in address.");
            return new OpenExternal(link.Url);
        }
        else if (action is not ("register" or "claim" or "refresh"))
        {
            object payload = action switch
            {
                "invite" or "kick" when r is {Guest:false} => new {person,room=r.Id},
                "decline" when r?.Id!=roomId => new {room=roomId},
                "request" => new {code=FriendCode(Field(args,"code"))},
                "accept" or "remove" => new {person},
                "rename" => new {name=Field(args,"name")},
                "verify" or "switchPair" => new {code=PrivateCode(args,action=="verify"?8:16)},
                "revoke" => new {device=Field(args,"device")},
                "erase" => new {confirm=Field(args,"confirm")},
                "pair" or "cancelPair" or "rotate" or "disconnect" or "logout" => Empty,
                _ => throw new ArgumentException("That action is unavailable.")
            };
            result=await _store.Post<JsonElement>(action,payload,key,ct).ConfigureAwait(false);
            if(action is "erase" or "logout")
            {
                lock (_gate) ClearProfile("");
                return Empty;
            }
            if(action is "kick" or "invite" or "remove")
                lock (_gate) { if (_room!=null) _room.Dirty=true; Wake(); }
        }
        long rev;
        lock (_gate) { rev=++_revision; _nextRoster=Now+3; Wake(); }
        await RefreshAsync(key,rev).ConfigureAwait(false);
        return result;
    }
    private static string PrivateCode(JsonElement args, int length)
    {
        var raw=Field(args,"code");
        var value=raw.Length>64?"":Regex.Replace(raw,@"[-–\s]","").ToUpperInvariant();
        if (value.Length==length && Regex.IsMatch(value,@"^[A-HJ-NP-Z2-9]+$")) return value;
        throw new ArgumentException(length==8 ? "Enter the eight characters from the Discord confirmation page."
            : "Enter the 16-character code from Link a device on your other computer.");
    }
    private static string FriendCode(string input)
    {
        if(input.Length>4096) throw new ArgumentException("Paste a friend code or invitation.");
        var re=Regex.Escape(WatchStorage.Origin)+"invite#([A-HJ-NP-Z2-9]{12})(?![A-Z0-9])";
        var found=Regex.Match(input,re,RegexOptions.IgnoreCase|RegexOptions.CultureInvariant,TimeSpan.FromMilliseconds(100));
        if (found.Success) return found.Groups[1].Value;
        var compact=Regex.Replace(input.Trim(),@"[-–\s]","").ToUpperInvariant();
        if (Regex.IsMatch(compact,@"^[A-HJ-NP-Z2-9]{12}$")) return compact;
        throw new ArgumentException("Paste the friend link or 12-character code from their app.");
    }

    private sealed class TransferProgress(Action<YouTubeProgress> receive) : IProgress<YouTubeProgress>
    {
        public void Report(YouTubeProgress value) => receive(value);
    }
    private async Task<object> VideoAsync(string action, JsonElement args)
    {
        string movies;
        lock (_gate) movies=_movies;
        var importer=new YouTubeImporter(Path.Combine(movies,"YouTube"), _toolsDirectory);
        if (action=="tools")
        {
            var names=await Task.Run(importer.MissingTools).ConfigureAwait(false);
            lock (_gate) _missing=names;
            return new {missing=names};
        }
        using var source=CancellationTokenSource.CreateLinkedTokenSource(_lifetime.Token);
        string input=Field(args,"url");
        long version;
        lock (_gate)
        {
            if (_disposed) throw new OperationCanceledException();
            if (_transfer!=null) throw new InvalidOperationException("Finish or cancel the current import first.");
            if (action=="import" && _room is { } session &&
                (!session.Guest || !YouTubeImporter.TryGetId(input,out var id) || session.Media!="yt:"+id))
                throw new InvalidOperationException("Leave this room before switching videos.");
            version=_fileNumber;
            _transfer=source;
            _transferFinished=new(TaskCreationOptions.RunContinuationsAsynchronously);
            _progress=new(action=="import"?"Looking up video…":"Checking tools…",null);
        }
        var progress=new TransferProgress(v=>{lock (_gate) if (_transfer==source) _progress=v;});
        try
        {
            if (action=="import")
            {
                var video=await importer.ImportAsync(input,progress,source.Token).ConfigureAwait(false);
                source.Token.ThrowIfCancellationRequested();
                lock (_gate)
                {
                    if (_fileNumber!=version || (_room!=null && (!_room.Guest || _room.Media!="yt:"+video.Id)))
                        throw new InvalidOperationException("Saved to your YouTube folder. Import the same link to open your saved copy.");
                }
                return new ImportedVideo(video.FilePath,video.Title,video.Id);
            }
            if(action=="repair") await importer.InstallToolsAsync(progress,source.Token).ConfigureAwait(false);
            else await importer.InstallMissingToolsAsync(progress,source.Token).ConfigureAwait(false);
            return Empty;
        }
        finally
        {
            lock (_gate)
            {
                _transfer=null; _progress=null; _missing=null;
                _transferFinished?.TrySetResult(); _transferFinished=null;
            }
        }
    }
    public async ValueTask DisposeAsync()
    {
        Session? session;
        Task? transfer;
        lock (_gate)
        {
            if (_disposed) return;
            _disposed=true;
            transfer=_transferFinished?.Task;
            session=_room;
            _room=null;
        }
        await _lifetime.CancelAsync().ConfigureAwait(false);
        if(session!=null) await LeaveQuietly(session.Id,_key).ConfigureAwait(false);
        await _worker.ConfigureAwait(false);
        if (transfer!=null) await transfer.ConfigureAwait(false);
        if (_rosterJob!=null) await _rosterJob.ConfigureAwait(false);
        _store.Dispose();
    }
}

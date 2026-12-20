using System.Diagnostics;
using System.Text.Json;
using Frame.Together;

bool live=args.Contains("--live");
if (!live) Environment.SetEnvironmentVariable("FRAME_TEST_RELAY","http://127.0.0.1:47813/");
else Environment.SetEnvironmentVariable("FRAME_TEST_RELAY",null);
var root=Path.Combine(Path.GetTempPath(),"FrameTogether-"+Guid.NewGuid().ToString("N"));
Directory.CreateDirectory(root);
var json=new JsonSerializerOptions(JsonSerializerDefaults.Web);
var checks=0;
void Check(bool ok,string message) { if (!ok) throw new InvalidOperationException(message); checks++; }
async Task<JsonElement> Call(WatchHub h,string name,object? p=null) =>
    JsonSerializer.SerializeToElement(await h.HandleAsync(name,JsonSerializer.SerializeToElement(p??new{},json)),json);
async Task<JsonElement> State(WatchHub h) => await Call(h,"state");
async Task<JsonElement> Fresh(WatchHub h) { await Call(h,"refresh"); return await State(h); }
async Task Reject(Task<JsonElement> op) {try { await op; }catch(InvalidOperationException){ checks++; return;} throw new Exception("Expected refusal.");}
async Task WaitUntil(Func<Task<bool>> condition, string title, int wait=12000) {
    var guard=Stopwatch.StartNew();
    while(guard.ElapsedMilliseconds<wait) { if(await condition()){checks++;return;} await Task.Delay(65); }
    throw new TimeoutException(title);
}

void TestClock(){
  var c=new WatchClock();
  var remote=new RoomSample("id","Host","Test","media",500,23.5,false,4,500);
  c.Update(remote,100,.2);
  var (seek,pause)=c.Correct(new(0,500,true,true,101),true,false,101);
  Check(Math.Abs(seek!.Value-25.1)<.001&&pause==false,"Transit time");
  var boot=c.Correct(new(0,500,false,false,101.5),true,false,101.5);
  Check(boot==(null,null),"Decoder grace");
  c.Update(remote with {Seq=3,Position=300},101,.2);
  Check(c.Host.Position==23.5,"Old sample rejected");
  Check(c.Correct(new(26.05,500,false,true,102),true,false,102)==(null,null),"Jitter ignored");
  Check(c.Correct(new(26.2,500,false,true,102.1),false,false,102.1).pause==true,"Wrong file paused");
  c.Update(remote with {Seq=5, Position=450, Paused=true},102.2,.05);
  var correction=c.Correct(new(26.3,500,false,true,102.3),true,false,102.3);
  Check(correction.seek==450,"Host seek honored");
  Check(c.Correct(new(450,500,true,true,103),true,false,103)==(null,null),"No seek storm");
  c.Update(remote with {Seq=6},104,.1);
  Check(c.Correct(new(25,500,false,true,112),true,false,112).pause==true,"Disconnect pause");
  c.Update(remote with {Seq=7,Position=120},115,.1);
  Check(c.Correct(new(25,500,true,true,115),true,false,115).pause==false,"Reconnect resumes");
}
TestClock();
var folders=new[]{ "host","guest","other","paired" }.Select(x=>Path.Combine(root,x)).ToArray();
var hubs=folders.Select(dir=>new WatchHub(dir,root)).ToArray();
var a=hubs[0];var b=hubs[1];var c=hubs[2];var linked=hubs[3];
var sample=Path.Combine(root,"film-one.mkv");var copy=Path.Combine(root,"different name.mkv");var wrong=Path.Combine(root,"other.mkv");
File.WriteAllBytes(sample,new byte[262144]);File.Copy(sample,copy);
File.WriteAllBytes(wrong,Enumerable.Repeat((byte)24,262144).ToArray());
try {
    Check(!(await State(a)).GetProperty("signedIn").GetBoolean(),"Opt in");
    try { await Call(linked,"claim",new{code="unrelated clipboard text"});throw new Exception("Invalid private code accepted"); }
    catch (ArgumentException){checks++;}
    await Call(a,"register",new{name="Screen Test A"});
    await Call(b,"register",new{name="Screen Test B"});
    await Call(c,"register",new{name="Screen Test C"});
    var alice=(await State(a)).GetProperty("me");
    var bob=(await State(b)).GetProperty("me");
    var outsider=(await State(c)).GetProperty("me");
    try { await Call(a,"verify",new{code="invalid pasted link"});throw new Exception("Invalid verification code accepted"); }
    catch (ArgumentException){checks++;}
    var link=WatchStorage.Origin+"invite#"+alice.GetProperty("code").GetString();
    try { await Call(b,"request",new{code="unrelated clipboard contents"});throw new Exception("Private text was accepted"); }
    catch (ArgumentException){checks++;}
    await Call(b,"request",new{code="FRAME Movie Night\n"+link});
    await Fresh(a);
    Check(a.Badge.Count==1,"Friend request notification");
    await Call(a,"accept",new{person=bob.GetProperty("id")});
    var pair=await Call(a,"pair");
    await Call(linked,"claim",new{code=pair.GetProperty("code")});
    Check((await State(linked)).GetProperty("friends").GetArrayLength()==1,"Universal roster");
    var serial=JsonSerializer.Serialize(await State(b));
    Check(!serial.Contains(root)&&!serial.Contains("device.key"),"No path exposed");
    Check(File.Exists(Directory.GetFiles(folders[0],"friends.json",SearchOption.AllDirectories).Single()),"Offline cache");
    await Reject(Call(a,"host"));
    a.SetMedia(sample,"Same film");b.SetMedia(wrong,"Same film");
    await WaitUntil(async()=>{a.Tick(122.5,3600,true,true); b.Tick(0,3500,false,true);return (await State(a)).GetProperty("media").GetProperty("ready").GetBoolean();},"File detection");
    await Call(a,"host");
    var room=(await State(a)).GetProperty("room").GetProperty("id");
    await Reject(Call(a,"invite",new {person=outsider.GetProperty("id")}));
    await Call(a,"invite",new {person=bob.GetProperty("id")});
    await Reject(Call(c,"join",new{room}));
    await Fresh(b);
    Check(b.Badge.Count==1,"Invite count");
    await Call(b,"join",new{room});
    var bad=b.Tick(0,3500,false,true);
    Check(bad.Badge.Guest && bad.Pause==true && bad.Seek==null,"Mismatched cut paused");
    await Reject(Call(b,"confirmCut"));
    b.SetMedia(copy,"Other name");
    var last=0d;
    await WaitUntil(()=>{a.Tick(122.5,3600,true,true);var cmd=b.Tick(0,3600,true,true);last=cmd.Seek??last;return Task.FromResult(last==122.5);},"Late join, renamed file");
    var clock=Stopwatch.StartNew();
    await WaitUntil(()=>{a.Tick(180+clock.Elapsed.TotalSeconds,3600,false,true);var t=b.Tick(122.5,3600,true,true);
      if(t.Seek!=null)last=t.Seek.Value;return Task.FromResult(t.Pause==false && last>=180);},"Shared resume");
    double elapsed=clock.Elapsed.TotalSeconds;
    Console.WriteLine($"Play/seek observed after {elapsed:F3}s, offset {Math.Abs(last-180-elapsed):F3}s.");
    Check(Math.Abs(last-180-elapsed)<1.8,"Follower clock");
    await WaitUntil(()=>{a.Tick(800,3600,true,true);var t=b.Tick(181,3600,false,true);return Task.FromResult(t.Pause==true&&t.Seek==800);},"Pause and seek");
    a.Tick(0,0,false,false);
    await Task.Delay(950);
    Check(b.Tick(800,3600,true,true).Seek==null && (await State(b)).GetProperty("room").GetProperty("position").GetDouble()>799,
          "Host buffering does not reset a guest to zero");
    await Call(a,"kick",new {person=bob.GetProperty("id")});
    await WaitUntil(()=>Task.FromResult(!b.Badge.InRoom),"Kick");
    await Call(a,"leave");
    a.SetMedia(sample,"YouTube test","WXYZ1234abc");b.SetMedia(wrong,"YouTube test","WXYZ1234abc");
    await WaitUntil(async()=>{a.Tick(33,240,true,true);b.Tick(0,240,true,true);return (await State(a)).GetProperty("media").GetProperty("ready").GetBoolean();},"YT loaded");
    await Call(a,"host");
    await Call(a,"invite",new{person=bob.GetProperty("id")});
    await Call(b,"join",new{room=(await State(a)).GetProperty("room").GetProperty("id")});
    Check(b.Tick(0,240,true,true).Seek==33,"YouTube matching across encodes");
    await Call(a,"leave");
    await WaitUntil(()=>Task.FromResult(!b.Badge.InRoom),"Host leave");
    await Call(linked,"remove",new{person=bob.GetProperty("id")});
    Check((await Fresh(a)).GetProperty("friends").GetArrayLength()==0,"Universal removal");
    Console.WriteLine($"{checks} assertions passed on {(live?"live HTTPS":"local")} relay.");
} finally {
    foreach(var h in hubs.Reverse()){
        try{
            await Call(h,"leave");
            var owner=(await State(h)).GetProperty("me");
            if(owner.ValueKind==JsonValueKind.Object && h!=linked) await Call(h,"erase",new {confirm=owner.GetProperty("id")});
        }catch(Exception e){Console.WriteLine("Cleanup: "+e.Message);}
        await h.DisposeAsync();
    }
    if(Path.GetFileName(root).StartsWith("FrameTogether-") && Path.GetDirectoryName(root)==Path.TrimEndingDirectorySeparator(Path.GetTempPath()))
        Directory.Delete(root,true);
}

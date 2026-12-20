// The desktop clients have no shared credentials. Devices authenticate using an
// opaque per-installation token. Only a digest is stored here. There is no room directory.
const CLIENT = "000000000000000000";
const CALLBACK = "https://example.test/discord/callback";
const DISCORD_AGENT = "DiscordBot (https://example.test, 1.0)";
const MIN = 60_000, STALE = 45_000, SESSION = 12 * 60 * MIN;
type Body = Record<string, unknown>;
type Device = { id:string, person:string, seen:number, name:string, code:string, discord:string|null, discordId:string|null };
type Room = { id:string, host:string, device:string, title:string, media:string, duration:number,
  position:number, paused:number, seq:number, updated:number, expires:number, name:string, joined?:number };
class Notice extends Error {
  status:number;
  constructor(status:number, message:string) { super(message); this.status=status; }
}
function must(valid:unknown, message:string, status=400): asserts valid {
  if (!valid) throw new Notice(status, message);
}
const bytes = (n=24) => crypto.getRandomValues(new Uint8Array(n));
const b64 = (array:Uint8Array) => btoa(String.fromCharCode(...array)).replace(/\+/g,"-").replace(/\//g,"_").replace(/=+$/,"");
const random = (n=24) => b64(bytes(n));
const hash = async (s:string) => b64(new Uint8Array(await crypto.subtle.digest("SHA-256",new TextEncoder().encode(s))));
const code = (n:number) => Array.from(bytes(n), v=>"ABCDEFGHJKLMNPQRSTUVWXYZ23456789"[v&31]).join("");
const compact = (s:unknown) => typeof s==="string" ? s.toUpperCase().replace(/[\s-]/g,"") : "";
const label = (s:unknown, max:number) => typeof s==="string" ?
  s.normalize("NFC").replace(/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/gu,"").trim().slice(0,max) : "";
const id = (v:unknown) => {
  must(typeof v==="string" && /^[a-zA-Z0-9_-]{24}$/.test(v),"Choose an invitation or a friend.");
  return v;
};
const seconds = (s:unknown, max=86400) => {
  must(typeof s==="number" && Number.isFinite(s) && s>=0 && s<=max,"Wait for the video to load.");
  return s;
};
function json(value:object, status=200) {
  return Response.json(value,{status,headers:{"Cache-Control":"private, no-store","X-Content-Type-Options":"nosniff","Referrer-Policy":"no-referrer"}});
}
async function body(req:Request):Promise<Body> {
  must(req.headers.get("Content-Type")?.split(";")[0].trim().toLowerCase()==="application/json","Use the desktop app.",415);
  must(+(req.headers.get("Content-Length")||0) <= 4096,"Request too large.",413);
  const reader=req.body?.getReader();
  must(reader,"Request required.");
  let n=0, raw="";
  const decoder=new TextDecoder();
  for(;;){
    const part=await reader.read();
    if(part.done) break;
    n+=part.value.length;
    if(n>4096){await reader.cancel();throw new Notice(413,"Request too large.");}
    raw+=decoder.decode(part.value,{stream:true});
  }
  let data;
  try { data=JSON.parse(raw+decoder.decode()); } catch { throw new Notice(400,"Invalid data."); }
  must(data && typeof data==="object" && !Array.isArray(data),"Invalid data.");
  return data;
}

class Store {
  db:D1Database;
  now:number;
  constructor(db:D1Database){this.db=db; this.now=Date.now();}
  q(sql:string,...values:unknown[]) {
    const query=this.db.prepare(sql);
    return values.length ? query.bind(...values) : query;
  }
  async limit(action:string, subject:string, max=24, duration=MIN) {
    const key=await hash([action,subject,Math.floor(this.now/duration)].join("."));
    const row=await this.q(`INSERT INTO quotas(id,uses,expires) VALUES(?,1,?)
      ON CONFLICT(id) DO UPDATE SET uses=uses+1 RETURNING uses`,key,this.now+duration).first<{uses:number}>();
    must(row && row.uses<=max,"Too many tries. Wait a moment and try again.",429);
  }
  async cleanup() {
    // Expiry is always checked at the point of use, independent of cleanup.
    await this.db.batch([
      this.q("DELETE FROM rooms WHERE expires<=? OR updated<?",this.now,this.now-STALE),
      this.q("DELETE FROM links WHERE expires<=?",this.now),
      this.q("DELETE FROM pairs WHERE expires<=?",this.now),
      this.q("DELETE FROM quotas WHERE expires<=?",this.now),
      this.q("DELETE FROM friends WHERE accepted=0 AND sent<?",this.now-30*24*60*MIN),
    ]);
  }
  async start(action:string,b:Body,ip:string) {
    await this.limit("new",ip,30,10*MIN);
    const key=random(32), device=random(18), keyHash=await hash(key);
    const platform=b.platform==="Mac"?"Mac":"Windows";
    const addDevice=(person:string)=>this.q("INSERT INTO devices(id,keyHash,person,platform,seen) VALUES(?,?,?,?,?)",
      device,keyHash,person,platform,this.now);
    if(action==="register"){
      const name=label(b.name,32), person=random(18);
      must(name,"Choose a display name.");
      await this.db.batch([this.q("INSERT INTO people(id,code,name,created) VALUES(?,?,?,?)",person,code(12),name,this.now),addDevice(person)]);
    } else {
      const claim=compact(b.code);
      must(/^[A-Z2-9]{16}$/.test(claim),"Use the 16 characters from your other device.");
      const grant=await this.q("DELETE FROM pairs WHERE hash=? AND expires>? RETURNING person",await hash(claim),this.now).first<{person:string}>();
      must(grant,"That device code is invalid or has expired. Create another on your first device.",403);
      await addDevice(grant.person).run();
    }
    return {key};
  }
  async auth(req:Request) {
    const token=req.headers.get("X-Frame-Key") || "";
    must(/^[\w-]{43}$/.test(token),"Sign in to your profile.",401);
    const d=await this.q(`SELECT d.id,d.person,d.seen,p.name,p.discord,p.discordId,p.code FROM devices d
      JOIN people p ON d.person=p.id WHERE d.keyHash=?`,await hash(token)).first<Device>();
    must(d,"This device is no longer linked. Sign in again.",401);
    return d;
  }
  async state(d:Device){
    const p=d.person;
    const queries=[
      this.q(`SELECT x.id,x.name,CASE WHEN f.accepted=1 THEN x.discord END AS discord,CASE WHEN f.accepted=1 THEN x.discordId END AS discordId,
        CASE WHEN f.accepted=1 THEN 'friend' WHEN f.sender=? THEN 'sent' ELSE 'request' END AS status
        FROM friends f JOIN people x ON x.id=(CASE WHEN f.a=? THEN f.b ELSE f.a END)
        WHERE f.a=? OR f.b=? ORDER BY x.name COLLATE NOCASE LIMIT 300`,p,p,p,p),
      this.q(`SELECT r.id,r.title,r.media,r.duration,p.name,r.host,s.joined
        FROM seats s JOIN rooms r ON s.room=r.id JOIN people p ON p.id=r.host
        WHERE s.guest=? AND r.expires>? AND r.updated>? ORDER BY r.updated DESC LIMIT 100`,p,this.now,this.now-STALE),
      this.q("SELECT id,platform,seen FROM devices WHERE person=? ORDER BY seen DESC LIMIT 32",p),
    ];
    if(d.seen<this.now-MIN) queries.push(this.q("UPDATE devices SET seen=? WHERE id=?",this.now,d.id));
    const [friends,invites,devices]=await this.db.batch(queries);
    return {me:{id:p,device:d.id,name:d.name,code:d.code,discord:d.discord},
      friends:friends.results,invites:invites.results,devices:devices.results};
  }
  async account(action:string,b:Body,d:Device) {
    const p=d.person;
    if(action==="rename"){
      const name=label(b.name,32); must(name,"Choose a display name.");
      await this.q("UPDATE people SET name=? WHERE id=?",name,p).run();
    }else if(action==="rotate"){
      await this.q("UPDATE people SET code=? WHERE id=?",code(12),p).run();
    }else if(action==="pair"){
      const key=code(16);
      await this.q("INSERT OR REPLACE INTO pairs(hash,person,expires) VALUES(?,?,?)",await hash(key),p,this.now+5*MIN).run();
      return {code:key,expiresIn:300};
    }else if(action==="switchPair"){
      const claim=compact(b.code);
      must(/^[A-Z2-9]{16}$/.test(claim),"Enter the device code from your other computer.");
      const digest=await hash(claim);
      const [change]=await this.db.batch([
        this.q(`UPDATE devices SET person=(SELECT person FROM pairs WHERE hash=?)
          WHERE id=? AND person=? AND EXISTS (SELECT 1 FROM pairs WHERE hash=? AND expires>? AND person<>?)
          AND EXISTS (SELECT 1 FROM people WHERE id=? AND discordId IS NULL)
          AND NOT EXISTS (SELECT 1 FROM friends WHERE a=? OR b=?)
          AND NOT EXISTS (SELECT 1 FROM rooms WHERE host=?)
          AND NOT EXISTS (SELECT 1 FROM devices WHERE person=? AND id<>?)`,
          digest,d.id,p,digest,this.now,p,p,p,p,p,p,d.id),
        this.q("DELETE FROM pairs WHERE hash=? AND person IN (SELECT person FROM devices WHERE id=? AND person<>?)",digest,d.id,p),
        this.q("DELETE FROM links WHERE device=? AND EXISTS(SELECT 1 FROM devices WHERE id=? AND person<>?)",d.id,d.id,p),
        this.q("DELETE FROM people WHERE id=? AND NOT EXISTS(SELECT 1 FROM devices WHERE person=?)",p,p)
      ]);
      must(change.meta.changes,"Check the code. Only an empty, unlinked profile can be replaced this way.",409);
    }else if(action==="cancelPair"){
      await this.q("DELETE FROM pairs WHERE person=?",p).run();
    }else if(action==="revoke"){
      const target=id(b.device);
      must(target!==d.id,"Choose another device.");
      await this.db.batch([this.q("DELETE FROM devices WHERE id=? AND person=? AND EXISTS (SELECT 1 FROM devices WHERE id=? AND person=?)",target,p,d.id,p),this.q("DELETE FROM pairs WHERE person=?",p)]);
    }else if(action==="erase"){
      must(b.confirm===p,"Confirm the profile first.");
      await this.q("DELETE FROM people WHERE id=?",p).run();
    }else if(action==="disconnect"){
      await this.db.batch([this.q("UPDATE people SET discord=NULL,discordId=NULL WHERE id=?",p),
        this.q("DELETE FROM links WHERE device IN (SELECT id FROM devices WHERE person=?)",p)]);
    }else if(action==="logout"){
      const [removed]=await this.db.batch([
        this.q(`DELETE FROM devices WHERE id=? AND person=? AND
          (EXISTS(SELECT 1 FROM people WHERE id=? AND discordId IS NOT NULL) OR
          EXISTS(SELECT 1 FROM devices WHERE id<>? AND person=?))`,d.id,p,p,d.id,p),
        this.q("DELETE FROM pairs WHERE person=? AND NOT EXISTS(SELECT 1 FROM devices WHERE id=?)",p,d.id)]);
      must(removed.meta.changes,"Link another device or Discord before signing out so you keep your friends.");
    }else throw new Notice(404,"Unknown profile action.");
    return {};
  }
  async friendship(action:string,b:Body,d:Device){
    const p=d.person;
    if(action==="request"){
      const key=compact(b.code); must(/^[A-Z2-9]{12}$/.test(key),"Paste a friend link or the 12-character friend code.");
      const person=await this.q("SELECT id FROM people WHERE code=?",key).first<{id:string}>();
      must(person,"That friend code no longer works. Ask for a fresh link.",404);
      must(person.id!==p,"That’s your own code. Share it with a friend instead.");
      const [a,c]=[p,person.id].sort();
      const row=await this.q(`INSERT OR IGNORE INTO friends(a,b,sender,accepted,sent)
        SELECT ?,?,?,0,? WHERE (SELECT COUNT(*) FROM friends WHERE a=? OR b=?)<250
        AND (SELECT COUNT(*) FROM friends WHERE a=? OR b=?)<250`,a,c,p,this.now,p,p,person.id,person.id).run();
      must(row.meta.changes,"Check your friends and pending requests. This connection may already exist.",409);
    } else {
      const other=id(b.person);
      const [a,c]=[p,other].sort();
      if(action==="accept"){
        const r=await this.q("UPDATE friends SET accepted=1 WHERE a=? AND b=? AND sender<>? AND accepted=0",a,c,p).run();
        must(r.meta.changes,"This request is no longer pending.",409);
      }else{
        // Withdraw both directions of room access in the same transaction.
        await this.db.batch([this.q("DELETE FROM friends WHERE a=? AND b=?",a,c),
          this.q("DELETE FROM seats WHERE guest=? AND room IN (SELECT id FROM rooms WHERE host=?)",other,p),
          this.q("DELETE FROM seats WHERE guest=? AND room IN (SELECT id FROM rooms WHERE host=?)",p,other)]);
      }
    }
    return {};
  }
  async host(b:Body,d:Device){
    const title=label(b.title,150), media=b.media, duration=seconds(b.duration);
    must(title && duration>0 && typeof media==="string" && /^(yt:[\w-]{11}|file:[0-9a-f]{64})$/.test(media),"Open a movie or YouTube video first.");
    const room=random(18);
    const [,r]=await this.db.batch([
      this.q("DELETE FROM rooms WHERE host=? AND (updated<? OR expires<=?)",d.person,this.now-STALE,this.now),
      this.q(`INSERT OR IGNORE INTO rooms(id,host,device,title,media,duration,position,paused,seq,updated,expires)
        VALUES(?,?,?,?,?,?,?,?,0,?,?)`,room,d.person,d.id,title,media,duration,seconds(b.position,duration),
        b.paused===false?0:1,this.now,this.now+SESSION)
    ]);
    must(r.meta.changes,"A room is already open on your account. End it there or wait 45 seconds after disconnecting.",409);
    return {id:room};
  }
  async room(action:string,b:Body,d:Device) {
    const room=id(b.room), p=d.person, now=this.now;
    if(action==="leave" || action==="decline"){
      if(action==="leave") await this.q("DELETE FROM rooms WHERE id=? AND device=? AND host=?",room,d.id,p).run();
      await this.q("DELETE FROM seats WHERE room=? AND guest=?",room,p).run();
      return {};
    }
    if(action==="invite" || action==="kick"){
      const guest=id(b.person);
      if(action==="kick"){
        await this.q("DELETE FROM seats WHERE room=? AND guest=? AND EXISTS(SELECT 1 FROM rooms WHERE id=? AND device=?)",
           room,guest,room,d.id).run();
      } else {
        const [a,c]=[p,guest].sort();
        const r=await this.q(`INSERT OR IGNORE INTO seats(room,guest,joined,ready,seen)
          SELECT r.id,?,0,0,0 FROM rooms r WHERE r.id=? AND r.host=? AND r.device=? AND r.expires>? AND r.updated>?
          AND EXISTS (SELECT 1 FROM friends WHERE a=? AND b=? AND accepted=1)
          AND (SELECT COUNT(*) FROM seats WHERE room=?)<12`,guest,room,p,d.id,now,now-STALE,a,c,room).run();
        must(r.meta.changes,"Choose an accepted friend who isn’t already invited. A room holds 12 guests.",409);
      }
      return {};
    }
    if(action==="pulse"){
      must(Number.isSafeInteger(b.seq) && Number(b.seq)>0 && typeof b.paused==="boolean","Invalid clock sample.");
      const position=seconds(b.position);
      const r=await this.q(`UPDATE rooms SET seq=?,position=MIN(duration,?),paused=?,updated=?
        WHERE device=? AND id=? AND seq<? AND expires>? AND updated>? RETURNING seq`,
        b.seq,position,b.paused?1:0,now,d.id,room,b.seq,now,now-STALE).first();
      if(!r){
        const active=await this.q("SELECT seq FROM rooms WHERE device=? AND id=? AND expires>? AND updated>?",d.id,room,now,now-STALE).first();
        must(active,"This room has ended.",410);
      }
      const {results}=await this.q(`SELECT s.guest AS id,p.name,s.joined,
        CASE WHEN s.seen>? THEN s.ready ELSE 0 END AS ready,
        CASE WHEN s.seen>? THEN 1 ELSE 0 END AS online FROM seats s JOIN people p ON p.id=s.guest
        WHERE s.room=? ORDER BY p.name COLLATE NOCASE`,now-11000,now-11000,room).all();
      return {seats:results};
    }
    if(action==="join"){
      const r=await this.q(`UPDATE seats SET joined=1,ready=0,seen=? WHERE room=? AND guest=?
        AND EXISTS(SELECT 1 FROM rooms WHERE id=? AND updated>? AND expires>?)`,
        now,room,p,room,now-STALE,now).run();
      must(r.meta.changes,"Ask your friend for a new invitation.",410);
    }
    const row=await this.q(`SELECT r.*,p.name FROM rooms r JOIN seats s ON s.room=r.id JOIN people p ON p.id=r.host
      WHERE r.id=? AND s.guest=? AND s.joined=1 AND r.updated>? AND r.expires>?`,room,p,now-STALE,now).first<Room>();
    must(row,"The room ended or your invitation was withdrawn.",410);
    if(action==="follow" && typeof b.ready==="boolean") {
      await this.q("UPDATE seats SET ready=?,seen=? WHERE room=? AND guest=? AND joined=1",b.ready?1:0,now,room,p).run();
    }
    // Supply an age, not a client wall time. Even completely different client clocks agree.
    const age=Math.max(0,Date.now()-row.updated);
    return {id:room,name:row.name,media:row.media,title:row.title,duration:row.duration,position:row.position,
      paused:!!row.paused,seq:row.seq,age};
  }

  async beginDiscord(d:Device) {
    const verifier=random(48), state=random(32);
    await this.q("INSERT OR REPLACE INTO links(state,device,verifier,expires) VALUES(?,?,?,?)",
      await hash(state),d.id,verifier,this.now+10*MIN).run();
    const params=new URLSearchParams({client_id:CLIENT,response_type:"code",scope:"identify",redirect_uri:CALLBACK,
        state,code_challenge:await hash(verifier),code_challenge_method:"S256",prompt:"consent"});
    return {url:"https://discord.com/oauth2/authorize?"+params};
  }
  callbackStage = "begin";
  async discordCallback(url:URL) {
    this.callbackStage="input";
    const state=url.searchParams.get("state"), grant=url.searchParams.get("code");
    must(state && /^[\w-]{43}$/.test(state) && grant && grant.length<=512,"Start again from Connect Discord in the app.");
    this.callbackStage="pending";
    const digest=await hash(state);
    const pending=await this.q("SELECT verifier FROM links WHERE state=? AND expires>? AND verifier IS NOT NULL",digest,this.now).first<{verifier:string}>();
    must(pending,"This request expired. Start again from your app.");
    // Workers on older compatibility dates reject redirect:"error" before making a request.
    // Return every redirect un-followed and reject all non-2xx responses at both endpoints.
    this.callbackStage="token-network";
    const token=await fetch("https://discord.com/api/oauth2/token",{
      method:"POST",redirect:"manual",body:new URLSearchParams({client_id:CLIENT,grant_type:"authorization_code",
        code:grant,redirect_uri:CALLBACK,code_verifier:pending.verifier}),
      headers:{"Content-Type":"application/x-www-form-urlencoded","User-Agent":DISCORD_AGENT,Accept:"application/json"},
    });
    this.callbackStage="token-"+token.status;
    if (!token.ok) {
      const answer=await token.json().catch(()=>null) as {error?:unknown,code?:unknown}|null;
      if(typeof answer?.error==="string" && ["invalid_client","invalid_grant","invalid_request","unsupported_grant_type","invalid_scope"].includes(answer.error))
        this.callbackStage+="-"+answer.error;
      if(typeof answer?.code==="number" && Number.isSafeInteger(answer.code))this.callbackStage+="-"+answer.code;
    }
    must(token.ok,"Discord couldn’t complete sign-in. Return to the app and try again.");
    const credentials=await token.json() as {access_token:string,scope:string};
    this.callbackStage="scope";
    must(credentials.access_token && credentials.scope==="identify","Discord did not return the requested permission.");
    this.callbackStage="identity-network";
    const res=await fetch("https://discord.com/api/v10/users/@me",{
      redirect:"manual",headers:{Authorization:"Bearer "+credentials.access_token,"User-Agent":DISCORD_AGENT,Accept:"application/json"}
    });
    this.callbackStage="identity-"+res.status;
    must(res.ok,"Discord could not confirm your profile. Try again.");
    const info=await res.json() as {id:string,username:string};
    must(/^\d{16,22}$/.test(info.id) && info.username,"Invalid Discord profile.");
    // Never store access or refresh tokens. The browser alone sees this one-use code.
    this.callbackStage="save";
    const pin=code(8);
    const saved=await this.q(`UPDATE links SET verifier=NULL,pinHash=?,discordId=?,discord=?,expires=?
      WHERE state=? AND verifier IS NOT NULL AND expires>?`,await hash(pin),info.id,
      label(info.username,40),this.now+5*MIN,digest,this.now).run();
    must(saved.meta.changes,"Start again from Connect Discord.");
    return pin;
  }
  async finishDiscord(b:Body,d:Device){
    const pin=compact(b.code);
    must(/^[A-Z2-9]{8}$/.test(pin),"Enter the eight characters from the Discord confirmation page.");
    const row=await this.q(`DELETE FROM links WHERE device=? AND pinHash=? AND expires>?
      RETURNING discordId,discord`,d.id,await hash(pin),this.now).first<{discordId:string,discord:string}>();
    must(row,"Incorrect or expired code. Check that you started sign-in on this device.",403);
    must(!d.discordId || d.discordId===row.discordId,"Disconnect the previous Discord account first.");
    const previous=await this.q("SELECT id FROM people WHERE discordId=?",row.discordId).first<{id:string}>();
    if(previous && previous.id!==d.person){
      // Only a fresh, unshared profile may move into an existing identity.
      const transfer=await this.q(`UPDATE devices SET person=? WHERE id=? AND person=?
        AND NOT EXISTS (SELECT 1 FROM friends WHERE a=? OR b=?)
        AND NOT EXISTS (SELECT 1 FROM rooms WHERE host=?)
        AND NOT EXISTS (SELECT 1 FROM devices WHERE person=? AND id<>?)
        AND NOT EXISTS (SELECT 1 FROM pairs WHERE person=? AND expires>?)
        AND EXISTS (SELECT 1 FROM people WHERE id=? AND discordId=?)`,
        previous.id,d.id,d.person,d.person,d.person,d.person,d.person,d.id,d.person,this.now,previous.id,row.discordId).run();
      must(transfer.meta.changes,"That Discord already has a friends list. Use a fresh profile to sign in without losing this one.",409);
      await this.q("DELETE FROM people WHERE id=? AND NOT EXISTS(SELECT 1 FROM devices WHERE person=?)",d.person,d.person).run();
    }
    const linked=await this.q("UPDATE OR IGNORE people SET name=CASE WHEN name='Movie guest' THEN ? ELSE name END,discordId=?,discord=? WHERE id=? AND (discordId IS NULL OR discordId=?)",
      row.discord,row.discordId,row.discord,previous?.id||d.person,row.discordId).run();
    must(linked.meta.changes,"Please reconnect Discord.",409);
    return {};
  }
}

export async function relay(req:Request,db:D1Database,wait:(promise:Promise<unknown>)=>void) {
  const url=new URL(req.url), store=new Store(db);
  const callback=url.pathname==="/discord/callback";
  try {
    if(callback){
      must(req.method==="GET","Open the link in your app.",405);
      const pin=await store.discordCallback(url);
      return landing(pin);
    }
    if(req.method==="GET" && url.pathname==="/api/v1/health") {
      await store.q("SELECT id FROM people LIMIT 0").all();
      return json({ok:true,protocol:1});
    }
    must(req.method==="POST","Use the desktop app.",405);
    const action=url.pathname.slice("/api/v1/".length);
    const b=await body(req);
    const ip=req.headers.get("CF-Connecting-IP")||"local";
    if(action==="register"||action==="claim") {
      const data=await store.start(action,b,ip);
      wait(store.cleanup());
      return json(data);
    }
    const d=await store.auth(req);
    if(action==="state"){
      if(Math.random()<.025) wait(store.cleanup());
      return json(await store.state(d));
    }
    if(action==="pulse"||action==="follow")return json(await store.room(action,b,d));
    await store.limit("change",d.person,90);
    switch(action){
      case "host": return json(await store.host(b,d));
      case "join": case "invite": case "leave": case "decline": case "kick":
        return json(await store.room(action,b,d));
      case "request": case "accept": case "remove":
        await store.limit("friend",d.person,30);
        return json(await store.friendship(action,b,d));
      case "connect":
        await store.limit("discord",d.id,8);
        return json(await store.beginDiscord(d));
      case "verify":
        await store.limit("pins",d.id,10,5*MIN);
        return json(await store.finishDiscord(b,d));
      default: return json(await store.account(action,b,d));
    }
  } catch(e){
    if(callback) {
      // Log only stage names, HTTP status and known provider error categories.
      // Never include the callback URL, grant, credentials, profile data or exception.
      if(store.callbackStage!=="input" && store.callbackStage!=="pending")
          console.error("FRAME Discord status "+store.callbackStage);
      return landing("error");
    }
    if(e instanceof Notice) return json({error:e.message},e.status);
    // Database, authorization and upstream response details stay out of error messages.
    return json({error:"Movie Night is reconnecting. Try again in a moment."},503);
  }
}
function landing(pin:string){
  return new Response(null,{status:303,headers:{Location:"/connected#"+pin,"Cache-Control":"no-store",
    "Referrer-Policy":"no-referrer","X-Content-Type-Options":"nosniff"}});
}

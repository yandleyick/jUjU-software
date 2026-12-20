(()=>{
"use strict";
const win=window.chrome?.webview, mac=window.webkit?.messageHandlers?.together;
if(mac)document.documentElement.classList.add("mac");
const $=id=>document.getElementById(id), body=$("surface"), modal=$("modal");
const pending=new Map();
let serial=0,state=null,section="friends",reading=false,queued=false,signature="",timer,working=false;
const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const svg=name=>`<svg aria-hidden="true"><use href="#${name}"/></svg>`;
const btn=(act,label,icon="",cls="",value="",attrs="")=>`<button type="button" data-act="${act}" data-val="${esc(value)}" class="${cls}" ${attrs}>${icon?svg(icon):""}${esc(label)}</button>`;
const iconBtn=(act,name,icon,val)=>btn(act,"",icon,"icon",val,`title="${esc(name)}" aria-label="${esc(name)}"`);
const initials=name=>esc((name||"?").split(/\s+/).slice(0,2).map(s=>Array.from(s)[0]).join("").toUpperCase());
const avatar=(name,muted=false)=>`<span aria-hidden="true" class="avatar ${muted?"b":""}">${initials(name)}</span>`;
const identity=(title,subtitle="")=>`<div class="grow"><strong class="ellipsis" title="${esc(title)}">${esc(title)}</strong>${subtitle?`<div class="sub ellipsis" title="${esc(subtitle)}">${esc(subtitle)}</div>`:""}</div>`;
const groups=code=>esc(code?.match(/.{1,4}/g)?.join("-"));
const friendLink=()=>state.origin+"invite#"+state.me.code;
const friends=()=>state.friends.filter(f=>f.status==="friend");
const fmt=v=>{let n=Math.max(0,Math.floor(v||0));return [Math.floor(n/3600)||null,Math.floor(n/60)%60,n%60].filter(x=>x!==null).map((x,i)=>i?String(x).padStart(2,"0"):x).join(":")};
const art=`<svg class="ticket" viewBox="0 0 300 205" aria-hidden="true">
  <g transform="rotate(9 160 96)" fill="var(--soft)" stroke="var(--accent)">
   <path d="M64 37h197a10 10 0 0 1 10 10v35a13 13 0 0 0 0 26v35a10 10 0 0 1-10 10H64a10 10 0 0 1-10-10v-35a13 13 0 0 0 0-26V47a10 10 0 0 1 10-10z"/>
   <path d="M219 37v116" stroke-dasharray="3 5"/><path d="M235 55h20m-20 6h20m-20 4h20m-20 9h20m-20 6h20m-20 6h20m-20 11h20m-20 4h20m-20 7h20m-20 5h20m-20 9h20m-20 7h20"/>
  </g>
  <g transform="rotate(-10 131 125)" fill="var(--accent)" stroke="var(--base)">
   <path d="M33 63h187a10 10 0 0 1 10 10v32a13 13 0 0 0 0 26v33a10 10 0 0 1-10 10H33a10 10 0 0 1-10-10v-33a13 13 0 0 0 0-26V73a10 10 0 0 1 10-10z" stroke-width="4"/>
   <path d="M179 65v107" stroke-dasharray="3 5"/>
   <g stroke="var(--on-accent)" fill="none"><rect x="52" y="84" width="105" height="68" rx="8"/><circle cx="104" cy="118" r="22"/>
   <path d="M194 86h20m-20 6h20m-20 4h20m-20 9h20m-20 6h20m-20 6h20m-20 11h20m-20 4h20m-20 7h20m-20 5h20m-20 8h20"/>
   <path d="m99 108 15 10-15 10z" fill="var(--on-accent)"/></g>
  </g>
  <path d="M22 38h21m-10-10v20m213 126h15m-7-8v16m14-170v15m-8-7h16" stroke="var(--accent)" stroke-width="2"/>
</svg>`;
function rpc(action,args={}){
  if(!win && !mac) return Promise.reject(new Error("Open this panel in FRAME or movie night."));
  const id="w"+(++serial);
  return new Promise((resolve,reject)=>{
    const slow=["import","repair","install","saveInvite","openFile"].includes(action);
    const timeout=setTimeout(()=>{pending.delete(id);reject(new Error("This is taking a while. Please try again."))},slow?86400000:30000);
    pending.set(id,{resolve,reject,timeout});
    try{(win||mac).postMessage({id,action,args})}catch(e){clearTimeout(timeout);pending.delete(id);reject(e)}
  });
}
function receive(p){
  if(!p)return;
  if(p.section){show(p.section,true);return}
  const job=pending.get(p.id);if(!job)return;
  pending.delete(p.id);clearTimeout(job.timeout);
  if(p.error)job.reject(new Error(String(p.error)));else job.resolve(p.result??{});
}
window.togetherReceive=receive;
win?.addEventListener("message",e=>receive(e.data));
function say(text,error=false){
  if(modal.open && $("feedback")){const el=$("feedback");el.textContent=text;el.className=error?"error":"nowtag";el.hidden=false;return}
  const t=$("toast");t.textContent=text;t.className=error?"error":"";t.hidden=false;
  clearTimeout(timer);timer=setTimeout(()=>t.hidden=true,error?6500:3000);
}
function show(next,fromNative=false){
  if(!["friends","room","youtube","profile"].includes(next))return;
  if(modal.open)modal.close();
  section=next;signature="";
  if(state)render();
  window.scrollTo(0,0);
  if(next==="youtube" && state?.missing==null)tools();
  if(fromNative)read();
}
async function tools(){try{await rpc("tools");await read()}catch(e){say(e.message,true)}}
async function read(){
  if(reading){queued=true;return}
  reading=true;
  try{
    const next=await rpc("state");
    if(!next.media||!next.badge)throw new Error("Restart the app to open Watch together.");
    const fresh=!state;
    if(state?.me && !next.me && modal.open)modal.close();
    state=next;
    render();
    if(fresh&&section==="youtube"&&state.missing==null)tools();
  }catch(e){if(!state){body.textContent=e.message}else say(e.message,true)}
  finally{reading=false;if(queued){queued=false;void read()}}
}
const inviteRows=()=>state.invites.map(v=>`<div class="row">${avatar(v.name)}${identity(v.name+(v.joined?" · Rejoin":" invited you"),v.title)}<div class="actions">${btn("join",v.joined?"Rejoin":"Join","","primary mini",v.id)}${iconBtn("decline","Decline invitation from "+v.name,"close",v.id)}</div></div>`).join("");
function inbox(){
  const asks=state.friends.filter(f=>f.status==="request");
  if(!asks.length&&!state.invites.length)return "";
  const invited=state.room&&state.invites.length?`<p>Leave your room to view ${state.invites.length} other invitation${state.invites.length===1?"":"s"}.</p>`:inviteRows();
  return `<div class="block inbox"><h3 class="category">Invitations</h3>${invited}${asks.map(f=>`<div class="row">${avatar(f.name)}${identity(f.name,"Friend request")}<div class="actions">${btn("accept","Accept","","primary mini",f.id)}${iconBtn("remove","Decline friend request","close",f.id)}</div></div>`).join("")}</div>`;
}
function welcome(){
  if(state.signedIn)return `<div class="empty">${svg("sync")}<h2>Opening your friends list</h2><p>Reconnect to the internet to finish signing in.</p>${btn("refresh","Retry")}</div>`;
  return `<div class="intro"><div class="hero"><div><span class="nowtag">${svg("lock")} Invite only</span><h1>Watch together</h1><p>Play, pause and skip in sync. One friends list works on Windows and Mac.</p></div>${art}</div>
    <div class="block stack">
      <form data-form="register">
        <label for="name">Your display name</label>
        <div class="inline adapt"><input id="name" name="name" placeholder="What should friends call you?" maxlength="32" required autocomplete="nickname"><button class="primary" type="submit">Continue</button></div>
      </form>
      <div class="divider">or</div>
      ${btn("connect","Connect Discord","discord","discord wide")}
      ${btn("claim","Link an existing device","screen","basic wide")}
    </div><p class="tip">Your friends list syncs through the relay. Videos stay on your own devices.</p></div>`;
}
function friendRow(f,roomOnly=false){
  const r=state.room;
  const seat=r?.seats?.find(s=>s.id===f.id);
  const sub=seat?(seat.joined?(!seat.online?"Reconnecting":seat.ready?"Ready":"Choosing video"):"Invited"):f.status==="sent"?"Request sent":f.discord?"@"+f.discord:"";
  let buttons="";
  if(f.status==="friend"&&!r?.guest){
    if(seat) buttons+=btn("shareRoom","Discord","discord","mini",f.id);
    else if(r||state.media.ready)buttons+=btn("invite",r?"Invite":"Watch","plus","mini",f.id);
    else if(!roomOnly)buttons+=btn("room","Watch","room","mini");
  }
  buttons+=iconBtn("friend","Manage "+f.name,"more",f.id);
  return `<div class="row">${avatar(f.name,!!seat&&!seat.ready)}${identity(f.name,sub)}<div class="actions">${buttons}</div></div>`;
}
function friendPage(){
  if(!state.me)return welcome();
  const list=friends(), sent=state.friends.filter(f=>f.status==="sent");
  return `<div class="title"><div><h1>Friends</h1></div><div class="actions">${btn("share","Share link","copy")}${btn("add","Add friend","plus","primary")}</div></div>
   ${inbox()}
   ${list.length?`<h3 class="category">Your friends <span>${list.length}</span></h3>${list.map(f=>friendRow(f)).join("")}`:`<div class="empty">${svg("friends")}<h2>Invite your first friend</h2><p>Send a friend link in Discord, then accept their request here. Only friends you invite can join a room.</p>
    <div class="actions">${btn("discordShare","Share in Discord","discord","discord")}${btn("save","Save invitation","file")}</div></div>`}
   ${sent.length?`<h3 class="category">Sent requests</h3>${sent.map(f=>friendRow(f)).join("")}`:""}
   <div class="identity">${avatar(state.me.name)}<div class="grow"><div class="sub">Your friend code</div><div class="code">${groups(state.me.code)}</div></div>
     <div class="actions">${btn("copyCode","Copy","copy","mini")}${btn(state.me.discord?"profile":"connect",state.me.discord?"@"+state.me.discord:"Connect Discord","discord","mini")}</div>
   </div>
   <div class="line tip"><span>Shared by FRAME and movie night</span>${btn("profile","Your devices","screen","text")}</div>`;
}
function roomPage(){
  if(!state.me)return welcome();
  const m=state.media,r=state.room;
  const picks=`<div class="actions">${btn("openFile","Open file","folder")}${btn("library","Library","library")}${btn("youtube","YouTube","youtube")}</div>`;
  const title=`<div class="title"><div><h1>${r?"Watch together":"Watch room"}</h1></div>${r?btn("end",r.guest?"Leave room":"End room","","danger"):`<span class="nowtag">${svg("lock")}Invite only</span>`}</div>`;
  if(!r && !m.title)return title+inbox()+`<div class="player empty">${svg("room")}<h2>Choose what to watch</h2><p>Open a movie or save a YouTube video, then start a private room and invite friends.</p>${picks}</div>`;
  let note="",controls="";
  if(!r){
    note=m.ready?"You control play, pause and seeking. Your friends follow along.":m.issue||"Waiting for playback to load…";
    controls=btn("host","Start room","room","primary","",m.ready?"":"disabled")+btn("openFile","Change file","folder");
  }else if(r.guest){
    if(r.match){
      note=r.name+" controls playback. You can change your volume and subtitles."+(r.alternate?" You selected an alternate copy.":"");
      controls=btn("close","Back to video","room","primary")+btn("resync","Sync now","sync");
    }else if(r.youtube){
      note="Save the same YouTube video to join "+r.name+" at the current time.";
      controls=btn("joinVideo","Open YouTube import","youtube","primary",r.youtube)+btn("library","Library","library");
    }else{
      note=m.title&&m.ready?(r.canConfirm?"This copy has a different file signature. Only use it if you know the cut is the same.":"This file doesn’t match the host’s cut. Open a matching copy."):"Open your own copy of this movie. Playback will sync when the files match.";
      controls=btn("openFile","Open your copy","folder","primary")+btn("library","Library","library")+(r.canConfirm?btn("cut","Same cut"):"");
    }
  }else{
    note="Use your player to pause, seek or resume for everyone.";
    controls=btn("close","Back to video","room","primary")+btn("resync","Sync now","sync");
  }
  const seats=r?.seats||[];
  const active=friends().filter(x=>seats.some(s=>s.id===x.id));
  const ready=friends().filter(x=>!active.includes(x));
  return title+inbox()+`<div class="player">
    <span class="nowtag">${svg("room")}${esc(r?state.badge.status:"On this device")}</span>
    <h2>${esc(r?.title||m.title)}</h2><p>${esc(note)}</p>
    <progress id="movieProgress" aria-label="Playback position" max="100" value="0"></progress>
    <div class="line time"><span id="movieTime"></span><span id="movieStats"></span></div>
    <div class="actions">${controls}</div></div>
    ${r?.guest?"":`<div class="line"><h3>${r?"Invite friends":"Friends"}</h3>${btn("add","Add friend","plus","text")}</div>
    ${active.map(f=>friendRow(f,true)).join("")}${ready.map(f=>friendRow(f,true)).join("")}
    ${friends().length?"":`<div class="empty"><p>Share your friend link to add someone first.</p>${btn("share","Share friend link","copy")}</div>`}`}
    ${r?.guest?`<p class="tip">${svg("lock")} This invitation belongs to your profile.</p>`:""}`;
}
let ytLink="", ytError="", pendingPin=false;
function videoPage(){
  const incoming=state.room?.guest && state.room.youtube;
  const explainer=state.missing?.length?`<h3>Finish setup</h3><p>Download the missing tools for this device (${esc(state.missing.join(", "))}). Files are checked before use.</p>
     <div class="actions">${btn("install","Download tools","save")}</div>`:state.missing?`<details class="tools"><summary>Video tools</summary><p>yt-dlp, FFmpeg and Deno are available. If importing stops working, you can install the versions checked for this release.</p>
     <div class="actions">${btn("repairAsk","Install checked versions","","mini")}</div></details>`:`<p class="tip">Checking video tools…</p>`;
  return `<div class="intro video"><div class="iconbox">${svg("youtube")}</div>
     <div class="title"><div><h1>Save from YouTube</h1>
     <p>Keep the best available video and audio without re-encoding. Your saved copy opens in the player and stays in your library.</p></div></div>
     ${incoming?`<div class="block inbox stack"><div>${identity(state.room.title,"Invited by "+state.room.name)}</div>${btn("prefill","Use the room’s video","room","mini",incoming)}</div>`:""}
     <div class="block stack">
       <form data-form="import"><label for="video">YouTube link</label><div class="inline adapt">
        <input id="video" name="url" type="text" autocomplete="off" placeholder="https://www.youtube.com/watch?v=…" maxlength="4096" value="${esc(ytLink)}" spellcheck="false" required>
        <button type="submit" class="primary" id="importAction">${svg("save")}Save &amp; play</button></div>
        <div id="transfer" hidden><div class="line"><strong id="progressText" role="status"></strong>${btn("cancelImport","Cancel","","mini")}</div><progress id="downloadProgress" aria-label="Download progress" max="1"></progress></div>
        <p id="ytError" class="error tip" ${ytError?"":"hidden"}>${esc(ytError)}</p>
       </form>
       <div id="toolDetail" class="stack">${explainer}</div>
     </div>
     <p class="tip">Only save videos you have permission to download. Live streams, private videos and some restricted videos may be unavailable.</p>
     <div class="identity">${svg("room")}<div class="grow"><h3>Watch the same video together</h3><p class="sub">Each person saves a copy. The room matches the YouTube ID, even at different resolutions.</p></div>${btn("room","Room")}</div></div>`;
}
function profilePage(){
  const m=state.me;
  if(!m)return welcome();
  return `<div class="title"><div><h1>Your profile</h1></div>${btn("friends","Friends","friends")}</div>
    <div class="block">
      <div class="row">${avatar(m.name)}${identity(m.name,"Name shown to friends")}${btn("rename","Edit","","mini")}</div>
      <div class="row">${svg("discord")}${identity(m.discord?"@"+m.discord:"Discord",m.discord?"Connected":"Use one profile across both apps")}${m.discord?btn("unlink","Disconnect","","mini"):btn("connect","Connect","","discord mini")}</div>
      <div class="row">${svg("friends")}${identity(groups(m.code),"Your friend code")}${btn("rotateAsk","Replace code","","mini")}</div>
    </div>
    <div class="line" style="margin-top:24px"><h3>Linked devices</h3>${btn("pair","Link a device","plus","text")}</div>
    <p class="sub">Use the same Discord account or a private device code to share this list.</p>
    ${!m.discord && state.devices.length===1 && !state.friends.length && !state.room ? btn("usePair","Enter a code from your other device","screen","text"):""}
    ${state.devices.map(d=>`<div class="row">${svg("screen")}${identity(d.platform,d.id===m.device?"This device":new Date(d.seen).toLocaleDateString())}${d.id===m.device?btn("signOut","Sign out","","mini"):btn("revokeAsk","Unlink","","mini danger",d.id)}</div>`).join("")}
    <div class="line tip">${btn("eraseAsk","Delete profile","","danger basic mini")}${btn("refresh","Refresh","sync","mini")}</div>`;
}
function render(){
  const s=state,m=s.me,r=s.room;
  document.querySelectorAll("nav button").forEach(el=>{
    if(el.dataset.act===section)el.setAttribute("aria-current","page");else el.removeAttribute("aria-current")
  });
  $("count").hidden=!s.badge.count;$("count").textContent=s.badge.count;
  $("live").hidden=!r;
  $("profile").hidden=!m;
  if(m){$("profile").innerHTML=initials(m.name);$("profile").title=m.name+" · Profile and devices"}
  const alerts=(pendingPin&&!m?.discord?`<div>Complete Discord sign-in${btn("pin","Enter code","","mini")}</div>`:"")+(!s.online&&s.signedIn?`<div>Offline · Showing your saved friends${btn("refresh","Retry","sync","mini")}</div>`:"")+
    (s.storageIssue?`<div>Check your profile folder. Local changes couldn’t be saved.</div>`:"")+
    (s.notice?`<div>${esc(s.notice)}${iconBtn("dismiss","Dismiss","close")}</div>`:"")+
    (section!=="room"&&r?`<div><span class="ellipsis">${esc(s.badge.status)} · ${esc(r.title)}</span>${btn("room","Room","room","mini")}</div>`:"")+
    (section!=="youtube"&&s.progress?`<div>${esc(s.progress.message)}${btn("youtube","View","","mini")}</div>`:"");
  if(alerts!==$("alerts").dataset.html){$("alerts").innerHTML=alerts;$("alerts").dataset.html=alerts}
  // Keep active edits and keyboard focus across periodic state and clock updates.
  const key=JSON.stringify([section,!!m,s.signedIn,
    section==="youtube"?[s.missing,r?.id]:[m,s.friends,s.invites,s.media.title,s.media.ready,s.media.issue,
      r&&[r.id,r.match,r.canConfirm,r.alternate,r.seats],s.badge.status,section==="profile"?s.devices.map(d=>d.id):null]]);
  if(signature!==key){
    const active=document.activeElement,inBody=body.contains(active);
    const field=inBody&&active.tagName==="INPUT"?[active.id,active.value,active.selectionStart,active.selectionEnd]:null;
    const button=inBody&&active.tagName==="BUTTON"?[active.dataset.act,active.dataset.val]:null;
    const opened=body.querySelector("details[open]");
    signature=key;
    body.innerHTML=section==="youtube"?videoPage():section==="room"?roomPage():section==="profile"?profilePage():friendPage();
    if(opened&&body.querySelector("details"))body.querySelector("details").open=true;
    if(field && $(field[0])){const t=$(field[0]);t.value=field[1];t.focus({preventScroll:true});t.setSelectionRange(field[2],field[3])}
    else if(button)Array.from(body.querySelectorAll("button")).find(b=>b.dataset.act===button[0]&&b.dataset.val===button[1])?.focus({preventScroll:true});
  }
  if($("movieProgress")){
    const v=r||s.media;
    $("movieProgress").value=v.duration?100*v.position/v.duration:0;
    $("movieTime").textContent=fmt(v.position)+" / "+fmt(v.duration);
    $("movieStats").textContent=r?.guest&&r.match&&!r.stalled?Math.round(Math.abs(r.drift)*1000)+" ms apart":v.paused?"Paused":"Playing";
  }
  if($("transfer")){
    const p=s.progress;
    $("transfer").hidden=!p;
    $("importAction").disabled=!!p;
    $("video").disabled=!!p;
    $("toolDetail").hidden=!!p;
    if(p){
      $("progressText").textContent=p.message;
      if(p.fraction!=null)$("downloadProgress").value=p.fraction;
      else $("downloadProgress").removeAttribute("value");
    }
  }
}
const form=(action,label,name,placeholder,cta,extras="",value="",max=64)=>`<form data-form="${action}">
  <div><label for="formField">${esc(label)}</label><input id="formField" name="${name}" placeholder="${esc(placeholder)}" value="${esc(value)}" maxlength="${max}" required autocomplete="off" autocapitalize="off" spellcheck="false" autofocus></div>${extras}
  <button class="primary" type="submit">${esc(cta)}</button></form>`;
function dialog(title,html){
  if(modal.open)modal.close();
  modal.innerHTML=`<div class="title"><h2 id="modal-title">${esc(title)}</h2>${iconBtn("back","Close","close")}</div><div class="stack">${html}<p role="status" id="feedback" hidden></p></div>`;
  modal.showModal();
  modal.querySelector("input")?.focus();
}
function confirmAction(title,info,act,cta,value="",danger=false){
  dialog(title,`<p>${esc(info)}</p><div class="actions end">${btn("back","Cancel")}${btn(act,cta,"",danger?"destructive":"primary",value)}</div>`);
}
function discordDialog(){
  dialog("Finish connecting",`<p>Approve basic access in Discord, then paste the one-time code shown in your browser. Keep it private.</p>
  ${form("verify","Confirmation code","code","ABCD-EFGH","Connect account")}
  ${btn("connect","Reopen Discord","discord","basic")}`);
}
function share(){
  dialog("Share a friend link",`<p>Send this privately. They can request to be your friend. Joining a room requires a separate invitation.</p>
    <div class="linkbox stack"><span class="code">${groups(state.me.code)}</span>
      <div class="sub">${esc(friendLink())}</div></div>
    ${btn("discordShare","Copy and open Discord","discord","discord wide")}
    <div class="actions">${btn("copyLink","Copy link","copy")}${btn("save","Save invitation","file")}</div>
    <p class="sub">You choose the conversation and press Send. The attachment is a plain text file.</p>`);
}
function addFriend(){
  dialog("Add a friend",`<p>Paste a link, a friend code or the contents of their invitation.</p>
     ${form("request","Friend link or code","code","XXXX-XXXX-XXXX","Send request","","",4096)}
     <div class="divider">or</div>${btn("share","Share your own link","copy")}`);
}
function editFriend(id){
  const f=state.friends.find(x=>x.id===id);if(!f)return;
  const seat=state.room?.seats.find(x=>x.id===id);
  dialog(f.name,`${f.discord?`<p>Discord · @${esc(f.discord)}</p>`:""}
    ${seat?btn("kick",seat.joined?"Remove from room":"Withdraw invitation","room","",id):""}
    ${f.status==="friend"&&f.discordId?btn("discordFriend","Open Discord profile","discord","",id):""}
    ${btn(f.status==="sent"?"remove":"removeAsk",f.status==="sent"?"Cancel request":"Remove friend","","danger",id)}`);
}
function openPair(code){
  const until=Date.now()+300000;
  dialog("Link your other device",`<p>On your other device, open Friends and choose <strong>Link an existing device</strong>.</p>
    <div class="linkbox stack"><span class="code">${groups(code)}</span><span class="sub" id="expires">Valid for five minutes</span></div>
    <p>Keep this code private. It gives full access to your profile and friends list.</p>
    <div class="actions">${btn("copyPair","Copy device code","copy","primary",code)}${btn("cancelPair","Cancel code")}</div>`,"pair");
  const el=$("expires");
  const tick=setInterval(()=>{
    if(el!==$("expires")||!modal.open){clearInterval(tick);return}
    if(Date.now()>=until){clearInterval(tick);modal.close();say("Device code expired.");return}
    el.textContent="Expires in "+fmt((until-Date.now())/1000);
  },1000);
}

async function act(action,v="",fields={}){
  if(action==="back"){modal.close();return}
  if(action==="close"){await rpc("close");return}
  if(!state)return;
  const m=state.me,r=state.room;
  if(["friends","youtube","room","profile"].includes(action)){show(action);return}
  switch(action){
    case "refresh":await rpc("refresh");break;
    case "dismiss":await rpc("dismiss");break;
    case "claim":dialog("Link this device",`<p>Open your profile on your other device and select <strong>Link a device</strong>. Use only your own private code here.</p>${form("claimCode","Device code","code","XXXX-XXXX-XXXX-XXXX","Link device")}`);return;
    case "usePair":dialog("Use your existing profile",`<p>This replaces the empty profile on this computer, including its friend code. Enter a code from <strong>Link a device</strong> on your own other computer.</p>${form("switchPair","Private device code","code","XXXX-XXXX-XXXX-XXXX","Replace empty profile")}`);return;
    case "switchPair":await rpc("switchPair",fields);pendingPin=false;modal.close();section="friends";say("Device linked");break;
    case "register": case "claimCode":
      await rpc(action==="claimCode"?"claim":"register",fields);modal.close();break;
    case "connect":
      if(!state.signedIn)await rpc("register",{name:$("name")?.value.trim()||"Movie guest"});
      await rpc("connect");pendingPin=true;discordDialog();break;
    case "pin":discordDialog();return;
    case "verify":await rpc("verify",fields);pendingPin=false;modal.close();say("Connected to Discord");break;
    case "unlink":confirmAction("Disconnect Discord?","Friends and rooms stay on your profile. Your Discord handle will no longer appear on your friends list.","disconnect","Disconnect");return;
    case "share":share();return;
    case "add":addFriend();return;
    case "friend":editFriend(v);return;
    case "removeAsk":confirmAction("Remove friend?","They will lose access to your room. You can exchange a new friend link later.","remove","Remove",v,true);return;
    case "copyCode":case "copyLink":case "copyPair":
      await rpc("copy",{text:action==="copyCode"?m.code:action==="copyPair"?v:friendLink()});
      say(action==="copyLink"?"Link copied":"Code copied");return;
    case "discordShare":case "save":{
      const text=`Add me in FRAME or movie night.\n\n${friendLink()}\n\nOpen Friends, choose Add friend and paste the link. We’ll both confirm before we watch together.`;
      if(action==="save"){const result=await rpc("saveInvite",{text});if(!result.cancelled)say("Invitation saved");return}
      await rpc("copy",{text});await rpc("discord");say("Copied. Paste the link in your Discord conversation.");return;
    }
    case "shareRoom":
      await rpc("copy",{text:"I invited you to watch with me in FRAME or movie night. Open Friends and choose Join in your invitations. "+state.origin});
      await rpc("discordFriend",{person:v});say("Copied an invitation reminder. Paste it in Discord.");return;
    case "discordFriend":await rpc("discordFriend",{person:v});return;
    case "request":await rpc("request",fields);modal.close();say("Friend request sent");break;
    case "accept":case "remove":case "kick":
      await rpc(action,{person:v});modal.close();say(action==="accept"?"Friend added":action==="kick"?"Room access removed":"Connection removed");break;
    case "pair":openPair((await rpc("pair")).code);return;
    case "rename":dialog("Your display name",form("saveName","Name","name","Display name","Save","",m.name,32));return;
    case "saveName":await rpc("rename",fields);modal.close();break;
    case "rotateAsk":confirmAction("Replace friend code?","Existing friends will stay. Old friend links will stop working.","rotate","Replace code");return;
    case "revokeAsk":confirmAction("Unlink this device?","It will lose access to your profile and rooms when it reconnects.","revoke","Unlink",v,true);return;
    case "signOut":confirmAction("Sign out here?","The local address book will be cleared. Your videos stay on this device. Keep another linked device or Discord connection for access.","logout","Sign out");return;
    case "eraseAsk":
      dialog("Delete this profile?",`<p>This permanently removes your friends, invites, rooms and linked devices from the relay. Videos on your computer stay in place.</p>
      ${form("erase","Type DELETE to confirm","confirmation","DELETE","Delete my profile")}`);return;
    case "erase":
      if(fields.confirmation!=="DELETE")throw new Error("Type DELETE in capital letters.");
      await rpc("erase",{confirm:m.id});modal.close();pendingPin=false;section="friends";break;
    case "disconnect": case "rotate": case "revoke": case "cancelPair": case "logout":
      await rpc(action,action==="revoke"?{device:v}:{});modal.close();if(action==="logout"){pendingPin=false;section="friends"}break;
    case "openFile":case "library":await rpc(action);return;
    case "host":await rpc("host");break;
    case "invite":
      if(!r)await rpc("host");
      await rpc("invite",{person:v});section="room";say("Invitation sent in the app");break;
    case "decline":case "join":
      await rpc(action,{room:v});if(action==="join")section="room";break;
    case "end":if(r?.guest)await rpc("leave");else {confirmAction("End this room?","Everyone will disconnect and the invitations will expire.","leave","End room","",true);return}break;
    case "cut":confirmAction("Use this copy?","The running times match, but the files differ. Choose this only if you know the scenes and opening credits align.","confirmCut","Use this copy");return;
    case "leave":case "resync":case "confirmCut":await rpc(action);modal.close();if(action==="resync")say("Updating playback");break;
    case "joinVideo":case "prefill":
      if(!/^[\w-]{11}$/.test(v))return;
      ytLink="https://www.youtube.com/watch?v="+v;ytError="";show("youtube");$("video").value=ytLink;return;
    case "install":case "repairAsk":
      confirmAction("Set up video tools?",action==="install"?"Download missing copies of yt-dlp, FFmpeg and Deno from their release providers for your user account? Large downloads may take a few minutes.":"Download and check fresh copies of yt-dlp, FFmpeg and Deno for your user account? System installations stay untouched.",action==="install"?"installNow":"repairNow","Download");return;
    case "import":case "installNow":case "repairNow":{
      modal.close();ytError="";if($("ytError"))$("ytError").hidden=true;
      const op=action==="import"?"import":action==="repairNow"?"repair":"install";
      if(op==="import")ytLink=fields.url;
      try{await rpc(op,fields);if(op!=="import")say("Video tools are ready")}
      catch(e){ytError=e.message;if($("ytError")){$("ytError").textContent=ytError;$("ytError").hidden=false}else say(ytError,true)}
      if(section==="youtube")await tools();
      break;
    }
    case "cancelImport":await rpc("cancelImport");break;
    default:return;
  }
  await read();
}
async function run(action,button,fields){
  if(working && action!=="cancelImport" && action!=="back" && action!=="close")return;
  const exclusive=!["import","repairNow","installNow","save","openFile","back","close","cancelImport"].includes(action);
  if(exclusive)working=true;
  const spinner=setTimeout(()=>{if(button?.isConnected)button.classList.add("sending")},160);
  try{await act(action,button?.dataset.val,fields)}
  catch(e){say(e.message,true);void read()}
  finally{if(exclusive)working=false;clearTimeout(spinner);button?.classList.remove("sending")}
}
document.addEventListener("click",e=>{
  const button=e.target.closest("button[data-act]");if(!button||button.disabled)return;
  void run(button.dataset.act,button);
});
document.addEventListener("submit",e=>{
  e.preventDefault();
  const f=e.target;if(!f.dataset.form)return;
  const args=Object.fromEntries(new FormData(f).entries());
  void run(f.dataset.form,e.submitter,args);
});
document.addEventListener("input",e=>{if(e.target.id==="video")ytLink=e.target.value});
document.addEventListener("keydown",e=>{
  if(e.key==="Escape"&&!modal.open){e.preventDefault();void run("close")}
});
document.addEventListener("visibilitychange",()=>{if(!document.hidden)read()});
modal.addEventListener("close",()=>{ if(!modal.open)modal.replaceChildren() });
setInterval(()=>{if(!document.hidden)void read()},950);
void read();
})();

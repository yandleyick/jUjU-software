/** Offline verifier for FRAME and movie night. Node.js 20+ with no packages.
 *  Use "node verify.mjs" beside the manifest to check all files one level up.
 *  Or pass one or more paths. Files can be renamed. No network requests.
 *  Use --folder PATH for a fresh app extraction or --reports for the signed records.
 */
import { createHash, createPublicKey, createVerify, verify } from "node:crypto";
import { constants, createReadStream } from "node:fs";
import { lstat, readFile, readdir, readlink, stat } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { basename, resolve } from "node:path";
const trusted="c829a113f1ce01434eb9f04a24f19e752292f76b47c5dc75934a0188c61bd58f";
const here = fileURLToPath(new URL(".",import.meta.url));
const contents = name=>readFile(resolve(here,name));
const sha = data=>createHash("sha256").update(data).digest("hex");
async function signedText(key,name){
  const [data,signature]=await Promise.all([contents(name),contents(name+".sig")]);
  if(!verify("sha256",data,key,signature))throw Error("Invalid signature on "+name+".");
  return data.toString("utf8");
}
async function inventory(key,bytes,manifest){
  const data=JSON.parse(await signedText(key,"installed-files.txt"));
  if(data.schema!==1 || data.release!==sha(bytes) || !Array.isArray(data.apps) || data.apps.length!==2)
    throw Error("The folder inventory belongs to another release.");
  for(const app of data.apps){
    if(!manifest.files.some(f=>f.name===app.archive && f.sha256===app.sha256) ||
       !app.entries || !Object.keys(app.entries).length)throw Error("Invalid app inventory.");
  }
  return data.apps;
}
async function checkFolder(path,apps){
  const root=resolve(path);
  if(!(await lstat(root)).isDirectory())throw Error("Select the extracted app directory itself.");
  const names=await readdir(root);
  const matches=apps.filter(app=>names.includes(Object.keys(app.entries)[0].split("/")[0]));
  if(matches.length!==1)throw Error("Select Frame-win-x64 or movie night.app from a fresh extraction.");
  const app=matches[0], expected=new Map(Object.entries(app.entries));
  const dirs=new Set();
  for(const name of expected.keys()){
    for(let i=name.indexOf("/");i!==-1;i=name.indexOf("/",i+1))dirs.add(name.slice(0,i));
  }
  const total=expected.size;
  async function walk(parent,prefix,children){
    for(const child of children){
      const relative=prefix+child, full=resolve(parent,child);
      const info=await lstat(full);
      if(info.isDirectory() && dirs.has(relative)){
        await walk(full,relative+"/",await readdir(full));
        continue;
      }
      const entry=expected.get(relative);
      if(!entry)throw Error("Unexpected item "+JSON.stringify(relative));
      const [kind,size,hash]=entry;
      let actual;
      if(kind==="link"){
        if(!info.isSymbolicLink())throw Error("Expected a symbolic link at "+relative);
        actual=sha(await readlink(full,{encoding:"buffer"}));
      }else{
        if(!info.isFile() || info.size!==size)throw Error("Wrong file type or size at "+relative);
        if(app.folder.endsWith(".app") && process.platform!=="win32" &&
            Boolean(info.mode&0o111)!==(kind==="exec"))throw Error("Execution mode differs at "+relative);
        const hashState=createHash("sha256");
        const flags=constants.O_RDONLY | (constants.O_NOFOLLOW??0);
        for await(const chunk of createReadStream(full,{flags}))hashState.update(chunk);
        actual=hashState.digest("hex");
      }
      if(actual!==hash)throw Error("Content differs at "+relative);
      expected.delete(relative);
    }
  }
  await walk(root,"",names);
  if(expected.size)throw Error("Missing "+expected.keys().next().value);
  console.log("MATCH   "+app.folder+"   "+total+" entries match the signed inventory for "+app.archive+".");
  console.log("This checks a fresh extraction only. OS trust and safety are separate checks.");
}
async function inspect(){
  const [bytes,sig,pem]=await Promise.all(["release.json","release.sig","release-key.pem"].map(contents));
  const key=createPublicKey(pem);
  const fingerprint=createHash("sha256").update(key.export({type:"spki",format:"der"})).digest("hex");
  if(fingerprint!==trusted)throw Error("The release public key does not match the trusted fingerprint.");
  const signature=Buffer.from(sig.toString("ascii").trim(),"base64");
  if(signature.length!==64 || !verify("sha256",bytes,{key,dsaEncoding:"ieee-p1363"},signature))
    throw Error("Invalid signature on release.json.");
  if(!verify("sha256",bytes,key,await contents("release.json.sig")))
    throw Error("Invalid OpenSSL signature on release.json.");
  const manifest=JSON.parse(bytes.toString("utf8"));
  if(manifest.schema!==1 || !Array.isArray(manifest.files) || !manifest.files.length ||
     manifest.files.some(f=>typeof f.name!=="string" || !/^[A-Za-z0-9][A-Za-z0-9 ._()+-]{0,199}$/.test(f.name) ||
     !Number.isSafeInteger(f.bytes) || f.bytes<1 || !/^[a-f0-9]{64}$/.test(f.sha256) ||
     typeof f.signature!=="string" || Buffer.from(f.signature,"base64").length<64))throw Error("Invalid release manifest.");
  console.log("Signature OK. "+manifest.title+" ("+manifest.published+")");
  const paths=process.argv.slice(2);
  if(paths[0]==="--folder"){
    if(paths.length!==2)throw Error("Use --folder followed by one extracted app folder.");
    return checkFolder(paths[1],await inventory(key,bytes,manifest));
  }
  if(paths[0]==="--reports"){
    if(paths.length!==1)throw Error("Use --reports by itself.");
    await inventory(key,bytes,manifest);
    const sums=await signedText(key,"SHA256SUMS.txt");
    if(sums.replace(/\r\n/g,"\n")!==manifest.files.map(f=>f.sha256+"  "+f.name+"\n").join(""))
      throw Error("Checksum list mismatch.");
    const scan=await signedText(key,"application-scan.txt");
    const record=await signedText(key,"verification-record.txt");
    for(const f of manifest.files){
      if(!record.includes(f.sha256) || (!f.name.includes("source") && !scan.includes(f.sha256)))
        throw Error("Report does not cover "+f.name);
    }
    for(const name of ["verify.mjs","installed-files.txt","SHA256SUMS.txt","release.json","application-scan.txt"]){
      if(!record.includes(sha(await contents(name))+"  "+name))throw Error("Record checksum mismatch for "+name);
    }
    console.log("MATCH   Signed checksum list, app inventory, scan report and verification record.");
    console.log("This offline check does not validate timestamp authority trust or rescan the apps.");
    return;
  }
  const all=paths.length===0;
  if(all)for(const f of manifest.files)paths.push(resolve(here,"..",f.name));
  let matches=0;
  for(const path of paths){
    try {
      const details=await stat(path);
      if(!details.isFile())throw Error("Expected a regular file.");
      const possible=manifest.files.filter(f=>f.bytes===details.size && (!all || f.name===basename(path)));
      if(!possible.length)throw Error("File size differs from this release.");
      const hash=createHash("sha256"), checker=createVerify("sha256");
      for await(const chunk of createReadStream(path)){hash.update(chunk);checker.update(chunk);}
      const sha256=hash.digest("hex"), match=possible.find(f=>f.sha256===sha256);
      if(!match)throw Error("SHA-256 differs from this release.");
      const der=await contents(match.name+".sig");
      if(der.toString("base64")!==match.signature || !checker.verify(key,der))
        throw Error("Individual signature does not match this file.");
      console.log("MATCH   "+basename(path)+(match.name!==basename(path)?" = "+match.name:"")+"  "+sha256);
      matches++;
    }catch(e){console.error("FAILED  "+basename(path)+"  "+e.message);}
  }
  if(matches!==paths.length)throw Error("Do not run an unmatched file.");
  console.log(matches+" of "+paths.length+" file(s) matched. This checks integrity only.");
}
inspect().catch(e=>{console.error(e.message);process.exitCode=1;});

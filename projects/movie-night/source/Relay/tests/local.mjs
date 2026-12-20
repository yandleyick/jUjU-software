// Test-only D1 adapter. Uses the same schema, prepared statements and Worker as production.
import { DatabaseSync } from "node:sqlite";
import { readFileSync, readdirSync } from "node:fs";
import { createServer } from "node:http";
import { relay } from "../worker/relay.ts";

export function database() {
  const db = new DatabaseSync(":memory:");
  db.exec("PRAGMA foreign_keys=ON;");
  for (const file of readdirSync("drizzle").filter(s=>s.endsWith(".sql")).sort()) {
    db.exec(readFileSync("drizzle/"+file,"utf8"));
  }
  class Query {
    constructor(sql,params=[]) {this.sql=sql;this.params=params;}
    bind(...args){return new Query(this.sql,args);}
    async first(){return db.prepare(this.sql).get(...this.params)??null;}
    runSync(){
      const q=db.prepare(this.sql);
      if(q.columns().length>0) return {results:q.all(...this.params),meta:{changes:0}};
      return {results:[],meta:q.run(...this.params)};
    }
    async all(){return this.runSync();}
    async run(){return this.runSync();}
  }
  return {db,prepare:sql=>new Query(sql),async batch(qs) {
    db.exec("BEGIN");
    try {const data=qs.map(x=>x.runSync()); db.exec("COMMIT"); return data;}
    catch(e){db.exec("ROLLBACK");throw e;}
  }};
}
export function server(port=0) {
  const mem=database();
  const app=createServer(async (req,res)=>{
    try{
      const chunks=[]; for await (const chunk of req) chunks.push(chunk);
      const request=new Request("http://localhost"+req.url,{method:req.method,headers:req.headers,
        body:chunks.length?Buffer.concat(chunks):undefined});
      const output=await relay(request,mem,p=>p.catch(console.error));
      res.writeHead(output.status,Object.fromEntries(output.headers));res.end(Buffer.from(await output.arrayBuffer()));
    }catch{res.writeHead(500);res.end();}
  });
  app.listen(port,"127.0.0.1",()=>console.log("Local test relay http://127.0.0.1:"+app.address().port));
  return app;
}
if(process.argv[2]==="serve") server(Number(process.argv[3]||47813));

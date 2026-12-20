import test from "node:test";
import assert from "node:assert/strict";
import config from "../next.config.ts";
import { automations } from "../src/features/workbench/automation.ts";
import { breakdown, measure, pendingPlans, uniqueVideos } from "../src/features/workbench/metrics.ts";
import { researchList, searchPath, initialFilter, weekly, recommendation } from "../src/features/workbench/hotspots.ts";
import { downloadHistory, downloadLabel, startDownload, waitDownload } from "../src/features/workbench/downloads.ts";

test("old links redirect before authentication, with the correct studio tab",async()=>{
  assert.deepEqual((await config.redirects()).map(r=>[r.source,r.destination]),[
    ["/tools/research","/hotspots"],["/tools/local-mix","/studio?tab=mix"],
    ["/tools/viral-clone","/studio?tab=clone"],["/analytics","/hotspots"],
  ]);
});

test("manual automation commands preserve the project scope, task and idempotency key",async()=>{
  const calls=[];
  const api=automations({call:(path,init)=>{calls.push([path,init.method??"GET",init.body&&JSON.parse(init.body)])}},"p");
  await api.list();await api.enable("collection",false);await api.run("track_a_mix","same");
  assert.deepEqual(calls,[
    ["/automations?project_id=p","GET",undefined],
    ["/automations/collection?project_id=p","PUT",{enabled:false}],
    ["/automations/track_a_mix/run?project_id=p","POST",{request_id:"same"}],
  ]);
});

test("TTS four-board union counts each video once, weights ER by observed views and preserves missing values",()=>{
  const a={video_id:"a",category:"x",author_id:"1",author_name:"same",gmv:"4.25",sku_orders:1,views:75,engagement_rate:"0.1"};
  const b={...a,video_id:"b",author_id:"2",gmv:"0",sku_orders:0,views:25,engagement_rate:"0.3"};
  const c={video_id:"c",gmv:null,views:50,engagement_rate:null,sku_orders:null};
  const union=uniqueVideos({boards:{ctor:[a,b],attributed_gmv:[b,a,c]},candidates:[b]});
  assert.equal(union.length,3);
  assert.deepEqual(measure(union),{gmv:4.25,orders:1,views:150,er:0.15});
  assert.equal(measure([b]).gmv,0);assert.equal(measure([c]).gmv,null);
  assert.equal(measure([c]).er,null);
  assert.equal(breakdown(union,"creator").length,3);
  assert.equal(breakdown(union,"category")[0].gmv,4.25);
});

test("confirmed G3 still needs handoff until a real sent receipt",()=>{
  const plans=["draft","confirmed","confirmed","stale","superseded"].map((status,id)=>({id,status}));
  assert.deepEqual(pendingPlans({plans,batches:[{items:[{plan_id:2,status:"confirmed_sent"},{plan_id:1,status:"draft_saved"}]}]}),plans.slice(0,2));
});

test("filters use the backend sort and channel, with pagination and de-duplication",async()=>{
  const query=new URL(searchPath("p",{...initialFilter,creator:" 甲 ",source_channel:"tts_api"},0),"https://example.invalid").searchParams;
  assert.equal(query.get("creator"),"甲");assert.equal(query.get("sort_by"),"gmv");assert.equal(query.get("source_channel"),"tts_api");
  assert.equal(query.has("category"),false);
  const page=Array.from({length:50},(_,id)=>({id,project_id:"p"}));
  const results=await researchList({call:async path=>path.includes("offset=50")?[page[49],{id:50,project_id:"p"}]:page},"p",initialFilter,new AbortController().signal);
  assert.equal(results.length,51);
});
test("weekly topics count one occurrence per video, ignore other dates, and only rank recorded official sales",()=>{
  const a={published_at:"2026-12-14",source_channel:"tts_api",gmv:"1",orders:2,metrics_json:{video_title:"#分享 #分享"}};
  const b={...a,gmv:"5",metrics_json:{tts:{video_title:"#分享",music_title:"track"}}};
  const result=weekly([a,b,{...b,published_at:"2026-12-13"},{...b,published_at:"2026-12-17"},{...a,source_channel:"manual",metrics_json:null}],new Date(2026,11,16));
  assert.deepEqual(result,{top:[b,a],tags:[["#分享",2]],music:[["track",1]]});
  assert.deepEqual(weekly([]).music,[]);
});
test("TokFetch submits item id, resumes jobs and links successful deduplicated output without exposing source URL",async()=>{
  const row={id:"r",project_id:"p",recommended_mode:"mix",source_url:"https://example.invalid/private?query"};
  const job={id:"d",status:"succeeded",project_id:"p",requested_item_id:"r",asset_id:"a",metadata_json:{reused_by:"sha256"}};
  const calls=[];
  const api={call:async(path,init)=>{calls.push([path,init]);return job}};
  await startDownload(api,"p",{research_item_id:"r",request_id:"id"});
  await downloadHistory(api,"p");
  assert.equal(await waitDownload(api,"d",new AbortController().signal),job);
  assert.equal(downloadLabel(job),"已去重复用");
  assert.deepEqual(calls.map(([url])=>url),["/research/download","/research/downloads?project_id=p","/research/downloads/d"]);
  assert.deepEqual(JSON.parse(calls[0][1].body),{research_item_id:"r",request_id:"id",project_id:"p"});
  assert.equal(recommendation(row,job),"/studio?tab=mix&projectId=p&refAssetId=a");
  assert.equal(recommendation(row,{...job,project_id:"q"}),"/studio?tab=mix&projectId=p&researchItemId=r");
  const ctrl=new AbortController();ctrl.abort();
  await assert.rejects(waitDownload(api,"d",ctrl.signal),{name:"AbortError"});
});

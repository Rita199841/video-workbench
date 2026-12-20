import test from "node:test";
import assert from "node:assert/strict";
import { dailyCapture, daysSince, focusFrom, gpm, observation, sourceLabel, poolFilter, searchPath, syncCapture, videoPool } from "../src/features/workbench/hotspots.ts";
import { planFor } from "../src/features/workbench/sorftime.ts";
import { workbenchApi } from "../src/features/workbench/api.ts";

test("dashboard drill-down distinguishes absent, empty, and exact dimensions",()=>{
  const category=focusFrom(new URLSearchParams({category:"甲 & 乙",snapshotId:"s"}));
  assert.equal(category.value,"甲 & 乙");
  const path=searchPath("p",poolFilter(category,"tts_api","orders"),50);
  const params=new URL(path,"https://example.invalid").searchParams;
  assert.equal(params.get("category"),"甲 & 乙");
  assert.equal(params.get("source_channel"),"tts_api");
  assert.equal(params.get("sort_by"),"orders");
  assert.equal(params.has("snapshotId"),false);
  const rows=[{category:"A",creator:null},{category:null,creator:"A"}];
  assert.deepEqual(videoPool(rows,focusFrom(new URLSearchParams())),rows);
  assert.deepEqual(videoPool(rows,focusFrom(new URLSearchParams("category="))),[rows[1]]);
  assert.deepEqual(videoPool(rows,focusFrom(new URLSearchParams("creator="))),[rows[0]]);
  const author=focusFrom(new URLSearchParams("creator=%40foo&creatorId=123"));
  const lookup=poolFilter(author,"sorftime","views");
  assert.equal(lookup.creator,"@foo");
  assert.equal(lookup.creator_id,"123");
  assert.equal(lookup.exact_creator,"true");
  assert.equal(lookup.source_channel,"sorftime");
  assert.equal(poolFilter(focusFrom(new URLSearchParams("creator=foo&match=contains")),"all","er").exact_creator,undefined);
  const weekly=poolFilter(undefined,"week","er");
  assert.equal(weekly.sort_by,"gmv");
  assert.equal(weekly.source_channel,"");
});

test("GPM and calendar age keep unknowns distinct from zero and reject impossible dates",()=>{
  assert.equal(gpm({gmv:"49.25",views:2000}),24.625);
  assert.equal(gpm({gmv:"0",views:1}),0);
  assert.equal(gpm({gmv:null,views:1}),null);
  assert.equal(gpm({gmv:1,views:null}),null);
  assert.equal(gpm({gmv:1,views:0}),null);
  const now=new Date(2026,2,4,9,5);
  assert.equal(daysSince("2026-03-04T10:05:00Z",now),0);
  assert.equal(daysSince("2026-02-26",now),6);
  assert.equal(daysSince("2026-02-25",now),7);
  for(const value of ["2026-02-30","2026-03-05","invalid",null])assert.equal(daysSince(value,now),null);
});

test("sync replaces only the title search inputs, including a full 20-term watchlist",()=>{
  const config={enabled:false,sorftime_mode:"creator",sorftime_site:"GB",sorftime_queries:["z"],sorftime_pages:3,
    daily_mix_quota:2,daily_budget_cap_cents:800,weights:{views_per_day:0.4},run_time_local:"13:35"};
  const list={categories:Array.from({length:20},(_,i)=>"q"+i),site:"TH",creators:[{handle:"ignore"}]};
  const next=dailyCapture(config,list);
  assert.deepEqual(next,{...config,sorftime_mode:"title",sorftime_queries:list.categories,sorftime_site:"TH"});
  assert.deepEqual(config.sorftime_queries,["z"]);
  assert.throws(()=>dailyCapture(config,{...list,categories:[]}));
});

test("manual monitor preflight keeps literal commas inside saved labels and requires explicit fetch",async()=>{
  const calls=[];
  const api=workbenchApi("p",async(url,opts)=>calls.push([url,JSON.parse(opts.body)]));
  const plan=planFor("title","GB",["a,b","a，b","a,b"],3);
  assert.deepEqual(plan,{mode:"title",site:"GB",queries:["a,b","a，b"],pages:3});
  assert.throws(()=>planFor("creator","GB",Array.from({length:11},(_,i)=>"q"+i),1));
  await api.preflight(plan);
  assert.deepEqual(calls,[["/projects/p/research/sorftime/preflight",plan]]);
  await api.fetchPool(plan,"retry-key");
  assert.deepEqual(calls[1],["/projects/p/research/sorftime/fetch",{...plan,request_id:"retry-key",confirm_points:true}]);
});

test("a late daily response cannot trigger a write after leaving a desk",async()=>{
  const ctrl=new AbortController();
  let writes=0;
  const api=workbenchApi("p",async (url,opts)=>{
    assert.equal(opts.signal,ctrl.signal);
    if(url.endsWith("/brief")) {
      ctrl.abort();
      return {config:{enabled:true}};
    }
    writes++;
  });
  await assert.rejects(syncCapture(api,{categories:["q"],site:"JP"},ctrl.signal),{name:"AbortError"});
  assert.equal(writes,0);
});

test("preflight and fetch receive the route lifetime signal, excluded from request JSON",async()=>{
  const plan=planFor("creator","JP",["person"],1);
  const ctrl=new AbortController();
  const api=workbenchApi("p",async (url,opts)=>{
    assert.equal(opts.signal,ctrl.signal);
    assert.equal("signal" in JSON.parse(opts.body),false);
  });
  await api.preflight(plan,ctrl.signal);
  await api.fetchPool(plan,"same",ctrl.signal);
});

test("GPM will not mix TTS sales and public views from another observation",()=>{
  const tts={source:"tts_official",views:null};
  const pub={source:"sorftime",views:5000};
  const row={gmv:45,views:5000};
  assert.equal(gpm({...row,metrics_json:{...pub,tts}}),null);
  assert.equal(gpm({...row,metrics_json:{...tts,sorftime:pub}}),null);
  assert.equal(gpm({...row,metrics_json:{...pub,tts:{...tts,views:1500}}}),30);
});

test("a promoted public video retains both source labels and music while official facts take priority",()=>{
  const tts={source:"tts_official",video_id:"1",currency:"GBP",views:100};
  const pub={source:"sorftime",video_id:"1",music_title:"sample",views:900};
  for(const metrics_json of [{...tts,sorftime:pub},{...pub,tts}]) {
    const row={source_url:"https://example.invalid/",source_channel:"tts_api",metrics_json};
    assert.equal(sourceLabel(row),"TTS + Sorftime");
    assert.equal(observation(row).music_title,"sample");
    assert.equal(observation(row).currency,"GBP");
    assert.equal(observation(row).views,100);
  }
});

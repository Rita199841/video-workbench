import test from "node:test";
import assert from "node:assert/strict";
import { workbenchApi } from "../src/features/workbench/api.ts";
import { approvalItems, canSelect, mixLink, mixSummary, morningView, ruleError, selectedSummary, writable } from "../src/features/workbench/daily.ts";

const config={enabled:false,run_time_local:"07:00",daily_video_quota:1,daily_image_quota:0,
  daily_budget_cap_cents:500,sorftime_queries:[],sorftime_pages:1,sorftime_site:"US",fallback_mode:"existing_pool"};
test("morning brief stays hidden until enabled, active or waiting and reports fallback separately",()=>{
  const day="2026-12-18";
  const off={config,latest:null,pending:[],history:[],date_local:day};
  assert.equal(morningView(off).visible,false);
  assert.ok(morningView({...off,config:{enabled:true}}).visible);
  assert.ok(morningView({...off,pending:[{}]}).visible);
  const batch={batch_date:day,new_research_count:3,go_pilot:1,proxies_ready:2,proxies_queued:4,warnings:[]};
  assert.deepEqual(morningView({...off,latest:batch,history:[batch,{...batch,batch_date:"2026-12-17"}]}),
    {visible:true,added:3,pilots:1,ready:2,pending:0,warning:undefined});
  assert.equal(morningView({...off,latest:batch,history:[{...batch,warnings:["回退"]}]}).warning,"回退");
});

test("daily rules accept a zero cap and reject invalid times, quotas, URLs and excess keywords",()=>{
  assert.equal(ruleError({...config,daily_budget_cap_cents:0}),"");
  for(const patch of [{run_time_local:"7:0"},{run_time_local:"24:00"},{daily_image_quota:21},
    {daily_video_quota:1.5},{daily_budget_cap_cents:-1},{sorftime_queries:["https://example.org"]},
    {sorftime_queries:Array(11).fill("test")},{sorftime_pages:6},{sorftime_site:"bad"}])
    assert.ok(ruleError({...config,...patch}));
});

test("G1 controls omit read-only users and never mix payment or business review into approvals",()=>{
  assert.ok(writable("editor")&&writable("admin")&&!writable("member"));
  const a={run_id:"a",gate:"G1",step:"trend_validation",step_id:"1",daily:true,estimated_reserve_cents:70};
  const b={...a,run_id:"b",step_id:"2",estimated_reserve_cents:120};
  const pay={...a,step_id:"3",gate:"BUDGET"};
  for(const other of [pay,{...a,step:"analysis"},{...a,daily:false},{...a,gate:"G2"},{...a,recommendation:"SKIP"}])
    assert.ok(!canSelect(other));
  assert.equal(selectedSummary([a,b,pay],["1","1","2","3"]).total,190);
  assert.throws(()=>approvalItems([pay]));
  assert.equal(approvalItems([a],true)[0].decision,"skip");
  assert.deepEqual(approvalItems([a])[0],{run_id:"a",gate:"G1",step_id:"1",decision:"approve"});
});

test("daily actions are project scoped and the UI never opts into an extra slot",async()=>{
  const calls=[];
  const api=workbenchApi("p",async (path,options)=>calls.push([path,options]));
  await api.morning();await api.saveRules(config);await api.prepare("x");await api.approveDaily("y",[]);
  assert.deepEqual(calls.map(([path])=>path),["brief","config","run","batch-approve"].map(x=>"/projects/p/daily-automation/"+x));
  assert.equal(calls[1][1].method,"PUT");
  assert.deepEqual(JSON.parse(calls[2][1].body),{request_id:"x"});
});
test("independent A quota and cooldown have inclusive integer limits",()=>{
  for(const [daily_mix_quota,asset_cooldown_days] of [[0,0],[1,7],[10,90]])
    assert.equal(ruleError({...config,daily_mix_quota,asset_cooldown_days}),"");
  for(const [daily_mix_quota,asset_cooldown_days] of [[-1,0],[11,7],[0,-1],[1,91],[1.2,3],[2,0.5]])
    assert.ok(ruleError({...config,daily_mix_quota,asset_cooldown_days}));
});

test("A overview counts today's renders across slots and pending G2 across days separately from G1",()=>{
  const day="2026-12-18";
  const batch={batch_date:day,mix_rendered:2,warnings:[],new_research_count:0,go_pilot:0,proxies_ready:0};
  const brief={date_local:day,config:{...config,auto_track_a_mix:true},pending:[],latest:null,history:[]};
  assert.ok(morningView(brief).visible);
  const data={...brief,history:[batch,batch,{...batch,batch_date:"2026-12-17"}],
    pending_mixes:[{status:"waiting_review"},{status:"rendering"},{status:"queued"}]};
  assert.deepEqual(mixSummary(data),{visible:true,rendered:4,waiting:1,processing:true});
  assert.equal(morningView(data).pending,0);
  assert.throws(()=>approvalItems(data.pending_mixes));
});

test("G2 link and read-only locator preserve project, source and exact version",async()=>{
  const row={ref_asset_id:"r",mix_id:"m"};
  assert.equal(mixLink("p",row),"/tools/local-mix?projectId=p&refAssetId=r&mixId=m");
  const api=workbenchApi("p",async path=>path);
  assert.equal(await api.dailyMix("m"),"/projects/p/daily-automation/mixes/m");
  assert.equal(await api.dailyMix("a/b"),"/projects/p/daily-automation/mixes/a%2Fb");
});

import test from "node:test";
import assert from "node:assert/strict";
import { workbenchApi } from "../src/features/workbench/api.ts";
import { ruleError, writable } from "../src/features/workbench/daily.ts";
import { planFor, poolRows, formatValue, modes } from "../src/features/workbench/sorftime.ts";

test("six searches and ID lookup keep identifiers as strings and never charge at preflight", async () => {
  assert.equal(Object.keys(modes).length, 7);
  const plan = planFor("video_ids", "GB", " 1234567890123456789, 42\n42 ", 4);
  assert.deepEqual(plan, {mode:"video_ids",site:"GB",queries:["1234567890123456789","42"]});
  for(const mode of ["product","video_ids"]) {
    for(const value of ["1e16","-123","12.0","https://example.org"]) {
      assert.throws(()=>planFor(mode,"GB",value,1));
    }
  }
  assert.throws(()=>planFor("shop","JP","sample",6));
  const calls=[];
  const api=workbenchApi("p",async (path, init)=>calls.push([path, JSON.parse(init.body)]));
  await api.preflight(plan);
  assert.deepEqual(calls,[["/projects/p/research/sorftime/preflight",plan]]);
  await api.fetchPool(plan,"test");
  assert.deepEqual(calls[1],["/projects/p/research/sorftime/fetch",{...plan,request_id:"test",confirm_points:true}]);
});

test("cohorts stay disjoint and unknown measurements are not zero",()=>{
  const item=(pool,rank)=>({metrics_json:{pool,rank}});
  const data=[{},item("excluded"),item("high_views",1),item("ranked",2),item("ranked",1)];
  assert.deepEqual(poolRows(data,"ranked"),[data[4],data[3]]);
  assert.deepEqual(poolRows(data,"high_views"),[data[2]]);
  assert.deepEqual(poolRows(data,"excluded"),[data[1]]);
  assert.equal(poolRows(data,"all").length,5);
  assert.equal(formatValue(null),"—");
  assert.equal(formatValue(0,true),"0.00%");
  assert.equal(formatValue(.035,true),"3.50%");
});

test("daily policy validates the window, quotas, engagement fraction and product ID",()=>{
  const rule={run_time_local:"07:00",daily_video_quota:1,daily_image_quota:0,daily_budget_cap_cents:0,
    sorftime_queries:["123"],sorftime_site:"JP",sorftime_mode:"product",sorftime_pages:1,fallback_mode:"existing_pool"};
  assert.equal(ruleError({...rule,ranked_candidates:0,high_view_supplement:0}),"");
  for(const patch of [{published_within_days:366},{ranked_candidates:51},{min_views:-1},
    {min_engagement_rate:1.5},{high_view_supplement:-1},{sorftime_queries:["1e10"]}]) {
    assert.ok(ruleError({...rule,...patch}));
  }
  assert.equal(writable("member"),false);
});

test("TTS promotion retains public pool membership without mixing commercial and public metrics",()=>{
  const tts={metrics_json:{source:"tts_official",sorftime:{source:"sorftime",pool:"ranked",rank:1}}};
  const other={metrics_json:{pool:"ranked",rank:2}};
  assert.deepEqual(poolRows([other,tts],"ranked"),[tts,other]);
  assert.deepEqual(poolRows([tts],"excluded"),[]);
});

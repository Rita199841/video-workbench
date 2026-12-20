import assert from "node:assert/strict";
import { test } from "node:test";
import { readFileSync } from "node:fs";
import {
  beijingTime, dayOf, monday, shiftDay, latestAttempts, polling, ready, canPublish, proofValid, summary, batchSchedule, compatiblePhones, matchPairs, outputLabel
} from "../src/features/publish/schedule.ts";

test("calendar uses Beijing time even when the browser is in a different timezone",()=>{
  const night="2026-12-20T16:15:00Z";
  assert.equal(dayOf(Date.parse(night)),"2026-12-21");
  assert.equal(beijingTime(night),"00:15");
  assert.equal(monday(Date.parse(night)),"2026-12-21");
  assert.equal(shiftDay("2026-12-21",14),"2027-01-04");
  const board={entries:[{plan:{account:"@A"},conflicts:["b"]},{plan:{account:"@b"},conflicts:[]}],
    days:[{gap:2},{gap:0}]};
  const result=summary(board,"@a");
  assert.equal(result.rows.length,1);
  assert.equal(result.conflicts,1);
  assert.equal(result.gap,2);
});

test("draft actions require confirmed G3 with no active attempt",()=>{
  const p={status:"confirmed",blockers:[]};
  assert.ok(ready(p)&&ready(p,{status:"failed"})&&ready(p,{status:"retry_allowed"}));
  assert.ok(!ready({...p,status:"draft"})&&!ready({...p,blockers:["changed"]}));
  for(const status of ["draft_saved","exported","pushing","push_queued","needs_review","confirmed_sent","simulated"]){
    assert.ok(!ready(p,{status}));
    assert.equal(canPublish({status}),["draft_saved","exported"].includes(status));
  }
  const batches=[{items:[{plan_id:"p",status:"pushing"}]},{items:[{plan_id:"p",status:"failed"}]}];
  assert.equal(latestAttempts(batches).get("p").status,"pushing");
  assert.ok(polling(batches,false)&&!polling(batches,true));
  assert.ok(!polling(batches.slice(1),false));
});

test("manual receipt links and desktop workspace routes",()=>{
  for(const url of ["http://test.invalid/","https://a:b@test.invalid","javascript:prompt()","https://@test.invalid"])
    assert.ok(!proofValid(url));
  assert.ok(proofValid("")&&proofValid("https://example.org/v/1"));
  const link=readFileSync(new URL("../src/features/titles/TitleLibrary.tsx",import.meta.url),"utf8");
  assert.ok(link.includes('projectUrl("/publish",'));
  assert.match(link,/candidateId=/);
  const center=readFileSync(new URL("../src/features/publish/PublishCenter.tsx",import.meta.url),"utf8");
  assert.match(center,/params.get\("candidateId"\)/);
  assert.match(center,/params.get\("outputId"\)/);
  assert.match(center,/params.get\("planId"\)/);
});

test("batch schedule preserves selection order, per-version titles and wall-clock time",()=>{
  const pairs=[{outputId:"film2",candidateId:"c2"},{outputId:"film1",candidateId:"c1"}];
  const sources=[{output_version_id:"film1",candidate_id:"c1",blockers:[]},
    {output_version_id:"film2",candidate_id:"c2",blockers:[]}];
  const phone={key:"phone",account_handle:"@x"};
  const url="https://shop.example/item";
  const start="2026-12-22T13:30";
  const options=[pairs,sources,phone,start,30,url,Date.parse("2026-12-22T05:29:59Z")];
  assert.deepEqual(matchPairs(pairs,sources),[sources[1],sources[0]]);
  assert.deepEqual(batchSchedule(...options),{
    device_key:"phone",output_version_ids:["film2","film1"],candidate_ids:["c2","c1"],
    product_url:url,interval_minutes:30,scheduled_at:start+":00+08:00",
  });
  for(const [index,value] of [[0,[]],[0,[pairs[0],pairs[0]]],[0,[{outputId:"film2",candidateId:"c1"}]],
    [1,[sources[0],{...sources[1],blockers:["missing"]}]],[1,[sources[0]]],[2,{key:"phone"}],
    [3,"2026-02-30T12:00"],[4,0],[4,null],[4,1.5],[4,1441],[5,"https://user@example.test"],
    [5,"http://shop.example"],[5,"https://shop.example:1234"],[6,Date.parse("2026-12-22T05:30:00Z")]]){
    assert.equal(batchSchedule(...options.with(index,value)),undefined);
  }
  assert.equal(outputLabel("B 线 · 复刻 v2"),"复刻 v2");
});

test("a frozen device cannot be substituted when the channel, account or platform changes",()=>{
  const bound={device_key:"one",account:"abc",platform:"social"};
  const devices=[{key:"one",account_handle:"@ABC",platform:"social"},{key:"two",account_handle:"abc"},
    {key:"legacy"}];
  assert.deepEqual(compatiblePhones([bound],devices),[devices[0]]);
  assert.deepEqual(compatiblePhones([{...bound,platform:null}],devices),[]);
  assert.deepEqual(compatiblePhones([bound,{account:"xyz"}],devices),[]);
  assert.deepEqual(compatiblePhones([{...bound,device_key:"legacy"}],devices),[]);
  assert.deepEqual(compatiblePhones([{account:"abc"}],devices),devices);
  assert.deepEqual(compatiblePhones([],devices),[]);
});

test("project phone discovery and batch scheduling use the distinct backend routes",async()=>{
  // The Next.js client imports its Blob helper extensionless. Resolve just that local TS file for Node.
  const {registerHooks}=await import("node:module");
  const hooks=registerHooks({resolve(specifier,context,next){
    if(specifier==="../video-tools/asset-video")return next(specifier+".ts",context);
    return next(specifier,context);
  }});
  try{
    const {publishApi}=await import("../src/features/publish/api.ts");
    const calls=[];
    const api=publishApi("project",async (path,init)=>{
      calls.push({path,method:init.method??"GET",body:init.body?JSON.parse(init.body):null});
      return [];
    });
    await api.devices(false);
    const schedule={
      device_key:"channel",output_version_ids:["v2","v1"],candidate_ids:["c2","c1"],
      product_url:"https://shop.example/item",interval_minutes:180,scheduled_at:"2027-01-01T10:00:00+08:00",
    };
    await api.schedule("batch-key",schedule);
    assert.deepEqual(calls,[
      {path:"/projects/project/publishing/devices?probe=false",method:"GET",body:null},
      {path:"/publish/plans/batch",method:"POST",body:{...schedule,project_id:"project",request_id:"batch-key"}},
    ]);
  }finally{hooks.deregister();}
});

import assert from "node:assert/strict";
import { test } from "node:test";
import { readFileSync } from "node:fs";
import {
  actions, activeProject, channels, costView, navigation, projectUrl, resolution,
  signOut, sourceInput, workbenchApi,
} from "../src/features/workbench/api.ts";

test("home uses a live project and contains no demo or unavailable links", () => {
  const home = ["app/page.tsx","features/workbench/Dashboard.tsx"].map(f =>
    readFileSync(new URL("../src/" + f, import.meta.url), "utf8")).join("");
  assert.doesNotMatch(home, /灯具|台灯|灯光|lamp|element-swap|createMockHost|商品演示项目/i);
  assert.deepEqual(navigation.map(([href]) => href), ["/", "/orchestrator", "/tools/research", "/tools/local-mix", "/tools/viral-clone"]);
  const list = [{id:"a",pack_config:{locale:"en"}},{id:"b",pack_config:{locale:"zh"}}];
  assert.equal(activeProject(list,null,false).id,"a");
  assert.equal(activeProject(list,"b",false).pack_config.locale,"zh");
  assert.equal(activeProject(list,"missing",false),undefined);
  assert.equal(activeProject(list,null,true),undefined);
  assert.equal(projectUrl("/orchestrator","b"),"/orchestrator?projectId=b");
});

test("logout failure is visible and can be retried without losing the token",async()=>{
  let cleared=false;
  assert.match(await signOut(async()=>{throw Error("offline")},()=>{cleared=true}),/退出登录失败.*重试/);
  assert.equal(cleared,false);
  assert.equal(await signOut(async()=>{},()=>{cleared=true}),"");
  assert.equal(cleared,true);
});

test("actual free delivery and no delivery have different displays",()=>{
  const report={accepted_deliveries:0,cost_per_accepted_cents:null,pending_count:1,estimated_cents:10,
    by_kind:{analysis:{confirmed_cents:177},planner:{estimated_cents:10},manual:{pending_count:1}}};
  assert.equal(costView(report).unit,"暂无合格交付");
  const data=costView({...report,accepted_deliveries:2,cost_per_accepted_cents:93.5});
  assert.equal(data.unit,"¥0.935");
  assert.equal(data.provisional,true);
  assert.deepEqual(data.rows.map(r=>r.name),["视频分析","Agent 规划","人工登记"]);
  assert.equal(data.rows[1].estimated_cents,10);
  assert.equal(costView({...report,accepted_deliveries:1,cost_per_accepted_cents:0}).unit,"¥0.00");
});

test("dual source registration keeps the original channel and version",()=>{
  for(const [source_type,label] of [["manual_url","手动链接"],["viral_pool","爆款收集池"]]){
    assert.deepEqual(sourceInput(" https://example.org/ ",source_type,"version"),{
      source_url:"https://example.org/",asset_version_id:"version",source_type});
    assert.equal(channels[source_type],label);
  }
});

test("read-only members never receive write controls at any gate",()=>{
  for (const status of ["planned","running","waiting_gate","completed","cancelled","failed"]) {
    assert.deepEqual(actions("member",{status,current_gate:"G1"}),{
      create:false,advance:false,resolve:false,cancel:false});
  }
  for(const role of ["admin","editor"]){
    assert.equal(actions(role,{status:"running"}).advance,true);
    assert.deepEqual(actions(role,{status:"waiting_gate",current_gate:"G2"}),
      {create:true,advance:false,resolve:true,cancel:true});
    assert.equal(actions(role,{status:"completed"}).cancel,false);
  }
});

test("project-scoped client sends one request key per action and reuses it on lost responses",async()=>{
  const requests=[];
  const api=workbenchApi("pid",async(path,init)=>{
    requests.push({path,body:init && JSON.parse(init.body),method:init?.method??"GET"});
    if(requests.length===1)throw Error("lost");
    return {id:"run"};
  });
  const create={goal:"demo",track:"b",research_item_id:"item"};
  await assert.rejects(api.create(create),/lost/);
  await api.create(create);
  await api.advance("run");
  await api.resolve("run",resolution({gate:"G1",step_id:"trend"},"approve"," ok ",{},false));
  await api.cancel("run");
  const root="/projects/pid/orchestrator/runs";
  assert.deepEqual(requests.map(r=>r.path),[root,root,root+"/run/advance",root+"/run/gates/resolve",root+"/run/cancel"]);
  assert.deepEqual(requests[0],requests[1]);
  assert.equal(requests[3].body.note,"ok");
  assert.equal(requests[3].body.step_id,"trend");
  assert(requests.every(r=>r.method==="POST" && r.body.request_id));
  assert.equal(new Set(requests.map(r=>r.body.request_id)).size,4);
  await api.list();await api.detail("run");await api.report("2026-01-01","2026-01-31");
  await api.skills();await api.overview();
  assert.deepEqual(requests.slice(5).map(r=>r.path),[
    root+"?limit=50&offset=0",root+"/run",
    "/projects/pid/cost-report?from_date=2026-01-01&to_date=2026-01-31",
    "/harness/skills","/projects/pid/overview"]);
});

test("budget authorizes only the displayed quote, never a rejection or reconciliation",()=>{
  const gate={gate:"BUDGET",step_id:"abc",quote:{reserve_cents:90},available_cents:100};
  assert.throws(()=>resolution(gate,"approve","",{},false));
  assert.throws(()=>resolution({...gate,available_cents:0},"approve","",{},true));
  assert.deepEqual(resolution(gate,"approve","",{},true).authorization,
    {step_id:"abc",reserve_cents:90,allow_external:true});
  assert.equal(resolution({...gate,charge_id:"bill"},"approve","",{},false).authorization,undefined);
  assert.equal(resolution(gate,"reject","",{},true).authorization,undefined);
  for(const name of ["INPUT","G1","G2","G3"]){
    const answer=resolution({gate:name,step_id:"step"},"revise","check",{a:1},false);
    assert.equal(answer.decision,"revise"); assert.deepEqual(answer.inputs,{a:1});
    assert.equal(answer.authorization,undefined);
  }
});

import { test } from "node:test";
import assert from "node:assert/strict";
import { agentApi, agentTab, importBody, messageBody, prompts, tools } from "../src/features/workbench/agent.ts";

test("chat is the default and explicit run links take precedence", () => {
  for (const [search,tab] of [["","chat"],["tab=runs","runs"],["tab=daily","daily"],
    ["runId=42","runs"],["source=42&tab=daily","runs"],["projectId=42","chat"]]) {
    assert.equal(agentTab(new URLSearchParams(search)),tab);
  }
  assert.equal(prompts.length,4);
  assert.equal(Object.keys(tools).length,6);
});

test("local sends no paid fields, model URLs or prices, paid requires a fresh confirmation", () => {
  const status = {swanyo:true,quote_id:"signed",reserve_cents:12};
  assert.deepEqual(messageBody(" 查库存 ","a-v1","local",status,true),{
    content:"查库存",brain_mode:"local",context_refs:{asset_version_id:"v1"},
  });
  assert.deepEqual(messageBody("排期","r-item","swanyo",status,true,2),{
    content:"排期",brain_mode:"swanyo",context_refs:{research_item_id:"item"},
    quote_id:"signed",authorize_paid:true,max_tool_rounds:2,
  });
  assert.throws(()=>messageBody("x","","swanyo",status,false));
  assert.throws(()=>messageBody("x","","swanyo",undefined,true));
  assert.throws(()=>messageBody("x","","swanyo",status,true,3));
});

test("bounded import preserves the two formats and defers batch approval",async()=>{
  const text="## 偏好\n说明";
  const items=[{title:"开场",content:"短句",category:"preference"}];
  assert.deepEqual(importBody("markdown",text),{format:"markdown",text});
  assert.deepEqual(importBody("json",JSON.stringify(items)),{format:"json",items});
  for (const bad of ["{","{}","[]",JSON.stringify(Array(51).fill(items[0]))])assert.throws(()=>importBody("json",bad));
  assert.throws(()=>importBody("markdown","字".repeat(11000)));
  const calls=[];
  const api=agentApi("p",async(path,init)=>calls.push({path,body:JSON.parse(init.body)}));
  await api.import("markdown",text);
  assert.equal(calls.length,1);
  assert.ok(!("status" in calls[0].body));
  await api.batch([{id:"1",updated_at:"t1"},{id:"2",updated_at:"t2"}],"active");
  assert.equal(calls[1].path,"/projects/p/agent/memories/batch-status");
  assert.deepEqual(calls[1].body.memory_ids,["1","2"]);
  assert.deepEqual(calls[1].body.reviewed_at,{"1":"t1","2":"t2"});
  assert.notEqual(calls[0].body.request_id,calls[1].body.request_id);
});

test("chat retry keeps the original key across refresh and only confirmation creates a run",async()=>{
  const sent=[];
  const api=agentApi("p",async(path,init)=>{
    if(!init)return;
    sent.push({path,body:JSON.parse(init.body)});
    if(sent.length===1) throw Error("network error");
  });
  const body=messageBody("B 线复刻","r-1","local");
  await assert.rejects(api.send("s",body));
  await api.detail("s");
  await api.send("s",body);
  await api.send("s",body);
  assert.deepEqual(sent[0],sent[1]);
  assert.notEqual(sent[1].body.request_id,sent[2].body.request_id);
  assert.ok(sent.every(x=>x.path==="/projects/p/agent/sessions/s/messages"));
  await api.confirm("s","m",1);
  assert.equal(sent[3].path,"/projects/p/agent/sessions/s/actions/create-run");
  assert.equal(sent[3].body.message_id,"m");
  assert.equal(sent[3].body.card_index,1);
});

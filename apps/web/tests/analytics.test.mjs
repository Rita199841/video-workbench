import test from "node:test";
import assert from "node:assert/strict";
import { analyticsApi, defaults, percent, count, filters, boards } from "../src/features/workbench/analytics.ts";

test("four boards preserve missing values, exact IDs and decimal text",()=>{
  assert.equal(boards.length,4);
  assert.equal(percent(null),"—");
  assert.equal(percent("0"),"0.00%");
  assert.equal(count(null),"—");
  assert.equal(count(0),"0");
  assert.equal(filters({...defaults,product_id:"9851324000088888001"}).product_id,"9851324000088888001");
  for(const change of [{top:"51"},{min_clicks:"-1"},{creator_id:"1e5"},{published_from:"2026-02-13",published_to:"2026-01-01"}])
    assert.throws(()=>filters({...defaults,...change}));
});

test("import sends original text, promote and CSV use the current batch and identical filters",async()=>{
  const calls=[];
  const api=analyticsApi("p",async (...args)=>calls.push(args));
  const input={...defaults,product_id:"0012",min_views:"500",top:"1"};
  const raw='{"amount":0.127899324591245673024}';
  await api.importSnapshot("test","",raw);
  await api.load("s",input);
  await api.promote("s",input,["19","20"]);
  await api.csv("s",input,["19","20"]);
  const body=JSON.parse(calls[0][1].body);
  assert.equal(body.snapshot_json,raw);
  const saved=JSON.parse(calls[2][1].body);
  assert.ok(body.request_id && saved.request_id!==body.request_id);
  assert.deepEqual(saved.filters,filters(input));
  for (const [path] of calls.slice(1)) assert.ok(path.startsWith("/projects/p/analytics/tts/snapshots/s/"));
  assert.equal(calls[3][2],true);
  const query=new URLSearchParams(calls[3][0].split("?")[1]);
  assert.deepEqual(query.getAll("video_ids"),saved.video_ids);
  query.delete("video_ids");
  assert.equal(calls[1][0].split("?")[1],query.toString());
});

import assert from "node:assert/strict";
import { test } from "node:test";
import { readFileSync } from "node:fs";
import {
  beijingTime, dayOf, monday, shiftDay, latestAttempts, polling, ready, canPublish, proofValid, summary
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
  for(const file of ["workbench/WorkspaceShell","workbench/Dashboard","titles/TitleLibrary"]){
    const text=readFileSync(new URL("../src/features/"+file+".tsx",import.meta.url),"utf8");
    assert.ok(text.includes('projectUrl("/publish",'));
    if(file.includes("TitleLibrary"))assert.match(text,/candidateId=/);
  }
});

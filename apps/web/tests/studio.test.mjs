import assert from "node:assert/strict";
import { test } from "node:test";
import { readFileSync } from "node:fs";

import {
  batchInput, draftInput, localSource, locate, matchAdvice, matchLabel, post, referenceLink,
  references, routeId, segmentInput, segmentIssue, studioPath,
} from "../src/features/studio/logic.ts";

const row = {
  start_ms:0, category_code:"COMMON", text:"产品细节", role:"钩子",
  visual:"近景", technique:"直切", evidence:"视觉", why_effective:"突出细节",
};
const ref = {
  id:"clip", versionId:"version", projectId:"p1", name:"片段.mp4",
  referenceUrl:"https://media.invalid/clip", scope:"reference_only",
};

test("studio restricts reference selection to project files, accepts path / filename / asset id",()=>{
  const assets = [ref,{...ref,scope:"licensed_editable"},{...ref,projectId:"p2"},{...ref,referenceUrl:null}];
  assert.deepEqual(references({id:"p1",assets}),[ref]);
  for (const query of ["片段","/data/片段.mp4","C:\\data\\片段.mp4","clip","version"]) {
    assert.ok(locate(ref,query));
  }
  assert.equal(locate(ref,"其他.mp4"),false);
  const uri = localSource();
  assert.match(uri,/^https:\/\/local\.invalid\/reference\/[a-f0-9-]+$/);
  assert.notEqual(uri,localSource());
  assert.ok(referenceLink(ref.referenceUrl));
  for (const unsafe of ["https://name:secret@media.invalid","file:///tmp/clip.mp4","not-a-link"]) {
    assert.equal(referenceLink(unsafe),false);
  }
});

test("studio carries only the project and reference across mix and clone tabs",()=>{
  assert.equal(studioPath("p1","clone","a&b"),"/studio?projectId=p1&tab=clone&refAssetId=a%26b");
  assert.equal(studioPath("p1","mix"),"/studio?projectId=p1&tab=mix");
  assert.equal(routeId("run-22"),"run-22");
  assert.throws(()=>routeId("run/../mixes"));
});

test("SRT, sentence JSON, previous transcript and visual cuts are mutually exclusive",()=>{
  const base = {synthesis_mode:"voiceover_first",category_code:"COMMON"};
  for (const text of ["[]",'{"sentences":[]}']) {
    assert.deepEqual(draftInput("voiceover_first","COMMON",text),{...base,sentences_json:text});
  }
  assert.deepEqual(draftInput("voiceover_first","COMMON"," example "),{...base,srt:"example"});
  assert.deepEqual(draftInput("voiceover_first","COMMON","  "),base);
  assert.deepEqual(draftInput("visual_first","COMMON","ignored"),{...base,synthesis_mode:"visual_first"});
});

test("dynamic segment validation respects frame boundaries and strips prior match evidence",()=>{
  const rows = Array.from({length:60},(_,i)=>({...row,start_ms:1000*i}));
  assert.equal(segmentIssue([row],1000),undefined);
  assert.equal(segmentIssue(rows,60000),undefined);
  assert.ok(segmentIssue(rows,59001));
  assert.ok(segmentIssue([...rows,{...row,start_ms:60000}],62000));
  assert.ok(segmentIssue([row,{...row,start_ms:14}],3000));
  assert.ok(segmentIssue([{...row,text:" "}],3000));
  assert.deepEqual(segmentInput({...row,mix_ok:true,reason:"old",slot:3,match_source:"fallback"}),row);
  assert.deepEqual(Object.keys(matchLabel),["exact","fallback","missing"]);
});

test("batch submission keeps the preflight mode and product, and never leaks stale audio rights",async()=>{
  const run = {synthesis_mode:"visual_first",product_code:"abc"};
  for (const n of [0,1.2,11]) assert.throws(()=>batchInput(run,n,"muted","",""));
  for (const voice_source of ["muted","reference_audio","ugc_bed"]) {
    assert.deepEqual(batchInput(run,10,voice_source,"stale","stale"),{...run,count:10,voice_source});
  }
  assert.throws(()=>batchInput(run,1,"own_audio","v",""));
  const payload = batchInput(run,1,"own_audio","v"," confirmed ");
  assert.deepEqual(payload,{...run,count:1,voice_source:"own_audio",audio_version_id:"v",audio_rights:"confirmed"});
  const stub = {call:async(path,init)=>{
    assert.equal(path,"/track-a/runs/r/mixes/batch");
    assert.equal(init.method,"POST");
    assert.equal(init.headers["Content-Type"],"application/json");
    assert.deepEqual(JSON.parse(init.body),payload);
    return {generated:1};
  }};
  assert.deepEqual(await post(stub,"/track-a/runs/r/mixes/batch",payload),{generated:1});
});

test("both production flows keep review gates and exclude professional editing entry points",()=>{
  const read = name => readFileSync(new URL("../src/features/"+name+".tsx",import.meta.url),"utf8");
  const files = ["studio/Studio","studio/CloneSteps","studio/MixWorkflow","viral-clone/ReviewPanel",
    "viral-clone/StoryEditor","viral-clone/HypitRender","viral-clone/MixPanel"].map(read).join("\n");
  assert.doesNotMatch(files,/TrackBWorkspace|TimelineEditor|CutEditor|六槽位|100% 授权实拍|[AB] [线·]/);
  assert.match(files,/TokFetch 下载并拆解/);
  assert.match(files,/仅抽取参考片原声音轨，画面 100% 使用可剪辑素材/);
  assert.match(files,/session\.routeDecode/);
  assert.match(read("viral-clone/MixReview"),/确认通过并选定/);
  assert.match(read("viral-clone/VideoAnalysis"),/确认视频外发与费用/);
  assert.match(read("viral-clone/Storyboard"),/确认锁定分镜/);
  assert.match(files,/!editor \|\| blocked \|\| !run\.output_version_id/);
});

test("pending hotspot handoff keeps the item id across tabs and never forwards the external URL",async()=>{
  const studio = readFileSync(new URL("../src/features/studio/Studio.tsx",import.meta.url),"utf8");
  assert.match(studio,/session\.waitingSources\(project\.id, offset, limit\)/);
  assert.match(studio,/item\.id === pendingId && item\.project_id === project\.id/);
  assert.match(studio,/waiting\.source_url === url\.trim\(\) \? waiting : undefined/);
  assert.match(studio,/research_item_id:matched\?\.id/);
  assert.match(studio,/&researchItemId=.*encodeURIComponent\(pendingId\)/);
  assert.doesNotMatch(studio,/\&url=/);
  const {startDownload} = await import("../src/features/workbench/downloads.ts");
  for (const [url,id] of [[ref.referenceUrl,"item-1"],["https://media.invalid/changed",undefined]]) {
    const session = {call:async (path,init)=>{
      assert.equal(path,"/research/download");
      const body = JSON.parse(init.body);
      assert.equal(body.url,url);
      assert.equal(body.project_id,"p1");
      assert.equal("research_item_id" in body,!!id);
      return {status:"queued"};
    }};
    await startDownload(session,"p1",{url,research_item_id:id});
  }
});

test("preflight advice uses the project dictionary without changing missing codes or other reasons", () => {
  const catalog = {product_catalog:{m1:"样例一"},category_catalog:{Z:{category_cn:"片段细节"}}};
  assert.equal(matchAdvice("替代匹配 · common / Z",catalog),"替代匹配 · 通用 / 片段细节");
  assert.equal(matchAdvice("替代匹配 · m1 / UNKNOWN",catalog),"替代匹配 · 样例一 / UNKNOWN");
  assert.equal(matchAdvice("替代匹配 · p-2 / Z",catalog),"替代匹配 · p-2 / 片段细节");
  assert.equal(matchAdvice("需补充素材。",catalog),"需补充素材。");
});

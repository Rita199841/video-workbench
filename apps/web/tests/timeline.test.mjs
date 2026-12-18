import { test } from "node:test";
import assert from "node:assert/strict";
import { boundaries, captionBounds, defaultStyle, fields, restore, roll, same } from "../src/features/viral-clone/timeline.ts";

const shots = [1, 2, 3].map(n => Object.freeze({
  subtitle: "word " + n, voiceover: "", visual: "slide " + n, duration_ms: 3000,
  asset_version_id: String(n), reference_shot: n, claims: ["fixed"],
}));

test("the dragged cut snaps to frames and keeps all other edges and bindings", () => {
  const next = roll(shots, 0, 3472);
  assert.deepEqual(boundaries(next), [0,3467,6000,9000]);
  assert.deepEqual(next.map(s => s.asset_version_id), ["1","2","3"]);
  assert.equal(next[2],shots[2]);
  assert.equal(shots[1].duration_ms,3000);
  assert.equal(roll(next,0,3467),next);
});

test("a roll never steals more than the adjacent shot can spare", () => {
  for (let i = 0; i < 2; i++) {
    for (let ms = -1000; ms <= 10000; ms += 17) {
      const next = roll(shots,i,ms);
      assert.equal(boundaries(next).at(-1), 9000);
      assert(next.every(s => s.duration_ms >= 500));
      assert.equal(next[i === 0 ? 2 : 0].duration_ms,3000);
    }
  }
  assert.equal(roll(shots,2,9000),shots);
  assert.equal(roll(shots,0,NaN),shots);
  const locked = shots.map(s=>({ ...s, duration_ms:500 }));
  assert.equal(roll(locked,1,1750),locked);
});

test("keep the subtitle frame and font inside safe limits", () => {
  assert.deepEqual(captionBounds({x:700,y:-40,font_size:100},400,120),{x:496,y:84,font_size:88});
  assert.deepEqual(captionBounds({x:0,y:1280,font_size:2},400,120),{x:224,y:1196,font_size:24});
  assert.deepEqual(captionBounds(defaultStyle,290,40),defaultStyle);
});

test("restore editable fields only and reject invalid timing or style", () => {
  const data = shots.map(fields);
  data[1] = {...data[1], subtitle:"new", caption_style:defaultStyle,
    asset_version_id:"external", reference_shot:3, claims:["not approved"]};
  const restored = restore(shots,data);
  assert(same(shots[0],restored[0]) && !same(shots[1],restored[1]));
  assert.deepEqual(restored[1], {...shots[1], subtitle:"new", caption_style:defaultStyle});
  assert.equal(restore(shots,[data[0]]),shots);
  assert.equal(restore(shots,data.map(s=>({...s,duration_ms:1000}))),shots);
  assert.equal(restore(shots,data.map(s=>({...s,caption_style:{...defaultStyle,x:720}}))),shots);
  assert.equal(restore(shots,{}),shots);
});


import {editPayload,canAdopt} from "../src/features/viral-clone/timeline.ts";
test("timeline proposals whitelist fields and do not import bindings from browser storage",()=>{
  const stored=shots.map(s=>({...fields(s),asset_version_id:"foreign",caption_style:{...defaultStyle,url:"private"}}));
  const plan=editPayload(restore(shots,stored),"selected","  ");
  assert.equal(plan.picture,null);
  assert.equal(plan.asset_version_id,"selected");
  assert.deepEqual(plan.shots[0],{subtitle:shots[0].subtitle,duration_ms:3000,caption_style:defaultStyle});
  assert(!JSON.stringify(plan).includes("foreign"));
});
test("a local sample needs a matching preview and explicit adoption",()=>{
  const draft={id:"a",status:"ready",payload:editPayload(shots,"one","提亮"),sample:{sha256:"f".repeat(64)}};
  assert(canAdopt(draft,"a","a"));
  assert(!canAdopt(draft,"a","b"));
  assert(!canAdopt(draft,"","a"));
  assert(!canAdopt({...draft,status:"failed"},"a","a"));
  assert(!canAdopt({...draft,sample:null},"a","a"));
  assert(canAdopt({...draft,payload:editPayload(shots,"one",""),sample:null},"",""));
});

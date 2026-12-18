import assert from "node:assert/strict";
import { test } from "node:test";
import {
  specsFor, slotPlan, presetSlots, changeMode, conflict, usesLockedClips,
} from "../src/features/track-b/slots.ts";

const pool = ["one","two","three"].map(versionId=>({versionId}));
const shots = [751, 1250, 2999].map((duration_ms,i)=>({
  duration_ms, asset_version_id: pool[i].versionId,
  purpose:"shot "+i, subtitle:"line "+i, visual:i===2?"手部互动":"环境",
}));
const specs = specsFor({shots});

test("B workbench uses actual script windows and no placeholder clips",()=>{
  assert.deepEqual(specs.map(s=>[s.id,s.startSec,s.endSec]),[
    ["S01",0,.751],["S02",.751,2.001],["S03",2.001,5],
  ]);
  const slots=presetSlots(specs,"viral-clone",pool);
  assert.equal(slotPlan(slots,false).count,0);
  assert.ok(usesLockedClips(specs,slots));
  assert.ok(!usesLockedClips(specs,slots.map(s=>({...s,clipVersionId:"two"}))));
});

test("preset and per-slot changes retain bindings and select earliest highest risk",()=>{
  const slots=presetSlots(specs,"element-swap",pool);
  assert.deepEqual(slots.map(s=>s.mode),["swap_object","swap_object","fallback_real_clip"]);
  assert.ok(!usesLockedClips(specs,slots));
  assert.equal(slotPlan(slots,false).pilot.id,"S01");
  const last=changeMode(slots[2],"swap_character",pool);
  assert.equal(slotPlan([...slots.slice(0,2),last],false).pilot.id,"S03");
  assert.equal(slotPlan([last],false).pilot,undefined);
  assert.equal(slotPlan(slots,true).pilot,undefined);
  const real=changeMode(last,"real_clip",pool);
  assert.equal(real.clipVersionId,"three");
  assert.ok(!("visualLockVersionId" in real));
  assert.equal(slots[2].mode,"fallback_real_clip");
});

test("a reference outside the approved pool cannot be used for any production binding",()=>{
  const [swap]=presetSlots(specs,"element-swap",pool);
  for(const field of ["swapSourceVersionId","fallbackClipVersionId","visualLockVersionId"])
    assert.ok(conflict({...swap,[field]:"reference-only"},pool));
  assert.ok(conflict({mode:"real_clip",clipVersionId:"other-project"},pool));
  assert.equal(conflict(swap,pool),"");
});

"use client";

import { Alert, App, Button, Checkbox, Drawer, Select } from "antd";
import { useCallback, useState, type ReactNode } from "react";
import { canEdit, scopes } from "../video-tools/host-adapter";
import { Icon } from "../video-tools/Scene";
import type { Asset } from "../video-tools/types";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import { HypitRender } from "../viral-clone/HypitRender";
import { Stage, Track } from "./Stage";
import {
  changeMode, conflict, isSwap, modes, presetSlots, slotPlan, specsFor, timecode, usesLockedClips,
  type Mode, type ObjectProvider, type Preset, type StudioStory, type TrackBSlot, type TrackBSubmission, type Validation,
} from "./slots";

function AssetField({ label, options, selected, disabled, invalid, pick }: {
  label: string; options: Asset[]; selected?: string; disabled?: boolean; invalid?: boolean;
  pick: (versionId: string) => void;
}) {
  return <div>
    <div className="vt-label">{label}</div>
    <Select aria-label={label} value={selected || undefined} placeholder="选择已授权素材"
      status={invalid ? "error" : undefined} disabled={disabled} onChange={pick}
      options={options.map(a => ({ value:a.versionId, label:a.name + " · " +
        (a.scope === "reference_only" ? "仅参考 · 禁用作底片" : scopes[a.scope]) }))} />
  </div>;
}

function Inspector({ slot, change, issue, pool }: {
  slot: TrackBSlot; change: (slot: TrackBSlot) => void; issue: string; pool: Asset[];
}) {
  const {project, busy: pending} = useVideoTools();
  const busy = pending || !canEdit(project.role);
  const swap = isSwap(slot);
  const object = slot.mode === "swap_object";

  return <section className="tb-block tb-inspector">
    <div className="vt-row"><h3>镜头 {slot.id} · 属性</h3>
      <span className="vt-muted">{timecode(slot.startSec)} – {timecode(slot.endSec)}</span>
    </div>
    <div className="tb-modes">
      {(Object.keys(modes) as Mode[]).map(mode => <button type="button" key={mode}
        aria-pressed={slot.mode === mode} disabled={busy}
        onClick={() => change(changeMode(slot, mode, pool))}>
        <Icon name={mode.startsWith("swap_") ? "swap" : "clone"} />{modes[mode]}
      </button>)}
    </div>
    {slot.risk === "high" && <div className="tb-notice">
      手部或人物交互 · 高风险，建议降级实拍
    </div>}
    {issue && <div className="tb-error" role="alert">{issue}
      {swap && <Button size="small" disabled={busy} onClick={() => change(changeMode(slot,"real_clip",pool))}>
        切换为自有实拍填槽</Button>}
    </div>}
    {swap ? <>
      <AssetField label="授权底片" options={pool}
        selected={slot.swapSourceVersionId} disabled={busy}
        invalid={!pool.some(a => a.versionId === slot.swapSourceVersionId)}
        pick={swapSourceVersionId => change({...slot,swapSourceVersionId})}/>
      <AssetField label={"Visual Lock · " + (object ? "商品参考锁" : "人物参考锁")} options={pool}
        selected={slot.visualLockVersionId} disabled={busy}
        pick={visualLockVersionId => change({...slot,visualLockVersionId})}/>
      <div>
        <div className="vt-label">视觉模型</div>
        {slot.mode === "swap_object" ?
          <Select<ObjectProvider> aria-label="换物预检模型" disabled={busy} value={slot.provider}
            onChange={provider=>change({...slot,provider})} options={[
              {value:"wan_vace_local",label:"Wan VACE · 本地"},
              {value:"swanyo_kling",label:"Swanyo · Kling"},
              {value:"swanyo_seedance",label:"Swanyo · Seedance"},
              {value:"bailian_wan",label:"百炼 · Wan"},
              {value:"bailian_kling",label:"百炼 · Kling"},
            ]}/> : <span>Wan Animate · 本地</span>}
        <div className="vt-muted">仅预检参数，不调用模型。</div>
      </div>
      <AssetField label="降级备选实拍" options={pool} selected={slot.fallbackClipVersionId} disabled={busy}
        pick={fallbackClipVersionId => change({...slot,fallbackClipVersionId})}/>
    </> : <>
      <AssetField label="已授权实拍素材" options={pool} selected={slot.clipVersionId} disabled={busy}
        pick={clipVersionId => change({...slot,clipVersionId})}/>
      <div className="vt-muted">直接填入净片，不消耗元素替换 GPU。</div>
    </>}
  </section>;
}


export function SlotEditor({ left, story, reference, pool, preset }: {
  left: ReactNode; story: StudioStory; reference: Asset; pool: Asset[]; preset: Preset;
}) {
  const { project, session, execute, busy } = useVideoTools();
  const { modal } = App.useApp();
  const specs = specsFor(story.latest);
  const [slots, setSlots] = useState(() => presetSlots(specs, preset, pool));
  const [index, select] = useState(0);
  const [skip, setSkip] = useState(false);
  const [result, show] = useState<Validation>();
  const [production, open] = useState(false);
  const [thumbs, cache] = useState<Record<string,string>>({});
  const remember = useCallback((id: string, src: string) => cache(prev =>
    prev[id] === src ? prev : {...prev, [id]: src}), []);
  const editor = canEdit(project.role);
  const slot = slots[index];
  const plan = slotPlan(slots,skip);
  const errors = slots.map(s => conflict(s, pool));
  const invalid = errors.findIndex(Boolean);
  const original = usesLockedClips(specs, slots);

  function change(next: TrackBSlot) {
    const updated = slots.map((s,i) => i === index ? next : s);
    if (slotPlan(updated,false).count < 2) setSkip(false);
    show(undefined);
    setSlots(updated);
  }

  async function validate(decision: TrackBSubmission["decision"]) {
    if (!reference.referenceUrl || invalid >= 0 || !editor) return;
    show(undefined);
    const receipt = await execute(() => session.validateSlots({
      projectId: project.id, scriptVersionId: story.latest.id, referenceUrl: reference.referenceUrl!,
      referenceVersionId: reference.versionId, slots, decision,
      skipPilot: decision === "fallback" ? false : skip, idempotencyKey: crypto.randomUUID(),
    }), {refreshProject:false});
    if (receipt?.status === "validated_only") {
      if (decision === "fallback") {
        setSlots(slots.map(s=>isSwap(s) && s.risk==="high" ? changeMode(s,"fallback_real_clip",pool) : s));
        setSkip(false);
      }
      show(receipt);
    }
  }

  function check() {
    if (!plan.risky && !skip) return void validate("standard");
    modal.confirm({
      title: plan.risky ? "包含高风险镜头" : "确认跳过关键镜先验？",
      content: (plan.risky ? "可将高风险替换镜降级为实拍。" : "") +
        (skip ? "已选择跳过先验。" : "") + "仅校验本次方案，不派发替换任务。",
      okText: skip ? "确认跳过并预检" : "保留替换并预检", cancelText: "取消",
      onOk: () => validate("force"),
    });
  }

  return <div className="tb-desk">
    <aside className="tb-source">{left}</aside>
    <Stage key={JSON.stringify(slot)} slot={slot} index={index} caption={specs[index].caption}
      referenceId={reference.versionId} remember={remember} blocked={errors[index]}/>
    <aside className="tb-side">
      <Inspector slot={slot} change={change} pool={pool} issue={errors[index]}/>
      <section className="tb-block tb-summary">
        <div className="vt-row"><b>实拍 {slots.length-plan.count} · 替换 {plan.count}</b>
          <span className="vt-pill primary">{plan.pilot ? "先验镜头 "+plan.pilot.id :
            skip ? "申请跳过先验" : plan.count ? "单镜方案" : "实拍总装"}</span></div>
        <span className="vt-muted">预检不扣费 · 未请求制作报价</span>
        {editor && plan.count >= 2 && <Checkbox checked={skip} disabled={busy}
          onChange={e=>{setSkip(e.target.checked);show(undefined);}}>跳过先验（仅校验方案）</Checkbox>}
        {invalid >= 0 && <Button onClick={()=>select(invalid)}>检查镜头 {slots[invalid].id} 的素材</Button>}
        {editor && plan.risky && <Button disabled={busy || invalid >= 0}
          onClick={()=>void validate("fallback")}>高风险镜降级实拍并预检</Button>}
        {result && <Alert type="success" role="status" title={result.message}
          description={result.pilotSlotId ? "建议先验 "+result.pilotSlotId : "无需额外先验"}/>}
        {editor && <Button type="primary" block loading={busy} disabled={invalid>=0} onClick={check}>预检槽位方案</Button>}
        {!original && <span className="tb-notice">试配未写入锁稿。仅可按原锁稿制作，替换效果尚未生成。</span>}
        <Button block disabled={busy} onClick={()=>open(true)}>
          {editor ? "按原锁稿制作 / 时间线返修" : "查看成片与审核记录"}
        </Button>
      </section>
    </aside>
    <Track slots={slots} index={index} specs={specs} select={select} errors={errors} thumbs={thumbs}/>
    <Drawer title={"Hypit · 原锁稿 v"+story.latest.version+" · 制作与逐版审核"} open={production}
      size="large" destroyOnHidden onClose={()=>open(false)}>
      <div className="vt vt-drawer tb-delivery">
        {!original && <Alert type="warning" title="按原锁定分镜制作，不包含预检中的临时替换与试配。" />}
        <HypitRender session={session} story={story} script={story.latest}/>
      </div>
    </Drawer>
  </div>;
}

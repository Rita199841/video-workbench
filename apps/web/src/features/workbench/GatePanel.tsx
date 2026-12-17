"use client";

import { Alert, Button } from "antd";
import { useEffect, useState, type FormEvent } from "react";
import { money } from "../video-tools/host-adapter";
import type { Source } from "../video-tools/live-host";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import { channels, resolution, type Decision, type Detail, type Waiting } from "./api";
import { ProductionFields, readProduction } from "./ProductionFields";

const terms: Record<string,string> = {
  market:"市场",start:"观察起始日",end:"观察结束日",independent_creators:"独立创作者数",commerce_signal:"成交信号",
  verified:"已核实",none:"无",weak:"弱",attention:"有关注度",product_match:"商品匹配",stale:"热度过期",
  novelty_only:"仅猎奇",lead_days:"交付天数",remaining_days:"剩余热度天数",evidence:"证据说明",
  research_item_id:"已登记参考", asset_version_id:"视频版本", trend_metrics:"趋势数据",
  storyboard:"分镜简报", render:"锁定分镜", preflight:"归因与库存", mix:"配片方案", title_rewrite:"改写要求",
  observation_window:"观察区间", reference_only:"仅供参考的素材", "research_item_id/asset_version_id":"来源与视频版本",
};
export function labels(keys:string[]) {
  return keys.map(k=>terms[k] ?? k).join("、") || "无";
}
export function facts(values:Record<string,unknown>) {
  return Object.entries(values).map(([k,v])=>
    (terms[k]??k)+" "+(typeof v==="boolean" ? v?"是":"否" : k==="commerce_signal" ? terms[String(v)] : String(v))
  ).join(" · ") || "未提供";
}
const numeric = ["independent_creators","lead_days","remaining_days"];
const flags = ["attention","product_match","stale","novelty_only"];
export function readTrend(form:FormData) {
  const trend: Record<string,string|boolean|number> = {};
  for (const key of ["market","start","end","commerce_signal","evidence",...numeric,...flags]) {
    const v = String(form.get(key)??"").trim();
    if (v) trend[key] = numeric.includes(key) ? Number(v) : flags.includes(key) ? v==="true" : v;
  }
  return trend;
}

export function TrendFields({initial={},open=false}:{initial?:Record<string,unknown>;open?:boolean}) {
  return <details open={open}>
    <summary>趋势证据（可选）</summary>
    <p className="wb-note">只填有来源的数据。请排除重复转载，未知值留空。</p>
    <div className="wb-field-grid">
      {["market","start","end",...numeric].map(k=><label key={k}>{terms[k]}
        <input name={k} type={k==="market"?"text":numeric.includes(k)?"number":"date"} min={numeric.includes(k)?0:undefined}
          defaultValue={String(initial[k]??"")}/></label>)}
      {["commerce_signal",...flags].map(k=><label key={k}>{terms[k]}
        <select name={k} defaultValue={String(initial[k]??"")}>
          <option value="">未知</option>
          {k==="commerce_signal" ? ["verified","weak","none"].map(v=><option key={v} value={v}>{terms[v]}</option>)
            : <><option value="true">是</option><option value="false">否</option></>}
        </select></label>)}
    </div>
    <label>证据说明<textarea name="evidence" defaultValue={String(initial.evidence??"")}/></label>
  </details>;
}

interface Props {
  run:Detail; waiting:Waiting; sources:Source[]; editable:boolean; disabled:boolean; submit:(body:object)=>Promise<void>;
}

export function GatePanel({run,waiting:w,sources,editable,disabled,submit}:Props) {
  const { project,session } = useVideoTools();
  const [decision,setDecision] = useState<Decision>("approve");
  const [error,setError] = useState("");
  const [sending,setSending] = useState(false);
  const ctx = run.context_json;
  const missing = w.missing ?? [];
  const needs = (k:string) => missing.includes(k) || missing.includes("research_item_id/asset_version_id");
  const data = decision!=="reject" && (w.gate==="INPUT" || decision==="revise" && w.gate!=="BUDGET");
  const trend = data && (w.step==="trend_validation" || needs("observation_window"));
  const pay = w.gate==="BUDGET" && !w.charge_id && decision==="approve";
  const ref = ctx.source?.research_item_id;
  const unbound = ref && !ctx.source?.asset_version_id && needs("asset_version_id");
  const expected = project.assets.filter(a=>a.scope==="reference_only" || ctx.track==="a");
  const quote = w.quote;
  const [extra,setExtra] = useState("");
  useEffect(()=>{setError("");},[decision]);

  async function handle(e:FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!editable || sending || disabled) return;
    const form = new FormData(e.currentTarget);
    setError(""); setSending(true);
    try {
      const inputs: Record<string,unknown> = {};
      const skip = form.has("skip");
      if (trend) inputs.trend=readTrend(form);
      if (data) for (const k of ["research_item_id","asset_version_id"]) {
        if (form.get(k)) inputs[k]=form.get(k);
      }
      if (form.has("production")) Object.assign(inputs,await readProduction(form,run,project,session));
      if (extra.trim() && form.has("extra")) {
        const parsed = JSON.parse(extra);
        if (!parsed || Array.isArray(parsed) || typeof parsed!=="object") throw Error("补充输入必须是 JSON 对象。");
        Object.assign(inputs,parsed);
      }
      await submit(resolution(w,decision,String(form.get("note")),inputs,form.has("authorized"),skip,
        String(form.get("replacement")??"").trim()));
    } catch(e) { setError(e instanceof Error?e.message:"请检查补充输入"); }
    finally { setSending(false); }
  }

  return <section className="wb-panel wb-gate">
    <div className="wb-group"><span className="wb-tag waiting_gate">{w.gate}</span><h2>人工确认</h2></div>
    <p>{w.reason}</p>
    {missing.length>0 && <p className="wb-warn">待处理 · {labels(missing)}</p>}
    {w.step==="planner" && ctx.advice && <p>{ctx.advice.recommendation} · {ctx.advice.focus}</p>}
    {w.step==="preflight" && ctx.preflight_code===3 && <Alert type="warning" title="可用素材不足，请修订库存后重新预检。"/>}
    {quote && <div className="wb-stack">
      <p>{quote.provider} / {quote.model}　单次预留 {money(quote.reserve_cents)}　可用 {money(w.available_cents??0)}</p>
      <details><summary>核对外发范围</summary>
        {w.step==="planner" ? <pre>{JSON.stringify(ctx.planner_payload,null,2)}</pre> :
          <p>{w.step==="analysis"?"参考视频与分析指令":w.step==="storyboard"?"已确认拆解、项目简报与授权素材说明":"候选标题、商品、卖点证据与禁词"}</p>}
      </details>
    </div>}
    {pay && quote && quote.reserve_cents > (w.available_cents ?? 0) &&
      <p className="wb-warn">预留金额超出可用预算，请调整预算后选择修订，再推进以刷新报价。</p>}
    {w.charge_id && <p>费用记录 {w.charge_id}</p>}
    {editable && <form className="wb-form" onSubmit={handle}>
      <label>处理方式<select value={decision} onChange={e=>setDecision(e.target.value as Decision)}>
        <option value="approve">通过</option><option value="revise">修订</option><option value="reject">拒绝并终止运行</option>
      </select></label>
      {trend && <TrendFields open initial={ctx.inputs?.trend as Record<string,unknown>}/>}
      {data && needs("research_item_id") && <label>已登记参考<select name="research_item_id">
        <option value="">使用当前来源</option>{sources.map(row=><option value={row.id} key={row.id}>
          {channels[row.source_type]} · {row.source_url}</option>)}</select></label>}
      {data && (needs("asset_version_id") || needs("reference_only")) && (unbound ?
        <p className="wb-note">在生产工作区为同一链接补充 MP4 后，返回并通过此门禁，系统将重新读取绑定。</p> :
        <label>视频版本<select name="asset_version_id"><option value="">跟随已登记参考</option>
          {expected.map(a=><option value={a.versionId} key={a.id}>{a.name} · {a.versionId.slice(0,8)}</option>)}</select></label>)}
      {w.gate==="G1" && w.step==="trend_validation" && decision==="approve" &&
        <label><input name="skip" type="checkbox"/>跳过此候选，结束后续制作</label>}
      {w.gate==="G2" && decision==="revise" &&
        <label>返修任务 ID（可选）<input name="replacement" placeholder="业务页生成的直接返修版本"/></label>}
      {(data && ["mix","render","preflight","storyboard","title_rewrite"].includes(w.step) ||
        w.step==="publish" && decision==="approve") &&
        <ProductionFields key={decision} run={run} waiting={w}/>}
      {pay && <label><input type="checkbox" name="authorized" required/>我已核对本次外发内容，授权此步骤按上述额度预留费用</label>}
      {data && <details><summary>高级补充输入</summary>
        <p className="wb-note">仅限当前步骤的 inputs 对象，同名字段会覆盖上方值。</p>
        <textarea name="extra" value={extra} onChange={e=>setExtra(e.target.value)} placeholder="{}"/></details>}
      <label>备注<textarea name="note" maxLength={1500} placeholder="记录判断依据或修订原因"/></label>
      {error && <Alert title={error} type="error"/>}
      <Button type="primary" danger={decision==="reject"} htmlType="submit" loading={sending}
        disabled={disabled || (pay && (!quote?.reserve_cents || quote.reserve_cents > (w.available_cents??0)))}>
        {decision==="reject"?"确认终止":decision==="revise"?"提交修订":pay?"授权并提交":"确认通过"}
      </Button>
    </form>}
  </section>;
}

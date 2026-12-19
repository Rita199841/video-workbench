"use client";

import { percent } from "./analytics";
import { AgentChat } from "./AgentChat";
import { agentTab } from "./agent";
import { DailyAutomation } from "./DailyAutomation";
import { Alert, Button, Drawer, Modal, Popconfirm, Skeleton } from "antd";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";

import { money, scopes } from "../video-tools/host-adapter";
import type { Source } from "../video-tools/live-host";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import { actions, channels, projectUrl, type Detail, type Run, type Skill } from "./api";
import { GatePanel, TrendFields, readTrend, facts, labels } from "./GatePanel";

import { statuses, names } from "./runLabels";
const recommendations: Record<string,string> = {
  GO_PILOT:"小批量试做", HOOK_INSPIRATION_ONLY:"仅借鉴开头", HOLD_NEED_DATA:"需要更多数据", SKIP:"建议跳过",
};
const stamp = (date: string) => new Date(date).toLocaleString("zh-CN",{hour12:false});
function State({ run }: {run:Run}) {
  return <span className={"wb-tag " + run.status}>{run.current_gate} {statuses[run.status] ?? run.status}</span>;
}

function Evidence({run}:{run:Detail}) {
  const ctx = run.context_json, check = ctx.source ?? ctx.input_check, card = ctx.trend_validation;
  const { tts: evidence, ...otherFacts } = card?.FACT ?? {};
  const tts = evidence as {currency:string; attributed_gmv:string|null; ctor:string|null;
    video_finish_rate:string|null; reason:string; evidence_id:string; target_product_id:string|null} | undefined;
  if (tts && otherFacts.evidence===tts.evidence_id) delete otherFacts.evidence;
  return <div className="wb-stack">
    {card && <section className="wb-panel wb-evidence">
      <div className="wb-row"><h2>趋势证据卡</h2><span className="wb-tag">{channels[card.source_type]}</span></div>
      <p className="wb-note">来源编号 · {card.source_id}</p>
      <h3>{recommendations[card.recommendation]} <code>{card.recommendation}</code></h3>
      <dl className="wb-facts">
        <div><dt>事实</dt><dd>{facts(otherFacts)}</dd></div>
        {tts && <div><dt>TTS 快照</dt><dd>
          归因 GMV {tts.attributed_gmv == null ? "—" : tts.currency+" "+tts.attributed_gmv} · 转化率 {percent(tts.ctor)} · 完播率 {percent(tts.video_finish_rate)}
          <br/>{tts.reason}
          <br/>目标商品 {tts.target_product_id || "待指定"}
          <details><summary>查看证据编号</summary>
            <small style={{overflowWrap:"anywhere"}}>{tts.evidence_id}</small>
          </details>
        </dd></div>}
        <div><dt>估计</dt><dd>{facts(card.ESTIMATE)}</dd></div>
        <div><dt>假设</dt><dd>{card.ASSUMPTION.join(" ")}</dd></div>
        <div><dt>未知</dt><dd>{labels(card.UNKNOWN)}</dd></div>
      </dl>
    </section>}
    {check?.MISSING && <section className="wb-panel"><h2>输入体检</h2>
      <dl className="wb-facts">{[
        ["已核验",labels(check.VERIFIED)],["阻塞缺项",labels(check.MISSING.blocking)],
        ["可后补",labels(check.MISSING.non_blocking)],["矛盾项",labels(check.CONTRADICTORY)],
      ].map(([key,value]) => <div key={key}><dt>{key}</dt><dd>{value}</dd></div>)}</dl>
      <details><summary>初始快照与当前输入</summary>
        <pre>{JSON.stringify({initial:ctx.input_check,inputs:ctx.inputs}, null, 2)}</pre></details>
    </section>}
    {!!ctx.history?.length && <details className="wb-panel"><summary>门禁记录 · {ctx.history.length}</summary>
      {ctx.history.map((item,i) => <p className="wb-note" key={i}>{item.waiting.gate} · {names[item.waiting.step]} · {item.skip ? "跳过" : ({approve:"通过",reject:"拒绝",revise:"修订"} as Record<string,string>)[item.decision]}　{item.note}</p>)}
    </details>}
  </div>;
}

export function Console() {
  const { project } = useVideoTools();
  const params = useSearchParams();
  const current = agentTab(params);
  const base = projectUrl("/orchestrator",project.id);
  const views = [["chat","对话编排台"],["runs","运行控制台"],["daily","每日自动化"]];
  return <>
    <nav aria-label="编排视图" className="daily-tabs">
      {views.map(([tab,label]) => <Link key={tab} aria-current={current===tab ? "page" : undefined}
        href={current===tab ? "/orchestrator?"+params.toString() : base+(tab==="chat"?"":"&tab="+tab)}>{label}</Link>)}
    </nav>
    {current==="daily" ? <DailyAutomation/> : current==="runs" ?
      <RunConsole key={params.get("runId") || params.get("source") || ""}/> : <AgentChat key={project.id}/>}
  </>;
}

function RunConsole() {
  const { project, session, busy, execute } = useVideoTools();
  const pid = project.id;
  const api = useMemo(() => session.workbench(pid), [session,pid]);
  const source = useSearchParams().get("source");
  const [catalog, setCatalog] = useState<Skill[]>([]);
  const [drawer, setDrawer] = useState(false);
  const [runs,setRuns] = useState<Run[]>([]);
  const [sources,setSources] = useState<Source[]>([]);
  const [detail,setDetail] = useState<Detail>();
  const [selected,setSelected] = useState(useSearchParams().get("runId") ?? "");
  const [error,setError] = useState("");
  const [loading,setLoading] = useState(true);
  const [reload,update] = useState(0);
  const [creating,setCreating] = useState(!!source);
  const [track,setTrack] = useState(source ? "b":"auto");
  const [choice,setChoice] = useState(source ? "r-"+source : "");
  const [offset,setOffset] = useState(0);
  const epoch = useRef(0);
  const permissions = actions(project.role, detail);
  useEffect(() => {
    const ticket = ++epoch.current;
    setLoading(true);
    setError("");
    async function read() {
      const [list,skills,items] = await Promise.all([api.list(offset),api.skills(),api.sources()]);
      if (ticket !== epoch.current) return;
      setRuns(list); setCatalog(skills); setSources(items);
      const target = selected || list[0]?.id;
      const current = target ? await api.detail(target) : undefined;
      if (ticket === epoch.current) setDetail(current);
    }
    read().catch(e => { if (ticket === epoch.current) setError(e.message); })
      .finally(() => { if (ticket === epoch.current) setLoading(false); });
    return () => { ++epoch.current; };
  },[api,offset,selected,reload]);

  async function command(op: () => Promise<Detail>) {
    setError("");
    const result = await execute(async () => {
      try { return await op(); }
      catch (e) { setError(e instanceof Error ? e.message : "提交未完成，请重试。"); }
    });
    if (!result) return;
    setDetail(result); setSelected(result.id);
    if (creating) { setCreating(false); setOffset(0); }
    update(n => n+1);
  }

  const ctx = detail?.context_json;
  const initialChoiceMissing = choice.startsWith("r-") && !sources.some(r => r.id === choice.slice(2));
  const current = detail?.steps.find(s => !["completed","skipped"].includes(s.status));
  const ref = project.assets.find(a => a.versionId === ctx?.source?.asset_version_id && a.scope === "reference_only");
  const production = projectUrl(ctx?.track === "a" ? "/tools/local-mix" : ctx?.track === "b" ? "/tools/viral-clone" : "/tools/research", pid) + (ref ? "&refAssetId=" + ref.id : "");
  const options = project.assets.filter(a => track !== "b" || a.scope === "reference_only");
  function page(next:number) { setOffset(next); setSelected(""); setDetail(undefined); }
  const disabled = busy || loading;
  return <div className="wb-inner wb-body">
    <div className="wb-row">
      <div><p className="wb-kicker">{project.name}</p><h1>主 Agent 编排台</h1></div>
      <div className="wb-group">
        <Button onClick={() => update(n=>n+1)} loading={loading} disabled={busy}>刷新</Button>
        <Button onClick={() => setDrawer(true)}>能力目录 · {catalog.length}</Button>
        {permissions.create && <Button type="primary" disabled={disabled} onClick={() => {
          setError(""); setTrack("auto"); setChoice(""); setCreating(true);
        }}>新建编排</Button>}
      </div>
    </div>
    {error && !creating && <Alert role="alert" title={error} type="error" showIcon/>}
    <div className="wb-console">
      <aside className="wb-panel wb-list">
        <h2>运行记录</h2>
        {runs.map(run => <button type="button" key={run.id} disabled={disabled} aria-current={run.id===detail?.id}
          onClick={() => { setDetail(undefined); setSelected(run.id); update(n=>n+1); }}>
          <b>{run.goal}</b><State run={run}/><small>{stamp(run.created_at)}</small>
        </button>)}
        {!runs.length && !loading && <p className="wb-note">暂无运行记录</p>}
        {(offset>0 || runs.length===50) && <div className="wb-group">
          <Button disabled={disabled || !offset} onClick={()=>page(offset-50)}>上一页</Button>
          <Button disabled={disabled || runs.length<50} onClick={()=>page(offset+50)}>下一页</Button></div>}
      </aside>
      {detail && ctx ? <div className="wb-stack">
        <section className="wb-panel">
          <div className="wb-row"><div className="wb-group"><State run={detail}/>
            <span>{ctx.track?.toUpperCase()} 线</span><span className="wb-muted">{stamp(detail.created_at)}</span></div>
            <Link href={production}>打开生产工作区 ↗</Link>
          </div>
          <h2 className="wb-goal">{detail.goal}</h2>
          <ol className="wb-steps">{detail.steps.map((s,i) => <li key={s.id} className={s.status}>
            <span>{i+1}</span><div><strong>{names[s.step_key] ?? s.step_key}</strong><small>{s.executor_name}</small>
              {s.error_message && <p role="alert">{s.error_message}</p>}
              {s.output_ref && <details><summary>结果引用</summary><code>{s.output_ref}</code></details>}
            </div>
            <div>{statuses[s.status] ?? s.status}<small>{s.cost_cents===null ? "—" : money(s.cost_cents)}</small></div>
          </li>)}</ol>
          {ctx.outcome==="skipped" && <p>已跳过此候选。</p>}
          {detail.status==="completed" && ctx.outcome!=="skipped" && <p>计划核对完成，尚未执行平台发布。</p>}
          {!ctx.plan && <p className="wb-note">历史快照，仅供查阅。</p>}
          {ctx.plan && permissions.cancel && <div className="wb-row">
            <Popconfirm title="取消此运行？" description="将停止后续调度，已外发任务可能继续产生费用。"
              okText="确认取消" cancelText="返回" onConfirm={()=>command(()=>api.cancel(detail.id))}>
              <Button danger type="text" disabled={disabled}>取消运行</Button>
            </Popconfirm>
            {permissions.advance && <Button type="primary" disabled={disabled} onClick={() => command(()=>api.advance(detail.id))}>
              {["queued","running"].includes(current?.status??"") ? "同步任务进度" : "推进下一步"}
            </Button>}
          </div>}
        </section>
        {ctx.waiting && <GatePanel key={detail.id+ctx.waiting.step_id+ctx.waiting.gate+ctx.history?.length}
          run={detail} waiting={ctx.waiting} editable={permissions.resolve && !!ctx.plan}
          sources={sources} disabled={disabled} submit={body=>command(()=>api.resolve(detail.id,body))}/>}
      </div> : <section className="wb-panel wb-empty">{loading ? <Skeleton active/> :
        <><h2>还没有编排任务</h2><p className="wb-note">{permissions.create ? "新建编排，选择项目素材或已登记的参考链接。" : "项目编辑创建后，可在这里查看运行进度。"}</p></>}</section>}
      {detail && <Evidence run={detail}/>}
    </div>
    <Drawer title={"已注册能力 · " + catalog.length} open={drawer} onClose={()=>setDrawer(false)} size={480}>
      <div className="wb-stack">{catalog.map(skill => <article key={skill.name} className="wb-panel">
        <h3>{skill.name}　<small>v{skill.version}</small></h3><p>{skill.description}</p>
        <code>{skill.track} · {skill.model_slot} · {skill.requires_gate}</code>
      </article>)}</div>
    </Drawer>
    {permissions.create && <Modal open={creating} title="新建编排" footer={null} destroyOnHidden
      onCancel={()=>{if (!busy) { setError(""); setCreating(false); }}}>
      <form className="wb-form" onSubmit={event=>{
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        const trend = readTrend(form);
        const value = String(form.get("choice") || "");
        void command(()=>api.create({
          goal: String(form.get("goal")).trim(),track,
          ...(value.startsWith("r-") && {research_item_id:value.slice(2)}),
          ...(value.startsWith("a-") && {asset_version_id:value.slice(2)}),
          auto_advance:form.has("advance"), rewrite_title:form.has("rewrite"),
          inputs: Object.keys(trend).length ? {trend} : {},
        }));
      }}>
        <label>任务目标<textarea name="goal" required maxLength={1500} rows={2} placeholder="说明要完成的工作和交付要求"/></label>
        <label>生产线<select value={track} onChange={e=>{setTrack(e.target.value);setChoice("");}}>
          <option value="auto">自动选择</option><option value="a">A 线 · 本地素材混剪</option><option value="b">B 线 · 爆款视频复刻</option></select></label>
        <label>项目来源<select name="choice" value={choice} onChange={e=>setChoice(e.target.value)}>
          <option value="">稍后补充</option>
          <optgroup label="已登记参考">{sources.map(row=><option key={row.id} value={"r-"+row.id}>
            {channels[row.source_type]} · {row.source_url} · {row.asset_version_id?.slice(0,8) || "待补视频"}</option>)}</optgroup>
          <optgroup label="项目视频">{options.map(a=><option key={a.versionId} value={"a-"+a.versionId}>
            {scopes[a.scope]} · {a.name} · {a.versionId.slice(0,8)}</option>)}</optgroup>
        </select></label>
        {initialChoiceMissing && <p role="alert">当前列表未找到指定来源，请加载更多或重新选择。</p>}
        {sources.length>0 && sources.length%100===0 && <Button onClick={async()=>{
          const next=await execute(()=>api.sources(sources.length),{refreshProject:false});
          if (next) setSources([...sources,...next]);
        }}>加载更多来源</Button>}
        {track!=="a" && <TrendFields/>}
        <label><input type="checkbox" name="rewrite"/>加入标题改写步骤</label>
        <label><input type="checkbox" name="advance" defaultChecked/>创建后推进首步，付费前另行确认</label>
        {error && <Alert type="error" title={error}/>}
        <Button type="primary" htmlType="submit" disabled={disabled || initialChoiceMissing}>创建运行</Button>
      </form>
    </Modal>}
  </div>;
}

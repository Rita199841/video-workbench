"use client";

import { MorningBanner } from "./DailyAutomation";
import { Alert, Button, Skeleton } from "antd";
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { money } from "../video-tools/host-adapter";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import { costView, projectUrl, type Overview, type Report, type Workbench } from "./api";

function Costs({ api }: { api: Workbench }) {
  const [range, setRange] = useState(["",""]);
  const [data, setData] = useState<Report>();
  const [error, setError] = useState("");
  const [from, to] = range;
  useEffect(() => {
    let active = true;
    setData(undefined);
    setError("");
    if (from && to && from > to) { setError("开始日期不能晚于结束日期"); return; }
    api.report(from, to).then(v => { if (active) setData(v); })
      .catch(e => { if (active) setError(e.message); });
    return () => { active = false; };
  }, [api, from, to]);
  const view = data && costView(data);
  return <section className="wb-panel wb-cost">
    <div className="wb-row"><h2>成本与产出</h2>
      <div className="wb-group wb-dates">
        <input aria-label="开始日期" type="date" value={from} onChange={e => setRange([e.target.value,to])} />
        至
        <input aria-label="结束日期" type="date" value={to} onChange={e => setRange([from,e.target.value])} />
        <Button size="small" type="text" onClick={() => setRange(["",""])}>全部</Button>
      </div>
    </div>
    {error ? <Alert type="error" title={error}/> : data && view ? <>
      <div className="wb-metrics">
        <div><span>合格单条均摊成本</span><b className="wb-accent">{view.unit}</b></div>
        <div><span>合格交付</span><b>{data.accepted_deliveries} 条</b><small>A 线 {data.track_a} · B 线 {data.track_b}</small></div>
        <div><span>{view.provisional ? "暂计净成本" : "净成本"}</span><b>{money(data.net_cost_cents)}</b>
          <small>待核 {data.pending_count} 笔</small></div>
      </div>
      <div className="wb-scroll"><table>
        <thead><tr>{["任务类型","实付","预估","冲抵","待核"].map(k => <th key={k}>{k}</th>)}</tr></thead>
        <tbody>{view.rows.map(row => <tr key={row.name}>
          <td>{row.name}</td><td>{money(row.confirmed_cents)}</td><td>{money(row.estimated_cents)}</td>
          <td>{money(row.refund_offset_cents)}</td><td>{row.pending_count} 笔</td>
        </tr>)}</tbody>
        <tfoot><tr><td>合计</td><td>{money(data.confirmed_cents)}</td><td>{money(data.estimated_cents)}</td>
          <td>{money(data.refund_offset_cents)}</td><td>{data.pending_count} 笔</td></tr></tfoot>
      </table></div>
      <p className="wb-note">按北京时间统计入账和首次过审。净成本含预估、扣除冲抵，待核不计入。每个交付任务仅计一次。</p>
    </> : <Skeleton active/>}
  </section>;
}

function Status({ title, mark, values, href }: {href?:string; title:string; mark:string; values:[string,number][]}) {
  return <section className="wb-panel">
    <div className="wb-group"><span className="wb-mark">{mark}</span><h2>{href ? <Link className="wb-link" href={href}>{title} ↗</Link> : title}</h2></div>
    <dl className="wb-stats">{values.map(([name,n]) => <div key={name}><dt>{name}</dt><dd>{n ?? 0}</dd></div>)}</dl>
  </section>;
}

const total = (counts: Record<string, number>) => Object.values(counts).reduce((x,y) => x + y,0);

export function Dashboard() {
  const { project, session, execute, busy } = useVideoTools();
  const [memory,setMemory] = useState<string>();
  const [ctx,setCtx] = useState<Overview>();
  const [error,setError] = useState("");
  const api = useMemo(() => session.workbench(project.id), [session,project]);
  useEffect(() => {
    let active = true;
    setError("");
    setMemory(undefined);
    session.agent(project.id).status().then(v => {
      if (active) setMemory(v.proposed_memories ? v.proposed_memories+" 条记忆待采纳" : v.active_memories+" 条生效记忆");
    }).catch(() => { if (active) setMemory("记忆统计暂不可用"); });
    api.overview().then(data => { if (active) setCtx(data); }).catch(e => { if (active) setError(e.message); });
    return () => { active = false; };
  }, [api]);
  const {pack_config: pack} = project;
  const a = ctx?.track_a, b = ctx?.track_b, pub = ctx?.publishing;
  const brief = typeof pack.brief === "object" ? JSON.stringify(pack.brief) : pack.brief;
  return <div className="wb-inner wb-body">
    <div className="wb-row">
      <div><p className="wb-kicker">项目总览</p><h1>{project.name}</h1></div>
      <div className="wb-group">
        <Button onClick={() => execute(async () => true)} loading={busy}>刷新</Button>
        <Link className="wb-link" href={projectUrl("/tools/research",project.id)}>打开爆款参考池 ↗</Link>
        {memory && <small>{memory}</small>}
        <Link className="wb-link primary" href={projectUrl("/orchestrator",project.id)}>主 Agent 编排台 →</Link>
      </div>
    </div>
    <MorningBanner />
    {error ? <Alert title={error} type="error"/> : a && b && pub ? <div className="wb-tracks">
      <Status title="本地素材混剪" mark="A" href={projectUrl("/tools/local-mix",project.id)} values={[["待分流",a.preflights.awaiting_route],["缺素材",a.preflights.needs_material],["待审核",a.mixes.waiting_review],["已选片",a.selected]]}/>
      <Status title="爆款视频复刻" mark="B" href={projectUrl("/tools/viral-clone",project.id)} values={[["已分析",b.analysis.confirmed],["已锁稿",b.storyboards.confirmed],["待审核",b.renders.waiting_review],["已选片",b.selected]]}/>
      <Status title="发布中心" mark="↗" href={projectUrl("/publish",project.id)} values={[["全部计划",total(pub.plans)],["已存草稿",pub.attempts.draft_saved],["已发布",pub.attempts.confirmed_sent],["需核实",pub.attempts.needs_review]]}/>
    </div> : <Skeleton active/>}
    <div className="wb-overview">
      <div className="wb-stack">
        <section className="wb-panel">
          <h2>素材库</h2>
          {ctx ? <>
            <div className="wb-row wb-assets"><span>可剪辑素材 <b>{ctx.editable_assets}</b></span><span>仅供参考 <b>{ctx.assets_by_scope.reference_only}</b></span></div>
            <div className="wb-meter"><i style={{width:100*ctx.editable_assets/(total(ctx.assets_by_scope)||1)+"%"}}/>
              <i style={{width:100*ctx.assets_by_scope.reference_only/(total(ctx.assets_by_scope)||1)+"%"}}/></div>
            <p className="wb-note">自有实拍 {ctx.assets_by_scope.internal_original}　授权可编辑 {ctx.assets_by_scope.licensed_editable}　·　参考片不参与混剪</p>
          </> : <span className="wb-muted">{error || "读取中…"}</span>}
        </section>
        <section className="wb-panel">
          <h2>项目配置</h2>
          <dl className="wb-facts">
            {[["商品",project.product],["语言",pack.locale],["语气",pack.tone],["已核实卖点",project.claims.join(" · ")],
              ["禁词",[...new Set([...project.forbidden,...(pack.banned_words??[])])].join("、")],
              ["创作简报",brief]].map(([key,value]) => <div key={key}><dt>{key}</dt><dd>{value||"未填写"}</dd></div>)}
          </dl>
        </section>
      </div>
      <Costs api={api}/>
    </div>
  </div>;
}

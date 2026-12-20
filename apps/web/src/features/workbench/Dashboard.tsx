"use client";

import { Alert, Button, Empty, Pagination, Segmented, Select, Skeleton, Tooltip } from "antd";
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import { projectUrl, type Overview } from "./api";
import type { Morning } from "./daily";
import { mixLink } from "./daily";
import { count, percent, type ResultRow, type Snapshot } from "./analytics";
import {
  breakdown, efficiency, leaders, loadWindow, pendingPlans, shiftDate, snapshotWindow, type TimeWindow,
} from "./metrics";
import { Analytics, ImportForm, RankingGrid } from "./AnalyticsWorkspace";
import { AutomationButton } from "./AutomationButton";
import { ShellIcon } from "./ShellIcon";
import { useWatchlist } from "./watchlist";

const fmt = (n: number | null) => n == null ? "—" :
  n.toLocaleString("zh-CN", {minimumFractionDigits: 2, maximumFractionDigits: 2});
const rate = (n: number | null) => percent(n == null ? null : String(n));
const ranges: {value: TimeWindow; label: string}[] = [
  { value: "7", label: "近 7 天" }, { value: "14", label: "近 14 天" },
  { value: "30", label: "近 30 天" }, { value: "all", label: "全部快照" },
];
type View = "category" | "creator" | "boards";
const tabs: {value: View; label: string}[] = [
  { value: "category", label: "按品类" }, { value: "creator", label: "按达人" },
  { value: "boards", label: "四榜明细" },
];

function Indicators({totals}: {totals: ReturnType<typeof efficiency>}) {
  return <div className="v15-metrics">
    <div>
      <span>总 GMV</span><b>{fmt(totals.gmv)}</b>
      <small>单条视频均产 GMV <strong>{fmt(totals.mean)}</strong></small>
    </div>
    <div>
      <span>成交单量</span><b>{count(totals.orders)}</b>
      <small>平均客单价 AOV <strong>{fmt(totals.aov)}</strong></small>
    </div>
    <div>
      <span>GPM · 千次播放成交额</span><b>{fmt(totals.gpm)}</b>
      <small>总播放 <strong>{count(totals.views)}</strong></small>
    </div>
    <div>
      <span>转化与完播 · CTOR</span><b>{rate(totals.ctor)}</b>
      <small>完播率 <strong>{rate(totals.finish)}</strong>互动率 <strong>{rate(totals.er)}</strong></small>
    </div>
  </div>;
}

type Stats = ReturnType<typeof breakdown>[number];
function Share({amount, total}: {amount: number | null; total: number | null}) {
  const share = amount != null && total ? amount / total : null;
  return <div className="tts-share" title={share == null ? undefined : "GMV 占比 " + rate(share)}>
    {share != null && <span><i style={{width: (share * 100) + "%"}}/></span>}
    <strong>{fmt(amount)}</strong>
  </div>;
}

type Watched = ReturnType<typeof useWatchlist>;
function Groups({by, videos, total, anchor, range, watch}: {
  by: "category" | "creator"; videos: ResultRow[]; total: number | null;
  anchor: Snapshot; range: TimeWindow; watch: Watched;
}) {
  const {project} = useVideoTools();
  const [page, turn] = useState(1);
  const pageSize = 50, offset = (page - 1) * pageSize;
  const rows = useMemo(() => breakdown(videos, by), [videos, by]);
  const creator = by === "creator";
  const headers = creator ? ["达人", "带货视频数", "总 GMV", "单量", "GPM", "互动率", "操作"] :
    ["品类", "覆盖视频数", "总 GMV", "成交单量", "单条均产", "GPM", "完播率"];
  function link(row: Stats) {
    const params = new URLSearchParams({snapshotId: anchor.id, window: range});
    if (creator && row.authorId) params.set("creatorId", row.authorId);
    params.set(by, creator ? row.handle || "" : row.category);
    return projectUrl("/hotspots?" + params, project.id);
  }
  return <>
    {creator && watch.error && <Alert type="error" title={watch.error}
      action={<Button disabled={watch.busy} onClick={watch.reload}>刷新监控池</Button>}/>}
    <div key={page} className="tts-table">
      <table className={"tts-" + by}>
        <thead><tr>{headers.map(label=><th key={label} scope="col">{label}</th>)}</tr></thead>
        <tbody>{rows.slice(offset,offset+pageSize).map((row, index) => {
          const handle = row.handle;
          const watched = !!handle && watch.watched(handle);
          const valid = !!handle && Array.from(handle).length <= 100 && !/[:][/][/]|^[/][/]|[@\x00-\x1f]/.test(handle);
          const name = <><i>{String(offset + index + 1).padStart(2, "0")}</i>{row.name}</>;
          return <tr key={row.key}>
            <th scope="row" title={creator && row.authorId ? row.name + " · ID " + row.authorId : row.name}>
              {creator ? <>{name}{row.authorId && row.authorId !== handle && <small>ID {row.authorId}</small>}</> :
                <Link href={link(row)} prefetch={false}>{name}</Link>}
            </th>
            <td>{count(row.videos)}</td>
            <td>{creator ? <strong>{fmt(row.gmv)}</strong> : <Share amount={row.gmv} total={total}/>}</td>
            <td>{count(row.orders)}</td>
            {!creator && <td>{fmt(row.mean)}</td>}
            <td>{fmt(row.gpm)}</td>
            <td>{rate(creator ? row.er : row.finish)}</td>
            {creator && <td><div className="tts-actions">
              {project.role !== "member" && handle && <Button size="small" type="text"
                title={!valid ? "快照未提供可用的达人账号" : undefined}
                disabled={!valid || !watch.list || watch.busy || watched} onClick={() => void watch.follow(handle)}>
                {watched ? "已监控" : "+ 盯住达人"}
              </Button>}
              <Link href={link(row)} prefetch={false}>看爆款</Link>
            </div></td>}
          </tr>;
        })}</tbody>
      </table>
    </div>
    {rows.length > pageSize && <Pagination align="end" size="small" current={page} total={rows.length}
      pageSize={pageSize} showSizeChanger={false} onChange={turn}/>}
  </>;
}

function Boards({videos, anchor}: {videos: ResultRow[]; anchor: Snapshot}) {
  const [manage, open] = useState(false);
  return <div className="tts-boards">
    <RankingGrid currency={anchor.currency} getRows={metric => leaders(videos, metric)
      .map((row, i) => ({...row, rank: i + 1, value: row[metric]!}))}/>
    <div className="v15-head">
      <span className="v15-muted">每榜最多 50 条有播放记录的视频，转化榜还须有商品点击。候选入池和导出按单份快照核验。</span>
      <Button size="small" type="link" onClick={() => open(!manage)} aria-expanded={manage}>
        {manage ? "收起候选管理" : "单快照筛选与候选管理"}
      </Button>
    </div>
    {manage && <Analytics initialSnapshot={anchor.id}/>}
  </div>;
}

function Performance({videos, anchor, range, included, view, group, watch}: {
  videos: ResultRow[]; anchor: Snapshot; range: TimeWindow; included: Snapshot[]; view: View;
  group: (v: View) => void; watch: Watched;
}) {
  const totals = useMemo(() => efficiency(videos), [videos]);
  return <>
    <Indicators totals={totals}/>
    <div className="v15-head">
      <Segmented<View> aria-label="经营维度" value={view} onChange={group} options={tabs}/>
      <span className="v15-muted">
        {view !== "boards" && "按 GMV 降序 · "}{included.length} 份快照 · {count(totals.videos)} 条视频
        {included.some(s=>s.has_more) && "（仅部分列表）"}
        <Tooltip title="同店铺、站点、币种及时区内，按快照统计期完整纳入。重叠时优先保留所选快照，再取较新快照。视频数按 ID 去重。总量仅加总已知值，均产、AOV 和 GPM 数据不全时不计算。">
          <button className="tts-info" aria-label="查看统计口径">?</button>
        </Tooltip>
      </span>
    </div>
    {!videos.length ? <Empty description="当前范围没有可汇总的视频"/> :
      view === "boards" ? <Boards videos={videos} anchor={anchor}/> :
      <Groups key={view} by={view} videos={videos} anchor={anchor} range={range} total={totals.gmv} watch={watch}/>}
    <span className="v15-muted">
      {range === "all" ? "同店全部不重叠快照" :
        shiftDate(anchor.date_end, -Number(range)) + " 至 " + shiftDate(anchor.date_end, -1) + " 内的完整快照"}
      {" · "}仅汇总已载入的已知值，CTOR 按点击加权，完播率和互动率按播放加权。缺失值显示为 —。
    </span>
  </>;
}

function OfficialPanel() {
  const {project,session} = useVideoTools();
  const api = useMemo(() => session.analytics(project.id), [session,project.id]);
  const watch = useWatchlist();
  const [modal,open] = useState(false);
  const [tick,reload] = useState(0);
  const [snapshots,set] = useState<Snapshot[]>();
  const [chosen,choose] = useState("");
  const [range,changeRange] = useState<TimeWindow>("all");
  const [view,group] = useState<View>("category");
  const [error,fail] = useState("");
  const [data,show] = useState<{included: Snapshot[]; videos: ResultRow[]}>();
  const anchor = snapshots?.find(s=>s.id===chosen) ?? snapshots?.[0];
  const included = useMemo(() => snapshots && anchor ? snapshotWindow(snapshots, anchor, range) : [],
    [snapshots,anchor,range]);

  useEffect(() => {
    let live = true;
    fail("");
    api.list().then(list=>{if(live)set(list)}).catch(e=>{if(live)fail(e.message)});
    return () => {live=false};
  }, [api,tick]);
  useEffect(() => {
    if (!anchor) return;
    const ctrl = new AbortController();
    fail("");
    loadWindow(api, included, ctrl.signal)
      .then(videos=>{if(!ctrl.signal.aborted)show({included,videos})})
      .catch(e=>{if(!ctrl.signal.aborted)fail(e.message)});
    return () => ctrl.abort();
  }, [api,anchor,included]);

  return <section className="v15-panel v15-pad v15-stack v15-numbers tts-overview">
    <div className="v15-head tts-controls">
      <div className="v15-line">
        <h2>TTS 官方数据</h2>
        {anchor && snapshots && <>
          <span className="tts-market">{anchor.market} · {anchor.currency}</span>
          <Select aria-label="选择快照" variant="borderless" value={anchor.id} onChange={choose}
            popupMatchSelectWidth={435}
            optionRender={o=><div className="tts-option"><span>{o.label}</span><small>{o.data.title}</small></div>}
            options={snapshots.map(s=>({
              label: s.shop_label+" · "+s.date_start+" 至 "+shiftDate(s.date_end,-1),
              value: s.id, title: s.market+" · "+s.currency+" · "+s.raw_sha256.slice(0,8),
            }))}/>
        </>}
      </div>
      <div className="v15-line">
        {anchor && <Segmented<TimeWindow> aria-label="时间范围" value={range} onChange={changeRange} options={ranges}/>}
        {project.role!=="member" && <Button onClick={()=>open(true)}>导入官方离线快照</Button>}
      </div>
    </div>
    {error ? <Alert type="error" title={error} action={<Button onClick={()=>reload(tick+1)}>重试</Button>}/> :
      snapshots?.length === 0 ? <Empty description="暂无官方快照，导入后可按品类与达人查看成交数据"/> :
      anchor && data?.included === included ? <>
        {!included.includes(anchor) && <Alert type="info" title="所选快照跨越了当前时间窗，无法按天拆分，已排除。"
          action={<Button onClick={()=>changeRange("all")}>查看全部快照</Button>}/>}
        <Performance videos={data.videos} anchor={anchor} range={range}
          included={included} view={view} group={group} watch={watch}/>
      </> : <Skeleton active/>}
    {modal && project.role!=="member" && <ImportForm close={()=>open(false)} save={async(label,market,raw)=>{
      const added = await api.importSnapshot(label,market,raw);
      set([added,...(snapshots??[]).filter(s=>s.id!==added.id)]);
      choose(added.id);
      changeRange("all");
    }}/>}
  </section>;
}

function Tasks() {
  const {project,session}=useVideoTools();
  const [value,set]=useState<{overview:Overview;morning:Morning;plans:ReturnType<typeof pendingPlans>}>();
  const [error,fail]=useState("");
  const [tick,refresh]=useState(0);
  const pid=project.id;
  useEffect(()=>{
    const ctrl=new AbortController();
    const api=session.workbench(pid);
    fail("");
    Promise.all([api.overview(),api.morning(),session.publishing(pid).load(ctrl.signal)])
      .then(([overview,morning,pub])=>{if(!ctrl.signal.aborted)set({overview,morning,plans:pendingPlans(pub)})})
      .catch(e=>{if(!ctrl.signal.aborted)fail(e.message)});
    return ()=>ctrl.abort();
  },[session,pid,tick]);
  if(error)return <Alert title={error} type="error" action={<Button onClick={()=>refresh(tick+1)}>刷新待办</Button>}/>;
  if(!value)return <Skeleton active/>;
  const {overview,morning,plans}=value;
  const pending=morning.pending, first=pending[0];
  const mix=overview.track_a.mixes.waiting_review??0, clone=overview.track_b.renders.waiting_review??0;
  const review=morning.pending_mixes.find(v=>v.status==="waiting_review");
  const draft=plans.filter(p=>p.status==="draft");
  const plan=draft[0]||plans[0];
  return <section className="v15-stack">
    <div className="v15-head"><h2>今日待办</h2><span className="v15-muted">{morning.date_local}</span></div>
    <div className="v15-tasks">
      <Link href={projectUrl("/orchestrator?tab=runs"+(first?"&runId="+first.run_id:""),pid)}>
        <ShellIcon name="agent"/><strong>门禁审批</strong><b>{pending.length}</b><small>{first ? first.gate+" · "+first.goal : "查看任务时间线 →"}</small>
      </Link>
      <Link prefetch={false} href={review ? mixLink(pid,review) : projectUrl("/studio?tab="+(mix||!clone?"mix":"clone")+(mix+clone?"&review=next":""),pid)}>
        <ShellIcon name="studio"/><strong>成片审核</strong><b>{mix+clone}</b><small>混剪 {mix} 条 · 复刻 {clone} 条</small>
      </Link>
      <Link href={projectUrl("/publish"+(plan ? "?planId="+plan.id : ""),pid)}>
        <ShellIcon name="publish"/><strong>发前核对与排期</strong><b>{plans.length}</b><small>待 G3 核对 {draft.length} 条 · 待交付或回执 {plans.length-draft.length} 条</small>
      </Link>
    </div>
  </section>;
}

export function Dashboard(){
  const {project} = useVideoTools();
  return <div className="v15-page v15-dashboard">
    <div className="v15-head"><h1>总控数据</h1><AutomationButton/></div>
    <OfficialPanel key={project.id}/>
    <Tasks/>
  </div>;
}

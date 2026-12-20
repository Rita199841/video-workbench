"use client";

import { Alert, Button, Checkbox, Empty, Input, InputNumber, Modal, Pagination, Select, Spin } from "antd";
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import type { Source } from "../video-tools/live-host";
import { canEdit } from "../video-tools/host-adapter";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import { projectUrl, type workbenchApi } from "../workbench/api";
import { sites } from "../workbench/daily";
import { formatValue, modes, planFor, publicMetrics, poolRows, pools,
  type Estimate, type Mode, type Plan, type Pool, type Receipt } from "../workbench/sorftime";
import "./sorftime.css";

export function Capture({api, close, done, initialMode="title", initialText=""}: {
  initialMode?: Mode; initialText?: string;
  api: ReturnType<typeof workbenchApi>; close: () => void; done: (receipt: Receipt) => void;
}) {
  const [mode, setMode] = useState<Mode>(initialMode);
  const [site, setSite] = useState("US");
  const [pages, setPages] = useState(1);
  const [text, setText] = useState(initialText);
  const [estimate, setEstimate] = useState<{plan: Plan; info: Estimate; id: string}>();
  const [confirmed, confirm] = useState(false);
  const [error, fail] = useState("");
  const [pending, wait] = useState<"check" | "fetch">();
  const busy = !!pending;
  const detail = mode === "video_ids";
  function invalidate() {
    setEstimate(undefined); confirm(false); fail("");
  }
  async function check() {
    invalidate();
    wait("check");
    try {
      const plan = planFor(mode, site, text, pages);
      setEstimate({plan, info: await api.preflight(plan), id: crypto.randomUUID()});
    } catch (e) { fail(e instanceof Error ? e.message : "预检失败"); }
    finally { wait(undefined); }
  }
  async function capture() {
    if (!estimate?.info.configured || !confirmed || pending) return;
    wait("fetch"); fail("");
    try { done(await api.fetchPool(estimate.plan, estimate.id)); }
    catch (e) {
      confirm(false);
      fail(e instanceof Error ? e.message : "未收到结果，请先核对积分。");
    } finally { wait(undefined); }
  }
  const info = estimate?.info;
  return <Modal open title="Sorftime 多维抓取" width={560} onCancel={close}
    closable={!busy} mask={{closable:false}} keyboard={!busy} footer={null}>
    <div className="sf-capture">
      <div className="sf-fields">
        <label>检索模式<Select aria-label="检索模式" value={mode} disabled={busy}
          options={Object.entries(modes).map(([value,label])=>({value,label}))}
          onChange={value=>{invalidate(); setMode(value);}}/></label>
        <label>站点<Select aria-label="采集站点" value={site} disabled={busy} options={sites.map(value=>({value,label:value}))}
          onChange={value=>{invalidate();setSite(value);}}/></label>
        {!detail && <label>每词页数<InputNumber aria-label="每词页数" min={1} max={5}
          value={pages || null} disabled={busy} precision={0} onChange={value=>{invalidate();setPages(value ?? 0);}}/></label>}
      </div>
      <label>{modes[mode]} · 每行一项，最多 10 项
        <Input.TextArea rows={4} aria-label="查询清单" value={text}
          placeholder={detail || mode==="product" ? "粘贴完整数字 ID，保留所有位数" : "输入查询值，支持换行或逗号分隔"}
          disabled={busy} onChange={e=>{invalidate();setText(e.target.value);}}/>
      </label>
      <div className="sf-line">
        <span>{detail ? "详情查询每条预计 1 积分" : "每个查询值每页预计 2 积分"}</span>
        <Button loading={pending==="check"} disabled={busy || !text.trim()} onClick={check}>积分预检（0 消耗）</Button>
      </div>
      {info && <section className="sf-estimate">
        <span>去重后 {info.queries.length} 项 · 预计调用 {info.planned_calls} 次</span>
        <strong>预计消耗 {info.planned_points} 积分</strong>
        {info.configured ?
          <Checkbox checked={confirmed} disabled={busy} onChange={e=>confirm(e.target.checked)}>
            我确认本次积分消耗，空结果也可能计费
          </Checkbox> :
          <Alert type="warning" title="服务端尚未配置 Sorftime" description="请在服务端设置 SORFTIME_MCP_URL_FILE（当前用户拥有、权限 600 的普通文件）或 SORFTIME_MCP_URL。"/>}
      </section>}
      {error && <Alert type="error" title={error}/>}
      <div className="sf-actions"><Button disabled={busy} onClick={close}>取消</Button>
        <Button type="primary" disabled={!confirmed || !info?.configured || busy} loading={pending==="fetch"}
          onClick={capture}>确认发起抓取</Button>
      </div>
    </div>
  </Modal>;
}

export function SorftimePool({refresh, onFetch, choose}: {
  refresh: number; onFetch: () => void; choose: (row: Source) => void;
}) {
  const {project, session, busy} = useVideoTools();
  const api = useMemo(()=>session.workbench(project.id),[session,project.id]);
  const [open, show] = useState(false);
  const [tab, select] = useState<Pool>("all");
  const [page, turn] = useState(1);
  const [items, setItems] = useState<Source[]>([]);
  const [receipt, setReceipt] = useState<Receipt>();
  const [error, fail] = useState("");
  const [loading, load] = useState(true);
  useEffect(()=>{
    let active = true;
    load(true); fail("");
    async function read() {
      const all: Source[] = [];
      while (active) {
        const batch = await api.sources(all.length);
        all.push(...batch);
        if (batch.length < 100) break;
      }
      if (active) { setItems(all); turn(1); }
    }
    read().catch(()=>{if(active)fail("读取参考池失败，请刷新。");}).finally(()=>{if(active)load(false);});
    return ()=>{active=false;};
  },[api,refresh,receipt]);
  const rows = useMemo(()=>poolRows(items,tab),[items,tab]);
  const titles = {ranked:"主榜",high_views:"高播放补充",excluded:"未入选"};
  const size = 6;
  return <section className="sf-pool" aria-label="爆款参考池">
    <div className="sf-line">
      <div><h2>爆款参考池</h2><p>按最新观测分池，综合分仅用于同批次比较。</p></div>
      {canEdit(project.role) && <Button type="primary" disabled={busy} onClick={()=>show(true)}>Sorftime 多维抓取</Button>}
    </div>
    {open && <Capture api={api} close={()=>show(false)} done={data=>{
      show(false); setReceipt(data); select("all"); turn(1); onFetch();
    }}/>}
    {receipt && <div className="sf-receipt" role="status">本次去重后 {receipt.total} 条 · 新增 {receipt.added} · 主榜 {receipt.ranked} · 高播放补充 {receipt.high_views} · 未入选 {receipt.excluded}
      {!receipt.total && "。未返回数据，积分以实际回执为准。"}
    </div>}
    <div className="sf-tabs" role="group" aria-label="按两池筛选">
      {(Object.keys(pools) as Pool[]).map(k=><button type="button" key={k} aria-pressed={tab===k}
        onClick={()=>{select(k);turn(1);}}>{pools[k]} <span>{k==="all"?items.length:items.filter(r=>publicMetrics(r)?.pool===k).length}</span></button>)}
    </div>
    {error && <Alert type="error" title={error}/>}
    {loading ? <Spin/> : rows.length===0 ? <Empty description={items.length ? "当前筛选条件下没有参考视频" : "暂无参考，登记来源或从 Sorftime 抓取视频数据"}/> :
    <div className="sf-grid">
      {rows.slice((page-1)*size,page*size).map(row=>{
        const m = tab==="all" ? row.metrics_json : publicMetrics(row);
        const tts = row.metrics_json?.tts ?? (row.metrics_json?.source==="tts_official" ? row.metrics_json : null);
        const isTts = m?.source==="tts_official";
        return <article key={row.id} data-pool={m?.pool}>
          <div className="sf-line">
            <span className="sf-badge">{m?.source==="tts_official" ? "TTS 四榜" : m?.pool ? titles[m.pool]+(m.rank ? " #"+m.rank : "") :
              row.source_type==="manual_url"?"手动登记":"待评分"}</span>
            <small title={row.evidence_id ?? undefined}>
              {m?.observed_at && new Date(m.observed_at).toLocaleString("zh-CN", {
                month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",hour12:false,
              })+" · "}
              {m?.mode && modes[m.mode]+" · "+m.site+" · "}{row.asset_version_id?"已绑定 MP4":"待补充 MP4"}
            </small>
          </div>
          <button className="sf-source" type="button" disabled={busy} title={row.source_url} onClick={()=>choose(row)}>
            {m?.video_id ? "视频 "+m.video_id : row.source_url}</button>
          <dl>{[
            ["播放量",formatValue(m?.views)],
            isTts ? ["归因 GMV",m.attributed_gmv==null?"—":m.currency+" "+m.attributed_gmv] :
              ["日均播放",formatValue(m?.views_per_day)],
            ["互动率",formatValue(m?.engagement_rate==null?null:Number(m.engagement_rate),true)],
            isTts ? ["转化率",formatValue(m.ctor==null?null:Number(m.ctor),true)] : ["综合分",formatValue(m?.score)],
          ].map(([k,v])=><div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
          {tts && !isTts && <small>已关联 TTS 四榜 · {tts.reason}</small>}
          <div className="sf-line">
            <span title={row.evidence_id ?? undefined}>{m?.reason || "尚无采集指标"}</span>
            <Link href={projectUrl("/orchestrator", project.id)+"&source="+row.id}>去编排 →</Link>
          </div>
        </article>;
      })}
    </div>}
    {rows.length>size && <Pagination current={page} pageSize={size} total={rows.length}
      showSizeChanger={false} onChange={turn} size="small"/>}
  </section>;
}

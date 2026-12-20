"use client";

import { Alert, Button, Empty, Modal, Spin } from "antd";
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { money } from "../video-tools/host-adapter";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import { boards, count, defaults, percent, type Criteria, type Metric, type Ranking, type Results, type Snapshot } from "./analytics";
import { costView, projectUrl, type Report } from "./api";
import { canConfigure } from "./shell";

const message = (e:unknown) => e instanceof Error ? e.message : "操作未完成，请重试。";
const fields = [
  ["product_id","商品 ID","text"],["creator_id","达人 ID","text"],
  ["published_from","发布起日","date"],["published_to","发布止日","date"],
  ["min_views","最低播放","number"],["min_clicks","最低点击","number"],["top","每榜 Top N","number"],
] as const;

function Rankings({result}:{result:Results}) {
  const {summary, snapshot} = result;
  const status = summary.detail_status;
  return <>
    <div className="ta-coverage">
      <span>{summary.scope} · 匹配 {summary.matched_count} 条</span>
      <span>详情有效 {status.ok??0}/{summary.matched_count}　空 {status.empty??0}　失败 {status.failed??0}　未请求 {status.not_requested??0}　未知 {status.unknown??0}</span>
    </div>
    <RankingGrid getRows={key=>result.boards[key]} currency={snapshot.currency}/>
  </>;
}

export function RankingGrid({getRows,currency}:{getRows:(key:Metric)=>Ranking[];currency:string}) {
  return <div className="ta-grid">{boards.map(([key,title,name])=>{
      const rows = getRows(key);
      const max = Number(rows[0]?.value);
      return <section className="ta-card" key={key}>
        <header><h2>{title}</h2><small>{name}{key==="attributed_gmv" ? " · "+currency : ""}</small></header>
        <div className="ta-entry ta-label"><span>#</span><span>视频 / 证据编号</span><span>播放</span><span>点击</span><span>{key==="attributed_gmv"?"归因金额":name}</span></div>
        <div className="ta-rows">{rows.map(r=>
          <div key={r.video_id} className="ta-entry">
            <b>{r.rank}</b>
            <div><strong title={r.video_title??r.video_id}>{r.video_title||r.video_id}</strong>
              <small title={r.evidence_id}>{r.evidence_id.slice(0,7)}…{r.video_id.slice(-6)}</small></div>
            <span>{count(r.views)}</span><span>{count(r.product_clicks)}</span>
            <em title={r.value}>{key==="attributed_gmv"?r.value:percent(r.value)}
              <i style={{width:(max>0?100*Number(r.value)/max:0)+"%"}}/></em>
          </div>)}
          {!rows.length && <p>暂无达到门槛且指标完整的视频</p>}
        </div>
      </section>;
    })}</div>;
}

export function ImportForm({close,save}:{close:()=>void;save:(label:string,market:string,raw:string)=>Promise<void>}) {
  const [content,setContent]=useState("");
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const limit=10*1024*1024;
  return <Modal title="导入 TTS 离线快照" footer={null} open onCancel={()=>{if(!busy)close();}}>
    <form className="wb-form" onSubmit={async event=>{
      event.preventDefault();
      const data=new FormData(event.currentTarget);
      if(new Blob([content]).size>limit) return setError("快照不得超过 10 MiB。");
      setBusy(true);
      try {
        await save(String(data.get("shop")).trim(),String(data.get("market")).trim(),content);
        close();
      } catch(e) { setError(message(e));setBusy(false); }
    }}>
      <p className="wb-note">仅导入离线列表与详情。请勿粘贴令牌、授权信息或店铺密钥。</p>
      <label>店铺标签<input name="shop" maxLength={120} required disabled={busy} placeholder="用于识别业务批次"/></label>
      <label>市场（可选）<input name="market" maxLength={16} disabled={busy} placeholder="默认读取快照中的 market"/></label>
      <label>选择文件 · 最大 10 MiB<input type="file" accept=".json,application/json" disabled={busy} onChange={async event=>{
        const file=event.target.files?.[0];
        if(!file) return;
        setContent("");setError("");setBusy(true);
        try {
          if(file.size>limit) throw Error("快照不得超过 10 MiB。");
          setContent(new TextDecoder("utf-8",{fatal:true,ignoreBOM:true}).decode(await file.arrayBuffer()));
        } catch(e) { setError(message(e)); } finally { setBusy(false); }
      }}/></label>
      <label>或粘贴 JSON<textarea value={content} rows={7} required disabled={busy}
        placeholder="包含 dates、first_page.videos，可附 details" onChange={e=>setContent(e.target.value)}/></label>
      {error && <Alert type="error" title={error}/>}
      <Button loading={busy} htmlType="submit" type="primary">确认导入</Button>
    </form>
  </Modal>;
}

export function Analytics({initialSnapshot}:{initialSnapshot?:string}) {
  const {project}=useVideoTools();
  return <Workspace key={project.id} initialSnapshot={initialSnapshot}/>;
}

function Workspace({initialSnapshot}:{initialSnapshot?:string}) {
  const {project,session}=useVideoTools();
  const pid=project.id, writable=canConfigure(project.role);
  const api=useMemo(()=>session.analytics(pid),[session,pid]);
  const [snapshots,setSnapshots]=useState<Snapshot[]>([]);
  const [cost,setCost]=useState<Report>();
  const [batch,switchTo]=useState("");
  const [criteria,setCriteria]=useState<Criteria>(defaults);
  const [selection,setSelection]=useState<string[]>([]);
  const [links,setLinks]=useState<string[]>([]);
  const [result,setResult]=useState<Results>();
  const [loading,setLoading]=useState(true);
  const [error,setError]=useState("");
  const [modal,setModal]=useState(false);
  const [working,setWorking]=useState(false);
  const [refresh,setRefresh]=useState(0);
  useEffect(()=>{
    let live=true;
    void Promise.all([api.list(),session.workbench(pid).report()]).then(([list,r])=>{
      if(!live)return;
      setSnapshots(list);setCost(r);switchTo(list.find(s=>s.id===initialSnapshot)?.id??list[0]?.id??"");
      if(!list.length)setLoading(false);
    }).catch(e=>{if(live){setError(message(e));setLoading(false);}});
    return ()=>{live=false;};
  },[api,session,pid,initialSnapshot]);

  function change(next:Criteria,id=batch) {
    switchTo(id);setCriteria(next);setSelection([]);setLinks([]);setError("");setResult(undefined);setLoading(true);
    setRefresh(n=>n+1);
  }
  useEffect(()=>{
    if(!batch)return;
    const controller=new AbortController();
    const timer=setTimeout(async()=>{
      try{
        const next=await api.load(batch,criteria,controller.signal);
        if(!controller.signal.aborted){setResult(next);setCost(next.cost);}
      }catch(e){if(!controller.signal.aborted)setError(message(e));}
      finally {if(!controller.signal.aborted)setLoading(false);}
    },200);
    return ()=>{clearTimeout(timer);controller.abort();};
  },[api,batch,criteria,refresh]);

  async function perform(action:"promote"|"csv"){
    setWorking(true);setError("");
    try{
      if(action==="promote") setLinks(await api.promote(batch,criteria,selection));
      else{
        const blob=await api.csv(batch,criteria,selection);
        const a=document.createElement("a");
        a.href=URL.createObjectURL(blob);a.download="rights-review.csv";a.click();
        setTimeout(()=>URL.revokeObjectURL(a.href),3000);
      }
    }catch(e){setError(message(e));}finally{setWorking(false);}
  }

  const current=snapshots.find(s=>s.id===batch);
  return <div className="wb-inner wb-body ta-page">
    {!initialSnapshot && <div className="ta-top">
      <h1>数据复盘</h1>
      <div className="ta-cost">
        <div>合格单条成本<b>{cost?costView(cost).unit:"—"}</b></div>
        <div>合格交付<b>{cost?count(cost.accepted_deliveries)+" 条":"—"}</b></div>
        <div>项目净成本{cost&&costView(cost).provisional?"（暂计）":""}<b>{cost?money(cost.net_cost_cents):"—"}</b></div>
      </div>
      {writable && <Button type="primary" disabled={working||!cost} onClick={()=>setModal(true)}>＋ 导入 TTS 离线快照</Button>}
    </div>}
    {modal && writable && <ImportForm close={()=>setModal(false)} save={async(label,market,raw)=>{
      const s=await api.importSnapshot(label,market,raw);
      setSnapshots([s,...snapshots.filter(old=>old.id!==s.id)]);change(defaults,s.id);
    }}/>}
    {current && <section className="ta-card">
      <div className="ta-batch">
        <select aria-label="快照批次" disabled={working} value={batch} onChange={e=>change(defaults,e.target.value)}>
          {snapshots.map(s=><option key={s.id} value={s.id}>{s.shop_label} · {s.market} / {s.currency} · {s.date_start} 至 {s.date_end} 前 · {s.raw_sha256.slice(0,6)}</option>)}
        </select>
        <span>{current.timezone==="unknown"?"时区未知":current.timezone}　已载入 {current.loaded_count} / {current.total_count??"未知"} 条{current.has_more?" · 部分列表":""}</span>
        <Button type="text" size="small" disabled={working} onClick={()=>change(defaults)}>重置筛选</Button>
      </div>
      <div className="ta-filters">{fields.map(([key,label,type])=>
        <label key={key}>{label}<input type={type} disabled={working} value={criteria[key]} placeholder="全部"
          min={type==="number"?key==="top"?1:0:undefined} max={key==="top"?50:undefined}
          onChange={e=>change({...criteria,[key]:e.target.value})}/></label>)}</div>
    </section>}
    {error && <Alert type="error" title={error}/>}
    {loading?<Spin/>:!current&&!error?<Empty description={writable?"导入店铺离线快照后查看四榜与候选视频":"当前项目暂无快照"}/>:null}
    {current && result && <>
      <Rankings result={result}/>
      <section className="ta-card">
        <div className="wb-row">
          <h2>综合候选 · {result.candidates.length}</h2>
          {writable && <div className="wb-group">
            <small>已选 {selection.length} / 20</small>
            <Button disabled={working||!selection.length} onClick={()=>perform("csv")}>导出待核权 ID 清单 CSV</Button>
            <Button type="primary" disabled={working||!selection.length} onClick={()=>perform("promote")}>送入热点采集（带商业证据）</Button>
          </div>}
        </div>
        {writable && !criteria.product_id && <p className="wb-note">按目标商品 ID 筛选后送入，可核对同品达人覆盖。未指定商品时需在复刻补充匹配依据。</p>}
        {links.length>0 && <div className="ta-success">已关联 {links.length} 条参考 · 素材待核权
          <Link href={projectUrl("/hotspots",pid)}>查看热点采集 →</Link>
          <Link href={projectUrl("/orchestrator",pid)+"&source="+links[0]}>为首条创建复刻编排 →</Link>
        </div>}
        <table><thead><tr>{writable&&<th>选择</th>}<th>视频 / 商品 ID</th><th>达人 / ID</th><th>上榜理由</th><th>证据编号</th></tr></thead>
        <tbody>{result.candidates.map(r=><tr key={r.video_id}>
          {writable && <td><input type="checkbox" aria-label={"选择视频 "+r.video_id}
            disabled={working||(!selection.includes(r.video_id)&&selection.length>=20)} checked={selection.includes(r.video_id)}
            onChange={e=>{setLinks([]);setSelection(e.target.checked?[...selection,r.video_id]:selection.filter(id=>id!==r.video_id));}}/></td>}
          <td><strong title={r.video_title??r.video_id}>{r.video_title||r.video_id}</strong><small>{r.product_ids.join(" · ")||"—"}</small></td>
          <td>{r.author_name||"—"}<small>{r.author_id||"—"}</small></td>
          <td>{r.reason}</td><td title={r.evidence_id}>{r.evidence_id.slice(0,7)}…{r.video_id.slice(-6)}</td>
        </tr>)}</tbody></table>
      </section>
    </>}
  </div>;
}

"use client";

import { Alert, Button, Drawer, Empty, Input, Modal, Pagination, Segmented, Select, Skeleton, Tag, Tooltip } from "antd";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import { WatchDesk } from "./WatchDesk";
import { useWatchlist } from "./watchlist";
import { SnapshotDrill } from "./SnapshotDrill";
import { Analytics } from "./AnalyticsWorkspace";
import { count, percent } from "./analytics";
import { sourceLabel, daysSince, focusFrom, gpm, observation, poolFilter, recommendation,
  researchList, sorts, videoPool, weekly, type Hot, type Monitor, type SourceTab } from "./hotspots";
import { startDownload, downloadLabel, waitDownload, downloadHistory, type DownloadJob } from "./downloads";

import "./hotspots.css";

const options=(labels:Record<string,string>)=>Object.entries(labels).map(([value,label])=>({value,label}));
const message=(e:unknown)=>e instanceof Error?e.message:"操作未完成，请重试。";
const ended=(job:DownloadJob)=>job.status==="failed"||job.status==="succeeded";
const pageSize=12;
const money=(v:number|string|null)=>v==null?"—":Number(v).toLocaleString("zh-CN",{minimumFractionDigits:2,maximumFractionDigits:2});
const sources={all:"全部",tts_api:"TTS 成交真数据",sorftime:"Sorftime 抓取",week:"本周新品类 Top 10"};

function Insights({name,items,empty}:{name:string;items:[string,number][];empty:string}){
  return <section className="v15-panel">
    <h3>{name}</h3>
    {items.length ? <div className="hot-topics">{items.map(([title,n])=><span key={title}>{title} <b>×{n}</b></span>)}</div> :
      <span className="v15-muted">{empty}</span>}
  </section>;
}

export function Hotspots(){
  const {project,session,execute}=useVideoTools();
  const writable=project.role!=="member",pid=project.id;
  const api=useMemo(()=>session.workbench(pid),[session,pid]);
  const [rows,setRows]=useState<Hot[]>();
  const watch=useWatchlist();
  const params=useSearchParams();
  const snapshotId=params.get("snapshotId");
  const focus=useMemo(()=>focusFrom(params),[params]);
  const [modal,open]=useState<"manual"|"boards">();
  const [axis,group]=useState<Monitor>(focus?.by??"category");
  const by=focus?.by??axis;
  const [source,show]=useState<SourceTab>("all");
  const [sort,order]=useState<keyof typeof sorts>("gmv");
  const filter=useMemo(()=>poolFilter(focus,source,sort),[focus,source,sort]);
  const top=source==="week";
  const [page,turn]=useState(1);
  const [link,input]=useState("");
  const [tick,reload]=useState(0);
  const [error,fail]=useState("");
  const [result,notify]=useState("");
  const [collecting,progress]=useState(false);
  const [jobs,update]=useState<Record<string,DownloadJob>>({});
  const [starting,begin]=useState("");
  const controller=useRef<AbortController|null>(null);
  const keys=useRef(new Map<string,string>());

  useEffect(()=>{
    const ctrl=new AbortController();
    setRows(undefined);fail("");
    researchList(session,pid,filter,ctrl.signal).then(list=>{if(!ctrl.signal.aborted)setRows(videoPool(list,focus))})
      .catch(e=>{if(!ctrl.signal.aborted)fail(message(e))});
    return ()=>ctrl.abort();
  },[session,pid,filter,focus,tick]);
  function save(id:string,job:DownloadJob){update(prev=>({...prev,[id]:job}))}
  async function follow(job:DownloadJob,signal:AbortSignal){
    const id=job.requested_item_id;
    if(!id||job.project_id!==pid)return;
    save(id,job);
    if(ended(job))return;
    try {
      const final=await waitDownload(session,job.id,signal,v=>save(id,v));
      if(final.status==="succeeded"&&!signal.aborted) {
        await execute(async()=>true);
        if(!signal.aborted)reload(n=>n+1);
      }
    } catch(e) {if(!signal.aborted)fail(message(e))}
  }
  useEffect(()=>{
    const ctrl=new AbortController();
    controller.current=ctrl;
    downloadHistory(session,pid,ctrl.signal).then(list=>{
      if(ctrl.signal.aborted)return;
      const seen=new Set<string>();
      for(const job of list) {
        const id=job.requested_item_id;
        if(id&&!seen.has(id)&&!keys.current.has(id)){seen.add(id);void follow(job,ctrl.signal)}
      }
    }).catch(e=>{if(!ctrl.signal.aborted)fail(message(e))});
    return ()=>ctrl.abort();
  },[session,pid,tick]);
  async function download(row:Hot) {
    const signal=controller.current?.signal;
    if(!signal||starting||!writable)return;
    begin(row.id);fail("");
    try {
      const request=keys.current.get(row.id)??crypto.randomUUID();
      keys.current.set(row.id,request);
      const job=await startDownload(session,pid,{research_item_id:row.id,request_id:request});
      keys.current.delete(row.id);
      if(!signal.aborted)void follow(job,signal);
    } catch(e){if(!signal.aborted)fail(message(e))}
    finally{begin("")}
  }
  function change(value:string, exact=true){
    const query=new URLSearchParams({projectId:pid});
    if(value.trim()){
      query.set(by,value.trim());
      if(by==="creator" && !exact)query.set("match","contains");
    }
    window.history.replaceState(null,"","/hotspots?"+query);
    turn(1);
  }
  function changeSource(value:SourceTab){
    show(value);
    if(value==="sorftime" && (sort==="gmv" || sort==="orders"))order("views");
    turn(1);
  }
  const {top:ranking,tags,music}=useMemo(()=>weekly(rows??[]),[rows]);
  const list=top?ranking:rows??[];
  const countLabel=list.length+" 条";
  return <div className="v15-page hot-page">
    <div className="v15-head"><h1>热点采集</h1>
      <div className="v15-line">
        <Button onClick={()=>open("boards")}>TTS 官方快照</Button>
        {writable && <Button onClick={()=>open("manual")}>登记链接</Button>}
      </div>
    </div>
    {watch.error && <Alert type="error" title={watch.error}
      action={<Button disabled={watch.busy} onClick={watch.reload}>刷新监控池</Button>}/>}
    {watch.list ? <WatchDesk key={by} list={watch.list} api={api} writable={writable} busy={watch.busy}
      pending={collecting} progress={progress} filterLabel={focus && ((by==="category"?"品类":"达人")+" · "+(focus.value||"未标注"))}
      by={by} active={focus?.exact ? (by==="creator"?focus.value.replace(/^@/,""):focus.value) : undefined}
      switchTo={value=>{group(value);change("")}} filter={change} save={watch.save}
      done={v=>{
        notify("采集完成，共 "+v.total+" 条，新增 "+v.added+" 条");
        turn(1);reload(n=>n+1);
      }}/> :
      !watch.error && <Skeleton active/>}
    {rows && <div className="v15-columns hot-insights">
      <Insights name="本周热点话题" items={tags} empty="暂无可统计的本周视频话题"/>
      <Insights name="爆款 BGM" items={music} empty="本周数据未提供可核实的音乐信息"/>
    </div>}
    {snapshotId && focus && (source==="all"||source==="tts_api") &&
      <SnapshotDrill snapshotId={snapshotId} windowKey={params.get("window")??""}
        category={focus.by==="category"?focus.value:undefined} creator={focus.by==="creator"?focus.value:undefined} rows={rows}/>}
    <div className="v15-head hot-filters">
      <div className="v15-line">
        <h2>带货视频池</h2>
        <Segmented<SourceTab> value={source} onChange={changeSource}
          options={(Object.keys(sources) as SourceTab[]).map(value=>({value,label:sources[value]}))}/>
        {rows&&<span className="v15-muted">{countLabel}</span>}
      </div>
      <div className="v15-line">
        <Input.Search aria-label="筛选热点" key={by+(focus?.value??"")} defaultValue={focus?.value}
          placeholder={by==="category"?"筛选品类或查询词":"筛选达人"} style={{width:196}} allowClear onSearch={term=>change(term,false)}/>
        <Select aria-label="排序指标" value={filter.sort_by} style={{width:144}} disabled={top}
          options={options(sorts).map(i=>({...i,label:i.label+" 降序"}))}
          onChange={value=>{order(value);turn(1)}}/>
      </div>
    </div>
    {error && <Alert title={error} type="error" action={<Button onClick={()=>reload(tick+1)}>刷新</Button>}/>}
    {result&&<Alert type="success" title={result} closable={{onClose:()=>notify("")}}/>}
    {!rows ? !error&&<Skeleton active/> : !list.length ? <Empty description={top?"当前筛选中暂无本周新发布且有官方成交记录的视频":"暂无匹配热点"}/> :
      <section className="hot-list v15-panel v15-numbers">
        <div className="hot-row hot-heading">{["视频与达人","GMV","单量","播放","GPM","互动率","距发布","原片","AI 推荐制作形式"].map(t=><span key={t}>{t}</span>)}</div>
        {list.slice((page-1)*pageSize,page*pageSize).map((row,i)=>{
          const m=observation(row);
          const age=daysSince(row.published_at);
          const handle=row.creator?.trim().replace(/^@/,"");
          const followed=!!handle && watch.watched(handle);
          const job=jobs[row.id];
          const local=row.source_url.startsWith("https://local.invalid/");
          const asset=project.assets.find(v=>v.versionId===row.asset_version_id);
          const title=m?.video_title||m?.title||asset?.name||"视频参考 "+(m?.video_id||row.id.slice(0,8));
          const ready=row.asset_version_id||job?.status==="succeeded";
          const working=job&&!ended(job);
          const action=row.recommended_mode==="mix"?"混剪":"复刻";
          return <article className="hot-row" key={row.id}>
            <div className="hot-title">
              <strong title={title}>{top&&"#"+(i+1)+" "}{title}</strong>
              <div className="hot-author">
                <Tag>{sourceLabel(row)}</Tag>
                {handle && <span title={"@"+handle}>@{handle}</span>}
                {handle && writable && <Button type="link" size="small"
                  disabled={followed||!watch.list||watch.busy||collecting}
                  onClick={()=>watch.follow(handle)}>{followed?"已监控":"+ 盯住达人"}</Button>}
                {row.category && <span title={row.category}>{row.category}</span>}
              </div>
            </div>
            <strong>{money(row.gmv)}<small>{row.gmv!=null&&m?.currency}</small></strong>
            <span>{count(row.orders)}</span><span>{count(row.views)}</span>
            <span>{money(gpm(row))}</span>
            <span>{percent(row.er==null?null:String(row.er))}</span>
            <span className="hot-age" title={row.published_at??undefined}>
              {age===null?"—":age===0?"今天":age+" 天"}
              {age!=null && age<7 && <small>新起量</small>}
            </span>
            <div className="hot-download">
              {writable&&!local&&!ready && <Button loading={working||starting===row.id} disabled={!!starting}
                onClick={()=>download(row)}>{working?downloadLabel(job):"↓ TokFetch 下载原片"}</Button>}
              {ready ? <span className="hot-ready">✓ {job?.status==="succeeded"?downloadLabel(job):"已绑定原片"}</span> :
                job?.status==="failed" ? <small role="alert">{job.error || "下载失败"}</small> : !writable&&"待下载"}
            </div>
            <div className="hot-reason">
              <Link href={recommendation(row,job)} className="v15-link" aria-label={"推荐"+action+" · "+title}>{action} →</Link>
              <Tooltip title={row.recommended_reason}><small>{row.recommended_reason}</small></Tooltip>
            </div>
          </article>;
        })}
      </section>}
    <div className="v15-head">
      <span className="v15-muted">{top && "本周发布、有官方成交记录的视频按 GMV 取前十。"}
        成交指标仅来自 TTS 官方数据，按原币种展示。新起量指发布未满 7 天。未提供的指标显示为 —。</span>
      {list.length>pageSize&&<Pagination current={page} pageSize={pageSize} total={list.length} showSizeChanger={false} onChange={turn}/>}
    </div>
    <Drawer open={modal==="boards"} title="官方快照与视频榜单" size="82%" destroyOnHidden
      onClose={()=>{open(undefined);reload(tick+1)}}><Analytics/></Drawer>
    {writable && <Modal open={modal==="manual"} title="登记视频链接" okText="登记" cancelText="取消" okButtonProps={{disabled:!/^https?:\/\//i.test(link.trim())}}
      onCancel={()=>open(undefined)} onOk={async()=>{
        const item=await execute(()=>session.registerSource(pid,link.trim()));
        if(item){notify("已登记视频参考，同一链接自动去重。");input("");open(undefined);reload(tick+1)}
      }}><Input value={link} placeholder="输入视频链接" onChange={e=>input(e.target.value)}/></Modal>}
  </div>;
}

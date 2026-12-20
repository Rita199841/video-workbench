"use client";

import { Alert, App, Button, Checkbox, Input, Modal, Skeleton, Tabs } from "antd";
import { useSearchParams } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";
import { canEdit } from "../video-tools/host-adapter";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import type { Library } from "../titles/api";
import { PublishWizard } from "./PublishWizard";
import type { Attempt, Batch, Board, Device, Overview, Plan } from "./api";
import { DownloadError, ExportDialog, ReceiptDialog } from "./Handoff";
import { ConfirmPlan, PlanEditor, timeLabel } from "./PlanDialog";
import { ScheduleBoard, Status } from "./Board";
import { PublishedDialog, ReceiptInfo, Screenshot, SendDialog } from "./Delivery";
import { canPublish, compatiblePhones, inFlight, latestAttempts, monday, outputLabel, polling, ready } from "./schedule";
import "./publish.css";
import "./schedule.css";
import "./wizard.css";

type Action = { type:"write";previous?:Plan;candidateId?:string }
  | { type:"confirm"|"preview"|"detail";plan:Plan }
  | { type:"export"|"push";plans:Plan[] }
  | { type:"simulate"|"published"|"image";item:Attempt;plan:Plan };

export function PublishCenter() {
  const {project,session}=useVideoTools();
  const params=useSearchParams();
  const candidate=params.get("candidateId");
  const output=params.get("outputId");
  const planId=params.get("planId");
  const titles=useMemo(()=>session.titles(project.id),[session,project.id]);
  const [library,setLibrary]=useState<Library>();
  const [titleError,titleFail]=useState("");
  const [recent,setRecent]=useState<Plan[]>([]);
  const api=useMemo(()=>session.publishing(project.id),[session,project.id]);
  const editor=canEdit(project.role);
  const {message}=App.useApp();
  const [data,setData]=useState<Overview>();
  const [board,setBoard]=useState<Board>();
  const [tab,setTab]=useState(["batches","plans"].includes(params.get("tab")??"")?params.get("tab")!:"board");
  const [range,change]=useState(()=>({start:monday(Date.now()),days:7}));
  const [account,filter]=useState("");
  const [devices,setDevices]=useState<Device[]>([]);
  const [device,choose]=useState("");
  const [probing,probe]=useState(false);
  const [deviceError,deviceFail]=useState("");
  const [search,setSearch]=useState("");
  const [action,setAction]=useState<Action>();
  const [picked,pick]=useState<string[]>([]);
  const [busy,setBusy]=useState(false);
  const [error,fail]=useState("");
  const [refresh,setRefresh]=useState(0);
  const [syncing,setSyncing]=useState(false);
  const request=useRef<{signature:string;id:string}|null>(null);
  const opened=useRef<string|null>(null);
  const version=useRef(0);

  useEffect(()=>{
    const controller=new AbortController();
    if(!editor)return;
    deviceFail("");
    api.devices(false,controller.signal).then(rows=>{
      if(!controller.signal.aborted){setDevices(rows);choose(rows[0]?.key??"");}
    }).catch(e=>{if(!controller.signal.aborted)deviceFail(e.message);});
    return ()=>controller.abort();
  },[api,editor,refresh]);

  useEffect(()=>{
    const controller=new AbortController();
    const {signal}=controller;
    let timer:ReturnType<typeof setTimeout>|undefined;
    let running=false;
    async function read(syncTitles=true){
      if(running||signal.aborted)return;
      clearTimeout(timer);
      running=true;
      const revision=++version.current;
      try {
        if(editor&&syncTitles)setSyncing(true);
        const [center,calendar,titleResult]=await Promise.all([
          api.load(signal),
          api.board(range.start,range.days,signal),
          editor&&syncTitles?titles.load(signal).catch((e:unknown)=>
            e instanceof Error?e.message:"标题库加载失败，请重试。"):undefined,
        ]);
        if(signal.aborted||revision!==version.current)return;
        if(titleResult!==undefined){
          if(typeof titleResult==="string")titleFail(titleResult);
          else{setLibrary(titleResult);titleFail("");}
        }
        const renamed=<T extends {label:string},>(p:T)=>({...p,label:outputLabel(p.label)});
        const plans=center.plans.map(renamed);
        setData({...center,plans,sources:center.sources.map(renamed)});
        setBoard({...calendar,entries:calendar.entries.map(e=>({...e,plan:renamed(e.plan)}))});
        if(planId&&opened.current!==planId){
          opened.current=planId;
          const plan=plans.find(p=>p.id===planId);
          if(plan){
            setAction({type:"detail",plan});
            change({...range,start:monday(Date.parse(plan.scheduled_at))});
          }else fail("找不到此项目的发布计划。");
        }
        if(polling(center.batches,document.hidden))timer=setTimeout(()=>void read(false),3000);
      }catch(e){
        if(!signal.aborted)fail(e instanceof Error?e.message:"发布中心加载失败。");
      }finally{if(!signal.aborted)setSyncing(false);running=false;}
    }
    function visibility(){if(document.hidden)clearTimeout(timer);else void read();}
    void read();
    document.addEventListener("visibilitychange",visibility);
    return ()=>{controller.abort();clearTimeout(timer);document.removeEventListener("visibilitychange",visibility);};
  },[api,range,refresh,planId,editor,titles]);

  function open(next?:Action){
    if(next?.type==="push"){
      const phones=compatiblePhones(next.plans,devices);
      if(!phones.length){fail("请按同一账号与手机分批，核实渠道绑定。");return;}
      choose(phones[0].key);
    }
    setAction(next);
    request.current=null;
    fail("");
    if(!next&&planId){
      const url=new URL(location.href);
      url.searchParams.delete("planId");
      window.history.replaceState(null,"",url);
    }
  }
  function reload(){
    open();
    pick([]);
    setRefresh(n=>n+1);
  }
  function scheduled(plans:Plan[]){
    if(!plans.length)return;
    setRecent(plans.map(p=>({...p,label:outputLabel(p.label)})));
    change({...range,start:monday(Date.parse(plans[0].scheduled_at))});
    setTab("board");
    filter("");
    if(candidate||output){
      const url=new URL(location.href);
      url.searchParams.delete("candidateId");
      url.searchParams.delete("outputId");
      window.history.replaceState(null,"",url);
    }
    reload();
  }
  async function submit(payload:object,send:(key:string)=>Promise<string>){
    if(!editor||busy||!action)return;
    setBusy(true);fail("");
    try{
      const signature=JSON.stringify(payload);
      if(request.current?.signature!==signature)request.current={signature,id:crypto.randomUUID()};
      const result=await send(request.current.id);
      void message.success(result);
      if(action.type==="push"||action.type==="export"){
        setTab("batches");
        setRecent([]);
      }
      if(action.type==="write"&&"scheduled_at" in payload){
        const start=monday(Date.parse(String(payload.scheduled_at)));
        change({...range,start});
        filter("");
      }
      setSearch("");
      reload();
    }catch(e){
      if(e instanceof DownloadError){
        setTab("batches");reload();fail("交接已建立，请在原批次重新下载。"+e.message);
      }else fail(e instanceof Error?e.message:"操作结果未知，请刷新核对。");
    }finally{setBusy(false);}
  }
  async function check(){
    probe(true);deviceFail("");
    try{
      const rows=await api.devices(true);
      setDevices(rows);
      if(!rows.find(r=>r.key===device))choose(rows[0]?.key??"");
    }catch(e){deviceFail(e instanceof Error?e.message:"检测失败。");}
    finally{probe(false);}
  }
  async function download(batch:Batch){
    if(!editor||busy)return;
    setBusy(true);
    try{await api.download(batch);}
    catch(e){fail(e instanceof Error?e.message:"无法下载交接包。");}
    finally{setBusy(false);}
  }

  const plans=data?.plans??[];
  const batches=data?.batches??[];
  const live=plans.filter(p=>p.status!=="superseded");
  const byId=new Map(plans.map(p=>[p.id,p]));
  const attempts=latestAttempts(batches);
  const eligible=live.filter(p=>ready(p,attempts.get(p.id)));
  const selected=picked.flatMap(id=>eligible.filter(p=>p.id===id));
  const dialog={api,busy,error,cancel:()=>open(),submit};
  const current=action?.type==="detail"?byId.get(action.plan.id):undefined;
  const slot={devices:action?.type==="push"?compatiblePhones(action.plans,devices):[],selected:device,choose};
  const write=(candidateId?:string)=>open({type:"write",candidateId});

  function selectPlans(){
    return <div className="ps-eligible">{eligible.map(p=><Checkbox key={p.id} aria-label={"选择 "+p.account+" "+p.title} checked={selected.some(s=>s.id===p.id)}
        disabled={busy||(!picked.includes(p.id)&&selected.length>=10)}
        onChange={e=>pick(e.target.checked?[...picked,p.id]:picked.filter(id=>id!==p.id))}>
      <b>{p.account}</b><span>{timeLabel(p.scheduled_at)}</span><span>{p.title}</span>
    </Checkbox>)}</div>;
  }

  function controls(plan:Plan,item=attempts.get(plan.id),history=false){
    const source=data?.sources.find(s=>s.output_version_id===plan.output_version_id);
    const active=plan.status!=="superseded";
    return <div className="wb-group">
      {active&&plan.status!=="stale"&&<Button size="small" onClick={()=>open({type:"preview",plan})}>预览成片</Button>}
      {editor&&<>
        {!history&&source&&active&&!inFlight(item)&&item?.status!=="needs_review"&&
          <Button size="small" onClick={()=>open({type:"write",previous:plan,candidateId:source.candidate_id})}>修订计划</Button>}
        {plan.status==="draft"&&!plan.blockers.length&&
          <Button type="primary" size="small" onClick={()=>open({type:"confirm",plan})}>G3 确认</Button>}
        {!history&&ready(plan,item)&&<Button size="small" type="primary" disabled={!compatiblePhones([plan],devices).length}
          onClick={()=>open({type:"push",plans:[plan]})}>推送手机</Button>}
        {item&&canPublish(item)&&<Button type="primary" size="small" onClick={()=>open({type:"published",item,plan})}>确认已发</Button>}
        {item?.status==="needs_review"&&<Button size="small" onClick={()=>open({type:"simulate",item,plan})}>人工核实</Button>}
        {item?.status==="exported"&&<Button size="small" onClick={()=>open({type:"simulate",item,plan})}>模拟回执</Button>}
      </>}
    </div>;
  }

  function info(plan:Plan,item?:Attempt){
    return <div className="ps-details">
      <div className="wb-group"><b>{plan.channel_name&&plan.channel_name+" · "}{plan.account}</b><span>{timeLabel(plan.scheduled_at)}</span>
        <Status plan={plan} item={item}/><small>计划 v{plan.version} · {plan.label}</small>
      </div>
      <strong>{plan.title}</strong>
      <span className="pub-tags">{plan.hashtags.join(" ")}</span>
      {item&&<ReceiptInfo item={item} plan={plan} view={()=>open({type:"image",item,plan})}/>}
    </div>;
  }
  function planCard(plan:Plan){
    const item=attempts.get(plan.id);
    return <article key={plan.id} className="wb-panel ps-plan">
      {info(plan,item)}
      {controls(plan)}
      {!!plan.blockers.length&&<div className="ps-warning">{plan.blockers.join(" · ")}</div>}
      <details><summary>商品链接与版本记录 · {plan.root_id.slice(0,8)}</summary>
        <p>{plan.product_url}</p><p>计划 {plan.id} · 创建于 {timeLabel(plan.created_at)}</p>
        {plan.confirmed_at&&<p>G3 确认于 {timeLabel(plan.confirmed_at)}</p>}
        {plan.previous_id&&<p>上一版 {plan.previous_id}</p>}
        <p>成片 {plan.output_version_id} · 预选候选 {plan.candidate_id}</p>
        <p>视频 SHA-256 {plan.video_sha256}</p><p>文案 SHA-256 {plan.caption_sha256}</p>
      </details>
    </article>;
  }
  const matching=plans.filter(p=>[p.account,p.label,p.title,p.id,p.product_url].join(" ").toLowerCase().includes(search.trim().toLowerCase()));
  const history=matching.filter(p=>p.status==="superseded");
  const review=recent.map(p=>byId.get(p.id)??p);
  const reviewReady=review.filter(p=>ready(p,attempts.get(p.id)));
  const canSend=compatiblePhones(selected,devices).length>0;
  const refreshData=()=>setRefresh(n=>n+1);
  return <div className="v15-page ps-page">
    <div className="v15-head">
      <h1>发布</h1>
      <div className="wb-group"><span className="v15-muted">北京时间 UTC+08 · 公开发布由人工完成</span>
        <Button onClick={reload} disabled={busy}>刷新记录</Button>
      </div>
    </div>
    {error&&!action&&<Alert title={error} type="error" showIcon/>}
    {deviceError&&<Alert title={deviceError} type="warning"/>}
    {titleError&&<Alert title={titleError} type="error"/>}
    {data&&board?<>
      {editor&&(review.length?
        <section className="v15-panel pw-wizard">
          <div className="wb-row">
            <strong>发前核对与推送 · 本批 {review.length} 条</strong>
            <div className="wb-group">
              <Button onClick={()=>setRecent([])}>继续排期</Button>
              <Button type="primary" disabled={busy||!compatiblePhones(reviewReady.slice(0,10),devices).length}
                onClick={()=>open({type:"push",plans:reviewReady.slice(0,10)})}>
                串行推送至草稿箱 · {Math.min(reviewReady.length,10)} 条
              </Button>
            </div>
          </div>
          <small>逐条完成 G3，按排期顺序推送已核对项，每次最多 10 条。</small>
          <div className="pw-list">{review.map(p=><div key={p.id} className="pw-row pw-review">
            <div><b>{p.account}</b><br/><small>{timeLabel(p.scheduled_at)}</small></div>
            <div className="pw-title">{p.title}<span className="pw-tags">{p.hashtags.join(" ")}</span>
              {!!p.blockers.length&&<small className="ps-warning">{p.blockers.join(" · ")}</small>}
            </div>
            <Status plan={p} item={attempts.get(p.id)}/>{controls(p)}
          </div>)}</div>
        </section>:
        library&&!titleError?<PublishWizard key={candidate||output||"create"} api={api} library={library}
          sources={data.sources} devices={devices} candidateId={candidate} outputId={output}
          refresh={refreshData} syncing={syncing} scheduled={scheduled} probe={check} probing={probing}/>:!titleError&&<Skeleton active/>
      )}
      <div className="wb-row">
        <Tabs activeKey={tab} onChange={setTab} items={[
          {key:"board",label:"排期看板"},
          {key:"batches",label:"推送与回执"},
          {key:"plans",label:"计划与历史"},
        ]}/>
        <div className="wb-group pw-summary">
          <span>待 G3　<b>{live.filter(p=>p.status==="draft").length}</b></span>
          <span>已落草稿箱　<b>{live.filter(p=>attempts.get(p.id)?.status==="draft_saved").length}</b></span>
          <span>已确认发出　<b>{live.filter(p=>attempts.get(p.id)?.status==="confirmed_sent").length}</b></span>
        </div>
      </div>
      {tab==="board"&&<ScheduleBoard {...range} board={board} account={account} filter={filter}
        change={(start,days)=>change({start,days})} show={plan=>open({type:"detail",plan})}/>}
      {tab==="batches"&&<>
        {editor&&!!eligible.length&&<section className="v15-panel pw-wizard">
          <div className="wb-row">
            <strong>G3 已确认 · 已选 {selected.length} / 10</strong>
            <Button type="primary" disabled={busy||!canSend}
              onClick={()=>open({type:"push",plans:selected})}>串行推送至手机草稿箱</Button>
          </div>
          {selectPlans()}
          {!!selected.length&&!canSend&&<small className="ps-warning">请按同一账号、同一绑定手机分批，或核实渠道配置。</small>}
        </section>}
        {!batches.length&&<p className="ps-empty">暂无交接批次</p>}
        {batches.map(batch=><section className="wb-panel ps-plan" key={batch.id}>
          <div className="wb-row">
            <h2>批次 {batch.id.slice(0,8)} · {batch.items.length} 条</h2>
            <div className="wb-group"><small>{timeLabel(batch.created_at)}</small>
              {editor&&batch.items[0]?.delivery_channel==="offline_zip"&&<Button size="small" disabled={busy}
                onClick={()=>download(batch)}>再次下载 ZIP</Button>}
            </div>
          </div>
          {batch.items.map(item=>{
            const plan=byId.get(item.plan_id);
            return plan&&<article className="ps-batch-row" key={item.attempt_id}>
              <div className="ps-index">{item.row}</div>{info(plan,item)}
              {controls(plan,item,true)}
            </article>;
          })}
        </section>)}
      </>}
      {tab==="plans"&&<>
        <div className="wb-row"><Input className="ps-search" allowClear value={search} onChange={e=>setSearch(e.target.value)}
          placeholder="搜索账号、成片、标题、商品链接或计划 ID"/>
        </div>
        {matching.filter(p=>p.status!=="superseded").map(planCard)}
        {!matching.length&&<div className="ps-empty">暂无匹配计划</div>}
        {!!history.length&&<details className="wb-panel"><summary>历史版本 · {history.length} 条</summary>
          <div className="wb-stack">{history.map(planCard)}</div></details>}
      </>}
      {editor&&<details className="v15-panel pw-fallback">
        <summary>兜底导出 · 离线 ZIP</summary>
        <div className="wb-row">
          <span>未配置手机时可手动建单，完成 G3 后再导出。</span>
          <div className="wb-group">
            <Button disabled={busy||!data.sources.length} onClick={()=>write()}>手动新建离线计划</Button>
            <Button disabled={busy||!selected.length} onClick={()=>open({type:"export",plans:selected})}>
              导出离线 ZIP 包 · {selected.length} / 10
            </Button>
          </div>
        </div>
        {eligible.length?selectPlans():<small>尚无可导出的 G3 已确认计划，历史包可在「推送与回执」重新下载。</small>}
      </details>}
      {current&&<Modal open title="排期详情" onCancel={()=>open()} footer={null}>
        <div className="ps-details">
          {info(current,attempts.get(current.id))}
          {!!current.blockers.length&&<p className="ps-warning">{current.blockers.join(" · ")}</p>}
          {controls(current)}
          {error&&<Alert type="error" title={error}/>}
        </div>
      </Modal>}
      {editor&&action?.type==="write"&&<PlanEditor {...dialog} sources={data.sources} product={project.product}
        initial={action.candidateId} previous={action.previous}/>}
      {action?.type==="preview"&&<ConfirmPlan {...dialog} plan={action.plan} product={project.product} readOnly/>}
      {editor&&action?.type==="confirm"&&<ConfirmPlan {...dialog} plan={action.plan} product={project.product}/>}
      {editor&&action?.type==="export"&&<ExportDialog {...dialog} plans={action.plans}/>}
      {editor&&action?.type==="simulate"&&<ReceiptDialog {...dialog} item={action.item} plan={action.plan}/>}
      {editor&&action?.type==="push"&&<SendDialog {...dialog} {...slot} plans={action.plans}/>}
      {editor&&action?.type==="published"&&<PublishedDialog {...dialog} item={action.item} plan={action.plan}/>}
      {action?.type==="image"&&<Screenshot api={api} item={action.item} close={()=>open()}/>}
    </>:!error&&<Skeleton active/>}
  </div>;
}

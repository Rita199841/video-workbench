"use client";

import { Alert, App, Button, Checkbox, Input, Modal, Skeleton, Tabs } from "antd";
import { useSearchParams } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";
import { canEdit } from "../video-tools/host-adapter";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import type { Attempt, Batch, Board, Device, Overview, Plan } from "./api";
import { DownloadError, ExportDialog, ReceiptDialog } from "./Handoff";
import { ConfirmPlan, PlanEditor, timeLabel } from "./PlanDialog";
import { ScheduleBoard, Status } from "./Board";
import { PublishedDialog, ReceiptInfo, Screenshot, SendDialog, Slot } from "./Delivery";
import { canPublish, inFlight, latestAttempts, monday, polling, ready } from "./schedule";
import "./publish.css";
import "./schedule.css";

type Action = { type:"write";previous?:Plan;candidateId?:string }
  | { type:"confirm"|"preview"|"detail";plan:Plan }
  | { type:"export"|"push";plans:Plan[] }
  | { type:"simulate"|"published"|"image";item:Attempt;plan:Plan };

export function PublishCenter() {
  const {project,session}=useVideoTools();
  const candidate=useSearchParams().get("candidateId");
  const api=useMemo(()=>session.publishing(project.id),[session,project.id]);
  const editor=canEdit(project.role);
  const {message}=App.useApp();
  const [data,setData]=useState<Overview>();
  const [board,setBoard]=useState<Board>();
  const [tab,setTab]=useState("board");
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
  const request=useRef<{signature:string;id:string}|null>(null);
  const opened=useRef<string|null>(null);
  const version=useRef(0);

  useEffect(()=>{
    const controller=new AbortController();
    api.devices(false,controller.signal).then(rows=>{
      if(!controller.signal.aborted){setDevices(rows);choose(rows[0]?.key??"");}
    }).catch(e=>{if(!controller.signal.aborted)deviceFail(e.message);});
    return ()=>controller.abort();
  },[api]);

  useEffect(()=>{
    const controller=new AbortController();
    const {signal}=controller;
    let timer:ReturnType<typeof setTimeout>|undefined;
    let running=false;
    async function read(){
      if(running||signal.aborted)return;
      clearTimeout(timer);
      running=true;
      const revision=++version.current;
      try {
        const [center,calendar]=await Promise.all([api.load(signal),api.board(range.start,range.days,signal)]);
        if(signal.aborted||revision!==version.current)return;
        setData(center);
        setBoard(calendar);
        if(candidate&&editor&&opened.current!==candidate){
          opened.current=candidate;
          if(center.sources.some(s=>s.candidate_id===candidate))setAction({type:"write",candidateId:candidate});
          else fail("成片或预选标题已变化，请在标题库重新选择。");
        }
        if(polling(center.batches,document.hidden))timer=setTimeout(read,3000);
      }catch(e){
        if(!signal.aborted)fail(e instanceof Error?e.message:"发布中心加载失败。");
      }finally{running=false;}
    }
    function visibility(){if(document.hidden)clearTimeout(timer);else void read();}
    void read();
    document.addEventListener("visibilitychange",visibility);
    return ()=>{controller.abort();clearTimeout(timer);document.removeEventListener("visibilitychange",visibility);};
  },[api,range,refresh,candidate,editor]);

  function open(next?:Action){
    setAction(next);
    request.current=null;
    fail("");
    if(!next&&candidate){
      const url=new URL(location.href);
      url.searchParams.delete("candidateId");
      window.history.replaceState(null,"",url);
    }
  }
  function reload(){
    open();
    pick([]);
    setRefresh(n=>n+1);
  }
  async function submit(payload:object,send:(key:string)=>Promise<string>){
    if(!editor||busy||!action)return;
    setBusy(true);fail("");
    try{
      const signature=JSON.stringify(payload);
      if(request.current?.signature!==signature)request.current={signature,id:crypto.randomUUID()};
      const result=await send(request.current.id);
      void message.success(result);
      if(action.type==="push"||action.type==="export")setTab("batches");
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
  const slot={devices,selected:device,choose};
  const write=(candidateId?:string)=>open({type:"write",candidateId});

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
        {!history&&ready(plan,item)&&<Button size="small" type="primary" disabled={!devices.length}
          onClick={()=>open({type:"push",plans:[plan]})}>推送手机</Button>}
        {item&&canPublish(item)&&<Button type="primary" size="small" onClick={()=>open({type:"published",item,plan})}>确认已发</Button>}
        {item?.status==="needs_review"&&<Button size="small" onClick={()=>open({type:"simulate",item,plan})}>人工核实</Button>}
        {item?.status==="exported"&&<Button size="small" onClick={()=>open({type:"simulate",item,plan})}>模拟回执</Button>}
      </>}
    </div>;
  }

  function info(plan:Plan,item?:Attempt){
    return <div className="ps-details">
      <div className="wb-group"><b>{plan.account}</b><span>{timeLabel(plan.scheduled_at)}</span>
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
  return <div className="wb-body ps-page">
    <div className="wb-row">
      <div><p className="wb-kicker">{project.name} · 北京时间 UTC+08</p><h1>发布中心</h1></div>
      <div className="wb-group"><small>排期提醒 · 手机存稿 · 人工发布回执</small>
        <Button onClick={reload} disabled={busy}>刷新记录</Button>
      </div>
    </div>
    <Tabs activeKey={tab} onChange={setTab} items={[
      {key:"board",label:"排期看板"},
      {key:"batches",label:"手机推送 & 交接批次"},
      {key:"plans",label:"全部计划与历史版本"},
    ]}/>
    {error&&!action&&<Alert title={error} type="error" showIcon/>}
    {deviceError&&<Alert title={deviceError} type="warning"/>}
    {data&&board?<>
      {tab==="board"&&<ScheduleBoard {...range} board={board} editor={editor} busy={busy} account={account} filter={filter}
        change={(start,days)=>change({start,days})} show={plan=>open({type:"detail",plan})} write={write}/>}
      {tab==="batches"&&<>
        <section className="wb-panel ps-plan">
          <div className="wb-row">
            <div className="wb-group"><b>DraftPilot</b><Slot {...slot} busy={busy||probing}/>
              <Button onClick={check} loading={probing}>检测连通性</Button>
            </div>
            <small>仅存入草稿箱，公开发布须人工核实。</small>
          </div>
          {editor&&<>
            <div className="wb-row"><strong>G3 已确认 · 已选 {selected.length} / 10</strong>
              <div className="wb-group">
                <Button disabled={busy||!selected.length} onClick={()=>open({type:"export",plans:selected})}>导出离线 ZIP 包</Button>
                <Button type="primary" disabled={busy||!selected.length||!device}
                  onClick={()=>open({type:"push",plans:selected})}>一键推送到手机草稿箱</Button>
              </div>
            </div>
            <div className="ps-eligible">{eligible.map(p=><label key={p.id}>
              <Checkbox aria-label={"选择 "+p.account+" "+p.title} checked={picked.includes(p.id)}
                disabled={busy||(!picked.includes(p.id)&&selected.length>=10)}
                onChange={e=>pick(e.target.checked?[...picked,p.id]:picked.filter(id=>id!==p.id))}/>
              <b>{p.account}</b><span>{timeLabel(p.scheduled_at)}</span><span>{p.title}</span>
            </label>)}</div>
            {!eligible.length&&<small>没有可交接的计划。请先完成 G3，或查看已有批次。</small>}
          </>}
        </section>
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
          {editor&&<Button type="primary" onClick={()=>write()}>新建计划</Button>}
        </div>
        {matching.filter(p=>p.status!=="superseded").map(planCard)}
        {!matching.length&&<div className="ps-empty">暂无匹配计划</div>}
        {!!history.length&&<details className="wb-panel"><summary>历史版本 · {history.length} 条</summary>
          <div className="wb-stack">{history.map(planCard)}</div></details>}
      </>}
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

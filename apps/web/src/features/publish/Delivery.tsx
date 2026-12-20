import { Alert, Button, Input, Modal, Select, Spin } from "antd";
import { useEffect, useState } from "react";
import type { Attempt, Device, Plan, PublishApi } from "./api";
import { Dialog, timeLabel, type DialogProps } from "./PlanDialog";
import { proofValid } from "./schedule";
import { Status } from "./Board";

export function Slot({devices,selected,choose,busy}:{
  devices:Device[];selected:string;choose:(v:string)=>void;busy:boolean;
}) {
  const current=devices.find(d=>d.key===selected);
  return <div className="wb-group">
    <Select aria-label="手机渠道" disabled={busy} value={current?.key} className="ps-device"
      placeholder="未配置手机渠道" onChange={choose}
      options={devices.map(d=>({label:d.label+" · "+(d.account_handle||"未绑定账号"),value:d.key}))}/>
    <span className="ps-tag" data-status={current?.online===false?"failed":current?.online?"confirmed":"idle"}>
      {!current?"未配置":current.online===null?"未检测":current.online?"在线":"离线"}
    </span>
  </div>;
}

export function SendDialog({plans,devices,selected,choose,...dialog}: DialogProps & {
  plans:Plan[];devices:Device[];selected:string;choose:(v:string)=>void;
}) {
  const ids=plans.map(p=>p.id);
  const phone=devices.find(d=>d.key===selected);
  function send(){
    dialog.submit({device_key:selected,plan_ids:ids},async key=>{
      await dialog.api.push(key,selected,ids);
      return "已交给草稿队列，请等待手机回执。";
    });
  }
  return <Dialog {...dialog} title="确认推送至手机草稿箱" ok="确认推送" save={send}
    ready={!!phone&&!!ids.length&&ids.length<=10}>
    {plans.some(p=>p.device_key)?
      <strong>{phone?.label} · {phone?.account_handle} {phone?.channel_name}</strong>:
      <Slot devices={devices} selected={selected} choose={choose} busy={dialog.busy}/>}
    <Alert type="warning" title="请核对手机当前登录账号。按列表顺序立即存草稿，不自动公开发布。"/>
    {plans.map((p,i)=><div className="vt-box" key={p.id}><b>{i+1} · {p.account} · {p.label}</b>
      <span>{p.title}</span><small>{timeLabel(p.scheduled_at)} · 计划 v{p.version}</small></div>)}
    <p>结果未知时该设备暂停后续交接，请先在手机端核实。</p>
  </Dialog>;
}

export function PublishedDialog({item,plan,...dialog}:DialogProps & {item:Attempt;plan:Plan}) {
  const [url,setUrl]=useState("");
  const [video,setVideo]=useState("");
  const [note,setNote]=useState("");
  const valid=proofValid(url.trim());
  function save() {
    const proof={published_url:url.trim()||undefined,platform_video_id:video.trim()||undefined,note:note.trim()||undefined};
    dialog.submit({attempt:item.attempt_id,proof},async key=>{
      await dialog.api.published(key,item.attempt_id,proof);
      return "已记录人工发布回执。";
    });
  }
  return <Dialog {...dialog} title="确认已公开发布" ok="登记已发布" save={save} ready={valid}>
    <b>{item.account} · {plan.title}</b>
    <p>请先核实作品已公开。本操作只登记人工回执和确认时间。</p>
    <label>作品链接（可选）<Input type="url" aria-label="作品链接" value={url} placeholder="https://" maxLength={2048} onChange={e=>setUrl(e.target.value)}/></label>
    {!valid&&<span className="vt-danger">请填写不含凭据的 HTTPS 链接。</span>}
    <label>平台视频 ID（可选）<Input aria-label="平台视频 ID" value={video} maxLength={128} onChange={e=>setVideo(e.target.value)}/></label>
    <label>备注（可选）<Input.TextArea aria-label="发布备注" value={note} maxLength={500} onChange={e=>setNote(e.target.value)}/></label>
  </Dialog>;
}

export function Screenshot({api,item,close}:{api:PublishApi;item:Attempt;close:()=>void}) {
  const [url,setUrl]=useState("");
  const [error,setError]=useState("");
  useEffect(()=>{
    const controller=new AbortController();
    let link="";
    api.screenshot(item.attempt_id,controller.signal).then(blob=>{
      if(!controller.signal.aborted){link=URL.createObjectURL(blob);setUrl(link);}
    }).catch(()=>{if(!controller.signal.aborted)setError("报错截图未找到或读取失败。");});
    return ()=>{controller.abort();if(link)URL.revokeObjectURL(link);};
  },[api,item]);
  return <Modal title={"报错截图 · "+item.device_key} open centered onCancel={close} footer={null}>
    {error?<Alert type="error" title={error}/>:url?<img className="ps-shot" src={url} alt="手机任务报错截图"/>:<Spin/>}
  </Modal>;
}

export function ReceiptInfo({item,plan,view}:{item:Attempt;plan:Plan;view:()=>void}) {
  const mobile=item.delivery_channel==="draftpilot";
  const labels={success:"草稿已保存",failed:"执行失败",timeout:"结果未知",confirmed_sent:"人工确认已发",retry_allowed:"核实未发"};
  return <div className="ps-record">
    <div className="wb-group">
      <b>① {mobile?"手机草稿":"离线交接"}</b>
      {mobile?<><span>{item.device_key}</span>
        <span>{item.job_status==="success"?"已存草稿":item.job_status==="failed"?"失败":item.job_status==="needs_review"?"结果未知":item.job_status==="running"?"推送中":"排队中"}</span>
        <span>实际 {item.actual_duration===null?"—":item.actual_duration+" 秒"} / 预期 {item.expected_duration??"—"} 秒</span></>:<span>已导出 ZIP</span>}
      {item.has_screenshot&&<Button size="small" onClick={view}>查看报错截图</Button>}
    </div>
    {mobile&&item.job_status!=="success"&&item.receipts[0]&&<span className="ps-warning">{item.receipts[0].reason}</span>}
    <div className="wb-group">
      <b>② 公开发布</b>
      {item.status==="confirmed_sent"?<>
        <Status plan={plan} item={item}/>
        {item.published_at&&<span>{timeLabel(item.published_at)}</span>}
        {item.published_url&&<a className="wb-accent" href={item.published_url} target="_blank" rel="noreferrer">查看作品 ↗</a>}
        {item.platform_video_id&&<span>ID {item.platform_video_id}</span>}
      </>:<span>{item.status==="needs_review"?"请先核实手机结果，禁止重复操作":"尚未确认"}</span>}
    </div>
    <details><summary>交接记录 · {item.attempt_id.slice(0,8)}</summary>
      {item.job_id&&<p>手机任务 {item.job_id}</p>}
      <p>视频 SHA-256 {item.video_sha256}</p><p>文案 SHA-256 {item.caption_sha256}</p>
      {item.receipts.map(r=><p key={r.id}>{timeLabel(r.created_at)} · {mobile?labels[r.outcome]:r.outcome} · {r.reason}</p>)}
    </details>
  </div>;
}

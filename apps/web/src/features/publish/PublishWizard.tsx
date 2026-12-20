import { Alert, App, Button, Input, InputNumber } from "antd";
import { useMemo, useRef, useState } from "react";
import type { Library } from "../titles/api";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import type { Device, Plan, PublishApi, Source } from "./api";
import { PairPicker } from "./PairPicker";
import { batchSchedule, localInput, matchPairs, schedule, secureLink, type Pair } from "./schedule";

type Props = {
  api:PublishApi;
  sources:Source[];
  devices:Device[];
  library:Library;
  candidateId:string|null;
  outputId:string|null;
  refresh:()=>void;
  scheduled:(plans:Plan[])=>void;
  probe:()=>void;
  probing:boolean;
  syncing:boolean;
};

const steps=["选成片与标题","选渠道","发前核对与推送"];

export function PublishWizard({api,sources,devices,library,candidateId,outputId,refresh,scheduled,probe,probing,syncing}:Props){
  const {project,session}=useVideoTools();
  const titles=useMemo(()=>session.titles(project.id),[project.id,session]);
  const {message}=App.useApp();
  const [step,setStep]=useState(0);
  const [pairs,setPairs]=useState<Pair[]>(()=>{
    const source=sources.find(s=>candidateId?s.candidate_id===candidateId:s.output_version_id===outputId);
    if(source)return [{outputId:source.output_version_id,candidateId:source.candidate_id}];
    if(!candidateId&&outputId&&library.outputs.some(o=>o.output_version_id===outputId&&!o.historical))
      return [{outputId}];
    return [];
  });
  const [device,select]=useState("");
  const [time,setTime]=useState("");
  const [minutes,interval]=useState<number|null>(120);
  const [link,setLink]=useState("");
  const [busy,setBusy]=useState(false);
  const [error,fail]=useState("");
  const request=useRef<{signature:string;id:string}|null>(null);
  const channel=devices.find(d=>d.key===device&&d.account_handle);
  const matched=matchPairs(pairs,sources).flatMap(s=>s?[s]:[]);
  const paired=!!pairs.length&&matched.length===pairs.length;
  const draft=batchSchedule(pairs,sources,channel,time,minutes,link);
  const validTime=schedule(time);
  const validMinutes=!!minutes&&Number.isInteger(minutes)&&minutes>=1&&minutes<=1440;
  function go(index:number){setStep(index);fail("");}
  async function save(){
    if(busy||syncing)return;
    const body=batchSchedule(pairs,sources,channel,time,minutes,link);
    if(!body){fail("请检查配对、手机绑定、商品链接与排期是否有效。");return;}
    const signature=JSON.stringify(body);
    if(request.current?.signature!==signature)request.current={signature,id:crypto.randomUUID()};
    setBusy(true);
    fail("");
    try{
      const plans=await api.schedule(request.current.id,body);
      request.current=null;
      setPairs([]);
      select("");
      setTime("");
      setLink("");
      go(0);
      scheduled(plans);
      void message.success("已排期 "+plans.length+" 条，请逐条核对 G3。");
    }catch(e){fail(e instanceof Error?e.message:"结果未知，请先刷新核对计划。");}
    finally{setBusy(false);}
  }
  return <section className="v15-panel pw-wizard" aria-label="批量排期">
    <div className="pw-steps">
      {steps.map((label,i)=><button key={label} type="button" aria-current={step===i?"step":undefined}
        disabled={busy||(i>0&&!paired)||(i===2&&!channel)} onClick={()=>go(i)}>
        <span>{step>i?"✓":i+1}</span>{label}
      </button>)}
    </div>
    {step===0&&<>
      {candidateId&&!sources.some(s=>s.candidate_id===candidateId)&&
        <Alert type="warning" title="原成片或预选标题已变化，请重新配对。"/>}
      <PairPicker project={project} library={library} api={titles} sources={sources} pairs={pairs}
        update={setPairs} refresh={refresh}/>
    </>}
    {step===1&&<>
      <div className="wb-row">
        <div><strong>手机渠道</strong>　<span className="v15-muted">每台手机绑定一个账号，推送前请核实登录状态。</span></div>
        <Button size="small" loading={probing} onClick={probe}>检测连通性</Button>
      </div>
      <div className="pw-devices" role="group" aria-label="手机渠道">
        {devices.map(d=><button type="button" key={d.key} disabled={!d.account_handle}
          aria-pressed={channel?.key===d.key} onClick={()=>select(d.key)}>
          <span className="wb-row"><b>{d.label}</b>
            <span className="ps-tag" data-status={d.online===false?"failed":d.online?"confirmed":"idle"}>
              {d.online===null?"未检测":d.online?"在线":"离线"}
            </span>
          </span>
          <strong>{d.account_handle||"未绑定账号"}</strong>
          <span className="v15-muted">{[d.channel_name,d.platform].filter(Boolean).join(" · ")||"DraftPilot"}</span>
        </button>)}
      </div>
      {!devices.some(d=>d.account_handle)&&
        <Alert type="warning" title="尚无绑定账号的手机。请管理员配置渠道，或在页面底部使用「兜底导出」。"/>}
    </>}
    {step===2&&<>
      <div className="wb-row">
        <strong>{channel?.label} · {channel?.account_handle}</strong>
        <span className="v15-muted">创建计划后逐条核对 G3，再手动推送至草稿箱。</span>
      </div>
      <div className="pw-fields">
        <label>起始排期 · 北京时间
          <Input aria-label="起始排期" type="datetime-local" value={time} disabled={busy} onChange={e=>setTime(e.target.value)}/>
          {time&&!validTime&&<small className="ps-warning">请选择未来时间。</small>}
        </label>
        <label>批次间隔（分钟）
          <InputNumber aria-label="批次间隔" min={1} max={1440} value={minutes} disabled={busy} onChange={interval}/>
          {!validMinutes&&<small className="ps-warning">请填 1 至 1440 的整数。</small>}
        </label>
        <label>商品链接
          <Input aria-label="商品链接" type="url" placeholder="https://" maxLength={2048} value={link} disabled={busy}
            onChange={e=>setLink(e.target.value)}/>
          {!!link&&!secureLink(link.trim())&&<small className="ps-warning">请填不含凭据的 HTTPS 链接。</small>}
        </label>
      </div>
      {matched.length>1&&validMinutes&&(minutes??0)<120&&
        <span className="ps-warning">同一账号间隔不足 2 小时，看板将标记排期冲突。</span>}
      <div className="pw-list">{matched.map((s,i)=><div className="pw-row pw-preview" key={s.candidate_id}>
        <b>{i+1} · {s.label}</b>
        <div className="pw-title">{s.title}<span className="pw-tags">{s.hashtags.join(" ")}</span></div>
        <time>{validTime&&validMinutes?localInput(new Date(Date.parse(validTime)+i*(minutes??0)*60000)).replace("T"," "):"待填写"}</time>
      </div>)}</div>
    </>}
    {step>0&&!paired&&<Alert type="warning" title="配对已变化，请返回第一步重新核对。"/>}
    {step===2&&!channel&&<Alert type="warning" title="手机渠道已变化，请返回第二步重新选择。"/>}
    {error&&<Alert type="error" title={error} showIcon/>}
    <div className="wb-row pw-footer">
      <div aria-live="polite">已选成片 <b>{pairs.length}</b>　已选标题 <b>{matched.length}</b>　<span className="v15-muted">每批最多 30 条</span></div>
      <div className="wb-group">
        {step>0&&<Button disabled={busy} onClick={()=>go(step-1)}>上一步</Button>}
        {step<2?<Button type="primary" disabled={syncing||!paired||(step===1&&(!channel||probing))}
          onClick={()=>go(step+1)}>下一步 · {steps[step+1]}</Button>:
          <Button type="primary" disabled={!draft||syncing} loading={busy} onClick={save}>生成批量排期</Button>}
      </div>
    </div>
  </section>;
}

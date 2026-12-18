"use client";

import { Alert, Button, Checkbox, Input, Modal, Select } from "antd";
import { useEffect, useMemo, useRef, useState } from "react";
import { authorizedAssets } from "../video-tools/host-adapter";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import type { RenderEdit, RenderReview, ReviewEvent, Soundtrack, StoryRun } from "../video-tools/live-host";
import { CutEditor } from "./CutEditor";
import { EditPreview, PositionControls } from "./EditPreview";
import { SoundtrackFields } from "./SoundtrackFields";
import { boundaries, canAdopt, editPayload, numberLabel, type StoryShot } from "./timeline";
import { useTimelineHistory } from "./useTimelineHistory";
import "./edit-timeline.css";

type Props = {
  review: RenderReview; story: StoryRun;
  comment: ReviewEvent & {shot_number:number};
  canRevise: boolean; original: string;
  selectRun: (id:string)=>void; close: ()=>void;
};

function useClip(render:string, version:string, picture?:string, digest?:string) {
  const {session}=useVideoTools();
  const key=picture ?? version;
  const [state, set]=useState<{key:string; url:string; error:boolean}>();
  useEffect(()=>{
    let url="";
    const controller=new AbortController();
    const source=picture && digest ? session.picture(render,picture,digest,controller.signal) :
      session.fetchVideo(version);
    source.then(blob=>{
      if(!controller.signal.aborted) {
        url=URL.createObjectURL(blob);
        set({key,url,error:false});
      }
    }).catch(()=>{if(!controller.signal.aborted) set({key,url:"",error:true});});
    return ()=>{controller.abort();if(url)URL.revokeObjectURL(url);};
  },[session,render,version,picture,digest,key]);
  return state?.key===key ? state : {url:"",error:false};
}

function Compare({draft, target, onViewed}: {draft:RenderEdit; target:number; onViewed:(id:string)=>void}) {
  const {id,render_id,payload,sample}=draft;
  const before=useClip(render_id,payload.asset_version_id);
  const after=useClip(render_id,payload.asset_version_id,id,sample!.sha256);
  const original=useRef<HTMLVideoElement>(null);
  if (before.error || after.error) return <Alert type="error" title="样片或原素材校验失败，请重新生成。"/>;
  return <div className="p5-compare">
    <div><b>镜头 {numberLabel(target)} · 授权原片</b>
      <video muted playsInline ref={original} src={before.url||undefined} /></div>
    <div><b>本地修复样片 · 静音</b>
      <video muted playsInline controls src={after.url||undefined}
        onPlay={e=>{const v=original.current;if(v){v.currentTime=e.currentTarget.currentTime;void v.play().catch(()=>{});}}}
        onPause={()=>original.current?.pause()}
        onSeeked={e=>{if(original.current)original.current.currentTime=e.currentTarget.currentTime;}}
        onEnded={()=>{original.current?.pause(); if(original.current?.readyState)onViewed(id);}}/></div>
  </div>;
}

const status={queued:"等待样片",running:"生成样片中",ready:"可复核",failed:"样片失败"};
const actions=["推近","特写","暖色","冷色","提亮","压暗"];

export function TimelineEditor({review,story,comment,canRevise,original,selectRun,close}:Props) {
  const {project,session}=useVideoTools();
  const run=review.render;
  const target=comment.shot_number-1;
  const voiced=run.audio_mode==="voiced";
  const clips=authorizedAssets(project).filter(x=>story.asset_version_ids.includes(x.versionId));
  const source=useMemo(()=>review.shots.map((s,i)=>({
    ...story.latest!.shots[i],subtitle:s.subtitle,voiceover:s.voiceover,
    duration_ms:s.duration_ms,asset_version_id:s.asset_version_id,caption_style:s.caption_style??undefined,
  })),[review,story]);
  const storageKey=[session.username,project.id,run.output_version_id,comment.id].join(":");
  const history=useTimelineHistory(storageKey,run.id,source);
  const shots=history.shots;
  const marks=boundaries(shots);
  const [time,seek]=useState(comment.at_ms??0);
  const [playing,play]=useState(false);
  const [asset,setAsset]=useState(source[target].asset_version_id);
  const [picture,repair]=useState("");
  const [records,list]=useState<RenderEdit[]>([]);
  const [page,setPage]=useState(0);
  const [refresh,reload]=useState(0);
  const [chosen,choose]=useState("");
  const [reviewing,reviewDraft]=useState<RenderEdit>();
  const [viewed,view]=useState("");
  const [accepted,accept]=useState("");
  const [saving,save]=useState(false);
  const [error,fail]=useState("");
  const [showOriginal,toggle]=useState(false);
  const request=useRef({signature:"",key:""});
  const total=marks.at(-1)!;
  const index=Math.max(0,Math.min(shots.length-1,marks.findLastIndex(x=>x<=time)));
  const shot=shots[index];
  const mediaId=index===target?asset:shot.asset_version_id;
  const inherited=review.shots[index];
  const prior=mediaId===inherited.asset_version_id ? inherited.picture_id : null;
  const clip=useClip(run.id,mediaId,prior??undefined,inherited.picture_sha256??undefined);
  const editable=!saving&&(!voiced||index===target);
  const matching=records.filter(d=>d.comment_id===comment.id);
  const selected=matching.find(d=>d.id===chosen);
  function pause(){play(false);}
  function locate(i:number){pause();seek(marks[i]);}
  function changed(){choose("");view("");accept("");fail("");}
  function patch(value:Partial<StoryShot>, group?:string){changed();history.patch(index,value,group);}
  function requestId(data:unknown){
    const signature=JSON.stringify(data);
    if(signature!==request.current.signature)request.current={signature,key:crypto.randomUUID()};
    return request.current.key;
  }
  useEffect(()=>{
    if(!playing)return;
    const start=performance.now();
    let frame=0;
    function tick(now:number){
      const next=Math.round(time+now-start);
      seek(Math.min(total-1,next));
      if(next>=total)play(false);
      else frame=requestAnimationFrame(tick);
    }
    frame=requestAnimationFrame(tick);
    return ()=>cancelAnimationFrame(frame);
  },[playing,total]);

  useEffect(()=>{
    const task=new AbortController();
    let timer:number;
    async function read(){
      try {
        const data=await session.renderEdits(run.id,page*20,task.signal);
        if(task.signal.aborted)return;
        if(data.some(d=>d.render_id!==run.id||d.output_version_id!==run.output_version_id))throw Error("草稿版本不匹配");
        list(data);
        if(data.some(d=>d.status==="queued"||d.status==="running"))timer=window.setTimeout(read,1800);
      } catch(e){if(!task.signal.aborted)fail((e as Error).message);}
    }
    void read();
    return ()=>{task.abort();window.clearTimeout(timer);};
  },[session,run.id,run.output_version_id,page,refresh]);

  function restore(d:RenderEdit){
    changed();choose(d.id);pause();
    const next=source.map((s,i)=>({...s,...d.payload.shots[i],caption_style:d.payload.shots[i].caption_style??undefined}));
    history.change(next);seek(boundaries(next)[target]);
    setAsset(d.payload.asset_version_id);repair(d.payload.picture??"");
  }
  async function persist(){
    if(saving)return;
    const plan=editPayload(shots,asset,picture);
    save(true);pause();fail("");
    try {
      const d=await session.saveEdit(run.id,{...plan,request_key:requestId(plan),comment_id:comment.id,output_version_id:run.output_version_id!});
      if(d.render_id!==run.id||d.comment_id!==comment.id||d.output_version_id!==run.output_version_id)throw Error("草稿归属异常。");
      request.current.signature="";
      setPage(0);list(prev=>[d,...prev.filter(r=>r.id!==d.id)]);restore(d);reload(n=>n+1);
    } catch(e){fail((e as Error).message);}
    finally{save(false);}
  }
  async function submit(soundtrack?:Soundtrack){
    if(!reviewing||saving||!canRevise||!canAdopt(reviewing,viewed,accepted))return;
    save(true);fail("");
    try{
      const child=await session.confirmEdit(run.id,reviewing.id,{request_key:requestId([reviewing.id,soundtrack]),
        confirmed:true,output_version_id:run.output_version_id!,sample_sha256:reviewing.sample?.sha256,soundtrack});
      if(child.parent_render_id!==run.id||child.project_id!==project.id||child.root_delivery_task_id!==run.root_delivery_task_id)
        throw Error("返修版本不匹配。");
      selectRun(child.id);
    }catch(e){fail((e as Error).message);}
    finally{save(false);}
  }
  const allowed=canAdopt(selected,viewed,accepted);
  const invalid=shots.findIndex((s,i)=>!s.subtitle.trim()||!clips.some(a=>
    a.versionId===(i===target?asset:s.asset_version_id)&&Math.round(a.durationSec*1000)>=s.duration_ms));

  return <Modal title={"时间线编辑与画面修复 · 成片 v"+run.delivery_version} open centered width={1110}
    footer={null} onCancel={close} closable={!saving} keyboard={!saving} mask={{closable:!saving}}>
    <div className="p5">
      <div className="p5-tools"><b>批注镜头 {numberLabel(target)}</b><span>{comment.message}</span>
        <Button size="small" disabled={!history.undo||saving} onClick={()=>{pause();changed();history.step(true);}}>撤销</Button>
        <Button size="small" disabled={!history.redo||saving} onClick={()=>{pause();changed();history.step(false);}}>重做</Button>
        <Button size="small" disabled={saving} onClick={()=>{changed();history.change(source);setAsset(source[target].asset_version_id);repair("");locate(target);}}>恢复原版</Button>
      </div>
      <div className="p5-layout">
        <aside>
          <strong>分镜 · {shots.length} 镜</strong>
          {shots.map((s,i)=><button type="button" key={i} aria-pressed={index===i} onClick={()=>locate(i)}>
            <span>{numberLabel(i)}　{(marks[i]/1000).toFixed(2)} s {i===target?" · 批注":""}</span>
            <b>{s.subtitle||"待补字幕"}</b>
          </button>)}
        </aside>
        <section className="p5-stage">
          <div className="p5-tools"><Button size="small" onClick={()=>{pause();toggle(!showOriginal);}}>
            {showOriginal?"返回编辑预览":"查看原成片"}</Button>
            <small>{showOriginal?"已退回原版":"静音预览 · 点击改字，拖动定位"}</small></div>
          <div className="p5-canvas">
            {showOriginal ? <video controls playsInline src={original}/> :
            <EditPreview index={index} shot={shot} patch={patch} editable={editable} pause={pause} inspect={pause}
              clips={{[mediaId]:clip}} version={mediaId} time={time-marks[index]} playing={playing}
              toggle={()=>play(!playing)}/>}
          </div>
          {!showOriginal&&<div className="p5-tools"><Button size="small" onClick={()=>{if(time>=total-1)seek(0); play(!playing);}}>{playing?"暂停":"播放"}</Button>
            <input type="range" aria-label="编辑预览进度" min={0} max={total-1} value={time}
              onChange={e=>{pause();seek(+e.target.value);}}/>
            <small>{(time/1000).toFixed(2)} / {total/1000}s</small></div>}
        </section>
        <section className="p5-form">
          <b>镜头 {numberLabel(index)} · 字幕</b>
          <Input.TextArea aria-label="编辑字幕" rows={2} maxLength={128} value={shot.subtitle} disabled={!editable}
            onChange={e=>patch({subtitle:e.target.value.replace(/[\r\n]+/g," ")},"text"+index)}/>
          <PositionControls shot={shot} index={index} patch={patch} pause={pause} editable={editable}/>
          <strong>镜头 {numberLabel(target)} · 画面修复</strong>
          <Select aria-label="批注镜头底片" value={asset} disabled={saving}
            options={clips.map(c=>({label:c.name,value:c.versionId}))}
            onChange={id=>{changed();setAsset(id);locate(target);}}/>
          <div className="p5-tools">{actions.map(a=><Button size="small" key={a} disabled={saving}
            onClick={()=>{changed();locate(target);repair(picture?picture+"、"+a:a);}}>{a}</Button>)}</div>
          <Input aria-label="修复指令" value={picture} allowClear maxLength={128} disabled={saving}
            onChange={e=>{changed();repair(e.target.value);}} placeholder="例如 推近、暖色。留空仅编辑时间线"/>
          <small>从授权原片生成独立样片。无法识别主体时居中取景，原片与旧版保留。</small>
          <div className="p5-tools"><b>本条批注的草稿</b>
            {!!page&&<Button size="small" onClick={()=>setPage(page-1)}>上一页</Button>}
            {records.length===20&&<Button size="small" onClick={()=>setPage(page+1)}>下一页</Button>}</div>
          <Select aria-label="切换返修草稿" placeholder="选择已保存的草稿" disabled={saving} value={selected?.id}
            options={matching.map(r=>({label:new Date(r.created_at).toLocaleTimeString()+" · "+status[r.status]+" · "+r.id.slice(0,6),value:r.id}))}
            onChange={id=>restore(matching.find(d=>d.id===id)!)}/>
          {selected&&<span role="status">{selected.sample?.summary??status[selected.status]}</span>}
        </section>
      </div>
      {voiced?<small>有声版只允许调整批注镜头，切点保持锁定。提交时需重新核实音轨和词表。</small>:
        <CutEditor externalHistory shots={shots} disabled={saving} locate={locate} edit={s=>{pause();changed();history.change(s);}}/>}
      {selected?.sample&&<>
        <Compare key={selected.id} draft={selected} target={target} onViewed={view}/>
        <Checkbox checked={accepted===selected.id} disabled={viewed!==selected.id}
          onChange={e=>accept(e.target.checked?selected.id:"")}>播放完右侧样片后，确认采纳这版画面</Checkbox>
      </>}
      {error&&<Alert type="error" title={error}/>}
      {history.storageError&&<Alert type="warning" title="此标签页无法缓存临时编辑，请及时另存草稿。"/>}
      {invalid>=0&&<Alert type="warning" title={"请核对镜头 "+numberLabel(invalid)+" 的字幕、授权及素材时长。"}/>}
      <div className="p5-tools p5-footer">
        <small>{canRevise?"仅锁定所选草稿，返修结果仍须重新审核。":"当前无法总装，可先保存草稿并核对样片。"}</small>
        <Button disabled={saving||invalid>=0} onClick={persist} loading={saving&&!reviewing}>
          {picture.trim()?"另存草稿并生成样片":"另存返修草稿"}</Button>
        <Button type="primary" disabled={saving||!allowed||!canRevise} onClick={()=>reviewDraft(selected)}>复核并锁定返修版</Button>
      </div>
    </div>
    {reviewing&&<SoundtrackFields revision requireAudio={voiced} session={session} story={story.id} version={run.script_version_id}
      title={"确认返修 v"+(run.delivery_version+1)} disabled={saving} error={error} submit={submit}
      cancel={()=>{reviewDraft(undefined);fail("");}} shots={reviewing.payload.shots.map((s,i)=>({...s,
        voiceover:source[i].subtitle===s.subtitle?source[i].voiceover:s.subtitle}))}>
      <strong>确认按草稿 {reviewing.id.slice(0,8)} 制作新版本</strong>
      <p>镜头 {numberLabel(target)} · {reviewing.sample?.summary??"时间线编辑"} · 保留原版及其他未解决批注</p>
    </SoundtrackFields>}
  </Modal>;
}

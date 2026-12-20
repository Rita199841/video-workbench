import { Alert, App, Button, Checkbox, Modal, Select } from "antd";
import Link from "next/link";
import { useRef, useState } from "react";
import type { Candidate, Library, Output, TitleApi } from "../titles/api";
import { History } from "../titles/Catalog";
import { TitleDialog, type Action } from "../titles/TitleDialog";
import type { Project } from "../video-tools/types";
import { projectUrl } from "../workbench/api";
import type { Source } from "./api";
import { outputLabel, type Pair } from "./schedule";
import "../titles/titles.css";

type Props = {
  project:Project;
  library:Library;
  api:TitleApi;
  sources:Source[];
  pairs:Pair[];
  update:(pairs:Pair[])=>void;
  refresh:()=>void;
};

type Prompt = {output:Output; action?:Action};

export function PairPicker({project,library,api,sources,pairs,update,refresh}:Props) {
  const [prompt,open]=useState<Prompt>();
  const [saving,setSaving]=useState(false);
  // Reuse the title library’s editor and human review (including product verification).
  const saved=useRef<Candidate|null>(null);
  const dialogApi:TitleApi={...api,save:async body=>{
    const result=await api.save(body);
    saved.current=result;
    return result;
  }};
  const [error,fail]=useState("");
  const {message}=App.useApp();
  const outputs=library.outputs.filter(o=>!o.historical).map(o=>({...o,label:outputLabel(o.label)}));
  const candidates=library.candidates.filter(c=>c.status==="selected"||c.status==="active");
  const sourceFor=(id:string)=>sources.find(s=>s.output_version_id===id);
  const selectedFor=(id:string)=>candidates.find(c=>c.output_version_id===id&&c.status==="selected");
  const titles=projectUrl("/assets",project.id)+"&tab=titles";
  const ready=outputs.filter(o=>{
    const source=sourceFor(o.output_version_id);
    return source && !source.blockers.length;
  });
  function pair(outputId:string,candidateId?:string){
    const next={outputId,candidateId};
    if(pairs.some(p=>p.outputId===outputId))update(pairs.map(p=>p.outputId===outputId?next:p));
    else if(pairs.length<30)update([...pairs,next]);
  }
  function close(){
    fail("");
    saved.current=null;
    open(undefined);
  }
  async function save(work:()=>Promise<string>){
    if(!prompt||saving)return;
    setSaving(true);
    fail("");
    try{
      const notice=await work();
      if(prompt.action?.type==="decide")pair(prompt.output.output_version_id,prompt.action.item.id);
      void message.success(notice);
      const item=saved.current;
      if(prompt.action?.type==="edit"&&item&&!item.blockers.length){
        saved.current=null;
        open({output:prompt.output,action:{type:"decide",item,choice:"select"}});
      }else{
        if(item?.blockers.length)void message.warning(item.blockers.join(" · "));
        close();
      }
      refresh();
    }catch(e){fail(e instanceof Error?e.message:"保存失败，请刷新标题库再试。");}
    finally{setSaving(false);}
  }
  return <>
    <div className="wb-row">
      <div className="wb-group">
        <strong>已过审成片 · {outputs.length}</strong>
        <span className="v15-muted">每条配一个标题及其标签，按勾选顺序排期</span>
      </div>
      <div className="wb-group">
        <Link className="wb-link" href={titles}>打开标题库 ↗</Link>
        {!!ready.length&&<Button size="small" onClick={()=>update(ready.slice(0,30).map(o=>({
          outputId:o.output_version_id,candidateId:sourceFor(o.output_version_id)?.candidate_id,
        })))}>全选已配对{ready.length>30?"（前 30 条）":""}</Button>}
        {!!pairs.length&&<Button size="small" onClick={()=>update([])}>清空</Button>}
      </div>
    </div>
    <div className="pw-list">
      {!outputs.length&&<div className="ps-empty">暂无可排期成片，请先在制作台完成成片审核。</div>}
      {outputs.map(o=>{
        const id=o.output_version_id;
        const choices=candidates.filter(c=>c.output_version_id===id);
        const selected=selectedFor(id);
        const source=sourceFor(id);
        const index=pairs.findIndex(p=>p.outputId===id);
        const full=index<0&&pairs.length===30;
        const stale=index>=0&&pairs[index].candidateId!==source?.candidate_id;
        return <div key={id} className="pw-row" data-selected={index>=0}>
          <Checkbox checked={index>=0} disabled={full} onChange={e=>e.target.checked?
            pair(id,source?.candidate_id):update(pairs.filter(p=>p.outputId!==id))}>
            {index>=0&&<b>{index+1} · </b>}{o.label}
          </Checkbox>
          <div className="pw-title">
            <Select aria-label={"为 "+o.label+" 选标题"} value={selected?.id} disabled={!choices.length||full}
              placeholder={choices.length?"选择标题与标签":"暂无候选，请从历史挑词或新建"}
              options={choices.map(c=>({value:c.id,label:c.title,disabled:!!c.blockers.length}))}
              optionRender={({value})=>{
                const row=choices.find(c=>c.id===value)!;
                return <div className="pw-option">{row.title}
                  <small>{row.blockers.join(" · ")||row.hashtags.join(" ")}</small></div>;
              }}
              onSelect={value=>{
                const item=choices.find(c=>c.id===value);
                if(item?.status==="selected")pair(id,item.id);
                else if(item)open({output:o,action:{type:"decide",item,choice:"select"}});
              }}/>
            {selected&&<span className="pw-tags">{selected.hashtags.join(" ")}</span>}
            {stale&&<span className="ps-warning">标题已变化，请重新勾选成片。</span>}
            {!!source?.blockers.length&&<span className="ps-warning">{source.blockers.join(" · ")}</span>}
          </div>
          <div className="wb-group">
            <Button size="small" disabled={full} onClick={()=>open({output:o})}>历史挑词</Button>
            <Button size="small" disabled={full} onClick={()=>open({output:o,action:{type:"edit"}})}>新建标题</Button>
          </div>
        </div>;
      })}
    </div>
    {pairs.some(p=>!outputs.some(o=>o.output_version_id===p.outputId))&&
      <Alert type="warning" title="部分成片已不在待发布列表，请清空后重新选择。"/>}
    {prompt&&(!prompt.action?
      <Modal open title={"从历史标题库挑词 · "+prompt.output.label} width={1000} footer={null} onCancel={close}>
        <div className="vt-drawer vt-stack pw-history">
          <History api={api} products={library.products}
            write={ref=>open({output:prompt.output,action:{type:"edit",ref}})}/>
        </div>
      </Modal>:
      <TitleDialog key={prompt.action.type} project={project} api={dialogApi} action={prompt.action} data={library} output={prompt.output}
        selected={selectedFor(prompt.output.output_version_id)} busy={saving} error={error} cancel={close} submit={save}/>
    )}
  </>;
}

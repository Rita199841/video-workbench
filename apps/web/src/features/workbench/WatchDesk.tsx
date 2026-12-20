"use client";

import { Alert, App, Button, Checkbox, Input, InputNumber, Popconfirm, Segmented, Select } from "antd";
import { useEffect, useRef, useState } from "react";
import type { Workbench } from "./api";
import { syncCapture, type Monitor } from "./hotspots";
import { ShellIcon } from "./ShellIcon";
import { modes, planFor, type Estimate, type Mode, type Plan, type Receipt } from "./sorftime";
import { sites, type Watchlist } from "./watchlist";

type DeskProps = {
  list:Watchlist; api:Workbench; writable:boolean; busy:boolean;
  by:Monitor; active?:string; filterLabel?:string;
  pending:boolean; progress:(busy:boolean)=>void;
  switchTo:(by:Monitor)=>void; filter:(value:string)=>void;
  save:(next:Watchlist)=>Promise<boolean>; done:(result:Receipt)=>void;
};
const messageOf=(e:unknown)=>e instanceof Error ? e.message : "操作未完成，请重试。";
const same=(a:string|undefined,b:string)=>a?.toLowerCase()===b.toLowerCase();

// Each mounted desk/request key owns its requests. Leaving the project prevents
// a late response from submitting a daily rule or changing the next view.
function useRequest() {
  const running=useRef<AbortController | null>(null);
  useEffect(()=>()=>running.current?.abort(),[]);
  return async (action:(signal:AbortSignal)=>Promise<void>, onError:(message:string)=>void)=>{
    if (running.current) return;
    const ctrl=new AbortController();
    running.current=ctrl;
    try { await action(ctrl.signal); }
    catch(e) { if(!ctrl.signal.aborted) onError(messageOf(e)); }
    finally { running.current=null; }
  };
}

function AddWatch({creator,busy,add,close}:{
  creator:boolean; busy:boolean; add:(name:string,note:string)=>Promise<boolean>; close:()=>void;
}) {
  const [name,setName]=useState("");
  const [note,setNote]=useState("");
  const [error,fail]=useState("");
  return <form className="watch-add" onSubmit={async e=>{
    e.preventDefault();
    if(busy)return;
    const value=creator ? name.trim().replace(/^@/,"").trim() : name.trim();
    if (!value || /:\/\/|^\/\/|[\x00-\x1f]/.test(value) || (creator && value.includes("@"))) {
      fail(creator?"请输入达人账号，不要填写链接。":"请输入品类词，不要填写链接。");
      return;
    }
    try { fail(""); if(await add(value,note.trim()))close(); }
    catch(e) { fail(messageOf(e)); }
  }}>
    <div className="v15-line">
      <Input autoFocus aria-label={creator?"达人账号":"品类词"} maxLength={100} value={name}
        placeholder={creator?"@达人账号":"品类或竞品关键词"} disabled={busy} onChange={e=>setName(e.target.value)}/>
      {creator && <Input aria-label="达人备注" value={note} maxLength={100} placeholder="备注标签（选填）"
        disabled={busy} onChange={e=>setNote(e.target.value)}/>}
      <Button type="primary" htmlType="submit" disabled={busy||!name.trim()}>添加</Button>
      <Button type="text" disabled={busy} onClick={close}>取消</Button>
    </div>
    {error&&<small role="alert">{error}</small>}
  </form>;
}

// Keyed by all request inputs. Changing them discards the previous points approval.
function PointsCheck({api,busy,progress,mode,site,pages,queries,done,action}:{
  api:Workbench; busy:boolean; progress:(value:boolean)=>void; mode:Mode; site:string;
  pages:number; queries:string|string[]; done:DeskProps["done"]; action:string;
}) {
  const [quote,setQuote]=useState<{id:string;plan:Plan;info:Estimate}>();
  const [confirmed,confirm]=useState(false);
  const [pending,wait]=useState<"preflight"|"fetch">();
  const [error,fail]=useState("");
  const request=useRequest();
  useEffect(()=>()=>progress(false),[progress]);
  function preflight() {
    if (busy || pending || !queries.length) return;
    void request(async signal=>{
      progress(true); wait("preflight"); fail(""); confirm(false);
      try {
        const plan=planFor(mode,site,queries,pages);
        const info=await api.preflight(plan,signal);
        if(!signal.aborted)setQuote({id:crypto.randomUUID(),plan,info});
      } finally { if(!signal.aborted){ progress(false); wait(undefined); } }
    },fail);
  }
  function fetchPool(){
    if (!quote?.info.configured || busy || pending || !confirmed) return;
    void request(async signal=>{
      progress(true); wait("fetch"); fail(""); confirm(false);
      try {
        const result=await api.fetchPool(quote.plan,quote.id,signal);
        if(signal.aborted)return;
        setQuote(undefined);
        done(result);
      } finally { if(!signal.aborted){ progress(false); wait(undefined); } }
    },fail);
  }

  return <>
    {!quote ? <Button type="primary" block icon={<ShellIcon name="research"/>} disabled={busy || !queries.length}
      loading={pending==="preflight"} onClick={preflight}>{action}</Button> :
      <div className="watch-quote" aria-live="polite">
        <div className="v15-head"><span>预计调用 {quote.info.planned_calls} 次</span>
          <strong>预计消耗 {quote.info.planned_points} 积分</strong></div>
        <div className="v15-muted">{quote.info.site} · {modes[quote.info.mode]} · {quote.info.queries.join("、")}</div>
        {quote.info.configured ? <>
          <Checkbox checked={confirmed} disabled={busy} onChange={e=>confirm(e.target.checked)}>
            我确认本次积分消耗，空结果也可能计费
          </Checkbox>
          <div className="v15-line">
            <Button type="primary" disabled={busy || !confirmed} onClick={fetchPool} loading={pending==="fetch"}>
              确认发起抓取
            </Button>
            <Button type="text" disabled={busy} onClick={()=>{setQuote(undefined);confirm(false);fail("")}}>取消</Button>
          </div>
        </> : <>
          <Alert type="warning" title="服务端尚未配置 Sorftime"
            description="请管理员配置 SORFTIME_MCP_URL_FILE 私有文件或 SORFTIME_MCP_URL 后再预检。"/>
          <Button disabled={busy} loading={pending==="preflight"} onClick={preflight}>重新预检</Button>
        </>}
      </div>}
    {error && <Alert type="error" title={error}/>}
  </>;
}

export function WatchDesk({list,api,writable,busy,by,active,filterLabel,pending,progress,switchTo,filter,save,done}:DeskProps) {
  const {message}=App.useApp();
  const creator=by==="creator", kind=creator?"达人":"品类";
  const items=creator ? list.creators : list.categories.map(handle=>({handle,note:null}));
  const keys=items.map(item=>item.handle);
  const [marked,mark]=useState<string[]>(()=>keys.filter(k=>same(active,k) || (!filterLabel && keys.length===1)));
  const selected=keys.filter(key=>marked.includes(key));
  const [adding,show]=useState(false);
  const [syncing,setSyncing]=useState(false);
  const request=useRequest();
  const [siteRevision,invalidateSite]=useState(0);
  const [mode,selectMode]=useState<Mode>(creator?"creator":"title");
  const [pages,setPages]=useState(1);
  const [custom,input]=useState("");
  const locked=busy||pending||syncing;
  const queries=custom.trim()||selected;
  const full=items.length>=(creator?30:20);

  async function add(value:string,note:string) {
    if(keys.some(k=>same(value,k)))throw Error("已经在监控池中。");
    const ok=await save(creator ?
      {...list,creators:[...list.creators,{handle:value,note:note||null}]} :
      {...list,categories:[...list.categories,value]});
    if(ok){mark([value]);input("");}
    return ok;
  }
  async function remove(value:string){
    const ok=await save(creator ?
      {...list,creators:list.creators.filter(c=>c.handle!==value)} :
      {...list,categories:list.categories.filter(c=>c!==value)});
    if(ok) {
      mark(selected.filter(k=>k!==value));
      if(same(active,value))filter("");
    }
  }
  function sync(){
    if(!writable||locked||creator||!list.categories.length)return;
    return request(async signal=>{
      setSyncing(true);
      try {
        const next=await syncCapture(api,list,signal);
        if(!signal.aborted)message.success("已同步 "+next.sorftime_queries.length+" 个品类词至 "+next.sorftime_site+
          (next.enabled?"，下次定时采集生效":"，每日采集仍关闭"));
      } finally { if(!signal.aborted)setSyncing(false); }
    },text=>message.error(text));
  }
  return <section className="v15-panel watch-desk" aria-label="常驻监控池">
    <div className="watch-pool">
      <div className="v15-head">
        <Segmented<Monitor> value={by} disabled={locked} onChange={switchTo}
          options={[{value:"category",label:"监控品类 ("+list.categories.length+")"},
            {value:"creator",label:"监控达人 ("+list.creators.length+")"}]}/>
        {writable && !creator && <Popconfirm title="同步到每日采集？"
          description={<span>使用 {list.site} 站点和全部 {list.categories.length} 个监控品类词，改为标题检索。<br/>
            替换原查询词，保留当前开关、时间与预算。定时采集可能消耗积分。</span>}
          disabled={locked||!items.length} onConfirm={sync} okText="确认同步" cancelText="取消">
          <Button type="link" loading={syncing} disabled={locked||!items.length}>同步到每日采集</Button>
        </Popconfirm>}
      </div>
      <div className="watch-items">
        {items.map(({handle,note})=>{
          const name=(creator?"@":"")+handle;
          const current=same(active,handle);
          const checked=selected.includes(handle);
          return <div className="watch-chip" key={handle} data-checked={writable&&checked} data-active={current}>
            {writable && <Checkbox aria-label={"选中 "+name} checked={checked}
              disabled={locked||(!checked&&selected.length>=10)} onChange={e=>{
                input(""); mark(e.target.checked?[...selected,handle]:selected.filter(v=>v!==handle));
              }}/>}
            <button type="button" className="watch-label" aria-label={"筛选 "+name} title={name+(note?" · "+note:"")}
              disabled={locked} aria-pressed={current} onClick={()=>{
                filter(current?"":handle);
                if(writable) {mark(current?[]:[handle]);input("");}
              }}>
              <span>{name}</span>{note && <small>{note}</small>}
            </button>
            {writable && <button type="button" className="watch-remove" disabled={locked}
              aria-label={"移除 "+name} onClick={()=>remove(handle)}>×</button>}
          </div>;
        })}
        {writable && !adding && <Button type="dashed" disabled={locked||full}
          onClick={()=>show(true)}>{creator?"+ 添加达人":"+ 添加品类词"}</Button>}
        {!items.length && !adding && <span className="v15-muted">暂未添加监控{kind}</span>}
      </div>
      {writable && adding && <AddWatch creator={creator} busy={locked} add={add} close={()=>show(false)}/>}
      <div className="v15-line watch-tip">
        {filterLabel && <button className="hot-clear" type="button" onClick={()=>filter("")} title={filterLabel}
          aria-label="清除筛选"><span>筛选中 · {filterLabel}</span> ×</button>}
        <span className="v15-muted">{writable?"点击标签筛选视频，勾选可批量抓取，每次最多 10 项。":"点击标签筛选下方视频。"}</span>
        {writable && !!items.length && <Button type="link" size="small" disabled={locked} onClick={()=>{
          mark(selected.length ? [] : keys.slice(0,10));input("");
        }}>{selected.length?"清空勾选":items.length>10?"选前 10 项":"全选"}</Button>}
        {full&&<span className="v15-muted">监控{kind}已达上限</span>}
      </div>
    </div>
    <div className="watch-collect">
      <div className="v15-head">
        <h3>Sorftime 采集</h3>
        <div className="v15-line">站点
          {writable ? <Select aria-label="采集站点" value={list.site} disabled={locked}
            options={sites.map(value=>({label:value,value}))} onChange={site=>{invalidateSite(n=>n+1);void save({...list,site})}}/> : <b>{list.site}</b>}
        </div>
      </div>
      {writable ? <>
        <div className="v15-head v15-muted">
          <span>{custom.trim()?"临时检索":("已选 "+selected.length+" 项")} · {modes[mode]}{mode!=="video_ids"&&" · "+pages+" 页"}</span>
          <span>积分预检 · 0 消耗</span>
        </div>
        <PointsCheck key={JSON.stringify([siteRevision,list,mode,pages,queries])} api={api} busy={locked} progress={progress}
          mode={mode} site={list.site} pages={pages} queries={queries} done={done}
          action={custom.trim()?"预检临时查询":"一键抓取选中"+kind}/>
        <details>
          <summary>高级选项</summary>
          <div className="watch-options">
            <label>检索模式<Select aria-label="检索模式" value={mode} disabled={locked}
              options={Object.entries(modes).map(([value,label])=>({value,label}))} onChange={selectMode}/></label>
            {mode!=="video_ids" && <label>每词页数<InputNumber aria-label="每词页数" min={1} max={5} precision={0}
              value={pages} disabled={locked} onChange={n=>setPages(n??1)}/></label>}
            <Input.TextArea rows={2} aria-label="查询清单" value={custom} disabled={locked} allowClear
              placeholder="可临时替代勾选项，换行或逗号分隔，最多 10 项" onChange={e=>input(e.target.value)}/>
          </div>
        </details>
      </> : <span className="v15-muted">只读成员可查看监控池及采集结果</span>}
    </div>
  </section>;
}

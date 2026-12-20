"use client";

import { Button, Input } from "antd";
import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";
import { authorizedAssets, canEdit, money } from "../video-tools/host-adapter";
import type { Source } from "../video-tools/live-host";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import { projectUrl, type Detail } from "./api";
import { messageBody, prompts, tools, type Action, type AgentStatus, type Brain,
  type Chat, type ChatMessage, type Conversation, type Memory } from "./agent";
import { MemoryPanel } from "./MemoryPanel";
import { names, statuses } from "./runLabels";
import "./agent.css";

const runUrl = (pid:string,id:string)=>projectUrl("/orchestrator",pid)+"&tab=runs&runId="+id;
const failure = (e:unknown)=>e instanceof Error ? e.message : "加载失败，请重试";
const stamp = (value:string)=>new Date(value).toLocaleString("zh-CN",{month:"short",day:"numeric",hour:"2-digit",minute:"2-digit"});
function Mark() {
  return <svg width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.65" viewBox="0 0 24 24" aria-hidden="true">
    <path strokeLinejoin="round" d="M11 3c0 5 4 9 9 9-5 0-9 4-9 9 0-5-4-9-9-9 5 0 9-4 9-9Z"/>
    <path strokeLinecap="round" d="M19 2v5m-2.5-2.5h5"/>
  </svg>;
}
function RunPanel({run,pid,edit}:{run?:Detail|null;pid:string;edit:boolean}) {
  if (!run) return <p className="ag-muted ag-pad">此会话尚未绑定任务。确认建单后，在这里查看进度和门禁。</p>;
  const wait = run.context_json.waiting;
  return <div className="ag-scroll ag-pad ag-task">
    <small>{run.context_json.track==="a" ? "混剪" : "复刻"} · {run.id.slice(0,8)}</small>
    <h3>{run.goal}</h3>
    <div className="ag-state">{statuses[run.status]} {run.current_gate && " · "+run.current_gate}
      {wait?.reason && <p>{wait.reason}</p>}</div>
    <ol>{run.steps.map((step,i)=><li key={step.id} data-state={step.status}>
      <span>{i+1}</span><strong>{names[step.step_key]||step.executor_name}</strong>
      <small>{statuses[step.status]||step.status}</small></li>)}</ol>
    <Link className="wb-link" href={runUrl(pid,run.id)}>{edit && wait ? "去运行控制台处理门禁" : "查看运行控制台"} →</Link>
  </div>;
}

function Trace({msg}:{msg:ChatMessage}) {
  if (!msg.tool_trace_json.length) return null;
  return <details className="ag-trace">
    <summary>已调用工具（{msg.tool_trace_json.length}）<small>只读</small></summary>
    {msg.tool_trace_json.map(({name,result,call},i)=><div key={i}>
      <b>{tools[name]}</b> <small>{name}</small>
      <pre>{JSON.stringify(result,null,2)}</pre>
      <details><summary>查询参数</summary><code>{JSON.stringify(call)}</code></details>
    </div>)}
  </details>;
}

export function AgentChat() {
  const {project,session,execute,busy:globalBusy} = useVideoTools();
  const pid = project.id, writable = canEdit(project.role);
  const api = useMemo(()=>session.agent(pid),[session,pid]);
  const [history,setHistory] = useState<Chat[]>([]);
  const [chat,setChat] = useState<Conversation>();
  const [items,setItems] = useState<Memory[]>([]);
  const [status,setStatus] = useState<AgentStatus>();
  const [sources,setSources] = useState<Source[]>([]);
  const [tab,setTab] = useState<"memory"|"task">("memory");
  const [brain,setBrain] = useState<Brain>("local");
  const [rounds,setRounds] = useState(0);
  const [approved,setApproved] = useState(false);
  const [text,setText] = useState("");
  const [choice,setChoice] = useState("");
  const [loading,setLoading] = useState(true);
  const [error,setError] = useState("");
  const feed = useRef<HTMLDivElement>(null);
  const lock = useRef(false);
  const busy = loading || globalBusy, paid = brain==="swanyo";
  const edit = writable && (!chat || chat.status==="active");
  const titles = chat?.context_memory_titles ?? items.filter(m=>m.status==="active").slice(0,12).map(m=>m.title);

  async function refresh(id?:string) {
    const [rows,stats,memories,detail] = await Promise.all([api.list(),api.status(),api.memories(),id?api.detail(id):undefined]);
    setHistory(rows);setStatus(stats);setItems(memories);setChat(detail);
  }
  useEffect(()=>{
    let live=true;
    async function init(){
      const [rows,stats,memories,refs] = await Promise.all([api.list(),api.status(),api.memories(),session.workbench(pid).sources()]);
      const current=rows.length?await api.detail(rows[0].id):undefined;
      if (!live) return;
      setHistory(rows); setChat(current); setSources(refs); setStatus(stats); setItems(memories);
    }
    init().catch(e=>{if(live)setError(failure(e));}).finally(()=>{if(live)setLoading(false);});
    return ()=>{live=false;};
  },[api,session,pid]);
  useEffect(()=>{
    if(feed.current)feed.current.scrollTop=feed.current.scrollHeight;
  },[chat?.id,chat?.messages.length]);
  useEffect(()=>{setApproved(false);},[chat?.id,brain,rounds,status?.quote_id]);

  async function act(operation:()=>Promise<void>) {
    if(busy || lock.current)return false;
    lock.current=true; setLoading(true); setError("");
    try { await operation(); return true; }
    catch(e){setError(failure(e));return false;}
    finally{lock.current=false;setLoading(false);}
  }
  function open(id?:string) {
    void act(async()=>{
      const target=id ?? (await api.start()).id;
      await refresh(target);
      setText("");setChoice("");setApproved(false);setBrain("local");setTab("memory");
    });
  }
  function change(fn:()=>Promise<unknown>){
    return act(async()=>{
      try { await fn(); }
      finally { await refresh(chat?.id); }
    });
  }
  function send(content=text) {
    if (!edit||!content.trim())return;
    void act(async()=>{
      const body=messageBody(content,choice,brain,status,approved,rounds);
      setApproved(false);
      const id=chat?.id ?? (await api.start()).id;
      try {
        const result=await api.send(id,body);
        setChat(result);setText("");setChoice("");
        if (result.messages.at(-1)?.action_cards_json.some(c=>c.type==="propose_memory")) setTab("memory");
      } finally {
        await refresh(id);
        if(paid)await execute(async()=>true);
      }
    });
  }
  function card(action:Action,msg:ChatMessage,index:number) {
    const m=items.find(i=>i.id===action.memory_id);
    const draft=action.type==="create_run_draft";
    const title=m?.title ?? action.title, body=m?.content ?? action.content;
    return <section key={index} className="ag-card" data-action={action.type}>
      <small>{draft?"编排草案 · "+action.track.toUpperCase():action.type==="propose_memory"?"长期记忆提议":"工作区入口"}</small>
      <strong>{title}</strong>
      {title!==body && <p>{body}</p>}
      {m && (title!==action.title || body!==action.content) && <small>提议已编辑，以上为当前内容</small>}
      {draft && <>
        <small>{action.research_item_id?"参考 "+action.research_item_id.slice(0,8):action.asset_version_id?"素材版本 "+action.asset_version_id.slice(0,8):"来源待补充"} · 付费与交付仍需逐步确认</small>
        {msg.linked_run_id ? <Link href={runUrl(pid,msg.linked_run_id)}>已建单 · 查看运行 →</Link> :
          edit && <Button type="primary" disabled={busy} onClick={()=>act(async()=>{
            await api.confirm(chat!.id,msg.id,index);
            await refresh(chat!.id);setTab("task");await execute(async()=>true);
          })}>确认创建编排单</Button>}
      </>}
      {action.type==="propose_memory" && (m?.status==="proposed" && edit ? <div className="ag-row">
        <Button type="primary" disabled={busy} onClick={()=>change(()=>api.batch([m],"active"))}>采纳为长期记忆</Button>
        <Button disabled={busy} onClick={()=>change(()=>api.batch([m],"archived"))}>忽略</Button>
      </div>:<b>{!m?"已清理":m.status==="active"?"已采纳 · 生效中":m.status==="archived"?"已归档":"待采纳"}</b>)}
      {action.type==="open_publish" && <Link href={projectUrl("/publish",pid)}>打开排期看板 →</Link>}
      {action.type==="open_gate" && action.run_id && <Link href={runUrl(pid,action.run_id)}>查看 {action.gate} 门禁 →</Link>}
    </section>;
  }

  return <div className="ag-grid">
    <aside className="ag-pane ag-history">
      {writable && <Button type="primary" disabled={busy} onClick={()=>open()}>＋ 新建会话</Button>}
      <h3>会话历史 <span>{history.length}</span></h3>
      <div className="ag-scroll">{history.map(s=><button key={s.id} aria-current={chat?.id===s.id?"true":undefined}
        disabled={busy} onClick={()=>open(s.id)}><strong>{s.title}</strong><small>{stamp(s.updated_at)}{s.active_run_id && " · 已关联任务"}</small></button>)}
        {!history.length && <p className="ag-muted">暂无历史会话</p>}
      </div>
      {edit && <section className="ag-prompts"><h3>快捷提示</h3>{prompts.map((p,i)=><button key={p} disabled={busy}
        onClick={()=>{if(i===3||paid||text.trim()) {setText(i===3?"记住：":p);setApproved(false);}
          else send(p);}}>{p} <span>↗</span></button>)}</section>}
    </aside>
    <section aria-label="主 Agent 对话" className="ag-pane ag-dialog">
      <header>
        <strong><Mark/> 主 Agent</strong>
        {edit ? <select aria-label="切换大脑" disabled={busy} value={brain} onChange={e=>setBrain(e.target.value as Brain)}>
          <option value="local">本地规则大脑 · 零费用</option>
          <option value="swanyo" disabled={!status?.swanyo}>Swanyo 规划大脑 · {status?.swanyo?"单次预留 "+money(status.reserve_cents!):"未配置"}</option>
        </select> : <small>只读会话</small>}
      </header>
      <div className="ag-context">
        <details><summary>已载入 {titles.length} 条长期记忆</summary>{titles.length ?
          <ul>{titles.map((t,i)=><li key={i}>{t}</li>)}</ul>:<span>采纳项目记忆后将在这里显示。</span>}</details>
        {!!chat?.rolling_summary && <details><summary>会话摘要</summary><pre>{chat.rolling_summary}</pre></details>}
        {edit && status && !status.swanyo && <details><summary>启用 Swanyo</summary>请在服务端设置 SWANYO_ORCHESTRATOR_MODEL、SWANYO_ORCHESTRATOR_RESERVE_CENTS 和密钥文件，重启 API 与 AI Worker。</details>}
      </div>
      <div className="ag-scroll ag-feed" ref={feed} aria-live="polite">
        {!chat?.messages.length && !loading && <div className="ag-empty">
          <span><Mark/></span><h2>{writable?"今天要安排什么任务？":"暂无对话记录"}</h2>
          <p>{project.name} · {project.assets.filter(a=>a.scope==="reference_only").length} 份参考素材 · {authorizedAssets(project).length} 份可剪辑素材</p>
          <p>可直接查库存、排期与门禁。建单和记忆生效前都需确认。</p>
        </div>}
        {chat?.messages.map(msg=><article key={msg.id} className={"ag-"+msg.role}>
          {msg.role==="assistant" && <div className="ag-author"><Mark/>主 Agent
            <small>{msg.brain_used==="local"?"本地":"Swanyo · "+(msg.cost_cents==null?"待核":"台账 "+money(msg.cost_cents)+"（含预估）")}</small></div>}
          <p>{msg.content}</p>
          <Trace msg={msg}/>{msg.action_cards_json.map((a,i)=>card(a,msg,i))}
        </article>)}
        {loading && <small>处理中…</small>}
      </div>
      {error && <div className="ag-error" role="alert">{error} <button disabled={busy} onClick={()=>act(()=>refresh(chat?.id))}>刷新</button></div>}
      {edit ? <div className="ag-composer">
        {paid && <div className="ag-quote"><b>本次付费确认 · {status?.model}</b>
          <select value={rounds} aria-label="补查轮次" onChange={e=>setRounds(Number(e.target.value))}>
            {[0,1,2].map(i=><option value={i} key={i}>{i?"最多补查 "+i+" 轮":"仅一次调用"}</option>)}
          </select>
          <label><input type="checkbox" checked={approved} disabled={busy}
            onChange={e=>setApproved(e.target.checked)}/> 授权发送项目上下文，最多 {rounds+1} 次调用，合计预留 {money((status?.reserve_cents??0)*(rounds+1))}。无人民币实付回执时按折算或预估记账，缺少用量与费用回执时待核。</label>
        </div>}
        <Input.TextArea variant="borderless" aria-label="对话内容" value={text} disabled={busy} maxLength={2000}
          autoSize={{minRows:2,maxRows:5}} placeholder="询问项目进度，或描述想创建的任务…"
          onChange={e=>{setText(e.target.value);setApproved(false);}}
          onKeyDown={e=>{if(e.key==="Enter"&&!e.shiftKey&&!e.nativeEvent.isComposing){e.preventDefault();if(!paid||approved)send();}}}/>
        <div className="ag-row">
          <select aria-label="附带项目来源" value={choice} disabled={busy} onChange={e=>{setChoice(e.target.value);setApproved(false);}}>
            <option value="">＋ 附带参考或素材</option>
            <optgroup label="参考池">{sources.map(r=><option key={r.id} value={"r-"+r.id}>{r.source_type==="viral_pool"?"爆款":"手动"} · {r.source_url} · {r.id.slice(0,8)}</option>)}</optgroup>
            <optgroup label="可剪辑素材">{authorizedAssets(project).map(a=><option key={a.versionId} value={"a-"+a.versionId}>{a.name} · {a.versionId.slice(0,8)}</option>)}</optgroup>
          </select>
          <small>Shift + Enter 换行</small>
          <Button type="primary" disabled={busy||!text.trim()||(paid&&!approved)} onClick={()=>send()}>发送 ↑</Button>
        </div>
      </div> : <p className="ag-muted ag-pad">只读模式 · 可查看对话、工具轨迹和项目记忆</p>}
    </section>
    <aside className="ag-pane ag-side">
      <header>{(["memory","task"] as const).map(k=><button key={k} aria-pressed={tab===k}
        onClick={()=>{setTab(k);if(k==="task"&&chat)void act(()=>refresh(chat.id));}}>
        {k==="memory"?"长期记忆":"关联任务"} <small>{k==="memory"?"L3":"L2"}</small>
        {k==="memory" && !!status?.proposed_memories && <b>{status.proposed_memories}</b>}
        {k==="task" && chat?.active_run?.current_gate && <b>{chat.active_run.current_gate}</b>}
      </button>)}</header>
      {tab==="memory"?<MemoryPanel {...{items,writable,busy,api,change}}/>:<RunPanel run={chat?.active_run} pid={pid} edit={writable}/>}
    </aside>
  </div>;
}

"use client";

import { Alert, App, Button, Checkbox, InputNumber, Popconfirm, Select, Skeleton, Switch } from "antd";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { money } from "../video-tools/host-adapter";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import { searchModes } from "./sorftime";
import { projectUrl } from "./api";
import {
  acquisition, approvalItems, batchStates, canSelect, fallbacks, mixLink, mixStates, mixSummary, morningView, ruleError,
  selectedSummary, sites, trendGate, writable, type DailyRules, type Morning, type Pending,
} from "./daily";
import "./daily.css";

const notices:Record<string,string> = {
  GO_PILOT:"小批量试做",HOOK_INSPIRATION_ONLY:"仅借鉴开头",HOLD_NEED_DATA:"待补证据",SKIP:"建议跳过",
};
function useDaily() {
  const {session,project,execute,busy}=useVideoTools();
  const {message}=App.useApp();
  const api=useMemo(()=>session.workbench(project.id),[session,project.id]);
  const [data,setData]=useState<Morning>();
  const [error,fail]=useState("");
  const revision=useRef(0);
  const read=useCallback(async()=>{
    const current=++revision.current;
    try {
      const fresh=await api.morning();
      if(current===revision.current) {setData(fresh);fail("");}
    } catch {
      if(current===revision.current)fail("晨报暂时无法读取，请重试。");
    }
  },[api]);
  const latest=data?.latest;
  const pending=!!latest && ["queued","running"].includes(latest.status);
  const preparing=pending || !!(data&&mixSummary(data).processing) || !!(latest && latest.proxies_ready+latest.proxies_failed<latest.proxies_queued);
  useEffect(()=>{void read();return ()=>{++revision.current;};},[read,project]);
  useEffect(()=>{
    const refresh=()=>{if(!document.hidden)void read();};
    const timer=setInterval(refresh,preparing?4000:60000);
    document.addEventListener("visibilitychange",refresh);
    return ()=>{clearInterval(timer); document.removeEventListener("visibilitychange",refresh);};
  },[read,preparing]);
  const edit=writable(project.role);
  const trigger=(label:string)=>edit && <Button disabled={busy||pending} onClick={async()=>{
    const batch=await execute(()=>api.prepare(crypto.randomUUID()));
    if(batch) {
      void message.success(batch.status==="queued"?"已提交今日备料":"已复用今日批次，没有重复建单。");
      await read();
    }
  }}>{pending?"备料中…":label}</Button>;
  return {data,api,error,read,edit,trigger,busy,execute,project,message};
}

export function MorningBanner(){
  const {data,error,project,read,trigger}=useDaily();
  if(!data) return error?<Button onClick={read}>{error}</Button>:null;
  const m=morningView(data);
  const mixes=mixSummary(data);
  if(!m.visible)return null;
  return <section aria-label="今日晨报" className="daily-brief">
    <div className="wb-row">
      <div className="wb-group">
        <strong>今日晨报</strong>
        <span className="wb-tag">{data.latest?batchStates[data.latest.status]:"尚未执行"}</span>
        <span>Sorftime 入池 <b>{m.added}</b></span><span>GO_PILOT <b>{m.pilots}</b></span>
        <span>720p 就绪 <b>{m.ready}</b></span><span>待审批 <b>{m.pending}</b></span>
        {mixes.visible&&<Link className="daily-mix-pill" href={projectUrl("/orchestrator",project.id)+"&tab=daily"}
          title="今日已渲染与全部待审成片">A 线自动混剪 {mixes.rendered} 就绪 / {mixes.waiting} 待审</Link>}
      </div>
      <div className="wb-group">{trigger("立即试跑")}
        <Link className="wb-link primary" href={projectUrl("/orchestrator",project.id)+"&tab=daily"}>去集中审批 →</Link>
      </div>
    </div>
    {mixes.waiting>0&&<Link className="daily-link daily-g2-link" href={projectUrl("/orchestrator",project.id)+"&tab=daily"}>
      A 线待审成片（G2） · 共 {mixes.waiting} 条，去审片 →</Link>}
    {(error||m.warning)&&<div className="daily-warning">{error||m.warning}</div>}
  </section>;
}

function Rules({config,editable,busy,save}:{
  config:DailyRules;editable:boolean;busy:boolean;save:(data:DailyRules)=>Promise<void>;
}) {
  const [r,set]=useState(config);
  const disabled=busy||!editable;
  const error=ruleError(r);
  const points=(r.auto_track_a_mix&&(!r.enabled||!r.daily_video_quota))?0:
    new Set(r.sorftime_queries.map(q=>q.trim())).size*(r.sorftime_pages||0)*2;
  const numeric=(key:"daily_mix_quota"|"asset_cooldown_days"|"daily_video_quota"|"daily_image_quota"|"daily_budget_cap_cents"|"sorftime_pages"|
    "published_within_days"|"min_views"|"ranked_candidates"|"high_view_supplement",
    label:string,max:number,min=0)=><label>{label}
      <InputNumber aria-label={label} value={Number.isFinite(r[key])?r[key]:null} disabled={disabled}
        min={min} max={max} precision={0} onChange={v=>set({...r,[key]:v??NaN})}/>
    </label>;
  return <section className="wb-panel daily-rules" aria-label="本项目每日规则">
    <div className="wb-row"><h2>本项目每日规则</h2>{!editable&&<span className="wb-tag">只读</span>}</div>
    <div className="daily-fields">
      <label>触发时间 · UTC+08<input aria-label="触发时间" type="time" disabled={disabled}
        value={r.run_time_local} onChange={e=>set({...r,run_time_local:e.target.value})}/></label>
      {numeric("daily_budget_cap_cents","每日预算上限（分）",1e12)}
    </div>
    <div className="daily-safety">🔒 自动混剪必停 G2 · 付费必停 BUDGET · 发布必停 G3</div>
    <div className="daily-fields daily-a-rules">
      <div className="wb-row daily-wide"><strong>A 线每日自动混剪</strong>
        <Switch aria-label="启用 A 线每日自动混剪" checked={r.auto_track_a_mix} disabled={disabled}
          checkedChildren="开启" unCheckedChildren="关闭" onChange={auto_track_a_mix=>set({...r,auto_track_a_mix})}/>
      </div>
      {numeric("daily_mix_quota","每日混剪条数",10)}
      {numeric("asset_cooldown_days","素材冷却天数",90)}
      <label>音频模式<Select aria-label="音频模式" disabled={disabled} value={r.mix_audio_mode}
        options={[{value:"muted",label:"静音"},{value:"ugc_bed",label:"本地 UGC 配乐"}]}
        onChange={mix_audio_mode=>set({...r,mix_audio_mode})}/></label>
      <label>模板策略<Select aria-label="模板策略" disabled={disabled} value={r.mix_template_strategy}
        options={[{value:"rotate_ready",label:"优先轮换"},{value:"latest_ready",label:"最新优先"}]}
        onChange={mix_template_strategy=>set({...r,mix_template_strategy})}/></label>
      <small className="daily-wide wb-muted">{r.daily_mix_quota===0?"配额为 0，暂停自动混剪。":"仅用已预检模板和授权或自有素材，本地渲染。"}</small>
    </div>
    <div className="daily-fields">
      <div className="wb-row daily-wide"><strong>B 线定时备料</strong>
        <Switch aria-label="启用 B 线定时备料" checked={r.enabled} disabled={disabled}
          checkedChildren="开启" unCheckedChildren="关闭" onChange={enabled=>set({...r,enabled})}/>
      </div>
      {numeric("daily_video_quota","每日视频配额",20)}
      {numeric("daily_image_quota","图文配额 · 预留",20)}
      <label className="daily-wide">检索模式
        <Select disabled={disabled} aria-label="检索模式" value={r.sorftime_mode}
          options={Object.entries(searchModes).map(([value,label])=>({value,label}))}
          onChange={sorftime_mode=>set({...r,sorftime_mode})}/>
      </label>
      <label className="daily-wide">Sorftime 查询词 · 最多 10 个
        <Select mode="tags" aria-label="Sorftime 查询词" placeholder="输入关键词，按回车添加" disabled={disabled}
          maxCount={10} value={r.sorftime_queries} tokenSeparators={[",","，"]}
          onChange={sorftime_queries=>set({...r,sorftime_queries})}/>
      </label>
      <label>站点<Select disabled={disabled} aria-label="站点" options={sites.map(value=>({value,label:value}))}
        value={r.sorftime_site} onChange={sorftime_site=>set({...r,sorftime_site})}/></label>
      {numeric("sorftime_pages","每词页数",5,1)}
      <details className="daily-wide sf-thresholds">
        <summary>两池筛选阈值</summary>
        <div className="daily-fields">
          {numeric("published_within_days","发布窗口（天）",365,1)}
          {numeric("min_views","最低播放",1e15)}
          <label className="daily-wide">主榜最低互动率（%）
            <InputNumber aria-label="主榜最低互动率" min={0} max={100} step={0.1} disabled={disabled}
              value={Number.isFinite(r.min_engagement_rate)?Number((100*r.min_engagement_rate).toFixed(8)):null}
              onChange={value=>set({...r,min_engagement_rate:(value??NaN)/100})}/>
          </label>
          {numeric("ranked_candidates","主榜名额",50)}
          {numeric("high_view_supplement","补充名额",50)}
        </div>
      </details>
      <label className="daily-wide">采集不可用时
        <Select disabled={disabled} aria-label="降级策略" value={r.fallback_mode}
          options={Object.entries(fallbacks).map(([value,label])=>({value,label}))}
          onChange={fallback_mode=>set({...r,fallback_mode})}/></label>
    </div>
    <p className="wb-note">每批预计消耗 {points} 积分。试跑按已保存规则执行，积分与项目预算分开计算。</p>
    {error&&<span role="alert" className="daily-warning">{error}</span>}
    {editable&&<Button block type="primary" disabled={busy||!!error} onClick={()=>save(r)}>保存规则</Button>}
  </section>;
}

function Progress({data}:{data:Morning}) {
  const b=data.latest;
  const done=b&&!["queued","running"].includes(b.status);
  const mixes=mixSummary(data);
  const steps=mixes.visible?[
    ["720p 代理预热",b&&done?b.proxies_ready+" 就绪 · "+b.proxies_queued+" 已投递":"等待处理"],
    ["A 线自动混剪",b&&done?b.mix_rendered+" 已渲染 / "+b.mix_queued+" 队列中":"等待处理"],
    ["B 线趋势建单",b&&done?acquisition[b.acquisition_status]+" · "+b.runs_created+" 条":"等待评估"],
    ["待人批",data.pending.length+" 条 G1 / 预算 · "+mixes.waiting+" 条 G2"],
  ]:[
    ["Sorftime 抓取",b&&done?acquisition[b.acquisition_status]+" · "+b.fetched_count+" 条":"等待采集"],
    ["720p 代理",b&&done?b.proxies_ready+" 就绪 · "+b.proxies_queued+" 已投递":"等待处理"],
    ["趋势建单",b&&done?b.runs_created+" 条 · "+b.go_pilot+" 可试做":"等待评估"],
    ["待人批",data.pending.length+" 条待确认"],
  ];
  return <section className="daily-progress wb-panel">
    <div className="wb-group"><strong>{data.date_local} · {b?"今日第 "+b.slot_index+" 批":"今日暂无批次"}</strong>
      <span className="wb-tag">{b?batchStates[b.status]:"尚未执行"}</span>
      {b&&<code title={b.id}>幂等键 {b.batch_key}</code>}
    </div>
    <ol>{steps.map(([title,status],i)=><li key={title} data-ready={!!done&&b?.status!=="failed"}>
      <b>{i+1}</b><div><strong>{title}</strong><div className="wb-muted">{status}</div></div>
    </li>)}</ol>
    {b?.warnings.map((s,i)=><p className="daily-warning" key={i} role="status">{s}</p>)}
  </section>;
}

function History({data}:{data:Morning}) {
  return <details className="wb-panel wb-cost daily-history">
    <summary>近 7 天批次历史 · {data.history.length} 批</summary>
    <div className="wb-scroll"><table>
      <thead><tr>{["日期 / 批次","触发方式","拉取","新增","采集方式","建单","自动混剪","状态"].map(x=><th key={x}>{x}</th>)}</tr></thead>
      <tbody>{data.history.map(b=><tr key={b.id}><td>{b.batch_date} · {b.slot_index}</td>
        <td>{b.trigger_mode==="manual"?"手动":"定时"}</td><td>{b.fetched_count}</td>
        <td>{b.new_research_count}</td><td>{["queued","running"].includes(b.status)?"—":acquisition[b.acquisition_status]}</td>
        <td>{b.runs_created}</td>
        <td title={b.mix_skipped_reason??""}>{b.mix_rendered} 就绪 · {b.mix_waiting_review} 待审 · {b.mix_queued} 队列中 · {b.mix_failed} 失败</td><td title={b.warnings.join(" ")}>{batchStates[b.status]}</td>
      </tr>)}</tbody></table></div>
  </details>;
}

function MixQueue({data,pid,edit}:{data:Morning;pid:string;edit:boolean}) {
  const rows=[...data.pending_mixes,...data.failed_mixes];
  return <section className="wb-panel daily-queue" aria-label="A 线待审成片（G2）">
    <div className="wb-row"><h2>A 线待审成片（G2）</h2><span className="wb-tag">{mixSummary(data).waiting} 条待审</span></div>
    {!rows.length&&<p className="wb-note">{data.latest?.mix_skipped_reason||"暂无待审成片。先到 A 线完成配片预检，再按每日规则混剪。"}</p>}
    {rows.map(row=><article key={row.mix_id}>
      <div className="wb-row">
        <strong className="daily-mix-label">{row.label}</strong>
        <span className="wb-tag" data-advice={row.status==="failed"?"SKIP":undefined}>{mixStates[row.status]}</span>
      </div>
      {row.error&&<p className="daily-warning">{row.error}</p>}
      <div className="wb-row"><small>{row.batch_date} · 批次 {row.batch_id.slice(0,8)}</small>
        <Link className="daily-link" href={mixLink(pid,row)}>
          {row.status!=="waiting_review"?"查看版本 →":edit?"去 G2 审片 / 换段微调 →":"查看 G2 成片 →"}
        </Link>
      </div>
    </article>)}
  </section>;
}

export function DailyAutomation(){
  const {data,api,error,read,edit,trigger,busy,execute,project,message}=useDaily();
  const [selected,pick]=useState<string[]>([]);
  const [notice,report]=useState("");
  const retry=useRef<{signature:string;key:string}|null>(null);
  const consoleUrl=projectUrl("/orchestrator",project.id);
  if(!data)return <div className="wb-inner wb-body">{error?
    <Alert type="error" title={error} action={<Button onClick={read}>重试</Button>}/>:<Skeleton active/>}</div>;
  const {chosen,total}=selectedSummary(data.pending,selected);
  const available=Math.min(data.available_cents,data.remaining_daily_cents);
  async function decide(rows:Pending[],skip=false) {
    const choices=approvalItems(rows,skip);
    const signature=JSON.stringify(choices);
    if(retry.current?.signature!==signature)retry.current={signature,key:crypto.randomUUID()};
    const key=retry.current.key;
    const results=await execute(()=>api.approveDaily(key,choices));
    if(!results)return;
    retry.current=null;
    const failed=results.filter(r=>!r.success);
    report(failed.map(f=>f.run_id.slice(0,8)+" · "+f.reason).join(" / "));
    if(results.length>failed.length)void message.success(skip?"已跳过":"已通过 G1，请在运行控制台继续。未授权付费。");
    pick(prev=>prev.filter(id=>!rows.some(r=>r.step_id===id)));
    await read();
  }
  return <div className="wb-inner wb-body daily-page">
    <div className="wb-row">
      <div><p className="wb-kicker">{project.name} · 北京时间</p><h1>每日自动化</h1></div>
      <div className="wb-group"><Button disabled={busy} onClick={read}>刷新</Button>{trigger("立即试跑今日")}</div>
    </div>
    {error&&<Alert type="error" title={error}/>}
    <Progress data={data}/>
    <div className="daily-grid">
      <div className="daily-queues">
      <MixQueue data={data} pid={project.id} edit={edit}/>
      <section className="wb-panel daily-queue">
        <div className="wb-row"><h2>B 线待审批队列（G1 / BUDGET） · {data.pending.length}</h2>
          <span className="wb-muted">今日剩余额度 {money(data.remaining_daily_cents)}</span>
        </div>
        {notice&&<Alert type="warning" title={notice} closable={{onClose:()=>report("")}}/>}
        {!data.pending.length&&<div className="daily-empty">
          <strong>暂无待审批任务</strong><p>备料后将在这里展示趋势证据卡。</p>
          <Link className="wb-link" href={consoleUrl}>查看运行控制台 →</Link>
        </div>}
        {data.pending.map(row=>{
          const checked=chosen.some(c=>row.step_id===c.step_id);
          const code=row.recommendation;
          return <article key={row.step_id} data-selected={checked}>
            <div className="wb-row"><div className="wb-group">
              {edit&&canSelect(row)&&<Checkbox aria-label={"选择 "+row.run_id} checked={checked}
                disabled={busy||(!checked&&chosen.length>=20)}
                onChange={e=>pick(e.target.checked?[...selected,row.step_id]:selected.filter(id=>id!==row.step_id))}/>}
              <strong>{row.gate} · {code?notices[code]:row.goal}</strong>
              {code&&<span className="wb-tag" data-advice={code}>{code}</span>}
            </div><small>预计预留 {money(row.estimated_reserve_cents)}</small></div>
            <p className="daily-source">{row.source_url||row.goal}</p>
            <p>{row.evidence?.FACT?.evidence||row.reason}</p>
            {row.evidence&&<details><summary>查看趋势依据</summary>
              <dl>{Object.entries(row.evidence.FACT??{}).map(([k,v])=><div key={k}><dt>{k}</dt><dd>{String(v)}</dd></div>)}</dl>
              <span className="wb-muted">待核实 · {row.evidence.UNKNOWN?.join(" / ")||"无"}</span>
            </details>}
            <div className="wb-row">
              <Link className="daily-link" href={consoleUrl+"&runId="+row.run_id}>
                {row.gate==="BUDGET"?"逐条核对授权":"查看运行"} ↗</Link>
              {edit&&trendGate(row)&&<div className="wb-group">
                <Button size="small" disabled={busy} onClick={()=>decide([row],true)}>跳过</Button>
                {canSelect(row)&&<Button type="primary" size="small" disabled={busy}
                  onClick={()=>decide([row])}>通过 G1</Button>}
              </div>}
            </div>
          </article>;
        })}
        {edit&&data.pending.some(canSelect)&&<div className="daily-actions">
          <div className="wb-row"><span>已选 {chosen.length} 条 · 预计预留 <b>{money(total)}</b></span>
            <Popconfirm title={"确认通过 "+chosen.length+" 条趋势预评估？"}
              description="仅通过 G1，后续付费仍须逐条明确授权。" okText="确认通过" cancelText="返回"
              disabled={!chosen.length||busy||total>available} onConfirm={()=>decide(chosen)}>
              <Button type="primary" disabled={!chosen.length||busy||total>available}>批量批准</Button>
            </Popconfirm>
          </div>
          <small>{total>available?"预计金额超过项目可用余额或今日额度。":"仅通过趋势门禁，不扣费、不外发。"}</small>
        </div>}
      </section>
      </div>
      <Rules key={JSON.stringify(data.config)} config={data.config} editable={edit} busy={busy}
        save={async rules=>{
          if(await execute(()=>api.saveRules(rules))){void message.success("每日规则已保存");await read();}
        }}/>
    </div>
    <History data={data}/>
  </div>;
}

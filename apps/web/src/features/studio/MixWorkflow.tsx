import { Alert, App, Button, Input, InputNumber, Segmented, Select, Spin } from "antd";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { assetApi, categories, products, type Catalog, type Group } from "../assets/api";
import { canEdit } from "../video-tools/host-adapter";
import type { DecodeSegment, Source } from "../video-tools/live-host";
import type { Asset } from "../video-tools/types";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import { ShellIcon } from "../workbench/ShellIcon";
import { MixResults } from "./MixResults";
import {
  batchInput, draftInput, matchAdvice, matchLabel, post, routeId, segmentInput, segmentIssue, voices,
  type Batch, type Draft, type Preflight, type Segment, type Synthesis, type Voice,
} from "./logic";

type Reference = { file:Asset; source:Source };
type Data = { catalog:Catalog; groups:Group[]; latest:Preflight|null; current:Preflight|null; mixId?:string };
type Props = { reference?:Reference; kickoff:boolean };

export function MixWorkflow({reference, kickoff}: Props) {
  const {project, session} = useVideoTools();
  const params = useSearchParams();
  const [data, setData] = useState<Data>();
  const [failed, setFailed] = useState("");
  const [retry, refresh] = useState(0);
  const id = reference?.source.id;
  const version = reference?.file.versionId;
  const assetId = reference?.file.id;
  useEffect(() => {
    let active = true;
    async function load() {
      const api = assetApi(session.call);
      const [catalog, groups, latest] = await Promise.all([
        api.catalog(project.id), api.summary(project.id),
        id ? session.latestDecode(id) as Promise<Preflight|null> : null,
      ]);
      const mixId = routeId(params.get("mixId"));
      let runId = routeId(params.get("runId"));
      if (mixId && id && !runId) {
        const record = await session.workbench(project.id).dailyMix(mixId);
        if (record.mix_id !== mixId || record.research_item_id !== id || record.ref_asset_id !== assetId) {
          throw new Error("待审成片和参考片不一致。");
        }
        runId = record.run_id;
      }
      const current = id && runId && latest?.id !== runId
        ? await session.decodeVersion(id, runId) as Preflight : latest;
      for (const row of [latest, current]) {
        if (row && (row.item_id !== id || row.asset_version_id !== version)) {
          throw new Error("参考片版本已变更，请重新选择。");
        }
      }
      if (active) setData({catalog, groups, latest, current, mixId});
    }
    setFailed(""); setData(undefined);
    void load().catch(error => { if (active) setFailed(error.message || "读取混剪参数失败。"); });
    return () => { active = false; };
  }, [project.id, session, id, version, assetId, retry, params]);
  if (failed) return <Alert type="warning" title={failed} action={<Button onClick={() => refresh(n=>n+1)}>重试</Button>} />;
  if (!data) return <Spin size="small" />;
  return <MixForm key={id || "empty"} reference={reference} data={data} kickoff={kickoff} />;
}

function MixForm({reference, data, kickoff}: Props & {data:Data}) {
  const {project, session, execute, busy} = useVideoTools();
  const {message,modal} = App.useApp();
  const editor = canEdit(project.role);
  const [run, setRun] = useState(data.current);
  const [latestId, setLatestId] = useState(data.latest?.id ?? null);
  const [segments, setSegments] = useState(data.current?.segments.map(segmentInput) ?? []);
  const [duration, setDuration] = useState(data.current?.segments.at(-1)?.end_ms ?? 0);
  const [mode, setMode] = useState<Synthesis>(data.current?.synthesis_mode ?? "visual_first");
  const [product, setProduct] = useState(data.current?.product_code || "common");
  const pools = products(data.catalog, data.groups);
  const options = categories(data.catalog, data.groups);
  if (!options.some(o => o.value === "COMMON")) options.push({value:"COMMON",label:"通用"});
  const initialCategory = options.find(o => data.groups.some(g =>
    g.product_code === product && g.categories[o.value] > 0))?.value ?? options[0].value;
  const [category, setCategory] = useState(data.current?.segments[0]?.category_code || initialCategory);
  const [voice, setVoice] = useState<Voice>("muted");
  const [audio, setAudio] = useState("");
  const [rights, setRights] = useState("");
  const [content, setContent] = useState("");
  const [count, setCount] = useState<number|null>(1);
  const [dirty, setDirty] = useState(false);
  const [batch, setBatch] = useState<Batch>();
  const [working, setWorking] = useState("");
  const [active, setActive] = useState(false);
  const file = useRef<HTMLInputElement>(null);
  const triggered = useRef(false);
  const submitted = useRef<{signature:string;key:string}|null>(null);
  const item = reference?.source.id;
  const check = run && !dirty && (run.product_code || "common") === product && run.synthesis_mode === mode ? run : null;
  const historical = !!run && run.id !== latestId;
  const path = "/research-items/" + item + "/track-a";
  const canWrite = editor && !!reference && !busy && !working && !active;
  const warning = segments.length ? segmentIssue(segments, duration) : "";
  const validVoice = voice !== "own_audio" || !!audio && !!rights.trim();
  const ready = canWrite && check?.code === 0 && check.route !== "B" && !historical && validVoice
    && count !== null && Number.isInteger(count) && count >= 1 && count <= 10;
  const own = project.assets.filter(a => a.scope !== "reference_only" && a.projectId === project.id &&
    check?.inventory.some(row => row.asset_version_id === a.versionId) && Math.round(a.durationSec*1000)*30 >= Math.round(duration*.03)*1000);

  function keyFor(input:unknown) {
    const signature = JSON.stringify(input);
    if (signature !== submitted.current?.signature) submitted.current = {signature,key:crypto.randomUUID()};
    return submitted.current!.key;
  }

  function invalidate(clear = false) {
    setDirty(true); setBatch(undefined); setAudio(""); setRights("");
    if (clear) setSegments([]);
  }

  async function draft(automatic = false) {
    if (!canWrite || !reference) return;
    const chosen = automatic ? "visual_first" : mode;
    setWorking("draft");
    const result = await execute(() => post<Draft>(session, path+"/draft", draftInput(chosen,category,content)),
      {refreshProject:false});
    setWorking("");
    if (!result) return;
    if (result.asset_version_id !== reference.file.versionId || result.synthesis_mode !== chosen ||
      result.segments.length < 1 || result.segments.length > 60) return void message.error("拆解与参考片不一致。");
    invalidate();
    setMode(chosen); setDuration(result.duration_ms); setSegments(result.segments.map(segmentInput));
  }

  useEffect(() => {
    if (kickoff && reference && canWrite && !triggered.current) {
      triggered.current = true;
      void draft(true);
    }
  }, [kickoff, reference, canWrite]);

  async function preflight() {
    if (!canWrite || !reference || !segments.length || warning) return;
    const body = {
      asset_version_id:reference.file.versionId, previous_run_id:latestId, synthesis_mode:mode,
      product_code:product, segments:segments.map(segmentInput),
    };
    setWorking("check");
    const value = await execute(() => post<Preflight>(session,path,{...body,request_key:keyFor(body)}),
      {refreshProject:false});
    setWorking("");
    if (!value) return;
    if (value.item_id !== item || value.asset_version_id !== body.asset_version_id ||
      value.synthesis_mode !== mode || value.product_code !== product) return void message.error("预检版本不匹配，请刷新。");
    submitted.current = null;
    setRun(value); setLatestId(value.id); setDirty(false); setBatch(undefined); setAudio(""); setRights("");
  }

  function produce() {
    if (!ready || !item || !check || count === null) return;
    const input = batchInput(check, count, voice, audio, rights);
    modal.confirm({
      title:"确认生成 " + count + " 条混剪？",
      content:"预检 v"+check.version+" · "+segments.length+" 段 · "+voices[voice]+
        "。请确认参考与音源使用权限。若不重复的组合不足，将按可用数量生成。",
      okText:"确认生成",cancelText:"返回核对",
      async onOk() {
        setWorking("batch");
        const result = await execute(async () => {
          if (!check.route) {
            const confirmed = await session.routeDecode(item,check.id,"A") as Preflight;
            if (confirmed.id !== check.id || confirmed.route !== "A") throw new Error("预检确认失败。");
            setRun(confirmed);
          }
          return post<Batch>(session,"/track-a/runs/"+check.id+"/mixes/batch",
            {...input,request_id:keyFor([check.id,input])});
        }, {refreshProject:false});
        setWorking("");
        if (result) { submitted.current=null; setBatch(result); }
      },
    });
  }

  async function read(file:File) {
    if (file.size > 480000 || !/\.(srt|json)$/i.test(file.name)) return void message.warning("请选择 SRT 或 JSON 字幕文件。");
    try {
      const body = await file.text();
      if (body.length > 120000) throw new Error();
      setContent(body); invalidate(true);
    } catch { message.error("无法读取字幕文件，请检查编码与长度。"); }
  }

  function patch(index:number,part:Partial<DecodeSegment>) {
    invalidate();
    setSegments(rows=>rows.map((s,i)=>i===index ? {...s,...part} : s));
  }

  return <>
    <section className="v15-panel studio-card">
      <div className="studio-line">
        <h2><span>2</span>混剪设置</h2>
        <Link className="studio-link" href={"/assets?tab=media&projectId="+project.id}>管理素材 →</Link>
      </div>
      <div className="studio-settings">
        <div className="studio-field">
          <label>合成模式</label>
          <Segmented block disabled={!editor || busy || active} value={mode} onChange={v=>{
            setMode(v as Synthesis); invalidate(true);
          }} options={[
            {value:"voiceover_first",label:"按口播优先",icon:<ShellIcon name="audio"/>},
            {value:"visual_first",label:"按画面优先",icon:<ShellIcon name="clone"/>},
          ]}/>
        </div>
        <div className="studio-field">
          <label htmlFor="studio-product">产品池</label>
          <Select id="studio-product" value={product} disabled={!editor || busy || active}
            options={pools} onChange={v=>{
              setProduct(v);
              if(!segments.length) {
                const stocked=options.find(o=>data.groups.some(g=>g.product_code===v && g.categories[o.value]>0));
                if(stocked)setCategory(stocked.value);
              }
              invalidate();
            }}/>
        </div>
        <div className="studio-field">
          <label htmlFor="studio-category">默认分类</label>
          <Select id="studio-category" value={category} disabled={!editor || busy || active}
            options={options} onChange={v=>{setCategory(v); if (segments.length) {
              setSegments(rows=>rows.map(s=>({...s,category_code:v}))); invalidate();
            }}}/>
        </div>
        <div className="studio-field">
          <label htmlFor="studio-voice">音源</label>
          <Select id="studio-voice" value={voice} disabled={!editor || busy || active}
            options={Object.entries(voices).map(([value,label])=>({value,label}))} onChange={setVoice}/>
        </div>
      </div>
      {voice==="reference_audio" && <small className="studio-hint">仅抽取参考片原声音轨，画面 100% 使用可剪辑素材</small>}
      {voice==="own_audio" && <div className="studio-line">
        <Select aria-label="自有音源" value={audio || undefined} placeholder="预检后选择覆盖全片的可剪辑音源"
          className="studio-grow" disabled={!check || busy} options={own.map(a=>({value:a.versionId,label:a.name}))} onChange={setAudio}/>
        <Input aria-label="授权依据" placeholder="请填写音频授权依据" className="studio-grow" value={rights}
          disabled={busy} maxLength={300} onChange={e=>setRights(e.target.value)}/>
      </div>}
      {editor && <div className="studio-line">
        {mode==="voiceover_first" ? <>
          <Input.TextArea aria-label="口播台词" value={content} disabled={busy||active} className="studio-grow"
            placeholder={latestId ? "粘贴 SRT / sentences.json，留空复用上次拆解台词" : "粘贴 SRT 或 sentences.json"}
            autoSize={{minRows:2,maxRows:4}} maxLength={120000} onChange={e=>{setContent(e.target.value); invalidate(true);}} />
          <input type="file" hidden ref={file} accept=".srt,.json" onChange={e=>{
            const picked=e.target.files?.[0]; e.target.value=""; if(picked) void read(picked);
          }}/>
          <Button disabled={busy||active} onClick={()=>file.current?.click()}>上传字幕</Button>
        </> : <small className="v15-muted">按参考片的画面转场自动分段，支持 1–60 段。</small>}
        <Button type={segments.length ? "default":"primary"} loading={working==="draft"}
          disabled={!canWrite || mode==="voiceover_first" && !content.trim() && !latestId} onClick={()=>draft()}>
          {mode==="voiceover_first" && !content.trim() && latestId ? "复用拆解台词" : "生成草稿"}
        </Button>
      </div>}
    </section>
    <section className="v15-panel studio-card">
      <div className="studio-line">
        <h2><span>3</span>分段预检{segments.length>0 && <small>{segments.length} 段 · {duration/1000} 秒</small>}</h2>
        {editor && <Button type={!check && segments.length ? "primary" : "default"} onClick={preflight}
          loading={working==="check"} disabled={!canWrite || !segments.length || !!warning}>{check ? "重新预检" : "检查配片"}</Button>}
      </div>
      {!!segments.length ? <div className="studio-table">
        <table>
          <thead><tr><th>片段</th><th>起点（毫秒）</th><th>时长</th><th>分段内容</th><th>素材分类</th><th>配片结果</th><th>建议</th></tr></thead>
          <tbody>{segments.map((s,i)=>{
            const ms = (segments[i+1]?.start_ms ?? duration)-s.start_ms;
            const result = check?.segments[i];
            return <tr key={i}>
              <td>{String(i+1).padStart(2,"0")}</td>
              <td><InputNumber size="small" precision={0} value={s.start_ms} min={0} max={duration-1} aria-label={"片段起点 "+(i+1)}
                disabled={!canWrite || !i} onChange={n=>n!=null && patch(i,{start_ms:n})} /></td>
              <td>{(ms/1000).toFixed(2)} s</td>
              <td><Input size="small" aria-label={"片段内容 "+(i+1)} maxLength={1000} disabled={!canWrite}
                value={s.text} onChange={e=>patch(i,{text:e.target.value})} /></td>
              <td><Select size="small" aria-label={"片段分类 "+(i+1)} options={options} disabled={!canWrite}
                value={s.category_code} onChange={v=>patch(i,{category_code:v})}/></td>
              <Status row={result} catalog={data.catalog}/>
            </tr>;
          })}</tbody>
        </table>
      </div> : <small className="studio-empty">{editor ? "生成草稿后，可逐段核对时长、分类与匹配结果。" : "暂无预检记录"}</small>}
      {warning && <small className="studio-warning">{warning}</small>}
      {historical && <small className="studio-warning">历史预检仅供查看，重新预检后可生成新版本。</small>}
      {check?.route==="B" && <small className="studio-warning">此版本已转至复刻，如需混剪请重新预检。</small>}
      {editor && <div className="studio-line">
        <span className="studio-summary">
          {check ? "预检 v"+check.version+" · "+(check.code===0 ? "素材齐备" :
            check.segments.filter(s=>!s.mix_ok).length+" 段缺料") : "按可用组合去重配片"}
        </span>
        <div className="studio-actions">
          <label htmlFor="studio-count">混剪条数</label>
          <InputNumber id="studio-count" min={1} max={10} precision={0} disabled={busy||active} value={count} onChange={setCount}/>
          <Button type="primary" disabled={!ready} loading={working==="batch"} onClick={produce}>批量生成</Button>
        </div>
      </div>}
    </section>
    {run?.route==="A" && <MixResults key={run.id} run={run} historical={historical} setActive={setActive}
      batch={batch} target={run.id === data.current?.id ? data.mixId : undefined}/>}
  </>;
}

function Status({row,catalog}:{row?:Segment; catalog:Catalog}) {
  if (!row) return <><td>待预检</td><td>—</td></>;
  const match = row.match_source ?? (row.mix_ok ? row.substitute ? "fallback" : "exact" : "missing");
  return <>
    <td><span className="studio-match" data-match={match}>{matchLabel[match]}</span></td>
    <td>{row.reason ? matchAdvice(row.reason, catalog) : (row.candidates+" 条可选")}</td>
  </>;
}

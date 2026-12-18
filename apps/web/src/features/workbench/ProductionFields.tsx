import { Alert, Button } from "antd";
import { useEffect, useState } from "react";
import { authorizedAssets } from "../video-tools/host-adapter";
import type { LiveSession, DecodeRun, MixPage } from "../video-tools/live-host";
import type { Project } from "../video-tools/types";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import type { Detail, Waiting } from "./api";

export async function readProduction(form:FormData,run:Detail,project:Project,session:LiveSession) {
  const get = (key:string) => String(form.get(key)??"").trim();
  const step = get("production");
  if (step==="publish") return {publish_plan_id:get("target")};
  if (step==="preflight") {
    const segments = form.getAll("start_ms").map((ms,i)=>({
      start_ms:Number(ms),text:get("text"+i),role:get("role"+i),category_code:get("category_code"+i),
      visual:get("visual"+i),technique:get("technique"+i),evidence:get("evidence"+i),why_effective:get("why_effective"+i),
    }));
    const inventory = authorizedAssets(project).flatMap(asset=>{
      const category_code = get("stock"+asset.versionId);
      return category_code ? [{category_code,asset_version_id:asset.versionId}] : [];
    });
    return {preflight:{segments,inventory,previous_run_id:run.context_json.prior_preflight || get("previous") || null}};
  }
  if (step==="mix") {
    const shots = form.getAll("slot").map(id=>({slot:Number(id),asset_version_id:get("clip"+id),start_ms:Number(get("start"+id))}));
    return {mix:{shots,confirmed:form.has("confirmed"),previous_mix_id:get("previous")||null,
      audio_version_id:get("audio")||null,audio_rights:get("rights")||null}};
  }
  if (step==="storyboard") {
    const pack=project.pack_config;
    return {storyboard:{brief_confirmed:form.has("confirmed"),asset_version_ids:form.getAll("clip"),
      brief:{product:project.product,claims:project.claims,forbidden:[...new Set([...project.forbidden,...(pack.banned_words??[])])],
        audience:get("audience"),language:get("language"),duration_sec:Number(get("seconds")),aspect_ratio:"9:16",content_format:get("format")}}};
  }
  if (step==="render") return {render:{script_version_id:get("target"),confirmed:form.has("confirmed")}};
  if (step==="title_rewrite") {
    const candidate_id = get("target");
    const quote = await session.titles(project.id).rewrites(candidate_id,AbortSignal.timeout(15000));
    return {title_rewrite:{candidate_id,direction:get("direction"),digest:quote.digest}};
  }
  throw Error("无法识别此步骤。");
}

export function ProductionFields({run,waiting:w}:{run:Detail;waiting:Waiting}) {
  const { project,session } = useVideoTools();
  const ctx=run.context_json, outputs=ctx.outputs, key=w.step;
  const [options,setOptions]=useState<[string,string][]>([]);
  const [mix,setMix]=useState<MixPage>();
  const [last,setLast]=useState<DecodeRun>();
  const [count,setCount]=useState(1);
  const [error,setError]=useState("");
  const [advanced,setAdvanced]=useState(false);
  const [audio,setAudio]=useState("");
  const pool=authorizedAssets(project);
  const ref=ctx.source?.research_item_id;
  useEffect(()=>{
    const ctl = new AbortController();
    const signal = ctl.signal;
    async function load() {
      if (key==="publish") {
        const {plans}=await session.publishing(project.id).load(signal);
        setOptions(plans.filter(p=>p.output_version_id===ctx.delivery && p.status==="confirmed")
          .map(p=>[p.id,p.account+" · "+p.title+" · "+p.id.slice(0,8)]));
      } else if (key==="preflight" && ref) {
        const row=await session.latestDecode(ref);
        if (!signal.aborted && row) { setLast(row); setCount(row.segments.length); }
      } else if (key==="mix" && outputs?.preflight) {
        setMix(await session.mixes(outputs.preflight,0,signal));
      } else if (key==="title_rewrite") {
        const {candidates}=await session.titles(project.id).load(signal);
        setOptions(candidates.filter(c=>c.output_version_id===ctx.delivery && ["selected","active"].includes(c.status))
          .map(c=>[c.id,c.title+" · v"+c.version]));
      } else if (key==="render" && outputs?.analysis) {
        const {runs}=await session.storyboards(outputs.analysis,0,100);
        setOptions(runs.filter(r=>r.id===outputs.storyboard && r.status==="confirmed" && r.latest)
          .map(r=>[r.latest!.id,"已锁定分镜 v"+r.latest!.version+" · "+r.latest!.id.slice(0,8)]));
      }
    }
    load().catch(e=>{if(!signal.aborted)setError(e.message);});
    return ()=>ctl.abort();
  },[session,project.id,ctx.delivery,outputs,key,ref]);
  const target = ({publish:"已确认发布计划",render:"已锁定分镜",title_rewrite:"候选标题"} as Record<string,string>)[key];
  return <>
    {error && <Alert type="error" title={error}/>}
    {w.gate!=="G3" && <label><input type="checkbox" checked={advanced} onChange={e=>setAdvanced(e.target.checked)}/>仅使用高级补充输入</label>}
    {!advanced && <>
      <input type="hidden" name="production" value={key}/>
      {target && <label>{target}<select name="target" required defaultValue="">
        <option value="">请选择{target}</option>
        {options.map(([id,text])=><option key={id} value={id}>{text}</option>)}
      </select>
      {!options.length && <small>请先在业务页面确认对应版本，再刷新编排台。</small>}</label>}
      {key==="title_rewrite" && <label>改写方向<select name="direction">
        <option value="natural">口语化</option><option value="scene">使用场景</option>
        <option value="contrast">反差</option><option value="story">故事</option></select></label>}
      {key==="storyboard" && <>
        <p>{project.product} · {project.claims.join("、") || "请先维护已核实卖点"}</p>
        <div className="wb-field-grid">
          <label>目标人群<input required name="audience"/></label>
          <label>语言<input required name="language" defaultValue={project.pack_config.locale}/></label>
          <label>时长（秒）<input type="number" min={1} max={60} name="seconds" required/></label>
          <label>内容形式<select name="format"><option value="demo">演示</option>
            <option value="ugc">用户体验</option><option value="talking_head">口播</option></select></label>
        </div>
        <label>可剪辑素材（可多选）<select multiple required name="clip">
          {pool.map(a=><option key={a.id} value={a.versionId}>{a.name}</option>)}</select></label>
      </>}
      {key==="preflight" && <div className="wb-stack" key={last?.id??"new"}>
        <input type="hidden" name="previous" value={last?.id??""}/>
        {Array.from({length:count},(_,i)=>{
          const part=last?.segments[i];
          return <details key={i} open><summary>归因片段 {i+1}</summary>
            <div className="wb-field-grid">
              <label>起点（毫秒）<input name="start_ms" type="number" min={0} required defaultValue={part?.start_ms??(i===0?0:undefined)}/></label>
              <label>类别代码<input required name={"category_code"+i} pattern="[A-Z][A-Z0-9_]{0,15}" defaultValue={part?.category_code} placeholder="大写字母开头"/></label>
              <label>角色<select name={"role"+i} defaultValue={part?.role}>{["钩子","铺垫","背书","对比","使用","CTA"].map(s=><option key={s}>{s}</option>)}</select></label>
              <label>依据<select name={"evidence"+i} defaultValue={part?.evidence}>{["视觉","台词","数据"].map(s=><option key={s}>{s}</option>)}</select></label>
              {(["text","visual","technique","why_effective"] as const).map((field,j)=><label key={field}>
                {["台词","画面","手法","有效原因"][j]}<input name={field+i} required defaultValue={part?.[field]}/></label>)}
            </div>
          </details>;
        })}
        <div className="wb-group"><Button disabled={count>=60} onClick={()=>setCount(count+1)}>添加片段</Button>
          <Button disabled={count<=1} onClick={()=>setCount(count-1)}>删除末段</Button></div>
        <p>库存类别代码 · 留空表示不参与配片</p>
        {pool.map(a=><label key={a.id}>{a.name}<input pattern="[A-Z][A-Z0-9_]{0,15}" name={"stock"+a.versionId}
          defaultValue={last?.inventory.find(item=>item.asset_version_id===a.versionId)?.category_code}/></label>)}
      </div>}
      {key==="mix" && <>
        <input type="hidden" name="previous" value={mix?.latest_id??""}/>
        {mix?.segments.map(s=><div className="wb-field-grid" key={s.slot}>
          <input type="hidden" name="slot" value={s.slot}/>
          <label>片段 {s.slot} · {s.category_code}<select name={"clip"+s.slot} required defaultValue=""><option value="">选择素材</option>
            {pool.filter(a=>s.candidates.includes(a.versionId)).map(a=><option key={a.id} value={a.versionId}>{a.name}</option>)}</select></label>
          <label>入点（毫秒）<input type="number" name={"start"+s.slot} min={0} required defaultValue={0}/></label>
        </div>)}
        <label>原声音轨<select name="audio" value={audio} onChange={e=>setAudio(e.target.value)}>
          <option value="">静音</option>{pool.map(a=><option key={a.id} value={a.versionId}>{a.name}</option>)}</select></label>
        {audio && <label>音频授权依据<input name="rights" required/></label>}
      </>}
      {["render","storyboard","mix"].includes(key) &&
        <label><input name="confirmed" type="checkbox" required/>{key==="render"?"确认使用锁定分镜静音渲染":key==="mix"?"确认逐段配片、商品与音频用途":"确认简报、卖点、禁词及所选素材"}</label>}
    </>}
  </>;
}

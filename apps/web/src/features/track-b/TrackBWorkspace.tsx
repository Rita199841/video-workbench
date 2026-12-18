"use client";

import { Alert, Button, Empty, Select, Spin } from "antd";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";
import { authorizedAssets, scopes } from "../video-tools/host-adapter";
import type { Asset } from "../video-tools/types";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import { HypitRender } from "../viral-clone/HypitRender";
import { projectUrl } from "../workbench/api";
import { SlotEditor } from "./SlotEditor";
import type { Preset, StudioStory } from "./slots";

interface Props {
  source: ReactNode;
  reference?: Asset;
  refresh: number;
  onRefresh: () => void;
}

function DeliveryTimeline({ renderId }: {renderId: string | null}) {
  const { session, project } = useVideoTools();
  const [data, setData] = useState<{render_id: string; story: StudioStory}>();
  const [error, fail] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    session.studioTimeline(project.id, renderId, controller.signal).then(row => {
      if (controller.signal.aborted) return;
      if (row.story.project_id !== project.id || !row.story.latest ||
          (renderId !== null && row.render_id !== renderId)) throw new Error("请核对成片与项目。");
      setData(row);
    }).catch(e => { if (!controller.signal.aborted) fail(e.message); });
    return () => controller.abort();
  }, [session, project.id, renderId]);
  return <section className="tb-block">
    <div className="vt-row"><h2>B 线 · 成片时间线与返修</h2>
      <Link className="wb-link" href={projectUrl("/tools/viral-clone",project.id)}>返回制作台</Link>
    </div>
    {error ? <Alert type="warning" title={error} /> : !data ? <Spin/> :
      <HypitRender session={session} story={data.story} script={data.story.latest} initialRenderId={data.render_id}/>}
  </section>;
}

export function TrackBWorkspace(props: Props) {
  const params = useSearchParams();
  const { project } = useVideoTools();
  const renderId = params.get("renderId");
  if (params.get("view") === "timeline")
    return <DeliveryTimeline key={JSON.stringify([project.id,renderId])} renderId={renderId}/>;
  const version = props.reference?.versionId;
  return <Studio {...props} key={version ?? "empty"}
    initialPreset={params.get("preset") === "element-swap" ? "element-swap" : "viral-clone"} />;
}

function Studio({source, reference, refresh, onRefresh, initialPreset}: Props & {initialPreset: Preset}) {
  const { project, session, busy } = useVideoTools();
  const [scripts, load] = useState<StudioStory[]>([]);
  const [chosen, choose] = useState("");
  const [offset, page] = useState(0);
  const [loading, wait] = useState(false);
  const [error, fail] = useState("");
  const [preset, setPreset] = useState<Preset>(initialPreset);
  const version = reference?.versionId;
  useEffect(() => {
    if (!version) return;
    const controller = new AbortController();
    wait(true); fail("");
    session.studioStories(project.id,version,offset,controller.signal).then(rows => {
      if (controller.signal.aborted) return;
      if (rows.some(row => row.project_id !== project.id || row.reference_version_id !== version ||
          row.status !== "confirmed" || row.latest?.run_id !== row.id || !row.latest?.shots.length))
        throw new Error("锁定记录与项目或参考版本不一致。");
      load(rows);
    }).catch(e => {
      if (!controller.signal.aborted) { load([]); fail(e.message); }
    }).finally(() => { if (!controller.signal.aborted) wait(false); });
    return () => controller.abort();
  }, [session, project.id, version, offset, refresh]);
  const story = scripts.find(s => s.id === chosen) ?? scripts[0];
  const pool = authorizedAssets(project).filter(a => story?.asset_version_ids.includes(a.versionId));
  const left = <>
    <section className="tb-block">
      <Link className="wb-link" href={projectUrl("/tools/viral-clone",project.id)+"&view=timeline"}>
        查看项目最新成片与时间线 ↗
      </Link>
      <div className="vt-row"><h3>锁定分镜</h3>
        <Button size="small" disabled={busy || loading || !version} onClick={()=>{page(0); choose(""); onRefresh();}}>刷新</Button>
      </div>
      {story && <Select aria-label="锁定脚本版本" value={story.id} disabled={busy || loading} onChange={choose}
        options={scripts.map(row=>({value:row.id,label:"分镜 v"+row.latest.version+" · "+row.latest.shots.length+" 镜 · "+row.id.slice(0,8)}))}/>}
      {!!(offset || scripts.length === 20) && <div className="vt-row">
        <Button size="small" disabled={busy || loading || !offset} onClick={()=>page(offset-20)}>较新分镜</Button>
        <Button size="small" disabled={busy || loading || scripts.length < 20} onClick={()=>page(offset+20)}>较早分镜</Button>
      </div>}
    </section>
    {source}
    <section className="tb-block">
      <h3>商品 Brief · {project.product}</h3>
      <span>卖点　{project.claims.join("、") || "待补充"}</span>
      <span>禁词　{[...new Set([...project.forbidden, ...project.pack_config.banned_words ?? []])].join("、") || "未设置"}</span>
    </section>
    <section className="tb-block">
      <h3>{story ? "锁稿授权素材" : "项目可剪辑素材"} · {(story ? pool : authorizedAssets(project)).length}</h3>
      {(story ? pool : authorizedAssets(project)).map(a=><div key={a.versionId} className="vt-stack">
        <b>{a.name}</b><span className="vt-muted">{scopes[a.scope]} · {a.durationSec} 秒</span>
      </div>)}
    </section>
  </>;
  return <>
    <div className="tb-header vt-inline">
      <strong className="tb-brand">B 线制作台</strong>
      <Button disabled={busy} type={preset === "viral-clone" ? "primary" : "default"}
        aria-pressed={preset === "viral-clone"} onClick={()=>setPreset("viral-clone")}>爆款结构复刻（实拍为主）</Button>
      <Button disabled={busy} type={preset === "element-swap" ? "primary" : "default"}
        aria-pressed={preset === "element-swap"} onClick={()=>setPreset("element-swap")}>老片 / 授权片换元素 · 预检</Button>
      <span className="vt-muted">切换预设将重置本次试配</span>
    </div>
    {story && reference && !loading ? <SlotEditor key={story.latest.id + preset}
      {...{story,reference,left,preset,pool}}/> :
      <div className="tb-library"><aside className="tb-source">{left}</aside>
        <section className="vt-empty-wrap">{loading ? <Spin/> :
          error ? <Alert type="error" title={error}/> :
          <Empty description={offset ? "没有更早的分镜，请返回较新分镜。" : reference ?
            "从左侧「AI 智能拆解」查看或确认拆解，完成原创分镜并锁稿后，按真实镜头时长配置槽位。" :
            "请登记来源并绑定本项目的参考 MP4。"} />}</section>
      </div>}
  </>;
}

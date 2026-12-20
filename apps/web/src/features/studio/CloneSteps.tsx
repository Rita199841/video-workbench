import { Alert, Button, Select, Spin } from "antd";
import { useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";

import { canEdit } from "../video-tools/host-adapter";
import type { Source } from "../video-tools/live-host";
import type { Asset } from "../video-tools/types";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import type { StudioStory } from "../track-b/slots";
import { VideoAnalysis } from "../viral-clone/VideoAnalysis";
import { HypitRender } from "../viral-clone/HypitRender";

interface Props {
  reference?: {file:Asset; source:Source};
  kickoff:boolean;
}

export function CloneSteps({reference,kickoff}:Props) {
  const {project, session, busy} = useVideoTools();
  const params = useSearchParams();
  const scriptId = params.get("scriptVersionId");
  const storyId = params.get("source")==="storyboard" ? params.get("runId") : undefined;
  const analysisId = params.get("analysisId") ?? undefined;
  const renderId = params.get("renderId") ?? undefined;
  const version = reference?.file.versionId;
  const editor = canEdit(project.role);
  const [dialog, open] = useState(kickoff);
  const [loading, pending] = useState(false);
  const [stories, setStories] = useState<StudioStory[]>([]);
  const [selected, select] = useState<string>();
  const [refresh, reload] = useState(0);
  const [issue, setIssue] = useState("");
  const story = stories.find(s=>s.id===selected);
  const [requested, setRequested] = useState(storyId);

  useEffect(()=>{
    if (kickoff) open(true);
  },[kickoff]);

  useEffect(()=>{
    if (!version) return;
    const controller = new AbortController();
    const {signal} = controller;
    async function load(id:string) {
      const rows:StudioStory[] = [];
      const linked = renderId ? await session.studioTimeline(project.id,renderId,signal) : undefined;
      if (linked && (linked.render_id!==renderId || linked.story.reference_version_id!==id)) {
        throw new Error("成片与参考片不一致。");
      }
      for (;;) {
        const page = await session.studioStories(project.id,id,rows.length,signal);
        if (signal.aborted) return;
        if (page.some(s=>s.project_id!==project.id || s.reference_version_id!==id ||
          s.status!=="confirmed" || !s.latest || s.latest.run_id!==s.id)) {
          throw new Error("分镜与当前参考片不一致。");
        }
        rows.push(...page);
        if (page.length<20) break;
      }
      let matching: StudioStory|undefined;
      if (requested) {
        matching = rows.find(s=>s.id===requested);
        if (!matching || requested === storyId && (scriptId && matching.latest.id!==scriptId ||
          analysisId && matching.analysis_id!==analysisId)) {
          throw new Error("锁稿版本已变化，请从脚本库重新选择。");
        }
      } else if (linked) matching = rows.find(s=>s.id===linked.story.id);
      else if (analysisId) matching = rows.find(s=>s.analysis_id===analysisId);
      else matching = rows[0];
      if (signal.aborted) return;
      setStories(rows);
      select(matching?.id);
    }
    pending(true); setIssue("");
    void load(version).catch(error=>{
      if (!signal.aborted) setIssue(error.message || "获取锁定分镜失败。");
    }).finally(()=>{if (!signal.aborted) pending(false);});
    return ()=>controller.abort();
  },[session, project.id, version, analysisId, scriptId, storyId, requested, renderId, refresh]);

  function close(id?:string) {
    open(false);
    setRequested(id ?? selected);
    reload(n=>n+1);
  }

  return <>
    <section className="v15-panel studio-card">
      <div className="studio-line">
        <h2><span>2</span>AI 拆解与原创脚本</h2>
        {loading && <Spin size="small"/>}
        <div className="studio-actions">
          {stories.length>0 && <Select aria-label="锁定分镜" value={selected} placeholder="选择已锁定分镜"
            disabled={busy||loading} onChange={select} options={stories.map(s=>({
              value:s.id,label:"分镜 v"+s.latest.version+" · "+s.latest.shots.length+" 镜 · "+
                new Date(s.created_at).toLocaleString("zh-CN"),
            }))}/>}
          <Button type={story ? "default":"primary"} disabled={!reference || busy}
            onClick={()=>open(true)}>{editor ? "拆解与分镜锁稿" : "查看拆解记录"}</Button>
        </div>
      </div>
      <small className="v15-muted">{story ?
        "已锁定分镜 v"+story.latest.version+" · "+story.latest.shots.length+" 镜 · "+story.brief.duration_sec+" 秒" :
        analysisId ? "已带入脚本库的拆解记录，确认原创分镜后即可制作。" :
        "分析参考片，编写原创脚本并逐镜锁稿。每次外发前需确认内容与费用。"}</small>
      {issue && <Alert type="warning" title={issue} action={<Button onClick={()=>reload(n=>n+1)}>重试</Button>}/>}
    </section>
    {story && !issue && !loading ?
      <HypitRender key={story.id} session={session} story={story} script={story.latest} initialRenderId={renderId}/> :
      <>
        <section className="v15-panel studio-card">
          <div className="studio-line">
            <h2><span>3</span>制作渲染</h2>
            {editor && <Button disabled>一键制作渲染</Button>}
          </div>
          <small className="v15-muted">锁稿后，使用项目内可剪辑素材制作竖屏成片。</small>
        </section>
        <section className="v15-panel studio-card">
          <h2><span>4</span>成片预览与审核</h2>
          <small className="v15-muted">制作完成后在此预览，通过审核或标记问题并退回重做。</small>
        </section>
      </>}
    {dialog && reference && <VideoAnalysis session={session} itemId={reference.source.id} asset={reference.file}
      initialAnalysisId={story?.analysis_id ?? analysisId} onLocked={close} close={()=>close()}/>}
  </>;
}

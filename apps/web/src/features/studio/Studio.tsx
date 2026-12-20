"use client";

import { Alert, Button, Input, Select, Spin } from "antd";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState, type MutableRefObject } from "react";

import { canEdit } from "../video-tools/host-adapter";
import type { Asset } from "../video-tools/types";
import type { Source } from "../video-tools/live-host";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import { AutomationButton } from "../workbench/AutomationButton";
import { ShellIcon } from "../workbench/ShellIcon";
import { downloadLabel, startDownload, waitDownload, type DownloadJob } from "../workbench/downloads";
import { PendingReview } from "./PendingReview";
import { CloneSteps } from "./CloneSteps";
import { MixWorkflow } from "./MixWorkflow";
import { locate, localSource, referenceLink, references, routeId, studioPath, type StudioTab } from "./logic";
import "./studio.css";

const tabs = { mix: "混剪", clone: "复刻" };

export function Studio() {
  const { project } = useVideoTools();
  const params = useSearchParams();
  const mode = params.get("tab") === "clone" ? "clone" : "mix";
  const downloaded = useRef<string | null>(null);
  if (params.get("review")==="next") return <PendingReview tab={mode}/>;
  return <StudioProject key={project.id + ":" + params.toString()} tab={mode} downloaded={downloaded} />;
}

function StudioProject({tab, downloaded}: {tab: StudioTab; downloaded: MutableRefObject<string|null>}) {
  const { project, host, session, execute, busy } = useVideoTools();
  const params = useSearchParams();
  const router = useRouter();
  const editor = canEdit(project.role);
  const files = references(project);
  const requested = params.get("refAssetId");
  const initialUrl = params.get("url") ?? "";
  const file = requested ? files.find(a => [a.id,a.versionId].includes(requested))
    : initialUrl || params.has("researchItemId") || params.has("mixId") || params.has("renderId") ? undefined : files[0];
  const [source, setSource] = useState<Source>();
  const [issue, setIssue] = useState("");
  const [url, setUrl] = useState(initialUrl);
  const [job, setJob] = useState<DownloadJob>();
  const [finding, setFinding] = useState(false);
  const [automatic, setAutomatic] = useState(() => !!file && downloaded.current === project.id+":"+file.id);
  const picker = useRef<HTMLInputElement>(null);
  const controller = useRef<AbortController | null>(null);
  const last = useRef<{url:string; key:string} | null>(null);
  const itemId = params.get("researchItemId");
  const pendingId = !requested && !params.has("mixId") && !params.has("renderId") ? itemId : null;
  const [lookingUp, setLookingUp] = useState(!!pendingId && !initialUrl);
  const [waiting, setWaiting] = useState<Source>();
  const matched = waiting && waiting.source_url === url.trim() ? waiting : undefined;

  useEffect(() => {
    if (!pendingId || initialUrl) return;
    let active = true;
    async function load() {
      const limit = 100;
      for (let offset = 0; active; offset += limit) {
        const page = await session.waitingSources(project.id, offset, limit);
        if (!active) return;
        const row = page.find(item => item.id === pendingId && item.project_id === project.id &&
          !item.asset_version_id && item.status === "waiting_input");
        if (row && referenceLink(row.source_url)) {
          setWaiting(row);
          setUrl(row.source_url);
          return;
        }
        if (page.length < limit) throw new Error("待绑定的参考项已变化，请从热点采集重新打开。");
      }
    }
    void load().catch(error => { if (active) setIssue(error.message || "无法获取待绑定参考项。"); })
      .finally(() => { if (active) setLookingUp(false); });
    return () => { active = false; };
  }, [pendingId, initialUrl, project.id, session]);

  useEffect(() => {
    downloaded.current = null;
    return () => { controller.current?.abort(); };
  }, [downloaded]);
  useEffect(() => {
    if (requested) return;
    const abort = new AbortController();
    async function resolve() {
      const render = routeId(params.get("renderId"));
      const mix = routeId(params.get("mixId"));
      if (!render && !mix) return;
      const ref = render && tab==="clone"
        ? (await session.studioTimeline(project.id,render,abort.signal)).story.reference_version_id
        : mix && tab==="mix" ? (await session.workbench(project.id).dailyMix(mix)).ref_asset_id : "";
      if (abort.signal.aborted) return;
      if (!ref) throw new Error("成片与制作方式不一致。");
      const next = new URLSearchParams(params.toString());
      next.set("projectId",project.id); next.set("refAssetId",ref);
      router.replace("/studio?"+next,{scroll:false});
    }
    void resolve().catch(e=>{if(!abort.signal.aborted) setIssue(e.message || "无法定位此成片。");});
    return ()=>abort.abort();
  },[requested, params, tab, session, router, project.id]);
  useEffect(() => {
    if (!file) return;
    let active = true;
    session.boundSource(project.id, file.versionId).then(item => {
      if (item.project_id !== project.id || item.asset_version_id !== file.versionId ||
        itemId && item.id !== itemId) throw new Error("参考版本与来源不一致，请重新选择参考片。");
      if (active) setSource(item);
    }).catch(error => { if (active) setIssue(error.message || "无法读取参考记录"); });
    return () => { active = false; };
  }, [project.id, session, file?.versionId, itemId]);

  function select(id: string) {
    router.replace(studioPath(project.id, tab, id), {scroll:false});
  }

  async function upload(mp4: File) {
    if (!editor || busy || finding || lookingUp) return;
    const result = await execute(() => host.bindReference(project.id, matched?.source_url ?? localSource(), mp4));
    if (result) select(result.versionId);
  }

  async function download() {
    const link = url.trim();
    if (!editor || !referenceLink(link) || busy || lookingUp || controller.current) return;
    const abort = new AbortController();
    controller.current = abort;
    setFinding(true);
    setJob(undefined);
    setIssue("");
    try {
      if (last.current?.url !== link) last.current = { url: link, key: crypto.randomUUID() };
      const queued = await startDownload(session, project.id, {
        url:link, request_id:last.current.key, research_item_id:matched?.id,
      });
      abort.signal.throwIfAborted();
      setJob(queued);
      const done = await waitDownload(session, queued.id, abort.signal, setJob);
      last.current = null;
      if (done.status !== "succeeded" || !done.asset_id || done.project_id !== project.id) {
        throw new Error(done.error || "下载未完成，请检查来源。");
      }
      const loaded = await execute(async () => true);
      if (abort.signal.aborted || !loaded) return;
      if (file?.id === done.asset_id) {
        setAutomatic(true);
      } else {
        downloaded.current = project.id + ":" + done.asset_id;
        router.replace(studioPath(project.id, tab, done.asset_id), {scroll:false});
      }
    } catch (error) {
      if (!abort.signal.aborted) setIssue(error instanceof Error ? error.message : "下载失败，请重试。");
    } finally {
      controller.current = null;
      if (!abort.signal.aborted) setFinding(false);
    }
  }

  const bound = source && file && source.asset_version_id === file.versionId ? {source, file} : undefined;
  const kickoff = editor && automatic;
  const label = (asset: Asset) => asset.name + "  ·  " + asset.durationSec.toFixed(1) + " 秒  ·  " + asset.versionId.slice(0,8);
  return <div className="v15-page studio-page">
    <header className="v15-head">
      <div className="studio-title">
        <h1>视频制作</h1>
        <nav className="v15-tabs" role="tablist" aria-label="制作方式">
          {(["mix","clone"] as const).map(key =>
            <Link role="tab" className="v15-tab" key={key} aria-selected={key === tab}
              href={studioPath(project.id,key,file?.versionId) + (pendingId ? "&researchItemId="+encodeURIComponent(pendingId) : "")}>
              {tabs[key]}
            </Link>)}
        </nav>
      </div>
      <AutomationButton />
    </header>
    <section className="v15-panel studio-card">
      <div className="studio-line">
        <h2><span>1</span>导入参考</h2>
        {bound ? <small className="studio-flag">已绑定 · 仅作参考</small> :
          matched ? <small className="studio-flag">来自热点采集 · 待绑定</small> :
          <small className="v15-muted">项目内 {files.length} 条参考片</small>}
      </div>
      <div className={editor ? "studio-sources" : undefined}>
        <div className="studio-field">
          <label htmlFor="studio-file"><ShellIcon name="assets" />本地参考</label>
          <div className="studio-line">
            <Select id="studio-file" className="studio-grow" placeholder="参考路径、文件名或素材 ID" value={file?.versionId}
              disabled={busy || finding} notFoundContent="未找到项目参考片，请选择本地 MP4"
              showSearch={{filterOption:(input,option) => !!option && locate(option.asset,input)}}
              onSelect={id => select(id)}
              options={files.map(asset => ({asset, label:label(asset), value:asset.versionId}))} />
            {editor && <>
              <input hidden ref={picker} type="file" accept=".mp4,video/mp4" onChange={event => {
                const chosen = event.target.files?.[0]; event.target.value = ""; if (chosen) void upload(chosen);
              }} />
              <Button disabled={busy || finding || lookingUp} onClick={() => picker.current?.click()}>选择 MP4</Button>
            </>}
          </div>
        </div>
        {editor && <div className="studio-field">
          <label htmlFor="studio-link"><ShellIcon name="research" />链接参考</label>
          <div className="studio-line">
            <Input id="studio-link" className="studio-grow" type="url" placeholder="粘贴已获授权的视频链接"
              value={url} allowClear disabled={busy || finding || lookingUp}
              status={url.trim() && !referenceLink(url) ? "error" : undefined} onChange={e => setUrl(e.target.value)} />
            <Button disabled={!referenceLink(url) || busy || lookingUp} loading={finding || lookingUp} onClick={download}>
              {finding && job ? downloadLabel(job) : "↓ TokFetch 下载并拆解"}
            </Button>
          </div>
        </div>}
      </div>
      {file && !bound && !issue && <Spin size="small" />}
      {requested && !file && <Alert type="warning" title="当前项目中没有这条参考片，请重新选择。" />}
      {issue && <Alert type="warning" title={issue} />}
      {job && !finding && job.status === "succeeded" && <small className="studio-flag">{downloadLabel(job)}</small>}
    </section>
    {file && !bound && !issue ? null : tab === "mix" ? <MixWorkflow reference={bound} kickoff={kickoff} /> :
      <CloneSteps reference={bound} kickoff={kickoff} />}
  </div>;
}

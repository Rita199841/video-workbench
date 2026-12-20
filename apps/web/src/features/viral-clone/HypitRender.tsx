"use client";

import { Button, Select, Spin } from "antd";
import { useCallback, useEffect, useRef, useState } from "react";

import { DeliveryLinks } from "../studio/DeliveryLinks";
import { canEdit } from "../video-tools/host-adapter";
import type { LiveSession, RenderFile, RenderPage, RenderRun, Soundtrack, StoryRun, StoryVersion } from "../video-tools/live-host";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import { ReviewPanel } from "./ReviewPanel";
import { SoundtrackFields } from "./SoundtrackFields";
import "./hypit-render.css";

const pageSize = 10;
const labels = {
  queued: "排队中", running: "渲染中", waiting_review: "待人工审核", failed: "制作失败",
  changes_requested: "已退回", approved: "已通过",
};

function title(run: RenderRun) {
  return "成片 v" + run.delivery_version + " · " + labels[run.review_status ?? run.status] +
    (run.audio_mode === "voiced" ? " · 有声 " + run.word_count + " 词" : " · 静音");
}
const extensions = { video: "mp4", project: "zip", svml: "svml" };

function processing(run: RenderRun) {
  return run.status === "queued" || run.status === "running";
}

interface ArtifactProps {
  session: LiveSession;
  run: RenderRun;
  editor: boolean;
  story: StoryRun;
  canRevise: boolean;
  selectRun: (id: string) => void;
  update: (run: RenderRun) => void;
}

function Artifacts({ session, run, editor, story, canRevise, selectRun, update }: ArtifactProps) {
  const controller = useRef<AbortController | null>(null);
  const [loading, setLoading] = useState<RenderFile | "preview">();
  const [preview, setPreview] = useState("");
  const [error, setError] = useState("");

  useEffect(() => () => {
    controller.current?.abort();
    if (preview) URL.revokeObjectURL(preview);
  }, [preview]);

  async function read(action: RenderFile | "preview") {
    if (controller.current || (action !== "preview" && action !== "video" && !editor)) return;
    const file = action === "preview" ? "video" : action;
    const task = new AbortController();
    controller.current = task;
    setLoading(action);
    setError("");
    try {
      if (file === "project") {
        await session.downloadProject(run, task.signal);
        return;
      }
      const blob = await session.renderFile(run, file, task.signal);
      if (task.signal.aborted) return;
      const url = URL.createObjectURL(blob);
      if (action === "preview") {
        setPreview(url);
      } else {
        const link = document.createElement("a");
        link.href = url;
        link.download = "hypit-" + run.id + "-v" + run.delivery_version + "." + extensions[file];
        link.click();
        window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      }
    } catch (e) {
      if (!task.signal.aborted) setError(e instanceof Error && !(e instanceof TypeError)
        ? e.message : "文件读取失败，请检查连接并刷新任务。");
    } finally {
      controller.current = null;
      if (!task.signal.aborted) setLoading(undefined);
    }
  }

  function button(action: RenderFile | "preview", label: string) {
    return <Button id={"vt-render-" + action} size="small" type={action === "preview" ? "primary" : "default"}
      disabled={!!loading} loading={loading === action} onClick={() => read(action)}>{label}</Button>;
  }

  return <>
    <div className="vt-inline">
      {button("preview", "预览审核片")}
      {button("video", "下载 MP4")}
    </div>
    {run.output_version_id && run.selected_output_version_id===run.output_version_id &&
      <DeliveryLinks outputId={run.output_version_id}/>}
    {error && <span role="alert" className="vt-danger">{error}</span>}
    {preview && <ReviewPanel session={session} run={run} story={story} video={preview}
      title={title(run)} canRevise={canRevise} update={update} selectRun={selectRun}
      close={() => setPreview("")} />}
  </>;
}

interface Props {
  session: LiveSession;
  story: StoryRun;
  script: StoryVersion;
  initialRenderId?: string;
}

export function HypitRender({ session, story, script, initialRenderId }: Props) {
  const { project, busy, execute } = useVideoTools();
  const editor = canEdit(project.role);
  const locked = story.status === "confirmed" && story.project_id === project.id &&
    story.latest?.id === script.id && script.run_id === story.id;
  const [page, setPage] = useState<RenderPage>();
  const [offset, setOffset] = useState(0);
  const [refresh, setRefresh] = useState(0);
  const [selected, setSelected] = useState(initialRenderId);
  const [error, setError] = useState("");
  const [confirm, setConfirm] = useState(false);
  const [submissionError, setSubmissionError] = useState("");
  const key = useRef<{ value: string; signature: string } | undefined>(undefined);
  const locate = useRef(initialRenderId);
  const runs = page?.runs ?? [];
  const run = runs.find(r => r.id === selected) ?? runs[0];
  const active = runs.some(processing);
  const allowed = locked && editor && page?.enabled && !active && !busy && !offset;

  useEffect(() => {
    if (!locked) return;
    const controller = new AbortController();
    const { signal } = controller;
    let timer: number;
    async function load() {
      try {
        const next = await session.renders(story.id, offset, pageSize, signal);
        if (signal.aborted) return;
        if (next.runs.some(r => r.project_id !== project.id || r.storyboard_id !== story.id ||
            r.script_version_id !== script.id)) throw new Error();
        // A revision and its source may be on different history pages.
        if (locate.current && !next.runs.some(r => r.id === locate.current)) {
          if (next.runs.length === pageSize) {
            setOffset(offset + pageSize);
            return;
          }
          locate.current = undefined;
          throw new Error();
        }
        locate.current = undefined;
        // A timed-out POST may already have created a task. Match it before offering a retry.
        const found = next.runs.find(r => r.request_key === key.current?.value);
        if (found) {
          key.current = undefined;
          setConfirm(false);
          setSubmissionError("");
          setSelected(found.id);
        }
        setPage(next);
        setError("");
        if (next.runs.some(processing)) timer = window.setTimeout(load, 2500);
      } catch {
        if (signal.aborted) return;
        setPage(undefined);
        setConfirm(false);
        setError("无法核对制作记录，请检查项目权限与连接后刷新。");
      }
    }
    void load();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [locked, session, story.id, project.id, script.id, offset, refresh]);

  function selectRun(id: string) {
    if (runs.some(r => r.id === id)) return setSelected(id);
    locate.current = id;
    reload(0, id);
  }

  const update = useCallback((row: RenderRun) => {
    setPage(prev => prev && { ...prev, runs: prev.runs.map(r => r.id === row.id ? row : r) });
  }, []);

  function reload(start: number, id?: string) {
    setPage(undefined);
    setError("");
    setOffset(start);
    setSelected(id);
    setRefresh(n => n + 1);
  }

  async function start(soundtrack?: Soundtrack) {
    if (!confirm || !allowed) return;
    const signature = JSON.stringify(soundtrack ?? null);
    if (key.current?.signature !== signature) key.current = { value: crypto.randomUUID(), signature };
    const requestKey = key.current.value;
    setSubmissionError("");
    const result = await execute(async () => {
      try {
        return await session.startRender(story.id, script.id, requestKey, soundtrack);
      } catch (e) {
        setSubmissionError(e instanceof Error && !(e instanceof TypeError || e instanceof DOMException)
          ? e.message : "网络异常，正在核对制作记录。若无新任务可重试。");
        throw e;
      }
    }, { refreshProject: false });
    if (result) setConfirm(false);
    reload(0, result?.id);
  }

  if (!locked) return null;

  return <>
    <section className="v15-panel studio-card">
      <div className="studio-line">
        <h2><span>3</span>制作渲染</h2>
        <div className="studio-actions">
          <Button id="vt-render-refresh" disabled={busy || (!page && !error)}
            onClick={() => reload(offset, run?.id)}>刷新</Button>
          {editor && <Button id="vt-render-start" type="primary" disabled={!allowed}
            onClick={() => { setSubmissionError(""); setConfirm(true); }}>一键制作渲染</Button>}
        </div>
      </div>
      <small className="v15-muted">9:16 · 30 fps · 可选配音与音乐 · 本机渲染</small>
      {!page && !error && <Spin size="small" />}
      {error && <span className="vt-danger" role="alert">{error}</span>}
      {page && !page.enabled && <span className="studio-warning">本机渲染未启用，已有审核片仍可查看。</span>}
    </section>
    <section className="v15-panel studio-card">
      <h2><span>4</span>成片预览与审核</h2>
      {!run && !offset && <small className="v15-muted">制作完成后在此预览，通过审核或标记问题并退回重做。</small>}
    {(run || offset > 0) && <div className="vt-inline">
      {run && <Select id="vt-render-history" className="vt-story-grow" size="small"
        aria-label="制作记录" value={run.id} disabled={busy} onChange={setSelected}
        options={runs.map(r => ({ value: r.id, label: title(r) + " · " +
          new Date(r.created_at).toLocaleString("zh-CN") + " · " + r.root_delivery_task_id.slice(0, 6) }))} />}
      {run?.parent_render_id && <Button id="vt-render-parent" size="small" disabled={busy}
        onClick={() => selectRun(run.parent_render_id!)}>查看前版 v{run.delivery_version - 1}</Button>}
      {offset > 0 && <Button size="small" disabled={busy} onClick={() => reload(0)}>回到最新</Button>}
      {runs.length === pageSize && <Button size="small" disabled={busy} onClick={() => reload(offset + pageSize)}>
        更早记录</Button>}
    </div>}
    {run && processing(run) && <span role="status"><Spin size="small" /> {labels[run.status]}，可稍后回来查看。</span>}
    {run?.status === "failed" && <span className="vt-danger" role="alert">{run.error || "制作失败，请检查授权素材。"}</span>}
    {run?.status === "waiting_review" && run.output_version_id && <>
      <div className="vt-inline">
        <span id="vt-render-status" className={"vt-pill " + (run.review_status === "approved" ? "success" : "primary")}>
          {title(run)}
        </span>
        <small>{run.duration_ms / 1000} 秒 · {run.frame_count} 帧
          {run.elapsed_ms !== null && " · 制作用时 " + (run.elapsed_ms / 1000).toFixed(1) + " 秒"}</small>
      </div>
      <Artifacts key={run.id} session={session} run={run} editor={editor}
        story={story} canRevise={editor && !!page?.enabled && !active} selectRun={selectRun} update={update} />
    </>}
    {confirm && <SoundtrackFields title={"生成分镜 v" + script.version + " 的审核片"}
      shots={script.shots} session={session} story={story.id} version={script.id} disabled={!allowed}
      error={submissionError} submit={start} cancel={() => setConfirm(false)}>
      <p>使用已锁定的 {script.shots.length} 镜分镜和可剪辑素材，生成 {story.brief.duration_sec} 秒竖屏审核片。</p>
    </SoundtrackFields>}
    </section>
  </>;
}

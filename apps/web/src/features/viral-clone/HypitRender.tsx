"use client";

import { Button, Modal, Select, Spin } from "antd";
import { useEffect, useRef, useState } from "react";

import { canEdit } from "../video-tools/host-adapter";
import type { LiveSession, RenderFile, RenderPage, RenderRun, StoryRun, StoryVersion } from "../video-tools/live-host";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import "./hypit-render.css";

const pageSize = 10;
const labels = { queued: "排队中", running: "渲染中", waiting_review: "待人工审核", failed: "制作失败" };
const extensions = { video: "mp4", project: "zip", svml: "svml" };

function processing(run: RenderRun) {
  return run.status === "queued" || run.status === "running";
}

function Artifacts({ session, run, editor }: { session: LiveSession; run: RenderRun; editor: boolean }) {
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
      const blob = await session.renderFile(run, file, task.signal);
      if (task.signal.aborted) return;
      const url = URL.createObjectURL(blob);
      if (action === "preview") {
        setPreview(url);
      } else {
        const link = document.createElement("a");
        link.href = url;
        link.download = "hypit-" + run.id + "." + extensions[file];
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
      {editor && button("svml", "下载 SVML")}
      {editor && button("project", "下载工程包供本机 Studio 精修")}
    </div>
    {editor && <small>本机微调后须作为新版本回传工作台质检审核。</small>}
    {error && <span role="alert" className="vt-danger">{error}</span>}
    {preview && <Modal open title="审核片预览 · 待人工审核" centered width={420} footer={null}
      onCancel={() => setPreview("")}>
      <video id="vt-render-player" className="vt-render-player" controls playsInline src={preview}
        aria-label="Hypit 静音字幕审核片" onError={() => {
          setPreview("");
          setError("当前浏览器无法播放，请下载 MP4 核验。");
        }} />
    </Modal>}
  </>;
}

interface Props {
  session: LiveSession;
  story: StoryRun;
  script: StoryVersion;
}

export function HypitRender({ session, story, script }: Props) {
  const { project, busy, execute } = useVideoTools();
  const editor = canEdit(project.role);
  const locked = story.status === "confirmed" && story.project_id === project.id &&
    story.latest?.id === script.id && script.run_id === story.id;
  const [page, setPage] = useState<RenderPage>();
  const [offset, setOffset] = useState(0);
  const [refresh, setRefresh] = useState(0);
  const [selected, setSelected] = useState<string>();
  const [error, setError] = useState("");
  const [confirm, setConfirm] = useState(false);
  const key = useRef<string | undefined>(undefined);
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
        // A timed-out POST may already have created a task. Match it before offering a retry.
        const found = next.runs.find(r => r.request_key === key.current);
        if (found) {
          key.current = undefined;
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

  function reload(start: number, id?: string) {
    setPage(undefined);
    setError("");
    setOffset(start);
    setSelected(id);
    setRefresh(n => n + 1);
  }

  async function start() {
    if (!confirm || !allowed) return;
    setConfirm(false);
    const result = await execute(() => session.startRender(
      story.id, script.id, key.current ??= crypto.randomUUID(),
    ), { refreshProject: false });
    reload(0, result?.id);
  }

  if (!locked) return null;

  return <section className="vt-render" aria-label="Hypit 审核片制作">
    <div className="vt-inline">
      <strong className="vt-story-grow">Hypit 审核片 · 分镜 v{script.version}</strong>
      <Button id="vt-render-refresh" size="small" disabled={busy || (!page && !error)}
        onClick={() => reload(offset, run?.id)}>刷新</Button>
      {editor && <Button id="vt-render-start" type="primary" size="small" disabled={!allowed}
        onClick={() => setConfirm(true)}>生成审核片</Button>}
    </div>
    <small>9:16 · 720 × 1280 · 30 fps · 静音字幕 · 本机单任务渲染 · 模型费 ¥0</small>
    {!page && !error && <Spin size="small" />}
    {error && <span className="vt-danger" role="alert">{error}</span>}
    {page && !page.enabled && <span>本机渲染未启用，已有审核片仍可查看。</span>}
    {!editor && <small>仅项目编辑和管理员可生成审核片与下载工程文件。</small>}
    {(run || offset > 0) && <div className="vt-inline">
      {run && <Select id="vt-render-history" className="vt-story-grow" size="small"
        aria-label="制作记录" value={run.id} disabled={busy} onChange={setSelected}
        options={runs.map(r => ({ value: r.id, label: new Date(r.created_at).toLocaleString("zh-CN") +
          " · " + labels[r.status] + " · " + r.id.slice(0, 6) }))} />}
      {offset > 0 && <Button size="small" disabled={busy} onClick={() => reload(0)}>回到最新</Button>}
      {runs.length === pageSize && <Button size="small" disabled={busy} onClick={() => reload(offset + pageSize)}>
        更早记录</Button>}
    </div>}
    {run && processing(run) && <span role="status"><Spin size="small" /> {labels[run.status]}，可关闭窗口后回来查看。</span>}
    {run?.status === "failed" && <span className="vt-danger" role="alert">{run.error || "制作失败，请检查授权素材。"}</span>}
    {run?.status === "waiting_review" && run.output_version_id && <>
      <div className="vt-inline">
        <span className="vt-pill success">待人工审核</span>
        <small>{run.duration_ms / 1000} 秒 · {run.frame_count} 帧
          {run.elapsed_ms !== null && " · 制作用时 " + (run.elapsed_ms / 1000).toFixed(1) + " 秒"}</small>
      </div>
      <Artifacts key={run.id} session={session} run={run} editor={editor} />
    </>}
    {confirm && <Modal open title={"生成分镜 v" + script.version + " 的审核片？"}
      okText="确认生成" cancelText="取消" okButtonProps={{ id: "vt-render-confirm", disabled: !allowed }}
      onOk={start} onCancel={() => setConfirm(false)}>
      <p>使用已锁定的 {script.shots.length} 镜分镜和授权实拍素材，在本机编译 SVML 并渲染 {story.brief.duration_sec} 秒竖屏审核片。</p>
      <p>仅保留画面与字幕，无原声、配音或背景音乐。一次只制作一条，不调用付费模型，不自动发布。</p>
    </Modal>}
  </section>;
}

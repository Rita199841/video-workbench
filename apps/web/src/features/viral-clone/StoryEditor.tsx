"use client";

import { Alert, Button, Input, InputNumber, Modal, Select, Spin } from "antd";
import { useEffect, useRef, useState } from "react";

import type {
  AnalysisReport, LiveSession, StoryRun, StoryShot, StoryVersion,
} from "../video-tools/live-host";
import type { Asset } from "../video-tools/types";
import { CutEditor } from "./CutEditor";
import { HypitRender } from "./HypitRender";

const copyFields = {
  purpose: "镜头目的", visual: "画面与动作", voiceover: "原创口播", subtitle: "原创字幕", acceptance_notes: "验收条件",
};
const fields = Object.keys(copyFields) as (keyof typeof copyFields)[];
const versionPageSize = 10;

interface Props {
  session: LiveSession;
  run: StoryRun;
  latest: StoryVersion;
  assets: Asset[];
  report: AnalysisReport;
  summary: string;
  ready: boolean;
  seek: (ms: number) => void;
  leave: (action: () => void) => void;
  editable: boolean;
  busy: boolean;
  draft?: StoryShot[];
  edit: (shots: StoryShot[]) => void;
  save: (version: StoryVersion) => void;
  confirm: (version: StoryVersion) => void;
}

function ClipPreview({ session, asset }: { session: LiveSession; asset?: Asset }) {
  const [open, setOpen] = useState(false);
  const [url, setUrl] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    if (!open || !asset) return;
    let active = true;
    let src: string | undefined;
    session.fetchVideo(asset.versionId).then(blob => {
      if (!active) return;
      src = URL.createObjectURL(blob);
      setUrl(src);
    }).catch(() => { if (active) setError("素材读取失败，请检查权限与文件。"); });
    return () => {
      active = false;
      if (src) URL.revokeObjectURL(src);
    };
  }, [open, asset, session]);

  return <>
    <Button size="small" id="vt-story-preview" disabled={!asset}
      onClick={() => { setUrl(""); setError(""); setOpen(true); }}>预览实拍素材</Button>
    {open && asset && <Modal open title={asset.name} footer={null} width={480}
      onCancel={() => setOpen(false)}>
      {error ? <Alert type="error" title={error} /> : !url ? <Spin /> :
        <video aria-label="分镜实拍素材" src={url} controls playsInline
          style={{ width: "100%", maxHeight: "60vh" }}
          onError={() => setError("浏览器无法解码该素材，请核实文件格式。")} />}
    </Modal>}
  </>;
}

function invalidShot(shots: StoryShot[], assets: Asset[]) {
  for (const [i, shot] of shots.entries()) {
    const field = fields.find(key => key !== "voiceover" && !shot[key].trim());
    if (field) return "请填写第 " + (i + 1) + " 镜的" + copyFields[field];
    const clip = assets.find(a => a.versionId === shot.asset_version_id);
    if (!clip) return "请为第 " + (i + 1) + " 镜选择授权素材";
    if (shot.duration_ms < 500 || shot.duration_ms > Math.round(clip.durationSec * 1000)) {
      return "第 " + (i + 1) + " 镜时长须至少 500 ms，且不能超过素材时长";
    }
  }
}

export function StoryEditor({
  session, run, latest, assets, report, summary, ready, seek, leave, editable, busy, draft, edit, save, confirm,
}: Props) {
  const [versions, setVersions] = useState([latest]);
  const [version, setVersion] = useState(latest);
  const [offset, setOffset] = useState(1);
  const [versionError, setVersionError] = useState("");
  const [selected, setIndex] = useState(0);
  const strip = useRef<HTMLElement>(null);
  const current = version.id === latest.id;
  const writable = current && editable;
  const disabled = !writable || busy;
  const shots = draft ?? version.shots;
  const index = Math.min(selected, shots.length - 1);
  const shot = shots[index];
  const target = run.brief.duration_sec * 1000;
  const total = shots.reduce((sum, s) => sum + s.duration_ms, 0);
  const problem = invalidShot(shots, assets);
  const locked = run.status === "confirmed";

  useEffect(() => {
    if (offset >= latest.version) return;
    let active = true;
    session.storyboardVersions(run.id, offset, versionPageSize).then(rows => {
      if (!active) return;
      if (!rows.length || rows.some((v, i) => v.run_id !== run.id || v.version !== latest.version - offset - i)) {
        throw new Error("分镜版本已变化，请刷新任务。");
      }
      setVersions(previous => [...previous.slice(0, offset), ...rows]);
    }).catch(error => {
      if (active) setVersionError(error instanceof Error ? error.message : "无法打开历史版本。");
    });
    return () => { active = false; };
  }, [session, run.id, latest.version, offset]);

  function change(patch: Partial<StoryShot>) {
    edit(shots.map((s, i) => i === index ? { ...s, ...patch } : s));
  }

  function locate(i: number) {
    setIndex(i);
    seek(report.shots[shots[i].reference_shot - 1].start_ms);
    strip.current?.children[i]?.scrollIntoView({ block: "nearest", inline: "center" });
  }

  let cursor = 0;
  return <>
    <div className="vt-inline">
      <Select aria-label="分镜版本" className="vt-story-grow" value={version.id} disabled={busy}
        options={versions.map(v => ({ value: v.id, label: "v" + v.version +
          (v.version === 1 ? " · AI 原稿" : " · 人工修订") + (v.id === latest.id ? locked ? " · 已锁定" : " · 最新" : "") }))}
        onChange={id => leave(() => {
          setVersion(versions.find(v => v.id === id)!);
          setIndex(0);
          if (strip.current) strip.current.scrollLeft = 0;
        })} />
      {versions.length < latest.version && !versionError && <Button disabled={busy} loading={offset === versions.length}
        onClick={() => setOffset(versions.length)}>加载更早版本</Button>}
      <span className={total === target ? "vt-muted" : "vt-danger"}>{shots.length} 镜 · {total / 1000} / {target / 1000} 秒</span>
    </div>
    {versionError && <Alert type="warning" title={versionError} />}
    <div className="vt-analysis-fields">
      {locked && current && <HypitRender key={version.id} session={session} story={run} script={version} />}
      <details className="vt-story-details">
        <summary>{summary}</summary>
        <p>卖点　{run.brief.claims.join(" · ")}</p>
        <p>禁词　{run.brief.forbidden.join(" · ") || "无"}</p>
      </details>
      {version.issues.length > 0 && <div className="vt-story-issues" role="status">
        <b>v{version.version} 待处理 · {version.issues.length} 项</b>
        {version.issues.map((issue, i) => <p key={i}>{issue}</p>)}
      </div>}
      {writable && shots.length>1 && <CutEditor key={version.id+":"+shots.length}
        shots={shots} disabled={disabled} edit={edit} locate={locate}/>}
      <nav aria-label="原创分镜列表" ref={strip}>
        {shots.map((s, i) => {
          const start = cursor;
          cursor += s.duration_ms;
          return <button key={i} type="button" aria-current={index === i} onClick={() => locate(i)}>
            镜头 {String(i + 1).padStart(2, "0")}
            <small>{start / 1000}–{cursor / 1000}s</small>
          </button>;
        })}
      </nav>
      {writable && <div className="vt-inline">
        <b className="vt-story-grow">第 {index + 1} 镜</b>
        <Button size="small" disabled={busy || shots.length >= 60} onClick={() => {
          edit([...shots.slice(0, index + 1), { ...shot }, ...shots.slice(index + 1)]);
          setIndex(index + 1);
          requestAnimationFrame(() => strip.current?.children[index + 1]?.scrollIntoView({ block: "nearest" }));
        }}>复制镜头</Button>
        <Button size="small" disabled={busy || shots.length === 1} onClick={() => {
          edit(shots.filter((_, i) => i !== index));
          setIndex(Math.min(index, shots.length - 2));
        }}>移除镜头</Button>
      </div>}
      <div className="vt-story-pair">
        <label><span>结构参考</span>
          <Select aria-label="结构参考" disabled={disabled} value={shot.reference_shot}
            options={report.shots.map((s, i) => ({
              value: i + 1, label: "参考镜 " + (i + 1) + " · " + s.start_ms / 1000 + "–" + s.end_ms / 1000 + "s",
            }))}
            onChange={i => { change({ reference_shot: i }); seek(report.shots[i - 1].start_ms); }} />
        </label>
        <label><span>时长（毫秒）</span>
          <InputNumber id="vt-story-ms" min={500} max={60000} precision={0} step={100} value={shot.duration_ms}
            disabled={disabled} onChange={ms => { if (ms !== null) change({ duration_ms: ms }); }} />
        </label>
      </div>
      <div className="vt-inline">
        <Button size="small" disabled={!ready} onClick={() => seek(report.shots[shot.reference_shot - 1].start_ms)}>
          回看参考镜</Button>
        <small>{report.shots[shot.reference_shot - 1].purpose}</small>
      </div>
      <div className="vt-row">
        <span>制作方式 · 授权实拍填槽</span>
        <ClipPreview key={shot.asset_version_id} session={session}
          asset={assets.find(a => a.versionId === shot.asset_version_id)} />
      </div>
      <label><span>实拍素材版本</span>
        <Select aria-label="实拍素材版本" value={shot.asset_version_id} disabled={disabled}
          options={assets.map(a => ({ value: a.versionId, label: a.name + " · " + a.durationSec + "s · " +
            a.versionId.slice(0, 8) }))}
          onChange={asset_version_id => change({ asset_version_id })} />
      </label>
      <label><span>卖点依据</span>
        <Select aria-label="卖点依据" mode="multiple" value={shot.claims} disabled={disabled}
          options={run.brief.claims.map(claim => ({ value: claim, label: claim }))}
          onChange={claims => change({ claims })} placeholder="本镜未引用卖点" />
      </label>
      <div className="vt-story-pair">
        {fields.map(key => <label key={key}>
          <span>{copyFields[key]}</span>
          <Input.TextArea id={"vt-story-" + key} maxLength={key === "subtitle" ? 128 : 1000}
            value={shot[key]} readOnly={disabled} autoSize={{ minRows: 1, maxRows: 5 }}
            placeholder={key === "voiceover" ? "无口播可留空" : "请填写" + copyFields[key]}
            onChange={e => change({ [key]: e.target.value })} />
        </label>)}
      </div>
    </div>
    {writable ? <footer className="vt-inline">
      <span role="status" className={"vt-story-grow " + (problem ? "vt-danger" : "vt-muted")}>
        {problem ?? (draft ? "尚未保存，另存后重新校验。" : version.issues.length
          ? "请修订待处理项再另存。" : "请核对逐镜内容后锁稿。")}
      </span>
      <Button id="vt-story-save" disabled={!draft || busy || !!problem} onClick={() => save(version)}>另存新版本</Button>
      <Button id="vt-story-lock" type="primary"
        disabled={!!draft || busy || !!version.issues.length || !!problem || target !== total}
        onClick={() => confirm(version)}>锁定分镜</Button>
    </footer> : <span className="vt-muted">{!current ? "历史版本只读" :
      locked ? "已锁定 · 仅供查看" : "仅编辑和管理员可修改及锁定分镜。"}</span>}
  </>;
}

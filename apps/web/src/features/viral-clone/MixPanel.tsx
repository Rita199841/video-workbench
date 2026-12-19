"use client";

import { Alert, App, Button, Checkbox, Input, InputNumber, Modal, Select, Spin, Tag } from "antd";
import { useCallback, useEffect, useRef, useState } from "react";

import { authorizedAssets, canEdit } from "../video-tools/host-adapter";
import type { DecodeRun, LiveSession, Mix, MixPage, MixRequest, MixSheet } from "../video-tools/live-host";
import type { Asset } from "../video-tools/types";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import { MixReview, mixStatus, requiresFix } from "./MixReview";
import "./mix-panel.css";

const fps = 30;
const pageSize = 10;
type Library = Map<string, Asset>;
type Source = { asset: Asset } | { mix: Mix };

function describe(asset: Asset) {
  return asset.name + " · " + asset.durationSec + "s · " + asset.versionId.slice(0, 8);
}

function errorText(error: unknown) {
  return error instanceof Error && !(error instanceof TypeError)
    ? error.message : "读取失败，请检查连接后重试。";
}

function Player({ session, source, cue, muted = false, observe }: {
  observe?: (video: HTMLVideoElement | null) => void;
  session: LiveSession; source: Source; cue: { ms: number }; muted?: boolean;
}) {
  const player = useRef<HTMLVideoElement>(null);
  const [url, setUrl] = useState("");
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  // The parent keys the player by the immutable version, even when the list is polling.
  const [mix] = useState(() => "mix" in source ? source.mix : undefined);
  const version = "asset" in source ? source.asset.versionId : "";
  useEffect(() => {
    const controller = new AbortController();
    let objectUrl = "";
    setError("");
    setUrl("");
    const media = mix ? session.renderFile(mix, "video", controller.signal) : session.fetchVideo(version);
    media.then(blob => {
      if (!controller.signal.aborted) {
        objectUrl = URL.createObjectURL(blob);
        setUrl(objectUrl);
      }
    }).catch(e => { if (!controller.signal.aborted) setError(errorText(e)); });
    return () => {
      controller.abort();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [session, mix, version, retry]);
  useEffect(() => {
    if (player.current?.readyState) {
      player.current.pause();
      player.current.currentTime = cue.ms / 1000;
    }
  }, [cue]);

  return <div className="vt-mix-player">
    {error ? <Alert type="warning" showIcon title={error}
      action={<Button onClick={() => setRetry(n => n + 1)}>重试</Button>} /> :
      url ? <video src={url} ref={player} controls muted={muted} playsInline
        aria-label={mix ? "混剪成片预览" : "已选素材预览"}
        onLoadedMetadata={ev => { ev.currentTarget.currentTime = cue.ms / 1000; }}
        onCanPlay={ev => observe?.(ev.currentTarget)}
        onPlaying={ev => observe?.(ev.currentTarget)}
        onTimeUpdate={ev => observe?.(ev.currentTarget)}
        onError={() => { observe?.(null); setError("浏览器无法播放该 MP4，请检查媒体编码。"); }} /> : <Spin />}
  </div>;
}

interface Shared {
  session: LiveSession;
  run: DecodeRun;
  library: Library;
}

function Editor({ session, run, library, page, saved, onDirty, cancel, revision }: Shared & {
  revision?: MixSheet;
  page: MixPage; saved: (mix: Mix) => void; onDirty: () => void; cancel: () => void;
}) {
  const { project, busy, execute } = useVideoTools();
  const { message } = App.useApp();
  const base = revision?.mix;
  const fixes = revision?.events.filter(requiresFix) ?? [];
  const target = (slot: number) => !revision || fixes.some(e => e.shot_number === slot);
  const [shots, setShots] = useState(() => page.segments.map((row, i) => ({
    slot: row.slot, asset_version_id: base?.shots[i].asset_version_id ?? row.candidates[0] ?? "",
    start_ms: (base?.shots[i].start_ms ?? 0) as number | null,
  })));
  const first = shots.findIndex(s => target(s.slot));
  const [cue, setCue] = useState({ index: first, ms: shots[first]?.start_ms ?? 0 });
  const focus = cue.index;
  const [audio, setAudio] = useState(base?.audio_version_id ?? "");
  const [rights, setRights] = useState(base?.audio_rights ?? "");
  const [confirmed, setConfirmed] = useState(false);
  const requestKey = useRef<string | undefined>(undefined);
  const frames = page.segments.reduce((n, row) => n + row.frames, 0);
  const minimumAudio = Math.ceil(frames * 1000 / fps);
  const voices = [...library.values()].filter(a => Math.round(a.durationSec * 1000) >= minimumAudio);
  const selected = library.get(focus < 0 ? audio : shots[focus]?.asset_version_id);
  function setFocus(index: number) {
    setCue({ index, ms: index < 0 ? 0 : shots[index].start_ms ?? 0 });
  }

  function changed() {
    requestKey.current = undefined;
    setConfirmed(false);
    onDirty();
  }

  function adjust(index: number, change: Partial<typeof shots[number]>) {
    changed();
    setCue({ index, ms: change.start_ms ?? 0 });
    setShots(shots.map((shot, i) => i === index ? { ...shot, ...change } : shot));
  }

  const limits = page.segments.map((row, i) => {
    const clip = library.get(shots[i].asset_version_id);
    const need = Math.max(run.segments[i].need_ms, row.frames * 25);
    return clip ? Math.round(clip.durationSec * 1000) - need : -1;
  });
  const valid = shots.map((s, i) => s.start_ms !== null && s.start_ms >= 0 && s.start_ms <= limits[i] &&
    page.segments[i].frames > 0 && page.segments[i].candidates.includes(s.asset_version_id));
  const changedAll = !base || (audio || null) !== base.audio_version_id ||
    shots.every((s, i) => !target(s.slot) || s.asset_version_id !== base.shots[i].asset_version_id ||
      s.start_ms !== base.shots[i].start_ms);
  const ready = first >= 0 && changedAll && valid.every(Boolean) && (!audio ||
    (voices.some(a => a.versionId === audio) && rights.trim().length > 0));

  async function submit() {
    if (busy || !canEdit(project.role) || !confirmed || !ready || !page.can_start) return;
    const input: MixRequest = {
      request_key: requestKey.current ??= crypto.randomUUID(), previous_mix_id: page.latest_id,
      audio_version_id: audio || null, audio_rights: audio ? rights.trim() : null, confirmed: true,
      shots: shots.filter(s => target(s.slot)).map(s => ({ ...s, start_ms: s.start_ms! })),
    };
    const next = await execute(() => base ? session.reviseMix(base.id, {
      ...input, output_version_id: base.output_version_id!,
    }) : session.startMix(run.id, input), { refreshProject: false });
    if (!next) return;
    if (next.run_id !== run.id || next.project_id !== project.id || (base && next.parent_mix_id !== base.id)) {
      return message.error("任务信息与当前项目不符，请重新打开。");
    }
    saved(next);
  }

  return <div className="vt-mix-grid">
    <aside className="vt-stack">
      <div className="vt-row">
        <strong>{focus < 0 ? "原声来源" : "第 " + shots[focus]?.slot + " 段素材"}</strong>
        <Tag>{focus < 0 ? "从片头试听" : "入点 " + cue.ms + " ms"}</Tag>
      </div>
      {selected && <Player key={selected.versionId + (focus < 0 ? "-audio" : "")} session={session}
        source={{ asset: selected }} cue={cue} muted={focus >= 0} />}
      <p className="vt-muted">{selected ? describe(selected) : "请选择可用素材"}</p>
      <div className="vt-box dark">
        <strong>{project.name} · {run.segments.length} 段 · {frames} 帧</strong>
        <p>9:16 · 分辨率按混剪配置 · 30 fps · {(frames / fps).toFixed(2)} 秒</p>
        <p className="vt-muted">回看原素材以核对入点。混剪时按段长截取，短片最低降至 0.75 倍速。</p>
      </div>
    </aside>
    <section className="vt-stack">
      <div className="vt-row">
        <strong>{base ? "返修 v" + base.version + " · 仅调整问题段" : "G1 · 逐段确认配片"}</strong>
        <span className="vt-muted">可调整推荐素材与入点</span>
      </div>
      <div className="vt-mix-list">
        {base && <div className="vt-box warning">
          <strong>退回要求 · 其余镜头和总帧数保留</strong>
          <p>{revision?.events.find(e => e.action === "changes_requested")?.message}</p>
        </div>}
        {page.segments.map((row, i) => {
          if (!target(row.slot)) return null;
          const shot = shots[i], s = run.segments[i];
          const choices = [...library.values()].filter(a => row.candidates.includes(a.versionId));
          return <section key={row.slot} className={"vt-box " + (focus === i ? "accent" : "dark")}>
            <div className="vt-row">
              <strong>{s.slot} · {s.role} · {s.start_ms / 1000}–{s.end_ms / 1000}s · {row.frames} 帧</strong>
              <Tag color={s.substitute ? "orange" : "processing"}>{s.substitute ?
                s.category_code + " → " + row.category_code + " 替代" : row.category_code}</Tag>
            </div>
            {fixes.filter(e => e.shot_number === row.slot).map(e =>
              <p key={e.id}>{e.at_ms}–{e.end_ms} ms · {e.message}</p>)}
            <p>{s.text}</p>
            <p className="vt-muted">{s.visual}{s.substitute && " · " + s.reason}</p>
            <div className="vt-mix-inputs">
              <Select aria-label={"第 " + s.slot + " 段素材"} disabled={busy} placeholder="暂无可用素材"
                value={library.has(shot.asset_version_id) ? shot.asset_version_id : undefined}
                showSearch={{ optionFilterProp: "label" }}
                options={choices.map(a => ({ value: a.versionId, label: describe(a) }))}
                onChange={id => adjust(i, { asset_version_id: id, start_ms: 0 })} />
              <InputNumber aria-label={"第 " + s.slot + " 段入点（毫秒）"} disabled={busy || limits[i] < 0}
                suffix="ms" precision={0} min={0} value={shot.start_ms}
                onChange={v => adjust(i, { start_ms: v })} status={valid[i] ? undefined : "error"} />
              <Button disabled={busy || !valid[i]} onClick={() => setFocus(i)}>回看素材</Button>
            </div>
            <small className={valid[i] ? "vt-muted" : "vt-danger"}>{limits[i] < 0 ?
              "无足够时长的可用素材，请返回归因重新预检。" : "入点范围 0–" + limits[i] + " 毫秒"}</small>
          </section>;
        })}
        <section className={"vt-box " + (focus < 0 ? "accent" : "dark")}>
          <strong>成片音轨</strong>
          <Select aria-label="成片音轨" disabled={busy} value={audio} onChange={v => {
            changed(); setAudio(v); setRights(""); setFocus(v ? -1 : 0);
          }} options={[{ value: "", label: "静音审核片" },
            ...voices.map(a => ({ value: a.versionId, label: "授权原声 · " + describe(a) }))]} />
          {audio ? <>
            <p>只使用此素材从 0 开始的原声。请确认含完整音轨且已获授权。</p>
            <Input.TextArea aria-label="原声授权依据" placeholder="填写原声授权依据和使用范围" maxLength={300}
              disabled={busy} value={rights} onChange={ev => { changed(); setRights(ev.target.value); }} />
            <Button disabled={busy} onClick={() => setFocus(-1)}>试听来源</Button>
          </> : <p className="vt-muted">默认移除所有声音。仅时长覆盖全片的授权库存可选作原声。</p>}
        </section>
      </div>
      {!changedAll && <span className="vt-muted">请为每个问题段更换素材或调整入点。仅声音有误时可单独更换音轨。</span>}
      <Checkbox disabled={busy || !ready} checked={confirmed} onChange={ev => setConfirmed(ev.target.checked)}>
        已核对拆解、商品与逐段素材（含替代镜头），确认{audio ? "原声授权及使用范围" : "静音制作"}
      </Checkbox>
      <div className="vt-inline">
        <Button type="primary" loading={busy} disabled={!ready || !confirmed || busy} onClick={submit}>
          {base ? "确认返修并渲染" : "确认配片并渲染"}
        </Button>
        {page.items.length > 0 && <Button disabled={busy} onClick={cancel}>返回版本</Button>}
        <span className="vt-muted">创建独立版本，保留原片</span>
      </div>
    </section>
  </div>;
}
function Preview({ session, run, library, mix, reviewFirst, historical, canRevise, update, revise, dirty }: Shared & {
  mix: Mix; reviewFirst: boolean; historical: boolean; canRevise: boolean; update: (sheet: MixSheet) => void;
  revise: (sheet: MixSheet) => void; dirty: (value: boolean) => void;
}) {
  const player = useRef<HTMLVideoElement | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [played, setPlayed] = useState(false);
  function observe(video: HTMLVideoElement | null) {
    player.current = video;
    setLoaded(Boolean(video && !video.error && video.readyState >= 2));
    if (!video || video.error) setPlayed(false);
    else if (!video.paused && ((!mix.audio_version_id && !mix.generated_bed) || (!video.muted && video.volume > 0))) setPlayed(true);
  }
  const [cue, setCue] = useState({ ms: 0 });
  const ready = mix.status === "waiting_review";
  const verified = ready && mix.shots.length === run.segments.length &&
    mix.actual_frames.length === mix.shots.length &&
    mix.shots.every((s, i) => s.slot === run.segments[i].slot && s.frames === mix.actual_frames[i]) &&
    mix.actual_frames.reduce((sum, frames) => sum + frames, 0) === mix.frame_count;
  const audio = mix.audio_version_id && library.get(mix.audio_version_id);

  const details = (
      <div className="vt-mix-list">
        {mix.shots.map((shot, i) => {
          const segment = run.segments[i];
          const frame = mix.shots.slice(0, i).reduce((sum, s) => sum + s.frames, 0);
          const asset = library.get(shot.asset_version_id);
          return <div key={shot.slot} className="vt-box dark">
            <div className="vt-row">
              <strong>{shot.slot} · {segment?.role} · {shot.category_code}{segment?.substitute && "（替代）"}</strong>
              <span>计划 {shot.frames} 帧 · 实测 {mix.actual_frames[i] ?? "—"} 帧</span>
            </div>
            <p>{segment?.text}</p>
            <div className="vt-row">
              <span className="vt-muted">{asset ? describe(asset) : shot.asset_version_id} · 入点 {shot.start_ms} ms</span>
              {verified && <Button size="small" onClick={() => setCue({ ms: Math.ceil(frame * 1000 / fps) })}>
                定位 {(frame / fps).toFixed(2)}s
              </Button>}
            </div>
          </div>;
        })}
        <div className="vt-box dark">
          <strong>{mix.generated_bed ? "本地 UGC 配乐" : mix.audio_version_id ? "授权原声 · " + (audio ? describe(audio) : mix.audio_version_id) : "静音审核片"}</strong>
          {mix.audio_rights && <p>{mix.audio_rights}</p>}
        </div>
      </div>
  );

  return <div className="vt-mix-grid">
    <aside className="vt-stack vt-mix-monitor">
      <div className="vt-row">
        <strong>成片预览 · v{mix.version}</strong>
        <Tag color={mix.status === "failed" ? "red" : "processing"}>{mixStatus(mix)}</Tag>
      </div>
      {verified ? <Player key={mix.output_version_id} session={session} source={{ mix }} cue={cue} observe={observe} /> :
        mix.status === "failed" || ready ? <Alert type="error" showIcon title={mix.error || "逐段帧数不符，无法预览。"} /> :
        <div className="vt-mix-player" role="status">
          <Spin /><p>渲染期间可离开，重新打开此预检即可查看结果。</p>
        </div>}
      <p>{(mix.frame_count / fps).toFixed(2)} 秒 · {mix.frame_count} 帧 · {mix.generated_bed ? "本地 UGC 配乐" : mix.audio_version_id ? "有声" : "静音"}</p>
      <small className="vt-muted">{new Date(mix.created_at).toLocaleString("zh-CN")}
        {mix.output_version_id && " · 成片 " + mix.output_version_id.slice(0, 8)}</small>
    </aside>
    {verified ? <MixReview session={session} mix={mix} reviewFirst={reviewFirst} historical={historical} canRevise={canRevise}
      ready={loaded} played={played} now={() => Math.floor((player.current?.currentTime ?? 0) * 1000)}
      seek={ms => setCue({ ms })} update={update} revise={revise} dirty={dirty}>{details}</MixReview> : details}
  </div>;
}

interface Props {
  initialMixId?: string;
  session: LiveSession;
  run: DecodeRun;
  historical: boolean;
  previous: () => void;
  back: () => void;
  close: () => void;
}

export function MixPanel({ session, initialMixId, run, back, close, historical, previous }: Props) {
  const { project, busy } = useVideoTools();
  const { modal } = App.useApp();
  const [page, setPage] = useState<MixPage>();
  const [offset, setOffset] = useState(0);
  const [reload, setReload] = useState(0);
  const [selected, setSelected] = useState(initialMixId);
  const [draft, setDraft] = useState(false);
  const [revision, setRevision] = useState<MixSheet>();
  const update = useCallback((sheet: MixSheet) => setPage(prev => prev && ({
    ...prev, selected_output_version_id: sheet.selected_output_version_id, selected_version: sheet.selected_version,
    items: prev.items.map(m => m.id === sheet.mix.id ? sheet.mix : m),
  })), []);
  const [dirty, setDirty] = useState(false);
  const [error, setError] = useState("");
  const stock = new Set(run.inventory.map(s => s.asset_version_id));
  const library = new Map(authorizedAssets(project).filter(a => stock.has(a.versionId))
    .map(a => [a.versionId, a]));
  const current = selected ? page?.items.find(v => v.id === selected) : page?.items[0];
  const allowed = page?.can_start && !historical && !error && canEdit(project.role);
  const editing = allowed && (draft || revision || (!current && !offset));

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    let timer: number;
    async function load() {
      try {
        const result = await session.mixes(run.id, offset, signal);
        if (signal.aborted) return;
        if (result.items.some(m => m.project_id !== project.id || m.run_id !== run.id) ||
          (result.can_start && (result.segments.length !== run.segments.length ||
            result.segments.some((row, i) => row.slot !== run.segments[i].slot)))) {
          throw new Error("版本与当前拆解不一致，请重新打开。");
        }
        if (selected && !result.items.some(m => m.id === selected)) {
          setPage(undefined);
          if (result.has_more && result.items.length) {
            setOffset(offset + result.items.length);
            return;
          }
          throw new Error("未找到指定成片，请返回每日自动化核对版本。");
        }
        setPage(result);
        if (result.items.some(m => m.status === "queued" || m.status === "running")) {
          timer = window.setTimeout(load, 2500);
        }
      } catch (e) {
        if (!signal.aborted) setError(errorText(e));
      }
    }
    void load();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [session, run, project.id, offset, reload, selected]);

  function leave(action: () => void) {
    if (busy) return;
    if (!dirty) return action();
    modal.confirm({
      title: "放弃未提交的修改？", okText: "放弃修改", cancelText: "继续编辑",
      onOk() { setDirty(false); action(); },
    });
  }

  function refresh(start: number, id?: string) {
    setOffset(start);
    setSelected(id);
    setDraft(false);
    setRevision(undefined);
    setDirty(false);
    setPage(undefined);
    setError("");
    setReload(n => n + 1);
  }

  return <Modal open centered width={1060} title="A 线 · 本地素材混剪" footer={null}
    mask={{ closable: false }} closable={!busy} keyboard={!busy} onCancel={() => leave(close)}>
    <div className="vt-drawer vt-mix vt-stack">
      <div className="vt-row">
        <div className="vt-inline">
          <Button disabled={busy} onClick={() => leave(back)}>{historical ? "返回最新预检" : "返回归因"}</Button>
          <span className="vt-muted">预检 v{run.version}{historical && " · 只读"}</span>
          {page?.selected_version && <Tag color="green">已选 v{page.selected_version}</Tag>}
          {run.previous_a_run_id && <Button disabled={busy} onClick={() => leave(previous)}>更早的预检</Button>}
        </div>
        <div className="vt-inline">
          {page && current && !editing && <>
            <Select aria-label="混剪版本" value={current.id} disabled={busy} onChange={id => leave(() => setSelected(id))}
              options={page.items.map(m => ({ value: m.id, label: "v" + m.version + " · " +
                (m.output_version_id && m.output_version_id === page.selected_output_version_id ? "已选定" : mixStatus(m)) }))} />
            {!!offset && <Button onClick={() => leave(() => refresh(offset - pageSize))}>较新</Button>}
            {page.has_more && <Button onClick={() => leave(() => refresh(offset + pageSize))}>更早</Button>}
            {allowed && !offset && <Button disabled={busy} onClick={() => leave(() => setDraft(true))}>制作新版本</Button>}
          </>}
          <Button disabled={busy} onClick={() => leave(() => refresh(0))}>刷新最新</Button>
        </div>
      </div>
      {error && <Alert type="warning" showIcon title={error} />}
      {!page ? !error && <Spin /> : editing ?
        <Editor run={run} page={page} session={session} library={library}
          revision={revision} saved={mix => refresh(0, mix.id)} onDirty={() => setDirty(true)}
          cancel={() => leave(() => { setDraft(false); setRevision(undefined); })} /> :
        <>
          {!historical && page.blocked_reason && current?.status !== "queued" && current?.status !== "running" &&
            <Alert type="info" showIcon title={page.blocked_reason} />}
          {current ? <Preview key={current.id} mix={current} reviewFirst={initialMixId===current.id} session={session} run={run} library={library}
            historical={historical || !!error} canRevise={!!allowed} update={update} dirty={setDirty}
            revise={sheet => leave(() => setRevision(sheet))} /> :
            !page.blocked_reason && <span>暂无混剪版本，请由管理员或项目编辑确认配片并发起渲染。</span>}
        </>}
    </div>
  </Modal>;
}

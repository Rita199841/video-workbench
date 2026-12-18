"use client";

import { Button, Input, Modal, Select, Spin } from "antd";
import { useEffect, useMemo, useRef, useState } from "react";

import { TitleLibrary } from "../titles/TitleLibrary";
import { canEdit } from "../video-tools/host-adapter";
import { sameSource } from "../video-tools/live-host";
import type {
  LiveSession, RenderReview, RenderRun, ReviewEvent, ReviewInput, RevisionInput, Severity, Soundtrack, StoryRun,
} from "../video-tools/live-host";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import { TimelineEditor } from "./TimelineEditor";
import { SoundtrackFields } from "./SoundtrackFields";

const levels = { note: "建议", change: "需修改", blocker: "阻断" };
type Decision = "approved" | "changes_requested";
type Comment = ReviewEvent & { action: "comment"; at_ms: number; shot_number: number; severity: Severity };
type Edit = Pick<RevisionInput, "comment_id" | "asset_version_id" | "subtitle">;
type Payload<T> = T extends ReviewInput ? Omit<T, "request_key" | "output_version_id"> : never;

function time(ms: number) {
  const pad = (n: number) => String(n).padStart(2, "0");
  return pad(Math.floor(ms / 60000)) + ":" + pad(Math.floor(ms / 1000) % 60) +
    "." + String(ms % 1000).padStart(3, "0");
}

function RevisionForm({ shot, story, comment, disabled, next, confirm }: {
  shot: RenderReview["shots"][number];
  story: StoryRun;
  comment: Comment;
  disabled: boolean;
  next: number;
  confirm: (patch: Edit) => void;
}) {
  const { project } = useVideoTools();
  const [asset, setAsset] = useState(shot.asset_version_id);
  const [subtitle, setSubtitle] = useState(shot.subtitle);
  const clips = project.assets.filter(a => a.projectId === project.id &&
    (a.scope === "internal_original" || a.scope === "licensed_editable") &&
    story.asset_version_ids.includes(a.versionId));
  const chosen = clips.find(a => a.versionId === asset);
  const sameClip = asset === shot.asset_version_id ||
    (!!chosen && sameSource(chosen, clips.find(a => a.versionId === shot.asset_version_id)));
  const clean = (text: string) => text.trim().replace(/\s+/g, " ");
  const unchanged = sameClip && clean(subtitle) === clean(shot.subtitle);
  const valid = !!subtitle.trim() && clips.some(a => a.versionId === asset);
  return <section className="vt-review-card">
    <strong>返修镜头 {shot.number} · {time(comment.at_ms)}</strong>
    <p className="vt-muted">{comment.message}</p>
    <label htmlFor="vt-revise-subtitle">替换字幕</label>
    <Input.TextArea id="vt-revise-subtitle" autoSize={{ minRows: 2, maxRows: 4 }} value={subtitle}
      disabled={disabled} maxLength={128} onChange={event => setSubtitle(event.target.value)} />
    <label htmlFor="vt-revise-asset">锁稿时的授权素材</label>
    <Select id="vt-revise-asset" value={asset} disabled={disabled} onChange={setAsset}
      options={clips.map(a => ({ value: a.versionId, label: a.name + " · " + a.durationSec + " 秒" }))} />
    <span className="vt-muted">可改字幕或换素材，镜头时长与其他镜头保持不变。</span>
    <Button type="primary" id="vt-revise-submit" disabled={disabled || !valid || unchanged}
      onClick={() => confirm({ comment_id: comment.id, asset_version_id: asset, subtitle: subtitle.trim() })}>
      生成返修版 v{next}
    </Button>
  </section>;
}

interface Props {
  session: LiveSession;
  story: StoryRun;
  run: RenderRun;
  video: string;
  title: string;
  canRevise: boolean;
  update: (run: RenderRun) => void;
  selectRun: (id: string) => void;
  close: () => void;
}

export function ReviewPanel({ session, story, run, video, title, canRevise, update, selectRun, close }: Props) {
  const { project, busy, execute } = useVideoTools();
  const editor = canEdit(project.role);
  const player = useRef<HTMLVideoElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const retry = useRef<{ signature: string; key: string } | null>(null);
  const [review, setReview] = useState<RenderReview>();
  const [loading, setLoading] = useState(true);
  const [refresh, setRefresh] = useState(0);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [badMedia, setBadMedia] = useState(false);
  const [playhead, setPlayhead] = useState(0);
  const [pin, setPin] = useState<number>();
  const [note, setNote] = useState("");
  const [severity, setSeverity] = useState<Severity>("change");
  const [selected, setSelected] = useState<string>();
  const [editing, editTimeline]=useState(false);
  const [confirm, setConfirm] = useState<Decision | Edit>();
  const [reason, setReason] = useState("");
  const [exception, setException] = useState("");

  const comments = review?.events.filter((e): e is Comment => e.action === "comment") ?? [];
  const decision = review?.events.find(e => e.action !== "comment");
  const returned = review?.render.review_status === "changes_requested";
  const waiting = review?.render.review_status === "waiting_review";
  const openIssues = comments.filter(c => c.severity !== "note");
  const unresolved = openIssues.length > 0;
  const needsException = confirm === "approved" && unresolved;
  const target = comments.find(c => c.id === selected) ??
    comments.find(c => c.severity === "blocker") ?? comments.find(c => c.severity === "change") ?? comments[0];
  const shot = review?.shots.find(s => s.number === target?.shot_number);
  const at = pin ?? playhead;
  const anchor = review?.shots.find(s => s.start_ms <= at && at < s.end_ms);
  const blocked = saving || loading || busy || badMedia;
  const next = run.delivery_version + 1;
  const voiced = run.audio_mode === "voiced";
  const revisedShots = useMemo(() => {
    if (!review || !story.latest || typeof confirm !== "object") return [];
    return review.shots.map((s, i) => ({
      duration_ms: s.duration_ms,
      subtitle: s.number === shot?.number ? confirm.subtitle : s.subtitle,
      voiceover: s.number === shot?.number && confirm.subtitle !== s.subtitle ? confirm.subtitle : s.voiceover,
    }));
  }, [review, story.latest, confirm, shot]);

  useEffect(() => {
    const controller = new AbortController();
    session.renderReview(run.id, controller.signal).then(data => {
      if (controller.signal.aborted) return;
      if (data.render.id !== run.id || data.render.output_version_id !== run.output_version_id ||
          data.render.project_id !== project.id || data.render.storyboard_id !== story.id) throw new Error();
      setReview(data);
      update(data.render);
    }).catch(() => {
      if (controller.signal.aborted) return;
      setReview(undefined);
      setError("无法读取此版本的审核记录，请核对项目权限后刷新。");
    }).finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [session, run.id, run.output_version_id, project.id, story.id, update, refresh]);

  function position() {
    return Math.min(run.duration_ms - 1, Math.floor((player.current?.currentTime ?? 0) * 1000));
  }

  function seek(ms: number) {
    const v = player.current;
    if (!v || badMedia) return;
    v.pause();
    v.currentTime = ms / 1000;
    setPlayhead(ms);
    if (waiting) setPin(ms);
  }

  function mark(ms: number) {
    seek(ms);
    input.current?.focus();
  }

  async function submit(data: Payload<ReviewInput> | Edit, soundtrack?: Soundtrack) {
    if (blocked || !run.output_version_id) return;
    const signature = JSON.stringify({ data, soundtrack });
    if (retry.current?.signature !== signature) retry.current = { signature, key: crypto.randomUUID() };
    const identifiers = { output_version_id: run.output_version_id, request_key: retry.current.key };
    setSaving(true);
    setError("");
    try {
      if ("comment_id" in data) {
        const child = await session.reviseRender(run.id, { ...identifiers, ...data, confirmed: true, soundtrack });
        if (child.parent_render_id !== run.id || child.project_id !== project.id ||
            child.root_delivery_task_id !== run.root_delivery_task_id) throw new Error("返修任务版本不一致，请刷新核对。");
        selectRun(child.id);
      } else {
        const result = await session.submitReview(run.id, { ...data, ...identifiers });
        if (result.render.id !== run.id || result.render.output_version_id !== run.output_version_id) {
          throw new Error("审核版本不一致，请刷新核对。");
        }
        setReview(result);
        update(result.render);
        setNote("");
        setPin(undefined);
        setReason("");
        setException("");
      }
      retry.current = null;
      setConfirm(undefined);
    } catch (e) {
      setError(e instanceof Error && !(e instanceof TypeError || e instanceof DOMException)
        ? e.message : "网络异常，请刷新核对记录。相同请求可重试。");
    } finally {
      setSaving(false);
    }
  }

  function decide() {
    if (typeof confirm !== "string") return;
    void submit({
      action: confirm, message: reason.trim(),
      ...(needsException ? { exception_reason: exception.trim(), exception_comment_ids: openIssues.map(c => c.id) } : {}),
    });
  }

  const failure = error && <span className="vt-danger" role="alert">{error}</span>;
  const decisionLabel = confirm === "approved" ? needsException ? "例外通过" : "通过审核" : "退回返修";
  return <Modal open centered width={920} title={"审核片 · " + title} footer={null}
    onCancel={() => { if (!saving) close(); }} closable={!saving} keyboard={!saving}>
    <div className="vt-drawer vt-review">
      <section className="vt-review-stage">
        <video id="vt-render-player" className="vt-render-player" controls playsInline src={video}
          ref={player} aria-label={voiced ? "Hypit 有声逐词审核片" : "Hypit 静音字幕审核片"}
          onTimeUpdate={() => setPlayhead(position())} onError={() => setBadMedia(true)} />
        <div className="vt-row">
          <span className="vt-review-clock">{time(playhead)}</span>
          <Button size="small" id="vt-review-three" disabled={blocked || run.duration_ms <= 3000}
            onClick={() => mark(3000)}>定位 00:03</Button>
          {waiting && <Button size="small" id="vt-review-now" disabled={blocked}
            onClick={() => mark(position())}>批注当前帧</Button>}
        </div>
        {voiced && <small className="vt-muted">请核对配音与 {run.word_count} 词字幕同步、背景音乐音量和切镜衔接。</small>}
        {badMedia && <span className="vt-danger" role="alert">当前浏览器无法播放，请下载 MP4 核验。</span>}
      </section>

      <section className="vt-review-rail" aria-label="成片审核">
        <div className="vt-row">
          <strong>时间点批注 · {comments.length}</strong>
          <Button size="small" disabled={busy || loading || saving} id="vt-review-refresh"
            onClick={() => { setError(""); setLoading(true); setRefresh(n => n + 1); }}>刷新记录</Button>
        </div>
        {review && <div className="tb-cuts">
          <strong>成片时间线 · v{run.delivery_version}</strong>
          <div className="tb-roll-scroll">
            <div className="tb-roll" style={{minWidth:Math.max(300,review.shots.length*78)}}>
              {review.shots.map(s=><button type="button" key={s.number}
                style={{flex:s.end_ms-s.start_ms}} aria-pressed={anchor?.number===s.number}
                aria-label={"镜头 "+s.number+" "+s.subtitle}
                disabled={blocked || badMedia} onClick={()=>seek(s.start_ms)}>
                {s.number} · {time(s.start_ms)}
              </button>)}
            </div>
          </div>
          <span className="vt-muted">{anchor?.subtitle}</span>
        </div>}
        {loading && <Spin size="small" />}
        {!confirm && failure}
        {review && <>
          {decision && <div className="vt-review-card">
            <strong>{returned ? "退回返修" : "人工审核通过"} · 成员 {decision.actor_id.slice(0, 6)}</strong>
            <small className="vt-muted">{new Date(decision.created_at).toLocaleString("zh-CN")}</small>
            <p>{decision.message}</p>
            {decision.action === "approved" && run.output_version_id &&
              review.render.selected_output_version_id === run.output_version_id &&
              <TitleLibrary project={project} session={session} disabled={blocked} outputId={run.output_version_id} execute={execute} />}
            {decision.exception_reason && <p>例外说明　{decision.exception_reason}</p>}
            {review.child_render_id && <Button id="vt-review-child" disabled={blocked}
              onClick={() => selectRun(review.child_render_id!)}>查看返修版 v{next}</Button>}
          </div>}
          {comments.length > 0 ? <div className="vt-review-notes">
            {comments.map(comment => <button key={comment.id} type="button" disabled={blocked}
              className="vt-review-note" aria-pressed={comment.id === (returned ? target?.id : selected)}
              onClick={() => { setSelected(comment.id); seek(comment.at_ms); }}>
              <span className="vt-inline">
                <b>{time(comment.at_ms)}</b>
                镜头 {comment.shot_number}
                <span className={"vt-pill " + ({ note: "primary", change: "warning", blocker: "danger" })[comment.severity]}>
                  {levels[comment.severity]}
                </span>
              </span>
              {comment.carried_from_id && <span className="vt-muted">上版待处理</span>}
              <span>{comment.message}</span>
              <small>成员 {comment.actor_id.slice(0, 6)} · {new Date(comment.created_at).toLocaleString("zh-CN")}</small>
            </button>)}
          </div> : waiting && <p className="vt-muted">播放或拖动进度条，停在需要修改的画面添加批注。</p>}
          {waiting && <>
            <section className="vt-review-card">
              <div className="vt-row">
                <label htmlFor="vt-review-message">{pin == null ? "当前" : "已定位"} {time(at)} · 镜头 {anchor?.number}</label>
                <Select size="small" aria-label="批注级别" id="vt-review-severity" disabled={blocked}
                  options={Object.entries(levels).map(([value, label]) => ({ value, label }))}
                  value={severity} onChange={setSeverity} />
              </div>
              <textarea id="vt-review-message" ref={input} disabled={blocked} rows={3} maxLength={500}
                value={note} placeholder="说明这一帧的问题和修改建议"
                onFocus={() => { if (pin == null) seek(position()); }}
                onChange={e => setNote(e.target.value)} />
              <div className="vt-row">
                <span className="vt-muted">{note.length} / 500</span>
                <Button type="primary" id="vt-review-comment" disabled={blocked || !note.trim() || !anchor}
                  onClick={() => submit({ action: "comment", message: note.trim(), at_ms: at, severity })}>
                  添加批注
                </Button>
              </div>
            </section>
            {editor ? <>
              <p className="vt-muted">{note.trim() ? "请先提交或清空编辑中的批注。" : unresolved ?
                "存在阻断或需修改项。仅管理员可说明理由后例外通过。" :
                "复核商品事实、字幕与画面后再通过。退回前请先标注目标镜头。"}</p>
              <div className="vt-review-actions">
                <Button id="vt-review-return" disabled={blocked || !comments.length || !!note.trim()}
                  onClick={() => setConfirm("changes_requested")}>退回返修</Button>
                <Button id="vt-review-approve" type="primary"
                  disabled={blocked || !!note.trim() || (unresolved && project.role !== "admin")}
                  onClick={() => setConfirm("approved")}>{unresolved ? "例外通过" : "通过审核"}</Button>
              </div>
            </> : <p className="vt-muted">可添加批注。审核决定由项目编辑或管理员提交。</p>}
          </>}
          {returned && !review.child_render_id && editor && target && shot && <>
            {!canRevise && <p>本地渲染未启用或有任务正在制作，请稍后刷新。</p>}
            {comments.length > 1 && <p className="vt-muted">点击一条批注选择本次返修的镜头。</p>}
            <Button type="primary" disabled={blocked} onClick={() => {player.current?.pause();editTimeline(true);}}>
              时间线编辑与画面修复
            </Button>
            {editing && <TimelineEditor key={target.id} review={review} story={story} comment={target}
              canRevise={canRevise} original={video} selectRun={selectRun} close={()=>editTimeline(false)} />}
            <RevisionForm key={target.id} shot={shot} story={story} comment={target}
              next={next} disabled={blocked || !canRevise} confirm={setConfirm} />
          </>}
        </>}
      </section>
    </div>

    {typeof confirm === "object" && <SoundtrackFields title={"生成返修版 v" + next}
      revision requireAudio={voiced} shots={revisedShots} session={session} story={story.id}
      version={run.script_version_id} disabled={blocked || !canRevise} error={error}
      submit={audio => submit(confirm, audio)} cancel={() => { setError(""); setConfirm(undefined); }}>
      <strong>返修镜头 {shot?.number} · {time(target.at_ms)}，保留原版</strong>
      <p>字幕　{confirm.subtitle}</p>
      <p>素材　{project.assets.find(a => a.versionId === confirm.asset_version_id)?.name}</p>
    </SoundtrackFields>}

    {typeof confirm === "string" && <Modal open centered width={460}
      title={decisionLabel + " · 成片 v" + run.delivery_version}
      okText={"确认" + decisionLabel}
      okButtonProps={{ id: "vt-review-confirm", disabled: blocked ||
        !reason.trim() || (needsException && !exception.trim()) }}
      cancelText="取消" confirmLoading={saving} closable={!saving} keyboard={!saving}
      onOk={decide} onCancel={() => {
        if (saving) return;
        setReason(""); setException(""); setError(""); setConfirm(undefined);
      }}>
      <div className="vt-drawer vt-review-confirm">
        <p>{confirm === "approved" ? "本版将被选定为交付版本，不会自动发布。" :
          "退回后本版审核记录只读。请再选择一条批注并确认返修内容。"}</p>
        <label htmlFor="vt-review-reason">审核说明</label>
        <Input.TextArea id="vt-review-reason" value={reason} rows={3} maxLength={500}
          onChange={event => setReason(event.target.value)} disabled={saving} />
        {needsException && <>
          <strong>请逐项复核以下 {openIssues.length} 条意见</strong>
          <div className="vt-review-notes">
            {openIssues.map(c => <p key={c.id}>{time(c.at_ms)} · {levels[c.severity]} · {c.message}</p>)}
          </div>
          <label htmlFor="vt-review-exception">例外通过理由（必填）</label>
          <Input.TextArea id="vt-review-exception" value={exception} rows={3} maxLength={500}
            disabled={saving} onChange={event => setException(event.target.value)} />
        </>}
        {failure}
      </div>
    </Modal>}
  </Modal>;
}

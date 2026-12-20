import { Alert, Button, Checkbox, Input, InputNumber, Modal, Segmented, Select, Spin, Tag } from "antd";
import { useEffect, useRef, useState, type ReactNode } from "react";

import { DeliveryLinks } from "../studio/DeliveryLinks";
import { canEdit } from "../video-tools/host-adapter";
import type {
  LiveSession, Mix, MixChecks, MixEvent, MixReviewInput, MixSheet, Severity,
} from "../video-tools/live-host";
import { useVideoTools } from "../video-tools/VideoToolsProvider";

const levels = { note: "建议", change: "需修改", blocker: "阻断" };
const checks: Record<keyof MixChecks, string> = {
  opening: "开头三秒与首句相符",
  product: "商品外观、规格和卖点准确",
  semantics: "逐段画面与口播语义匹配",
  text: "字幕、品牌与画内文字已核对",
  continuity: "转场、构图和动作连贯",
  audio: "声音授权、同步和首尾正常",
  overall: "全片表达清晰自然，可交付",
};
const fields = Object.keys(checks) as (keyof MixChecks)[];
type Action = "approved" | "changes_requested" | "select";
type Comment = MixEvent & { severity: Severity; shot_number: number; at_ms: number; end_ms: number };

export function requiresFix(e: MixEvent): e is Comment {
  return e.action === "comment" && (e.severity === "change" || e.severity === "blocker");
}

export function hasMixAudio(mix: Mix & { voice_source?: string }) {
  return !!(mix.audio_version_id || mix.generated_bed || mix.voice_source === "reference_audio");
}

export function mixStatus(mix: Mix) {
  if (mix.review_decision === "approved") return "已通过";
  if (mix.review_decision === "changes_requested") return "已退回";
  return { queued: "排队中", running: "正在渲染", waiting_review: "待审核", failed: "渲染失败" }[mix.status];
}

function Note({ event, seek }: { event: MixEvent; seek: (ms: number) => void }) {
  return <div className="vt-box inset">
    <div className="vt-row">
      {event.severity && <Tag color={event.severity === "blocker" ? "red" :
        event.severity === "change" ? "orange" : "processing"}>{levels[event.severity]}</Tag>}
      {event.at_ms != null && event.end_ms != null &&
        <Button size="small" onClick={() => seek(event.at_ms!)}>
          第 {event.shot_number} 段 · {event.at_ms}–{event.end_ms} ms
        </Button>}
      <small className="vt-muted">v{event.source_version} · 成员 {event.actor_id.slice(0, 6)} · {new Date(event.created_at).toLocaleString("zh-CN")}</small>
    </div>
    <p>{event.message}</p>
    {event.exception_reason && <p>例外说明 · {event.exception_reason}</p>}
  </div>;
}

interface Props {
  session: LiveSession;
  mix: Mix;
  historical: boolean;
  canRevise: boolean;
  reviewFirst: boolean;
  ready: boolean;
  played: boolean;
  now: () => number;
  seek: (ms: number) => void;
  update: (data: MixSheet) => void;
  revise: (data: MixSheet) => void;
  dirty: (value: boolean) => void;
  children: ReactNode;
}

export function MixReview({ session, mix, reviewFirst, historical, canRevise, ready, played, now, seek,
  update, revise, dirty, children }: Props) {
  const { project, execute, busy } = useVideoTools();
  const [sheet, setSheet] = useState<MixSheet>();
  const [tab, setTab] = useState(reviewFirst || mix.parent_mix_id || mix.review_decision ? "review" : "cuts");
  const [issue, setIssue] = useState("");
  const [comment, setComment] = useState("");
  const [severity, setSeverity] = useState<Severity>("change");
  const [from, setFrom] = useState<number | null>(0);
  const [to, setTo] = useState<number | null>(Math.ceil(mix.shots[0].frames * 1000 / 30));
  const [checked, setChecked] = useState<Partial<MixChecks>>({});
  const [addressed, setAddressed] = useState<string[]>([]);
  const [decision, setDecision] = useState<Action>();
  const [reason, setReason] = useState("");
  const [exception, setException] = useState("");
  const [overrides, setOverrides] = useState<string[]>([]);
  const retry = useRef<{ signature: string; key: string } | null>(null);
  const editor = canEdit(project.role);
  const admin = project.role === "admin";
  const count = Object.keys(checked).length;
  const comments = sheet?.events.filter(e => e.action === "comment") ?? [];
  const result = sheet?.events.find(e => e.action !== "comment");
  const pending = comments.filter(requiresFix);
  const previous = sheet?.parent_events.filter(requiresFix) ?? [];
  const mutable = sheet && !sheet.read_only && !historical && !issue;
  const waiting = editor && mutable && !sheet.mix.review_decision;
  const blocked = busy || !ready || !mutable;
  const override = decision === "approved" && pending.length > 0;
  const selected = sheet?.selected_output_version_id === mix.output_version_id;
  const canApprove = waiting && editor && !blocked && played && sheet.technical_ok && !comment.trim() &&
    count === fields.length && previous.every(e => addressed.includes(e.id)) && (!pending.length || admin);
  const canReturn = waiting && editor && !blocked && pending.length > 0 && !comment.trim();
  const canSelect = editor && !blocked && sheet.technical_ok && !selected && sheet.mix.review_decision === "approved";
  const total = Math.ceil(mix.frame_count * 1000 / 30);
  let elapsed = 0;
  const ranges = mix.shots.map(shot => {
    const start = Math.ceil(elapsed * 1000 / 30);
    elapsed += shot.frames;
    return { start, end: Math.ceil(elapsed * 1000 / 30), slot: shot.slot };
  });
  const anchor = ranges.find(r => from != null && from >= r.start && from < r.end);
  const validRange = anchor && from != null && to != null && to > from && to <= anchor.end;

  useEffect(() => {
    dirty(Boolean(comment.trim() || count || addressed.length));
  }, [comment, count, addressed, dirty]);

  useEffect(() => {
    const controller = new AbortController();
    session.mixReview(mix.id, controller.signal).then(data => {
      if (controller.signal.aborted) return;
      if (data.mix.id !== mix.id || data.mix.output_version_id !== mix.output_version_id ||
          data.mix.run_id !== mix.run_id || data.mix.project_id !== project.id) throw new Error();
      setSheet(data);
      update(data);
    }).catch(() => {
      if (!controller.signal.aborted) setIssue("无法载入本版审核记录。请核对权限并刷新最新。");
    });
    return () => controller.abort();
  }, [session, mix.id, mix.output_version_id, mix.run_id, project.id, update]);

  function pin() {
    const ms = Math.min(total - 1, now());
    const shot = ranges.find(r => ms >= r.start && ms < r.end);
    if (!shot) return;
    seek(ms);
    setFrom(ms);
    setTo(shot.end);
    setTab("notes");
  }

  function cancel() {
    setDecision(undefined);
    setReason("");
    setException("");
    setOverrides([]);
  }

  async function submit(action: Action | "comment") {
    if (blocked || !mix.output_version_id ||
      (action === "comment" && (!waiting || !validRange || !comment.trim())) ||
      (action === "approved" && !canApprove) || (action === "changes_requested" && !canReturn) ||
      (action === "select" && !canSelect)) return;
    const message = action === "comment" ? comment.trim() : reason.trim();
    const signature = JSON.stringify([action, message, from, to, severity, exception.trim(), sheet.selected_output_version_id]);
    if (retry.current?.signature !== signature) retry.current = { signature, key: crypto.randomUUID() };
    const ids = { request_key: retry.current.key, output_version_id: mix.output_version_id };
    const send = () => {
      if (action === "select") return session.selectMix(mix.id, {
        ...ids, previous_selected_output_version_id: sheet.selected_output_version_id, confirmed: true,
      });
      const input: MixReviewInput = action === "comment" ?
        { ...ids, action, message, at_ms: from!, end_ms: to!, severity } : action === "changes_requested" ?
        { ...ids, action, message } : { ...ids, action, message, checks: checked as MixChecks,
          reviewed_comment_ids: addressed,
          ...(override ? { exception_reason: exception.trim(), exception_comment_ids: overrides } : {}) };
      return session.reviewMix(mix.id, input);
    };
    let data = await execute(send, { refreshProject: false });
    if (!data) return;
    if (data.mix.id !== mix.id || data.mix.output_version_id !== mix.output_version_id ||
      data.mix.project_id !== project.id || data.mix.run_id !== mix.run_id) {
      cancel();
      setIssue("返回的审核版本与当前成片不一致，请刷新最新。");
      return;
    }
    if (action === "approved" && data.mix.review_decision === "approved") {
      // Selection is a separate, optimistic write. Never replace an intervening selection.
      const selection = {request_key:crypto.randomUUID(), output_version_id:mix.output_version_id,
        previous_selected_output_version_id:sheet.selected_output_version_id, confirmed:true as const};
      const picked = await execute(() => session.selectMix(mix.id,selection), { refreshProject:false });
      if (picked?.mix.id === mix.id && picked.mix.output_version_id === mix.output_version_id
        && picked.mix.run_id === mix.run_id && picked.mix.project_id === project.id) data = picked;
    }
    cancel();
    retry.current = null;
    setSheet(data);
    update(data);
    setComment("");
    setChecked({});
    setAddressed([]);
    if (action !== "comment") setTab("review");
  }

  const label = decision === "select" ? sheet?.selected_version ? "更换选片" : "选定此版" :
    decision === "changes_requested" ? "退回返修" : override ? "例外通过" : "通过审核";
  const enabled = decision === "select" ? canSelect : reason.trim() &&
    (decision === "changes_requested" ? canReturn : canApprove &&
    (!override || (exception.trim() && pending.every(e => overrides.includes(e.id)))));

  return <section className="vt-stack vt-mix-review" aria-label="逐版审核">
    <div className="vt-row">
      <Segmented block value={tab} onChange={value => setTab(String(value))}
        options={[{ label: "镜头核对", value: "cuts" }, { label: "批注 " + comments.length, value: "notes" },
          { label: "G2 审核", value: "review" }]} />
      {waiting && <Button size="small" disabled={blocked} onClick={pin}>批注当前帧</Button>}
    </div>
    {issue && <Alert type="warning" showIcon title={issue} />}
    {tab === "cuts" ? <>
      {sheet?.warnings.length ? <p className="vt-muted">核对提示 · {sheet.warnings.join("；")}</p> : null}
      {children}
    </> : !sheet ? !issue && <Spin /> : tab === "notes" ? <>
      {waiting && <div className="vt-box">
        <div className="vt-row">
          <strong>{anchor ? "第 " + anchor.slot + " 段 · " + anchor.start + "–" + anchor.end + " ms" : "时间已超出片长"}</strong>
          <Select aria-label="混剪批注级别" size="small" disabled={busy}
            value={severity} onChange={setSeverity} options={Object.entries(levels).map(([value, label]) => ({ value, label }))} />
        </div>
        <div className="vt-mix-range">
          <InputNumber aria-label="批注起点" suffix="ms" disabled={busy} value={from} min={0} max={total - 1}
            precision={0} onChange={setFrom} />
          <InputNumber aria-label="批注终点" suffix="ms" disabled={busy} value={to} min={1} max={total}
            precision={0} onChange={setTo} />
          <Button disabled={!validRange || !ready} onClick={() => seek(from!)}>定位起点</Button>
        </div>
        {!validRange && <span className="vt-danger">起点必须早于终点，批注范围需在同一镜头内。</span>}
        <Input.TextArea disabled={busy} maxLength={500} rows={2} value={comment} aria-label="混剪批注"
          placeholder="说明画面、音轨或商品问题及修改建议" onChange={e => setComment(e.target.value)} />
        <div className="vt-row">
          <small className="vt-muted">阻断和需修改项可退回返修</small>
          <Button type="primary" disabled={blocked || !validRange || !comment.trim()} onClick={() => submit("comment")}>
            添加批注
          </Button>
        </div>
      </div>}
      <div className="vt-mix-list">
        {!comments.length && <p className="vt-muted">本版暂无批注。</p>}
        {comments.toReversed().map(e => <Note key={e.id} event={e} seek={seek} />)}
      </div>
      {waiting && editor && pending.length > 0 &&
        <Button disabled={!canReturn} onClick={() => setDecision("changes_requested")}>退回返修</Button>}
    </> : <>
      <div key={result?.id ?? "pending"} className="vt-mix-list">
        <div className="vt-row">
          <strong>v{mix.version} · {mixStatus(sheet.mix)}{selected && " · 已选定"}</strong>
          <Tag color={sheet.technical_ok ? "green" : "red"}>{sheet.technical_ok ? "技术检查通过" : "技术检查未通过"}</Tag>
        </div>
        {result && <Note event={result} seek={seek} />}
        {sheet.parent_version && <div className="vt-box">
          <strong>返修自 v{sheet.parent_version} · 历次返修问题</strong>
          {previous.map(e => <div key={e.id} className="vt-stack">
            <Note event={e} seek={seek} />
            {waiting && editor && <Checkbox disabled={blocked} checked={addressed.includes(e.id)}
              onChange={ev => setAddressed(ev.target.checked ? [...addressed, e.id] : addressed.filter(id => id !== e.id))}>
              已在新版对照复核此项
            </Checkbox>}
          </div>)}
        </div>}
        {waiting && editor && !!pending.length &&
          <Alert type="warning" showIcon title={"本版有 " + pending.length + " 条需处理的批注"}
            description="可退回返修。仅管理员逐项复核并说明理由后可例外通过。" />}
        {((waiting && editor) || result?.checks) && <>
          <div className="vt-row">
            <strong>人工复核 · {result?.checks ? fields.length : count}/{fields.length}</strong>
            {waiting && !played && <span className="vt-muted">请先播放{hasMixAudio(mix) ? "并试听" : ""}本版成片</span>}
          </div>
          <div className="vt-mix-checks">
            {fields.map(key => {
              const title = key === "audio" && !hasMixAudio(mix) ? "确认无声为预期效果" : checks[key];
              return result?.checks ? <span className="vt-mix-done" key={key}>
                <b>✓</b> {title}
              </span> : <Checkbox key={key} checked={!!checked[key]}
              disabled={blocked || !waiting || !played || !editor}
              onChange={ev => {
                const next = { ...checked };
                if (ev.target.checked) next[key] = true; else delete next[key];
                setChecked(next);
              }}>
              {title}
            </Checkbox>;
            })}
          </div>
        </>}
        {result?.action === "changes_requested" && sheet.child_mix_id &&
          <p className="vt-muted">已生成返修任务。可在版本列表查看新版进度及复核记录。</p>}
        {result?.action === "approved" &&
          <p>{selected ? "已选为本次预检的交付版本。选片不会自动发布。" :
            "本版已通过人工审核。" + (sheet.selected_version ? "当前选片为 v" + sheet.selected_version + "。" : "待选定交付版本。")}</p>}
      </div>
      {waiting && editor && <div className="vt-row">
        <span className="vt-muted">{comment.trim() ? "请先提交或清空编辑中的批注" : "通过并选定后可在发布页排期"}</span>
        <div className="vt-inline">
          {!!pending.length && <Button disabled={!canReturn} onClick={() => setDecision("changes_requested")}>退回返修</Button>}
          <Button type="primary" disabled={!canApprove} onClick={() => setDecision("approved")}>
            {pending.length ? "例外通过" : "通过审核"}
          </Button>
        </div>
      </div>}
      {selected && mix.output_version_id && <DeliveryLinks outputId={mix.output_version_id}/>}
      {editor && mutable && result?.action === "approved" && !selected &&
        <Button type="primary" disabled={!canSelect} onClick={() => setDecision("select")}>
          {sheet.selected_version ? "更换选片" : "选定此版"}
        </Button>}
      {editor && mutable && result?.action === "changes_requested" && !sheet.child_mix_id &&
        <Button type="primary" disabled={busy || !canRevise} onClick={() => revise(sheet)}>按批注返修</Button>}
    </>}
    {decision && <Modal open centered title={label + " · v" + mix.version}
      okText={decision === "approved" ? "确认通过并选定" : "确认" + label} cancelText="取消" okButtonProps={{ disabled: !enabled }}
      confirmLoading={busy} closable={!busy} keyboard={!busy} mask={{ closable: false }}
      onCancel={() => !busy && cancel()} onOk={() => enabled && submit(decision)}>
      <div className="vt-drawer vt-stack">
        {decision === "select" ? <p>{sheet?.selected_version ? "将从 v" + sheet.selected_version + " 换为 v" + mix.version :
          "选定 v" + mix.version + " 为本次预检的交付版本"}。保留其他版本和审核记录，不会自动发布。</p> : <>
          <p>{decision === "approved" ? "请确认已完整看听本版成片。通过后锁定审核结论，并选定此版用于发布排期。" :
            "退回后可按批注调整镜头并生成新版，本版意见将保留。"}</p>
          {decision==="approved" && sheet?.selected_version && <p>当前选片 v{sheet.selected_version} 将被替换，已确认的发布计划不变。</p>}
          <label htmlFor="mix-reason">{decision === "approved" ? "审核说明" : "退回原因及修改要求"}</label>
          <Input.TextArea id="mix-reason" maxLength={500} value={reason} disabled={busy}
            onChange={e => setReason(e.target.value)} />
        </>}
        {override && <>
          <div className="vt-mix-list">
            {pending.map(e => <Checkbox key={e.id} checked={overrides.includes(e.id)} disabled={busy}
              onChange={ev => setOverrides(ev.target.checked ? [...overrides, e.id] : overrides.filter(id => id !== e.id))}>
              已核对第 {e.shot_number} 段 · {levels[e.severity]} · {e.message}
            </Checkbox>)}
          </div>
          <Input.TextArea aria-label="例外通过理由" placeholder="逐项说明接受这些问题的理由" maxLength={500}
            value={exception} disabled={busy} onChange={e => setException(e.target.value)} />
        </>}
      </div>
    </Modal>}
  </section>;
}

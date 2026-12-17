import { Alert, Button, Input, Radio } from "antd";
import { useState } from "react";
import type { Attempt, Batch, Outcome, Plan, Resolution } from "./api";
import { Dialog, timeLabel, type DialogProps } from "./PlanDialog";

export const stages = {
  confirmed_sent: "人工确认已发", retry_allowed: "确认未发 · 可重新导出",
  exported: "已导出 · 待模拟", simulated: "模拟成功", failed: "模拟失败", needs_review: "回执待核",
};
const outcomes = { success: "模拟成功", failed: "模拟失败", timeout: "模拟超时" };

const receiptLabels = { ...stages, ...outcomes };

export function ExportDialog({ plans, ...props }: DialogProps & { plans: Plan[] }) {
  const { api, submit } = props;
  function save() {
    const plan_ids = plans.map(plan => plan.id);
    submit({ plan_ids }, async key => {
      const batch = await api.pack(key, plan_ids);
      // Large export preparation may outlast the user gesture needed by the disk picker.
      const large = plans.reduce((total, plan) => total + plan.video_size, 0) >= 256 * 1024 ** 2;
      if (large && "showSaveFilePicker" in window && !navigator.userActivation?.isActive) {
        return "交接包已生成。请在「交接批次」点击下载，选择磁盘保存位置。";
      }
      try {
        await api.download(batch, large);
      } catch (e) {
        throw new DownloadError(e instanceof Error ? e.message : "下载失败。");
      }
      return "交接包已生成。可在「交接批次」查看每行的尝试编号。";
    });
  }
  return <Dialog {...props} title={"导出本地交接包 · " + plans.length + " 条"} ok="确认导出 ZIP" save={save}
    ready={plans.length > 0 && plans.length <= 10}>
    <p>ZIP 含 DraftPilot.csv、manifest.json 和视频。账号、链接及排期留在工作台。解压后请保持目录结构不变。</p>
    {new Set(plans.map(p => p.account)).size > 1 &&
      <Alert type="warning" showIcon title="此批包含多个账号。请在工作台按行号和尝试编号核对归属。" />}
    {plans.map((p, i) => <section key={p.id} className="vt-box dark">
      <b>{i + 1} · {p.account} · {timeLabel(p.scheduled_at)}</b>
      <span className="vt-muted">{p.label} · 计划 v{p.version}</span>
      <p>{p.title}</p>
      <span className="pub-tags">{p.hashtags.join(" ")}</span>
    </section>)}
    <p className="vt-muted">导出会新建交接记录。再次下载请使用原批次。此操作不会联系设备或平台。</p>
  </Dialog>;
}

// The batch already exists in this case. Do not invite a second export.
export class DownloadError extends Error {}

function ResolutionDialog({ item, plan, ...props }: DialogProps & { item: Attempt; plan: Plan }) {
  const [outcome, setOutcome] = useState<Resolution>();
  const [reason, setReason] = useState("");
  function save() {
    if (!outcome || !reason.trim()) return;
    props.submit({ attempt: item.attempt_id, outcome, reason }, async key => {
      const result = await props.api.resolve(key, item, outcome, reason.trim());
      return stages[result.status];
    });
  }
  return <Dialog {...props} title="人工核实交接" ok="确认结案" save={save} ready={!!outcome && !!reason.trim()}>
    <section className="vt-box dark">
      <strong>{item.account} · 计划 v{plan.version}</strong>
      <span>{plan.title}</span>
      <small>尝试 {item.attempt_id}</small>
    </section>
    <Radio.Group value={outcome} disabled={props.busy} onChange={e => setOutcome(e.target.value)}
      options={[{ value: "confirmed_sent", label: "确认已发" },
        { value: "retry_allowed", label: "确认未发，允许重试" }]} />
    <Input.TextArea aria-label="核实依据" placeholder="填写核实依据，不要填入凭据或密钥"
      maxLength={500} disabled={props.busy} value={reason} onChange={e => setReason(e.target.value)} />
    <p>仅记录人工结论。不会联系平台或自动重试，重新导出仍需满足全部确认条件。</p>
  </Dialog>;
}

export function ReceiptDialog(props: DialogProps & { item: Attempt; plan: Plan }) {
  return props.item.status === "needs_review" ? <ResolutionDialog {...props} /> : <SimulateDialog {...props} />;
}

function SimulateDialog({ item, plan, ...props }: DialogProps & { item: Attempt; plan: Plan }) {
  const [outcome, setOutcome] = useState<Outcome>();
  function save() {
    if (!outcome) return;
    props.submit({ attempt: item.attempt_id, outcome }, async key => {
      const result = await props.api.simulate(key, item, outcome);
      return "已记录模拟回执 · " + stages[result.status];
    });
  }
  return <Dialog {...props} title="记录模拟回执" ok="确认记录模拟回执" save={save} ready={!!outcome}>
    <section className="vt-box dark">
      <strong>第 {item.row} 行 · {item.account} · 计划 v{plan.version}</strong>
      <span>{plan.title}</span>
      <span className="pub-tags">{plan.hashtags.join(" ")}</span>
      <small className="vt-muted">尝试 {item.attempt_id}</small>
    </section>
    <Radio.Group aria-label="模拟结果" disabled={props.busy} value={outcome} onChange={e => setOutcome(e.target.value)}
      options={Object.entries(outcomes).map(([value, label]) => ({ value, label }))} />
    <p>仅记录本次模拟。成功不代表实际存稿或发布。失败后可手动重新导出，超时或版本不符时转人工核对。</p>
  </Dialog>;
}

interface Props {
  batch: Batch;
  plans: Map<string, Plan>;
  editor: boolean;
  busy: boolean;
  receive: (item: Attempt, plan: Plan) => void;
  download: () => void;
}

export function BatchCard({ batch, plans, editor, busy, receive, download }: Props) {
  const current = (plan?: Plan) => plan?.status === "confirmed" && !plan.blockers.length;
  const historical = batch.items.some(row => !current(plans.get(row.plan_id)));
  return <section className="vt-box dark">
    <div className="vt-row">
      <b>批次 {batch.id.slice(0, 8)} · {batch.items.length} 条</b>
      <div className="vt-inline">
        <span className="vt-muted">{timeLabel(batch.created_at)}</span>
        {editor && <Button size="small" disabled={busy} onClick={download}>再次下载 ZIP</Button>}
      </div>
    </div>
    {historical && <p className="pub-warning">此批包含历史计划。再次下载保留原成片、文案和顺序，请勿按旧排期重复发布。</p>}
    {batch.items.map(item => {
      const plan = plans.get(item.plan_id);
      const review = item.status === "needs_review";
      return <article key={item.attempt_id} className="vt-box">
        <div className="vt-row">
          <div className="vt-inline">
            <b>第 {item.row} 行 · {item.account}</b>
            <span className={"vt-pill " + (review ? "warning" : "primary")}>{stages[item.status]}</span>
            {!current(plan) && <span className="vt-pill">历史计划</span>}
          </div>
          {editor && plan && review && <Button size="small" disabled={busy}
            onClick={() => receive(item, plan)}>人工结案</Button>}
          {editor && plan && item.status === "exported" && <Button size="small" disabled={busy}
            onClick={() => receive(item, plan)}>模拟回执</Button>}
        </div>
        {plan && <>
          <span className="vt-muted">{plan.label} · 计划 v{plan.version} · {timeLabel(plan.scheduled_at)}</span>
          <p>{plan.title}</p>
          <span className="pub-tags">{plan.hashtags.join(" ")}</span>
        </>}
        {review && <p className="pub-warning">结果尚未核实。请人工核对原计划、尝试编号与回执，暂停重试。</p>}
        <details>
          <summary>尝试 {item.attempt_id.slice(0, 8)} · 回执记录 {item.receipts.length} 条</summary>
          <p>批次 {batch.id}</p>
          <p>尝试 {item.attempt_id}</p>
          <p>计划版本 {item.plan_id}</p>
          <p>视频 SHA-256 {item.video_sha256}</p>
          <p>文案 SHA-256 {item.caption_sha256}</p>
          {item.receipts.map(receipt => <p key={receipt.id}>
            {timeLabel(receipt.created_at)} · {receiptLabels[receipt.outcome]} · {receipt.reason || "已记录"} · {receipt.id}
          </p>)}
        </details>
      </article>;
    })}
  </section>;
}

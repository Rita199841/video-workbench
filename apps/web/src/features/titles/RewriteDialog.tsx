import { Alert, Button, Checkbox, Modal, Radio, Spin } from "antd";
import { useEffect, useRef, useState } from "react";
import { money } from "../video-tools/host-adapter";
import type { Project } from "../video-tools/types";
import { assetLabel, type Candidate, type Direction, type Output, type RewritePage, type RewriteRun, type TitleApi } from "./api";

const directions = { natural: "自然口语", scene: "使用场景", contrast: "反差开场", story: "故事叙述" };
const statuses = {
  queued: "等待执行", running: "正在改写", waiting_review: "待人工审核", confirmed: "已采纳",
  discarded: "已放弃", failed: "改写失败", needs_reconciliation: "调用结果待核实",
  edited: "转人工已保存", superseded: "原稿已失效",
};
const running = (run: RewriteRun) => run.status === "queued" || run.status === "running";

interface Props {
  item: Candidate;
  api: TitleApi;
  project: Project;
  output?: Output;
  busy: boolean;
  error: string;
  cancel: () => void;
  execute: <T>(work: () => Promise<T>) => Promise<T | undefined>;
  edit: (rewrite: { id: string; text: string; issues: string[] }) => void;
  submit: (work: () => Promise<string>, tab: "candidates") => void;
}

function gate(page: RewritePage) {
  if (!page.configured || !page.provider || !page.model || page.reserve_cents <= 0) {
    return "AI 改写尚未启用，请联系管理员配置模型和单次预留金额。仍可使用人工改写。";
  }
  if (page.budget.pending_by_kind.title_rewrite) return "标题改写有待核实费用，请先在「费用台账」核实账单。";
  if (page.budget.available_cents < page.reserve_cents) return "余额不足，请先在「费用台账」调整上限。";
  return page.blockers.join(" · ");
}

function History({ runs, readOnly }: { runs: RewriteRun[]; readOnly: boolean }) {
  return <details open={readOnly}>
    <summary>改写记录 · {runs.length} 次</summary>
    {runs.map(run => <section key={run.id} className="vt-box inset">
      <div className="vt-row">
        <span>{directions[run.direction]} · {run.model} · {statuses[run.status]}</span>
        <span className="vt-muted">{new Date(run.created_at).toLocaleString("zh-CN")}</span>
      </div>
      {run.text && <p>{run.text}</p>}
      {run.error && <p className="vt-danger">{run.error}</p>}
      {!!run.issues.length && <p className="vt-title-warning">{run.issues.join(" · ")}</p>}
      <span className="vt-muted">任务 {run.id}</span>
      {run.charge_id && <span className="vt-muted">费用记录 {run.charge_id}</span>}
      {run.result_candidate_id && <span className="vt-muted">新版候选 {run.result_candidate_id}</span>}
    </section>)}
  </details>;
}

export function RewriteDialog({ item, api, project, output, busy, error, cancel, edit, submit, execute }: Props) {
  const [page, setPage] = useState<RewritePage>();
  const [direction, setDirection] = useState<Direction>("natural");
  const [consent, setConsent] = useState(false);
  const [reviewed, setReviewed] = useState(false);
  const [sending, setSending] = useState(false);
  const [issue, setIssue] = useState("");
  const [refresh, setRefresh] = useState(0);
  const request = useRef<{ signature: string; id: string } | null>(null);
  const locked = busy || sending;
  const selected = item.status === "selected";
  const readOnly = !output || (item.status !== "active" && !selected) || page?.digest === "";

  function reload() {
    setConsent(false);
    setReviewed(false);
    setIssue("");
    setPage(undefined);
    setRefresh(value => value + 1);
  }

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    let timer: number;
    async function load() {
      try {
        const next = await api.rewrites(item.id, signal);
        if (signal.aborted) return;
        // Check the ledger of requests before allowing a retry after a lost response.
        const pending = request.current;
        if (pending && next.runs.some(run => run.request_id === pending.id)) request.current = null;
        setPage(next);
        setIssue(pending && request.current ? "提交结果尚未确认。请先刷新记录，重试同一请求将沿用原编号。" : "");
        if (next.digest && next.runs.some(running)) timer = window.setTimeout(load, 1800);
      } catch (e) {
        if (!signal.aborted) setIssue(e instanceof Error ? e.message : "无法读取改写记录，请刷新。");
      }
    }
    void load();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [api, item.id, refresh]);

  const active = !readOnly && page?.runs.find(run => running(run) || run.status === "waiting_review");
  const draft = active && active.status === "waiting_review" ? active : undefined;
  const quote = !readOnly && !active && page;
  const reason = quote ? gate(quote) : "";
  const context = page?.context;

  async function start() {
    if (!quote || reason || !consent || locked) return;
    const signature = JSON.stringify([quote.digest, direction, quote.provider, quote.model, quote.reserve_cents]);
    if (request.current?.signature !== signature) request.current = { signature, id: crypto.randomUUID() };
    const requestId = request.current.id;
    setSending(true);
    setConsent(false);
    try {
      const run = await execute(() => api.startRewrite(item.id, requestId, direction, quote));
      if (run) reload();
      else {
        setPage(undefined);
        setIssue("改写提交未确认。请先刷新任务和费用记录，避免重复付费。");
      }
    } finally {
      setSending(false);
    }
  }

  const acceptable = !!draft?.text && !draft.stale && !draft.issues.length && reviewed;
  function decide(choice: "accept" | "discard") {
    if (!draft || locked || (choice === "accept" && !acceptable)) return;
    submit(async () => {
      await api.reviewRewrite(item.id, draft.id, choice, selected);
      return choice === "accept" ? "已保存 AI 改写新版，请复核后重新选定。" : "已放弃草稿，原候选和选定状态未变。";
    }, "candidates");
  }

  return <Modal open centered width={710} title={readOnly ? "AI 改写记录" : "AI 创意改写"}
    footer={null} closable={!locked} mask={{ closable: false }} keyboard={!locked} onCancel={cancel}>
    <div className="vt-drawer vt-stack vt-title-form">
      <div className="vt-row">
        <span className="vt-muted">{project.name} · {output ? assetLabel(output.label) : "原选片 " + item.output_version_id.slice(0, 8)}
          {" · 候选 v"}{item.version}{readOnly ? " · 仅查看" : selected && " · 已选定"}</span>
        <Button size="small" disabled={locked} onClick={reload}>刷新记录</Button>
      </div>
      <div className="vt-rewrite-compare">
        <section className="vt-box inset">
          <span className="vt-muted">原稿 · v{item.version}</span>
          <strong className="vt-title-copy">{readOnly ? item.title : context?.title ?? item.title}</strong>
          <span className="vt-title-tags">{(readOnly ? item.hashtags : context?.tags ?? item.hashtags).join(" ")}</span>
        </section>
        {active && <section className="vt-box accent" role="status">
          <div className="vt-row">
            <b>AI 草稿 · {directions[active.direction]}</b>
            <span className="vt-pill primary">{statuses[active.status]}</span>
          </div>
          {draft ? <strong className="vt-title-copy">{draft.text}</strong> :
            <p><Spin size="small" /> 关闭窗口后任务仍会继续。可稍后从此候选重新打开。</p>}
          <span className="vt-muted">{active.model} · 保留原标签</span>
        </section>}
      </div>
      {!page && !issue && <Spin />}
      {(error || issue) && <Alert showIcon type="error" title={error || issue} />}
      {page && context && !readOnly && <>
        <section className="vt-box inset">
          <div className="vt-row">
            <b>{quote ? "外发文本预览" : "成片依据"} · {context.product}</b>
            <span className="vt-muted">{quote ? "含上方原稿和标签，不发送音视频" : "请逐条核对草稿"}</span>
          </div>
          <div className="vt-rewrite-evidence">
            {context.evidence.map((point, i) => <p key={i}>{assetLabel(point)}</p>)}
          </div>
          {!!context.forbidden.length && <p className="vt-title-warning">项目禁用词 · {context.forbidden.join("、")}</p>}
          {quote && <p className="vt-muted">原稿可能含历史标题原文。不会发送整个标题库或历史作品指标。</p>}
        </section>
        {quote && <>
          <div className="vt-inline">
            <b>改写方向</b>
            <Radio.Group className="vt-rewrite-options" aria-label="改写方向" value={direction} disabled={locked || !!reason}
              onChange={e => { setDirection(e.target.value); setConsent(false); }}
              options={Object.entries(directions).map(([value, label]) => ({ value, label }))} />
          </div>
          <section className="vt-box">
            <div className="vt-row">
              <b>{page.provider && page.provider + " · "}{page.model || "未配置模型"}</b>
              <span>可用 {money(page.budget.available_cents)} · 单次预留 <b>{money(page.reserve_cents)}</b></span>
            </div>
            {reason ? <span role="status" className="vt-title-warning">{reason}</span> : <>
              <p className="vt-muted">提交后仅生成一条草稿。有用量但无人民币金额时，按配置汇率折算或按本次预留额预估。实际费用可能超出预留。</p>
              <Checkbox checked={consent} onChange={e => setConsent(e.target.checked)} disabled={locked}>
                我有权外发上述文本和改写方向，同意本次付费调用
              </Checkbox>
            </>}
          </section>
        </>}
        {page.budget.pending_by_kind.title_rewrite > 0 && active &&
          <span className="vt-title-warning">标题改写有 {page.budget.pending_by_kind.title_rewrite} 笔费用待核实。采纳或放弃草稿均不影响计费。</span>}
        {draft && <>
          {draft.stale && <Alert type="warning" showIcon title="来源已变化，请放弃此稿并刷新标题库。" />}
          {!!draft.issues.length && <Alert type="warning" showIcon title="草稿未通过校验，暂不可采纳"
            description={draft.issues.join(" · ")} />}
          {!!draft.warnings.length && <p className="vt-title-warning">{draft.warnings.join(" · ")}</p>}
          {!draft.stale && !draft.issues.length && <Checkbox checked={reviewed} disabled={locked}
            onChange={e => setReviewed(e.target.checked)}>
            已核对商品事实、片段和文案，同意保存为新版本。{selected && "将撤回原选定。"}新版需重新审核选定。
          </Checkbox>}
        </>}
        {quote && page.runs[0]?.error && <Alert type="warning" showIcon
          title={statuses[page.runs[0].status]} description={page.runs[0].error} />}
      </>}
      {page && (page.runs.length ? <History runs={page.runs} readOnly={readOnly} /> : readOnly && <p>此候选暂无 AI 改写记录。</p>)}
      <div className="vt-row">
        <Button disabled={locked} onClick={cancel}>返回标题库</Button>
        {quote && <Button type="primary" loading={sending} disabled={locked || !!reason || !consent}
          onClick={start}>确认外发并预留</Button>}
        {draft && <div className="vt-inline">
          <Button disabled={locked} onClick={() => decide("discard")}>放弃草稿</Button>
          {draft.text && !draft.stale && <Button disabled={locked}
            onClick={() => edit({ id: draft.id, text: draft.text!, issues: draft.issues })}>转人工改写</Button>}
          <Button type="primary" loading={busy} disabled={locked || !acceptable}
            onClick={() => decide("accept")}>采纳为新版</Button>
        </div>}
      </div>
    </div>
  </Modal>;
}

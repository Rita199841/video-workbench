import { Alert, App, Button, Checkbox, Input, Modal, Spin, Tabs } from "antd";
import { useEffect, useMemo, useRef, useState } from "react";
import { canEdit } from "../video-tools/host-adapter";
import type { LiveSession } from "../video-tools/live-host";
import type { Project } from "../video-tools/types";
import type { Attempt, Batch, Overview, Plan } from "./api";
import { BatchCard, DownloadError, ExportDialog, ReceiptDialog, stages } from "./Handoff";
import { ConfirmPlan, PlanEditor, timeLabel } from "./PlanDialog";
import "./publish.css";

interface Props {
  session: LiveSession;
  project: Project;
  disabled: boolean;
  candidateId?: string;
}

type Action = { type: "write"; previous?: Plan; candidateId?: string }
  | { type: "confirm" | "preview"; plan: Plan }
  | { type: "export"; plans: Plan[] }
  | { type: "simulate"; item: Attempt; plan: Plan };

const states = { draft: "待 G3 确认", confirmed: "G3 已确认", superseded: "历史版本", stale: "已失效" };

export function PublishCenter({ disabled, ...props }: Props) {
  const [open, setOpen] = useState(false);
  return <>
    <Button size="small" disabled={disabled} onClick={() => setOpen(true)}>
      {props.candidateId ? "用此标题建计划" : "发布中心"}
    </Button>
    {open && <PublishWorkspace {...props} close={() => setOpen(false)} />}
  </>;
}

export function PublishWorkspace({ project, session, candidateId, close }: Omit<Props, "disabled"> & { close: () => void }) {
  const api = useMemo(() => session.publishing(project.id), [session, project.id]);
  const editor = canEdit(project.role);
  const { message } = App.useApp();
  const product = project.product;
  const [data, setData] = useState<Overview>();
  const [tab, setTab] = useState("plans");
  const [search, setSearch] = useState("");
  const [action, setAction] = useState<Action>();
  const [picked, setPicked] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const request = useRef<{ signature: string; id: string } | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    api.load(controller.signal).then(result => {
      if (controller.signal.aborted) return;
      setData(result);
      if (!refresh && candidateId && editor) {
        if (result.sources.some(source => source.candidate_id === candidateId)) setAction({ type: "write", candidateId });
        else setError("成片或预选标题已变化，请刷新标题库后重选。");
      }
    }).catch(e => {
      if (!controller.signal.aborted) setError(e instanceof Error ? e.message : "发布中心加载失败。");
    });
    return () => controller.abort();
  }, [api, candidateId, editor, refresh]);

  function open(next?: Action) {
    setAction(next);
    request.current = null;
    setError("");
  }

  function reload() {
    setData(undefined);
    setPicked([]);
    open();
    setRefresh(n => n + 1);
  }

  async function submit(payload: object, send: (key: string) => Promise<string>) {
    if (!editor || busy || !action) return;
    setBusy(true);
    setError("");
    try {
      const signature = JSON.stringify(payload);
      if (request.current?.signature !== signature) request.current = { signature, id: crypto.randomUUID() };
      const result = await send(request.current.id);
      message.open({ key: "publishing", type: action.type === "simulate" ? "info" : "success", content: result });
      if (action.type === "export") setTab("batches");
      setSearch("");
      reload();
    } catch (e) {
      if (e instanceof DownloadError) {
        setTab("batches");
        reload();
        setError("已建立交接批次，下载未完成。请在原批次重新下载。" + e.message);
      } else {
        setError(e instanceof Error ? e.message : "操作未确认，请先刷新记录。");
      }
    } finally {
      setBusy(false);
    }
  }

  async function download(batch: Batch) {
    if (!editor || busy) return;
    setBusy(true);
    setError("");
    try { await api.download(batch); }
    catch (e) { setError(e instanceof Error ? e.message : "无法下载交接包，请刷新核对。"); }
    finally { setBusy(false); }
  }

  const plans = data?.plans ?? [];
  const batches = data?.batches ?? [];
  const byId = new Map(plans.map(p => [p.id, p]));
  const live = plans.filter(p => p.status !== "superseded");
  const history = plans.filter(p => p.status === "superseded");
  const canRetry = (item?: Attempt) => item?.status === "failed" || item?.status === "retry_allowed";
  const attempts = new Map<string, Attempt>();
  for (const batch of batches) for (const item of batch.items) {
    const prior = attempts.get(item.plan_id);
    if (!prior || canRetry(prior) || item.status === "needs_review") attempts.set(item.plan_id, item);
  }
  const ready = (plan: Plan) => plan.status === "confirmed" && !plan.blockers.length &&
    (!attempts.has(plan.id) || canRetry(attempts.get(plan.id)));
  const eligible = live.filter(ready);
  const chosen = eligible.filter(p => picked.includes(p.id));
  const visible = live.filter(p => (p.account + " " + p.label + " " + p.title).toLowerCase().includes(search.trim().toLowerCase()));
  const dialog = { api, busy, error, cancel: () => open(), submit };

  function planCard(plan: Plan) {
    const old = plan.status === "superseded";
    const source = data?.sources.find(s => s.output_version_id === plan.output_version_id);
    const item = attempts.get(plan.id);
    const checked = picked.includes(plan.id);
    return <article key={plan.id} className={"vt-box " + (checked ? "accent" : "dark")}>
      <div className="vt-row">
        <div className="vt-inline">
          {editor && ready(plan) && <Checkbox aria-label={"导出 " + plan.account} checked={checked}
            disabled={busy || (!checked && picked.length >= 10)}
            onChange={() => setPicked(checked ? picked.filter(id => id !== plan.id) : [...picked, plan.id])} />}
          <strong className="pub-copy">{plan.account}</strong>
          <span className="vt-muted">计划 v{plan.version}</span>
          <span className={"vt-pill " + (plan.status === "confirmed" ? "success" :
            plan.status === "draft" ? "primary" : "")}>{states[plan.status]}</span>
          {item && <span className={"vt-pill " + (item.status === "needs_review" ? "warning" : "")}>{stages[item.status]}</span>}
        </div>
        <b>{timeLabel(plan.scheduled_at)}</b>
      </div>
      <div className="vt-row">
        <div className="pub-field">
          <span className="vt-muted">{plan.label} · {product}</span>
          <strong>{plan.title}</strong>
          <span className="pub-tags">{plan.hashtags.join(" ")}</span>
        </div>
        {!old && plan.status !== "stale" && (!editor || plan.status === "confirmed") && <Button size="small" disabled={busy}
          onClick={() => open({ type: "preview", plan })}>预览成片</Button>}
        {!old && editor && <div className="vt-inline">
          {source && <Button size="small" disabled={busy}
            onClick={() => open({ type: "write", previous: plan, candidateId: source.candidate_id })}>修订计划</Button>}
          {plan.status === "draft" && <Button size="small" type="primary" disabled={busy || !!plan.blockers.length}
            onClick={() => open({ type: "confirm", plan })}>G3 确认</Button>}
        </div>}
      </div>
      {!old && (!source || source.candidate_id !== plan.candidate_id) &&
        <p className="vt-muted">当前预选已变更。本计划仍使用创建时的成片和文案。</p>}
      {!!plan.blockers.length && <p className="pub-warning">{plan.blockers.join(" · ")}</p>}
      <details>
        <summary>商品链接与版本记录 · {plan.root_id.slice(0, 8)}</summary>
        <p>{plan.product_url}</p>
        <p>创建 {timeLabel(plan.created_at)}{plan.confirmed_at && " · G3 确认 " + timeLabel(plan.confirmed_at)}</p>
        <p>计划版本 {plan.id}</p>
        {plan.previous_id && <p>上一版 {plan.previous_id}</p>}
        <p>成片 {plan.output_version_id} · 预选候选 {plan.candidate_id}</p>
        <p>视频 SHA-256 {plan.video_sha256}</p>
        <p>文案 SHA-256 {plan.caption_sha256}</p>
      </details>
    </article>;
  }

  return <Modal open centered width={1000} title={"发布中心 · " + project.name} footer={null} onCancel={close}
    closable={!busy} mask={{ closable: !busy && !action }} keyboard={!busy && !action}>
    <div className="vt-drawer vt-stack pub-window pub-center">
      <div className="vt-row">
        <div className="vt-inline">
          <span className="vt-pill primary">本地交接</span>
          <span className="vt-muted">仅导出任务和模拟回执。不会操作设备、存入草稿或实际发布。</span>
          {!editor && <span className="vt-pill">仅查看</span>}
        </div>
        <Button size="small" disabled={busy} onClick={reload}>刷新记录</Button>
      </div>
      {error && !action && <Alert showIcon type="error" title={error} />}
      {!data ? !error && <Spin /> : <>
        <Tabs activeKey={tab} onChange={value => { setTab(value); setError(""); }}
          items={[{ key: "plans", label: "发布计划 " + live.length }, { key: "batches", label: "交接批次 " + batches.length }]} />
        {tab === "plans" ? <>
          <div className="vt-row">
            <div className="vt-inline pub-filter">
              {editor && <Button type="primary" disabled={busy || !data.sources.length} onClick={() => open({ type: "write" })}>新建计划</Button>}
              <Input allowClear className="pub-search" placeholder="搜账号、成片或标题" aria-label="搜索计划" value={search}
                onChange={e => setSearch(e.target.value)} />
            </div>
            {editor && <div className="vt-inline">
              <span className="vt-muted">可导出 {eligible.length} 条 · 已勾选 {chosen.length} / 10</span>
              <Button disabled={busy || !chosen.length} onClick={() => open({ type: "export", plans: chosen })}>批量导出 ZIP</Button>
            </div>}
          </div>
          {!data.sources.length && <p className="vt-muted">如需新建计划，请先在 A 线混剪或 B 线复刻通过 G2、选定成片，再到标题库预选标题。</p>}
          {visible.map(planCard)}
          {!visible.length && <p className="vt-muted">{search ? "没有匹配的计划。" :
            "暂无计划。同一成片可为不同账号分别设定文案和排期。"}</p>}
          {!!history.length && <details><summary>历史版本 · {history.length} 条</summary>
            <div className="vt-stack">{history.map(planCard)}</div>
          </details>}
        </> : <>
          {!batches.length && <p className="vt-muted">完成 G3 后，在发布计划勾选需要交接的版本并导出 ZIP。</p>}
          {batches.map(batch => <BatchCard key={batch.id} batch={batch} plans={byId} busy={busy} editor={editor}
            download={() => download(batch)} receive={(item, plan) => open({ type: "simulate", item, plan })} />)}
        </>}
        {editor && action?.type === "write" && <PlanEditor {...dialog} sources={data.sources} product={product}
          initial={action.candidateId} previous={action.previous} />}
        {action?.type === "preview" && <ConfirmPlan {...dialog} plan={action.plan} product={product} readOnly />}
        {editor && action?.type === "confirm" && <ConfirmPlan {...dialog} plan={action.plan} product={product} />}
        {editor && action?.type === "export" && <ExportDialog {...dialog} plans={action.plans} />}
        {editor && action?.type === "simulate" && <ReceiptDialog {...dialog} item={action.item} plan={action.plan} />}
      </>}
    </div>
  </Modal>;
}

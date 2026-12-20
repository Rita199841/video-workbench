"use client";

import { Alert, App, Button, Checkbox, Empty, Input, InputNumber, Modal, Select, Spin } from "antd";
import { useEffect, useImperativeHandle, useRef, useState, type Ref } from "react";

import { authorizedAssets, canEdit, money } from "../video-tools/host-adapter";
import { sameSource } from "../video-tools/live-host";
import type {
  AnalysisReport, LiveSession, StoryBrief, StoryPage, StoryRun, StoryShot, StoryVersion,
} from "../video-tools/live-host";
import type { Asset } from "../video-tools/types";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import { StoryEditor } from "./StoryEditor";
import "./storyboard.css";

const statuses = {
  queued: "等待执行", running: "正在创作", waiting_review: "待人工锁稿",
  confirmed: "已锁稿", failed: "生成失败", needs_reconciliation: "待核账",
};
const formats = { demo: "产品演示", ugc: "UGC 分享", talking_head: "口播" };
const processing = (run: StoryRun) => run.status === "queued" || run.status === "running";
const pageSize = 10;
const maxAssets = 24;

interface BriefInput {
  audience: string;
  language: string;
  duration: number | null;
  format: StoryBrief["content_format"];
  assets: string[];
}

function blocked(page: StoryPage, editor: boolean) {
  if (!editor) return "仅项目编辑和管理员可生成分镜、另存和锁稿。";
  if (page.runs.some(processing)) return "任务已进入队列，关闭后仍会继续。";
  if (page.budget.pending_by_kind.storyboard) return "请管理员先在「项目与费用」核实分镜费用。";
  if (!page.configured || page.provider !== "swanyo" || !page.model || page.reserve_cents <= 0) {
    return "AI 分镜未启用，请检查服务端配置和分镜预留金额。";
  }
  if (page.budget.available_cents < page.reserve_cents) return "项目余额不足，请先调整预算。";
}

export interface StoryGuard {
  leave: (action: () => void) => void;
}

interface Props {
  ref: Ref<StoryGuard>;
  session: LiveSession;
  analysisId: string;
  onLocked?: (id:string) => void;
  referenceVersionId: string;
  report: AnalysisReport;
  seek: (ms: number) => void;
  ready: boolean;
}

export function Storyboard({ ref, session, analysisId, referenceVersionId, report, seek, ready, onLocked }: Props) {
  const { message, modal } = App.useApp();
  const { project, busy, execute } = useVideoTools();
  const editor = canEdit(project.role);
  const reference = project.assets.find(a => a.versionId === referenceVersionId);
  const pool = authorizedAssets(project).filter(a =>
    a.versionId !== referenceVersionId && !sameSource(a, reference));
  const [page, setPage] = useState<StoryPage>();
  const [offset, setOffset] = useState(0);
  const [refresh, setRefresh] = useState(0);
  const [loading, setLoading] = useState(true);
  const [issue, setIssue] = useState("");
  const [selected, setSelected] = useState<string>();
  const [creating, setCreating] = useState(false);
  const [input, setInput] = useState<BriefInput>();
  const [quote, setQuote] = useState<StoryPage>();
  const [draft, setDraft] = useState<{ shots: StoryShot[]; key: string }>();
  const requestKey = useRef<string | undefined>(undefined);
  const run = page?.runs.find(r => r.id === selected) ?? page?.runs[0];
  const form = input ?? {
    audience: "", language: project.pack_config.locale ?? "英语", format: "demo", assets: [],
    duration: Math.max(1, Math.min(60, Math.round(report.shots.at(-1)!.end_ms / 1000))),
  };
  const chosen = pool.filter(a => form.assets.includes(a.versionId));
  const brief: StoryBrief = {
    product: project.product, claims: project.claims,
    forbidden: Array.from(new Set([...project.forbidden, ...(project.pack_config.banned_words ?? [])])), aspect_ratio: "9:16",
    audience: form.audience.trim(), language: form.language.trim(),
    duration_sec: form.duration ?? 0, content_format: form.format,
  };
  const showForm = creating || (!run && offset === 0 && editor);
  const dirty = !!input || !!draft;
  const paused = !!draft || !!quote || busy;

  useEffect(() => {
    if (!dirty) return;
    function protect(event: BeforeUnloadEvent) {
      event.preventDefault();
      event.returnValue = true;
    }
    window.addEventListener("beforeunload", protect);
    return () => window.removeEventListener("beforeunload", protect);
  }, [dirty]);

  useEffect(() => {
    if (paused) return;
    let active = true;
    let timer: number;
    async function load() {
      try {
        const next = await session.storyboards(analysisId, offset, pageSize);
        if (!active) return;
        if (next.runs.some(r => r.analysis_id !== analysisId || r.project_id !== project.id ||
            (r.latest && r.latest.run_id !== r.id))) {
          throw new Error("分镜记录与当前项目或拆解不一致，请重新打开。");
        }
        // Recover from a lost POST response by reading the durable request key.
        const found = requestKey.current && next.runs.find(r => r.request_key === requestKey.current);
        if (found) {
          requestKey.current = undefined;
          setSelected(found.id);
          setInput(undefined);
          setCreating(false);
        }
        setPage(next);
        setIssue("");
        if (next.runs.some(processing)) timer = window.setTimeout(load, 2500);
      } catch (error) {
        if (active) setIssue(error instanceof Error ? error.message : "无法加载分镜。");
      } finally {
        if (active) setLoading(false);
      }
    }
    void load();
    return () => { active = false; window.clearTimeout(timer); };
  }, [analysisId, session, project.id, paused, offset, refresh]);

  function leave(action: () => void) {
    if (busy) return;
    if (!dirty) return action();
    modal.confirm({
      title: draft ? "放弃尚未保存的分镜修改？" : "放弃尚未提交的商品 Brief？",
      okText: "放弃修改", cancelText: "继续编辑",
      onOk() { setDraft(undefined); setInput(undefined); action(); },
    });
  }
  useImperativeHandle(ref, () => ({ leave }));

  function reload(start = 0, id?: string) {
    setSelected(id);
    setLoading(true);
    setOffset(start);
    setRefresh(n => n + 1);
  }

  const notice = !project.claims.length ? "请先补充项目卖点。" :
    !pool.length ? "请在「素材库」上传参考原片以外的自有或授权可编辑素材。" :
    chosen.length !== form.assets.length ? "所选素材已变化，请重新选择。" :
    !brief.audience || !brief.language || !brief.duration_sec || !chosen.length ?
      "请填写受众、语言和时长，至少选择一条授权素材。" :
    chosen.some(a => a.durationSec < 0.5) ? "请移除短于 500 毫秒的素材。" :
    Math.max(...chosen.map(a => Math.round(a.durationSec * 1000))) * 60 < brief.duration_sec * 1000 ?
      "60 镜内无法达到目标时长。请选择更长的素材或缩短成片。" : "";
  const block = page && blocked(page, editor);
  const disabled = busy || loading || !!issue || !!quote;

  async function start() {
    if (busy || !quote || blocked(quote, editor) || notice) return;
    setQuote(undefined);
    const result = await execute(() => session.startStoryboard(
      analysisId, requestKey.current ??= crypto.randomUUID(), quote, brief, form.assets,
    ));
    if (result) {
      requestKey.current = undefined;
      setInput(undefined);
      setCreating(false);
      message.success("分镜任务已提交。");
    } else {
      message.warning("请核对任务和费用记录，避免重复付费。");
    }
    reload(0, result?.id);
  }

  async function save(version: StoryVersion) {
    if (disabled || !editor || !draft || !run || run.latest?.id !== version.id ||
        run.status !== "waiting_review") return;
    const saved = await execute(() => session.saveStoryboard(run.id, draft.key, version.version, draft.shots),
      { refreshProject: false });
    if (saved && saved.run_id === run.id) {
      setDraft(undefined);
      message.success("已保存 v" + saved.version + "，保留之前版本。");
      reload(offset, run.id);
    }
  }

  function confirm(version: StoryVersion) {
    if (disabled || !editor || draft || !run || run.latest?.id !== version.id ||
        run.status !== "waiting_review" || version.issues.length) return;
    modal.confirm({
      title: "确认锁定分镜 v" + version.version + "？",
      content: "请逐镜核对卖点依据、原创性、素材授权和可执行性。锁稿后只读，不会自动制作或产生新费用。",
      okText: "确认锁稿", cancelText: "继续核对",
      async onOk() {
        const locked = await execute(() => session.confirmStoryboard(run.id, version.id),
          { refreshProject: false });
        if (locked) {
          message.success("分镜已锁定。");
          if (onLocked) return onLocked(locked.id);
        }
        reload(offset, run.id);
      },
    });
  }

  return <section className="vt-stack vt-story">
    <div className="vt-inline">
      <Select aria-label="分镜任务" className="vt-story-grow" placeholder={run && showForm ? "切换至已有任务" : "暂无分镜任务"}
        disabled={!run || loading || busy} value={showForm ? undefined : run?.id}
        onChange={id => leave(() => { setCreating(false); setSelected(id); })}
        options={page?.runs.map(r => ({
          value: r.id, label: statuses[r.status] + " · " + new Date(r.created_at).toLocaleString("zh-CN") +
            " · " + r.id.slice(0, 8),
        }))} />
      {!showForm && offset > 0 && <Button disabled={loading || busy} onClick={() => leave(() =>
        reload(offset - pageSize))}>上一页</Button>}
      {!showForm && page?.runs.length === pageSize && <Button disabled={loading || busy || page.runs.some(processing)}
        onClick={() => leave(() => reload(offset + pageSize))}>更早任务</Button>}
      <Button disabled={loading || busy} onClick={() => leave(() => { setCreating(false); reload(); })}>刷新</Button>
      {run && editor && offset === 0 && <Button disabled={disabled || page?.runs.some(processing)}
        onClick={() => leave(() => setCreating(!showForm))}>{showForm ? "返回任务" : "新建分镜"}</Button>}
    </div>
    {issue && <Alert type="error" title={issue} description="请先刷新记录，勿重复提交。" />}
    {loading ? <Spin /> : !page ? null : showForm ? <>
      <div className="vt-analysis-fields">
        <strong>商品 Brief · {project.product} · 9:16</strong>
        <p>卖点　{brief.claims.join(" · ") || "未填写"}</p>
        <p className="vt-muted">禁词　{brief.forbidden.join(" · ") || "无"}</p>
        <label><span>目标受众</span>
          <Input id="vt-story-audience" value={form.audience} maxLength={128} placeholder="例如，夜间阅读的学生"
            disabled={disabled} onChange={e => setInput({ ...form, audience: e.target.value })} />
        </label>
        <div className="vt-story-brief">
          <label><span>语言</span>
            <Input id="vt-story-language" value={form.language} maxLength={32} disabled={disabled}
              onChange={e => setInput({ ...form, language: e.target.value })} />
          </label>
          <label><span>时长（秒）</span>
            <InputNumber id="vt-story-duration" value={form.duration} precision={0} min={1} max={60}
              disabled={disabled} onChange={duration => setInput({ ...form, duration })} />
          </label>
          <label><span>内容形式</span>
            <Select aria-label="内容形式" disabled={disabled} value={form.format}
              options={Object.entries(formats).map(([value, label]) => ({ value, label }))}
              onChange={format => setInput({ ...form, format })} />
          </label>
        </div>
        <div className="vt-row"><strong>授权实拍素材 · {chosen.length}/{maxAssets}</strong>
          {pool.length > 0 && pool.length <= maxAssets &&
            <Button id="vt-story-select-all" size="small" disabled={disabled} onClick={() =>
              setInput({ ...form, assets: chosen.length === pool.length ? [] : pool.map(a => a.versionId) })}>
              {chosen.length === pool.length ? "清空" : "全选"}</Button>}
        </div>
        <Select aria-label="分镜授权素材" mode="multiple" maxTagCount={3} maxCount={maxAssets} value={form.assets}
          placeholder="选择自有实拍或授权可编辑版本" disabled={disabled}
          options={pool.map(a => ({ value: a.versionId, label: assetName(a) }))}
          onChange={assets => setInput({ ...form, assets })} />
      </div>
      <div className="vt-story-cost">
        <span>Swanyo · {page.model}</span>
        <span>余额 {money(page.budget.available_cents)}</span>
        <b>预留 {money(page.reserve_cents)}</b>
      </div>
      {(block || notice) && <span role="status" className="vt-muted">{block || notice}</span>}
      <Button id="vt-story-generate" type="primary" disabled={disabled || !!block || !!notice}
        onClick={() => setQuote(page)}>生成原创分镜</Button>
      {quote && <Consent quote={quote} brief={brief} assets={chosen} busy={busy}
        cancel={() => setQuote(undefined)} submit={start} />}
    </> : !run ? <Empty description={offset ? "没有更早任务" : "尚未生成原创分镜"} /> : <>
      <div className="vt-inline" aria-live="polite">
        <span className={"vt-pill " + (run.status === "confirmed" ? "success" : "primary")}>{statuses[run.status]}</span>
        <span>{run.model} · 提交预留 {money(run.reserve_cents)}</span>
        {typeof run.usage.total_tokens === "number" && <span>{run.usage.total_tokens} tokens</span>}
        {typeof run.usage.amount_usd === "string" && <span>回执 USD {run.usage.amount_usd}</span>}
        {run.charge_id && <span className="vt-muted">费用 {run.charge_id.slice(0, 8)}</span>}
      </div>
      {page.budget.pending_by_kind.storyboard > 0 && <span className="vt-muted">有待核实费用，仍可审核分镜。</span>}
      {run.error && <Alert type="warning" title={run.error} />}
      {processing(run) && <Spin tip="等待分镜生成"><div style={{ height: 128 }} /></Spin>}
      {onLocked && run.status==="confirmed" && run.latest &&
        <Button type="primary" disabled={busy} onClick={()=>onLocked(run.id)}>选用此分镜</Button>}
      {run.latest && <StoryEditor key={run.latest.id} session={session} run={run} latest={run.latest}
        assets={pool.filter(a => run.asset_version_ids.includes(a.versionId))} report={report}
        summary={briefSummary(run.brief)} ready={ready} seek={seek} leave={leave}
        editable={editor && run.status === "waiting_review" && !issue} busy={busy}
        draft={draft?.shots} edit={shots => setDraft({ shots, key: crypto.randomUUID() })}
        save={save} confirm={confirm} />}
    </>}
  </section>;
}

function assetName(asset: Asset) {
  return asset.name + " · " + asset.durationSec + "s · " + asset.versionId.slice(0, 8);
}

function briefSummary(brief: StoryBrief) {
  return [brief.product, brief.audience, brief.language, formats[brief.content_format],
    brief.duration_sec + " 秒", brief.aspect_ratio].join(" · ");
}

function Consent({ quote, brief, assets, busy, cancel, submit }: {
  quote: StoryPage; brief: StoryBrief; assets: Asset[]; busy: boolean; cancel: () => void; submit: () => void;
}) {
  const [facts, setFacts] = useState(false);
  const [consent, setConsent] = useState(false);
  return <Modal open title="确认 Brief、外发范围与费用" okText="确认预留并生成" cancelText="取消"
    onCancel={cancel} okButtonProps={{ disabled: !facts || !consent || busy }}
    onOk={() => { if (facts && consent) submit(); }}>
    <div className="vt-stack vt-story-consent">
      <strong>{briefSummary(brief)}</strong>
      <div>卖点　{brief.claims.join(" · ")}</div>
      <div>禁词　{brief.forbidden.join(" · ") || "无"}</div>
      <Checkbox id="vt-story-facts" checked={facts} onChange={e => setFacts(e.target.checked)}>
        已核实商品事实和创作要求
      </Checkbox>
      <div>向 Swanyo 的 {quote.model} 发送本次 Brief、参考镜头编号、时间与作用类别，
        以及以下素材的文件名、版本 ID 和时长。不会发送视频、原台词或原字幕。</div>
      <ul>{assets.map(a => <li key={a.versionId}>{assetName(a)}</li>)}</ul>
      <b>预留 {money(quote.reserve_cents)} · 可用余额 {money(quote.budget.available_cents)}</b>
      <Checkbox id="vt-story-consent" checked={consent} onChange={e => setConsent(e.target.checked)}>
        允许上述资料外发并同意付费生成一次。有用量但无人民币金额时，按配置汇率折算或按本次预留额预估。实际费用可能超出预留。
      </Checkbox>
    </div>
  </Modal>;
}

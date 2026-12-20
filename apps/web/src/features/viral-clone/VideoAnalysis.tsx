"use client";

import { Alert, App, Button, Checkbox, Empty, Input, InputNumber, Modal, Select, Spin } from "antd";
import { useEffect, useRef, useState } from "react";

import { canEdit, money } from "../video-tools/host-adapter";
import type { AnalysisPage, AnalysisReport, AnalysisRun, AnalysisShot, DecodeRun, LiveSession } from "../video-tools/live-host";
import type { Asset } from "../video-tools/types";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import { Storyboard, type StoryGuard } from "./Storyboard";
import "./video-analysis.css";

const statuses = {
  queued: "等待执行", running: "正在拆解", waiting_review: "待人工确认",
  confirmed: "已锁定", failed: "拆解失败", needs_reconciliation: "调用结果待核实",
};
const processing = (run: AnalysisRun) => run.status === "queued" || run.status === "running";
const pageSize = 10;

function gate(page: AnalysisPage, editor: boolean) {
  if (!editor) return "仅项目编辑和管理员可发起拆解及锁定报告。";
  if (page.runs.some(processing)) return "任务已提交，关闭窗口后仍会继续。";
  if (!page.configured || page.provider !== "swanyo" || !page.model || page.reserve_cents <= 0) {
    return "AI 未启用，请联系管理员检查服务端模型密钥和单次预留金额。";
  }
  if (page.budget.pending_by_kind.analysis) return "拆解有待核实费用，暂停新增拆解。";
  if (page.budget.available_cents < page.reserve_cents) return "余额不足，请在「项目与费用」调整上限。";
}

interface Props {
  decode?: DecodeRun;
  itemId: string;
  asset: Asset;
  session: LiveSession;
  close: () => void;
  initialAnalysisId?: string;
  onLocked?: (id:string) => void;
}

export function VideoAnalysis({ itemId, asset, session, close, decode, initialAnalysisId, onLocked }: Props) {
  const { project, execute, busy } = useVideoTools();
  const { message, modal } = App.useApp();
  const editor = canEdit(project.role);
  const duration = Math.round(asset.durationSec * 1000);
  const [clip, setClip] = useState<string>();
  const [ready, setReady] = useState(false);
  const [videoError, setVideoError] = useState(false);
  const player = useRef<HTMLVideoElement>(null);
  const [page, setPage] = useState<AnalysisPage>();
  const [offset, setOffset] = useState(0);
  const [refresh, setRefresh] = useState(0);
  const [loading, setLoading] = useState(true);
  const [issue, setIssue] = useState("");
  const [selected, setSelected] = useState(initialAnalysisId);
  const locate = useRef(initialAnalysisId);
  const [quote, setQuote] = useState<AnalysisPage>();
  const [consent, setConsent] = useState(false);
  const requestKey = useRef<string | undefined>(undefined);
  const [draft, setDraft] = useState<AnalysisReport>();
  const [story, setStory] = useState(false);
  const storyGuard = useRef<StoryGuard>(null);
  const run = page?.runs.find(r => r.id === selected) ?? page?.runs[0];

  useEffect(() => {
    let active = true;
    let url: string | undefined;
    session.fetchVideo(asset.versionId).then(blob => {
      if (active) {
        url = URL.createObjectURL(blob);
        setClip(url);
      }
    }).catch(() => { if (active) setVideoError(true); });
    return () => {
      active = false;
      if (url) URL.revokeObjectURL(url);
    };
  }, [session, asset.versionId]);

  const paused = !!draft || busy || story;
  useEffect(() => {
    if (paused) return;
    let active = true;
    let timer: number;
    async function load() {
      try {
        const next = await session.videoAnalysis(itemId, offset, pageSize);
        if (!active) return;
        if (next.runs.some(r => r.item_id !== itemId || r.asset_version_id !== asset.versionId)) {
          throw new Error("报告与原片版本不一致，请重新打开。");
        }
        if (locate.current && !next.runs.some(r=>r.id===locate.current)) {
          if (next.runs.length===pageSize) { setOffset(offset+pageSize); return; }
          throw new Error("未找到脚本库对应的拆解记录。");
        }
        locate.current = undefined;
        // A lost submit response may already have created a chargeable task.
        if (requestKey.current && next.runs.some(r => r.request_key === requestKey.current)) {
          requestKey.current = undefined;
        }
        setPage(next);
        setIssue("");
        // Only poll the server-side job state. Never replay a paid POST.
        if (next.runs.some(processing)) timer = window.setTimeout(load, 2500);
      } catch (error) {
        if (active) setIssue(error instanceof Error ? error.message : "无法获取拆解记录。");
      } finally {
        if (active) setLoading(false);
      }
    }
    void load();
    return () => { active = false; window.clearTimeout(timer); };
  }, [session, itemId, asset.versionId, refresh, offset, paused]);

  function leave(action: () => void) {
    if (busy) return;
    if (!draft) return action();
    modal.confirm({
      title: "放弃尚未锁定的修改？", okText: "放弃修改", cancelText: "继续核对",
      onOk() { setDraft(undefined); action(); },
    });
  }

  function reload(start = offset) {
    setLoading(true);
    setSelected(undefined);
    setOffset(start);
    setRefresh(n => n + 1);
  }

  async function start() {
    if (!quote || !consent || busy || gate(quote, editor)) return;
    setQuote(undefined);
    setConsent(false);
    const result = await execute(() => session.startVideoAnalysis(
      itemId, asset.versionId, requestKey.current ??= crypto.randomUUID(), quote,
    ));
    if (result) {
      requestKey.current = undefined;
      message.success("已收到拆解任务，请在报告列表中查看进度。");
    } else {
      message.warning("请先检查任务和费用记录，避免重复付费。");
    }
    reload(0);
  }

  function confirm(report: AnalysisReport) {
    if (busy || !editor || run?.status !== "waiting_review") return;
    modal.confirm({
      title: "确认锁定这份拆解？",
      content: "请核对每镜事实、台词、字幕与时间。锁定后报告只读，AI 原稿保留。费用需要另行核实。",
      okText: "确认锁定", cancelText: "继续核对",
      async onOk() {
        const result = await execute(() => session.confirmVideoAnalysis(run.id, report), { refreshProject: false });
        if (result) {
          setDraft(undefined);
          setSelected(result.id);
          setPage(previous => previous && {
            ...previous, runs: previous.runs.map(r => r.id === result.id ? result : r),
          });
          message.success("已锁定拆解，保留 AI 原稿。");
        }
      },
    });
  }

  function seek(ms: number) {
    if (ready && player.current) player.current.currentTime = ms / 1000;
  }

  const block = page && gate(page, editor);
  const active = page?.runs.some(processing);
  const source = story && run?.status === "confirmed" && run.confirmed_report;
  return <Modal open title={(source ? "原创分镜" : "AI 智能拆解") + " · " + project.name} width={1080} footer={null} centered
    onCancel={() => source ? storyGuard.current?.leave(close) : leave(close)} closable={!busy} keyboard={!busy} mask={{ closable: false }}>
    <div className="vt-analysis vt-drawer">
      <aside className="vt-stack">
        <video ref={player} src={clip} controls aria-label="智能拆解原片"
          onLoadedData={() => setReady(true)} onError={() => { setReady(false); setVideoError(true); }} />
        {videoError && <div role="alert" className="vt-danger">无法预览，请检查访问权限或重新打开。
          {clip && <a href={clip} download={asset.name}>下载原片核对</a>}
        </div>}
        <div className="vt-row">
          <div><b>{asset.name}</b><p className="vt-muted">版本 {asset.versionId.slice(0, 8)} · {duration} ms</p></div>
          <Button size="small" disabled={!ready} onClick={() => seek(0)}>定位开场</Button>
        </div>
        {source ? <section className="vt-box inset">
          <div className="vt-row">
            <strong>已锁定拆解 · {source.shots.length} 镜</strong>
            <Button id="vt-story-back" size="small" disabled={busy}
              onClick={() => storyGuard.current?.leave(() => setStory(false))}>返回拆解</Button>
          </div>
          <p className="vt-muted vt-story-hook">{source.hook}</p>
        </section> : page && <section className="vt-box inset">
          <div className="vt-row">
            <strong>Swanyo</strong>
            <span className="vt-muted">{page.model || "未配置模型"}</span>
          </div>
          <div className="vt-row">
            <span>可用 {money(page.budget.available_cents)}</span>
            <b>本次预留 {money(page.reserve_cents)}</b>
          </div>
          {page.budget.pending_by_kind.analysis > 0 && <span role="status">
            请管理员在「项目与费用」核实 {page.budget.pending_by_kind.analysis} 笔费用。报告可单独审核。
          </span>}
          {block && <span className="vt-muted">{block}</span>}
          {editor && <Button type="primary" disabled={!!block || busy || loading || !!issue || !!offset || !!draft}
            onClick={() => { setQuote(page); setConsent(false); }}>发起 AI 拆解</Button>}
        </section>}
        {decode && <details className="vt-box inset" open>
          <summary>归因参考 · {decode.segments.length} 段 · 待核对</summary>
          <div className="vt-stack" style={{ maxHeight: "22vh", overflowY: "auto" }}>
            {decode.segments.map(s => <div key={s.slot}>
              <Button type="link" size="small" disabled={!ready} onClick={() => seek(s.start_ms)}>
                第 {s.slot} 段 · {s.role} · {s.start_ms / 1000}s
              </Button>
              <p>{s.visual} · {s.text}</p>
              <small className="vt-muted">{s.technique} · 效果假设 · {s.why_effective}</small>
            </div>)}
          </div>
        </details>}
      </aside>
      {source && run ? <Storyboard key={run.id} ref={storyGuard} session={session} analysisId={run.id}
        onLocked={onLocked} referenceVersionId={asset.versionId} report={source} seek={seek} ready={ready} /> : <div className="vt-stack">
        <div className="vt-inline">
          <Select aria-label="AI 拆解记录" placeholder="暂无拆解记录" disabled={!run || busy || loading}
            style={{ flex: "1 1 220px", minWidth: 0 }} value={run?.id}
            onChange={value => leave(() => setSelected(value))}
            options={page?.runs.map(r => ({ value: r.id,
              label: statuses[r.status] + " · " + new Date(r.created_at).toLocaleString("zh-CN") + " · " + r.id.slice(0, 8),
            }))} />
          {offset > 0 && <Button disabled={loading || busy} onClick={() => leave(() => reload(offset - pageSize))}>上一页</Button>}
          {page?.runs.length === pageSize && <Button disabled={loading || busy || active}
            onClick={() => leave(() => reload(offset + pageSize))}>更早记录</Button>}
          <Button disabled={loading || busy} onClick={() => leave(() => reload(0))}>刷新</Button>
        </div>
        {issue && <Alert type="error" showIcon title={issue} description="请刷新状态或重新登录，勿重复提交。" />}
        {loading ? <Spin /> : !run ? <Empty description={offset ? "没有更早记录" : "发起拆解后，可在这里核对前三秒钩子、镜头节奏、台词、字幕和转场。"} /> :
          <>
            <div aria-live="polite" className="vt-inline">
              <span className={"vt-pill " + (run.status === "confirmed" ? "success" : "primary")}>{statuses[run.status]}</span>
              <span className="vt-muted">{run.model} · 提交预留 {money(run.reserve_cents)}</span>
              {typeof run.usage.total_tokens === "number" && <span>{run.usage.total_tokens} tokens</span>}
              {typeof run.usage.amount_usd === "string" && <span>回执 USD {run.usage.amount_usd}</span>}
              {run.charge_id && <span className="vt-muted">费用 {run.charge_id.slice(0, 8)}</span>}
            </div>
            {run.status === "confirmed" && run.confirmed_report &&
              <Button id="vt-story-open" type="primary" disabled={busy || !!issue}
                onClick={() => setStory(true)}>原创分镜</Button>}
            {run.error && <Alert type="warning" showIcon title={run.error} />}
            {processing(run) && <Spin tip="获取拆解状态"><div style={{ height: 128 }} /></Spin>}
            {run.report && <ReportEditor key={run.id} original={run.report} locked={run.confirmed_report}
              draft={draft} edit={setDraft} duration={duration} seek={seek} ready={ready}
              editable={editor && !busy && !issue && run.status === "waiting_review"}
              confirm={confirm} />}
          </>}
      </div>}
    </div>
    <Modal title="确认视频外发与费用" open={!!quote} okText="确认外发并预留" cancelText="取消"
      okButtonProps={{ disabled: !consent || busy }} onOk={start}
      onCancel={() => { setQuote(undefined); setConsent(false); }}>
      {quote && <div className="vt-stack">
        <b>{asset.name} · {asset.versionId.slice(0, 8)} · {duration} ms</b>
        <div>将该 MP4（含音轨）与时长发给 Swanyo 的 {quote.model} 分析一次。其他项目素材不会发送。</div>
        <div>本次预留 {money(quote.reserve_cents)}，余额 {money(quote.budget.available_cents)}。
          有用量但无人民币金额时，按配置汇率折算或按本次预留额预估。实际费用可能超出预留。</div>
        <Checkbox id="vt-ai-consent" checked={consent} onChange={e => setConsent(e.target.checked)}>
          我确认有权外发该视频及音轨，并同意本次付费调用
        </Checkbox>
      </div>}
    </Modal>
  </Modal>;
}

const overview = { hook: "开场钩子", summary: "内容结构", adaptation: "可迁移建议" };
const detail = {
  visual: "画面与动作", dialogue: "原片台词", subtitle: "画面字幕", transition: "转场",
  audio: "声音", rhythm: "镜头节奏", purpose: "结构作用", hypothesis: "创意假设",
};
const overviewFields = Object.keys(overview) as (keyof typeof overview)[];
const shotFields = Object.keys(detail) as (keyof typeof detail)[];

function problem(report: AnalysisReport, duration: number) {
  const missing = overviewFields.find(key => !report[key].trim());
  if (missing) return "请补充" + overview[missing];
  for (const [index, shot] of report.shots.entries()) {
    const name = "镜头 " + (index + 1);
    if (shot.uncertain) return name + " 仍待核实";
    if (shot.start_ms !== (report.shots[index - 1]?.end_ms ?? 0) || shot.start_ms >= shot.end_ms ||
        shot.end_ms > duration) return name + " 的时间范围有误";
    const field = shotFields.find(key =>
      !["dialogue", "subtitle", "transition"].includes(key) && !shot[key].trim());
    if (field) return "请核对" + name + " 的" + detail[field];
  }
  if (report.shots.at(-1)?.end_ms !== duration) return "末镜未对齐原片时长";
}

function ReportEditor({ original, locked, draft, edit, duration, seek, ready, editable, confirm }: {
  original: AnalysisReport; locked: AnalysisReport | null; draft?: AnalysisReport;
  edit: (report: AnalysisReport) => void; duration: number; seek: (ms: number) => void;
  ready: boolean; editable: boolean; confirm: (report: AnalysisReport) => void;
}) {
  const [showOriginal, setShowOriginal] = useState(false);
  const [index, setIndex] = useState(0);
  const report = showOriginal ? original : locked ?? draft ?? original;
  const readOnly = showOriginal || !!locked || !editable;
  const shot = report.shots[index];
  const warning = problem(report, duration);
  const uncertain = report.shots.findIndex(s => s.uncertain);
  const strip = useRef<HTMLElement>(null);

  function locate(i: number) {
    setIndex(i);
    seek(report.shots[i].start_ms);
    requestAnimationFrame(() => {
      strip.current?.children[i]?.scrollIntoView({ block: "nearest", inline: "center" });
    });
  }

  function change(patch: Partial<AnalysisShot>) {
    const shots = report.shots.slice();
    shots[index] = { ...shot, ...patch };
    if (index > 0 && patch.start_ms != null) {
      shots[index - 1] = { ...shots[index - 1], end_ms: patch.start_ms };
    }
    if (index + 1 < shots.length && patch.end_ms != null) {
      shots[index + 1] = { ...shots[index + 1], start_ms: patch.end_ms };
    }
    edit({ ...report, shots });
  }

  return <>
    <div className="vt-row">
      <strong>{showOriginal ? "AI 原稿" : locked ? "人工确认稿" : editable ? "人工核对" : "拆解报告"}</strong>
      {(locked || draft) && <Button type="link" size="small" onClick={() => {
        const target = showOriginal ? locked ?? draft ?? original : original;
        setIndex(Math.min(index, target.shots.length - 1));
        setShowOriginal(!showOriginal);
      }}>{showOriginal ? (locked ? "返回确认稿" : "返回修改稿") : "查看 AI 原稿"}</Button>}
    </div>
    <div className="vt-analysis-fields">
      {overviewFields.map(field => <label key={field}>
        <span>{overview[field]}{field === "hook" && " · 0–" + Math.min(duration, 3000) / 1000 + " 秒"}</span>
        <Input.TextArea id={"vt-ai-" + field} maxLength={1000} autoSize={{ minRows: 1, maxRows: 4 }}
          value={report[field]} readOnly={readOnly} onChange={e => edit({ ...report, [field]: e.target.value })} />
      </label>)}
      <nav ref={strip} aria-label="逐镜定位">
        {report.shots.map((s, i) => <button type="button" key={i} aria-label={"定位镜头 " + (i + 1)}
          aria-current={i === index} onClick={() => locate(i)}>
          镜头 {String(i + 1).padStart(2, "0")} {s.uncertain && <em>待核实</em>}
          <small>{s.start_ms / 1000}–{s.end_ms / 1000}s</small>
        </button>)}
      </nav>
      <div className="vt-inline">
        <span>第 {index + 1} 镜</span>
        <InputNumber aria-label="开始毫秒" precision={0} min={0} max={duration}
          disabled={readOnly || index === 0} value={shot.start_ms}
          onChange={v => { if (v != null) change({ start_ms: v }); }} />
        至
        <InputNumber aria-label="结束毫秒" precision={0} min={0} max={duration}
          disabled={readOnly || index + 1 === report.shots.length} value={shot.end_ms}
          onChange={v => { if (v != null) change({ end_ms: v }); }} />
        毫秒
        <Button size="small" disabled={!ready} onClick={() => seek(shot.start_ms)}>定位原片</Button>
      </div>
      {!readOnly && <small>调整切点会同步相邻镜头。核实画面和声音后再清除待核实标记。</small>}
      <div className="vt-analysis-shot">
        {shotFields.map(field => <label key={field}>
          <span>{detail[field]}</span>
          <Input.TextArea id={"vt-ai-" + field} maxLength={1000} value={shot[field]}
            readOnly={readOnly} autoSize={{ minRows: 1, maxRows: 6 }}
            placeholder={["dialogue", "subtitle", "transition"].includes(field) ? "无或无法辨认" : "请补充"}
            onChange={e => change({ [field]: e.target.value })} />
        </label>)}
      </div>
      <Checkbox id="vt-ai-uncertain" checked={shot.uncertain} disabled={readOnly}
        onChange={e => change({ uncertain: e.target.checked })}>该镜头仍有待核实内容</Checkbox>
    </div>
    {!readOnly && <div className="vt-row">
      <span role="status" className={warning ? "vt-danger" : "vt-muted"}>
        {warning ?? "核对全部镜头后，请锁定拆解。"}
      </span>
      {uncertain !== -1 && <Button onClick={() => {
        locate(uncertain);
        requestAnimationFrame(() => {
          document.getElementById("vt-ai-uncertain")?.scrollIntoView({ block: "nearest" });
        });
      }}>定位待核实镜头</Button>}
      <Button type="primary" disabled={!!warning} onClick={() => confirm(report)}>锁定拆解</Button>
    </div>}
  </>;
}

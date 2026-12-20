import { Alert, App, Button, Modal, Select, Spin, Tabs } from "antd";
import { useEffect, useMemo, useState } from "react";
import { canEdit } from "../video-tools/host-adapter";
import Link from "next/link";
import { projectUrl } from "../workbench/api";
import type { LiveSession } from "../video-tools/live-host";
import type { Project } from "../video-tools/types";
import { assetLabel, familyOptions, type Candidate, type GenerationReport, type Kind, type Library } from "./api";
import { CandidateCard, History, Patterns, PointEvidence, Tags } from "./Catalog";
import { GenerationDialog, GenerationResults, outputLabel, type CreateMode } from "./Generation";
import { RewriteDialog } from "./RewriteDialog";
import { TitleDialog, type Action } from "./TitleDialog";
import "./titles.css";

interface Props {
  project: Project;
  session: LiveSession;
  outputId?: string;
  disabled: boolean;
  execute: <T>(work: () => Promise<T>) => Promise<T | undefined>;
}

export function TitleLibrary(props: Props) {
  const [open, setOpen] = useState(false);
  return <>
    <Button size="small" disabled={props.disabled} onClick={() => setOpen(true)}>
      {props.outputId ? "为本版配标题" : "标题库"}
    </Button>
    {props.outputId && canEdit(props.project.role) &&
      <span className="vt-muted">可自动生成、匹配历史或手动新建，候选支持 AI 创意改写。选定后仍需在发布前确认。</span>}
    {open && <TitleWorkspace {...props} close={() => setOpen(false)} />}
  </>;
}

export function TitleWorkspace({ session, project, outputId, close, execute, inline }: Props & { close?: () => void; inline?: boolean }) {
  const api = useMemo(() => session.titles(project.id), [session, project.id]);
  const { message } = App.useApp();
  const [data, setData] = useState<Library>();
  const [tab, setTab] = useState<Kind>("candidates");
  const [output, setOutput] = useState(outputId);
  const [family, setFamily] = useState<string>();
  const [report, setReport] = useState<GenerationReport>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [action, setAction] = useState<Action | { type: "create"; mode: CreateMode } | { type: "rewrite"; item: Candidate }>();
  const [refresh, setRefresh] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setData(undefined);
    setError("");
    api.load(controller.signal).then(result => {
      if (controller.signal.aborted) return;
      setData(result);
      if (!outputId && (inline || result.outputs.length === 1)) {
        const first = result.outputs.find(row => !row.historical) ?? result.outputs[0];
        setOutput(prev => prev ?? first?.output_version_id);
      }
    }).catch(e => {
      if (!controller.signal.aborted) setError(e instanceof Error ? e.message : "标题库加载失败。");
    });
    return () => controller.abort();
  }, [api, outputId, inline, refresh]);

  const current = data?.outputs.find(row => row.output_version_id === output);
  const writable = canEdit(project.role) && !current?.historical;
  const active = data?.candidates.filter(item => current && item.output_version_id === current.output_version_id &&
    (item.status === "active" || item.status === "selected")) ?? [];
  const generated = active.filter(item => item.source === "generated").length;
  const filtered = family ? active.filter(item => item.hook_family === family) : active;
  const selected = active.find(item => item.status === "selected");
  const outputs = new Set(data?.outputs.map(row => row.output_version_id));
  const archive = data?.candidates.filter(item => item.status === "archived" || item.status === "superseded" ||
    !outputs.has(item.output_version_id)) ?? [];
  const stats = data?.stats;

  function open(next?: typeof action) { setError(""); setAction(next); }
  function create(mode: CreateMode) { open({ type: "create", mode }); }
  function view(id: string) { setOutput(id); setFamily(undefined); setError(""); }
  function complete(result: GenerationReport) {
    setReport(result);
    const first = result.results[0];
    if (first && !result.results.some(r => r.output_version_id === output)) view(first.output_version_id);
  }

  async function submit(work: () => Promise<string>, nextTab?: Kind) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      const result = await work();
      if (result) message.success({ key: "title-library", content: result });
      open(undefined);
      if (nextTab) {
        if (nextTab === "candidates") setFamily(undefined);
        setTab(nextTab);
        setRefresh(count => count + 1);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "操作失败，请刷新核对。");
    } finally {
      setBusy(false);
    }
  }

  async function download() {
    const id = current!.output_version_id;
    const url = URL.createObjectURL(await api.exportCsv(id));
    const link = document.createElement("a");
    link.href = url;
    link.download = "候选标题-" + id + ".csv";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    return "";
  }

  const content = <div className="vt-drawer vt-stack vt-titles">
      <div className="vt-row">
        <div className="vt-inline">
          <span className="vt-pill">{project.product}</span>
          {stats && <span>当前有效 <b>{stats.pairs}</b> 个成片配对 · <b>{stats.distinct}</b> 种不同文案</span>}
          {!writable && <span className="vt-muted">仅查看</span>}
        </div>
        <div className="vt-inline">
          <Button size="small" disabled={busy} onClick={() => setRefresh(count => count + 1)}>刷新标题库</Button>
          {writable && data && <Button size="small" disabled={busy}
            onClick={() => open({ type: "import", kind: tab === "candidates" && !current ? "history" : tab })}>
            导入 CSV
          </Button>}
        </div>
      </div>
      {error && !action && <Alert type="error" showIcon title={error} />}
      {!data ? !error && <Spin /> : <>
        {data.outputs.length ? <div className="vt-inline">
          <label htmlFor="vt-title-output">交付成片</label>
          <Select className="vt-title-grow" id="vt-title-output" value={current?.output_version_id}
            disabled={busy} placeholder="选择通过 G2 的交付版本"
            options={data.outputs.map(row => ({ value: row.output_version_id, label: outputLabel(row) }))}
            onChange={view} />
          {current && <span className="vt-muted">本版 {active.length} 个候选 · {current.historical ? (selected ? "历史选定" : "历史交付") : (selected ? "已选定标题" : "待选定")}</span>}
          {selected && writable && <Link className="wb-link" href={projectUrl("/publish",project.id)+"&candidateId="+encodeURIComponent(selected.id)}
            aria-disabled={busy} onClick={event=>{if (busy) event.preventDefault(); else close?.();}}>带入发布</Link>}
        </div> : <p className="vt-muted">先在视频制作中完成审核并选定成片。现在可整理项目参考、句式与标签。</p>}
        {current?.historical && <Alert type="info" showIcon title="历史交付可回看、导出候选 CSV。已建计划在发布页保留原成片和文案。" />}
        {output && !current && <Alert type="warning" title="原成片已不在当前选片中，请重新选择。旧候选保留为只读记录。" />}
        <Tabs activeKey={tab} onChange={key => { setTab(key as Kind); setError(""); }}
          items={[{ key: "candidates", label: "成片候选" }, { key: "history", label: "历史参考 " + data.stats.history },
            { key: "patterns", label: "句式 " + data.stats.patterns }, { key: "tags", label: "标签 " + data.stats.tags }]} />
        {tab === "history" && <History api={api} products={data.products}
          classify={writable ? ref => open({ type: "classify", ref }) : undefined}
          write={current && writable ? ref => open({ type: "edit", ref }) : undefined} />}
        {tab === "patterns" && <Patterns data={data} />}
        {tab === "tags" && <Tags data={data} />}
        {tab === "candidates" && <>
          {!!data.outputs.length && <div className="vt-row">
            {writable && <div className="vt-inline">
              {current && <>
                {generated < 5 && <Button type="primary" disabled={busy} onClick={() => create(generated ? "supplement" : "generate")}>
                  {generated ? "补充候选" : "生成标题"}
                </Button>}
                {generated > 0 && <Button type={generated >= 5 ? "primary" : "default"}
                  disabled={busy} onClick={() => create("regenerate")}>重新生成</Button>}
              </>}
              <Button disabled={busy} onClick={() => create("batch")}>批量生成</Button>
              {current && <>
                <Button disabled={busy || !data.products.length} onClick={() => create("match")}>匹配历史标题</Button>
                <Button disabled={busy} onClick={() => open({ type: "edit" })}>手动新建</Button>
              </>}
            </div>}
            <div className="vt-inline">
              {!!active.length && <Select className="vt-title-family" allowClear placeholder="全部标题类型"
                aria-label="筛选候选标题类型" disabled={busy} value={family}
                options={familyOptions} onChange={setFamily} />}
              {current && <Button disabled={!active.length || busy} onClick={() => submit(download)}>导出候选 CSV</Button>}
            </div>
          </div>}
          {report && <GenerationResults report={report} current={current} outputs={data.outputs} busy={busy}
            view={view} dismiss={() => setReport(undefined)} />}
          {current && <>
            {writable && !data.products.length && <p className="vt-muted">导入 title_index.csv 后可匹配历史原文。生成新标题无需导入历史库。</p>}
            <details>
              <summary>查看成片依据 · {current.points.length} 个提取要点 · {current.evidence.length} 条原始记录</summary>
              {!!current.points.length && <div className="vt-title-grid">
                {current.points.map((point, index) => <PointEvidence point={point} key={index} />)}
              </div>}
              {current.evidence.map((text, index) => <p key={index}>{assetLabel(text)}</p>)}
            </details>
            {!active.length && <p className="vt-muted">此成片尚无候选文案。</p>}
            {!!active.length && !filtered.length && <p className="vt-muted">没有符合该类型的候选，请调整筛选条件。</p>}
            <div className="vt-title-grid">
              {filtered.map(item => <CandidateCard item={item} key={item.id} historical={current.historical}>
                {writable && <div className="vt-inline vt-title-actions">
                  {item.status === "selected" ?
                    <Button size="small" disabled={busy} onClick={() => open({ type: "decide", choice: "unselect", item })}>
                      撤回选定
                    </Button> :
                    <Button size="small" type="primary" disabled={busy || !!item.blockers.length}
                      onClick={() => open({ type: "decide", choice: "select", item })}>{selected ? "换用此条" : "选定标题"}</Button>}
                  <Button size="small" disabled={busy} onClick={() => open({ type: "edit", item })}>改写新版</Button>
                  <Button size="small" disabled={busy} onClick={() => open({ type: "rewrite", item })}>AI 创意改写</Button>
                  {item.status === "active" && <Button size="small" disabled={busy}
                    onClick={() => open({ type: "decide", choice: "archive", item })}>归档候选</Button>}
                </div>}
              </CandidateCard>)}
            </div>
          </>}
          {!!archive.length && <details className="vt-divider">
            <summary>项目历史 · 已归档、旧文案与原选片（{archive.length}）</summary>
            <div className="vt-title-grid">{archive.map(item => <CandidateCard key={item.id} item={item} historical>
              {writable &&
                <Button size="small" disabled={busy} onClick={() => open({ type: "rewrite", item })}>AI 改写记录</Button>}
            </CandidateCard>)}</div>
          </details>}
        </>}
        {action && (action.type === "rewrite" ?
          writable && <RewriteDialog item={action.item} api={api} project={project} execute={execute}
            output={data.outputs.find(row => row.output_version_id === action.item.output_version_id)}
            busy={busy} error={error} cancel={() => open()} submit={submit}
            edit={rewrite => open({ type: "edit", item: action.item, rewrite })} /> :
          action.type === "create" ?
          <GenerationDialog mode={action.mode} api={api} project={project} current={current} library={{ ...data, outputs: data.outputs.filter(row => !row.historical) }}
            busy={busy} error={error} cancel={() => open()} submit={submit} complete={complete} /> :
          <TitleDialog action={action} api={api} busy={busy} data={data} output={current}
            project={project} selected={selected} submit={submit} cancel={() => open()} error={error} />)}
      </>}
  </div>;
  if (inline) return <div className="v15-panel al-title-panel">{content}</div>;
  return <Modal open centered width={980} title={"标题库 · " + project.name} footer={null}
    closable={!busy} mask={{ closable: !busy && !action }} keyboard={!busy && !action} onCancel={close}>
    {content}
  </Modal>;
}

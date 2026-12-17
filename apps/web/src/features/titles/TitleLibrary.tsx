import { Alert, App, Button, Modal, Select, Spin, Tabs } from "antd";
import { useEffect, useMemo, useState } from "react";
import { canEdit, products } from "../video-tools/host-adapter";
import type { LiveSession } from "../video-tools/live-host";
import type { Project } from "../video-tools/types";
import type { Kind, Library } from "./api";
import { CandidateCard, History, Patterns, productOptions, Tags } from "./Catalog";
import { TitleDialog, type Action } from "./TitleDialog";
import "./titles.css";

interface Props {
  project: Project;
  session: LiveSession;
  outputId?: string;
  disabled: boolean;
}

export function TitleLibrary(props: Props) {
  const [open, setOpen] = useState(false);
  return <>
    <Button size="small" disabled={props.disabled} onClick={() => setOpen(true)}>
      {props.outputId ? "为本版配标题" : "标题库"}
    </Button>
    {open && <Workspace {...props} close={() => setOpen(false)} />}
  </>;
}

function Workspace({ session, project, outputId, close }: Props & { close: () => void }) {
  const api = useMemo(() => session.titles(project.id), [session, project.id]);
  const { message } = App.useApp();
  const [data, setData] = useState<Library>();
  const [tab, setTab] = useState<Kind>("candidates");
  const [output, setOutput] = useState(outputId);
  const [product, setProduct] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [action, setAction] = useState<Action>();
  const [refresh, setRefresh] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setData(undefined);
    setError("");
    api.load(controller.signal).then(result => {
      if (controller.signal.aborted) return;
      setData(result);
      if (!outputId && result.outputs.length === 1) setOutput(prev => prev ?? result.outputs[0].output_version_id);
    }).catch(e => {
      if (!controller.signal.aborted) setError(e instanceof Error ? e.message : "标题库加载失败。");
    });
    return () => controller.abort();
  }, [api, outputId, refresh]);

  const current = data?.outputs.find(row => row.output_version_id === output);
  const writable = canEdit(project.role);
  const active = data?.candidates.filter(item => current && item.output_version_id === current.output_version_id &&
    (item.status === "active" || item.status === "selected")) ?? [];
  const selected = active.find(item => item.status === "selected");
  const outputs = new Set(data?.outputs.map(row => row.output_version_id));
  const archive = data?.candidates.filter(item => item.status === "archived" || item.status === "superseded" ||
    !outputs.has(item.output_version_id)) ?? [];
  const stats = data?.stats;

  function open(next?: Action) { setError(""); setAction(next); }

  async function submit(work: () => Promise<string>, nextTab?: Kind) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      const result = await work();
      if (result) message.success({ key: "title-library", content: result });
      open(undefined);
      if (nextTab) {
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

  return <Modal open centered width={980} title={"标题库 · " + project.name} footer={null}
    closable={!busy} mask={{ closable: !busy && !action }} keyboard={!busy && !action} onCancel={close}>
    <div className="vt-drawer vt-stack vt-titles">
      <div className="vt-row">
        <div className="vt-inline">
          <span className="vt-pill">{products[project.product].name}</span>
          {stats && <span>本项目共 <b>{stats.pairs}</b> 个成片配对 · <b>{stats.distinct}</b> 种不同文案</span>}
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
          <label htmlFor="vt-title-output">已选成片</label>
          <Select className="vt-title-grow" id="vt-title-output" value={current?.output_version_id}
            disabled={busy} placeholder="选择通过 G2 的交付版本"
            options={data.outputs.map(row => ({ value: row.output_version_id, label: row.label }))}
            onChange={id => { setOutput(id); setProduct(undefined); setError(""); }} />
          {current && <span className="vt-muted">本版 {active.length} 个候选 · {selected ? "已选定标题" : "待选定"}</span>}
        </div> : <p className="vt-muted">先在 A 线混剪或 B 线复刻完成审核并选定成片。现在可整理项目参考、句式与标签。</p>}
        {output && !current && <Alert type="warning" title="原成片已不在当前选片中，请重新选择。旧候选保留为只读记录。" />}
        <Tabs activeKey={tab} onChange={key => { setTab(key as Kind); setError(""); }}
          items={[{ key: "candidates", label: "成片候选" }, { key: "history", label: "历史参考 " + data.stats.history },
            { key: "patterns", label: "句式 " + data.stats.patterns }, { key: "tags", label: "标签 " + data.stats.tags }]} />
        {tab === "history" && <History api={api} products={data.products}
          write={current && writable ? ref => open({ type: "edit", ref }) : undefined} />}
        {tab === "patterns" && <Patterns data={data} />}
        {tab === "tags" && <Tags data={data} />}
        {tab === "candidates" && <>
          {current && <>
            <div className="vt-row">
              {writable && <div className="vt-inline">
                <Select className="vt-title-product" aria-label="匹配来源商品编号" placeholder="选择来源商品编号"
                  value={product} disabled={busy || !data.products.length} showSearch
                  onChange={setProduct} options={productOptions(data.products)} />
                <Button type="primary" disabled={busy || product === undefined || !data.products.includes(product)}
                  onClick={() => submit(async () => {
                    const { added } = await api.match(current.output_version_id, product!);
                    return added ? "已新增 " + added + " 个候选。" : "未找到可新增的候选，请核对商品和参考标题。";
                  }, "candidates")}>匹配标题</Button>
              </div>}
              <div className="vt-inline">
                {writable && <Button disabled={busy} onClick={() => open({ type: "edit" })}>手动新建</Button>}
                <Button disabled={!active.length || busy} onClick={() => submit(download)}>导出候选 CSV</Button>
              </div>
            </div>
            {writable && <p className="vt-muted">{data.products.length ?
              "按成片片段与历史表现匹配。请先核对来源商品编号，避免跨商品引用。" :
              "导入 title_index.csv 后可匹配历史标题，也可以手动新建候选。"}</p>}
            <details>
              <summary>查看成片依据 · {current.evidence.length} 条</summary>
              {current.evidence.map((text, index) => <p key={index}>{text}</p>)}
            </details>
            {!active.length && <p className="vt-muted">此成片尚无候选文案。</p>}
            <div className="vt-title-grid">
              {active.map(item => <CandidateCard item={item} key={item.id}>
                {writable && <div className="vt-inline vt-title-actions">
                  {item.status === "selected" ?
                    <Button size="small" disabled={busy} onClick={() => open({ type: "decide", choice: "unselect", item })}>
                      撤回选定
                    </Button> :
                    <Button size="small" type="primary" disabled={busy || !!item.blockers.length}
                      onClick={() => open({ type: "decide", choice: "select", item })}>{selected ? "换用此条" : "选定标题"}</Button>}
                  <Button size="small" disabled={busy} onClick={() => open({ type: "edit", item })}>改写新版</Button>
                  {item.status === "active" && <Button size="small" disabled={busy}
                    onClick={() => open({ type: "decide", choice: "archive", item })}>归档候选</Button>}
                </div>}
              </CandidateCard>)}
            </div>
          </>}
          {!!archive.length && <details className="vt-divider">
            <summary>项目历史 · 已归档、旧文案与原选片（{archive.length}）</summary>
            <div className="vt-title-grid">{archive.map(item => <CandidateCard key={item.id} item={item} historical />)}</div>
          </details>}
        </>}
        {action && <TitleDialog action={action} api={api} busy={busy} data={data} output={current}
          project={project} selected={selected} submit={submit} cancel={() => open()} error={error} />}
      </>}
    </div>
  </Modal>;
}

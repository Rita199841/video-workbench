import { Alert, Button, Modal, Select } from "antd";
import { useState } from "react";
import { products } from "../video-tools/host-adapter";
import type { Project } from "../video-tools/types";
import { familyOptions, type GenerationReport, type Library, type Mode, type Output, type TitleApi } from "./api";
import { productOptions } from "./Catalog";

export type CreateMode = Mode | "match" | "batch";

export function outputLabel(row: Output) {
  const quote = row.points[0]?.quote;
  if (!quote) return row.label;
  const words = Array.from(quote);
  return row.label + " · " + words.slice(0, 14).join("") + (words.length > 14 ? "…" : "");
}

const headings = {
  generate: "自动生成标题", supplement: "补充候选", regenerate: "重新生成",
  match: "匹配历史标题", batch: "批量生成",
};

interface Props {
  mode: CreateMode;
  api: TitleApi;
  project: Project;
  library: Library;
  current?: Output;
  busy: boolean;
  error: string;
  cancel: () => void;
  submit: (work: () => Promise<string>, tab: "candidates") => void;
  complete: (summary: GenerationReport) => void;
}

export function GenerationDialog({ mode, api, project, library, current, busy, error, cancel, submit, complete }: Props) {
  const match = mode === "match";
  const batch = mode === "batch";
  const replace = mode === "regenerate";
  const [ids, setIds] = useState(current ? [current.output_version_id] : []);
  const [product, setProduct] = useState<string>();
  const [family, setFamily] = useState<string>();
  const valid = ids.length > 0 && (!match || product !== undefined);
  // Retrying the same dialog after a lost response must not generate a second batch.
  const [key, setKey] = useState(() => crypto.randomUUID());

  async function save() {
    if (match) {
      const { added } = await api.match(ids[0], product!, family);
      return added ? "已新增 " + added + " 个历史候选。" : "没有新的匹配结果，请调整分类或核对参考库。";
    }
    const report = await api.generate({
      request_key: key, mode: batch ? "generate" : mode, output_version_ids: ids,
      product_id: product, family,
    });
    complete(report);
    return "";
  }

  return <Modal open title={headings[mode]} okText={replace ? "确认重新生成" : match ? "确认匹配" : "确认生成"}
    cancelText="取消" confirmLoading={busy} closable={!busy} cancelButtonProps={{ disabled: busy }}
    okButtonProps={{ disabled: !valid }} mask={{ closable: false }} keyboard={!busy}
    onCancel={cancel} onOk={() => valid && submit(save, "candidates")}>
    <div className="vt-drawer vt-stack vt-title-form">
      <p className="vt-muted">{project.name} · {products[project.product].name}
        {!batch && current && " · " + current.label}</p>
      {batch && <>
        <div className="vt-row">
          <label htmlFor="vt-batch-outputs">已选成片 · {ids.length} / 20</label>
          <Button size="small" disabled={busy} onClick={() => {
            setIds(library.outputs.slice(0, 20).map(row => row.output_version_id));
            setKey(crypto.randomUUID());
          }}>{library.outputs.length > 20 ? "选前 20 条" : "全选"}</Button>
        </div>
        <Select id="vt-batch-outputs" mode="multiple" allowClear maxCount={20} maxTagCount={5}
          placeholder="选择已通过审核的成片版本" disabled={busy} value={ids}
          options={library.outputs.map(row => ({ value: row.output_version_id, label: outputLabel(row) }))}
          onChange={values => { setIds(values); setKey(crypto.randomUUID()); }} />
      </>}
      <label htmlFor="vt-generation-product">历史参考来源 · {match ? "必选" : "选填"}</label>
      <Select id="vt-generation-product" allowClear showSearch value={product} disabled={busy}
        placeholder={match ? "选择来源商品编号" : "默认仅参考本项目商品编号"}
        onChange={value => { setProduct(value); setKey(crypto.randomUUID()); }}
        options={productOptions(library.products)} notFoundContent="暂无历史参考" />
      <label htmlFor="vt-generation-family">标题类型 · 选填</label>
      <Select id="vt-generation-family" allowClear value={family} disabled={busy}
        placeholder={match ? "全部类型" : "自动轮换不同角度"}
        onChange={value => { setFamily(value); setKey(crypto.randomUUID()); }} options={familyOptions} />
      {match ? <p>按片段内容和历史表现查找原文，引用前请核对商品。历史指标仅供参考。</p> : <>
        <p>按成片依据生成新文案和标签，每条成片最多{replace ? "替换" : "补至"} 5 条自动候选。
          {batch && "同批成片之间也会去重。"}依据不足时会说明原因。</p>
        {replace && <Alert type="warning" showIcon title="仅按新增数量归档未选定的自动候选"
          description="已选定、手写、改写、导入及历史匹配的文案保留。没有新结果时不改动现有候选。" />}
        {product !== undefined && <span className="vt-muted">请核对所选参考编号与本项目商品一致。</span>}
      </>}
      {error && <Alert type="error" showIcon title={error} />}
    </div>
  </Modal>;
}

export function GenerationResults({ report, outputs, current, view, dismiss, busy }: {
  report: GenerationReport;
  outputs: Output[];
  current?: Output;
  view: (id: string) => void;
  dismiss: () => void;
  busy: boolean;
}) {
  const labels = new Map(outputs.map(row => [row.output_version_id, outputLabel(row)]));
  const firstReason = report.results[0]?.reason;
  const sharedReason = report.results.every(item => item.reason === firstReason) ? firstReason : "";
  const total = report.results.reduce((n, row) => n + row.added, 0);
  return <section className="vt-box accent vt-title-report" aria-label="生成结果" aria-live="polite">
    <div className="vt-row">
      <strong>{report.replayed ? "上次结果 · 已避免重复提交" : "生成结果"} · {report.results.length} 条成片 · 新增 {total} 条</strong>
      <Button size="small" type="text" onClick={dismiss}>关闭结果</Button>
    </div>
    <div className="vt-title-results">
      {report.results.map(({ output_version_id: id, added, archived, reason }) =>
        <div className="vt-title-result" key={id}>
          <span>{labels.get(id) ?? id.slice(0, 8)} · 新增 {added}{archived > 0 && " · 归档 " + archived}</span>
          {labels.has(id) && current?.output_version_id !== id &&
            <Button size="small" disabled={busy} onClick={() => view(id)}>查看此版</Button>}
          {!sharedReason && reason && <span className="vt-muted">{reason}</span>}
        </div>
      )}
    </div>
    {sharedReason && <span className="vt-muted">{sharedReason}</span>}
  </section>;
}

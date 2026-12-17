import { Alert, Checkbox, Input, Modal, Select } from "antd";
import { useState } from "react";
import { products } from "../video-tools/host-adapter";
import type { Project } from "../video-tools/types";
import type { Candidate, Decision, Kind, Library, Output, Reference, TitleApi } from "./api";
import { families, familyOptions } from "./api";
import { CandidateText, productName } from "./Catalog";

export const sources = {
  history: "历史参考 · title_index.csv",
  patterns: "句式 · hook_patterns.csv",
  tags: "标签 · hashtag_map.csv",
  candidates: "候选 · 候选标题.csv",
};

export type Action = { type: "import"; kind: Kind }
  | { type: "edit"; item?: Candidate; ref?: Reference; rewrite?: { id: string; text: string; issues: string[] } }
  | { type: "classify"; ref: Reference }
  | { type: "decide"; item: Candidate; choice: Decision };

interface Props {
  action: Action;
  api: TitleApi;
  project: Project;
  data: Library;
  output?: Output;
  selected?: Candidate;
  busy: boolean;
  error: string;
  cancel: () => void;
  submit: (work: () => Promise<string>, tab: Kind) => void;
}

export function TitleDialog({ action, api, project, data, output, selected, busy, error, cancel, submit }: Props) {
  const [kind, setKind] = useState<Kind>(action.type === "import" ? action.kind : action.type === "classify" ? "history" : "candidates");
  const [file, setFile] = useState<File>();
  const [editId, setEditId] = useState("");
  const [batch, setBatch] = useState("");
  const [verified, setVerified] = useState(false);
  const draft = action.type === "edit" ? action.item : undefined;
  const reference = action.type === "edit" ? action.ref ?? draft?.reference : undefined;
  const rewrite = action.type === "edit" ? action.rewrite : undefined;
  const [title, setTitle] = useState(rewrite?.text ?? draft?.title ?? reference?.title ?? "");
  const [tags, setTags] = useState(draft?.hashtags ?? reference?.hashtags ?? []);
  const original = draft?.hook_family ?? reference?.hook_family ?? "";
  const [family, setFamily] = useState<string | undefined>(
    action.type === "classify" ? action.ref.hook_family : families.includes(original) ? original : undefined,
  );
  const [note, setNote] = useState(draft?.note ?? "");
  const product = products[project.product].name;
  const label = output?.label;
  const frame = (heading: string, ok: string, valid: boolean, save: () => Promise<string>, body: React.ReactNode) =>
    <Modal open title={heading} okText={ok} cancelText="取消" confirmLoading={busy} closable={!busy}
      cancelButtonProps={{ disabled: busy }} okButtonProps={{ disabled: !valid }}
      mask={{ closable: false }} keyboard={!busy} onCancel={cancel} onOk={() => valid && submit(save, kind)}>
      <div className="vt-drawer vt-stack vt-title-form">
        <span className="vt-muted">{project.name} · {product}{kind === "candidates" && label && " · " + label}</span>
        {body}
        {error && <Alert type="error" showIcon title={error} />}
      </div>
    </Modal>;

  if (action.type === "import") {
    const paired = kind === "candidates";
    const invalid = file && (!/\.csv$/i.test(file.name) || !file.size || file.size > 4 * 1024 * 1024);
    const valid = !!file && !invalid && (!paired || !!output && !!editId.trim());
    return frame("导入标题库", "确认导入", valid, async () => {
      let content: string;
      try { content = new TextDecoder("utf-8", { fatal: true }).decode(await file!.arrayBuffer()); }
      catch { throw new Error("无法读取文件，请确认编码为 UTF-8。"); }
      const result = await api.importCsv({
        kind, content, ...(paired ? { output_version_id: output!.output_version_id, edit_id: editId.trim(),
          reference_batch_id: batch.trim() || undefined } : {}),
      });
      return "已导入 " + result.imported + " 条，跳过 " + result.skipped + " 条。";
    }, <>
      <Select aria-label="表格类型" value={kind} disabled={busy}
        onChange={value => { setKind(value); setFile(undefined); }}
        options={Object.entries(sources).map(([value, label]) => ({ value, label,
          disabled: value === "candidates" && !output }))} />
      {paired ? <>
        <p>七列按 edit_id、title_id、title、hook_family、hashtags、ref_title_id、note 排列。仅关联下列原成片编号对应的候选。</p>
        <Input aria-label="原成片编号" placeholder="原成片编号 edit_id（必填）" maxLength={128}
          value={editId} disabled={busy} onChange={e => setEditId(e.target.value)} />
        <Input aria-label="历史批次" placeholder="引用编号重复时，粘贴历史参考中的批次编号"
          value={batch} disabled={busy} onChange={e => setBatch(e.target.value)} />
      </> : <p>保留表头，仅导入已授权的项目数据。候选表需先在标题库选好成片。</p>}
      <label htmlFor="vt-titles-csv">选择 UTF-8 CSV 文件，最大 4 MiB</label>
      <input key={kind} id="vt-titles-csv" type="file" accept=".csv,text/csv" disabled={busy}
        onChange={e => setFile(e.target.files?.[0])} />
      {invalid && <span className="vt-danger">请选择不超过 4 MiB 的非空 CSV。</span>}
    </>);
  }

  const classification = <>
    <label htmlFor="vt-edit-family">标题类型</label>
    <Select id="vt-edit-family" allowClear value={family} options={familyOptions}
      placeholder="保存时自动分类" onChange={setFamily} disabled={busy} />
    <span className="vt-muted">可指定类型，清空后按标题自动分类。</span>
  </>;

  if (action.type === "classify") {
    return frame("调整历史标题分类", "保存分类", true, async () => {
      await api.classify(action.ref.id, family ?? "");
      return "已更新历史分类。";
    }, <>
      <strong>{action.ref.title || "无标题"}</strong>
      {classification}
      <p>保留原始分类和已有候选，不会改写已经选定的标题。</p>
    </>);
  }

  if (action.type === "decide") {
    const { item, choice } = action;
    const choose = choice === "select";
    const verify = choose && item.reference;
    const name = { select: selected ? "更换选定标题" : "选定标题", unselect: "撤回选定", archive: "归档候选" }[choice];
    return frame(name, "确认" + name, !verify || verified, async () => {
      await api.decide(item.id, choice, selected?.id ?? null, verify ? verify.product_id : undefined);
      return { select: "已选定标题。", unselect: "已撤回选定。", archive: "候选已归档。" }[choice];
    }, <>
      <CandidateText item={item} />
      {choose && selected && <p>将替换当前选定的「{selected.title}」。原文案仍在候选列表。</p>}
      {choose && <p>仅为此成片选定标题与标签，发布前仍需人工确认发布计划。</p>}
      {verify && <Checkbox checked={verified} disabled={busy} onChange={e => setVerified(e.target.checked)}>
        已核对来源商品「{productName(verify.product_id)}」与本项目「{product}」一致
      </Checkbox>}
      {choice === "archive" && <p>归档后仅保留历史记录，不再参与配对统计和导出。</p>}
    </>);
  }

  const length = Array.from(title.trim()).length;
  const validTags = tags.every(tag => /^#[\p{L}\p{N}_]{1,127}$/u.test(tag));
  const valid = length > 0 && length <= 160 && tags.length >= 3 && tags.length <= 8 && validTags &&
    (!rewrite || title.trim() !== rewrite.text.trim());
  return frame(draft ? "改写为新版本" : "新建标题候选", draft ? "保存新版" : "保存候选", valid, async () => {
    await api.save({ output_version_id: output!.output_version_id, previous_id: draft?.id ?? null,
      title: title.trim(), hashtags: tags, hook_family: family ?? "", note: note.trim(),
      reference_id: reference?.id ?? null, was_selected: draft?.status === "selected", rewrite_id: rewrite?.id });
    return draft ? "已保留旧版，请复核新版。" : "已新增候选。";
  }, <>
    {reference && <p>引用 {reference.title_id} · 商品 {productName(reference.product_id)} · {reference.title}</p>}
    {draft?.status === "selected" && <Alert type="warning" title="保存会撤回原选定，新版需要重新选定。" />}
    {rewrite && <p>已填入 AI 草稿，请修改标题并核实商品事实。保存后将作为人工改写版本重新校验。</p>}
    {!!rewrite?.issues.length && <p className="vt-title-warning">原草稿待核实 · {rewrite.issues.join(" · ")}</p>}
    <label htmlFor="vt-title-text">标题 · {length} / 160</label>
    <Input.TextArea id="vt-title-text" rows={3} disabled={busy} value={title} onChange={e => setTitle(e.target.value)} />
    <label htmlFor="vt-title-tags">3 至 8 个不同的 #标签 · 输入后按回车或空格</label>
    <Select id="vt-title-tags" mode="tags" tokenSeparators={[" ", ",", "，"]} value={tags} onChange={setTags}
      disabled={busy} options={Array.from(new Set(data.tags.map(row => row.tag))).map(value => ({ value }))} />
    {!validTags &&
      <span className="vt-danger">标签以 # 开头，可用字母、汉字、数字和下划线，最长 128 个字符。</span>}
    {classification}
    <Input.TextArea aria-label="候选备注" placeholder="备注（选填）" rows={2} maxLength={2000}
      value={note} disabled={busy} onChange={e => setNote(e.target.value)} />
    <p className="vt-muted">保存后系统会提示重复文案与待核事实。发现补货、价格、规格、功效或商品不符等问题时，请改写后复核。</p>
  </>);
}

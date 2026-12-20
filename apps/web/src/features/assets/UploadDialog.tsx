import { Alert, App, Input, Modal, Select } from "antd";
import { useState } from "react";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import type { UsageScope } from "../video-tools/types";
import { assetApi, type Classification } from "./api";

import { scopes } from "../video-tools/host-adapter";

export interface Choices {
  products: { label: string; value: string }[];
  categories: { label: string; value: string }[];
}

export function UploadDialog({ choices, initial, close, saved }: {
  choices: Choices;
  initial: Classification;
  close: () => void;
  saved: (value: Classification) => void;
}) {
  const { session, project, execute, busy } = useVideoTools();
  const { message } = App.useApp();
  const [scope, setScope] = useState<UsageScope>("reference_only");
  const [product, setProduct] = useState(initial.product_code);
  const [category, setCategory] = useState(initial.category_code ?? "");
  const [link, setLink] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [progress, setProgress] = useState("");
  const [error, setError] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const reference = scope === "reference_only";
  const api = assetApi(session.call);
  const disabled = !files.length || files.some(file => !/\.mp4$/i.test(file.name) || !file.size) ||
    (reference ? files.length > 1 || !/^https?:\/\/\S+$/i.test(link.trim()) : !confirmed);

  async function submit() {
    if (disabled || busy) return;
    setError("");
    const value = { product_code: product, category_code: category || null };
    const uploaded = await execute(async () => {
      let count = 0;
      for (const file of files) {
        setProgress("上传中 " + (count + 1) + " / " + files.length);
        try {
          await api.upload(project.id, file, scope, value, link);
          count++;
        } catch (e) {
          setError(file.name + " 上传失败，已完成 " + count + " 条。" + (e instanceof Error ? e.message : "请重试。"));
          break;
        }
      }
      return count;
    });
    setProgress("");
    if (uploaded) {
      saved(value);
      if (uploaded === files.length) {
        message.success("已入库 " + uploaded + " 条素材");
        close();
      } else setFiles(files.slice(uploaded));
    }
  }

  return <Modal open title="上传素材" cancelText="取消" okText={progress || "上传入库"} okButtonProps={{ disabled }}
    onOk={submit} onCancel={close} closable={!busy} keyboard={!busy} mask={{ closable: !busy }}
    confirmLoading={!!progress} cancelButtonProps={{ disabled: busy }}>
    <div className="al-fields">
      <div className="al-pair">
        <div className="al-field"><label htmlFor="al-upload-product">产品 / SKU</label>
          <Select id="al-upload-product" value={product} onChange={setProduct} disabled={busy}
            showSearch={{ optionFilterProp: "label" }} options={choices.products}/>
        </div>
        <div className="al-field"><label htmlFor="al-upload-category">素材分类</label>
          <Select id="al-upload-category" value={category} onChange={setCategory} disabled={busy}
            showSearch={{ optionFilterProp: "label" }} options={choices.categories}/>
        </div>
      </div>
      <div className="al-field"><label htmlFor="al-upload-scope">使用权限</label>
        <Select id="al-upload-scope" value={scope} disabled={busy} options={Object.entries(scopes).map(([value, label]) => ({ value, label }))}
          onChange={value => { setScope(value); setConfirmed(false); }}/>
      </div>
      {reference ? <div className="al-field"><label htmlFor="al-reference">参考片来源链接</label>
        <Input id="al-reference" type="url" placeholder="https://" value={link} disabled={busy} onChange={e => setLink(e.target.value)}/>
        <small className="v15-muted">每条参考链接对应一个文件。参考片不会进入可剪辑素材池。</small>
      </div> : <label className="al-check">
        <input type="checkbox" checked={confirmed} disabled={busy} onChange={e => setConfirmed(e.target.checked)}/>
        我确认有权将这些素材用于剪辑制作
      </label>}
      <div className="al-field"><label htmlFor="al-files">本地 MP4{reference ? "" : " · 支持多选"}</label>
        <input id="al-files" type="file" disabled={busy} multiple={!reference} accept=".mp4,video/mp4"
          onChange={e => { setFiles(Array.from(e.target.files ?? [])); setError(""); }}/>
        {reference && files.length > 1 && <span>参考片请单选文件。</span>}
        {error && <Alert type="error" title={error} description={"待上传 " + files.length + " 条。重试将跳过已入库文件。"} />}
      </div>
    </div>
  </Modal>;
}

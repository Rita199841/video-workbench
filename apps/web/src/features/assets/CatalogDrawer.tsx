import { Alert, App, Button, Drawer, Input, Select, Tabs } from "antd";
import { useState } from "react";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import { assetApi, categories, products, type Catalog, type Group } from "./api";

interface Props {
  catalog: Catalog;
  groups: Group[];
  product: string;
  close: () => void;
  saved: () => void;
}

export function CatalogDrawer({ catalog, groups, product, close, saved }: Props) {
  const { session, project, busy, execute } = useVideoTools();
  const { message } = App.useApp();
  const api = assetApi(session.call);
  const productRows = products(catalog, groups);
  const categoryRows = categories(catalog, groups);
  const [tab, setTab] = useState("products");
  const [editing, setEditing] = useState<string | undefined>(product);
  const [code, setCode] = useState(product);
  const [label, setLabel] = useState(productRows.find(row => row.value === product)?.label ?? "");
  const [scope, setScope] = useState<"sku" | "common">("sku");
  const [notes, setNotes] = useState("");
  const [chain, setChain] = useState<string[]>([]);
  const [file, setFile] = useState<File>();
  const rows = tab === "products" ? productRows : categoryRows;
  const isProduct = tab === "products";
  const valid = isProduct ? /^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$/.test(code) : /^[A-Z][A-Z0-9_]{0,15}$/.test(code);
  const duplicate = !editing && rows.some(row => row.value === code);
  const disabled = !label.trim() || !valid || duplicate || (!isProduct && chain.includes(code));

  function edit(value?: string, section = tab) {
    const item = value && section === "categories" ? catalog.category_catalog[value] : undefined;
    setEditing(value);
    setCode(value ?? "");
    setLabel(value ? section === "products" ? productRows.find(row => row.value === value)?.label ?? ""
      : item?.category_cn ?? value : "");
    setScope(item?.scope ?? "sku");
    setNotes(item?.notes ?? "");
    setChain(value && section === "categories" ? catalog.category_fallback_map[value] ?? [] : []);
  }

  async function save() {
    const result = await execute(async () => {
      if (tab === "csv") {
        if (!file || file.size > 400000) throw Error("请选择不超过 10 万字符的分类表。");
        const bytes = await file.arrayBuffer();
        let csv: string;
        try { csv = new TextDecoder("utf-8", { fatal: true }).decode(bytes); }
        catch { throw Error("无法读取分类表，请另存为 UTF-8 编码后重试。"); }
        if (!csv.trim() || csv.length > 100000) throw Error("分类表应包含内容且不超过 10 万字符。");
        await api.importCsv(project.id, csv);
      } else {
        // PATCH replaces a whole catalog field. Keep other entries and unrelated pack fields intact.
        const current = await api.catalog(project.id);
        const previous = isProduct ? catalog.product_catalog : catalog.category_catalog;
        const latest = isProduct ? current.product_catalog : current.category_catalog;
        if (JSON.stringify(previous[code]) !== JSON.stringify(latest[code]) || (!isProduct &&
          JSON.stringify(current.category_fallback_map[code]) !== JSON.stringify(catalog.category_fallback_map[code]))) {
          throw Error("此代码的配置已更新，请先刷新资产库。");
        }
        await api.saveCatalog(project.id, isProduct ? {
          product_catalog: { ...current.product_catalog, [code]: label.trim() },
        } : {
          category_catalog: { ...current.category_catalog, [code]: { category_cn: label.trim(), scope, notes: notes.trim() } },
          category_fallback_map: { ...current.category_fallback_map, [code]: chain },
        });
      }
      return true;
    });
    if (result) {
      message.success(tab === "csv" ? "分类表已导入" : "目录已更新");
      if (tab === "csv") { setTab("categories"); edit(undefined, "categories"); setFile(undefined); }
      else setEditing(code);
      saved();
    }
  }

  return <Drawer open title="产品与分类配置" size={518} onClose={close} closable={!busy} keyboard={!busy}
    mask={{ closable: !busy }} footer={<div className="al-actions">
      <Button disabled={busy} onClick={close}>完成</Button>
      <Button type="primary" loading={busy} disabled={tab === "csv" ? !file : disabled} onClick={save}>
        {tab === "csv" ? "确认导入" : isProduct ? "保存产品" : "保存分类与替代链"}
      </Button>
    </div>}>
    <Tabs activeKey={tab} onChange={key => {
      setTab(key);
      setFile(undefined);
      edit(key === "products" ? product : categoryRows[0]?.value, key);
    }} items={[
      { key: "products", label: "产品目录", disabled: busy },
      { key: "categories", label: "分类与替代链", disabled: busy },
      { key: "csv", label: "导入 CSV", disabled: busy },
    ]} />
    {tab === "csv" ? <div className="al-fields">
      <div className="al-field"><strong>导入 category_map.csv</strong>
        <span className="v15-muted">使用 UTF-8 编码，按以下列顺序填写表头。适用范围填 sku 或 common，备注列可留空。</span>
        <code className="al-sample">category_cn,category_code,scope,notes</code>
        <input aria-label="选择分类表" type="file" accept=".csv,text/csv" disabled={busy}
          onChange={event => setFile(event.target.files?.[0])}/>
      </div>
      <Alert type="info" showIcon title="相同分类代码会更新原配置，其他分类、产品和替代链保留。" />
    </div> : <div className="al-fields">
      <div className="al-toolbar">
        <Select className="al-grow" aria-label={isProduct ? "选择产品" : "选择分类"}
          disabled={busy} value={editing} placeholder={isProduct ? "正在新建产品" : "正在新建分类"}
          showSearch={{ optionFilterProp: "label" }} options={rows.map(row => ({
            value: row.value, label: row.label === row.value ? row.label : row.label + " · " + row.value,
          }))} onChange={v => edit(v)}/>
        <Button disabled={busy} onClick={() => edit()}>+ {isProduct ? "新增产品" : "新增分类"}</Button>
      </div>
      <div className="al-field">
        <label htmlFor="al-code">{isProduct ? "产品代码 / SKU" : "分类代码"}</label>
        <Input id="al-code" value={code} disabled={busy || !!editing} status={duplicate || code && !valid ? "error" : undefined}
          maxLength={isProduct ? 64 : 16}
          onChange={event => setCode(isProduct ? event.target.value : event.target.value.toUpperCase())}/>
        <small className="v15-muted">{duplicate ? "代码已存在，请从上方选择修改。" : editing ? "已保存的代码不可直接更改。" :
          isProduct ? "字母或数字开头，可用短横线和下划线，最多 64 位。" : "大写字母开头，可用数字和下划线，最多 16 位。"}</small>
      </div>
      <div className="al-field"><label htmlFor="al-name">{isProduct ? "产品名称" : "分类名称"}</label>
        <Input id="al-name" disabled={busy} value={label} maxLength={128} onChange={event => setLabel(event.target.value)}/>
      </div>
      {!isProduct && <>
        <div className="al-field"><label htmlFor="al-scope">适用范围</label>
          <Select id="al-scope" value={scope} disabled={busy} onChange={setScope}
            options={[{ value: "sku", label: "指定产品" }, { value: "common", label: "通用" }]}/>
        </div>
        <div className="al-field"><label htmlFor="al-chain">分类替代链</label>
          <Select id="al-chain" mode="multiple" allowClear maxCount={50} value={chain} onChange={setChain}
            disabled={busy} placeholder="按优先顺序选择替代分类" showSearch={{ optionFilterProp: "label" }}
            options={categoryRows.filter(row => row.value !== code).map(row => ({
              value: row.value, label: row.label === row.value ? row.value : row.label + " · " + row.value,
            }))}/>
          <small className="v15-muted">{chain.length ? [code, ...chain].join(" → ") :
            "同类素材不足时，按选中顺序匹配其他分类。可先保存分类，再配置替代链。"}</small>
        </div>
        <div className="al-field"><label htmlFor="al-notes">备注</label>
          <Input.TextArea id="al-notes" value={notes} rows={2} disabled={busy} onChange={event => setNotes(event.target.value)}/>
        </div>
      </>}
    </div>}
  </Drawer>;
}

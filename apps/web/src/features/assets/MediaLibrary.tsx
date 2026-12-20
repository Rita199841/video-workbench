import { Alert, App, Button, Empty, Input, Modal, Pagination, Select, Skeleton, Spin } from "antd";
import { useEffect, useMemo, useState } from "react";
import { canEdit, scopes } from "../video-tools/host-adapter";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import { assetApi, categories, products, type Catalog, type Classification, type Group, type MediaRow } from "./api";
import { CatalogDrawer } from "./CatalogDrawer";
import { UploadDialog, type Choices } from "./UploadDialog";

function Preview({ row }: { row: MediaRow }) {
  const { session } = useVideoTools();
  const [opened, setOpened] = useState(false);
  const [src, setSrc] = useState<string>();
  const [error, setError] = useState("");
  // The shared client validates both signed proxy and original media. Avoid fetching
  // entire high-bitrate files just to display their thumbnails.
  const active = row.size_bytes <= 8 * 1024 ** 2 || opened;
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    if (!active) { setSrc(undefined); return; }
    let cancelled = false;
    let url: string | undefined;
    setError("");
    session.fetchVideo(row.version_id).then(blob => {
      if (cancelled) return;
      url = URL.createObjectURL(blob);
      setSrc(url);
    }).catch(e => {
      if (!cancelled) setError(e instanceof Error ? e.message : "无法读取素材。");
    });
    return () => { cancelled = true; if (url) URL.revokeObjectURL(url); };
  }, [active, row.version_id, session, retry]);
  return <>
    <button className="al-preview" aria-label={"预览 " + row.name} onClick={() => setOpened(true)}>
      {src && <video muted playsInline preload="metadata" src={src + "#t=0.1"} />}
      <span className="al-play" aria-hidden="true"><svg viewBox="0 0 24 24" width={18} height={18}><path fill="currentColor" d="M6 4 20 12 6 20Z"/></svg></span>
      <span className="al-duration">{(row.duration_ms / 1000).toFixed(1)} s</span>
    </button>
    {opened && <Modal open centered title={row.name} footer={null} width={700} onCancel={() => setOpened(false)}>
      {error ? <Alert title={error} type="error" action={<Button onClick={() => setRetry(n => n + 1)}>重试</Button>}/> :
        src ? <video className="al-player" autoPlay controls playsInline src={src}/> : <Spin/>}
    </Modal>}
  </>;
}

function MediaCard({ row, choices, updated }: { row: MediaRow; choices: Choices; updated: () => void }) {
  const { session, project, execute, busy } = useVideoTools();
  const { message } = App.useApp();
  const category = row.category_code ?? "";
  async function change(value: Classification) {
    if (!canEdit(project.role) || busy) return;
    if (await execute(() => assetApi(session.call).classify(row.id, value))) {
      updated();
      message.success("素材归属已更新");
    }
  }
  return <article className="al-media-card">
    <Preview row={row}/>
    <div className="al-caption">
      <strong title={row.name}>{row.name}</strong>
      <div className="al-metadata">
        <span className={row.scope === "reference_only" ? "al-ref" : "al-editable"}>{scopes[row.scope]}</span>
        <span>{(row.size_bytes / 1024 ** 2).toFixed(2)} MB</span>
        {!!row.similar_asset_ids?.length && <span className="al-similar" title="本组存在视觉相似素材">相似 {row.similar_asset_ids.length}</span>}
      </div>
      {canEdit(project.role) ? <div className="al-pair">
        <Select size="small" aria-label={"调整产品 " + row.name} value={row.product_code}
          popupMatchSelectWidth={230} options={choices.products} disabled={busy} showSearch={{ optionFilterProp: "label" }}
          onChange={product_code => change({ product_code, category_code: row.category_code })}/>
        <Select size="small" aria-label={"调整分类 " + row.name} value={category}
          popupMatchSelectWidth={230} options={choices.categories} disabled={busy} showSearch={{ optionFilterProp: "label" }}
          onChange={value => change({ product_code: row.product_code, category_code: value || null })}/>
      </div> : <span className="v15-muted">{choices.categories.find(item => item.value === category)?.label || category}</span>}
    </div>
  </article>;
}

const pageSize = 8;

export function MediaLibrary() {
  const { session, project, busy } = useVideoTools();
  const api = useMemo(() => assetApi(session.call), [session]);
  const writable = canEdit(project.role);
  const [index, setIndex] = useState<{ catalog: Catalog; groups: Group[] }>();
  const [result, setResult] = useState<{ product: string; category: string; rows: MediaRow[] }>();
  const [error, setError] = useState("");
  const [dialog, setDialog] = useState<"upload" | "catalog">();
  const [revision, setRevision] = useState(0);
  const [product, setProduct] = useState("");
  const [category, setCategory] = useState("");
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const refresh = () => setRevision(n => n + 1);

  useEffect(() => {
    let current = true;
    setError("");
    Promise.all([api.catalog(project.id), api.summary(project.id)]).then(([catalog, groups]) => {
      if (!current) return;
      setIndex({ catalog, groups });
      setProduct(previous => previous || products(catalog, groups).find(item => item.count)?.value || "common");
    }).catch(e => { if (current) setError(e instanceof Error ? e.message : "目录加载失败。"); });
    return () => { current = false; };
  }, [project.id, revision, api]);

  useEffect(() => {
    if (!product) return;
    let current = true;
    api.media(project.id, product, category).then(list => {
      if (current) setResult({ product, category, rows: list });
    }).catch(e => { if (current) setError(e instanceof Error ? e.message : "素材加载失败。"); });
    return () => { current = false; };
  }, [api, project.id, product, category, revision]);

  if (error && !dialog) return <Alert type="error" title={error} action={<Button onClick={refresh}>重试</Button>} />;
  if (!index) return <Skeleton active/>;
  const { catalog, groups } = index;
  const productRows = products(catalog, groups);
  const categoryRows = categories(catalog, groups);
  const choices: Choices = {
    products: productRows.map(({ value, label }) => ({ value, label: value === label ? label : label + " · " + value })),
    categories: [{ value: "", label: "未分类" }, ...categoryRows.map(({ value, label }) => ({
      value, label: value === label ? label : label + " · " + value,
    }))],
  };
  const group = groups.find(item => item.product_code === product);
  const counts = group?.categories ?? {};
  const filters = [
    { value: "", label: "全部", count: group?.total ?? 0 },
    ...categoryRows.filter(item => counts[item.value] || item.value === category)
      .map(item => ({ ...item, count: counts[item.value] ?? 0 })),
    ...((counts.unclassified || category === "unclassified") ? [{ value: "unclassified", label: "未分类", count: counts.unclassified ?? 0 }] : []),
  ];
  const rows = result?.product === product && result.category === category ? result.rows : undefined;
  const visible = rows?.filter(row => row.name.toLowerCase().includes(search.trim().toLowerCase())) ?? [];
  const current = Math.min(page, Math.max(1, Math.ceil(visible.length / pageSize)));
  function select(code: string, nextCategory = "") {
    setPage(1); setProduct(code); setCategory(nextCategory); setSearch("");
  }
  return <>
    <section className="v15-panel al-filters">
      <div className="al-toolbar">
        <label className="al-label" htmlFor="al-product">产品 / SKU</label>
        <Select id="al-product" value={product} disabled={busy} onChange={code => select(code)}
          options={choices.products.map((item, i) => ({ ...item, label: item.label + "  ·  " + productRows[i].count + " 条" }))}
          className="al-product" popupMatchSelectWidth={350} showSearch={{ optionFilterProp: "label" }}/>
        <div className="al-grow"/>
        <Input className="al-search" aria-label="搜索素材" placeholder="搜索素材名称" allowClear value={search}
          onChange={e => { setSearch(e.target.value); setPage(1); }}/>
        {writable && <>
          <Button disabled={busy} onClick={() => setDialog("catalog")}>分类配置</Button>
          <Button type="primary" disabled={busy} onClick={() => setDialog("upload")}>＋ 上传素材</Button>
        </>}
      </div>
      <div className="al-toolbar">
        <span className="al-label">分类</span>
        <div className="al-chips">{filters.map(item => <button key={item.value} aria-pressed={item.value === category}
          title={item.value} onClick={() => { setPage(1); setCategory(item.value); }}>
          {item.label} <span>{item.count}</span>
        </button>)}</div>
      </div>
    </section>
    {!rows ? <Skeleton active/> : visible.length ? <div className="al-grid">
      {visible.slice((current - 1) * pageSize, current * pageSize).map(row =>
        <MediaCard row={row} key={row.version_id} choices={choices} updated={refresh}/>)}
    </div> : <Empty description={search || category ? "没有符合筛选条件的素材" : "此产品暂无素材"}/>}
    {visible.length > pageSize && <Pagination align="end" current={current} pageSize={pageSize}
      showSizeChanger={false} total={visible.length} onChange={setPage}/>}
    {writable && dialog === "catalog" && <CatalogDrawer {...index} product={product} close={() => setDialog(undefined)} saved={refresh}/>}
    {writable && dialog === "upload" && <UploadDialog choices={choices} close={() => setDialog(undefined)}
      initial={{ product_code: product, category_code: !category || category === "unclassified" ? null : category }}
      saved={value => { select(value.product_code, value.category_code ?? ""); refresh(); }}/>}
  </>;
}

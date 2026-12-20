import { Alert, Button, Input, Pagination, Select, Spin } from "antd";
import { useEffect, useState } from "react";
import { assetLabel, familyOptions, type Candidate, type HistoryPage, type Library, type Point, type Reference, type TitleApi } from "./api";

export const productName = (id: string) => id || "未标商品编号";
export const productOptions = (products: string[]) => products.map(value => ({ value, label: productName(value) }));
const metric = (value: number | null) => value == null ? "未知" :
  value.toLocaleString("zh-CN", { maximumFractionDigits: 10 });

export function SourceInfo({ row }: { row: Reference }) {
  return <>
    <div className="vt-inline vt-title-metrics">
      <span>播放 <b>{metric(row.views)}</b></span><span>CTR 原值 <b>{metric(row.ctr)}</b></span>
      <span>GMV <b>{metric(row.gmv)}</b></span><span>订单 <b>{metric(row.orders)}</b></span>
    </div>
    <details>
      <summary>商品 {productName(row.product_id)} · 原编号 {row.title_id} · 查看来源</summary>
      <p>作品 {row.source_video_id || "未知"} · {row.creator || "未知作者"} · {row.post_date || "日期未知"}</p>
      <p>点赞 {metric(row.likes)} · 评论 {metric(row.comments)} · 分享 {metric(row.shares)} · 完播率原值 {metric(row.completion_rate)}</p>
      {row.original_family && row.original_family !== row.hook_family && <p>原分类 {row.original_family}</p>}
      <p>历史批次 <code>{row.batch_id}</code></p>
    </details>
  </>;
}

interface Props {
  api: TitleApi;
  products: string[];
  write?: (reference: Reference) => void;
  classify?: (reference: Reference) => void;
}

export function History({ api, products, write, classify }: Props) {
  const [query, setQuery] = useState("");
  const [product, setProduct] = useState<string>();
  const [family, setFamily] = useState<string>();
  const [sort, setSort] = useState("gmv");
  const [page, setPage] = useState(1);
  const [result, setResult] = useState<HistoryPage>();
  const [error, setError] = useState("");
  const limit = 12;
  useEffect(() => {
    const controller = new AbortController();
    setResult(undefined);
    setError("");
    const timer = setTimeout(async () => {
      const params = new URLSearchParams({
        q: query.trim(), sort, offset: String((page - 1) * limit), limit: String(limit),
      });
      if (family) params.set("family", family);
      if (product !== undefined) params.set("product_id", product);
      try {
        const data = await api.history(params, controller.signal);
        if (!controller.signal.aborted) setResult(data);
      } catch (e) {
        if (!controller.signal.aborted) setError(e instanceof Error ? e.message : "历史参考加载失败。");
      }
    }, 220);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [api, query, product, family, sort, page]);
  return <>
    <div className="vt-inline">
      <Input allowClear className="vt-title-grow" placeholder="搜标题、标签、句式类型或作品编号" aria-label="搜索历史参考"
        value={query} onChange={e => { setPage(1); setQuery(e.target.value); }} />
      <Select className="vt-title-product" allowClear showSearch placeholder="全部商品编号" aria-label="筛选商品编号"
        value={product} options={productOptions(products)} onChange={value => { setPage(1); setProduct(value); }} />
      <Select className="vt-title-family" allowClear aria-label="历史标题类型" placeholder="全部标题类型"
        value={family} options={familyOptions} onChange={value => { setPage(1); setFamily(value); }} />
      <Select aria-label="表现排序" value={sort} onChange={value => { setPage(1); setSort(value); }}
        options={[{ value: "gmv", label: "GMV 优先" }, { value: "views", label: "播放量优先" },
          { value: "ctr", label: "CTR 优先" }]} />
    </div>
    {error ? <Alert showIcon type="error" title={error} /> : !result ? <Spin /> : <>
      <div className="vt-row">
        <span className="vt-muted">共 {result.total} 条作品 · 原表币种与统计周期可能不同，GMV 不能说明标题带来的成交</span>
        <Pagination simple size="small" current={page} pageSize={limit} total={result.total}
          hideOnSinglePage showSizeChanger={false} onChange={setPage} />
      </div>
      {!result.total && <p className="vt-muted">没有符合条件的作品。可调整筛选条件或导入 title_index.csv。</p>}
      <div className="vt-title-grid">
        {result.items.map(row => <article key={row.id} className="vt-box inset">
          <div className="vt-row">
            <span className="vt-muted">{[row.hook_family + "型", row.category].filter(Boolean).join(" · ") || "未分类"}</span>
            <div className="vt-inline">
              {classify && <Button size="small" onClick={() => classify(row)}>调整分类</Button>}
              {write && <Button size="small" onClick={() => write(row)}>引用改写</Button>}
            </div>
          </div>
          <strong>{row.title || "无标题"}</strong>
          {!!row.hashtags.length && <span className="vt-title-tags">{row.hashtags.join(" ")}</span>}
          <SourceInfo row={row} />
        </article>)}
      </div>
    </>}
  </>;
}

export function Patterns({ data }: { data: Library }) {
  return <div className="vt-title-grid">
    {!data.patterns.length && <p className="vt-muted">暂无句式，可导入 hook_patterns.csv。</p>}
    {data.patterns.map(row => <article key={row.id} className="vt-box inset">
      <span className="vt-muted">{row.hook_family} · {row.pattern_id}</span>
      <strong>{row.template}</strong>
      {row.example_title && <p>{row.example_title}</p>}
      {row.note && <p className="vt-muted">{row.note}</p>}
      <span className="vt-muted">原表计数 {metric(row.count)} · 原表平均 GMV {metric(row.avg_gmv)}</span>
    </article>)}
  </div>;
}

export function Tags({ data }: { data: Library }) {
  return <div className="vt-title-grid">
    {!data.tags.length && <p className="vt-muted">暂无标签，可导入 hashtag_map.csv。</p>}
    {data.tags.map(row => <div key={row.id} className="vt-box inset">
      <div className="vt-row"><b className="vt-title-tags">{row.tag}</b><span>{row.category_code}</span></div>
      {row.note && <span className="vt-muted">{row.note}</span>}
    </div>)}
  </div>;
}

const states = { active: "待选", selected: "已选定", archived: "已归档", superseded: "旧版本" };
const sources = { import: "CSV 导入", manual: "人工编辑", match: "历史匹配", generated: "自动生成", ai: "AI 创意改写" };

export function PointEvidence({ point }: { point: Point }) {
  return <div className="vt-title-point">
    <p>{point.kind} · {point.text}</p>
    <p className="vt-muted">{assetLabel(point.source)} · {point.quote}</p>
    {point.asset_version_id && <small className="vt-muted">素材版本 {point.asset_version_id}</small>}
  </div>;
}

export function CandidateText({ item, historical }: { item: Candidate; historical?: boolean }) {
  return <>
    <strong className="vt-title-copy">{item.title || "空标题"}</strong>
    <span className="vt-title-tags">{item.hashtags.join(" ") || "无标签"}</span>
    {!!item.warnings.length && <p className="vt-title-warning">{item.warnings.join(" ")}</p>}
    {!!item.blockers.length && <Alert showIcon type="warning" title={historical ? "历史记录只读" : "修改后才能选定"}
      description={item.blockers.join(" · ")} />}
  </>;
}

export function CandidateCard({ item, historical, children }: {
  item: Candidate; historical?: boolean; children?: React.ReactNode;
}) {
  const trace = item.generation;
  const current = item.status === "selected" && !historical;
  const state = historical && item.status === "selected" ? "历史选定" :
    historical && item.status === "active" ? "原选片" : states[item.status];
  return <article className={"vt-box " + (current ? "success" : "inset")}>
    <div className="vt-row">
      <div className="vt-inline">
        <span className="vt-pill primary">{item.hook_family}型</span>
        <span className="vt-muted">{sources[item.source]} · v{item.version}</span>
        {trace && item.source === "generated" && <span className="vt-muted">生成时排名 #{trace.rank}</span>}
      </div>
      <span className={"vt-pill " + (current ? "success" : "")}>{state}</span>
    </div>
    <CandidateText item={item} historical={historical} />
    {item.reason && <p>{item.reason}</p>}
    {item.source === "ai" && trace && item.evidence && <p className="vt-muted">本次改写依据 · {assetLabel(item.evidence)}</p>}
    {trace ? <>
      <p className="vt-title-attribution">{item.source === "generated" ? "依据" : "初稿依据"} · {assetLabel(trace.point.source)}</p>
      <details>
        <summary>句式 {trace.template_id} · 查看原文与片段</summary>
        <p>{trace.template}</p>
        <PointEvidence point={trace.point} />
        <p className="vt-muted">句式版本 {trace.template_version} · {trace.engine}</p>
        <p className="vt-muted">来源版本 {trace.source_version}</p>
        <p className="vt-muted">生成批次 {trace.batch_id}</p>
      </details>
    </> : item.evidence && <p className="vt-muted">片段依据 · {assetLabel(item.evidence)}</p>}
    {item.note && <p>备注 · {item.note}</p>}
    {item.reference ? <>
      <p>参考 · {item.reference.title || "无标题"}</p>
      <SourceInfo row={item.reference} />
    </> : !trace && <p className="vt-muted">未关联历史参考</p>}
    <details>
      <summary>同文案已选 {item.uses} 次 · 版本记录</summary>
      <p>成片版本 {item.output_version_id}</p>
      <p>候选 {item.id} · {new Date(item.created_at).toLocaleString("zh-CN")}</p>
      {item.previous_id && <p>上一版 {item.previous_id}</p>}
      {item.source === "import" && item.batch_id && <p>导入批次 {item.batch_id} · 原成片 {item.edit_id} · 原候选 {item.title_id}</p>}
    </details>
    {children}
  </article>;
}

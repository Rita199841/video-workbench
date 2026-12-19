import type { Source } from "../video-tools/live-host";

export const searchModes = {
  title: "标题", product: "商品 ID", shop: "店铺", brand: "品牌", creator: "达人", tag: "标签",
};
export const modes = { ...searchModes, video_ids: "视频 ID 查详情" };
export const pools = { all: "全部", ranked: "互动率主榜", high_views: "高播放补充", excluded: "未入选" };
export type Mode = keyof typeof modes;
export type Pool = keyof typeof pools;
export interface Observation {
  source: string;
  video_id: string;
  site: string;
  mode: Mode;
  pool: Exclude<Pool, "all">;
  rank: number | null;
  score: number | null;
  views: number | null;
  views_per_day: number | null;
  engagement_rate: number | null;
  observed_at: string;
  reason: string;
}
export interface Plan { mode: Mode; site: string; pages?: number; queries: string[] }
export interface Estimate extends Plan { configured: boolean; planned_calls: number; planned_points: number }
export interface Receipt {
  total: number; added: number; ranked: number; high_views: number; excluded: number;
  items: Source[]; returned_count: number; planned_points: number;
}

export function planFor(mode: Mode, site: string, text: string, pages: number): Plan {
  const queries = [...new Set(text.split(/[,，\n]/).map(q => q.trim()).filter(Boolean))];
  if (!queries.length || queries.length > 10 || queries.some(q => [...q].length > 100 || /:\/\/|^\/\/|[\x00-\x1f]/.test(q)))
    throw Error("请输入 1–10 个查询值，每个最多 100 字，不可填写网址。");
  if ((mode === "product" || mode === "video_ids") && queries.some(q => !/^[0-9]{1,32}$/.test(q)))
    throw Error("ID 必须是完整数字，不接受科学计数法。");
  if (mode === "video_ids") return {mode, site, queries};
  if (!Number.isInteger(pages) || pages < 1 || pages > 5) throw Error("每词页数须为 1–5。");
  return {mode, site, queries, pages};
}

export function poolRows(items: Source[], pool: Pool) {
  const order = {ranked: 0, high_views: 1, excluded: 2};
  const weight = (r: Source) => r.metrics_json?.pool ? order[r.metrics_json.pool] : 3;
  return items.filter(row => pool === "all" || row.metrics_json?.pool === pool)
    .sort((a, b) => weight(a) - weight(b) ||
      (a.metrics_json?.rank ?? 0) - (b.metrics_json?.rank ?? 0) ||
      (b.metrics_json?.observed_at ?? "").localeCompare(a.metrics_json?.observed_at ?? ""));
}

export function formatValue(value: number | null | undefined, rate = false) {
  if (value == null) return "—";
  return rate ? (value * 100).toFixed(2) + "%" : value.toLocaleString("zh-CN", { maximumFractionDigits: 1 });
}

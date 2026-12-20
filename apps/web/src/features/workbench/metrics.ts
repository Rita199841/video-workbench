import type { analyticsApi, Metric, ResultRow, Results, Snapshot } from "./analytics";
import type { Overview } from "../publish/api";

export function uniqueVideos(data: Results) {
  const rows = [...Object.values(data.boards).flat(), ...data.candidates];
  return Array.from(new Map(rows.map(row=>[row.video_id,row])).values());
}

export type TimeWindow = "7" | "14" | "30" | "all";
export function shiftDate(iso: string, days: number) {
  const date = new Date(iso);
  date.setUTCDate(date.getUTCDate() + days);
  return date.toISOString().slice(0, 10);
}

// Snapshot intervals are [date_start, date_end). An overlapping period cannot be prorated.
export function snapshotWindow(snapshots: Snapshot[], anchor: Snapshot, window: TimeWindow) {
  const start = window === "all" ? "" : shiftDate(anchor.date_end, -Number(window));
  const options = snapshots.filter(s => s.shop_label === anchor.shop_label &&
    s.market === anchor.market && s.currency === anchor.currency && s.timezone === anchor.timezone &&
    s.date_start >= start && (window === "all" || s.date_end <= anchor.date_end));
  options.sort((a, b) => Number(b.id === anchor.id) - Number(a.id === anchor.id) ||
    b.date_end.localeCompare(a.date_end) || b.created_at.localeCompare(a.created_at));
  const chosen: Snapshot[] = [];
  for (const s of options) {
    if (!chosen.some(t => t.date_start < s.date_end && t.date_end > s.date_start)) chosen.push(s);
  }
  return chosen;
}

type Count = "views" | "sku_orders" | "product_clicks";
type Rate = "engagement_rate" | "video_finish_rate" | "ctor";
type Dimension = "category" | "creator";
type Video = ResultRow & { periods?: ResultRow[] };

function sum(rows: ResultRow[], key: Count) {
  let total: number | null = null;
  for (const row of rows) if (row[key] != null) total = (total ?? 0) + row[key];
  return total;
}

// Add the original decimal values before display rounding, including sub-cent imports.
function decimalSum(rows: ResultRow[], key: "gmv" | "attributed_gmv" | Rate, weight?: Count) {
  let n: bigint | null = null, scale = 0;
  for (const row of rows) {
    const raw = row[key];
    if (raw == null) continue;
    const [base, exponent] = String(raw).split(/e/i);
    const [whole, fraction = ""] = base.split(".");
    const places = fraction.length - Number(exponent ?? 0);
    const digits = BigInt(whole + fraction) * BigInt(weight ? row[weight] ?? 0 : 1);
    const next = Math.max(scale, places);
    n = (n ?? 0n) * 10n ** BigInt(next - scale) + digits * 10n ** BigInt(next - places);
    scale = next;
  }
  if (n == null) return null;
  const digits = n.toString().padStart(scale + 1, "0");
  return scale ? digits.slice(0, -scale) + "." + digits.slice(-scale) : digits;
}

function weighted(rows: ResultRow[], key: Rate) {
  const weight = key === "ctor" ? "product_clicks" : "views";
  const observations = rows.filter(r => r[key] != null && (r[weight] ?? 0) > 0);
  const total = sum(observations, weight);
  return total ? Number(decimalSum(observations, key, weight)) / total : null;
}
const decimalText = (value: number | null) => value == null ? null : String(value);

// Pass only non-overlapping periods. Count each video once and retain the original
// observations so missing rates in one period do not inherit another period's weight.
export function mergeVideos(rows: ResultRow[]): Video[] {
  const videos = new Map<string, ResultRow[]>();
  for (const row of rows) {
    const group = videos.get(row.video_id) ?? [];
    group.push(row);
    videos.set(row.video_id, group);
  }
  return Array.from(videos.values(), periods => periods.length === 1 ? periods[0] : {
    ...periods[0], periods,
    gmv: decimalSum(periods, "gmv"), attributed_gmv: decimalSum(periods, "attributed_gmv"),
    sku_orders: sum(periods, "sku_orders"), product_clicks: sum(periods, "product_clicks"),
    views: sum(periods, "views"), ctor: decimalText(weighted(periods, "ctor")),
    video_finish_rate: decimalText(weighted(periods, "video_finish_rate")),
    engagement_rate: decimalText(weighted(periods, "engagement_rate")),
  });
}

export async function loadWindow(api: Pick<ReturnType<typeof analyticsApi>, "videos">,
  snapshots: Snapshot[], signal: AbortSignal) {
  const rows: ResultRow[] = [];
  for (const s of snapshots) {
    signal.throwIfAborted();
    for (const row of await api.videos(s, signal)) rows.push(row);
  }
  return mergeVideos(rows);
}

export function measure(rows: ResultRow[]) {
  const gmv = decimalSum(rows, "gmv");
  return {
    gmv: gmv == null ? null : Number(gmv), orders: sum(rows, "sku_orders"), views: sum(rows, "views"),
    er: weighted(rows, "engagement_rate"),
  };
}

export function efficiency(videos: Video[]) {
  const periods = videos.flatMap(row => row.periods ?? [row]);
  const totals = measure(periods);
  const complete = (key: Count) => periods.every(row => row[key] != null && row.gmv != null);
  const { gmv, orders, views } = totals;
  return {
    ...totals, videos: videos.length,
    mean: gmv != null && videos.length && periods.every(row => row.gmv != null) ? gmv / videos.length : null,
    aov: gmv != null && orders && complete("sku_orders") ? gmv / orders : null,
    gpm: gmv != null && views && complete("views") ? gmv * 1000 / views : null,
    ctor: weighted(periods, "ctor"), finish: weighted(periods, "video_finish_rate"),
  };
}

export function breakdown(rows: Video[], dimension: Dimension) {
  const groups = new Map<string, Video[]>();
  for (const row of rows) {
    const key = dimension === "category" ? (row.category ?? "").trim().toLowerCase() :
      row.author_id ? "id:" + row.author_id :
        "name:" + (row.author_name ?? "").trim().replace(/^@/, "").trim().toLowerCase();
    const group = groups.get(key) ?? [];
    group.push(row);
    groups.set(key, group);
  }
  return Array.from(groups, ([key, group]) => {
    const {author_id, category} = group[0];
    const handle = group.find(r=>r.author_name?.trim())?.author_name?.trim().replace(/^@/, "").trim() || author_id;
    return {
      key, authorId: author_id, handle, category: category?.trim() ?? "",
      name: dimension === "creator" ? (handle ? "@" + handle : "未知达人") : category?.trim() || "未标注品类",
      ...efficiency(group),
    };
  }).sort((a,b) => ((b.gmv ?? -1) - (a.gmv ?? -1)) || ((b.orders ?? -1) - (a.orders ?? -1)));
}

// Match the existing zero-threshold board rules. The scoped rankings are read-only.
// Candidate promotion and export remain tied to a single server-verified snapshot.
export function leaders(rows: Video[], metric: Metric) {
  return rows.filter(row => (row.views ?? 0) > 0 && row[metric] != null &&
    (metric !== "ctor" || (row.product_clicks ?? 0) > 0))
    .sort((a,b) => Number(b[metric]) - Number(a[metric]) || Number(b.views) - Number(a.views)
      || a.video_id.localeCompare(b.video_id))
    .slice(0, 50);
}

export function pendingPlans({plans,batches}:Overview) {
  const sent=new Set(batches.flatMap(b=>b.items).filter(a=>a.status==="confirmed_sent").map(a=>a.plan_id));
  return plans.filter(p=>(p.status==="draft"||p.status==="confirmed")&&!sent.has(p.id));
}

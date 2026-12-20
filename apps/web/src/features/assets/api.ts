import type { UsageScope } from "../video-tools/types";

export interface Catalog {
  product_catalog: Record<string, string>;
  category_catalog: Record<string, { category_cn: string; scope: "sku" | "common"; notes?: string }>;
  category_fallback_map: Record<string, string[]>;
}

export interface Group {
  product_code: string;
  total: number;
  categories: Record<string, number>;
}

export interface Classification {
  product_code: string;
  category_code: string | null;
}

export interface MediaRow extends Classification {
  id: string;
  version_id: string;
  project_id: string;
  name: string;
  size_bytes: number;
  duration_ms: number;
  scope: UsageScope;
  reference_url: string | null;
  sha256: string;
  dhash?: string | null;
  similar_asset_ids: string[];
}

export const scriptSources = { track_a: "混剪拆解", analysis: "参考分析", storyboard: "复刻分镜" } as const;
export type Source = keyof typeof scriptSources;
export interface ScriptRow {
  source: Source;
  run_id: string;
  research_item_id: string;
  asset_version_id: string;
  script_version_id: string | null;
  version: number | null;
  content: unknown[] | Record<string, unknown>;
}
export interface Scripts {
  total: number;
  items: ScriptRow[];
}

type Call = <T>(path: string, init?: RequestInit) => Promise<T>;
function body(method: string, data: unknown) {
  return { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) };
}
function filters(projectId: string, product?: string, category?: string) {
  const params = new URLSearchParams({ project_id: projectId });
  if (product) params.set("product_code", product);
  if (category && category !== "unclassified") params.set("category_code", category);
  return params.toString();
}

export function assetApi(call: Call) {
  const catalogPath = (id: string) => "/projects/" + encodeURIComponent(id) + "/asset-catalog";
  return {
    catalog: (id: string) => call<Catalog>(catalogPath(id)),
    summary: (id: string, product?: string, category?: string) =>
      call<Group[]>("/assets/summary?" + filters(id, product, category)),
    async media(id: string, product?: string, category?: string) {
      const rows = await call<MediaRow[]>("/assets?" + filters(id, product, category));
      // The summary uses a sentinel, but /assets accepts only real category codes.
      return category === "unclassified" ? rows.filter(row => row.category_code === null) : rows;
    },
    classify: (assetId: string, value: Classification) =>
      call<Classification>("/assets/" + encodeURIComponent(assetId) + "/classification", body("PATCH", value)),
    saveCatalog: (id: string, changes: Partial<Catalog>) =>
      call("/projects/" + encodeURIComponent(id), body("PATCH", { pack_config: changes })),
    importCsv: (id: string, csv: string) =>
      call<Catalog>(catalogPath(id) + "/import", body("POST", { category_map_csv: csv })),
    async upload(id: string, file: File, scope: UsageScope, classification: Classification, link?: string) {
      if (!/\.mp4$/i.test(file.name) || !file.size) throw Error("请选择非空 MP4 文件。");
      if (scope === "reference_only" && !link?.trim()) throw Error("请填写参考片来源链接。");
      const ticket = await call<{ id: string }>("/uploads", body("POST", {
        project_id: id, name: file.name, size_bytes: file.size, scope,
        reference_url: scope === "reference_only" ? link?.trim() : undefined, ...classification,
      }));
      const path = "/uploads/" + encodeURIComponent(ticket.id);
      await call<void>(path + "/content", { method: "PUT", body: file, headers: { "Content-Type": "video/mp4" } });
      return call<MediaRow>(path + "/complete", { method: "POST" });
    },
    scripts(id: string, source: Source | undefined, search: string, offset: number, limit: number) {
      const params = new URLSearchParams({ project_id: id, offset: String(offset), limit: String(limit) });
      if (source) params.set("source", source);
      if (search.trim()) params.set("search", search.trim());
      return call<Scripts>("/assets/scripts?" + params);
    },
  };
}

export function products(catalog: Catalog, groups: Group[]) {
  const counts = new Map(groups.map(group => [group.product_code, group.total]));
  const names = catalog.product_catalog;
  return Array.from(new Set(["common", ...Object.keys(names), ...counts.keys()]), code => ({
    value: code, count: counts.get(code) ?? 0,
    label: Object.hasOwn(names, code) ? names[code] : code === "common" ? "通用" : code,
  }));
}

export function categories(catalog: Catalog, groups: Group[]) {
  const codes = new Set([
    ...Object.keys(catalog.category_catalog), ...groups.flatMap(group => Object.keys(group.categories)),
    ...Object.keys(catalog.category_fallback_map), ...Object.values(catalog.category_fallback_map).flat(),
  ]);
  codes.delete("unclassified");
  return Array.from(codes, value => ({ value, label: catalog.category_catalog[value]?.category_cn || value }));
}

export function studioUrl(id: string, item: ScriptRow, analysisId?: string) {
  const params = new URLSearchParams({
    tab: item.source === "track_a" ? "mix" : "clone", projectId: id, source: item.source,
    runId: item.run_id, refAssetId: item.asset_version_id, researchItemId: item.research_item_id,
  });
  if (item.source === "analysis") params.set("analysisId", item.run_id);
  if (item.source === "storyboard") {
    if (!item.script_version_id || !analysisId) throw Error("分镜版本已变化，请刷新脚本库后重试。");
    params.set("scriptVersionId", item.script_version_id);
    params.set("analysisId", analysisId);
  }
  return "/studio?" + params;
}

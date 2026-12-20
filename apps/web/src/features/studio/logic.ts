import type { Catalog } from "../assets/api";
import type { Asset, Project } from "../video-tools/types";
import type { DecodeRun, DecodeSegment, LiveSession, Mix } from "../video-tools/live-host";

export type StudioTab = "mix" | "clone";
export type Synthesis = "voiceover_first" | "visual_first";
export type Match = "exact" | "fallback" | "missing";
export const matchLabel = { exact: "同类匹配", fallback: "替代兜底", missing: "缺料" };
// The preflight reason is historical evidence. Translate known keys for display only.
export function matchAdvice(reason: string, catalog: Catalog) {
  return reason.replace(/^(替代匹配\s*·\s*)([\w-]+)\s*\/\s*([A-Z][A-Z0-9_]*)$/,
    (_, label, product, category) => {
      const name = Object.hasOwn(catalog.product_catalog, product) ? catalog.product_catalog[product] :
        product === "common" ? "通用" : product;
      return label + name + " / " + (catalog.category_catalog[category]?.category_cn || category);
    });
}

export const voices = {
  reference_audio: "参考片原声", own_audio: "自有音频", ugc_bed: "自动底噪", muted: "静音",
};
export type Voice = keyof typeof voices;
export type Segment = DecodeRun["segments"][number] & { match_source?: Match | null };
export type Preflight = Omit<DecodeRun,"segments"> & {
  product_code: string | null; synthesis_mode: Synthesis; segments: Segment[];
};
export type Draft = {
  synthesis_mode: Synthesis; asset_version_id: string; segments: DecodeSegment[]; duration_ms: number;
};
export type Batch = {request_id: string; requested: number; generated: number; mixes: Mix[]; reason: string | null};

export function references(project: Pick<Project,"id"|"assets">) {
  return project.assets.filter(a => a.projectId === project.id && a.scope === "reference_only" && a.referenceUrl);
}

export function locate(asset: Asset, input: string) {
  const normalized = input.trim().toLowerCase();
  const name = normalized.split(/[\\/]/).filter(Boolean).at(-1);
  return !normalized || [asset.id, asset.versionId, asset.referenceUrl].some(v => v?.toLowerCase().includes(normalized))
    || !!name && asset.name.toLowerCase().includes(name);
}

export function referenceLink(value: string) {
  try {
    const url = new URL(value);
    return ["http:", "https:"].includes(url.protocol) && !url.username && !url.password;
  } catch { return false; }
}

// Local uploads have no public source. Use an opaque, non-resolving provenance URI
// for the required HttpUrl field, never a user's filesystem path or a live origin.
export function localSource() {
  return "https://local.invalid/reference/" + crypto.randomUUID();
}

export function draftInput(mode: Synthesis, category: string, text: string) {
  const content = text.trim();
  return {
    synthesis_mode: mode, category_code: category,
    ...(mode === "visual_first" || !content ? {} : /^[\[{]/.test(content) ?
      { sentences_json: content } : { srt: content }),
  };
}

// Do not submit server-owned match details or inventory on a new stock check.
export function segmentInput(row: DecodeSegment): DecodeSegment {
  const { start_ms, text, role, category_code, visual, technique, evidence, why_effective } = row;
  return { start_ms, text, role, category_code, visual, technique, evidence, why_effective };
}

export function segmentIssue(rows: DecodeSegment[], duration: number) {
  if (!rows.length || rows.length > 60) return "需要 1–60 个片段。";
  for (const [i,row] of rows.entries()) {
    const end = rows[i+1]?.start_ms ?? duration;
    if (!row.text.trim() || !row.category_code) return "请补齐第 " + (i+1) + " 段的内容和分类。";
    if ((i === 0 && row.start_ms !== 0) || Math.round(row.start_ms * .03) >= Math.round(end * .03)) {
      return "第 " + (i+1) + " 段不足一帧，请调整起点。";
    }
  }
}

export function batchInput(run: Pick<Preflight,"synthesis_mode"|"product_code">, count: number,
  source: Voice, version: string, rights: string) {
  if (!Number.isInteger(count) || count < 1 || count > 10) throw new Error("混剪条数为 1–10 条。");
  if (source === "own_audio" && (!version || !rights.trim())) throw new Error("请选择音源并填写授权依据。");
  return { count, synthesis_mode: run.synthesis_mode, product_code: run.product_code,
    voice_source: source,
    ...(source === "own_audio" ? { audio_version_id: version, audio_rights: rights.trim() } : {}) };
}

export function post<T>(session: Pick<LiveSession,"call">, path: string, input: unknown) {
  return session.call<T>(path, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(input),
    signal: AbortSignal.timeout(120000),
  });
}

export function studioPath(projectId: string, tab: StudioTab, refAssetId?: string) {
  return "/studio?" + new URLSearchParams({ projectId, tab, ...(refAssetId ? { refAssetId } : {}) });
}

export function routeId(value: string | null) {
  if (value && !/^[a-zA-Z0-9_-]{1,100}$/.test(value)) throw new Error("制作链接无效。请从项目内重新选择。");
  return value ?? undefined;
}

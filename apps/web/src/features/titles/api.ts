export const families = ["反差否定", "体验赞叹", "自述故事", "促销行动", "人群场景", "直述描述"];
export const familyOptions = families.map(value => ({ value, label: value + "型" }));

// Only relabel the legacy pipeline prefixes in system-generated labels and evidence.
export function assetLabel(value: string) {
  return value.replace(/^(历史交付 · )?[AB] 线 · /, "$1")
    .replace(/^A 线(?=第|配片)/, "混剪").replace(/^B 线(?=分镜)/, "复刻");
}

export interface Point {
  kind: string;
  text: string;
  source: string;
  quote: string;
  slot: number;
  asset_version_id: string;
}

interface Trace {
  engine: string;
  template_id: string;
  template: string;
  template_version: string;
  point: Point;
  batch_id: string;
  source_version: string;
  rank: number;
}

export type Mode = "generate" | "supplement" | "regenerate";

interface GenerateRequest {
  request_key: string;
  mode: Mode;
  output_version_ids: string[];
  product_id?: string;
  family?: string;
}

export interface GenerationReport {
  batch_id: string;
  replayed: boolean;
  results: {
    output_version_id: string;
    added: number;
    archived: number;
    reason: string;
  }[];
}

export interface Output {
  historical: boolean;
  output_version_id: string;
  line: "A" | "B";
  label: string;
  evidence: string[];
  points: Point[];
}

type Source = { id: string; batch_id: string };
export interface Reference extends Source {
  title_id: string;
  original_family: string;
  title: string;
  hook_family: string;
  category: string;
  views: number | null;
  ctr: number | null;
  gmv: number | null;
  orders: number | null;
  likes: number | null;
  shares: number | null;
  comments: number | null;
  completion_rate: number | null;
  source_video_id: string;
  post_date: string;
  hashtags: string[];
  creator: string;
  product_id: string;
}

interface Draft {
  title: string;
  hashtags: string[];
  hook_family: string;
  note: string;
  output_version_id: string;
  previous_id: string | null;
}

export interface Candidate extends Draft {
  id: string;
  source: "manual" | "match" | "import" | "generated" | "ai";
  generation: Trace | null;
  version: number;
  status: "active" | "selected" | "archived" | "superseded";
  reference: Reference | null;
  reason: string;
  evidence: string;
  blockers: string[];
  warnings: string[];
  created_at: string;
  batch_id: string | null;
  edit_id: string;
  title_id: string;
  uses: number;
}

export interface Library {
  outputs: Output[];
  products: string[];
  stats: Record<"history" | "patterns" | "tags" | "pairs" | "distinct", number>;
  candidates: Candidate[];
  patterns: (Source & {
    pattern_id: string; hook_family: string; template: string; example_title: string;
    count: number | null; avg_gmv: number | null; note: string;
  })[];
  tags: (Source & { tag: string; category_code: string; note: string })[];
}

export interface HistoryPage { total: number; items: Reference[] }
export type Kind = "history" | "patterns" | "tags" | "candidates";
export type Decision = "select" | "unselect" | "archive";
export type Direction = "natural" | "scene" | "contrast" | "story";

export interface RewriteRun {
  id: string;
  request_id: string;
  status: "queued" | "running" | "waiting_review" | "failed" | "needs_reconciliation"
    | "confirmed" | "discarded" | "edited" | "superseded";
  direction: Direction;
  text: string | null;
  issues: string[];
  warnings: string[];
  error: string | null;
  model: string;
  created_at: string;
  charge_id: string | null;
  result_candidate_id: string | null;
  stale: boolean;
}

export interface RewritePage {
  configured: boolean;
  provider: string;
  model: string;
  reserve_cents: number;
  digest: string;
  context: { title: string; tags: string[]; product: string; evidence: string[]; forbidden: string[] };
  budget: { available_cents: number; pending_count: number; pending_by_kind: Record<string, number> };
  blockers: string[];
  runs: RewriteRun[];
}

interface ImportData {
  kind: Kind;
  content: string;
  output_version_id?: string;
  edit_id?: string;
  reference_batch_id?: string;
}

type Call = <T>(path: string, init?: RequestInit, csv?: boolean) => Promise<T>;

export function titleApi(projectId: string, call: Call) {
  const base = "/projects/" + projectId + "/titles";
  const rewrites = (id: string) => "/candidates/" + id + "/rewrites";
  const post = <T>(path: string, body: object) => call<T>(base + path, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  return {
    load: (signal?: AbortSignal) => call<Library>(base, { signal }),
    history: (query: URLSearchParams, signal: AbortSignal) =>
      call<HistoryPage>(base + "/history?" + query, { signal }),
    importCsv: (data: ImportData) =>
      post<{ batch_id: string; imported: number; skipped: number }>("/import", data),
    classify: (id: string, hook_family: string) =>
      post<Reference>("/history/" + id + "/family", { hook_family }),
    match: (output_version_id: string, product_id: string, family?: string) =>
      post<{ added: number }>("/match", { output_version_id, product_id, family }),
    generate: (data: GenerateRequest) => post<GenerationReport>("/generate", data),
    rewrites: (id: string, signal: AbortSignal) => call<RewritePage>(base + rewrites(id), { signal }),
    startRewrite: (id: string, request_id: string, direction: Direction, quote: RewritePage) =>
      post<RewriteRun>(rewrites(id), {
        request_id, direction, confirmed: true, digest: quote.digest, provider: quote.provider,
        model: quote.model, reserve_cents: quote.reserve_cents,
      }),
    reviewRewrite: (id: string, runId: string, action: "accept" | "discard", was_selected: boolean) =>
      post<RewriteRun>(rewrites(id) + "/" + runId + "/decision", { action, was_selected, confirmed: true }),
    save: (data: Draft & { reference_id: string | null; was_selected: boolean; rewrite_id?: string }) =>
      post<Candidate>("/candidates", data),
    decide: (id: string, action: Decision, previous_selected_id: string | null, confirmed_product_id?: string) =>
      post<Candidate>("/candidates/" + id + "/decision", { action, previous_selected_id, confirmed_product_id }),
    exportCsv: (output_version_id: string) =>
      call<Blob>(base + "/export?" + new URLSearchParams({ output_version_id }), {}, true),
  };
}

export type TitleApi = ReturnType<typeof titleApi>;

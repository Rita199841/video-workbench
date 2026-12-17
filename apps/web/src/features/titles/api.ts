export interface Output {
  output_version_id: string;
  line: "A" | "B";
  label: string;
  evidence: string[];
}

type Source = { id: string; batch_id: string };
export interface Reference extends Source {
  title_id: string;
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
  source: "manual" | "match" | "import";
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
  const post = <T>(path: string, body: object) => call<T>(base + path, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  return {
    load: (signal?: AbortSignal) => call<Library>(base, { signal }),
    history: (query: URLSearchParams, signal: AbortSignal) =>
      call<HistoryPage>(base + "/history?" + query, { signal }),
    importCsv: (data: ImportData) =>
      post<{ batch_id: string; imported: number; skipped: number }>("/import", data),
    match: (output_version_id: string, product_id: string) =>
      post<{ added: number }>("/match", { output_version_id, product_id }),
    save: (data: Draft & { reference_id: string | null; was_selected: boolean }) => post<Candidate>("/candidates", data),
    decide: (id: string, action: Decision, previous_selected_id: string | null, confirmed_product_id?: string) =>
      post<Candidate>("/candidates/" + id + "/decision", { action, previous_selected_id, confirmed_product_id }),
    exportCsv: (output_version_id: string) =>
      call<Blob>(base + "/export?" + new URLSearchParams({ output_version_id }), {}, true),
  };
}

export type TitleApi = ReturnType<typeof titleApi>;

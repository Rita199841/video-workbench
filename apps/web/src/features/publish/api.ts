interface Media {
  candidate_id: string;
  output_version_id: string;
  line: "A" | "B";
  label: string;
  title: string;
  hashtags: string[];
  video_sha256: string;
  video_size: number;
  version: number;
  blockers: string[];
}

export type Source = Media;
export interface Plan extends Media {
  id: string;
  root_id: string;
  previous_id: string | null;
  account: string;
  product_url: string;
  scheduled_at: string;
  caption_sha256: string;
  digest: string;
  status: "draft" | "confirmed" | "superseded" | "stale";
  created_at: string;
  confirmed_at: string | null;
}

type Draft = Pick<Plan, "candidate_id" | "previous_id" | "account" | "title" | "hashtags" | "product_url" | "scheduled_at">;
export type Outcome = "success" | "failed" | "timeout";
export type Resolution = "confirmed_sent" | "retry_allowed";
export interface Attempt {
  attempt_id: string;
  plan_id: string;
  account: string;
  row: number;
  video_sha256: string;
  caption_sha256: string;
  status: "exported" | "simulated" | "failed" | "needs_review" | Resolution;
  receipts: { id: string; outcome: Outcome | Resolution; created_at: string; reason: string }[];
}

export interface Batch {
  id: string;
  created_at: string;
  items: Attempt[];
}

export interface Overview {
  sources: Source[];
  plans: Plan[];
  batches: Batch[];
}

type Call = <T>(path: string, init?: RequestInit, file?: "zip" | "mp4") => Promise<T>;

export function publishApi(projectId: string, call: Call) {
  const base = "/projects/" + projectId + "/publishing";
  const post = <T>(path: string, request_id: string, body: object) => call<T>(base + path, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...body, request_id }),
  });
  return {
    load: (signal: AbortSignal) => call<Overview>(base, { signal }),
    write: (key: string, data: Draft) => post<Plan>("/plans", key, data),
    confirm: (key: string, plan: Plan) => post<Plan>("/plans/" + plan.id + "/confirm", key, {
      digest: plan.digest, checks: { video: true, account: true, copy: true, tags: true, product: true, schedule: true },
    }),
    video: async (plan: Plan, signal: AbortSignal) => {
      const blob = await call<Blob>(base + "/plans/" + plan.id + "/video", { signal }, "mp4");
      if (!crypto.subtle) throw new Error("请使用 HTTPS 或 localhost 校验成片。");
      if (!blob.size || blob.size !== plan.video_size) throw new Error("视频大小不一致，请返回成片审核。");
      const digest = await crypto.subtle.digest("SHA-256", await blob.arrayBuffer());
      const sha = Array.from(new Uint8Array(digest), n => n.toString(16).padStart(2, "0")).join("");
      if (sha !== plan.video_sha256) throw new Error("成片摘要不一致，请返回成片审核。");
      return blob;
    },
    pack: (key: string, plan_ids: string[]) => post<Batch>("/exports", key, { plan_ids }),
    download: async (batch: Batch) => {
      const blob = await call<Blob>(base + "/exports/" + batch.id + "/download", {}, "zip");
      if (!blob.size) throw new Error("交接包为空。");
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = "DraftPilot-" + batch.id + ".zip";
      link.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 30000);
    },
    resolve: (key: string, item: Attempt, outcome: Resolution, reason: string) =>
      post<Attempt>("/attempts/" + item.attempt_id + "/resolve", key, { outcome, reason }),
    simulate: (key: string, item: Attempt, outcome: Outcome) =>
      post<Attempt>("/attempts/" + item.attempt_id + "/receipts", key, {
        plan_id: item.plan_id, video_sha256: item.video_sha256, caption_sha256: item.caption_sha256, outcome,
      }),
  };
}

export type PublishApi = ReturnType<typeof publishApi>;

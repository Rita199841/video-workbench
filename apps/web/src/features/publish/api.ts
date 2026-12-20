import { blobSHA256, saveZip } from "../video-tools/asset-video";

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
  device_key?: string | null;
  channel_name?: string | null;
  platform?: string | null;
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
  status: "exported" | "simulated" | "failed" | "needs_review" | Resolution | "push_queued" | "pushing" | "draft_saved";
  delivery_channel: "offline_zip" | "draftpilot";
  device_key: string | null;
  published_url: string | null;
  platform_video_id: string | null;
  published_at: string | null;
  job_id: string | null;
  job_status: string | null;
  expected_duration: number | null;
  actual_duration: number | null;
  has_screenshot: boolean;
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

export interface Device {
  key: string;
  label: string;
  project: string;
  online: boolean | null;
  account_handle?: string | null;
  channel_name?: string | null;
  platform?: string | null;
}

export interface BatchSchedule {
  device_key: string;
  output_version_ids: string[];
  candidate_ids: string[];
  product_url: string;
  interval_minutes: number;
  scheduled_at: string;
}
export interface Board {
  dates: string[];
  accounts: string[];
  days: { date_local: string; count: number; quota: number; gap: number }[];
  entries: { plan: Plan; date_local: string; attempt: Attempt | null; conflicts: string[] }[];
  unscheduled: Source[];
}
export interface Proof { published_url?: string; platform_video_id?: string; note?: string }

type Call = <T>(path: string, init?: RequestInit, file?: "zip" | "mp4" | "screenshot") => Promise<T>;

export function publishApi(projectId: string, call: Call) {
  const base = "/projects/" + projectId + "/publishing";
  const post = <T>(path: string, request_id: string, body: object) => call<T>(base + path, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...body, request_id }),
  });
  return {
    load: (signal: AbortSignal) => call<Overview>(base, { signal }),
    board: (start: string, days: number, signal: AbortSignal) =>
      call<Board>(base+"/schedule?"+new URLSearchParams({start, days:String(days)}), {signal}),
    devices: (probe: boolean, signal?: AbortSignal) => call<Device[]>(base+"/devices?probe="+probe, {signal}),
    schedule: (request_id: string, data: BatchSchedule) => call<Plan[]>("/publish/plans/batch", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...data, project_id: projectId, request_id }),
    }),
    push: (key: string, device_key: string, plan_ids: string[]) =>
      post<Batch>("/draftpilot/push",key,{device_key,plan_ids}),
    published: (key: string, id: string, proof: Proof) =>
      post<Attempt>("/attempts/"+id+"/confirm-published",key,proof),
    screenshot: (id: string, signal: AbortSignal) =>
      call<Blob>(base+"/attempts/"+id+"/screenshot",{signal},"screenshot"),
    write: (key: string, data: Draft) => post<Plan>("/plans", key, data),
    confirm: (key: string, plan: Plan) => post<Plan>("/plans/" + plan.id + "/confirm", key, {
      digest: plan.digest, checks: { video: true, account: true, copy: true, tags: true, product: true, schedule: true },
    }),
    video: async (plan: Plan, signal: AbortSignal) => {
      const blob = await call<Blob>(base + "/plans/" + plan.id + "/video", { signal }, "mp4");
      if (!crypto.subtle) throw new Error("请使用 HTTPS 或 localhost 校验成片。");
      if (!blob.size || blob.size !== plan.video_size) throw new Error("视频大小不一致，请返回成片审核。");
      const sha = await blobSHA256(blob);
      if (sha !== plan.video_sha256) throw new Error("成片摘要不一致，请返回成片审核。");
      return blob;
    },
    pack: (key: string, plan_ids: string[]) => post<Batch>("/exports", key, { plan_ids }),
    download: (batch: Batch, preferDisk = true) => saveZip(
      "DraftPilot-" + batch.id + ".zip",
      () => call<Response>(base + "/exports/" + batch.id + "/download", {}, "zip"),
      preferDisk,
    ),
    resolve: (key: string, item: Attempt, outcome: Resolution, reason: string) =>
      post<Attempt>("/attempts/" + item.attempt_id + "/resolve", key, { outcome, reason }),
    simulate: (key: string, item: Attempt, outcome: Outcome) =>
      post<Attempt>("/attempts/" + item.attempt_id + "/receipts", key, {
        plan_id: item.plan_id, video_sha256: item.video_sha256, caption_sha256: item.caption_sha256, outcome,
      }),
  };
}

export type PublishApi = ReturnType<typeof publishApi>;

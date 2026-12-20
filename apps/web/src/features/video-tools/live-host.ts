import { analyticsApi } from "../workbench/analytics";
import { agentApi } from "../workbench/agent";
import type { StudioStory, TrackBSubmission, Validation } from "../track-b/slots";
import { sourceInput, workbenchApi } from "../workbench/api";
import { titleApi } from "../titles/api";
import { publishApi } from "../publish/api";
import { blobSHA256, fetchAssetVideo, saveZip } from "./asset-video";
import type { Asset, Product, Project, ProjectInput, UsageScope, VideoToolsHost, WorkspaceData } from "./types";

interface ProjectRow extends ProjectInput {
  id: string;
  role: Project["role"];
}

interface AssetRow {
  dhash?: string | null;
  similar_asset_ids?: string[];
  sha256: string;
  id: string;
  project_id: string;
  version_id: string;
  name: string;
  duration_ms: number;
  reference_url: string | null;
  scope: UsageScope;
}

export interface Source {
  metrics_json?: import("../workbench/sorftime").Observation | null;
  evidence_id?: string | null;
  id: string;
  project_id: string;
  source_url: string;
  source_type: "manual_url" | "viral_pool";
  source_key: string;
  asset_version_id: string | null;
  status: "waiting_input" | "ready_for_annotation";
}

export interface DecodeSegment {
  start_ms: number;
  text: string;
  role: "钩子" | "铺垫" | "背书" | "对比" | "使用" | "CTA";
  category_code: string;
  visual: string;
  technique: string;
  evidence: "视觉" | "台词" | "数据";
  why_effective: string;
}

export interface DecodeDraft {
  segments: DecodeSegment[];
  inventory: { asset_version_id: string; category_code: string }[];
}

export interface DecodeRun {
  id: string;
  version: number;
  previous_a_run_id: string | null;
  item_id: string;
  asset_version_id: string;
  created_at: string;
  code: 0 | 3;
  segments: (DecodeSegment & {
    slot: number;
    end_ms: number;
    need_ms: number;
    longest_ms: number;
    candidates: number;
    mix_ok: boolean;
    reason: string;
    substitute: string | null;
  })[];
  inventory: DecodeDraft["inventory"];
  route: "A" | "B" | null;
}

export interface MixRequest {
  request_key: string;
  previous_mix_id: string | null;
  shots: { slot: number; asset_version_id: string; start_ms: number }[];
  audio_version_id: string | null;
  audio_rights: string | null;
  confirmed: true;
}

export interface Mix extends Pick<RenderRun, "id" | "project_id" | "status" | "error" | "created_at" |
  "output_version_id" | "frame_count" | "mp4_size" | "mp4_sha256"> {
  run_id: string;
  version: number;
  review_decision: "approved" | "changes_requested" | null;
  parent_mix_id: string | null;
  shots: (MixRequest["shots"][number] & { frames: number; category_code: string })[];
  actual_frames: number[];
  generated_bed?: boolean;
  audio_version_id: string | null;
  audio_rights: string | null;
}

interface MixSelection {
  selected_output_version_id: string | null;
  selected_version: number | null;
}

export type MixChecks = Record<"opening" | "product" | "semantics" | "text" | "continuity" | "audio" | "overall", true>;

export interface MixEvent extends Omit<ReviewEvent, "carried_from_id"> {
  source_version: number;
  end_ms: number | null;
  checks: MixChecks | null;
}

export interface MixSheet extends MixSelection {
  mix: Mix;
  events: MixEvent[];
  parent_events: MixEvent[];
  parent_version: number | null;
  child_mix_id: string | null;
  read_only: boolean;
  technical_ok: boolean;
  warnings: string[];
}

export type MixReviewInput = { request_key: string; output_version_id: string; message: string } & (
  | { action: "comment"; at_ms: number; end_ms: number; severity: Severity }
  | { action: "approved"; checks: MixChecks; reviewed_comment_ids: string[];
      exception_reason?: string; exception_comment_ids?: string[] }
  | { action: "changes_requested" }
);

export interface MixPage extends MixSelection {
  segments: { slot: number; frames: number; candidates: string[]; category_code: string }[];
  items: Mix[];
  latest_id: string | null;
  has_more: boolean;
  can_start: boolean;
  blocked_reason: string | null;
}

export interface Observation {
  start_ms: number;
  end_ms: number;
  observation: string;
  hypothesis?: string | null;
  uncertain: boolean;
}

export interface Evidence {
  id: string;
  item_id: string;
  asset_version_id: string;
  actor_id: string;
  created_at: string;
  version: number;
  segments: Observation[];
}

export interface ChargeInput {
  event_key: string;
  tool: string;
  evidence: string;
  amount_cents: number | null;
}

export interface Charge extends ChargeInput {
  id: string;
  reported_cents: number | null;
  revision: number;
  billing_status: "confirmed" | "pending" | "estimated";
  run_kind: string | null;
}

export interface Balance {
  limit_cents: number;
  available_cents: number;
  confirmed_cents: number;
  estimated_cents: number;
  pending_by_kind: Record<string, number>;
  reserved_cents: number;
  pending_count: number;
}

export interface AnalysisShot {
  start_ms: number;
  end_ms: number;
  visual: string;
  dialogue: string;
  subtitle: string;
  transition: string;
  audio: string;
  rhythm: string;
  purpose: string;
  hypothesis: string;
  uncertain: boolean;
}

export interface AnalysisReport {
  hook: string;
  summary: string;
  adaptation: string;
  shots: AnalysisShot[];
}

export interface AnalysisRun {
  id: string;
  actor_id: string;
  request_key: string;
  confirmed_by: string | null;
  item_id: string;
  asset_version_id: string;
  status: "queued" | "running" | "waiting_review" | "confirmed" | "failed" | "needs_reconciliation";
  provider: string;
  model: string;
  reserve_cents: number;
  charge_id: string | null;
  usage: Record<string, unknown>;
  report: AnalysisReport | null;
  confirmed_report: AnalysisReport | null;
  error: string | null;
  created_at: string;
  confirmed_at: string | null;
}

export interface AnalysisPage {
  configured: boolean;
  provider: string;
  model: string;
  reserve_cents: number;
  budget: Balance;
  runs: AnalysisRun[];
}

export interface StoryBrief {
  product: Product;
  claims: string[];
  forbidden: string[];
  audience: string;
  language: string;
  duration_sec: number;
  aspect_ratio: "9:16";
  content_format: "demo" | "ugc" | "talking_head";
}

export interface StoryShot {
  mode: "real_clip";
  reference_shot: number;
  duration_ms: number;
  purpose: string;
  visual: string;
  voiceover: string;
  subtitle: string;
  asset_version_id: string;
  claims: string[];
  acceptance_notes: string;
}

export interface StoryVersion {
  id: string;
  run_id: string;
  version: number;
  actor_id: string;
  created_at: string;
  shots: StoryShot[];
  issues: string[];
}

export interface StoryRun extends Omit<AnalysisRun, "item_id" | "asset_version_id" | "report" | "confirmed_report"> {
  project_id: string;
  analysis_id: string;
  brief: StoryBrief;
  asset_version_ids: string[];
  latest: StoryVersion | null;
}

export interface StoryPage extends Omit<AnalysisPage, "runs"> {
  runs: StoryRun[];
}

export interface WordCue {
  text: string;
  shot_number: number;
  start_ms: number;
  end_ms: number;
}

interface Stem {
  sha256: string;
  evidence: string;
}

export interface Soundtrack {
  narration: Stem;
  score: Stem;
  words: WordCue[];
  rights_confirmed: true;
}

export interface RenderRun {
  audio_mode: "silent" | "voiced";
  word_count: number;
  id: string;
  project_id: string;
  storyboard_id: string;
  script_version_id: string;
  root_delivery_task_id: string;
  parent_render_id: string | null;
  delivery_version: number;
  review_status: "waiting_review" | "approved" | "changes_requested" | null;
  selected_output_version_id: string | null;
  request_key: string;
  actor_id: string;
  created_at: string;
  status: "queued" | "running" | "waiting_review" | "failed";
  error: string | null;
  output_version_id: string | null;
  duration_ms: number;
  frame_count: number;
  mp4_sha256: string | null;
  mp4_size: number | null;
  elapsed_ms: number | null;
  finished_at: string | null;
}

export interface RenderPage {
  enabled: boolean;
  runs: RenderRun[];
}

export type Severity = "note" | "change" | "blocker";

export interface ReviewEvent {
  carried_from_id: string | null;
  id: string;
  actor_id: string;
  request_key: string;
  output_version_id: string;
  action: "comment" | "changes_requested" | "approved";
  message: string;
  at_ms: number | null;
  shot_number: number | null;
  severity: Severity | null;
  exception_reason: string | null;
  created_at: string;
}

export type CaptionStyle = {x:number; y:number; font_size:number};
export interface TimelinePlan {
  shots: {duration_ms:number; subtitle:string; caption_style?:CaptionStyle|null}[];
  asset_version_id:string;
  picture:string|null;
}
export interface RenderEdit {
  id:string;
  render_id:string;
  output_version_id:string;
  comment_id:string;
  status:"queued"|"running"|"ready"|"failed";
  payload:TimelinePlan;
  created_at:string;
  sample:{sha256:string; size:number; summary:string}|null;
}

export interface RenderReview {
  render: RenderRun;
  shots: {
    number: number;
    start_ms: number;
    end_ms: number;
    duration_ms:number;
    caption_style:CaptionStyle|null;
    picture_id:string|null;
    picture_sha256:string|null;
    subtitle: string;
    voiceover: string;
    asset_version_id: string;
  }[];
  events: ReviewEvent[];
  child_render_id: string | null;
}

export type ReviewInput = { request_key: string; output_version_id: string; message: string } & (
  | { action: "comment"; at_ms: number; severity: Severity }
  | { action: "approved" | "changes_requested"; exception_reason?: string; exception_comment_ids?: string[] }
);

export interface RevisionInput {
  soundtrack?: Soundtrack;
  request_key: string;
  output_version_id: string;
  comment_id: string;
  subtitle: string;
  asset_version_id: string;
  confirmed: true;
}

const renderFiles = {
  video: { type: "video/mp4" },
  project: { type: "application/zip" },
  svml: { type: "application/octet-stream" },
};
export type RenderFile = keyof typeof renderFiles;

type LiveAsset = Asset & { sha256?: string };

export function sameSource(a: LiveAsset, b?: LiveAsset) {
  return !!a.sha256 && a.sha256 === b?.sha256;
}

function asset(row: AssetRow): LiveAsset {
  return {
    dhash: row.dhash, similarAssetIds: row.similar_asset_ids,
    id: row.id, projectId: row.project_id, versionId: row.version_id, sha256: row.sha256,
    name: row.name, referenceUrl: row.reference_url ?? undefined,
    scope: row.scope, durationSec: row.duration_ms / 1000,
  };
}

function json(method: string, value: unknown): RequestInit {
  return { method, body: JSON.stringify(value), headers: { "Content-Type": "application/json" } };
}

type FileResponse = boolean | "mp4" | "zip" | "screenshot";

async function request<T>(origin: string, path: string, init?: RequestInit, file: FileResponse = false): Promise<T> {
  const response = await fetch(origin + "/api/v1" + path, {
    ...init, cache: "no-store", redirect: "error", credentials: "omit",
  });
  if (!response.ok) {
    const detail = (await response.json().catch(() => null))?.detail;
    if (Array.isArray(detail)) {
      throw new Error(detail.slice(0, 3).map(issue => (issue.loc ?? []).slice(1).join(".") + " " + issue.msg).join(" · "));
    }
    throw new Error(typeof detail === "string" ? detail : "请求未完成，请检查输入或重新登录。");
  }
  if (file === "screenshot") {
    const mime = response.headers.get("Content-Type")?.split(";")[0];
    if (mime !== "image/png" && mime !== "image/jpeg") throw Error("报错截图格式无效。");
    return await response.blob() as T;
  }
  if (file) {
    const expected = file === true ? "text/csv" : file === "mp4" ? "video/mp4" : "application/zip";
    if (response.headers.get("Content-Type")?.split(";")[0] !== expected) {
      throw new Error("返回的文件格式异常，请刷新后重试。");
    }
    if (file === "zip") return response as T;
    return await response.blob() as T;
  }
  return response.status === 204 ? undefined as T : response.json();
}

async function unavailable(): Promise<never> {
  throw new Error("制作和返修尚未开放。");
}

export async function login(origin: string, username: string, password: string) {
  const { access_token } = await request<{ access_token: string }>(
    origin, "/auth/login", json("POST", { username, password }),
  );
  return fromToken(origin, username, access_token);
}

export async function enterDemo(origin: string, role: "admin" | "viewer", signal: AbortSignal) {
  if (origin !== "http://127.0.0.1:8010" || location.origin !== "http://127.0.0.1:3010") throw Error("仅限本机演示。");
  const result = await request<{ access_token: string }>(origin, "/demo/enter",
    { ...json("POST", { role }), signal });
  return fromToken(origin, "demo_" + role, result.access_token);
}

function fromToken(origin: string, username: string, access_token: string) {
  // The token lives only in the root layout. Never pass it through the URL or storage.
  const call = <T>(path: string, init?: RequestInit, file: FileResponse = false) => request<T>(origin, path, {
    ...init, headers: { ...init?.headers, Authorization: "Bearer " + access_token },
  }, file);

  async function renderFile(run: RenderRun | Mix, file: RenderFile, signal: AbortSignal): Promise<Blob> {
    if (!/^[a-zA-Z0-9_-]+$/.test(run.id) || run.status !== "waiting_review" || !run.output_version_id) {
      throw new Error("审核片尚未就绪。");
    }
    const { type } = renderFiles[file];
    const localMix = "run_id" in run;
    if (localMix && file !== "video") throw new Error("本地混剪仅支持 MP4 预览。");
    const max = file === "video" ? (run.mp4_size ?? 0) : file === "svml" ? 1024 ** 2 : Number.MAX_SAFE_INTEGER;
    const path = localMix ? "/track-a/mixes/" : "/renders/";
    const response = await fetch(origin + "/api/v1" + path + run.id + "/" + file, {
      cache: "no-store", credentials: "omit", redirect: "error", referrerPolicy: "no-referrer",
      headers: { Authorization: "Bearer " + access_token }, signal,
    });
    if (response.status === 409) {
      const detail = (await response.json().catch(() => null))?.detail;
      throw new Error(detail === "成片尚未就绪。" ? "成片尚未就绪，请刷新任务。" :
        "文件缺失或未通过校验，请联系管理员检查成片存储。");
    }
    if (response.status !== 200 || response.headers.get("Content-Type")?.split(";")[0] !== type ||
        Number(response.headers.get("Content-Length")) > max) {
      throw new Error("文件不可读取，请检查项目权限或重新登录。");
    }
    const blob = await response.blob();
    const mismatch = "文件校验未通过，请刷新制作记录。";
    if (!blob.size || blob.size > max) throw new Error(mismatch);
    if (file === "video") {
      if (blob.size !== run.mp4_size) throw new Error(mismatch);
      if (!globalThis.crypto?.subtle) throw new Error("请使用 HTTPS 或 localhost 校验审核片。");
      const sha = await blobSHA256(blob);
      if (sha !== run.mp4_sha256) throw new Error(mismatch);
    }
    return blob;
  }

  async function upload(projectId: string, file: File, scope: UsageScope, url?: string) {
    if (!/\.mp4$/i.test(file.name) || !file.size) {
      throw new Error("请选择非空 MP4 文件。");
    }
    const ticket = await call<{ id: string }>("/uploads", json("POST", {
      project_id: projectId, name: file.name, size_bytes: file.size, scope, reference_url: url,
    }));
    const path = "/uploads/" + ticket.id;
    await call<void>(path + "/content", {
      method: "PUT", body: file, headers: { "Content-Type": "video/mp4" },
    });
    return asset(await call<AssetRow>(path + "/complete", { method: "POST" }));
  }

  const summary = (id: string) => call<Balance>("/projects/" + id + "/cost-summary");
  async function project(row: ProjectRow): Promise<Project> {

    const [budget, rows] = await Promise.all([
      summary(row.id), call<AssetRow[]>("/assets?project_id=" + row.id),
    ]);
    return {
      ...row, product: row.product, scriptVersionId: "",
      availableCents: budget.available_cents, assets: rows.map(asset),
    };
  }

  const host: VideoToolsHost = {
    async load(): Promise<WorkspaceData> {
      const rows = await call<ProjectRow[]>("/projects");
      return { projects: await Promise.all(rows.map(project)), runs: [] };
    },
    async createProject(data) {
      return project(await call<ProjectRow>("/projects", json("POST", data)));
    },
    bindReference: (projectId, url, file) => upload(projectId, file, "reference_only", url),
    submit: unavailable, review: unavailable, revise: unavailable, getBundle: unavailable,
  };

  return {
    host, summary, username, call,
    agent: (id: string) => agentApi(id, call),
    analytics: (id: string) => analyticsApi(id, call),
    workbench: (id: string) => workbenchApi(id, call),
    updateProject: (id: string, data: Partial<ProjectInput>) =>
      call<ProjectRow>("/projects/" + id, json("PATCH", data)),
    handoff: (id: string) =>
      call<DecodeRun | null>("/research-items/" + id + "/track-a/handoff"),
    waitingSources: (id: string, offset: number, limit: number) =>
      call<Source[]>("/projects/" + id + "/research-items?waiting_only=true&offset=" + offset + "&limit=" + limit),
    boundSource: async (id: string, version: string) => {
      const [row] = await call<Source[]>("/projects/" + id + "/research-items?asset_version_id=" + version);
      if (!row) throw new Error("该参考尚未登记，请联系项目编辑。");
      return row;
    },
    registerSource: (id: string, url: string, versionId?: string, sourceType: Source["source_type"] = "manual_url") =>
      call<Source>("/projects/" + id + "/research-items",
        json("POST", sourceInput(url, sourceType, versionId))),
    versions: (id: string, before?: number) =>
      call<Evidence[]>("/research-items/" + id + "/versions" + (before ? "?before_version=" + before : "")),
    saveEvidence: (id: string, previous: number, key: string, segments: Observation[]) =>
      call<Evidence>("/research-items/" + id + "/versions", json("POST", {
        previous_version: previous, request_key: key, segments,
      })),
    latestDecode: (item: string) => call<DecodeRun | null>("/research-items/" + item + "/track-a"),
    decodeVersion: (item: string, run: string) =>
      call<DecodeRun>("/research-items/" + item + "/track-a/" + run),
    checkDecode: (item: string, version: string, previous: string | null, key: string, draft: DecodeDraft) =>
      call<DecodeRun>("/research-items/" + item + "/track-a", json("POST", {
        asset_version_id: version, previous_run_id: previous, request_key: key, ...draft,
      })),
    routeDecode: (item: string, run: string, route: "A" | "B") =>
      call<DecodeRun>("/research-items/" + item + "/track-a/" + run + "/route", json("POST", { route })),
    mixes: (run: string, offset: number, signal: AbortSignal) =>
      call<MixPage>("/track-a/" + run + "/mixes?offset=" + offset, { signal }),
    startMix: (run: string, input: MixRequest) =>
      call<Mix>("/track-a/" + run + "/mixes", {
        ...json("POST", input), signal: AbortSignal.timeout(60000),
      }),
    mixReview: (id: string, signal: AbortSignal) =>
      call<MixSheet>("/track-a/mixes/" + id + "/review", { signal }),
    reviewMix: (id: string, input: MixReviewInput) =>
      call<MixSheet>("/track-a/mixes/" + id + "/review", json("POST", input)),
    selectMix: (id: string, input: { request_key: string; output_version_id: string;
      previous_selected_output_version_id: string | null; confirmed: true }) =>
      call<MixSheet>("/track-a/mixes/" + id + "/select", json("POST", input)),
    reviseMix: (id: string, input: MixRequest & { output_version_id: string }) =>
      call<Mix>("/track-a/mixes/" + id + "/revisions", {
        ...json("POST", input), signal: AbortSignal.timeout(60000),
      }),
    videoAnalysis: (item: string, offset: number, limit: number) =>
      call<AnalysisPage>("/research-items/" + item + "/video-analysis?offset=" + offset + "&limit=" + limit),
    startVideoAnalysis: (item: string, version: string, key: string, quote: AnalysisPage) =>
      call<AnalysisRun>("/research-items/" + item + "/video-analysis", json("POST", {
        request_key: key, asset_version_id: version, allow_external: true,
        approved_provider: quote.provider, approved_model: quote.model,
        approved_reserve_cents: quote.reserve_cents,
      })),
    confirmVideoAnalysis: (id: string, report: AnalysisReport) =>
      call<AnalysisRun>("/video-analysis/" + id + "/confirm", json("POST", { report, confirmed: true })),
    studioStories: (pid: string, version: string, offset: number, signal: AbortSignal) =>
      call<StudioStory[]>("/projects/" + pid + "/viral-clone/track-b/scripts?" +
        new URLSearchParams({ reference_version_id: version, offset: String(offset), limit: "20" }), { signal }),
    studioTimeline: (pid: string, id: string | null, signal: AbortSignal) =>
      call<{render_id: string; story: StudioStory}>("/projects/" + pid + "/viral-clone/track-b/timeline" +
        (id === null ? "" : "?render_id=" + encodeURIComponent(id)), { signal }),
    validateSlots: (data: TrackBSubmission) =>
      call<Validation>("/projects/" + data.projectId + "/viral-clone/track-b/validate", json("POST",data)),
    storyboards: (analysis: string, offset: number, limit: number) =>
      call<StoryPage>("/video-analysis/" + analysis + "/storyboards?offset=" + offset + "&limit=" + limit),
    startStoryboard: (analysis: string, key: string, quote: StoryPage, brief: StoryBrief, ids: string[]) =>
      call<StoryRun>("/video-analysis/" + analysis + "/storyboards", json("POST", {
        request_key: key, brief, asset_version_ids: ids, brief_confirmed: true, allow_external: true,
        approved_provider: quote.provider, approved_model: quote.model,
        approved_reserve_cents: quote.reserve_cents,
      })),
    storyboardVersions: (run: string, offset: number, limit: number) =>
      call<StoryVersion[]>("/storyboards/" + run + "/versions?offset=" + offset + "&limit=" + limit),
    saveStoryboard: (run: string, key: string, previous: number, shots: StoryShot[]) =>
      call<StoryVersion>("/storyboards/" + run + "/versions", json("POST", {
        request_key: key, previous_version: previous, shots,
      })),
    confirmStoryboard: (run: string, version: string) =>
      call<StoryRun>("/storyboards/" + run + "/confirm", json("POST", { version_id: version, confirmed: true })),
    renders: (story: string, offset: number, limit: number, signal: AbortSignal) =>
      call<RenderPage>("/storyboards/" + story + "/renders?offset=" + offset + "&limit=" + limit, { signal }),
    uploadAudio: async (story: string, version: string, kind: "narration" | "score",
      file: File, sha256: string, signal: AbortSignal) => {
      const params = new URLSearchParams({ script_version_id: version, sha256 });
      const receipt = await call<{ sha256: string }>("/storyboards/" + story + "/audio/" + kind + "?" + params, {
        method: "POST", body: file, headers: { "Content-Type": "audio/wav" }, signal,
      });
      if (receipt.sha256 !== sha256) throw new Error("音轨上传校验失败，请重新选择文件。");
    },
    startRender: (story: string, version: string, key: string, soundtrack?: Soundtrack) =>
      call<RenderRun>("/storyboards/" + story + "/renders", {
        ...json("POST", { request_key: key, script_version_id: version, confirmed: true, soundtrack }),
        signal: AbortSignal.timeout(60000),
      }),
    titles: (projectId: string) => titleApi(projectId, call),
    publishing: (projectId: string) => publishApi(projectId, call),
    renderFile,
    downloadProject(run: RenderRun, signal: AbortSignal) {
      if (!/^[a-zA-Z0-9_-]+$/.test(run.id) || run.status !== "waiting_review" || !run.output_version_id) {
        throw new Error("工程文件尚未就绪。");
      }
      return saveZip("hypit-" + run.id + "-v" + run.delivery_version + ".zip",
        () => call<Response>("/renders/" + run.id + "/project", { signal }, "zip"));
    },
    renderReview: (id: string, signal: AbortSignal) =>
      call<RenderReview>("/renders/" + id + "/review", { signal }),
    submitReview: (id: string, input: ReviewInput) =>
      call<RenderReview>(
        input.action === "comment" ? "/renders/" + id + "/review" : "/reviews?rid=" + encodeURIComponent(id),
        json("POST", input),
      ),
    renderEdits: (id:string, offset:number, signal:AbortSignal) =>
      call<RenderEdit[]>("/renders/"+id+"/edits?offset="+offset,{signal}),
    saveEdit: (id:string, data:TimelinePlan & {request_key:string; output_version_id:string; comment_id:string}) =>
      call<RenderEdit>("/renders/"+id+"/edits",json("POST",data)),
    async picture(id:string, eid:string, digest:string, signal:AbortSignal) {
      const video=await call<Blob>("/renders/"+id+"/edits/"+eid+"/video",{signal},"mp4");
      if(await blobSHA256(video)!==digest) throw new Error("样片校验失败，请重新生成。");
      return video;
    },
    confirmEdit: (id:string,eid:string, data:{output_version_id:string; request_key:string; confirmed:true; sample_sha256?:string; soundtrack?:Soundtrack}) =>
      call<RenderRun>("/renders/"+id+"/edits/"+eid+"/confirm",json("POST",data)),
    reviseRender: (id: string, input: RevisionInput) =>
      call<RenderRun>("/renders/" + id + "/revisions", {
        ...json("POST", input), signal: AbortSignal.timeout(60000),
      }),
    entries: (id: string) => call<Charge[]>("/projects/" + id + "/cost-entries"),
    register: (id: string, input: ChargeInput) =>
      call<Charge>("/projects/" + id + "/cost-entries", json("POST", input)),
    reconcile: (entry: Charge, amount: number, reason: string) =>
      call<Charge>("/cost-entries/" + entry.id + "/reconcile", json("POST", {
        expected_revision: entry.revision, request_key: entry.id + ":" + entry.revision,
        amount_cents: amount, reason,
      })),
    fetchVideo: (versionId: string) => fetchAssetVideo(origin, versionId, access_token),
    logout: () => call<void>("/auth/logout", { method: "POST" }),
    setLimit: (id: string, cents: number) =>
      call<Balance>("/projects/" + id + "/cost-budget", json("PUT", { limit_cents: cents })),
    uploadOriginal: (id: string, file: File) => upload(id, file, "internal_original"),
  };
}

export type LiveSession = Awaited<ReturnType<typeof login>>;

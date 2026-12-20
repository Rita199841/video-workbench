import type { Estimate, Plan, Receipt } from "./sorftime";
import type { Morning, PendingMix, DailyRules, Batch, Result } from "./daily";
import type { Source } from "../video-tools/live-host";
import type { Project, Role } from "../video-tools/types";

export const routeGroups = [
  { name: "工作区", items: [
    ["/", "总控数据", "home"], ["/hotspots", "热点采集", "research"],
    ["/studio", "视频制作", "studio"], ["/assets", "资产库", "assets"],
    ["/publish", "发布", "publish"], ["/orchestrator", "AI 对话", "agent"],
  ] },
] as const;
type Route = typeof routeGroups[number]["items"][number];
export const navigation = routeGroups.flatMap<Route>(group => group.items);

export function activeProject(projects: Project[], id: string | null, hasReference: boolean) {
  return id || hasReference ? projects.find(p => p.id === id) : projects[0];
}
export function projectUrl(path: string, projectId: string) {
  const [url, query] = path.split("?");
  const params = new URLSearchParams(query);
  params.set("projectId", projectId);
  return url + "?" + params;
}

export const logoutFailure = "退出登录失败，服务端会话可能仍然有效。请重试。";
export async function signOut(logout: () => Promise<void>, clear: () => void) {
  try { await logout(); } catch { return logoutFailure; }
  clear();
  return "";
}

export type Channel = Source["source_type"];
export const channels = { manual_url: "手动链接", viral_pool: "爆款收集池" };
export function sourceInput(url: string, source_type: Channel, asset_version_id?: string) {
  return { source_url: url.trim(), source_type, asset_version_id };
}

type Counts = Record<string, number>;
export interface Overview {
  project_id: string;
  assets_by_scope: Counts;
  editable_assets: number;
  track_a: { mixes: Counts; preflights: Counts; selected: number };
  track_b: { analysis: Counts; storyboards: Counts; renders: Counts; selected: number };
  publishing: { plans: Counts; attempts: Counts };
}

interface Amounts {
  confirmed_cents: number; estimated_cents: number; pending_count: number; refund_offset_cents: number;
}
export interface Report extends Amounts {
  by_kind: Record<string, Amounts>;
  net_cost_cents: number; track_a: number; track_b: number;
  accepted_deliveries: number; cost_per_accepted_cents: number | null;
}
const kinds: Record<string,string> = {
  analysis: "视频分析", storyboard: "脚本分镜", title_rewrite: "标题改写", planner: "Agent 规划", manual: "人工登记",
};
export function costView(report: Report) {
  const value = report.cost_per_accepted_cents;
  return {
    unit: !report.accepted_deliveries || value === null ? "暂无合格交付" :
      "¥" + (Math.round(value * 100) / 10000).toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 4 }),
    provisional: !!(report.estimated_cents || report.pending_count),
    rows: Object.entries(report.by_kind).map(([kind, amounts]) => ({ name: kinds[kind] ?? kind, ...amounts })),
  };
}

export interface Skill {
  name: string; description: string; track: string; version: string; model_slot: string; requires_gate: string;
}
export type Gate = "G1" | "G2" | "G3" | "INPUT" | "BUDGET";
export interface Run {
  id: string; goal: string; status: string; current_gate: Gate | null; created_at: string;
}
export interface Check {
  VERIFIED: string[]; MISSING: {blocking: string[]; non_blocking: string[]}; CONTRADICTORY: string[];
  asset_version_id?: string; research_item_id?: string; source_type?: Channel;
}
export interface Waiting {
  gate: Gate; step: string; step_id: string; reason: string; missing?: string[];
  available_cents?: number; quote?: {model: string; provider: string; reserve_cents: number}; charge_id?: string;
}
export interface Card {
  recommendation: string; source_id: string; source_type: Channel;
  FACT: Record<string, unknown>; ESTIMATE: Record<string, number>; ASSUMPTION: string[]; UNKNOWN: string[];
}
export interface Detail extends Run {
  context_json: {
    track?: string; plan?: object[]; input_check?: Check; source?: Check; outputs?: Record<string,string>;
    inputs?: Record<string, unknown>; trend_validation?: Card; waiting?: Waiting;
    advice?: { focus: string; recommendation: string }; preflight_code?: number;
    prior_preflight?: string; delivery?: string; outcome?: string;
    history?: {waiting: Waiting; decision:string; note?:string; skip?:boolean}[];
    planner_payload?: object;
  };
  steps: {id:string; step_key:string; executor_name:string; status:string; cost_cents:number|null;
    error_message:string|null; output_ref:string|null}[];
}
export type Decision = "approve" | "reject" | "revise";
export function actions(role: Role, run?: Run) {
  const edit = role === "admin" || role === "editor";
  const active = edit && !!run && ["planned","running","waiting_gate"].includes(run.status);
  return { create: edit, cancel: active, advance: active && !run?.current_gate, resolve: active && !!run?.current_gate };
}
export function resolution(waiting: Waiting, decision: Decision, note: string, inputs: object,
  authorized: boolean, skip = false, replacement?: string) {
  const { gate, step_id, quote } = waiting;
  const pay = gate === "BUDGET" && decision === "approve" && !waiting.charge_id;
  if (pay && (!authorized || !quote?.reserve_cents || quote.reserve_cents > (waiting.available_cents ?? 0))) {
    throw Error("请核对模型、预算及本次外发授权。");
  }
  return {
    gate, step_id, decision, note: note.trim() || undefined,
    ...(decision !== "reject" && !skip && { inputs }),
    ...(skip && { skip: true }),
    ...(decision === "revise" && replacement && { replacement_job_id: replacement }),
    ...(pay && { authorization: { step_id, reserve_cents: quote!.reserve_cents, allow_external: true } }),
  };
}

type Call = <T>(path: string, init?: RequestInit) => Promise<T>;
export function workbenchApi(projectId: string, call: Call) {
  const base = "/projects/" + projectId;
  const runs = base + "/orchestrator/runs";
  const daily = base + "/daily-automation";
  const jsonBody=(method:string,body:object,signal?:AbortSignal)=>({
    ...(signal && {signal}),
    method,headers: {"Content-Type":"application/json"},body:JSON.stringify(body),
  });
  // Reuse the key after a lost response. Only one command can be submitted at a time.
  let retry: { signature: string; key: string } | undefined;
  async function post(path: string, body: object) {
    const signature = JSON.stringify([path, body]);
    if (retry?.signature !== signature) retry = { signature, key: crypto.randomUUID() };
    const result = await call<Detail>(runs + path, { method:"POST",
      headers: {"Content-Type":"application/json"}, body: JSON.stringify({...body,request_id:retry.key}) });
    retry = undefined;
    return result;
  }
  return {
    morning: (signal?:AbortSignal) => call<Morning>(daily + "/brief",signal ? {signal}:undefined),
    dailyMix: (mixId: string) => call<PendingMix>(daily + "/mixes/" + encodeURIComponent(mixId)),
    saveRules: (data: DailyRules, signal?:AbortSignal) => call<DailyRules>(daily+"/config",jsonBody("PUT",data,signal)),
    prepare: (request_id: string) => call<Batch>(daily+"/run",jsonBody("POST",{request_id})),
    approveDaily: (request_id:string,items:object[]) =>
      call<Result[]>(daily+"/batch-approve",jsonBody("POST",{request_id,items})),
    overview: () => call<Overview>(base + "/overview"),
    report: (from = "", to = "") => {
      const query = new URLSearchParams();
      if (from) query.set("from_date", from);
      if (to) query.set("to_date", to);
      return call<Report>(base + "/cost-report" + (query.size ? "?" + query : ""));
    },
    skills: () => call<Skill[]>("/harness/skills"),
    preflight: (plan: Plan, signal?:AbortSignal) => call<Estimate>(base + "/research/sorftime/preflight", jsonBody("POST", plan,signal)),
    fetchPool: (plan: Plan, request_id: string, signal?:AbortSignal) => call<Receipt>(base + "/research/sorftime/fetch",
      jsonBody("POST", {...plan, request_id, confirm_points: true},signal)),
    sources: (offset = 0) => call<Source[]>(base + "/research-items?limit=100&offset=" + offset),
    list: (offset = 0, signal?: AbortSignal) => call<Run[]>(runs + "?limit=50&offset=" + offset, signal ? {signal} : undefined),
    detail: (id: string) => call<Detail>(runs + "/" + id),
    create: (body: object) => post("", body),
    advance: (id: string) => post("/" + id + "/advance", {}),
    resolve: (id: string, body: object) => post("/" + id + "/gates/resolve", body),
    cancel: (id: string) => post("/" + id + "/cancel", {}),
  };
}
export type Workbench = ReturnType<typeof workbenchApi>;

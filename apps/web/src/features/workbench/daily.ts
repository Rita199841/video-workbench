import type { Role } from "../video-tools/types";

export const sites = ["US","MY","PH","VN","TH","ID","GB","JP"];
export const fallbacks = {existing_pool:"沿用现有爆款池",skip_research:"跳过采集",fail:"停止 B 线采集"};
export const batchStates: Record<string,string> = {
  queued:"排队中", running:"备料中", ready_for_review:"备料完成", degraded_ready:"降级完成", skipped:"已跳过", failed:"失败",
};
export const acquisition: Record<string,string> = {
  sorftime_mcp:"Sorftime MCP", fallback_existing:"回退现有池", skipped:"跳过采集", failed:"采集失败",
};

export interface DailyRules {
  enabled:boolean;
  auto_track_a_mix:boolean;
  daily_mix_quota:number;
  asset_cooldown_days:number;
  mix_audio_mode:"muted"|"ugc_bed";
  mix_template_strategy:"rotate_ready"|"latest_ready";
  run_time_local:string;
  daily_video_quota:number;
  daily_image_quota:number;
  daily_budget_cap_cents:number;
  sorftime_queries:string[];
  sorftime_mode:keyof typeof import("./sorftime").searchModes;
  min_views:number;
  min_engagement_rate:number;
  published_within_days:number;
  ranked_candidates:number;
  high_view_supplement:number;
  sorftime_pages:number;
  sorftime_site:string;
  fallback_mode:keyof typeof fallbacks;
}
export interface Batch {
  id:string; batch_date:string; batch_key:string; slot_index:number; trigger_mode:string;
  status:string; acquisition_status:string; warnings:string[];
  mix_queued:number; mix_waiting_review:number; mix_failed:number; mix_rendered:number;
  mix_skipped_reason:string|null;
  fetched_count:number; new_research_count:number; proxies_queued:number;
  proxies_ready:number; proxies_failed:number; runs_created:number; go_pilot:number;
}
export interface Pending {
  run_id:string; step_id:string; step:string; gate:string; reason:string; goal:string;
  recommendation:string|null; source_url:string|null; estimated_reserve_cents:number; daily:boolean;
  evidence:{FACT?:{evidence?:string}; UNKNOWN?:string[]}|null;
}
export const mixStates = {
  queued:"队列中", rendering:"渲染中", waiting_review:"待 G2 审核", failed:"失败",
  approved:"已通过", changes_requested:"需返修",
};
export interface PendingMix {
  mix_id:string; run_id:string; research_item_id:string; ref_asset_id:string; label:string;
  status:keyof typeof mixStates; created_at:string; batch_date:string; batch_id:string; error:string|null;
}
export interface Morning {
  pending_mixes:PendingMix[]; failed_mixes:PendingMix[];
  date_local:string; latest:Batch|null; history:Batch[]; pending:Pending[]; config:DailyRules;
  new_item_ids:string[]; remaining_daily_cents:number; available_cents:number;
}
export interface Result {run_id:string;success:boolean;reason?:string}

export function ruleError(r: DailyRules) {
  const whole=(n:number,min:number,max:number)=>Number.isSafeInteger(n)&&n>=min&&n<=max;
  if(!/^([01]\d|2[0-3]):[0-5]\d$/.test(r.run_time_local))return "触发时间须为 00:00 至 23:59";
  if(!whole(r.daily_mix_quota??1,0,10)||!whole(r.asset_cooldown_days??7,0,90))
    return "每日混剪条数须为 0 至 10 的整数，冷却天数须为 0 至 90 的整数";
  if(!whole(r.daily_video_quota,0,20)||!whole(r.daily_image_quota,0,20))return "配额须为 0 至 20 的整数";
  if(!whole(r.daily_budget_cap_cents,0,1e12))return "预算上限须为非负整数分";
  if(!whole(r.sorftime_pages,1,5)||!sites.includes(r.sorftime_site)||!Object.hasOwn(fallbacks,r.fallback_mode))
    return "请检查站点、页数和降级策略";
  if(r.sorftime_queries.length>10||r.sorftime_queries.some(s=>!s.trim()||[...s.trim()].length>100||/:\/\/|^\/\/|[\x00-\x1f]/.test(s.trim())))
    return "最多 10 个关键词，每个 1 至 100 字，不可填写网址";
  if(r.sorftime_mode==="product" && r.sorftime_queries.some(q=>!/^[0-9]{1,32}$/.test(q.trim())))
    return "商品 ID 必须是完整数字，禁止科学计数法";
  if(!whole(r.published_within_days??30,1,365)||!whole(r.min_views??3000,0,1e15)||
    !whole(r.ranked_candidates??15,0,50)||!whole(r.high_view_supplement??5,0,50)||
    !((r.min_engagement_rate??0.03)>=0 && (r.min_engagement_rate??0.03)<=1))
    return "请检查两池筛选阈值";
  return "";
}

export function mixSummary(data:Morning) {
  const pending=data.pending_mixes??[];
  const today=data.history.filter(b=>b.batch_date===data.date_local);
  return {
    visible:Boolean(data.config.auto_track_a_mix||pending.length||today.some(b=>b.mix_rendered||b.mix_failed)),
    rendered:today.reduce((n,b)=>n+(b.mix_rendered??0),0),
    waiting:pending.filter(m=>m.status==="waiting_review").length,
    processing:pending.some(m=>m.status==="queued"||m.status==="rendering"),
  };
}

export function mixLink(projectId:string,row:PendingMix) {
  return "/tools/local-mix?"+new URLSearchParams({projectId, refAssetId:row.ref_asset_id, mixId:row.mix_id});
}

export function morningView(data:Morning) {
  const today=data.history.filter(b=>b.batch_date===data.date_local);
  const sum=(key:"new_research_count"|"go_pilot"|"proxies_ready")=>today.reduce((n,b)=>n+b[key],0);
  return {visible:!!(data.config.enabled||mixSummary(data).visible||data.latest||data.pending.length),
    added:sum("new_research_count"),pilots:sum("go_pilot"),ready:sum("proxies_ready"),
    warning:today.find(b=>b.warnings.length)?.warnings[0], pending:data.pending.length};
}
export const writable=(role:Role)=>role==="editor"||role==="admin";
export const trendGate=(row:Pending)=>row.daily&&row.gate==="G1"&&row.step==="trend_validation";
export const canSelect=(row:Pending)=>trendGate(row)&&row.recommendation!=="SKIP";
export function selectedSummary(rows:Pending[],ids:string[]) {
  const chosen=rows.filter(r=>canSelect(r)&&ids.includes(r.step_id));
  return {chosen,total:chosen.reduce((n,row)=>n+row.estimated_reserve_cents,0)};
}
export function approvalItems(rows:Pending[],skip=false) {
  if(!rows.length||rows.length>20||rows.some(r=>skip?!trendGate(r):!canSelect(r)))throw Error("仅支持本批趋势审批");
  return rows.map(r=>({run_id:r.run_id,step_id:r.step_id,gate:"G1",decision:skip?"skip":"approve"}));
}

import type { Attempt, Batch, BatchSchedule, Board, Device, Plan, Source } from "./api";

export const dayOf = (instant: number) => new Date(instant + 8 * 3600_000).toISOString().slice(0,10);
export const beijingTime = (value:string) => new Date(Date.parse(value)+8*3600_000).toISOString().slice(11,16);
export function shiftDay(value:string, days:number) {
  const stamp=Date.parse(value+"T00:00:00Z");
  return new Date(stamp+86400_000*days).toISOString().slice(0,10);
}
export function monday(instant:number) {
  const date=dayOf(instant);
  return shiftDay(date,-((new Date(date).getUTCDay()+6)%7));
}
export function latestAttempts(batches:Batch[]) {
  const result=new Map<string,Attempt>();
  for(const batch of batches) for (const item of batch.items) {
    if(!result.has(item.plan_id)||item.status==="needs_review") result.set(item.plan_id,item);
  }
  return result;
}
export const inFlight=(a?:Attempt) => a?.status==="push_queued"||a?.status==="pushing";
export const polling=(batches:Batch[],hidden:boolean) =>
  !hidden && batches.some(b=>b.items.some(inFlight));
export const ready=(plan: Plan, item?:Attempt) =>
  plan.status==="confirmed"&&!plan.blockers.length&&(!item||item.status==="failed"||item.status==="retry_allowed");
export const canPublish=(a:Attempt) => a.status==="draft_saved"||a.status==="exported";
export function proofValid(url:string) {
  if(!url)return true;
  if(!/^https:\/\//i.test(url)||/[\\\s]/.test(url)||!URL.canParse(url))return false;
  const link=new URL(url);
  return !link.username&&!link.password&&link.port!=="0"&&!url.split("/")[2].includes("@");
}
export function summary(board:Board, account:string) {
  const rows=board.entries.filter(e=>!account||account.toLowerCase()===e.plan.account.toLowerCase());
  return {rows, conflicts:rows.filter(r=>r.conflicts.length).length,
    gap:board.days.reduce((n,d)=>n+d.gap,0)};
}

export function localInput(date:Date) {
  return new Date(date.getTime()+8*3600_000).toISOString().slice(0,16);
}

export function timeLabel(value:string) {
  return localInput(new Date(value)).replace("T"," ")+" 北京时间";
}

export function schedule(value:string, now=Date.now()) {
  const result=value+":00+08:00";
  const date=new Date(result);
  return Number.isFinite(date.getTime()) && localInput(date)===value && date.getTime()>now ? result : "";
}

export function secureLink(link: string) {
  return !!link && proofValid(link) && !new URL(link).port;
}

export function outputLabel(label:string) {
  return label.replace(/^[AB] 线 · /, "");
}

// Legacy plans had no device binding. Never re-route a frozen plan to a different phone.
export function compatiblePhones(plans:Plan[], devices:Device[]) {
  const handle=(s:string)=>s.replace(/^@/,"").toLowerCase();
  if (!plans.length || new Set(plans.map(p=>handle(p.account))).size!==1) return [];
  return devices.filter(d=>plans.every(p=>{
    if(p.device_key && (p.device_key!==d.key || (p.platform??null)!==(d.platform??null) || !d.account_handle))
      return false;
    return !d.account_handle || handle(d.account_handle)===handle(p.account);
  }));
}

export interface Pair {
  outputId:string;
  candidateId?:string;
}

// Keep the exact pair the editor saw. A concurrent title change must invalidate the selection.
export function matchPairs(pairs:Pair[], sources:Source[]) {
  return pairs.map(({outputId,candidateId})=>sources.find(source=>
    source.output_version_id===outputId && source.candidate_id===candidateId && !source.blockers.length));
}

export function batchSchedule(
  pairs:Pair[], sources:Source[], phone:Device|undefined, time:string, minutes:number|null, url:string,
  now=Date.now(),
):BatchSchedule|undefined {
  const scheduled_at=schedule(time, now);
  const product_url=url.trim();
  const output_version_ids=pairs.map(p=>p.outputId);
  const candidate_ids=matchPairs(pairs,sources).flatMap(p=>p?[p.candidate_id]:[]);
  if(!phone?.account_handle || pairs.length===0 || pairs.length>30 ||
    new Set(output_version_ids).size!==pairs.length || new Set(candidate_ids).size!==pairs.length ||
    !scheduled_at || !minutes || !Number.isInteger(minutes) || minutes<1 || minutes>1440 ||
    product_url.length>2048 || !secureLink(product_url)) return;
  return {device_key:phone.key,output_version_ids,candidate_ids,product_url,scheduled_at,interval_minutes:minutes};
}

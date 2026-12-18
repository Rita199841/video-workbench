import type { Attempt, Batch, Board, Plan } from "./api";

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

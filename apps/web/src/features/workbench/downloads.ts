import type { LiveSession } from "../video-tools/live-host";

export type DownloadJob = {
  id: string; project_id: string; request_id: string; status: "queued" | "running" | "succeeded" | "failed";
  asset_id: string | null; requested_item_id: string | null; research_item_id: string | null;
  error: string | null; created_at: string; updated_at: string;
  metadata_json: { reused_by?: "sha256" | "dhash"; duration_ms?: number; size_bytes?: number };
};
type Client = Pick<LiveSession, "call">;
export function startDownload(session: Client, projectId: string, input: { url?:string; research_item_id?:string; request_id?:string }) {
  return session.call<DownloadJob>("/research/download", {
    method: "POST", headers: {"Content-Type":"application/json"},
    body: JSON.stringify({ ...input, project_id:projectId, request_id:input.request_id || crypto.randomUUID() }),
  });
}
export function downloadHistory(session: Client,projectId:string,signal?:AbortSignal){
  return session.call<DownloadJob[]>("/research/downloads?"+new URLSearchParams({project_id:projectId}),{signal});
}
export function downloadLabel(job:DownloadJob){
  if (job.status==="succeeded") return job.metadata_json.reused_by ? "已去重复用" : "已入池";
  return {queued:"排队中",running:"下载与校验中",failed:"下载失败"}[job.status];
}
export async function waitDownload(session:Client,id:string,signal:AbortSignal,onChange?:(job:DownloadJob)=>void){
  for (let attempt=0;;attempt++) {
    signal.throwIfAborted();
    const item=await session.call<DownloadJob>("/research/downloads/"+encodeURIComponent(id),{signal});
    signal.throwIfAborted();
    onChange?.(item);
    if(item.status==="succeeded" || item.status==="failed") return item;
    await new Promise<void>((resolve,reject)=>{
      const cancel=()=>{clearTimeout(t);reject(signal.reason)};
      const t=setTimeout(()=>{signal.removeEventListener("abort",cancel);resolve()},attempt<10 ? 1250:5000);
      signal.addEventListener("abort",cancel,{once:true});
    });
  }
}

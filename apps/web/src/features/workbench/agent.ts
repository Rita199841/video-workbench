import type { Detail } from "./api";

export const categories = { preference:"偏好", avoid:"避坑", audience:"受众", workflow:"流程", retro:"复盘" };
export const tools: Record<string,string> = {
  get_project_overview:"项目概览", list_editable_assets:"可剪辑素材", list_viral_pool:"爆款参考池",
  list_active_runs:"活跃编排单", get_schedule_summary:"七日排期", search_project_memories:"项目记忆",
};
export const prompts = ["查看项目全景","用热点视频创建复刻任务","检查未来排期空档","记住一条项目偏好"];
export type Brain = "local" | "swanyo";
export type MemoryInput = { category:keyof typeof categories; title:string; content:string; pinned?:boolean };
export interface Memory extends MemoryInput {
  id:string; updated_at:string; source:string; status:"proposed" | "archived" | "active";
}
export type ImportFormat = "json" | "markdown";
export interface AgentStatus {
  active_sessions:number; active_memories:number; proposed_memories:number;
  swanyo:boolean; model:string|null; reserve_cents:number|null; quote_id:string|null;
}
export interface Chat {
  id:string; title:string; active_run_id:string|null; updated_at:string; status:string;
}
export interface Action {
  type:"create_run_draft"|"open_publish"|"open_gate"|"propose_memory"; title:string; content:string;
  memory_id?:string; run_id?:string; track:string; gate?:string; research_item_id?:string; asset_version_id?:string;
}
export interface ChatMessage {
  id:string; seq:number; role:"user"|"assistant"|"system_event"; content:string; brain_used:Brain;
  cost_cents:number|null; linked_run_id:string|null;
  tool_trace_json:{name:string; call:object; result:object}[]; action_cards_json:Action[];
}
export interface Conversation extends Chat {
  messages:ChatMessage[]; active_run:Detail|null; context_memory_titles:string[]; rolling_summary:string;
}

export function agentTab(params: Pick<URLSearchParams,"get">) {
  if (params.get("runId") || params.get("source") || params.get("tab")==="runs") return "runs";
  return params.get("tab")==="daily" ? "daily" : "chat";
}

export function importBody(format:ImportFormat, text:string) {
  if (format==="markdown") {
    if (!text.trim() || new TextEncoder().encode(text).length>32768) throw Error("请提供 32 KiB 以内的 Markdown 内容");
    return {format,text};
  }
  let items:unknown;
  try { items=JSON.parse(text); } catch { throw Error("JSON 解析失败，请检查引号和逗号"); }
  if (!Array.isArray(items) || !items.length || items.length>50) throw Error("请输入包含 1 至 50 条记忆的数组");
  return {format,items};
}

export function messageBody(content:string, choice:string, brain:Brain, status?:AgentStatus, authorized=false, rounds=0) {
  const context_refs = choice.startsWith("r-") ? {research_item_id:choice.slice(2)}
    : choice.startsWith("a-") ? {asset_version_id:choice.slice(2)} : {};
  const base = {content:content.trim(),context_refs,brain_mode:brain};
  if (brain==="local") return base;
  if (!authorized || !status?.swanyo || !status.quote_id || ![0,1,2].includes(rounds)) throw Error("请先确认本次模型与预留费用");
  return {...base,authorize_paid:true,quote_id:status.quote_id,max_tool_rounds:rounds};
}

type Preview = {items:Memory[]; skipped:number};
type Call = <T>(path:string, init?:RequestInit)=>Promise<T>;
export function agentApi(pid:string, call:Call) {
  const base = "/projects/"+pid+"/agent";
  const retry = new Map<string,string>();
  const json = (method:string, body:object)=>({method,headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
  async function post<T>(path:string, body:object) {
    const signature = path+" "+JSON.stringify(body);
    const request_id = retry.get(signature) ?? crypto.randomUUID();
    retry.set(signature,request_id);
    const value = await call<T>(base+path,json("POST",{...body,request_id}));
    retry.delete(signature);
    return value;
  }
  return {
    status:()=>call<AgentStatus>(base+"/status"),
    list:()=>call<Chat[]>(base+"/sessions"),
    start:()=>post<Chat>("/sessions",{}),
    detail:(id:string)=>call<Conversation>(base+"/sessions/"+id),
    send:(id:string, body:ReturnType<typeof messageBody>)=>post<Conversation>("/sessions/"+id+"/messages",body),
    confirm:(id:string,message_id:string,card_index:number)=>
      post<Detail>("/sessions/"+id+"/actions/create-run",{message_id,card_index}),
    memories:()=>call<Memory[]>(base+"/memories"),
    add:(body:MemoryInput)=>post<Memory>("/memories",body),
    import:(format:ImportFormat,text:string)=>post<Preview>("/memories/import",importBody(format,text)),
    batch:(rows:Memory[],status:"active"|"archived")=>post<Preview>("/memories/batch-status",{
      memory_ids:rows.map(row=>row.id),status,reviewed_at:Object.fromEntries(rows.map(row=>[row.id,row.updated_at])),
    }),
    edit:(id:string,data:Partial<MemoryInput> & {status?:"active"|"archived"})=>
      call<Memory>(base+"/memories/"+id,json("PATCH",data)),
    remove:(id:string)=>call<{deleted:boolean}>(base+"/memories/"+id,{method:"DELETE"}),
  };
}
export type AgentApi = ReturnType<typeof agentApi>;

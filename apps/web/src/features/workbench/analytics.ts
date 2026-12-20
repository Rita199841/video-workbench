import type { Report } from "./api";

export const boards = [
  ["attributed_gmv", "成交榜", "归因 GMV"],
  ["ctor", "转化榜", "CTOR"],
  ["video_finish_rate", "完播榜", "完播率"],
  ["engagement_rate", "互动榜", "互动率"],
] as const;
export type Metric = typeof boards[number][0];
export interface Snapshot {
  id:string; shop_label:string; market:string; currency:string; timezone:string;
  date_start:string; date_end:string; loaded_count:number; total_count:number|null;
  has_more:boolean; raw_sha256:string; created_at:string;
}
export interface ResultRow {
  video_id:string; video_title:string|null; author_name:string|null; author_id:string|null;
  category:string|null; publish_time:string|null; gmv:string|null; sku_orders:number|null; engagement_rate:string|null;
  views:number|null; product_clicks:number|null; evidence_id:string;
  ctor:string|null; video_finish_rate:string|null; attributed_gmv:string|null; product_ids:string[];
}
export type Candidate = ResultRow & { hits:number; reason:string };
export type Ranking = ResultRow & { rank:number; value:string };
export interface Results {
  summary:{ matched_count:number; scope:string; detail_status:Record<string,number> };
  boards:Record<Metric,Ranking[]>; candidates:Candidate[]; cost:Report; snapshot:Snapshot;
}
export const defaults = {product_id:"", creator_id:"", published_from:"", published_to:"",
  min_views:"3000",min_clicks:"100",top:"5"};
export type Criteria = typeof defaults;
export function filters(input:Criteria) {
  for (const id of [input.product_id,input.creator_id]) {
    if (id && !/^[0-9]{1,32}$/.test(id)) throw Error("商品及达人 ID 请使用纯数字。");
  }
  for (const n of [input.min_views,input.min_clicks,input.top]) {
    if (!/^\d+$/.test(n) || !Number.isSafeInteger(Number(n))) throw Error("请填写非负整数。");
  }
  if (+input.top < 1 || +input.top > 50) throw Error("每榜名额为 1 到 50 条。");
  if (input.published_to && input.published_from > input.published_to) throw Error("请检查发布日期范围。");
  return Object.fromEntries(Object.entries(input).filter(([,v])=>v));
}

export const percent = (value:string|null) => value == null ? "—" :
  Number(value).toLocaleString("zh-CN",{style:"percent",maximumFractionDigits:2,minimumFractionDigits:2});
export const count = (n:number|null) => n == null ? "—" : n.toLocaleString("zh-CN");

type Call = <T>(path:string,init?:RequestInit,file?:boolean)=>Promise<T>;
export function analyticsApi(projectId:string,call:Call) {
  const path = "/projects/"+projectId+"/analytics/tts";
  const item = (id:string) => path+"/snapshots/"+id;
  const post = <T>(url:string,body:object)=>call<T>(url,{method:"POST",
    headers:{"Content-Type":"application/json"},body:JSON.stringify({ ...body,request_id:crypto.randomUUID() })});
  return {
    list:()=>call<Snapshot[]>(path+"/snapshots"),
    importSnapshot:(shop_label:string,market:string,snapshot_json:string)=>
      post<Snapshot>(path+"/import",{shop_label,market:market||undefined,snapshot_json}),
    async videos(snapshot: Snapshot, signal?: AbortSignal): Promise<ResultRow[]> {
      const rows: ResultRow[] = [];
      while (rows.length < snapshot.loaded_count) {
        signal?.throwIfAborted();
        const page = await call<ResultRow[]>(item(snapshot.id)+"/videos?limit=200&offset="+rows.length,{signal});
        if (!page.length) throw Error("快照数据未加载完整，请重试。");
        rows.push(...page);
      }
      if (new Set(rows.map(row=>row.video_id)).size !== snapshot.loaded_count)
        throw Error("快照视频数量不一致，请重试。");
      return rows;
    },
    load:(id:string,input:Criteria,signal?:AbortSignal)=>call<Results>(item(id)+"/boards?"+
      new URLSearchParams(filters(input)),{signal}),
    promote:(id:string,input:Criteria,video_ids:string[])=>
      post<string[]>(item(id)+"/promote",{filters:filters(input),video_ids}),
    csv:(id:string,input:Criteria,ids:string[])=>{
      const query = new URLSearchParams(filters(input));
      ids.forEach(vid=>query.append("video_ids",vid));
      return call<Blob>(item(id)+"/export-ids?"+query,{},true);
    },
  };
}

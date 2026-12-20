import type { LiveSession, Source } from "../video-tools/live-host";
import type { DownloadJob } from "./downloads";
import type { Observation } from "./sorftime";
import type { Workbench } from "./api";
import type { DailyRules } from "./daily";
import type { Watchlist } from "./watchlist";

export const sorts={gmv:"GMV",orders:"单量",views:"播放",er:"互动率",published_at:"发布时间"};
export const channels={tts_api:"TTS 官方",sorftime:"Sorftime",manual:"手动"};
export type Hot = Source & {
  source_channel:keyof typeof channels; category:string|null; creator:string|null;
  gmv:string|number|null; orders:number|null; views:number|null; er:number|null; published_at:string|null;
  recommended_mode:"clone"|"mix"; recommended_reason:string;
};
export type Monitor = "category" | "creator";
export type SourceTab = "all" | "tts_api" | "sorftime" | "week";
export type Focus = { by:Monitor; value:string; exact:boolean; creatorId?:string };
type Filter = {
  exact_creator?:"true"; creator_id?:string;
  sort_by:keyof typeof sorts; source_channel:keyof typeof channels|""; category:string; creator:string;
};
export const initialFilter:Filter={sort_by:"gmv",category:"",creator:"",source_channel:""};
export function focusFrom(params:Pick<URLSearchParams, "get" | "has">):Focus | undefined {
  const by=params.has("category") ? "category" : params.has("creator") ? "creator" : null;
  if (!by) return;
  const value=params.get(by)?.trim() ?? "";
  return {by,value,exact:params.get("match")!=="contains",creatorId:by==="creator" ? params.get("creatorId") || undefined : undefined};
}

export function poolFilter(focus:Focus | undefined, tab:SourceTab, sort:Filter["sort_by"]): Filter {
  const source_channel=tab==="all" || tab==="week" ? "" : tab;
  const filter:Filter={...initialFilter,source_channel,sort_by:tab==="week" ? "gmv" : sort};
  if (focus) {
    filter[focus.by]=focus.value;
    if(focus.by==="creator" && focus.exact) {
      filter.exact_creator="true";
      if(focus.creatorId) filter.creator_id=focus.creatorId;
    }
  }
  return filter;
}

export function videoPool(rows:Hot[],focus?:Focus) {
  // An explicitly empty dashboard dimension means “unlabelled”, not “all”.
  if(!focus || focus.value || focus.creatorId) return rows;
  return rows.filter(row=>!row[focus.by]?.trim());
}

export function dailyCapture(config:DailyRules, list:Watchlist): DailyRules {
  if(!list.categories.length) throw Error("请先添加监控品类词。");
  return {...config, sorftime_queries:[...list.categories], sorftime_site:list.site, sorftime_mode:"title"};
}

export async function syncCapture(api:Pick<Workbench,"morning"|"saveRules">, list:Watchlist, signal:AbortSignal) {
  const {config}=await api.morning(signal);
  signal.throwIfAborted();
  return api.saveRules(dailyCapture(config,list),signal);
}

export function gpm(row:Pick<Hot,"gmv"|"views"|"metrics_json">) {
  const {gmv,metrics_json:m}=row;
  // A public reach refresh must never become the denominator of official sales.
  const official=m?.source==="tts_official" || m?.source==="tts_api" ? m : m?.tts;
  const views=official ? official.views : row.views;
  if(gmv==null || String(gmv).trim()==="" || views==null || !(views>0)) return null;
  const value=Number(gmv)*1000/views;
  return Number.isFinite(value) ? value : null;
}

export function daysSince(value:string|null, now=new Date()) {
  if(!value || !/^\d{4}-\d{2}-\d{2}/.test(value)) return null;
  // Compare publisher calendar dates; UTC midnight differences avoid DST shifts.
  const day=value.slice(0,10), stamp=Date.parse(day);
  if(!Number.isFinite(stamp) || new Date(stamp).toISOString().slice(0,10)!==day) return null;
  const days=(Date.UTC(now.getFullYear(),now.getMonth(),now.getDate())-stamp)/86400000;
  return days<0 ? null : days;
}

export function searchPath(id:string,filter:Filter,offset:number){
  const params=new URLSearchParams({limit:"50",offset:String(offset)});
  for(const [k,v] of Object.entries(filter)) if(v?.trim())params.set(k,v.trim());
  return "/projects/"+encodeURIComponent(id)+"/research-items?"+params;
}
export async function researchList(api:Pick<LiveSession,"call">,id:string,filter:Filter,signal:AbortSignal) {
  const rows=new Map<string,Hot>();
  for(let offset=0;;offset+=50) {
    signal.throwIfAborted();
    const page=await api.call<Hot[]>(searchPath(id,filter,offset),{signal});
    const before=rows.size;
    for(const row of page)if(row.project_id===id)rows.set(row.id,row);
    if(page.length<50)return Array.from(rows.values());
    if(rows.size===before)throw Error("无法读取下一页记录。");
  }
}
type MediaObservation = Observation & {
  video_title?:string; title?:string; music_title?:string; bgm_title?:string;
};
export function observation(row:Hot) {
  const m=row.metrics_json;
  const official=(m?.source==="tts_official" || m?.source==="tts_api" ? m : m?.tts) as MediaObservation | undefined;
  const media=(m?.sorftime ?? m) as MediaObservation | undefined;
  if(!official || !media || media===official || official.video_id!==media.video_id) return official ?? media;
  // A public title or track may fill a display gap, but never replace TTS metrics.
  return {...official, video_title:official.video_title || official.title || media.video_title || media.title,
    music_title:official.music_title || official.bgm_title || media.music_title || media.bgm_title};
}
export function sourceLabel(row:Hot) {
  if(row.source_url.startsWith("https://local.invalid/"))return "本地导入";
  const m=row.metrics_json;
  return row.source_channel==="tts_api" && (m?.sorftime || m?.source==="sorftime") ?
    "TTS + Sorftime" : channels[row.source_channel];
}
export function weekly(rows:Hot[],now=new Date()){
  const start=new Date(now);
  start.setHours(0,0,0,0);
  start.setDate(start.getDate()-(start.getDay()+6)%7);
  const recent=rows.filter(row=>{
    if(!row.published_at)return false;
    const date=new Date(row.published_at.slice(0,10)+"T00:00:00");
    return date>=start && date<=now;
  });
  const tags=new Map<string,number>(), music=new Map<string,number>();
  for(const row of recent){
    const m=observation(row);
    const text=m?.video_title??m?.title;
    if(typeof text==="string")for(const tag of new Set(text.match(/#[\p{L}\p{M}\p{N}_]+/gu)))
      tags.set(tag,(tags.get(tag)??0)+1);
    const song=m?.music_title??m?.bgm_title;
    if(typeof song==="string"&&song.trim())music.set(song,(music.get(song)??0)+1);
  }
  const popular=(items:Map<string,number>)=>Array.from(items).sort((a,b)=>b[1]-a[1]).slice(0,10);
  const top=recent.filter(r=>r.source_channel==="tts_api" && r.gmv!=null && Number(r.gmv)>0)
    .sort((a,b)=>Number(b.gmv)-Number(a.gmv) || (b.orders??-1)-(a.orders??-1)).slice(0,10);
  return {top,tags:popular(tags),music:popular(music)};
}
export function recommendation(row:Hot,job?:DownloadJob) {
  const same=job?.project_id===row.project_id && job.status==="succeeded" && job.requested_item_id===row.id;
  const ref=row.asset_version_id || (same ? job.asset_id : undefined);
  const params=new URLSearchParams({tab:row.recommended_mode,projectId:row.project_id});
  if(ref)params.set("refAssetId",ref);
  else params.set("researchItemId",row.id);
  return "/studio?"+params;
}

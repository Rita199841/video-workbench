"use client";

import { Alert, Button, Spin } from "antd";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { assetApi } from "../assets/api";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import type { LiveSession } from "../video-tools/live-host";
import { studioPath, type StudioTab } from "./logic";

// Resolve non-daily work only when the user requests a review. A plain
// project overview has counts but cannot identify the right video version.
async function locate(session:LiveSession, pid:string, tab:StudioTab, signal:AbortSignal) {
  const api=assetApi(session.call);
  for(let offset=0;;offset+=50) {
    signal.throwIfAborted();
    const page=await api.scripts(pid, tab==="mix"?"track_a":"storyboard", "", offset, 50);
    for (const item of page.items) {
      signal.throwIfAborted();
      const target=studioPath(pid,tab,item.asset_version_id);
      if (tab==="mix") {
        const run=await session.decodeVersion(item.research_item_id,item.run_id);
        if(run.route!=="A" || run.code!==0)continue;
        for(let start=0;;start+=10) {
          const mixes=await session.mixes(item.run_id,start,signal);
          const row=mixes.items.find(m=>m.status==="waiting_review"&&!m.review_decision);
          if(row)return target+"&runId="+item.run_id+"&mixId="+row.id;
          if(!mixes.has_more)break;
        }
      } else {
        for(let start=0;;start+=10) {
          const {runs}=await session.renders(item.run_id,start,10,signal);
          const row=runs.find(r=>(r.review_status??r.status)==="waiting_review");
          if(row)return target+"&renderId="+row.id;
          if(runs.length<10)break;
        }
      }
    }
    if(!page.items.length || offset+page.items.length>=page.total)break;
  }
  throw Error("当前没有可定位的待审成片，请核对最新审核状态。");
}

export function PendingReview({tab}:{tab:StudioTab}) {
  const {session,project:{id}}=useVideoTools();
  const router=useRouter();
  const [error,fail]=useState("");
  useEffect(()=>{
    const ctrl=new AbortController();
    locate(session,id,tab,ctrl.signal).then(target=>{
      if(!ctrl.signal.aborted)router.replace(target);
    }).catch(e=>{if(!ctrl.signal.aborted)fail(e.message||"查找成片失败")});
    return ()=>ctrl.abort();
  },[session,id,tab,router]);
  return <div className="v15-page">
    <div className="v15-head"><h1>成片审核</h1>
      <Button onClick={()=>router.replace(studioPath(id,tab))}>返回制作</Button></div>
    {error ? <Alert type="warning" title={error}/> : <div className="v15-line"><Spin size="small"/>正在定位待审核的成片…</div>}
  </div>;
}

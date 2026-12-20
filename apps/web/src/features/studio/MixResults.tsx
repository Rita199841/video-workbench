import { Alert, Button, Spin } from "antd";
import { useEffect, useRef, useState } from "react";

import type { MixPage } from "../video-tools/live-host";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import { MixPanel } from "../viral-clone/MixPanel";
import { mixStatus } from "../viral-clone/MixReview";
import { DeliveryLinks } from "./DeliveryLinks";
import type { Batch, Preflight } from "./logic";

type Props = {
  run: Preflight; historical:boolean; batch?:Batch; target?:string;
  setActive:(active:boolean)=>void;
};

export function MixResults({run, historical, batch, target, setActive}:Props) {
  const {session, project} = useVideoTools();
  const [selected, select] = useState(target);
  const [refresh, reload] = useState(0);
  const [page, setPage] = useState<MixPage>();
  const [issue, error] = useState("");
  const [offset, setOffset] = useState(0);
  const anchor = useRef<HTMLElement>(null);
  useEffect(() => {
    if (batch) {
      setOffset(0);
      anchor.current?.scrollIntoView({behavior:"smooth", block:"nearest"});
    }
  }, [batch]);
  useEffect(() => {
    const controller = new AbortController();
    const {signal} = controller;
    let timer: number;
    async function load() {
      try {
        const result = await session.mixes(run.id,offset,signal);
        if (signal.aborted) return;
        if (result.items.some(row=>row.project_id!==project.id || row.run_id!==run.id)) {
          throw new Error("成片与预检记录不一致。");
        }
        const pending = result.items.some(row=>row.status==="running" || row.status==="queued");
        setPage(result);
        setActive(pending);
        if (pending) timer = window.setTimeout(load,2200);
      } catch (e) {
        if (!signal.aborted) error(e instanceof Error ? e.message : "获取成片失败。");
      }
    }
    error("");
    void load();
    return () => {controller.abort(); window.clearTimeout(timer);};
  }, [run.id,project.id,session,batch,offset,refresh,setActive]);
  function close() {
    select(undefined);
    reload(n=>n+1);
  }
  return <section ref={anchor} className="v15-panel studio-card">
    <div className="studio-line">
      <h2><span>4</span>成片审核<small>预检 v{run.version}{batch && " · 已提交 "+batch.generated+"/"+batch.requested+" 条"}</small></h2>
      <div className="studio-actions">
        {offset > 0 && <Button size="small" onClick={()=>setOffset(offset-10)}>较新</Button>}
        {page?.has_more && <Button size="small" onClick={()=>setOffset(offset+10)}>更早</Button>}
        <Button size="small" onClick={()=>reload(n=>n+1)}>刷新</Button>
      </div>
    </div>
    {batch?.reason && <Alert title={batch.reason} type="warning" />}
    {issue ? <Alert title={issue} type="warning" /> : !page ? <Spin size="small" /> :
      page.items.length ? <div className="studio-outputs">
        {page.items.map(row=>{
          const picked = !!row.output_version_id && row.output_version_id===page.selected_output_version_id;
          return <article key={row.id}>
            <div className="studio-line">
              <strong>混剪 v{row.version}</strong>
              <span className={picked ? "studio-flag" : row.status==="failed" ? "studio-warning" : "v15-muted"}>
                {picked ? "已选定" : mixStatus(row)}
              </span>
            </div>
            <small className="v15-muted">{row.shots.length} 段 · {(row.frame_count/30).toFixed(1)} 秒</small>
            {row.error && <small className="studio-warning">{row.error}</small>}
            {picked && <DeliveryLinks outputId={row.output_version_id!} />}
            <Button disabled={row.status!=="waiting_review"} onClick={()=>select(row.id)}>
              {row.review_decision || historical || project.role==="member" ? "预览与记录" : "预览与审核"}
            </Button>
          </article>;
        })}
      </div> : <small className="v15-muted">{page.blocked_reason || "此预检暂无成片"}</small>}
    {selected && <MixPanel session={session} run={run} historical={historical} initialMixId={selected}
      close={close} back={close}/>}
  </section>;
}

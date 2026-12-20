"use client";

import { Alert, Button, Drawer, Popconfirm, Skeleton, Switch, Tag } from "antd";
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import { projectUrl } from "./api";
import { type Automation, automations, taskNames } from "./automation";
import { batchStates } from "./daily";
import { ShellIcon } from "./ShellIcon";

export function AutomationButton() {
  const {session, project} = useVideoTools();
  const api = useMemo(()=>automations(session,project.id),[session,project.id]);
  const [open,show] = useState(false);
  const [tasks,set] = useState<Automation[]>();
  const [busy,working] = useState(false);
  const [tick,refresh] = useState(0);
  const [error,fail] = useState("");
  const [message,notify] = useState("");
  const [unavailable,offline] = useState(false);
  useEffect(()=>{
    if (busy) return;
    const abort = new AbortController();
    async function read(){
      try {
        const rows = await api.list(abort.signal);
        if(!abort.signal.aborted) { set(rows); offline(false); }
      } catch { if(!abort.signal.aborted) offline(true); }
    }
    void read();
    const timer = open ? setInterval(read, 6000) : undefined;
    return ()=>{abort.abort();clearInterval(timer)};
  },[api,open,tick,busy]);
  async function change(row: Automation, run = false) {
    working(true); fail(""); notify("");
    try {
      if(run) {
        const job = await api.run(row.task);
        notify(taskNames[row.task]+" · "+(batchStates[job.status] || job.status));
      } else {
        const updated = await api.enable(row.task,!row.enabled);
        set(rows=>rows?.map(item=>item.task===row.task ? updated : item));
      }
    } catch(e) { fail(e instanceof Error ? e.message : "操作失败，请核对自动化规则。"); }
    finally { working(false); }
  }
  const writable = project.role !== "member";
  return <>
    <Button className="v15-auto" icon={<ShellIcon name="configure"/>} onClick={()=>show(true)}>
      自动化 <b>{unavailable ? "!" : tasks?.filter(t=>t.enabled).length ?? "…"}</b>
    </Button>
    <Drawer title="自动化" size={456} open={open} onClose={()=>show(false)}>
      <div className="v15-stack">
        {unavailable && <Alert type="warning" title="暂时无法读取自动化状态" action={<Button onClick={()=>refresh(tick+1)}>刷新</Button>}/>}
        {error && <Alert type="error" title={error}/>}
        {message && <Alert type="success" title={message}/>}
        {!tasks && !unavailable && <Skeleton active/>}
        {tasks?.map(row=>{
          const last = row.last_run;
          const name = taskNames[row.task];
          const collect = row.task==="collection";
          return <section key={row.task} className="v15-panel v15-stack">
            <div className="v15-head"><h3>{name}</h3>
              {writable ? <Switch aria-label={name} checked={row.enabled} disabled={busy || unavailable} onChange={()=>change(row)}/> :
                <Tag>{row.enabled ? "已开启" : "已关闭"}</Tag>}</div>
            <div>每天 {row.run_time_local} · {row.timezone}
              <p className="v15-muted">{collect ? "按采集规则运行，可能消耗 Sorftime 积分" : "每日上限 "+row.config.daily_mix_quota+" 条，素材冷却 "+row.config.asset_cooldown_days+" 天"}</p>
              {row.enabled && (row.next_run_at ? "下次执行 "+new Date(row.next_run_at).toLocaleString("zh-CN",{timeZone:row.timezone}) : "暂无下一次执行，请检查配额")}
            </div>
            <div className="v15-head"><span className="v15-muted">{last ? last.batch_date+" · "+(batchStates[last.status]||last.status) : "暂无运行记录"}</span>
              {writable && <Popconfirm title={"立即执行"+name+"？"} description={collect ? "将按项目配置采集，可能消耗积分。" : "将使用项目素材进行混剪。"}
                okText="确认执行" cancelText="取消" onConfirm={()=>change(row,true)}>
                <Button disabled={busy || unavailable || ["queued","running"].includes(last?.status??"")}>立即执行</Button>
              </Popconfirm>}</div>
            {last?.warnings.map((warning,i)=><span className="v15-muted" key={i}>{warning}</span>)}
          </section>;
        })}
        <Link onClick={()=>show(false)} href={projectUrl("/orchestrator?tab=daily",project.id)}>查看规则与运行记录 →</Link>
      </div>
    </Drawer>
  </>;
}

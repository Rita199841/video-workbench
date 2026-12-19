"use client";

import { Alert, Button, Empty } from "antd";
import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";

import { useVideoTools } from "../video-tools/VideoToolsProvider";
import type { Asset } from "../video-tools/types";
import type { DecodeRun, Source } from "../video-tools/live-host";
import { channels, projectUrl } from "../workbench/api";
import { SorftimePool } from "./SorftimePool";
import { MixPanel } from "./MixPanel";

export function SourceList({ onFetch, chooseSource, automatic, area, source, reference, references, select, refresh, onRefresh }: {
  onFetch: () => void; chooseSource: (row: Source) => void;
  automatic: Set<string>; area: "a" | "research"; source: ReactNode; reference?: Asset; references: Asset[];
  select: (a: Asset) => void; refresh: number; onRefresh: () => void;
}) {
  const { project, session, busy, execute } = useVideoTools();
  const [item, setItem] = useState<Source>();
  const [run, setRun] = useState<DecodeRun>();
  const [mixing, open] = useState<DecodeRun>();
  const [error, fail] = useState("");
  const version = reference?.versionId;
  useEffect(() => {
    let active = true;
    setItem(undefined); setRun(undefined); fail("");
    if (!version) return;
    session.boundSource(project.id, version).then(async row => {
      if (!active || row.asset_version_id !== version || row.project_id !== project.id) return;
      setItem(row);
      if (area === "a") {
        const current = await session.latestDecode(row.id);
        if (active && current?.asset_version_id === version && current.item_id === row.id) setRun(current);
      }
    }).catch(() => { if (active) fail("参考记录读取失败，请重新核对来源。"); });
    return () => { active = false; };
  }, [area, project.id, session, version, refresh]);

  function path(route: string) {
    return projectUrl(route,project.id) + "&refAssetId=" + reference?.id;
  }
  async function history(current: DecodeRun) {
    const id = current.previous_a_run_id;
    if (!id) return;
    const prior = await execute(() => session.decodeVersion(current.item_id, id), { refreshProject: false });
    if (prior?.id === id && prior.route === "A" && prior.item_id === current.item_id &&
        prior.asset_version_id === version && prior.version < current.version) open(prior);
  }
  const close = () => { open(undefined); onRefresh(); };
  return <div className="tb-library">
    <aside className="tb-source">{source}</aside>
    <section className="tb-block">
      {area==="research" && <SorftimePool key={project.id} refresh={refresh} onFetch={onFetch} choose={chooseSource}/>}
      <div className="vt-row"><h2>{area === "a" ? "A 线 · 本地素材混剪" : "参考文件与归因拆解"}</h2>
        <span className="vt-muted">已绑定 {references.length} 条参考</span>
      </div>
      <div className="tb-files">
        {references.map(asset => <button key={asset.versionId} disabled={busy} type="button"
          aria-pressed={asset.versionId === version} onClick={() => select(asset)}>
          <strong>{asset.name}</strong><small>{asset.durationSec.toFixed(1)} 秒 · {asset.versionId.slice(0,8)}</small>
        </button>)}
      </div>
      {error && <Alert type="error" title={error}/>}
      {!reference ? <Empty description="先从左侧选择参考或登记来源并补充 MP4" /> : <>
        <div className="vt-row"><h3>{reference.name}</h3>
          {item && item.asset_version_id === version && <span className="wb-tag">{automatic.has(item.id) ? "今日自动抓取" : channels[item.source_type]}</span>}
        </div>
        {area === "research" ? <>
          <p>在左侧逐镜记录画面、台词和归因证据，再选择制作方式。仅供参考的视频不会用作成片素材。</p>
          <div className="vt-inline">
            <Link className="wb-link" href={path("/tools/local-mix")}>A · 本地素材混剪 ↗</Link>
            <Link className="wb-link" href={path("/tools/viral-clone")}>B · 爆款视频复刻 ↗</Link>
          </div>
        </> : run && run.asset_version_id === version ? <>
          <div className="vt-row"><strong>配片预检 v{run.version} · {run.segments.length} 段</strong>
            <span>{run.code === 3 ? "待补素材" : "库存检查通过"}</span></div>
          {run.segments.map((seg, i) => <div className="tb-line" key={i}>
            <b>{i+1} · {seg.role}</b><span>{seg.text}</span>
            <span className={seg.mix_ok ? "tb-source-note" : "vt-danger"}>
              {seg.mix_ok ? seg.candidates + " 个候选" : seg.reason} · 需 {seg.need_ms/1000} 秒
            </span>
          </div>)}
          <div className="vt-inline">
            {run.route === "A" ? <Button type="primary" onClick={()=>open(run)}>打开配片、成片与版本审核</Button> :
              run.route === "B" ? <Link className="wb-link" href={path("/tools/viral-clone")+"&handoff="+run.item_id}>恢复 B 线承接 ↗</Link> :
              <span>在左侧「归因拆解与分流」确认制作路线。</span>}
            {run.previous_a_run_id && <Button disabled={busy} onClick={()=>history(run)}>历史混剪</Button>}
          </div>
        </> : <p>从左侧「归因拆解与分流」录入口播分段、选择可剪辑素材并预检。确认后可配片、制作及逐版审核。</p>}
      </>}
      {mixing && mixing.asset_version_id === version && <MixPanel key={mixing.id} run={mixing} session={session}
        historical={mixing.id !== run?.id} previous={()=>history(mixing)} back={close} close={close}/>}
    </section>
  </div>;
}

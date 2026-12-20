"use client";

import { Alert, Table } from "antd";
import { useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import { count, type ResultRow } from "./analytics";
import { observation, type Hot } from "./hotspots";
import { loadWindow, snapshotWindow, type TimeWindow } from "./metrics";

type Props = {
  snapshotId:string; windowKey:string; category?:string; creator?:string; rows?:Hot[];
};

// Reading a dashboard row never promotes a video, binds a file, or grants download rights.
export function SnapshotDrill({snapshotId, windowKey, category, creator, rows}: Props) {
  const { session, project } = useVideoTools();
  const creatorId = useSearchParams().get("creatorId");
  const [data, set] = useState<{videos: ResultRow[]; currency:string}>();
  const [error, fail] = useState("");
  useEffect(() => {
    const ctrl = new AbortController();
    const api = session.analytics(project.id);
    set(undefined); fail("");
    async function load() {
      const list = await api.list();
      const anchor = list.find(s => s.id === snapshotId);
      if (!anchor) throw Error("当前项目中找不到对应的 TTS 快照。");
      const window: TimeWindow = windowKey === "7" || windowKey === "14" || windowKey === "30" ? windowKey : "all";
      const selected = snapshotWindow(list, anchor, window);
      const videos = await loadWindow(api, selected, ctrl.signal);
      if (!ctrl.signal.aborted) set({videos, currency:anchor.currency});
    }
    void load().catch(e => { if (!ctrl.signal.aborted) fail(e.message); });
    return () => ctrl.abort();
  }, [session, project.id, snapshotId, windowKey]);
  if (error) return <Alert type="warning" title={error}/>;
  if (!data || !rows) return null;
  const known = new Set(rows.filter(r => r.source_channel === "tts_api").map(r => observation(r)?.video_id));
  const normalized = (value?:string | null) => (value || "").trim().toLowerCase();
  const extra = data.videos.filter(v => !known.has(v.video_id) && (
    category !== undefined ? normalized(v.category) === normalized(category) :
    creatorId ? v.author_id === creatorId : normalized(v.author_name || v.author_id).replace(/^@/, "").trim() === normalized(creator).replace(/^@/, "").trim()
  ));
  if (!extra.length) return null;
  return <section className="v15-panel v15-stack">
    <div className="v15-head"><h3>快照内尚未入池的匹配视频 · {extra.length}</h3>
      <small className="v15-muted">仅供查看，可在官方快照的四榜中选择符合条件的视频入池。</small>
    </div>
    <Table<ResultRow> rowKey="video_id" size="small" dataSource={extra} pagination={extra.length > 5 ? {pageSize:5,showSizeChanger:false} : false}
      columns={[
        {title:"视频", ellipsis:true, render:(_,v) => v.video_title || v.video_id},
        {title:"达人", dataIndex:"author_name", ellipsis:true, render:v => v || "—"},
        {title:"GMV · "+data.currency, dataIndex:"gmv", render:v => v == null ? "—" : Number(v).toLocaleString("zh-CN",{minimumFractionDigits:2,maximumFractionDigits:2})},
        {title:"单量", dataIndex:"sku_orders", render:count}, {title:"播放", dataIndex:"views", render:count},
      ]}/>
  </section>;
}

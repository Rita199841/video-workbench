"use client";

import { Alert, Button, Input, Select } from "antd";
import { useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { canEdit, validUrl } from "../video-tools/host-adapter";
import { Icon } from "../video-tools/Scene";
import type { Asset } from "../video-tools/types";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import type { Channel } from "../workbench/api";
import { ResearchPanel } from "./ResearchPanel";

import { TrackBWorkspace } from "../track-b/TrackBWorkspace";
import { SourceList } from "./SourceList";
import "../track-b/track-b.css";

type Area = "a" | "b" | "research";

export function ViralCloneWorkspace({area = "b"}: {area?: Area}) {
  const refId = useSearchParams().get("refAssetId");
  return <SourceForm key={area + refId} area={area} refId={refId} />;
}

function SourceForm({ area, refId }: {area: Area; refId: string | null}) {
  const { project, host, session, busy, execute } = useVideoTools();
  const references = project.assets.filter(asset => asset.projectId === project.id &&
    asset.referenceUrl && asset.scope === "reference_only");
  const initial = refId === null ? references[0] : references.find(asset => asset.id === refId);
  const [poolVersion, refreshPool] = useState(0);
  const [refresh, reload] = useState(0);
  const onRefresh = () => reload(n => n+1);
  const [channel, setChannel] = useState<Channel>("manual_url");
  const [referenceVersion, setReferenceVersion] = useState(initial?.versionId);
  const [url, setUrl] = useState(initial?.referenceUrl ?? "");
  const upload = useRef<HTMLInputElement>(null);

  const reference = references.find(asset => asset.versionId === referenceVersion && asset.referenceUrl === url);
  const ready = reference && validUrl(url) ? reference : undefined;

  function bind(asset: Asset) {
    setReferenceVersion(asset.versionId);
    setUrl(asset.referenceUrl ?? "");
  }

  async function uploadMp4(file: File) {
    const asset = await execute(async () => {
      // Complete-upload binds an existing unbound research item by normalized URL.
      if (channel === "viral_pool") await session.registerSource(project.id, url, undefined, channel);
      return host.bindReference(project.id, url, file);
    });
    if (asset) bind(asset);
  }

  const [automatic, setAutomatic] = useState(new Set<string>());
  useEffect(() => {
    if (area !== "research") return;
    let active = true;
    session.workbench(project.id).morning()
      .then(data => { if (active) setAutomatic(new Set(data.new_item_ids)); })
      .catch(() => { if (active) setAutomatic(new Set()); });
    return () => { active = false; };
  }, [area, session, project.id, refresh]);

  const source = <section className="tb-block">
            <div className="vt-row"><h3>结构参考</h3><span className="vt-muted">仅供拆解</span></div>
            <div>
              <label className="vt-label" htmlFor="vt-url">参考链接（仅作来源记录）</label>
              <Input id="vt-url" type="url" value={url} placeholder="https://" disabled={busy}
                status={url && !validUrl(url) ? "error" : undefined}
                onChange={event => {
                  setUrl(event.target.value.trim());
                  setReferenceVersion(undefined);
                }} />
            </div>
            <div>
              <label className="vt-label" htmlFor="vt-reference">绑定参考 MP4</label>
              <div className="vt-stack" style={{ gap: 8 }}>
                <Select id="vt-reference" placeholder="从项目选择参考文件"
                  allowClear value={reference?.versionId} disabled={busy}
                  options={references.map(asset => ({ value: asset.versionId,
                    label: asset.name + " · " + asset.versionId.slice(0, 8) }))}
                  onChange={value => {
                    const asset = references.find(item => item.versionId === value);
                    if (asset) bind(asset);
                    else setReferenceVersion(undefined);
                  }} />
                <input ref={upload} type="file" hidden accept=".mp4,video/mp4" onChange={event => {
                  const file = event.target.files?.[0];
                  event.target.value = "";
                  if (file) void uploadMp4(file);
                }} />
                <Button block icon={<Icon name="upload" />} onClick={() => upload.current?.click()}
                  disabled={!validUrl(url) || busy || !canEdit(project.role)}>手动上传 MP4</Button>
              </div>
            </div>
            {session && <ResearchPanel poolVersion={poolVersion} automatic={automatic} key={reference?.versionId ?? "new"} area={area} onRefresh={onRefresh} channel={channel} setChannel={setChannel} session={session} url={url} reference={ready}
              onSelect={value => { setUrl(value); setReferenceVersion(undefined); }} />}
            {!ready && <Alert type="warning" title={refId && !initial ? "参考素材无效或不属于本项目" : "等待绑定参考 MP4"}
              description="只登记来源不会启动制作。外部视频分析另有限额。" />}
          </section>;
  const shared = { automatic, source, reference: ready, refresh, onRefresh };
  return area === "b" ? <TrackBWorkspace {...shared} /> :
    <SourceList {...shared} area={area} onFetch={()=>refreshPool(n=>n+1)}
      chooseSource={row=>{
        const asset=references.find(a=>a.versionId===row.asset_version_id);
        setChannel(row.source_type);
        if(asset) bind(asset);
        else {setUrl(row.source_url);setReferenceVersion(undefined);}
      }} references={references} select={bind}/>;
}

"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import { TitleWorkspace } from "../titles/TitleLibrary";
import { MediaLibrary } from "./MediaLibrary";
import { ScriptLibrary } from "./ScriptLibrary";

const tabs = { media: "素材库", scripts: "脚本库", titles: "标题库" };

export function AssetLibrary() {
  const { session, project, busy, execute } = useVideoTools();
  const params = useSearchParams();
  const tab = params.get("tab");
  const current = tab && Object.hasOwn(tabs, tab) ? tab : "media";
  const outputId = params.get("outputId") || undefined;
  return <div className="v15-page al-page">
    <header className="v15-head">
      <h1>资产库</h1>
      <nav className="v15-tabs" aria-label="资产类型" role="tablist">
        {Object.entries(tabs).map(([key, label]) => <Link key={key} className="v15-tab"
          href={"/assets?" + new URLSearchParams({ tab: key, projectId: project.id })}
          role="tab" aria-selected={current === key}>{label}</Link>)}
      </nav>
    </header>
    {current === "media" ? <MediaLibrary/> : current === "scripts" ? <ScriptLibrary/> :
      <TitleWorkspace key={outputId} inline {...{ session, project, outputId, execute }} disabled={busy}/>}
  </div>;
}

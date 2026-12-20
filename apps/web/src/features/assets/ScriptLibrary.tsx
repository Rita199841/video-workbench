import { Alert, App, Button, Drawer, Empty, Input, Pagination, Select, Skeleton } from "antd";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { canEdit } from "../video-tools/host-adapter";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import { assetApi, scriptSources, studioUrl, type ScriptRow, type Scripts, type Source } from "./api";

function textFrom(value: unknown, fields: string[]) {
  if (!value || typeof value !== "object") return "";
  const values = fields.map(key => (value as Record<string, unknown>)[key])
    .filter((v): v is string => typeof v === "string" && !!v.trim());
  return Array.from(new Set(values)).join(" · ");
}

function scriptLines({ content }: ScriptRow) {
  const rows = Array.isArray(content) ? content : Array.isArray(content.shots) ? content.shots : [];
  return {
    intro: textFrom(content, ["hook", "summary", "adaptation"]),
    shots: rows.map(row => ({
      heading: textFrom(row, ["role", "purpose"]),
      text: textFrom(row, ["text", "voiceover", "dialogue", "subtitle"]),
      visual: textFrom(row, ["visual", "technique", "transition"]),
    })),
  };
}

const pageSize = 6;

export function ScriptLibrary() {
  const { project, session } = useVideoTools();
  const writable = canEdit(project.role);
  const router = useRouter();
  const { message } = App.useApp();
  const [data, setData] = useState<Scripts>();
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  const [source, setSource] = useState<Source>();
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(1);
  const [preview, setPreview] = useState<ScriptRow>();
  const [starting, setStarting] = useState<string>();
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);
  useEffect(() => {
    let current = true;
    setError(""); setData(undefined);
    const timer = setTimeout(() => {
      assetApi(session.call).scripts(project.id, source, query, (page - 1) * pageSize, pageSize).then(result => {
        if (current) setData(result);
      }).catch(e => {
        if (current) setError(e instanceof Error ? e.message : "脚本读取失败。");
      });
    }, query ? 250 : 0);
    return () => { current = false; clearTimeout(timer); };
  }, [project.id, session, source, query, page, revision]);

  async function openStudio(item: ScriptRow) {
    if (!writable || request.current) return;
    const controller = new AbortController();
    request.current = controller;
    setStarting(item.run_id);
    try {
      let analysisId: string | undefined;
      // A script index row contains the storyboard run, but not its owning analysis.
      // Match both IDs before navigating so we never carry a different locked version.
      if (item.source === "storyboard") {
        for (let offset = 0; !controller.signal.aborted; offset += 20) {
          const rows = await session.studioStories(project.id, item.asset_version_id, offset, controller.signal);
          const row = rows.find(r => r.id === item.run_id && r.latest.id === item.script_version_id);
          if (row) { analysisId = row.analysis_id; break; }
          if (rows.length < 20) break;
        }
      }
      if (!controller.signal.aborted) router.push(studioUrl(project.id, item, analysisId));
    } catch (e) {
      if (!controller.signal.aborted) message.error(e instanceof Error ? e.message : "带入制作失败，请刷新后重试。");
    } finally {
      request.current = null;
      setStarting(undefined);
    }
  }

  const name = (row: ScriptRow) => project.assets.find(asset => asset.versionId === row.asset_version_id)?.name ??
    "参考片 " + row.asset_version_id.slice(0, 8);
  const action = (row: ScriptRow) => writable && <Button type="primary" loading={starting === row.run_id}
    disabled={!!starting} onClick={() => openStudio(row)}>带入制作</Button>;
  const lines = preview && scriptLines(preview);

  return <>
    <section className="v15-panel al-toolbar">
      <label htmlFor="al-source">脚本来源</label>
      <Select id="al-source" className="al-source" value={source ?? ""} options={[
        { value: "", label: "全部来源" }, ...Object.entries(scriptSources).map(([value, label]) => ({ value, label })),
      ]} onChange={value => { setPage(1); setSource(value ? value as Source : undefined); }}/>
      <span className="al-grow v15-muted">{data && "共 " + data.total + " 份"}</span>
      <Input aria-label="搜索脚本" className="al-search" allowClear placeholder="搜索脚本关键词" value={query}
        onChange={event => { setPage(1); setQuery(event.target.value); }}/>
    </section>
    {error ? <Alert type="error" title={error} action={<Button onClick={() => setRevision(v => v + 1)}>重试</Button>}/> :
      !data ? <Skeleton active/> : !data.items.length ? <Empty description={query || source ? "没有符合筛选条件的脚本" :
        "暂无脚本。选定混剪方案、确认分析或锁定分镜后可在这里复用。"}/> :
        <div className="al-scripts">{data.items.map(row => {
          const { intro, shots } = scriptLines(row);
          return <article className="v15-panel al-script" key={row.source + row.run_id}>
            <div className="al-toolbar"><span className="al-badge">{scriptSources[row.source]}</span>
              <span className="v15-muted">{shots.length} 段{row.version && " · v" + row.version}</span>
            </div>
            <strong title={name(row)}>{name(row)}</strong>
            <p>{intro || shots.map(shot => shot.text || shot.visual).filter(Boolean).join(" · ")}</p>
            <div className="al-actions"><Button onClick={() => setPreview(row)}>查看脚本</Button>{action(row)}</div>
          </article>;
        })}</div>}
    {!!data && data.total > pageSize && <Pagination align="end" current={page} onChange={setPage}
      total={data.total} pageSize={pageSize} showSizeChanger={false}/>}
    {preview && lines && <Drawer open size={548} onClose={() => setPreview(undefined)}
      title={scriptSources[preview.source] + " · " + name(preview)} extra={action(preview)}>
      {lines.intro && <p>{lines.intro}</p>}
      {lines.shots.map((shot, i) => <div key={i} className="al-shot">
        <strong>{i + 1}　{shot.heading}</strong>
        {shot.text && <p>{shot.text}</p>}
        {shot.visual && <p className="v15-muted">{shot.visual}</p>}
      </div>)}
    </Drawer>}
  </>;
}

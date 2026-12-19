"use client";

import { App, Button, Checkbox, Col, Form, Input, InputNumber, Modal, Row, Select } from "antd";
import Link from "next/link";
import { channels, projectUrl, type Channel } from "../workbench/api";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { canEdit, validUrl } from "../video-tools/host-adapter";
import type { DecodeRun, Evidence, LiveSession, Observation, Source } from "../video-tools/live-host";
import type { Asset } from "../video-tools/types";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import { VideoAnalysis } from "./VideoAnalysis";
import { DecodePanel } from "./DecodePanel";

const pageSize = 50;

interface Props {
  automatic: Set<string>;
  area: "a" | "b" | "research";
  poolVersion: number;
  onRefresh: () => void;
  channel: Channel;
  setChannel: (channel: Channel) => void;
  session: LiveSession;
  url: string;
  reference?: Asset;
  onSelect: (url: string) => void;
}

interface Sheet {
  id: string;
  video: Blob;
  asset: Asset;
  versions: Evidence[];
}

export function ResearchPanel({ poolVersion, automatic, area, onRefresh, session, url, reference, onSelect, channel, setChannel }: Props) {
  const router = useRouter();
  const { project, busy, execute } = useVideoTools();
  const { message } = App.useApp();
  const [recent, setRecent] = useState<Source>();
  const [duplicate, setDuplicate] = useState(false);
  const [waiting, setWaiting] = useState<Source[]>([]);
  const [hasMore, setHasMore] = useState(false);
  const [sheet, setSheet] = useState<Sheet>();
  const [analysis, setAnalysis] = useState<{ versionId: string; itemId: string; decode?: DecodeRun }>();
  const [decode, setDecode] = useState<{ sheet: Sheet; source: Source; run: DecodeRun | null }>();
  const [refresh, setRefresh] = useState(0);

  useEffect(() => {
    let active = true;
    session.waitingSources(project.id, 0, pageSize + 1).then(rows => {
      if (!active) return;
      setWaiting(rows.slice(0, pageSize));
      setHasMore(rows.length > pageSize);
    }).catch(() => { if (active) message.warning("待补充列表暂不可用。"); });
    return () => { active = false; };
  }, [session, project.id, reference?.versionId, refresh, message, poolVersion]);

  async function moreWaiting() {
    const page = await execute(
      () => session.waitingSources(project.id, waiting.length, pageSize + 1),
      { refreshProject: false },
    );
    if (!page) return;
    const seen = new Set(waiting.map(row => row.id));
    setWaiting([...waiting, ...page.slice(0, pageSize).filter(row => !seen.has(row.id))]);
    setHasMore(page.length > pageSize);
  }

  // The URL only points at the reference. Its current B handoff is owned by the server.
  const handoffId = useSearchParams().get("handoff");
  const versionId = reference?.versionId;
  useEffect(() => {
    setRecent(undefined);
    setDuplicate(false);
    if (!versionId) return;
    let active = true;
    session.boundSource(project.id, versionId).then(row => {
      if (active) {
        setRecent(row);
        setChannel(row.source_type);
      }
    }).catch(() => { if (active) message.warning("参考来源暂不可用，请核对登记记录。"); });
    return () => { active = false; };
  }, [versionId, url, project.id, session, setChannel, message]);

  useEffect(() => {
    if (area !== "b" || !handoffId || !versionId) return;
    let active = true;
    session.handoff(handoffId).then(run => {
      if (active && run?.route === "B" && run.item_id === handoffId && run.asset_version_id === versionId) {
        setAnalysis({ versionId, itemId: handoffId, decode: run });
      }
    }).catch(() => { if (active) message.warning("上次承接不可用，请重新核对参考与预检。"); });
    return () => { active = false; };
  }, [session, versionId, handoffId, message, area]);

  function linkHandoff(itemId?: string) {
    const next = new URL(window.location.href);
    if (itemId && reference) {
      next.searchParams.set("refAssetId", reference.id);
      next.searchParams.set("handoff", itemId);
    } else {
      next.searchParams.delete("handoff");
    }
    window.history.replaceState(null, "", next);
  }

  const editor = canEdit(project.role);
  function sourceForPanel() {
    if (editor) return session.registerSource(project.id, url, reference?.versionId, channel).then(row => {
      setRecent(row);
      onRefresh();
      setDuplicate(waiting.some(item => item.id === row.id) || row.source_type !== channel);
      return row;
    });
    if (!reference) throw new Error("仅项目编辑或管理员可登记来源。");
    return session.boundSource(project.id, reference.versionId);
  }

  async function openAnalysis() {
    if (!reference) return;
    const row = await execute(sourceForPanel,
      { refreshProject: false });
    if (!row) return;
    if (row.project_id !== project.id || row.asset_version_id !== reference.versionId) {
      message.error("参考版本已变更，请重新选择。");
      return;
    }
    const run = await execute(() => session.handoff(row.id), { refreshProject: false });
    if (run === undefined) return;
    if (run && (run.route !== "B" || run.item_id !== row.id || run.asset_version_id !== reference.versionId)) {
      message.error("承接版本已变更，请重新核对。");
      return;
    }
    if (run) linkHandoff(row.id);
    setAnalysis({ versionId: reference.versionId, itemId: row.id, decode: run ?? undefined });
  }

  async function register(preflight = false) {
    const result = await execute(async () => {
      const row = await sourceForPanel();
      setRefresh(n => n + 1);
      if (!reference) return { row };
      if (row.project_id !== project.id || row.asset_version_id !== reference.versionId) {
        throw new Error("参考版本已变更，请重新选择。");
      }
      const [video, versions, run] = await Promise.all([
        session.fetchVideo(reference.versionId), session.versions(row.id),
        preflight ? session.latestDecode(row.id) : null,
      ]);
      if (run && (run.item_id !== row.id || run.asset_version_id !== reference.versionId)) {
        throw new Error("预检记录与当前参考不匹配，请刷新。");
      }
      return { row, sheet: { id: row.id, asset: reference, video, versions }, run };
    }, { refreshProject: false });
    if (!result) return;
    if (result.sheet && preflight) {
      setDecode({ sheet: result.sheet, source: result.row, run: result.run });
    } else if (result.sheet) {
      setSheet(result.sheet);
    } else if (result.row.asset_version_id) {
      message.info("该链接已有参考文件，请从项目选择对应的 MP4。");
    }
  }

  return <>
    {editor && <div className="wb-source">
      <div role="group" aria-label="参考来源">{(["manual_url","viral_pool"] as const).map(k =>
        <button key={k} type="button" disabled={busy || !!(reference && recent)} aria-pressed={channel === k}
          onClick={() => setChannel(k)}>{channels[k]}</button>)}</div>
      <small>按规范化链接去重，重复登记沿用原入口。替换视频保留历史版本。</small>
    </div>}
    {recent && !reference && <small role="status">{duplicate ? "已匹配已有记录，沿用原入口。" : "来源已登记，可补充 MP4 或进入编排。"}</small>}
    {recent && <div className="wb-source-row"><span className="wb-tag">{automatic.has(recent.id) ? "今日自动抓取" : channels[recent.source_type]}</span>
      <span title={recent.source_url}>{recent.source_url}</span>
      <Link href={projectUrl("/orchestrator",project.id) + "&source=" + recent.id}>去编排 →</Link></div>}
    {area === "b" && <form id="vt-analysis-open" onSubmit={event => {
      event.preventDefault();
      if (!busy && reference && validUrl(url)) void openAnalysis();
    }}>
      <Button type="primary" block disabled={busy || !reference || !validUrl(url)} htmlType="submit">
        AI 智能拆解
      </Button>
    </form>}
    <Button block disabled={busy || !validUrl(url) || (!reference && !editor)}
      onClick={() => register()}>
      {reference ? "打开逐镜拆解" : "保存参考链接"}
    </Button>
    {area === "a" && <Button block disabled={busy || !reference || !validUrl(url)} onClick={() => register(true)}>
      归因拆解与分流
    </Button>}
    {waiting.length > 0 && <Select showSearch={{ optionFilterProp: "label" }}
      aria-label="待补充 MP4 的来源" placeholder={"待补充 MP4（" + waiting.length + "）"}
      disabled={busy} value={null} onChange={(value: string | null) => {
        const row = waiting.find(item => item.id === value);
        if (row) { setChannel(row.source_type); onSelect(row.source_url); }
      }}
      options={waiting.map(item => ({ value: item.id, label: (automatic.has(item.id) ? "今日自动抓取" : channels[item.source_type]) + " · " + item.source_url }))} />}
    {waiting.slice(0,3).map(row => <button className="wb-source-row" type="button" key={row.id}
      onClick={() => { setChannel(row.source_type); onSelect(row.source_url); }}>
      <span className="wb-tag">{automatic.has(row.id) ? "今日自动抓取" : channels[row.source_type]}</span>
      <span title={row.source_url}>{row.source_url}</span>
    </button>)}
    {hasMore && <Button type="link" disabled={busy} onClick={moreWaiting}>加载更多待补充来源</Button>}
    {decode && reference && decode.sheet.asset.versionId === reference.versionId &&
      <DecodePanel key={decode.source.id} session={session} itemId={decode.source.id} asset={reference}
        video={decode.sheet.video} evidence={decode.sheet.versions[0]} initial={decode.run}
        close={() => { setDecode(undefined); onRefresh(); }} openB={() => {
          router.push(projectUrl("/tools/viral-clone",project.id) + "&refAssetId=" + reference.id + "&handoff=" + decode.source.id);
          setDecode(undefined);
        }} />}
    {analysis && reference && analysis.versionId === reference.versionId &&
      <VideoAnalysis key={analysis.itemId} session={session} itemId={analysis.itemId} decode={analysis.decode}
        asset={reference} close={() => { linkHandoff(); setAnalysis(undefined); onRefresh(); }} />}
    {sheet && <EvidenceEditor sheet={sheet} session={session} close={() => setSheet(undefined)} />}
  </>;
}

function EvidenceEditor({ sheet, session, close }: {
  sheet: Sheet; session: LiveSession; close: () => void;
}) {
  const { project } = useVideoTools();
  const { message, modal } = App.useApp();
  const player = useRef<HTMLVideoElement>(null);
  const [clipUrl, setClipUrl] = useState<string>();
  const [playback, setPlayback] = useState<"loading" | "ready" | "failed">("loading");
  const [form] = Form.useForm<{ segments: Observation[] }>();
  const [history, setHistory] = useState(sheet.versions);
  const [selected, setSelected] = useState<number>();
  const [busy, setBusy] = useState(false);
  const [dirty, setDirty] = useState(false);
  const key = useRef<string | undefined>(undefined);
  const latest = history[0]?.version ?? 0;
  const current = selected ?? latest;
  const editable = canEdit(project.role) && current === latest;
  const duration = Math.round(sheet.asset.durationSec * 1000);

  useEffect(() => {
    const url = URL.createObjectURL(sheet.video);
    setClipUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [sheet.video]);

  function leave(action: () => void) {
    if (busy) return;
    if (!dirty) return action();
    modal.confirm({
      title: "拆解尚未保存，放弃这次修改？",
      okText: "放弃修改", cancelText: "继续编辑", onOk: action,
    });
  }

  function selectVersion(version: number) {
    leave(() => {
      setSelected(version);
      form.setFieldsValue({ segments: history.find(item => item.version === version)!.segments });
      setDirty(false);
      key.current = undefined;
    });
  }

  async function earlier() {
    setBusy(true);
    try {
      const rows = await session.versions(sheet.id, history.at(-1)?.version);
      setHistory([...history, ...rows]);
    } catch {
      message.error("无法加载更早版本，请检查访问权限。");
    } finally {
      setBusy(false);
    }
  }

  async function save({ segments }: { segments: Observation[] }) {
    if (busy || !editable || !segments.length) return;
    const invalid = segments.findIndex((s, i) =>
      s.start_ms < (segments[i - 1]?.end_ms ?? 0) || s.start_ms >= s.end_ms || s.end_ms > duration);
    if (invalid !== -1) {
      message.error("请检查镜头 " + (invalid + 1) + " 的起止时间，镜头应按顺序排列且不重叠。");
      return;
    }
    const rows = segments.map(item => ({
      ...item, observation: item.observation.trim(), hypothesis: item.hypothesis?.trim() || null,
      uncertain: !!item.uncertain,
    }));
    setBusy(true);
    try {
      const requestKey = (key.current ??= crypto.randomUUID());
      const saved = await session.saveEvidence(sheet.id, latest, requestKey, rows);
      setHistory([saved, ...history]);
      setSelected(undefined);
      form.setFieldsValue({ segments: saved.segments });
      key.current = undefined;
      setDirty(false);
      message.success("已保存人工拆解 v" + saved.version);
    } catch (error) {
      message.error(error instanceof Error ? error.message : "保存失败，请重试。");
    } finally {
      setBusy(false);
    }
  }

  return <Modal open width={920} title="人工逐镜拆解" footer={null}
    onCancel={() => leave(close)} closable={!busy} keyboard={!busy} mask={{ closable: false }}>
    <Row gutter={[20, 16]}>
      <Col xs={24} md={10}>
        <div className="vt-stack">
          <video ref={player} src={clipUrl} controls aria-label="参考原片"
            onLoadedData={() => setPlayback("ready")} onError={() => setPlayback("failed")}
            style={{ width: "100%", maxHeight: "46vh", borderRadius: 10, background: "var(--vw-video)" }} />
          {playback === "failed" && <div role="alert">
            浏览器无法播放该原片。请<a href={clipUrl} download={sheet.asset.name}>下载参考 MP4</a>
            后用本机播放器核对时间与内容。仅供项目内分析。
          </div>}
          <div style={{ overflowWrap: "anywhere" }}>
            <strong>{sheet.asset.name}</strong>
            <div>原片 {sheet.asset.versionId.slice(0, 8)} · {duration} ms · 仅供参考</div>
          </div>
          {latest > 0 ? <Select aria-label="拆解版本" disabled={busy} value={current}
            options={history.map(item => ({ value: item.version,
              label: "v" + item.version + (item.version === latest ? " · 最新" : " · 只读") +
                " · " + new Date(item.created_at).toLocaleString("zh-CN") }))}
            onChange={selectVersion} /> : <span>暂无人工拆解记录</span>}
          {(history.at(-1)?.version ?? 0) > 1 &&
            <Button disabled={busy} onClick={earlier}>加载更早版本</Button>}
          <span>{editable ? "每次保存都会创建新版本。人工记录仍需审核。" : "只读模式 · 人工记录未经审核"}</span>
        </div>
      </Col>
      <Col xs={24} md={14}>
        {(editable || latest > 0) && <Form form={form} layout="vertical" disabled={busy || !editable}
          onFinish={save} onValuesChange={() => { setDirty(true); key.current = undefined; }}
          initialValues={{ segments: history[0]?.segments ?? [
            { start_ms: 0, end_ms: Math.min(duration, 3000), uncertain: false },
          ] }}>
          <Form.List name="segments">
            {(fields, { add, remove }) => <>
              <div className="vt-stack" style={{ maxHeight: "57vh", overflowY: "auto", paddingRight: 4 }}>
                {fields.map(({ name, key: fieldKey }) => <fieldset key={fieldKey}
                  style={{ border: "1px solid var(--vw-border-strong)", borderRadius: 10, padding: 14, minWidth: 0 }}>
                  <legend>镜头 {name + 1}</legend>
                  <div className="vt-inline">
                    {(["start_ms", "end_ms"] as const).map(field => <Form.Item key={field}
                      name={[name, field]} label={field === "start_ms" ? "开始（ms）" : "结束（ms）"}
                      rules={[{ required: true, message: "请输入时间" }]}>
                      <InputNumber precision={0} min={0} max={duration} />
                    </Form.Item>)}
                    <Button disabled={busy || playback !== "ready"} onClick={() => {
                      if (player.current) player.current.currentTime =
                        (form.getFieldValue(["segments", name, "start_ms"]) ?? 0) / 1000;
                    }}>定位回看</Button>
                    {editable && fields.length > 1 && <Button onClick={() => remove(name)}>移除</Button>}
                  </div>
                  <Form.Item label="观察事实（画面、台词、字幕或转场）" name={[name, "observation"]}
                    rules={[{ required: true, whitespace: true, message: "请填写可回看核对的事实" }]}>
                    <Input.TextArea maxLength={1000} autoSize={{ minRows: 2 }} />
                  </Form.Item>
                  <Form.Item label="创意假设（可选）" name={[name, "hypothesis"]}>
                    <Input.TextArea maxLength={1000} autoSize />
                  </Form.Item>
                  <Form.Item name={[name, "uncertain"]} valuePropName="checked" noStyle>
                    <Checkbox>存在不确定内容，需复核</Checkbox>
                  </Form.Item>
                </fieldset>)}
              </div>
              {editable && <div className="vt-actions">
                <Button disabled={busy || fields.length >= 100} onClick={() => {
                  const start = form.getFieldValue(["segments", fields.length - 1, "end_ms"]);
                  if (start == null || start >= duration) return message.info("请先调整上一段结束时间。");
                  add({ start_ms: start, end_ms: Math.min(duration, start + 3000), uncertain: false });
                }}>添加镜头</Button>
                <Button type="primary" htmlType="submit" loading={busy} disabled={!dirty || busy}>
                  保存拆解 v{latest + 1}
                </Button>
              </div>}
            </>}
          </Form.List>
        </Form>}
      </Col>
    </Row>
  </Modal>;
}

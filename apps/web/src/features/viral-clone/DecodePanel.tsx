"use client";

import { Alert, App, AutoComplete, Button, Empty, Form, type FormInstance, Input, InputNumber, Modal, Select, Tag } from "antd";
import { useEffect, useRef, useState } from "react";

import { authorizedAssets, canEdit } from "../video-tools/host-adapter";
import { sameSource, type DecodeDraft, type DecodeRun, type Evidence, type LiveSession } from "../video-tools/live-host";
import type { Asset } from "../video-tools/types";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import { MixPanel } from "./MixPanel";
import "./decode-panel.css";

interface Props {
  session: LiveSession;
  itemId: string;
  asset: Asset;
  video: Blob;
  initial: DecodeRun | null;
  evidence?: Evidence;
  close: () => void;
  openB: (run: DecodeRun) => void;
}

const categories = [
  ["SCN", "商品场景"], ["SET", "布置"], ["CTA", "行动引导"], ["BBY", "婴儿使用"], ["STP", "踩踏"],
].map(([value, name]) => ({ value, label: value + " · " + name }));
const fields = [
  ["text", "口播原文"], ["visual", "画面观察"], ["technique", "表现手法"], ["why_effective", "效果假设"],
] as const;
const required = [{ required: true, whitespace: true, message: "请补充此项" }];

function Category({ index }: { index: number }) {
  return <Form.Item name={[index, "category_code"]} label="素材分类" normalize={s => s?.toUpperCase()}
    rules={[...required, { pattern: /^[A-Z][A-Z0-9_]{0,15}$/, message: "请用 1–16 位字母、数字或下划线，以字母开头" }]}>
    <AutoComplete options={categories} placeholder="选择或输入编码" placement="topLeft"
      showSearch={{ filterOption: (text, option) => !!option && option.label.includes(text.toUpperCase()) }} />
  </Form.Item>;
}

function draftFrom(run: DecodeRun | null, evidence: Evidence | undefined, duration: number) {
  if (run) return {
    segments: run.segments.map(({ start_ms, text, role, category_code, visual, technique, evidence, why_effective }) =>
      ({ start_ms, text, role, category_code, visual, technique, evidence, why_effective })),
    inventory: run.inventory.map(({ asset_version_id, category_code }) => ({ asset_version_id, category_code })),
  };
  // Only prefill complete, continuous observations. Never treat a note as a transcript.
  const notes = evidence?.segments;
  const usable = notes && notes.length <= 60 && notes.at(-1)?.end_ms === duration &&
    notes.every((s, i) => !s.uncertain && s.start_ms === (notes[i - 1]?.end_ms ?? 0));
  return {
    segments: usable ? notes.map(s => ({
      start_ms: s.start_ms, visual: s.observation, why_effective: s.hypothesis ?? "",
    })) : [{ start_ms: 0 }],
    inventory: [],
  };
}

export function DecodePanel({ session, itemId, asset, video, initial, evidence, close, openB }: Props) {
  const { project, execute, busy } = useVideoTools();
  const { message, modal } = App.useApp();
  const form = useRef<FormInstance<DecodeDraft>>(null);
  const [run, setRun] = useState(initial);
  const [mixing, setMixing] = useState<DecodeRun>();
  const [editing, setEditing] = useState(!initial);
  const [dirty, setDirty] = useState(false);
  const [clip, setClip] = useState<string>();
  const [ready, setReady] = useState(false);
  const player = useRef<HTMLVideoElement>(null);
  const key = useRef<string | undefined>(undefined);
  const editor = canEdit(project.role);
  const duration = Math.round(asset.durationSec * 1000);
  const pool = authorizedAssets(project).filter(a => a.versionId !== asset.versionId && !sameSource(a, asset));
  const notes = evidence?.asset_version_id === asset.versionId && evidence.item_id === itemId ? evidence : undefined;

  useEffect(() => {
    const url = URL.createObjectURL(video);
    setClip(url);
    return () => URL.revokeObjectURL(url);
  }, [video]);

  function leave(action: () => void) {
    if (busy) return;
    if (!dirty) return action();
    modal.confirm({
      title: "放弃尚未预检的修改？", okText: "放弃修改", cancelText: "继续编辑",
      onOk() { key.current = undefined; setDirty(false); action(); },
    });
  }

  function seek(ms: number) {
    if (ready && player.current) player.current.currentTime = ms / 1000;
  }

  async function check({ segments, inventory }: DecodeDraft) {
    if (!editor || busy) return;
    const invalid = segments.findIndex((s, i) => s.start_ms >= duration ||
      (i === 0 ? s.start_ms !== 0 : s.start_ms <= segments[i - 1].start_ms));
    if (invalid >= 0) return message.error("请检查第 " + (invalid + 1) + " 段起点，时间须递增并小于片长。");
    const ids = inventory.map(s => s.asset_version_id);
    if (new Set(ids).size !== ids.length || ids.some(id => !pool.some(a => a.versionId === id))) {
      return message.error("请移除重复或已不可用的素材，重新选择授权版本。");
    }
    const saved = await execute(() => session.checkDecode(itemId, asset.versionId, run?.id ?? null,
      key.current ??= crypto.randomUUID(), { segments, inventory }), { refreshProject: false });
    if (!saved) return;
    if (saved.item_id !== itemId || saved.asset_version_id !== asset.versionId) {
      return message.error("预检结果与本片不符，请重新打开。");
    }
    setRun(saved);
    setEditing(false);
    setDirty(false);
    key.current = undefined;
  }

  function choose(route: "A" | "B") {
    if (!editor || !run || run.route || busy || editing || (route === "A" && run.code !== 0)) return;
    modal.confirm({
      title: route === "A" ? "转入本地素材混剪，等待配片确认？" : "转入爆款视频复刻？",
      content: "将保存本次选线。更换产线需重新预检。本次操作不会渲染或调用付费模型。",
      okText: "确认转入", cancelText: "再核对",
      async onOk() {
        const next = await execute(() => session.routeDecode(itemId, run.id, route), { refreshProject: false });
        if (!next) return;
        if (next.item_id !== itemId || next.asset_version_id !== asset.versionId ||
            next.id !== run.id || next.route !== route) {
          return message.error("返回版本与当前记录不符，请重新打开。");
        }
        setRun(next);
        if (route === "B") openB(next);
        else setMixing(next);
      },
    });
  }

  async function previous(current: DecodeRun) {
    const id = current.previous_a_run_id;
    if (!id || busy) return;
    const result = await execute(() => session.decodeVersion(itemId, id), { refreshProject: false });
    if (!result) return;
    if (result.id !== id || result.item_id !== itemId || result.asset_version_id !== asset.versionId ||
        result.route !== "A" || result.version >= current.version) {
      return message.error("预检记录与当前参考不匹配，请重新打开。");
    }
    setMixing(result);
  }

  if (mixing) {
    return <MixPanel key={mixing.id} session={session} run={mixing} historical={mixing.id !== run?.id}
      previous={() => previous(mixing)} back={() => setMixing(undefined)} close={close} />;
  }

  return <Modal open centered title="归因拆解与分流" width={1080} footer={null}
    closable={!busy} keyboard={!busy} mask={{ closable: false }} onCancel={() => leave(close)}>
    <div className="vt-analysis vt-drawer vt-decode">
      <aside className="vt-stack">
        <video ref={player} src={clip} aria-label="归因参考视频" controls
          onLoadedData={() => setReady(true)} onError={() => setReady(false)} />
        <div><strong>{asset.name}</strong>
          <p className="vt-muted">版本 {asset.versionId.slice(0, 8)} · {duration} ms · 仅供参考</p>
          {!ready && clip && <a href={clip} download={asset.name}>下载原片核对</a>}
        </div>
        <div className="vt-box inset">
          <b>本地预检 · 无模型费用</b>
          <p className="vt-muted">按口播切分段落，区分画面事实和效果假设。预检只核对所选素材的分类与时长，仍需人工确认商品、画面和音轨用途。</p>
        </div>
      </aside>
      {run && !editing ? <section className="vt-stack">
        <div className="vt-row">
          <b>预检结果 v{run.version} · {run.segments.length} 段</b>
          <span className="vt-muted">{new Date(run.created_at).toLocaleString("zh-CN")} · {run.id.slice(0, 8)}</span>
        </div>
        <Alert showIcon type={run.code === 0 ? "success" : "warning"}
          title={run.code === 0 ? "素材时长满足预检条件" : "有 " + run.segments.filter(s => !s.mix_ok).length + " 段缺料，A 线暂停"}
          description={run.route === "A" ? "已选 A 线 · 可核对配片、确认原声范围或查看已渲染版本。" :
            run.route === "B" ? "已选 B 线 · 请在复刻流程核对并锁定报告，归因仅供参考。" :
            run.code === 3 ? "补充或调整素材后重检，也可保留拆解转 B 线。" : "请核对每段归因与替代提示后选择生产线。"} />
        <div className="vt-analysis-fields">
          {run.segments.map(s => <section key={s.slot} className="vt-box inset">
            <div className="vt-row">
              <b>{s.slot} · {s.role} / {s.category_code}</b>
              <Tag color={!s.mix_ok ? "orange" : s.substitute ? "processing" : "green"}>
                {!s.mix_ok ? "缺料" : s.substitute ? "替代 · " + s.substitute : "可匹配"}
              </Tag>
              <Button disabled={!ready} size="small" onClick={() => seek(s.start_ms)}>
                回看 {s.start_ms / 1000}–{s.end_ms / 1000}s
              </Button>
            </div>
            <p>{s.text}</p>
            <p className="vt-muted">{s.evidence} · {s.visual} · {s.technique}</p>
            <p>效果假设 · {s.why_effective}</p>
            <small>需 {s.need_ms / 1000}s · 本类最长 {s.longest_ms / 1000}s · 候选 {s.candidates} 条</small>
            {s.reason && <strong>{s.reason}</strong>}
          </section>)}
          <details>
            <summary>参与预检的素材 · {run.inventory.length} 条</summary>
            {run.inventory.map(row => <p key={row.asset_version_id}>{row.category_code} · {
              pool.find(a => a.versionId === row.asset_version_id)?.name ?? "当前不可用"
            } · {row.asset_version_id.slice(0, 8)}</p>)}
          </details>
        </div>
        <div className="vt-inline">
          {editor && <Button disabled={busy} onClick={() => setEditing(true)}>调整并重检</Button>}
          {editor && !run.route && <>
            <Button type="primary" disabled={busy || run.code !== 0} onClick={() => choose("A")}>A · 本地素材混剪</Button>
            <Button disabled={busy} onClick={() => choose("B")}>B · 爆款视频复刻</Button>
          </>}
          {run.route === "A" && <Button type="primary" disabled={busy} onClick={() => setMixing(run)}>A 线配片与预览</Button>}
          {run.previous_a_run_id && <Button disabled={busy} onClick={() => previous(run)}>查看历史混剪</Button>}
          {run.route === "B" && <Button type="primary" disabled={busy} onClick={() => openB(run)}>继续 B 线复刻</Button>}
        </div>
      </section> : !editor ? <Empty description="暂无预检记录，由项目编辑或管理员创建。" /> :
        <Form<DecodeDraft> ref={form} layout="vertical" className="vt-stack" disabled={busy}
          initialValues={draftFrom(run, notes, duration)} onFinish={check} scrollToFirstError
          onValuesChange={() => { setDirty(true); key.current = undefined; }}>
          <div className="vt-analysis-fields">
            <b>1 · 口播分段与归因</b>
            <small>第一段从 0 开始，后续段落按起点衔接至片尾。已填入的人工观察和假设请逐项核对。</small>
            <Form.List name="segments">
              {(fieldsList, { add, remove }) => <>
                {fieldsList.map(({ name, key: rowKey }) => <section className="vt-box inset" key={rowKey}>
                  <div className="vt-row">
                    <b>第 {name + 1} 段</b>
                    <Button size="small" disabled={!ready || busy}
                      onClick={() => seek(form.current?.getFieldValue(["segments", name, "start_ms"]) ?? 0)}>回看起点</Button>
                    {name > 0 && <Button size="small" onClick={() => remove(name)}>移除段落</Button>}
                  </div>
                  <div className="vt-analysis-shot">
                    <Form.Item name={[name, "start_ms"]} label="起点（毫秒）" rules={[{ required: true, message: "请填写起点" }]}>
                      <InputNumber disabled={name === 0 || busy} min={0} max={duration - 1} precision={0} />
                    </Form.Item>
                    <Form.Item name={[name, "role"]} label="叙事角色" rules={required}>
                      <Select placeholder="选择角色" options={["钩子", "铺垫", "背书", "对比", "使用", "CTA"].map(value => ({ value }))} />
                    </Form.Item>
                    <Category index={name} />
                    <Form.Item name={[name, "evidence"]} label="依据" rules={required}>
                      <Select placeholder="选择依据" options={["视觉", "台词", "数据"].map(value => ({ value }))} />
                    </Form.Item>
                    {fields.map(([field, title]) => <Form.Item key={field} name={[name, field]} label={title} rules={required}>
                      <Input.TextArea maxLength={1000} autoSize={{ minRows: 2, maxRows: 5 }} />
                    </Form.Item>)}
                  </div>
                </section>)}
                <Button disabled={fieldsList.length >= 60 || busy} onClick={() => {
                  const start = Math.round((player.current?.currentTime ?? 0) * 1000);
                  const last = form.current?.getFieldValue(["segments", fieldsList.length - 1, "start_ms"]);
                  add({ start_ms: start > last && start < duration ? start : undefined });
                }}>添加段落 · 可从当前播放位置起</Button>
              </>}
            </Form.List>
            <b>2 · 本项目授权素材</b>
            <small>按实际内容填写与上方一致的分类。仅参考文件及其副本已排除。留空可查看缺料清单。</small>
            <Form.List name="inventory">
              {(rows, { add, remove }) => <>
                {rows.map(({ key: rowKey, name }) => <div className="vt-box inset" key={rowKey}>
                  <div className="vt-analysis-shot">
                    <Form.Item label="素材版本" name={[name, "asset_version_id"]} rules={required}>
                      <Select showSearch={{ optionFilterProp: "label" }} placeholder="选择授权素材"
                        options={pool.map(a => ({ value: a.versionId, label: a.name + " · " + a.durationSec + "s · " + a.versionId.slice(0, 8) }))} />
                    </Form.Item>
                    <Category index={name} />
                  </div>
                  <Button size="small" onClick={() => remove(name)}>移除素材</Button>
                </div>)}
                <Button disabled={busy || rows.length >= Math.min(100, pool.length)} onClick={() => add({})}>
                  {pool.length ? "添加授权素材" : "暂无可用素材"}
                </Button>
              </>}
            </Form.List>
          </div>
          <div className="vt-actions">
            {run && <Button onClick={() => leave(() => setEditing(false))}>返回结果</Button>}
            <Button type="primary" htmlType="submit" loading={busy}>保存拆解并预检</Button>
          </div>
        </Form>}
    </div>
  </Modal>;
}

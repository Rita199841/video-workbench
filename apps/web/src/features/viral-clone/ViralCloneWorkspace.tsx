"use client";

import { Alert, Button, Input, Select, Switch } from "antd";
import { useSearchParams } from "next/navigation";
import { useRef, useState } from "react";

import { authorizedAssets, canEdit, cloneCents, money, scopes, validUrl } from "../video-tools/host-adapter";
import { Icon, Scene } from "../video-tools/Scene";
import type { Asset } from "../video-tools/types";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import type { Channel } from "../workbench/api";
import { ResearchPanel } from "./ResearchPanel";

const slots = [
  { time: "00:00", range: "00:00–00:03", label: "开场钩子", sub: "痛点场景切入 · 吸引停留" },
  { time: "00:03", range: "00:03–00:10", label: "卖点演示", sub: "核心特写展示 · 词级字幕锚定" },
  { time: "00:10", range: "00:10–00:15", label: "商品定格", sub: "收尾行动引导 · 品牌定格" },
];

export function ViralCloneWorkspace() {
  const refId = useSearchParams().get("refAssetId");
  return <CloneForm key={refId} refId={refId} />;
}

function CloneForm({ refId }: { refId: string | null }) {
  const { project, host, live, session, busy, results, execute, preview } = useVideoTools();
  const references = project.assets.filter(asset => asset.projectId === project.id &&
    asset.referenceUrl && (!live || asset.scope === "reference_only"));
  const initial = refId === null ? references[0] : references.find(asset => asset.id === refId);
  const pool = authorizedAssets(project);
  const hiddenCount = project.assets.filter(asset => asset.scope === "reference_only").length;

  const [channel, setChannel] = useState<Channel>("manual_url");
  const [referenceVersion, setReferenceVersion] = useState(initial?.versionId);
  const [url, setUrl] = useState(initial?.referenceUrl ?? "");
  const [missing, setMissing] = useState(false);
  // Track explicit opt-outs so newly authorized assets join the default selection.
  const [excluded, setExcluded] = useState<string[]>([]);
  const [activeSlot, setActiveSlot] = useState(1);
  const upload = useRef<HTMLInputElement>(null);

  const reference = references.find(asset => asset.versionId === referenceVersion && asset.referenceUrl === url);
  const ready = !missing && reference && validUrl(url);
  const clips = pool.filter(asset => !excluded.includes(asset.id));
  const mapping = clips.length ? slots.map((_, index) => clips[index % clips.length]) : [];
  const insufficient = project.availableCents < cloneCents;
  const currentSlot = slots[activeSlot];
  const currentClip = mapping[activeSlot];
  const caption = project.claims[activeSlot % project.claims.length] ?? currentSlot.label;

  function bind(asset: Asset) {
    setReferenceVersion(asset.versionId);
    setUrl(asset.referenceUrl ?? "");
    setMissing(false);
  }

  async function uploadMp4(file: File) {
    const asset = await execute(async () => {
      // Complete-upload binds an existing unbound research item by normalized URL.
      if (channel === "viral_pool") await session.registerSource(project.id, url, undefined, channel);
      return host.bindReference(project.id, url, file);
    });
    if (asset) bind(asset);
  }

  async function submit() {
    if (live || !ready || !mapping.length || insufficient) return;
    const run = await execute(() => host.submit({
      tool: "viral-clone", projectId: project.id, scriptVersionId: project.scriptVersionId,
      referenceUrl: url, referenceVersionId: reference.versionId,
      slotVersionIds: mapping.map(asset => asset.versionId), idempotencyKey: crypto.randomUUID(),
    }));
    if (run) preview(run);
  }

  return (
    <>
      <div className="vt-studio-grid">
        {/* 左栏：参考视频 + 自有授权素材 2×2 + 商品事实锁 */}
        <aside className="vt-pane-left">
          <div className="vt-box">
            <div className="vt-row">
              <span className="vt-pane-title">1. 参考视频（MP4 校验）</span>
              <label className="vt-inline vt-muted">
                {live ? "最长 5 分钟，外部分析限 32 MiB" : <><Switch size="small" checked={missing} onChange={setMissing} />缺 MP4</>}
              </label>
            </div>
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
                  allowClear value={missing ? undefined : reference?.versionId} disabled={missing || busy}
                  options={references.map(asset => ({ value: asset.versionId,
                    label: live ? asset.name + " · " + asset.versionId.slice(0, 8) : asset.name }))}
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
                  disabled={missing || !validUrl(url) || busy || !canEdit(project.role)}>手动上传 MP4</Button>
              </div>
            </div>
            {session && <ResearchPanel channel={channel} setChannel={setChannel} session={session} url={url} reference={ready ? reference : undefined}
              onSelect={value => { setUrl(value); setReferenceVersion(undefined); }} />}
            {!ready && (
              <Alert type="warning" showIcon title="waiting_input · 等待参考 MP4"
                description={refId !== null && !initial ? "参考素材无效或不属于本项目，请重新绑定。" :
                  live ? "链接仅记录来源。绑定可用 MP4 后可选择人工拆解或 AI 智能拆解。" : "需上传可用 MP4 后才可启动 Hypit 复刻。"} />
            )}
          </div>

          <div className="vt-stack" style={{ gap: 8 }}>
            <div className="vt-row">
              <span className="vt-pane-title">2. 授权素材池（{clips.length}/{pool.length}）</span>
              <span className="vt-subtle">已过滤 {hiddenCount} 条仅参考</span>
            </div>
            <div className="vt-assets-2x2">
              {pool.map((asset, index) => (
                <label className="vt-asset-tile" key={asset.id}>
                  <div className="vt-thumb">
                    <Scene product={project.product} variant={index} />
                    <span>{asset.durationSec}s</span>
                    <input type="checkbox" aria-label={asset.name} checked={!excluded.includes(asset.id)}
                      onChange={event => setExcluded(event.target.checked ?
                        excluded.filter(id => id !== asset.id) : [...excluded, asset.id])} />
                  </div>
                  <div className="vt-asset-name" title={asset.name}>{asset.name}</div>
                  <div className="vt-subtle">{scopes[asset.scope]}</div>
                </label>
              ))}
            </div>
            {!clips.length && <p className="vt-danger" role="alert">至少勾选一个已授权素材。</p>}
          </div>

          <div className="vt-box dark">
            <span className="vt-pane-title">商品事实锁</span>
            <div className="vt-inline" style={{ gap: 6 }}>
              {project.claims.map(c => <span key={c} className="vt-pill">{c}</span>)}
            </div>
            <div className="vt-inline" style={{ gap: 6 }}>
              {project.forbidden.map(f => <span key={f} className="vt-pill danger">禁：{f}</span>)}
            </div>
          </div>
        </aside>

        {/* 中央 C 位：9:16 竖屏高清舞台 */}
        <section className="vt-stage-canvas">
          <div className="vt-stage-bar">
            <span>{live ? "9:16 布局示意 · 实际成片见锁定分镜" : "9:16 竖屏高清舞台 · 1080×1920"}</span>
            <span className="vt-pill primary">正在预览：槽位 0{activeSlot + 1}（{currentSlot.range}）</span>
          </div>

          <div className="vt-phone-stage">
            <div className="vt-row">
              <span className="vt-pill primary">SVML · 槽位 0{activeSlot + 1}</span>
              <span className="vt-pill">{ready ? currentClip?.name ?? "待选素材" : "待绑 MP4"}</span>
            </div>
            <div className="vt-portrait">
              <Scene product={project.product} portrait variant={activeSlot} caption={caption} />
            </div>
            <div className="vt-sub-overlay">
              <div className="vt-sub-line1">{currentSlot.label} · {caption}</div>
              <div className="vt-sub-line2">{currentSlot.sub}</div>
            </div>
          </div>

          <div className="vt-transport-pill">
            <Button size="small" onClick={() => setActiveSlot((activeSlot + slots.length - 1) % slots.length)}>← 上一镜</Button>
            <span><b>{currentSlot.time}</b> / 00:15.0</span>
            <Button size="small" onClick={() => setActiveSlot((activeSlot + 1) % slots.length)}>下一镜 →</Button>
          </div>
        </section>

        {/* 右检查器：选中槽位属性 + 声画护栏 + 预留提交 */}
        <aside className="vt-pane-right">
          <span className="vt-pane-title">选中：槽位 0{activeSlot + 1} · 属性与护栏</span>

          <div className="vt-box accent">
            <div className="vt-row">
              <strong>{currentSlot.label}</strong>
              <span className="vt-pill primary">{currentSlot.range}</span>
            </div>
            <div className="vt-muted">绑定素材：{ready ? currentClip?.name ?? "待选素材" : "待绑定参考 MP4"}</div>
            <div className="vt-muted">{live ? "示意字幕：" + caption : "词级字幕：" + caption + "（锚定新 TTS 配音）"}</div>
          </div>

          <div className="vt-box dark">
            <span className="vt-pane-title">声画与编译护栏</span>
            <span className="vt-pill success">✓ 不沿用原人声 / BGM</span>
            <span className="vt-pill">✓ 仅使用已授权素材填槽</span>
            <span className="vt-pill">{live ? "Hypit 审核片 · 单任务渲染" : "HyperFrames 队列并发 = 1"}</span>
          </div>

          <div className="vt-box dark">
            <span className="vt-pane-title">异步渲染阶段（后台运行）</span>
            <div className="vt-stages">
              <div className="vt-stage-step">{live ? "1. 核验素材" : "1. 入队 hypit"}</div>
              <div className="vt-stage-step">2. SVML 编译</div>
              <div className="vt-stage-step">{live ? "3. 逐镜字幕" : "3. WhisperX 对齐"}</div>
              <div className="vt-stage-step">{live ? "4. 出片待审" : "4. 渲染出片"}</div>
            </div>
          </div>

          <div className="vt-box">
            {live ? <>
              <span className="vt-pane-title">制作与回看审核片</span>
              <span className="vt-muted">打开已锁定的拆解，进入「原创分镜」。以锁定稿的素材和时长为准。</span>
              <Button type="primary" block form="vt-analysis-open" htmlType="submit" disabled={!ready || busy}>
                打开拆解与分镜
              </Button>
              <small className="vt-subtle">查看记录和本地渲染不产生模型费用。</small>
            </> : <>
              <div className="vt-row">
                <span className="vt-muted">预计事务预留</span>
                <b className="vt-money">{money(cloneCents)}</b>
              </div>
              {insufficient && <span className="vt-danger">项目预算不足</span>}
              <Button type="primary" size="large" block disabled={!ready || !clips.length || insufficient}
                loading={busy} onClick={submit}>
                提交 Hypit 复刻任务（生成 v1）
              </Button>
              {results.length > 0 && (
                <Button block onClick={() => preview(results[0])}>
                  打开成片预览与第 3 秒返修
                </Button>
              )}
            </>}
          </div>
        </aside>
      </div>

      {/* 底部创新：SVML 镜头槽位卡片轨（点击即切） */}
      <section className="vt-dock" aria-label="SVML 镜头槽位卡片轨">
        <div className="vt-row">
          <span className="vt-pane-title">SVML 镜头槽位卡片轨（点击卡片直接切换中央 9:16 舞台与右侧属性）</span>
          <span className="vt-pill success">{live ? "示意时间线 · 锁稿后可选择静音或有声制作" : "TTS 新配音 + 商用 BGM · 不复用原爆款音轨"}</span>
        </div>
        <div className="vt-strip cols-3">
          {slots.map((slot, index) => {
            const active = index === activeSlot;
            const clip = mapping[index];
            return (
              <button
                type="button"
                key={slot.time}
                className={"vt-strip-card" + (active ? " active" : "")}
                onClick={() => setActiveSlot(index)}
              >
                <div className="vt-row">
                  <strong>0{index + 1} · {slot.label}{active ? " ★" : ""}</strong>
                  <span className={"vt-pill" + (active ? " primary" : "")}>{slot.range}</span>
                </div>
                <div className="vt-muted">素材：{ready ? clip?.name ?? "待选素材" : "待绑定参考 MP4"}</div>
                <div className="vt-subtle">{slot.sub}</div>
              </button>
            );
          })}
        </div>
      </section>
    </>
  );
}

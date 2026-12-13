"use client";

import { Button, Drawer, Input, Segmented, Select } from "antd";
import { useState } from "react";

import { canEdit, money, revisionCents } from "./host-adapter";
import { Scene } from "./Scene";
import type { Run } from "./types";
import { useVideoTools } from "./VideoToolsProvider";

export function ResultPreviewDrawer({ run, onClose }: { run: Run; onClose: () => void }) {
  const { project, busy, host, execute, results, preview } = useVideoTools();
  const [index, setIndex] = useState(run.versions.length - 1);
  const [anchored, setAnchored] = useState(false);
  const [feedback, setFeedback] = useState("");
  const version = run.versions[index];
  const insufficient = project.availableCents < revisionCents;
  const detail = project.product === "cup" ? "旋拧杯盖特写" : "触控开关特写";
  const quickChips = [
    ["换特写实拍", `第3秒画面换为${detail}，突出操作手感`],
    ["字幕改短两行", "00:03 处字幕缩短为两行，突出核心卖点"],
    ["该镜重绘", "第2镜重绘商品边缘，修复光影过渡"],
    ["降级为实拍", "第2镜降级为自有实拍片段，不再调用 Wan"],
  ] as const;

  async function revise() {
    const updated = await execute(() => host.revise({
      projectId: project.id, rootDeliveryTaskId: run.rootDeliveryTaskId,
      baseVersionId: version.videoVersionId, startMs: 3000, feedback: feedback.trim(),
      idempotencyKey: crypto.randomUUID(),
    }));
    if (updated) setIndex(1);
  }

  async function download() {
    const blob = await execute(() => host.getBundle(project.id, version.bundleVersionId));
    if (!blob) return;
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = version.bundleVersionId + ".mock.json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  }

  return (
    <Drawer open title="成片预览与第 3 秒局部返修" size={820} onClose={onClose} className="vt-drawer">
      <div className="vt-row">
        <div className="vt-inline">
          <strong>{project.name}</strong>
          {results.length > 1 && (
            <Select aria-label="切换成片任务" value={run.id} disabled={busy} style={{ width: 176 }}
              options={results.map((item, i) => ({
                value: item.id,
                label: `#${i + 1}${i === 0 ? " 最新" : ""} · ${item.versions.map(v => v.label).join("/")}`,
              }))}
              onChange={id => {
                const selected = results.find(item => item.id === id);
                if (selected) preview(selected);
              }}
            />
          )}
          <span className="vt-pill success">同一 root_delivery_task_id · 只计 1 条合格成片</span>
        </div>
        <Segmented options={run.versions.map((item, value) => ({ label: item.label, value }))}
          value={index} onChange={value => setIndex(Number(value))} />
      </div>

      <div className="vt-preview">
        <div>
          <div className="vt-portrait">
            <Scene product={project.product} portrait variant={index || (anchored ? 3 : 0)}
              caption={project.claims[index % project.claims.length] ?? ""} />
          </div>
          <div className="vt-timeline">
            <button type="button" aria-pressed={anchored || index === 1} onClick={() => setAnchored(true)}>00:03 ★</button>
            <span className="vt-subtle">00:15</span>
          </div>
          <span className="vt-subtle">9:16 竖屏 · SVG 示意帧 · 待质检审核</span>
        </div>

        <div className="vt-stack">
          <div className="vt-box accent">
            <div className="vt-row">
              <h3>{version.label} · {index === 0 ? "初稿（保留历史）" : "局部返修（复用缓存）"}</h3>
              <span className="vt-pill primary">{version.label}.mp4 / {version.label}.svml</span>
            </div>
            {run.versions.length === 1 ? (
              <div className="vt-stack" style={{ gap: 10 }}>
                <div className="vt-quick-chips">
                  {quickChips.map(([label, text]) => (
                    <button key={label} type="button" className="vt-quick-chip" onClick={() => {
                      setAnchored(true);
                      setFeedback(text);
                    }}>{label}</button>
                  ))}
                </div>
                <label className="vt-label" htmlFor="vt-feedback">
                  {anchored ? "锚点 00:03 · 镜头 02 修改意见" : "点击时间轴 00:03 或上方快捷胶囊定位返修"}
                </label>
                <Input.TextArea id="vt-feedback" rows={3} disabled={!anchored}
                  placeholder="例如：换成产品特写，缩短字幕" maxLength={300}
                  value={feedback} onChange={event => setFeedback(event.target.value)} />
                <div className="vt-row">
                  <span className="vt-subtle">{insufficient ? "预算不足" : "预计增量预留 " + money(revisionCents) + " · 完整保留 v1"}</span>
                  <Button type="primary" disabled={!anchored || !feedback.trim() || insufficient}
                    loading={busy} onClick={revise}>提交反馈并生成 v2</Button>
                </div>
              </div>
            ) : (
              <div className="vt-box dark">
                {version.revision
                  ? "00:03 返修说明：" + version.revision.feedback
                  : "v1 已完整保留，可切换上方 Segmented 至 v2 查看返修版本。"}
              </div>
            )}
          </div>

          <div className="vt-box dark">
            <h3>费用与审计记录</h3>
            <div className="vt-row">
              <span className="vt-muted">本版预留费用</span>
              <b>{money(version.reservedCents)} · 待结算</b>
            </div>
            {run.usage && (
              <div className="vt-row">
                <span className="vt-muted">交付链 GPU 算力</span>
                <span>{run.usage.gpuSeconds} gpu_seconds · pending</span>
              </div>
            )}
            <ul className="vt-log">
              {run.audit.map((item, i) => <li key={i}>{item.actor} · {item.action}</li>)}
            </ul>
          </div>

          {canEdit(project.role) && (
            <div className="vt-box">
              <div className="vt-row">
                <span className="vt-muted">服务端不直开 Studio；本机微调后须作为新版本回传工作台质检审核。</span>
                <Button onClick={download} disabled={busy}>下载工程包供本机 Studio 精修</Button>
              </div>
            </div>
          )}
        </div>
      </div>
    </Drawer>
  );
}

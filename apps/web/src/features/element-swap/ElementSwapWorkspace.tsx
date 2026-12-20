"use client";

import { Alert, Button, Checkbox, Modal, Select } from "antd";
import Link from "next/link";
import { useState } from "react";

import { authorizedAssets, canEdit, fallbackShots, money, sampleShots, scopes, swapPlan } from "../video-tools/host-adapter";
import { Scene } from "../video-tools/Scene";
import type { ReviewInput, Run, Shot, Strategy, SwapInput } from "../video-tools/types";
import { useVideoTools } from "../video-tools/VideoToolsProvider";

const strategies: Record<Strategy, string> = {
  keep_or_real_clip: "沿用原镜 / 复用实拍",
  swap_object: "Wan 替换物品",
  swap_character: "Wan 替换人物",
  fallback_real_clip: "降级自有实拍",
};
const options = Object.entries(strategies).map(([value, label]) => ({ value, label }));
const shotNames = ["开场展示", "商品近景", "复杂手部交互", "结尾定格"];
const risks = { low: "低风险", medium: "中风险", high: "高风险" };

function cardTone(shot: Shot, active: boolean) {
  const base = "vt-strip-card";
  if (active) return base + " active";
  if (shot.risk === "high" || shot.strategy === "fallback_real_clip") return base + " warn";
  if (shot.strategy === "swap_character") return base + " violet";
  if (shot.strategy === "keep_or_real_clip") return base + " success";
  return base;
}

function pillTone(shot: Shot) {
  if (shot.risk === "high" || shot.strategy === "fallback_real_clip") return "vt-pill warning";
  if (shot.strategy === "swap_character") return "vt-pill violet";
  if (shot.strategy === "swap_object") return "vt-pill primary";
  return "vt-pill success";
}

export function ElementSwapWorkspace() {
  const { pending } = useVideoTools();
  return pending ? <PilotReview run={pending} /> : <SwapForm />;
}

function SwapForm() {
  const { project, host, live, execute, busy, results, preview } = useVideoTools();
  const pool = authorizedAssets(project);
  const [choice, setSourceId] = useState<string>();
  const sourceId = choice ?? pool[0]?.id;
  const [shots, setShots] = useState(sampleShots);
  const [activeIndex, setActiveIndex] = useState(1);
  const [skip, setSkip] = useState(false);
  const [confirming, setConfirming] = useState(false);

  const source = project.assets.find(asset => asset.id === sourceId);
  const allowed = pool.some(asset => asset.id === sourceId);
  const editor = canEdit(project.role);
  const plan = swapPlan(shots, skip);
  const insufficient = plan.reserve > project.availableCents;
  const pilotOnly = plan.pilot && !insufficient && plan.full > project.availableCents;
  const alternative = swapPlan(fallbackShots(shots), false);
  const alternativeInsufficient = alternative.reserve > project.availableCents;
  const activeShot = shots[activeIndex] ?? shots[0];

  function changeShot(id: string, strategy: Strategy) {
    const next = shots.map(shot => shot.id === id ? { ...shot, strategy } : shot);
    setShots(next);
    if (swapPlan(next, false).count <= 1) setSkip(false);
  }

  async function submit(decision: SwapInput["decision"]) {
    if (live || !allowed || !source || busy) return;
    const run = await execute(() => host.submit({
      projectId: project.id, scriptVersionId: project.scriptVersionId, tool: "element-swap",
      sourceVersionId: source.versionId, shots, skipPilot: decision === "force" && skip,
      decision, idempotencyKey: crypto.randomUUID(),
    }));
    setConfirming(false);
    if (!run || run.input.tool !== "element-swap") return;
    setShots(run.input.shots);
    setSkip(run.input.skipPilot);
    if (run.status === "completed") preview(run);
  }

  return (
    <>
      <div className="vt-studio-grid">
        {/* 左栏：底片授权校验 + 视觉资产锁 */}
        <aside className="vt-pane-left">
          <div className="vt-stack" style={{ gap: 8 }}>
            <span className="vt-pane-title"><label htmlFor="vt-source">1. 底片授权校验</label></span>
            <Select id="vt-source" value={sourceId} status={allowed ? undefined : "error"}
              placeholder="选择项目底片" onChange={id => {
                setSourceId(id);
                setShots(sampleShots);
                setSkip(false);
              }} options={project.assets.map(asset => ({
                value: asset.id, label: asset.name + " · " + scopes[asset.scope],
              }))} />
            {source && allowed && (
              <div className="vt-box success">
                <strong style={{ color: "var(--vw-status-success)" }}>{source.name} ✓</strong>
                <span className="vt-muted">{scopes[source.scope]} · 允许替换镜头人物或物品，再交 Hypit 总装</span>
              </div>
            )}
            {source && !allowed && (
              <Alert type="error" showIcon title="合规阻断 · reference_only"
                description={<div className="vt-stack" style={{ gap: 6 }}>
                  <span>严禁保留未授权外部达人原脸/原声仅替换物品。</span>
                  <Link className="vt-link" href={{ pathname: "/tools/viral-clone",
                    query: { projectId: project.id, refAssetId: source.id } }}>
                    携带项目与 MP4 转去爆款复刻 →
                  </Link>
                </div>} />
            )}
          </div>

          <div className="vt-stack" style={{ gap: 8 }}>
            <span className="vt-pane-title">2. 视觉资产锁（Visual Lock）</span>
            <div className="vt-lock-item active">
              <div className="vt-lock-thumb"><Scene product={project.product} variant={1} /></div>
              <div style={{ minWidth: 0 }}>
                <div className="vt-asset-name">目标商品 · {project.claims[0] ?? "主图锚点"}</div>
                <div className="vt-subtle">锚定：镜头 01 / 02（Wan VACE）</div>
              </div>
            </div>
            <div className="vt-lock-item">
              <div className="vt-lock-thumb"><Scene product={project.product} variant={2} /></div>
              <div style={{ minWidth: 0 }}>
                <div className="vt-asset-name">实拍降级池 · {pool[1]?.name ?? "自有实拍"}</div>
                <div className="vt-subtle">锚定：镜头 03（复杂手部降级）</div>
              </div>
            </div>
          </div>

          <div className="vt-box inset">
            <span className="vt-pane-title">商品红线禁词</span>
            <div className="vt-inline" style={{ gap: 6 }}>
              {project.forbidden.map(f => <span key={f} className="vt-pill danger">禁：{f}</span>)}
            </div>
          </div>
        </aside>

        {/* 中央大舞台：Before / After 双屏对照 */}
        <section className="vt-stage-canvas">
          <div className="vt-stage-bar">
            <span>双屏并排预览 · 镜头 {activeShot.id}（{activeShot.startSec}–{activeShot.endSec}s）</span>
            <span className={pillTone(activeShot)}>{strategies[activeShot.strategy]}</span>
            <span className="vt-pill">{risks[activeShot.risk]}</span>
          </div>

          <div className="vt-dual-stage">
            <figure className="vt-cinema-card">
              <div className="vt-row">
                <strong>原底片画面（Before）</strong>
                <span className="vt-pill">SAM2 区域分割</span>
              </div>
              <div className="vt-cinema-frame">
                <Scene product={project.product} variant={activeIndex} original />
              </div>
              <figcaption className="vt-muted">{shotNames[activeIndex]} · 待处理原始底片单镜</figcaption>
            </figure>

            <figure className="vt-cinema-card after">
              <div className="vt-row">
                <strong>
                  {activeShot.strategy === "swap_object" || activeShot.strategy === "swap_character"
                    ? "开源 Wan 替换预期（After）"
                    : "实拍 / 原镜预期（After）"}
                </strong>
                <span className="vt-pill primary">720p 无字幕</span>
              </div>
              <div className="vt-cinema-frame">
                <Scene product={project.product} variant={activeIndex} />
              </div>
              <figcaption className="vt-muted">
                {activeShot.strategy === "fallback_real_clip"
                  ? "使用自有实拍替代 AI 重绘，规避手部穿帮"
                  : "输出干净无字幕片段，最终统一由 Hypit 总装音轨与字幕"}
              </figcaption>
            </figure>
          </div>

          <div className="vt-transport-pill">
            <Button size="small" onClick={() => setActiveIndex((activeIndex + shots.length - 1) % shots.length)}>← 上一镜</Button>
            <span>当前聚焦：<b>镜头 {activeShot.id}</b> · {shotNames[activeIndex]}</span>
            <Button size="small" onClick={() => setActiveIndex((activeIndex + 1) % shots.length)}>下一镜 →</Button>
          </div>
        </section>

        {/* 右检查器：选中镜头策略 + 决策 2 门禁 + 预算提交 */}
        <aside className="vt-pane-right">
          <span className="vt-pane-title">选中：镜头 {activeShot.id} · 替换策略</span>

          <div className="vt-box accent">
            <div className="vt-row">
              <strong>{shotNames[activeIndex]}</strong>
              <span className="vt-pill">{activeShot.startSec}–{activeShot.endSec}s</span>
            </div>
            <div>
              <label className="vt-label">处理策略</label>
              <Select
                aria-label={"镜头 " + activeShot.id + " 处理策略"}
                style={{ width: "100%" }}
                value={activeShot.strategy}
                disabled={!allowed}
                options={options}
                onChange={value => changeShot(activeShot.id, value)}
              />
            </div>
          </div>

          <div className="vt-box inset">
            <div className="vt-row">
              <span className="vt-pane-title">决策 2 · 先验门禁</span>
              <span className="vt-pill primary">{plan.pilot ? "已开启先验" : skip ? "已跳过" : "免暂停"}</span>
            </div>
            <div className="vt-muted">
              {plan.pilot
                ? `先试跑镜头 ${plan.pilot.id}（${plan.pilot.endSec - plan.pilot.startSec} 秒）停在 waiting_review 确认，再跑全片。`
                : skip
                  ? "已勾选跳过先验：将全量预留并直接总装。"
                  : plan.count === 1
                    ? "仅替换 1 个镜头，系统自动免除二次暂停。"
                    : "无 Wan 替换镜头，仅使用实拍/原镜总装。"}
            </div>
            <Checkbox disabled={!allowed || !editor || plan.count < 2} checked={skip}
              onChange={event => setSkip(event.target.checked)}>
              跳过先验直接总装（编辑及以上）
            </Checkbox>
          </div>

          {plan.risky && (
            <Alert type="warning" showIcon title="镜头 03 涉及复杂手部交互，建议降级实拍；强行试跑将触发二次确认。" />
          )}

          <div className="vt-box">
            <div className="vt-row"><span className="vt-muted">Wan 替换镜头</span><strong>{plan.count} / 4 镜</strong></div>
            <div className="vt-row"><span className="vt-muted">全量估算</span><strong>{money(plan.full)}</strong></div>
            <div className="vt-row">
              <span className="vt-muted">{plan.pilot ? "本次先验预留" : "本次全量预留"}</span>
              <b className="vt-money">{money(plan.reserve)}</b>
            </div>
            {insufficient && <span className="vt-danger">本次预留预算不足，请调整方案或补足预算。</span>}
            {pilotOnly && <span className="vt-muted">当前余额足够先验预留，放行总装前需补足预算。</span>}
            <Button size="large" type="primary" block disabled={live || !allowed || insufficient} loading={busy}
              onClick={() => plan.risky || skip ? setConfirming(true) : submit("standard")}>
              {live ? "制作尚未接入" : plan.pilot ? "提交关键镜头先验" : "提交并交 Hypit 总装"}
            </Button>
            {results.length > 0 && (
              <Button block onClick={() => preview(results[0])}>打开成片预览与返修</Button>
            )}
          </div>
        </aside>
      </div>

      {/* 底部：4 张逐镜策略卡片轨 */}
      <section className="vt-dock" aria-label="逐镜策略卡片轨">
        <div className="vt-row">
          <span className="vt-pane-title">逐镜策略卡片轨（点击卡片切换中央双屏对照与右侧策略配置）</span>
          <span className="vt-pill primary">放行后统一由 Hypit 总装 TTS 配音与逐词字幕</span>
        </div>
        <div className="vt-strip cols-4">
          {shots.map((shot, index) => (
            <button
              type="button"
              key={shot.id}
              className={cardTone(shot, index === activeIndex)}
              onClick={() => setActiveIndex(index)}
            >
              <div className="vt-row">
                <strong>镜 {shot.id} · {shotNames[index]}{index === activeIndex ? " ★" : ""}</strong>
                <span className="vt-subtle">{shot.startSec}–{shot.endSec}s</span>
              </div>
              <span className={pillTone(shot)}>{strategies[shot.strategy]}</span>
              <span className="vt-subtle">
                {risks[shot.risk]}{shot.risk === "high" ? " · 推荐实拍防穿帮" : ""}
              </span>
            </button>
          ))}
        </div>
      </section>

      <Modal open={confirming} onCancel={() => setConfirming(false)} footer={null}
        title={plan.risky ? (skip ? "确认高风险镜头试跑并跳过先验" : "确认高风险镜头试跑") : "确认跳过关键镜头先验"}>
        {plan.risky && <p>镜头 03 涉及复杂手部交互，开源 Wan 可能改变手指、商品外观或标识。</p>}
        {skip && <p>跳过样片审阅将一次预留 {money(plan.full)}，直接交 Hypit 总装。</p>}
        {plan.risky && skip && <p>选择降级会将高风险镜头改为实拍，同时恢复默认先验规则。</p>}
        {!plan.risky && skip && <p>恢复默认先验将先预留 {money(alternative.reserve)}，等待人工审阅样片。</p>}
        {alternativeInsufficient && <Alert type="error" showIcon
          title={`降级后需预留 ${money(alternative.reserve)}，当前余额不足。`} />}
        <p>系统将记录本次选择、项目、操作人和时间。</p>
        <div className="vt-actions">
          <Button disabled={busy || alternativeInsufficient} onClick={() => submit(plan.risky ? "fallback" : "standard")}>
            {plan.risky ? "将高风险镜降级实拍" : "恢复默认先验并提交"}
          </Button>
          <Button danger type="primary" loading={busy} onClick={() => submit("force")}>
            {plan.risky ? (skip ? "确认强行试跑并跳过先验，写入审计记录" : "确认强行试跑并写审计记录")
              : "确认跳过先验并写审计记录"}
          </Button>
        </div>
      </Modal>
    </>
  );
}

function PilotReview({ run }: { run: Run }) {
  const { project, host, busy, execute, preview } = useVideoTools();
  if (!run.pilot || run.input.tool !== "element-swap") return null;
  const pilot = run.pilot;
  const shots = run.input.shots;
  const remaining = swapPlan(shots, false).full - run.reservedCents;
  const remainingInsufficient = remaining > project.availableCents;

  async function review(decision: ReviewInput["decision"]) {
    if (busy || remainingInsufficient) return;
    const result = await execute(() => host.review({ projectId: project.id, runId: run.id, decision }));
    if (result) preview(result);
  }

  return (
    <>
      <div className="vt-studio-grid">
        <aside className="vt-pane-left">
          <span className="vt-pane-title">关键镜头先验审阅</span>
          <div className="vt-box warning">
            <strong style={{ color: "var(--vw-status-warning)" }}>waiting_review · 待确认</strong>
            <span className="vt-muted">先跑 1 个关键镜头确认商品外观和自然度，再决定是否放行其余镜头。</span>
          </div>
          <div className="vt-box inset">
            <span className="vt-pane-title">先验镜头参数</span>
            <div className="vt-muted">镜头 {pilot.id} · {pilot.startSec}–{pilot.endSec} 秒</div>
            <div className="vt-muted">策略：{strategies[pilot.strategy]}</div>
            <div className="vt-muted">算力：{run.usage?.gpuSeconds} gpu_seconds · pending</div>
          </div>
        </aside>

        <section className="vt-stage-canvas">
          <div className="vt-stage-bar">
            <span>先验样片对比 · 镜头 {pilot.id}</span>
            <span className="vt-pill primary">开源 Wan {pilot.strategy === "swap_object" ? "VACE" : "Animate"} · 720p 无字幕</span>
          </div>

          <div className="vt-dual-stage">
            <figure className="vt-cinema-card">
              <div className="vt-row"><strong>原底片画面</strong><span className="vt-pill">Before</span></div>
              <div className="vt-cinema-frame"><Scene product={project.product} variant={Number(pilot.id) - 1} original /></div>
              <figcaption className="vt-muted">原始底片关键镜头</figcaption>
            </figure>
            <figure className="vt-cinema-card after">
              <div className="vt-row"><strong>开源 Wan 替换样片</strong><span className="vt-pill primary">After · 720p</span></div>
              <div className="vt-cinema-frame"><Scene product={project.product} variant={Number(pilot.id) - 1} /></div>
              <figcaption className="vt-muted">请核对商品外观、Logo、手部与人物边缘</figcaption>
            </figure>
          </div>

          <div className="vt-transport-pill">
            <span className="vt-pill">待检查 · 商品外观与 Logo 是否变形</span>
            <span className="vt-pill">待检查 · 手部与边缘是否闪烁</span>
            <Button danger disabled={busy || remainingInsufficient} onClick={() => review("fallback")}>一键降级实拍</Button>
            <Button type="primary" disabled={remainingInsufficient} loading={busy} onClick={() => review("approve")}>放行并交 Hypit 总装</Button>
          </div>
        </section>

        <aside className="vt-pane-right">
          <span className="vt-pane-title">异步推理阶段（离开不中断）</span>
          <div className="vt-stages">
            <div className="vt-stage-step done">1. 排队 wan_gpu ✓</div>
            <div className="vt-stage-step done">2. SAM2/DWPose ✓</div>
            <div className="vt-stage-step done">3. Wan 重绘 ✓</div>
            <div className="vt-stage-step waiting">4. waiting_review</div>
          </div>

          <div className="vt-box">
            <div className="vt-row"><span className="vt-muted">已消耗算力</span><span>{run.usage?.gpuSeconds} gpu_s (pending)</span></div>
            <div className="vt-row"><span className="vt-muted">放行或降级需追加预留</span><b className="vt-money">{money(remaining)}</b></div>
            {remainingInsufficient && (
              <span role="alert" className="vt-danger">
                余额不足，请补足 {money(remaining - project.availableCents)} 后再放行或降级实拍。
              </span>
            )}
            <Button type="primary" size="large" block disabled={remainingInsufficient} onClick={() => review("approve")} loading={busy}>
              放行并交 Hypit 总装
            </Button>
            <Button block onClick={() => review("fallback")} disabled={busy || remainingInsufficient}>
              一键降级实拍
            </Button>
            <span className="vt-subtle">降级后以实拍替代此镜头，保留已发生的试跑用量记录。</span>
          </div>
        </aside>
      </div>

      <section className="vt-dock" aria-label="逐镜策略总览">
        <div className="vt-row">
          <span className="vt-pane-title">本次任务逐镜策略轨（已锁定）</span>
          <span className="vt-pill warning">正在等待镜头 {pilot.id} 人工先验确认</span>
        </div>
        <div className="vt-strip cols-4">
          {shots.map((shot, index) => (
            <div key={shot.id} className={cardTone(shot, shot.id === pilot.id)}>
              <div className="vt-row">
                <strong>镜 {shot.id} · {shotNames[index]}{shot.id === pilot.id ? " ★ 先验" : ""}</strong>
                <span className="vt-subtle">{shot.startSec}–{shot.endSec}s</span>
              </div>
              <span className={pillTone(shot)}>{strategies[shot.strategy]}</span>
            </div>
          ))}
        </div>
      </section>
    </>
  );
}

import type {
  Asset, AuditEvent, OutputVersion, Product, Project, Role, Run, Shot,
  SwapInput, UsageScope, VideoToolsHost,
} from "./types";

export const products = {
  lamp: { name: "便携台灯", claims: ["三档调光", "可折叠灯臂"], forbidden: ["治近视", "医疗级护眼"] },
  cup: { name: "保温随行杯", claims: ["旋拧杯盖", "双层杯身"], forbidden: ["永久保温", "绝对防漏"] },
};

export const scopes: Record<UsageScope, string> = {
  reference_only: "仅供参考",
  licensed_editable: "授权可编辑",
  internal_original: "自有实拍",
};

export function canEdit(role: Role) {
  return role === "editor" || role === "admin";
}

export function authorizedAssets(project: Project) {
  return project.assets.filter(asset => asset.projectId === project.id &&
    (asset.scope === "internal_original" || asset.scope === "licensed_editable"));
}

export function validUrl(value: string) {
  return URL.canParse(value) && ["https:", "http:"].includes(new URL(value).protocol);
}

function sampleProject(id: string, name: string, product: Product, role: Role, availableCents: number): Project {
  const lamp = product === "lamp";
  const facts = products[product];
  const clip = (key: string, title: string, scope: UsageScope, durationSec: number): Asset => ({
    id: id + "-" + key, versionId: id + "-" + key + "-v1", projectId: id,
    name: title + ".mp4", scope, durationSec,
  });

  return {
    id, name, role, product, availableCents, scriptVersionId: id + "-script-v1",
    claims: facts.claims, forbidden: facts.forbidden,
    assets: [
      { ...clip("ref", lamp ? "桌面好物分享" : "通勤好物分享", "reference_only", 15),
        referenceUrl: "https://example.com/videos/" + id },
      clip("scene", lamp ? "书桌阅读场景" : "晨间通勤场景", "licensed_editable", 15),
      clip("detail", lamp ? "触控开关特写" : "旋拧杯盖特写", "internal_original", 15),
      clip("wide", lamp ? "台灯桌面全景" : "随行杯全景", "internal_original", 15),
    ],
  };
}

export const sampleShots: Shot[] = [
  { id: "01", startSec: 0, endSec: 3, risk: "low", strategy: "swap_object" },
  { id: "02", startSec: 3, endSec: 7, risk: "medium", strategy: "swap_object" },
  { id: "03", startSec: 7, endSec: 12, risk: "high", strategy: "fallback_real_clip" },
  { id: "04", startSec: 12, endSec: 15, risk: "low", strategy: "keep_or_real_clip" },
];

export const cloneCents = 800;
export const revisionCents = 200;
export const money = (cents: number) => "¥" + (cents / 100).toFixed(2);
const shotCents = 500;

function isReplacement(shot: Shot) {
  return shot.strategy === "swap_character" || shot.strategy === "swap_object";
}

function isRiskyReplacement(shot: Shot) {
  return shot.risk === "high" && isReplacement(shot);
}

export function fallbackShots(shots: Shot[]): Shot[] {
  return shots.map(shot => isRiskyReplacement(shot) ? { ...shot, strategy: "fallback_real_clip" } : shot);
}

function resolveSwap(input: SwapInput): SwapInput {
  if (input.decision !== "fallback") return input;
  // Only a change from a high-risk Wan replacement counts as a downgrade.
  return {
    ...input, shots: fallbackShots(input.shots), skipPilot: false,
    decision: input.shots.some(isRiskyReplacement) ? "fallback" : "standard",
  };
}

export function swapPlan(shots: Shot[], skipPilot: boolean) {
  const replacements = shots.filter(isReplacement);
  const risky = replacements.find(shot => shot.risk === "high");
  const priority = risky ?? replacements.find(shot => shot.risk === "medium") ?? replacements[0];
  const pilot = replacements.length > 1 && !skipPilot ? priority : undefined;
  const full = 600 + shotCents * replacements.length;
  return { count: replacements.length, risky, pilot, full, reserve: pilot ? shotCents : full };
}

function event(projectId: string, runId: string, action: string): AuditEvent {
  return { projectId, runId, action, at: new Date().toISOString(), actor: "演示成员" };
}

function output(id: string, reservedCents: number, revision?: OutputVersion["revision"]): OutputVersion {
  const label = revision ? "v2" : "v1";
  return {
    label, reservedCents, revision,
    videoVersionId: id + "-" + label + "-mp4",
    bundleVersionId: id + "-" + label + "-svml",
  };
}

function validateSwap(project: Project, input: SwapInput) {
  if (!authorizedAssets(project).some(asset => asset.versionId === input.sourceVersionId)) {
    throw new Error("底片缺少编辑授权。");
  }
  const valid = input.shots.length === sampleShots.length && sampleShots.every((shot, index) => {
    const current = input.shots[index];
    return current.id === shot.id && current.risk === shot.risk &&
      current.startSec === shot.startSec && current.endSec === shot.endSec &&
      ["keep_or_real_clip", "swap_character", "swap_object", "fallback_real_clip"].includes(current.strategy);
  });
  if (!valid) throw new Error("镜头信息已变化，请重新选择。");
  const plan = swapPlan(input.shots, input.skipPilot);
  if (input.skipPilot && (!canEdit(project.role) || plan.count < 2)) {
    throw new Error("当前任务不可跳过先验。");
  }
  if ((plan.risky || input.skipPilot) && input.decision !== "force") {
    throw new Error("请先确认风险。");
  }
  return plan;
}

// One isolated mock per mounted tools layout. No file contents leave the browser.
export function createMockHost(): VideoToolsHost {
  let projects = [
    sampleProject("proj_lamp_01", "便携台灯商品演示", "lamp", "editor", 12800),
    sampleProject("proj_cup_01", "保温随行杯演示", "cup", "member", 8650),
  ];
  let runs: Run[] = [];

  function getProject(id: string) {
    const project = projects.find(item => item.id === id);
    if (!project) throw new Error("项目不存在或无访问权限。");
    return project;
  }

  function updateProject(project: Project) {
    projects = projects.map(item => item.id === project.id ? project : item);
  }

  function save(run: Run, additionalCents: number) {
    const project = getProject(run.input.projectId);
    if (project.availableCents < additionalCents) throw new Error("项目预算不足，请调整方案。");
    updateProject({ ...project, availableCents: project.availableCents - additionalCents });
    // A revision updates an existing task without changing its creation order.
    runs = runs.some(item => item.id === run.id)
      ? runs.map(item => item.id === run.id ? run : item)
      : [run, ...runs];
    return run;
  }

  return {
    async load() {
      return { projects, runs };
    },
    async createProject(name, product) {
      if (!name.trim() || projects.some(item => item.name === name.trim())) {
        throw new Error("请输入未使用的项目名称。");
      }
      const project = sampleProject(crypto.randomUUID(), name.trim(), product, "editor", 10000);
      projects = [...projects, project];
      return project;
    },
    async bindReference(projectId, url, file) {
      const project = getProject(projectId);
      if (!validUrl(url) || !/\.mp4$/i.test(file.name) || !file.size ||
        (file.type && file.type !== "video/mp4")) throw new Error("请选择有效的 MP4 文件并填写参考链接。");
      const id = crypto.randomUUID();
      const asset: Asset = {
        id, projectId, versionId: id + "-v1", scope: "reference_only",
        name: file.name, referenceUrl: url, durationSec: 15,
      };
      updateProject({ ...project, assets: [...project.assets, asset] });
      return asset;
    },
    async submit(request) {
      const input = request.tool === "element-swap" ? resolveSwap(request) : request;
      const project = getProject(input.projectId);
      const jobs = runs.filter(run => run.input.projectId === project.id && run.input.tool === input.tool);
      const existing = jobs.find(run => run.input.idempotencyKey === input.idempotencyKey);
      if (existing) return existing;
      if (jobs.some(run => run.status === "waiting_review")) throw new Error("请先完成样片审阅。");
      if (input.scriptVersionId !== project.scriptVersionId) throw new Error("请更新脚本版本。");
      const id = crypto.randomUUID();
      const audit: AuditEvent[] = [];
      const log = (action: string) => audit.push(event(project.id, id, action));
      let reserve = cloneCents;
      let pilot: Shot | undefined;
      let gpuShots = 0;
      if (input.tool === "viral-clone") {
        const reference = project.assets.find(asset => asset.versionId === input.referenceVersionId);
        const pool = authorizedAssets(project);
        if (!reference || !validUrl(input.referenceUrl) || reference.referenceUrl !== input.referenceUrl ||
          input.slotVersionIds.length !== 3 || !input.slotVersionIds.every(key => pool.some(asset => asset.versionId === key))) {
          throw new Error("请检查参考 MP4、来源链接和授权素材。");
        }
        log("仅复用结构，已排除原人声与 BGM");
      } else {
        const plan = validateSwap(project, input);
        reserve = plan.reserve;
        pilot = plan.pilot;
        gpuShots = pilot ? 1 : plan.count;
        if (plan.risky && input.decision === "force") log("确认强行试跑高风险镜头");
        if (input.decision === "fallback") log("高风险镜头已降级实拍");
        if (input.skipPilot) log("项目编辑跳过先验，全量预留 " + money(reserve));
        if (plan.count === 1) log("单镜替换，免二次暂停");
        if (pilot) log("镜头 " + pilot.id + " 试跑，等待人工确认");
      }
      if (!pilot) log("Hypit 总装 v1，待质检审核");
      return save({
        id, rootDeliveryTaskId: id, input, audit, pilot, reservedCents: reserve,
        status: pilot ? "waiting_review" : "completed",
        usage: gpuShots ? { gpuSeconds: 94.5 * gpuShots, billingStatus: "pending" } : undefined,
        versions: pilot ? [] : [output(id, reserve)],
      }, reserve);
    },
    async review(review) {
      const { projectId, runId, decision } = review;
      const run = runs.find(item => item.id === runId && item.input.projectId === projectId);
      if (!run || run.input.tool !== "element-swap" || !run.pilot) throw new Error("未找到样片。");
      if (run.status === "completed") return run;
      const plan = swapPlan(run.input.shots, false);
      const action = decision === "approve" ? "样片已放行" : "样片已降级实拍";
      const audit = [...run.audit, event(projectId, runId, "镜头 " + run.pilot.id + " " + action + "，Hypit 总装 v1，待质检审核")];
      return save({
        ...run, status: "completed", audit, review, reservedCents: plan.full,
        usage: { gpuSeconds: 94.5 * plan.count, billingStatus: "pending" },
        versions: [output(runId, plan.full)],
      }, plan.full - run.reservedCents);
    },
    async revise(input) {
      const run = runs.find(item => item.rootDeliveryTaskId === input.rootDeliveryTaskId &&
        item.input.projectId === input.projectId);
      if (!run || run.versions[0]?.videoVersionId !== input.baseVersionId ||
        input.startMs !== 3000 || !input.feedback.trim()) throw new Error("请检查返修版本和反馈。");
      if (run.versions[1]?.revision?.idempotencyKey === input.idempotencyKey) return run;
      if (run.versions.length !== 1) throw new Error("v2 已归档，不能覆盖。");
      return save({
        ...run, versions: [...run.versions, output(run.id, revisionCents, input)],
        audit: [...run.audit, event(input.projectId, run.id, "00:03 返修生成 v2，待重新质检审核")],
      }, revisionCents);
    },
    async getBundle(projectId, bundleVersionId) {
      const project = getProject(projectId);
      const run = runs.find(item => item.input.projectId === projectId &&
        item.versions.some(version => version.bundleVersionId === bundleVersionId));
      if (!run || !canEdit(project.role)) throw new Error("无权下载此项目工程。");
      const version = run.versions.find(item => item.bundleVersionId === bundleVersionId);
      const shots = run.input.tool === "element-swap" ? run.input.shots : undefined;
      const finalShots = shots?.map(shot => run.review?.decision === "fallback" && shot.id === run.pilot?.id
        ? { ...shot, strategy: "fallback_real_clip" } : shot);
      const manifest = { mock: true, rootDeliveryTaskId: run.rootDeliveryTaskId, input: run.input, finalShots, version };
      return new Blob([JSON.stringify(manifest, null, 2)], { type: "application/json" });
    },
  };
}

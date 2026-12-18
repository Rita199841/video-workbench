import type { Asset } from "../video-tools/types";
import type { StoryRun, StoryVersion } from "../video-tools/live-host";

export type Preset = "viral-clone" | "element-swap";
export type StudioStory = StoryRun & { reference_version_id: string; latest: StoryVersion };
export type Validation = {
  status: "validated_only"; swapCount: number; pilotSlotId: string | null;
  referenceChanged: boolean; message: string;
};

export interface Shot {
  id: string;
  startSec: number;
  endSec: number;
  risk: "low" | "medium" | "high";
}

export type RealSlot = Shot & {
  mode: "real_clip" | "fallback_real_clip";
  clipVersionId: string;
};

export type CloudModel = "swanyo_kling" | "swanyo_seedance" | "bailian_wan" | "bailian_kling";
export type ObjectProvider = CloudModel | "wan_vace_local" | "jimeng";
export type SwapExecution = CloudModel | "local" | "handoff";

export type SwapSlot = Shot & {
  swapSourceVersionId: string;
  /** Product lock for swap_object, character lock for swap_character. */
  visualLockVersionId: string;
  fallbackClipVersionId?: string;
} & (
  | { mode: "swap_object"; provider?: ObjectProvider }
  | { mode: "swap_character"; provider?: "wan_animate_local" | "jimeng" }
);

export type TrackBSlot = RealSlot | SwapSlot;

export interface TrackBSubmission {
  projectId: string;
  scriptVersionId: string;
  idempotencyKey: string;
  referenceUrl: string;
  referenceVersionId: string;
  slots: TrackBSlot[];
  skipPilot: boolean;
  decision: "standard" | "force" | "fallback";
}

export function isSwap(slot: TrackBSlot): slot is SwapSlot {
  return slot.mode === "swap_object" || slot.mode === "swap_character";
}
const defaultObjectProvider = "wan_vace_local";
export type Mode = TrackBSlot["mode"];
export const modes = {
  real_clip: "自有实拍填槽", swap_object: "替换物品", swap_character: "替换人物",
  fallback_real_clip: "降级实拍",
};
export const risks = { low: "低风险", medium: "中风险", high: "高风险" };
export type Spec = Shot & { title: string; caption: string; clip?: string };

export const timecode = (sec: number) =>
  [Math.floor(sec / 60), Math.floor(sec % 60)].map(n => String(n).padStart(2,"0")).join(":") +
  (sec % 1 ? "." + String(Math.round(sec * 1000) % 1000).padStart(3, "0").replace(/0+$/, "") : "");

export function specsFor(script: StoryVersion): Spec[] {
  let end = 0;
  return script.shots.map((s, i) => {
    const start = end;
    end += s.duration_ms;
    // Match the immutable IDs and integer millisecond windows in P3.
    return {
      id: "S" + String(i+1).padStart(2,"0"),
      startSec: start/1000, endSec: end/1000,
      title: s.purpose, caption: s.subtitle, clip: s.asset_version_id ?? undefined,
      risk: /hand|finger|person|people|human|actor|face|手|指|人物|人脸|面部|真人/i.test(s.visual) ? "high" : "medium",
    };
  });
}

export function changeMode(slot: TrackBSlot, mode: Mode, pool: Asset[], defaultSource?: string): TrackBSlot {
  if (slot.mode === mode) return slot;
  const { id, startSec, endSec, risk } = slot;
  const span = { id, startSec, endSec, risk };
  const old = isSwap(slot) ? slot : undefined;
  const clip = isSwap(slot) ? slot.fallbackClipVersionId : slot.clipVersionId;
  const clipVersionId = clip || pool[0]?.versionId || "";
  if (mode === "real_clip" || mode === "fallback_real_clip") return { ...span, mode, clipVersionId };
  const swapSourceVersionId = old?.swapSourceVersionId ?? defaultSource ?? clipVersionId;
  const visualLockVersionId = pool.find(a => a.versionId !== swapSourceVersionId)?.versionId ?? clipVersionId;
  const base = { ...span, swapSourceVersionId, visualLockVersionId, fallbackClipVersionId: clipVersionId };
  return mode === "swap_object" ? { ...base, mode, provider: defaultObjectProvider }
    : { ...base, mode, provider: "wan_animate_local" };
}

export function presetSlots(specs: Spec[], preset: Preset, pool: Asset[], source?: string): TrackBSlot[] {
  let replacements = 0;
  return specs.map(({id, startSec, endSec, risk, clip}, i) => {
    const mode = preset === "viral-clone" ? "real_clip" : risk === "high" ? "fallback_real_clip"
      : replacements < 2 ? "swap_object" : "real_clip";
    if (mode === "swap_object") replacements++;
    return changeMode({id, startSec, endSec, risk, mode:"real_clip",
      clipVersionId: clip ?? pool[i % Math.max(pool.length,1)]?.versionId ?? ""}, mode, pool, source);
  });
}

export function conflict(slot: TrackBSlot, pool: Asset[]) {
  const allowed = (key: string) => pool.some(a => a.versionId === key);
  if (!isSwap(slot)) return allowed(slot.clipVersionId) ? "" : "请选择本项目已授权的实拍素材。";
  if (!allowed(slot.swapSourceVersionId)) return "底片未获编辑授权。请选择授权底片，或切换为自有实拍填槽。";
  if (!allowed(slot.visualLockVersionId)) return "请选择本项目已授权的视觉参考。";
  if (slot.fallbackClipVersionId && !allowed(slot.fallbackClipVersionId)) return "请选择授权降级素材。";
  return "";
}

export function slotPlan(slots: TrackBSlot[], skipPilot: boolean) {
  const swaps = slots.filter(isSwap);
  const risky = swaps.find(slot => slot.risk === "high");
  const priority = risky ?? swaps.find(slot => slot.risk === "medium") ?? swaps[0];
  return {count: swaps.length, risky, pilot: swaps.length > 1 && !skipPilot ? priority : undefined};
}
export function usesLockedClips(specs: Spec[], slots: TrackBSlot[]) {
  return specs.length === slots.length && slots.every((slot, i) =>
    !isSwap(slot) && slot.clipVersionId === specs[i].clip && slot.id === specs[i].id);
}

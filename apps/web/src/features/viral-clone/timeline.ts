import type { StoryShot as BaseShot, TimelinePlan } from "../video-tools/live-host";
export type CaptionStyle = {x:number; y:number; font_size:number};
export type StoryShot = BaseShot & { caption_style?: CaptionStyle };

export const defaultStyle: CaptionStyle = { x: 360, y: 996, font_size: 46 };
export const clamp = (n: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, n));
export const numberLabel = (index: number) => String(index + 1).padStart(2, "0");

export function boundaries(shots: StoryShot[]) {
  const marks = [0];
  for (const shot of shots) marks.push(marks[marks.length - 1] + shot.duration_ms);
  return marks;
}

// Roll one cut. The outside edges of the pair stay fixed, including any
// pre-existing sub-frame offsets. Snap the moved boundary to the 30 fps clock.
export function roll(shots: StoryShot[], index: number, targetMs: number) {
  if (index < 0 || index >= shots.length - 1 || !Number.isFinite(targetMs)) return shots;
  const marks = boundaries(shots);
  const start = marks[index], end = marks[index + 2];
  const cut = clamp(Math.round(Math.round(targetMs * 30 / 1000) * 1000 / 30), start + 500, end - 500);
  if (cut === marks[index + 1]) return shots;
  return shots.map((s, i) => i === index ? { ...s, duration_ms: cut - start }
    : i === index + 1 ? { ...s, duration_ms: end - cut } : s);
}

export function captionBounds(style: CaptionStyle, width: number, height: number) {
  const dx = Math.min(360, Math.max(36, Math.ceil(width / 2) + 24));
  const dy = Math.min(640, Math.max(64, Math.ceil(height / 2) + 24));
  return { x: clamp(Math.round(style.x), dx, 720 - dx), y: clamp(Math.round(style.y), dy, 1280 - dy),
    font_size: clamp(Math.round(style.font_size), 24, 88) };
}

// Persist only editable fields. Never restore external paths, evidence, or asset IDs
// from browser storage. The server rechecks the complete plan at every handoff.
export function fields(s: StoryShot) {
  return { subtitle: s.subtitle, voiceover: s.voiceover, visual: s.visual,
    duration_ms: s.duration_ms, caption_style: s.caption_style };
}

export function restore(shots: StoryShot[], data: unknown): StoryShot[] {
  if (!Array.isArray(data) || data.length !== shots.length || !data.every(s =>
    s && typeof s.subtitle === "string" && s.subtitle.length <= 128 &&
    typeof s.visual === "string" && typeof s.voiceover === "string" &&
    Number.isInteger(s.duration_ms) && s.duration_ms >= 500 &&
    (s.caption_style == null || (["x","y","font_size"].every(k => Number.isInteger(s.caption_style[k]))
      && s.caption_style.x >= 36 && s.caption_style.x <= 684 && s.caption_style.y >= 64
      && s.caption_style.y <= 1216 && s.caption_style.font_size >= 24 && s.caption_style.font_size <= 88)))
    || boundaries(data).at(-1) !== boundaries(shots).at(-1)) return shots;
  return shots.map((s, i) => {
    const {caption_style:style,...editable}=fields(data[i]);
    return {...s,...editable,caption_style:style ? {x:style.x,y:style.y,font_size:style.font_size} : undefined};
  });
}

export function same(a: StoryShot, b: StoryShot) {
  return JSON.stringify(fields(a)) === JSON.stringify(fields(b));
}

export function usedAssets(shots: StoryShot[]) {
  return [...new Set(shots.flatMap(s => s.asset_version_id ? [s.asset_version_id] : []))];
}

export function editPayload(shots: StoryShot[], asset: string, instruction: string): TimelinePlan {
  return {shots: shots.map(({duration_ms,subtitle,caption_style}) =>
    ({duration_ms,subtitle,caption_style})), asset_version_id:asset, picture:instruction.trim()||null};
}

export function canAdopt(
  draft: {status:string; id:string; payload:TimelinePlan; sample:{sha256:string}|null}|undefined,
  viewed:string, accepted:string,
) {
  if (!draft || draft.status!=="ready") return false;
  if (!draft.payload.picture) return !draft.sample;
  return !!draft.sample && /^[a-f0-9]{64}$/.test(draft.sample.sha256) &&
    draft.id===viewed && draft.id===accepted;
}

"""Reconcile a rendered cut with its G1 plan and surface v0.4 review prompts."""

from uuid import UUID

from pydantic import ValidationError

from .adapter import Check
from .build_tables import CTA_FALLBACK
from .mix import FPS

_WIDE = {"SCN", "SET"}


def _slots(numbers: list[int]) -> str:
    first = "、".join(map(str, numbers[:4]))
    return f"第 {first} 段" if len(numbers) <= 4 else f"第 {first} 等 {len(numbers)} 段"


def assess(
    segments: list[dict],
    shots: list[dict],
    actual_frames: list[int],
    frame_count: int,
    durations: dict[str, int],
) -> tuple[bool, list[str]]:
    """Check stored measurements using the caller's project-scoped asset durations.

    Return the first technical failure or a short list of non-blocking editorial prompts.
    File integrity, rights checks and human decisions belong to the caller.
    """
    if (
        not all(isinstance(values, list) for values in (segments, shots, actual_frames))
        or not 1 <= len(segments) <= 60
        or len(segments) != len(shots)
        or len(shots) != len(actual_frames)
        or type(frame_count) is not int
        or not isinstance(durations, dict)
    ):
        return False, ["叙事段、画面或实测帧数记录不完整。"]

    seen = set()
    categories = []
    repeated, adjacent, substitutions, slowed = [], [], [], []
    last_ms = last_frame = 0
    for slot, (raw, shot, actual) in enumerate(zip(segments, shots, actual_frames, strict=True), 1):
        try:
            line = Check.model_validate(raw, strict=True)
        except ValidationError:
            return False, [f"第 {slot} 段预检记录无效。"]
        if (
            not isinstance(shot, dict)
            or type(shot.get("slot")) is not int
            or shot["slot"] != slot
            or line.slot != slot
            or not line.mix_ok
            or line.start_ms != last_ms
            or not last_ms < line.end_ms <= 300_000
        ):
            return False, [f"第 {slot} 段的预检、顺序或时间边界异常。"]

        # Round cumulative boundaries like the renderer. Equal totals can hide a short shot.
        end = (line.end_ms * FPS + 500) // 1000
        frames = end - last_frame
        if (
            frames <= 0
            or type(shot.get("frames")) is not int
            or type(actual) is not int
            or shot["frames"] != frames
            or actual != frames
        ):
            return False, [f"第 {slot} 段应为 {frames} 帧。请核对配片与实测帧数。"]

        category = line.category_code
        if line.substitute is not None:
            if line.substitute not in CTA_FALLBACK.get(category, ()):
                return False, [f"第 {slot} 段未使用允许的替代分类。"]
            category = line.substitute
            substitutions.append(slot)
        if shot.get("category_code") != category:
            return False, [f"第 {slot} 段素材分类与预检不符。"]

        key, start = shot.get("asset_version_id"), shot.get("start_ms")
        try:
            if not isinstance(key, str) or str(UUID(key)) != key:
                raise ValueError
        except ValueError:
            return False, [f"第 {slot} 段素材版本无效。"]
        duration = durations.get(key)
        if type(duration) is not int or type(start) is not int or start < 0:
            return False, [f"第 {slot} 段缺少有效素材时长或入点。"]
        available = duration - start
        need = ((line.end_ms - last_ms) * 3 + 3) // 4
        if line.need_ms != need or available < need or available * FPS < frames * 750:
            return False, [f"第 {slot} 段的最低时长或入点后可用时长异常。"]

        if available * FPS < frames * 1000:
            slowed.append(slot)
        if key in seen:
            repeated.append(slot)
        if categories and categories[-1] == category:
            adjacent.append(slot)
        seen.add(key)
        categories.append(category)
        last_frame, last_ms = end, line.end_ms

    if last_frame != frame_count:
        return False, [f"成片总帧数与分段累计的 {last_frame} 帧不符。"]

    warnings = []
    if not _WIDE.intersection(categories):
        warnings.append("没有 SCN 或 SET 全景。请核对场景交代。")
    elif categories[0] not in _WIDE:
        warnings.append("首段不是全景。请核对开场信息是否清晰。")
    for numbers, reason in (
        (repeated, "重复使用了前面的素材"),
        (substitutions, "使用了替代分类"),
        (adjacent, "与上一段同类"),
        (slowed, "按登记时长需要慢放"),
    ):
        if numbers:
            warnings.append(f"{_slots(numbers)}{reason}。")
    return True, warnings

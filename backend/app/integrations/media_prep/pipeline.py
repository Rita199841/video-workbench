"""End-to-end upgraded Batch B pipeline: FFmpeg shot prep + pluggable vision_analyst tagging."""

from __future__ import annotations

import json
from pathlib import Path

from app.harness.registry import SKILLS_ROOT, load_skill_manifest, read_skill_schema
from app.integrations.plugin_contracts import CategorySpec, PackConfig, shot_categories

from .probe import probe_video
from .proxy import build_contact_sheet, build_proxy, extract_shot_thumbnails
from .scene_detect import detect_shots
from .schemas import MediaPrepResult, WorkbenchStockDraft
from .slicer import slice_shots
from .vision_providers import VisionProvider, VisionTagRequest

_DEFAULT_SKILL_DIR = SKILLS_ROOT / "asset-tagging"


def _load_asset_tagging_skill(skill_dir: Path) -> tuple[str, dict]:
    manifest = load_skill_manifest(skill_dir / "manifest.yaml")
    prompt_text = (skill_dir / manifest.prompt_file).read_text(encoding="utf-8")
    output_schema = read_skill_schema(skill_dir, manifest.output_schema)
    if not isinstance(output_schema, dict):
        raise ValueError("Tagging requires an object schema")
    return prompt_text, output_schema


def run_media_prep(
    video_path: Path,
    out_dir: Path,
    *,
    pack_config: PackConfig | None = None,
    categories: list[CategorySpec] | None = None,
    provider: VisionProvider | None = None,
    source_id: str | None = None,
    scene_threshold: float = 0.30,
    min_shot_ms: int = 600,
    max_shot_ms: int | None = None,
    make_proxy: bool = True,
    make_contact_sheet: bool = True,
    do_slice: bool = False,
    copy_streams: bool = False,
    skill_dir: Path = _DEFAULT_SKILL_DIR,
    ffmpeg_bin: str | None = None,
    ffprobe_bin: str | None = None,
) -> MediaPrepResult:
    """Run deterministic local prep and optional multimodal tagging into `out_dir`."""
    out_dir = out_dir.expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    pack = pack_config or PackConfig()
    active_categories = categories if categories is not None else shot_categories(pack)
    warnings: list[str] = []

    probe = probe_video(video_path, ffprobe_bin=ffprobe_bin)
    resolved_source_id = source_id or f"SRC-{probe.sha256[:10].upper()}"

    shots = detect_shots(
        probe,
        source_id=resolved_source_id,
        scene_threshold=scene_threshold,
        min_shot_ms=min_shot_ms,
        max_shot_ms=max_shot_ms,
        ffmpeg_bin=ffmpeg_bin,
    )

    proxy_artifact = None
    thumb_source = Path(probe.source_path)
    if make_proxy:
        proxy_path = out_dir / "proxy" / f"{resolved_source_id}_720p.mp4"
        proxy_artifact = build_proxy(
            probe,
            proxy_path,
            ffmpeg_bin=ffmpeg_bin,
            ffprobe_bin=ffprobe_bin,
        )
        thumb_source = Path(proxy_artifact.proxy_path)
        if not proxy_artifact.within_astra_limit:
            warnings.append(
                "720p 代理体积仍超过 GPT-6.3 Astra 512 MiB 上限,建议分段或改用关键帧打标模式。"
            )

    shots = extract_shot_thumbnails(
        thumb_source,
        shots,
        out_dir / "thumbnails",
        ffmpeg_bin=ffmpeg_bin,
    )

    if make_contact_sheet and proxy_artifact is not None:
        sheet = build_contact_sheet(
            shots,
            out_dir / "proxy" / f"{resolved_source_id}_contact_sheet.jpg",
            ffmpeg_bin=ffmpeg_bin,
        )
        if sheet:
            proxy_artifact = proxy_artifact.model_copy(update={"contact_sheet_path": str(sheet)})

    if do_slice:
        shots = slice_shots(
            probe,
            shots,
            out_dir / "shots",
            skip_black_filtered=True,
            copy_streams=copy_streams,
            ffmpeg_bin=ffmpeg_bin,
        )

    tags = []
    cost_report = None
    if provider is not None:
        if not active_categories:
            warnings.append(
                "未提供动态类目表(shot_categories),打标结果将标记为 UNKNOWN 待人工归类。"
            )
        prompt_text, output_schema = _load_asset_tagging_skill(skill_dir)
        min_conf = float(pack.get("governance", {}).get("min_tag_confidence", 0.65))
        tag_request = VisionTagRequest(
            source_probe=probe,
            proxy_path=Path(proxy_artifact.proxy_path) if proxy_artifact else None,
            shots=shots,
            categories=active_categories,
            pack_config=pack,
            skill_prompt=prompt_text,
            output_schema=output_schema,
            min_confidence=min_conf,
        )
        tags, cost_report = provider.tag_shots(tag_request)

    tag_by_id = {tag.shot_id: tag for tag in tags}
    inventory_draft: list[WorkbenchStockDraft] = []
    for shot in shots:
        tag = tag_by_id.get(shot.shot_id)
        inventory_draft.append(
            WorkbenchStockDraft(
                shot_id=shot.shot_id,
                source_path=probe.source_path,
                sliced_path=shot.sliced_path,
                thumbnail_path=shot.thumbnail_path,
                start_ms=shot.start_ms,
                end_ms=shot.end_ms,
                duration_ms=shot.duration_ms,
                category_code=tag.category_code if tag else "UNKNOWN",
                confidence=tag.confidence if tag else 0.0,
                usable=tag.usable if tag else (not shot.is_black_filtered),
                needs_human_review=tag.needs_human_review if tag else True,
                visual_summary=tag.visual_summary if tag else "Untagged shot candidate.",
            )
        )

    result = MediaPrepResult(
        source_id=resolved_source_id,
        probe=probe,
        proxy=proxy_artifact,
        shots=shots,
        tags=tags,
        inventory_draft=inventory_draft,
        cost_report=cost_report,
        warnings=warnings,
    )

    (out_dir / "media_prep_report.json").write_text(
        result.model_dump_json(indent=2) + "\n",
        encoding="utf-8",
    )
    (out_dir / "workbench_inventory_draft.json").write_text(
        json.dumps(
            [item.model_dump() for item in inventory_draft],
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return result

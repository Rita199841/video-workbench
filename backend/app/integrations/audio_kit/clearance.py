"""Commercial audio rights clearance manifest builder (platform & cross-platform gate)."""

from __future__ import annotations

from .schemas import AudioClearanceManifest, AudioRightsTier, TrackRightsEntry


def _tier_flags(tier: AudioRightsTier) -> tuple[bool, bool, str]:
    if tier in ("procedural_original", "licensed_commercial_tts", "licensed_third_party"):
        return True, True, "商用及跨平台再利用已放行(保留授权/生成记录)。"
    if tier == "cml_platform_only":
        return (
            True,
            False,
            "仅限对应平台商用音乐库(CML)内使用。跨平台分发必须改用无音乐 voice_master.wav 重配。",
        )
    if tier == "preview_only_non_commercial":
        return (
            False,
            False,
            "仅限内部草稿试听(非商用许可),发布前必须替换为商业授权 TTS 或真人配音。",
        )
    return False, False, "来源权利未知(HOLD),未补齐许可证明前禁止发布。"


def build_clearance_manifest(
    *,
    voice_source_label: str,
    voice_rights_tier: AudioRightsTier,
    bed_source_label: str | None = None,
    bed_rights_tier: AudioRightsTier | None = None,
    voice_master_preserved: bool = True,
) -> AudioClearanceManifest:
    """Evaluate per-layer commercial & cross-platform audio clearance without faking approval."""
    layers: list[TrackRightsEntry] = []
    actions: list[str] = []

    v_comm, v_cross, v_note = _tier_flags(voice_rights_tier)
    layers.append(
        TrackRightsEntry(
            layer="voiceover",
            source_label=voice_source_label,
            rights_tier=voice_rights_tier,
            commercial_cleared=v_comm,
            cross_platform_allowed=v_cross,
            notes=v_note,
        )
    )
    if not v_comm:
        actions.append(f"[voiceover] {v_note}")

    if bed_source_label and bed_rights_tier:
        b_comm, b_cross, b_note = _tier_flags(bed_rights_tier)
        layers.append(
            TrackRightsEntry(
                layer="music_bed",
                source_label=bed_source_label,
                rights_tier=bed_rights_tier,
                commercial_cleared=b_comm,
                cross_platform_allowed=b_cross,
                notes=b_note,
            )
        )
        if not b_comm:
            actions.append(f"[music_bed] {b_note}")
        elif not b_cross:
            actions.append(f"[music_bed/cross-platform] {b_note}")

    if not voice_master_preserved:
        actions.append("未保留无音乐口播母版(voice_master.wav),跨平台再利用将受限。")

    return AudioClearanceManifest(
        voice_master_preserved=voice_master_preserved,
        all_layers_commercial_cleared=all(layer.commercial_cleared for layer in layers),
        cross_platform_ready=voice_master_preserved
        and all(layer.cross_platform_allowed for layer in layers),
        layers=layers,
        action_required=actions,
    )

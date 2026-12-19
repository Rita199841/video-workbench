"""Server-owned routes. A project may select an alias, never configure a transport."""

import re
from collections.abc import Mapping
from typing import Literal, Protocol, get_args

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.core.config import get_settings
from app.harness import storyboard, video_analysis
from app.harness.context_builder import ProjectContext
from app.harness.registry import SkillManifest
from app.integrations import title_rewrite
from app.integrations.video_analysis import ModelSettings

Slot = Literal["orchestrator", "vision_analyst", "creative_copy", "fast_utility"]
Gate = Literal["G1", "G2", "G3", "INPUT", "BUDGET"]
Track = Literal["a", "b", "auto"]


class Route(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    provider: str
    model: str
    reserve_cents: int = Field(ge=0, le=10**9, strict=True)


class OrchestratorSettings(ModelSettings):
    swanyo_orchestrator_model: str = ""
    swanyo_orchestrator_reserve_cents: int | str = 0

    @property
    def name(self) -> str:
        model = self.swanyo_orchestrator_model
        return model if re.fullmatch(r"gpt-[a-z0-9][a-z0-9.-]{0,79}", model) else ""

    @property
    def reserve_cents(self) -> int:
        raw = str(self.swanyo_orchestrator_reserve_cents)
        return int(raw) if re.fullmatch(r"[1-9][0-9]{0,8}|1000000000", raw) else 0


def swanyo_settings() -> OrchestratorSettings | None:
    try:
        config = OrchestratorSettings()
        if config.configured and config._key.get_secret_value() not in config.name:
            return config
    except (ValueError, OSError):
        pass
    return None


def _local(name: str) -> Route:
    return Route(provider="local", model=name, reserve_cents=0)


def checked_choices(pack: Mapping) -> Mapping:
    governance = pack.get("governance", {})
    choices = governance.get("model_slots", {})
    reserved = {
        "provider",
        "model",
        "url",
        "endpoint",
        "base_url",
        "api_key",
        "secret",
        "reserve_cents",
        "models",
        "model_routes",
        "slots",
        "token",
        "key",
        "apikey",
        "baseurl",
        "api_token",
        "access_token",
        "api_base",
        "auth",
        "authorization",
    }

    def overrides(node) -> bool:
        if isinstance(node, Mapping):
            return any(
                str(k).casefold().replace("-", "_") in reserved or overrides(v)
                for k, v in node.items()
            )
        if isinstance(node, (list, tuple)):
            return any(overrides(value) for value in node)
        return isinstance(node, str) and "://" in node

    def server_setting(node) -> bool:
        if isinstance(node, Mapping):
            return any(
                str(key).casefold().replace("-", "_").startswith("swanyo_") or server_setting(value)
                for key, value in node.items()
            )
        return isinstance(node, list) and any(server_setting(v) for v in node)

    if (
        server_setting(pack)
        or not isinstance(choices, Mapping)
        or set(choices) - set(get_args(Slot))
        or any(
            not isinstance(alias, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", alias)
            for alias in choices.values()
        )
        or overrides(governance)
    ):
        raise HTTPException(422, "项目只能通过 model_slots 选择已配置的模型别名。")

    return choices


def resolve_routes(pack: Mapping, *, for_title: bool = False) -> dict[str, Route]:
    settings = get_settings()
    choices = checked_choices(pack)
    options = {
        "orchestrator": {"rules": _local("rules")},
        "vision_analyst": {"manual": _local("manual")},
        "creative_copy": {"manual": _local("manual")},
        "fast_utility": {"ffmpeg": _local("ffmpeg")},
    }
    defaults = {key: next(iter(entries)) for key, entries in options.items()}
    if settings.orchestrator_api_key.get_secret_value().strip():
        for alias, model in settings.orchestrator_models.items():
            if alias != "rules" and re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", alias):
                options["orchestrator"][alias] = Route.model_validate(model.model_dump())
    if brain := swanyo_settings():
        options["orchestrator"]["swanyo"] = Route(
            provider=brain.provider, model=brain.name, reserve_cents=brain.reserve_cents
        )
    # Existing services enforce their own key, hostname, model family and quote again at send.
    for slot, alias, config in [
        ("vision_analyst", "analysis", video_analysis._settings()),
        ("creative_copy", "storyboard", storyboard._settings()),
        ("creative_copy", "title_rewrite", title_rewrite.settings()),
    ]:
        if config and config.configured:
            options[slot][alias] = Route(
                provider=config.provider, model=config.name, reserve_cents=config.reserve_cents
            )
            if alias == "analysis" or alias == ("title_rewrite" if for_title else "storyboard"):
                defaults[slot] = alias
    result = {}
    for slot, available in options.items():
        alias = choices.get(slot, defaults[slot])
        if not isinstance(alias, str) or alias not in available:
            raise HTTPException(422, f"{slot} 未配置该别名。禁止自定义凭证、报价和地址。")
        result[slot] = available[alias]
    return result


class StepSpec(BaseModel):
    key: str
    executor: str
    kind: Literal["api", "skill"] = "api"
    slot: Slot = "fast_utility"
    gate: Literal["none", "G1", "G2", "G3"] = "none"
    version: str | None = None


class Plan(BaseModel):
    track: Literal["a", "b"]
    steps: list[StepSpec]


class OrchestratorPlanner(Protocol):
    def plan(
        self,
        track: Track,
        context: ProjectContext,
        skills: Mapping[str, SkillManifest],
        *,
        has_research: bool,
        has_asset: bool,
        rewrite: bool,
    ) -> Plan: ...


class RuleBasedPlanner:
    """Only dispatch audited service bindings. Third-party manifests are data."""

    def plan(
        self,
        track: Track,
        context: ProjectContext,
        skills: Mapping[str, SkillManifest],
        *,
        has_research: bool,
        has_asset: bool,
        rewrite: bool = False,
    ) -> Plan:
        if track == "auto":
            track = "b" if has_research or not (has_asset or context.editable_assets) else "a"

        def skill(key, name, gate):
            spec = skills.get(name)
            if not spec or spec.track not in (track, "shared") or spec.requires_gate != gate:
                raise HTTPException(409, f"缺少兼容的 Skill 或审核门禁已变化 {name}")
            return StepSpec(
                key=key,
                executor=name,
                kind="skill",
                gate=gate,
                slot=spec.model_slot,
                version=spec.version,
            )

        if track == "b":
            steps = [
                StepSpec(key="trend_validation", executor="trend_validation", gate="G1"),
                skill("analysis", "video-analysis", "G1"),
                skill("storyboard", "script-storyboard", "G1"),
                skill("render", "hypit-viral-clone", "G2"),
            ]
        else:
            steps = [
                StepSpec(key="proxy_720", executor="media_proxy"),
                StepSpec(key="scene_detect", executor="media_prep.detect_shots"),
                skill("preflight", "track-a-decode", "G1"),
                StepSpec(key="mix", executor="track_a_mix", gate="G2"),
            ]
        if rewrite:
            steps.append(skill("title_rewrite", "title-rewrite", "G3"))
        steps.append(StepSpec(key="publish", executor="publishing.verify", gate="G3"))
        return Plan(track=track, steps=steps)

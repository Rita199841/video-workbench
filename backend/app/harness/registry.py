"""Read-only Skill discovery. Manifests are data, never Python modules or commands."""

import json
import re
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path, PureWindowsPath
from types import MappingProxyType
from typing import Literal
from urllib.parse import unquote

import yaml
from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.auth import Account
from app.core.config import PROJECT_ROOT

SKILLS_ROOT = PROJECT_ROOT / "skills"
router = APIRouter(prefix="/harness", tags=["harness"])


class SkillInfo(BaseModel):
    """Only these discovery fields may cross the API boundary."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    name: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{1,63}$")
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    description: str = Field(min_length=4, max_length=500)
    track: Literal["a", "b", "shared"]
    model_slot: Literal["orchestrator", "vision_analyst", "creative_copy", "fast_utility"]
    requires_gate: Literal["none", "G1", "G2", "G3"]

    @field_validator("description")
    @classmethod
    def meaningful_description(cls, value: str) -> str:
        if len(value.strip()) < 4:
            raise ValueError("description must contain at least four characters")
        return value


class SkillManifest(SkillInfo):
    input_schema: str
    output_schema: str
    prompt_file: str
    references: tuple[str, ...] = ()

    @field_validator("references", mode="before")
    @classmethod
    def freeze_list(cls, value: object) -> tuple:
        if not isinstance(value, list):
            raise ValueError("references must be a list")
        return tuple(value)


class RegistryError(ValueError):
    """An invalid deployment must not produce a partially usable registry."""


def _unique_object(pairs: list) -> dict:
    result = {}
    for key, value in pairs:
        if not isinstance(key, str) or key in result:
            raise ValueError(f"Invalid or duplicate key: {key!r}")
        result[key] = value
    return result


class _ManifestLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        return _unique_object(self.construct_pairs(node, deep=deep))


def _local_file(directory: Path, relative: str) -> Path:
    path = Path(relative)
    if (
        not relative
        or path.is_absolute()
        or PureWindowsPath(relative).drive
        or "\\" in relative
        or ".." in path.parts
        or "\x00" in relative
    ):
        raise ValueError(f"Expected a relative package file: {relative!r}")
    target = (directory / path).resolve(strict=True)
    if not target.is_relative_to(directory) or not target.is_file():
        raise ValueError(f"Expected a file inside the Skill: {relative!r}")
    return target


def _resolve_pointer(document: object, fragment: str) -> object:
    if not fragment:
        return document
    if re.search(r"#|%(?![0-9a-fA-F]{2})", fragment):
        raise ValueError(f"Invalid JSON pointer fragment: {fragment}")
    pointer = unquote(fragment, errors="strict")
    if not pointer.startswith("/") or re.search(r"~(?![01])", pointer):
        raise ValueError(f"Invalid JSON pointer: {fragment}")
    current = document
    for part in pointer[1:].split("/"):
        key = part.replace("~1", "/").replace("~0", "~")
        if isinstance(current, dict) and key in current:
            current = current[key]
        elif (
            isinstance(current, list)
            and re.fullmatch(r"0|[1-9][0-9]*", key)
            and int(key) < len(current)
        ):
            current = current[int(key)]
        else:
            raise ValueError(f"JSON pointer not found: {fragment}")
    return current


def _invalid_number(token: str):
    raise ValueError(f"Invalid JSON number: {token}")


def read_skill_schema(directory: Path, reference: str) -> dict | bool:
    relative, _, fragment = reference.partition("#")
    path = _local_file(directory.resolve(strict=True), relative)
    document = json.loads(
        path.read_text(encoding="utf-8"),
        object_pairs_hook=_unique_object,
        parse_constant=_invalid_number,
    )
    schema = _resolve_pointer(document, fragment)
    if not isinstance(schema, (dict, bool)):
        raise ValueError(f"Expected a JSON Schema object or boolean: {reference}")
    return schema


def _validate_files(directory: Path, skill: SkillManifest) -> None:
    for path in (skill.prompt_file, *skill.references):
        _local_file(directory, path)
    for reference in (skill.input_schema, skill.output_schema):
        read_skill_schema(directory, reference)


def load_skill_manifest(manifest: Path) -> SkillManifest:
    """Use identical package and schema checks for discovery and direct plugin calls."""
    if manifest.parent.is_symlink():
        raise RegistryError("Symlink in skills directory")
    local = manifest.parent.resolve(strict=True)
    source = _local_file(local, manifest.name).read_text(encoding="utf-8")
    skill = SkillManifest.model_validate(yaml.load(source, Loader=_ManifestLoader))
    _validate_files(local, skill)
    return skill


def load_registry(root: Path = SKILLS_ROOT) -> Mapping[str, SkillManifest]:
    """Validate a whole package set before exposing it. Never follow another Skill's links."""
    if not root.is_dir():
        raise RegistryError("Missing skills directory")
    entries = {}
    try:
        directories = sorted(root.iterdir())
    except OSError as exc:
        raise RegistryError("Cannot scan skills directory") from exc
    for directory in directories:
        manifest = directory / "manifest.yaml"
        if directory.is_symlink():
            raise RegistryError(f"Symlink in skills directory: {directory.name}")
        if not manifest.exists() and not manifest.is_symlink():
            continue
        try:
            skill = load_skill_manifest(manifest)
            if skill.name in entries:
                raise RegistryError(f"Duplicate Skill name: {skill.name}")
            entries[skill.name] = skill
        except (OSError, RuntimeError, ValueError, yaml.YAMLError) as exc:
            raise RegistryError(f"{directory.name}/manifest.yaml: {exc}") from exc
    if not entries:
        raise RegistryError("No Skill manifests found")
    return MappingProxyType(dict(sorted(entries.items())))


@lru_cache(maxsize=1)
def registered_skills() -> Mapping[str, SkillManifest]:
    return load_registry()


BUILTIN_SKILLS = frozenset(
    {
        "video-analysis",
        "script-storyboard",
        "hypit-viral-clone",
        "title-rewrite",
        "track-a-decode",
        "asset-tagging",
        "audio-production",
        "ugc-image-text",
        "content-analytics",
    }
)


def verify_builtin_skills() -> list[str]:
    catalog = registered_skills()
    missing = BUILTIN_SKILLS.difference(catalog)
    if missing:
        raise RuntimeError(f"Missing packaged skills: {sorted(missing)}")
    return sorted(catalog)


@router.get("/skills")
def list_skills(_account: Account) -> list[SkillInfo]:
    fields = set(SkillInfo.model_fields)
    return [
        SkillInfo.model_validate(item.model_dump(include=fields))
        for item in registered_skills().values()
    ]

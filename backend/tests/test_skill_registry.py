"""Static discovery uses only small, synthetic packages. No model or dispatch."""

import json

import pytest
import yaml
from pydantic import ValidationError

from app.harness.registry import SKILLS_ROOT, RegistryError, load_registry

BUILTINS = {
    "asset-tagging",
    "audio-production",
    "content-analytics",
    "ugc-image-text",
    "video-analysis",
    "script-storyboard",
    "hypit-viral-clone",
    "track-a-decode",
    "title-rewrite",
}


def sample(root, folder="test-skill", **changes):
    package = root / folder
    package.mkdir()
    fields = {
        "name": "test_skill",
        "version": "1.0.0",
        "description": "Synthetic test package",
        "track": "shared",
        "model_slot": "fast_utility",
        "requires_gate": "none",
        "input_schema": "schema.json#/a~1b/~0/0",
        "output_schema": "schema.json",
        "prompt_file": "SKILL.md",
        **changes,
    }
    (package / "manifest.yaml").write_text(yaml.safe_dump(fields))
    (package / "schema.json").write_text('{"a/b":{"~":[{"type":"object"}]}}')
    (package / "SKILL.md").write_text("# Test")
    return package


def test_all_builtin_skills_use_project_vocabulary():
    catalog = load_registry()
    assert set(catalog) == BUILTINS
    for name, spec in catalog.items():
        package = SKILLS_ROOT / name
        assert spec.name == name and spec.prompt_file == "SKILL.md"
        assert spec.input_schema == "schema.json#/input_schema"
        assert spec.output_schema == "schema.json#/output_schema"
        text = (package / spec.prompt_file).read_text().casefold()
        assert not any(example in text for example in ("lamp", "cup", "台灯", "杯子", "爬行垫"))
    for name in ("track-a-decode", "title-rewrite"):
        schema = json.loads((SKILLS_ROOT / name / "schema.json").read_text())
        pack = schema["input_schema"]["properties"]["pack_config"]["properties"]
        assert "banned_words" in pack
        for key in ("roles", "category_codes"):
            items = pack["extensions"]["properties"][key]["items"]
            assert items["type"] == "string" and not {"enum", "const"}.intersection(items)
    with pytest.raises(TypeError):
        catalog["other"] = spec
    with pytest.raises(ValidationError):
        spec.track = "a"


def test_discovery_allows_optional_references_and_escaped_json_pointers(tmp_path):
    sample(tmp_path)
    package = sample(tmp_path, "another", name="another", references=["refs/guide.md"])
    (package / "refs").mkdir()
    (package / "refs/guide.md").write_text("Synthetic reference.")
    catalog = load_registry(tmp_path)
    assert catalog["test_skill"].model_dump(mode="json")["references"] == []
    assert catalog["another"].references == ("refs/guide.md",)


@pytest.mark.parametrize(
    "change",
    [
        {"name": "A-invalid"},
        {"name": "a"},
        {"name": "x" * 65},
        {"version": "1.2"},
        {"version": 123},
        {"version": "1.0.0-rc.1"},
        {"description": "abc"},
        {"description": "x" * 501},
        {"track": "both"},
        {"model_slot": "other"},
        {"requires_gate": "G4"},
        {"references": "SKILL.md"},
        {"references": [42]},
        {"references": ["missing"]},
        {"entrypoint": "module:main"},
        {"input_schema": "missing.json"},
        {"output_schema": "schema.json#/missing"},
        {"input_schema": "schema.json#missing"},
        {"input_schema": "schema.json#/%ZZ"},
        {"output_schema": "schema.json#/a~1b/~0/99"},
        {"input_schema": "schema.json#/a~1b/~0/01"},
        {"output_schema": "schema.json#/a~2b"},
        {"input_schema": "schema.json#/a~1b/~0"},
        {"prompt_file": "../outside"},
        {"output_schema": "../outside"},
        {"input_schema": "nested/../../outside"},
        {"references": ["../outside"]},
        {"prompt_file": r"..\outside"},
        {"references": [r"C:\outside"]},
    ],
)
def test_rejects_invalid_fields_files_and_paths(tmp_path, change):
    (tmp_path / "outside").write_text("{}")
    sample(tmp_path, **change)
    with pytest.raises(RegistryError):
        load_registry(tmp_path)


@pytest.mark.parametrize("file", ["prompt", "reference", "schema", "manifest", "package"])
def test_symlinks_cannot_escape_the_package(tmp_path, file):
    root = tmp_path / "catalog"
    root.mkdir()
    remote = sample(tmp_path)
    if file == "package":
        (root / "linked").symlink_to(remote, target_is_directory=True)
    else:
        field = {"prompt": "prompt_file", "schema": "input_schema", "reference": "references"}
        spec = (
            {}
            if file == "manifest"
            else {field[file]: ["alias"] if file == "reference" else "alias"}
        )
        package = sample(root, **spec)
        if file == "manifest":
            target = package / "manifest.yaml"
            target.unlink()
            target.symlink_to(remote / "manifest.yaml")
        else:
            (package / "alias").symlink_to(remote / "schema.json")
    with pytest.raises(RegistryError):
        load_registry(root)


@pytest.mark.parametrize("invalid", ["not JSON", '{"a":NaN}', '""', '{"k":1,"k":2}'])
def test_invalid_json_is_rejected_even_for_the_output_alone(tmp_path, invalid):
    package = sample(tmp_path, output_schema="bad.json")
    (package / "bad.json").write_text(invalid)
    with pytest.raises(RegistryError):
        load_registry(tmp_path)


def test_missing_prompt_and_absolute_path(tmp_path):
    package = sample(tmp_path)
    prompt = package / "SKILL.md"
    prompt.unlink()
    with pytest.raises(RegistryError):
        load_registry(tmp_path)
    prompt.write_text("Synthetic")
    manifest = package / "manifest.yaml"
    content = yaml.safe_load(manifest.read_text())
    content["prompt_file"] = str(prompt)
    manifest.write_text(yaml.safe_dump(content))
    with pytest.raises(RegistryError):
        load_registry(tmp_path)
    del content["prompt_file"]
    manifest.write_text(yaml.safe_dump(content))
    with pytest.raises(RegistryError, match="prompt_file"):
        load_registry(tmp_path)


def test_empty_catalog_cannot_pass_as_a_healthy_deployment(tmp_path):
    with pytest.raises(RegistryError):
        load_registry(tmp_path / "missing")
    with pytest.raises(RegistryError):
        load_registry(tmp_path)


def test_duplicate_yaml_key_and_duplicate_name_are_not_overridden(tmp_path):
    file = sample(tmp_path) / "manifest.yaml"
    original = file.read_text()
    file.write_text(original + "track: b\n")
    with pytest.raises(RegistryError, match="duplicate key"):
        load_registry(tmp_path)
    file.write_text(original)
    sample(tmp_path, "different-directory")
    with pytest.raises(RegistryError, match="Duplicate Skill name"):
        load_registry(tmp_path)


def test_public_metadata_requires_login_and_omits_files(workspace):
    client, owner, guest, *_ = workspace
    path = "harness/skills"
    assert client.get(path).status_code == 401
    for account in (owner, guest):
        response = client.get(path, headers=account)
        assert response.status_code == 200
        assert [row["name"] for row in response.json()] == sorted(BUILTINS)
        for row in response.json():
            assert set(row) == {
                "name",
                "version",
                "description",
                "track",
                "model_slot",
                "requires_gate",
            }
        assert str(SKILLS_ROOT) not in response.text and "SKILL.md" not in response.text
    assert client.post(path, headers=owner, json={}).status_code == 405

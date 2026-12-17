"""Command-line entry point for app.integrations.image_gen."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.integrations.plugin_contracts import PackConfig, validate_pack

from .providers import build_image_provider
from .review_and_pack import export_draftpilot_bundle, review_image_text_package
from .schemas import ImageGenRequest, ImageTextPackage


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.integrations.image_gen",
        description=(
            "Pluggable UGC image generation, universal review gate, and DraftPilot bundler."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="Generate one image via dashscope, openai, or mock.")
    gen.add_argument("--prompt", required=True)
    gen.add_argument("--out", type=Path, required=True)
    gen.add_argument("--provider", choices=("mock", "dashscope", "openai"), default="mock")
    gen.add_argument("--model", type=str)
    gen.add_argument("--size", default="1024x1536")
    gen.add_argument("--reference", action="append", default=[])
    gen.add_argument("--negative-prompt", type=str)

    rev = sub.add_parser("review", help="Run universal preflight review on a package JSON.")
    rev.add_argument("--package", type=Path, required=True)
    rev.add_argument("--pack-json", type=Path)
    rev.add_argument("--out", type=Path)

    pack = sub.add_parser("pack", help="Export DraftPilot-compatible ZIPs + 4-column CSV.")
    pack.add_argument("--packages", type=Path, required=True)
    pack.add_argument("--out-dir", type=Path, required=True)
    pack.add_argument("--pack-json", type=Path)
    return parser


def _load_pack(path: Path | None) -> PackConfig | None:
    if not path:
        return None
    return validate_pack(json.loads(path.read_text(encoding="utf-8")))


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "generate":
        provider = build_image_provider(args.provider, model=args.model)
        req = ImageGenRequest(
            prompt=args.prompt,
            size=args.size,
            reference_paths=args.reference,
            negative_prompt=args.negative_prompt,
        )
        artifact = provider.generate(req, args.out)
        print(artifact.model_dump_json())
        return 0

    if args.command == "review":
        pkg = ImageTextPackage.model_validate(json.loads(args.package.read_text("utf-8")))
        report = review_image_text_package(pkg, pack_config=_load_pack(args.pack_json))
        text = report.model_dump_json(indent=2)
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(text + "\n", encoding="utf-8")
        print(text)
        return 0 if report.status == "PASS" else 1

    if args.command == "pack":
        raw = json.loads(args.packages.read_text("utf-8"))
        raw_list = raw if isinstance(raw, list) else raw.get("packages", [])
        pkgs = [ImageTextPackage.model_validate(item) for item in raw_list]
        bundle = export_draftpilot_bundle(
            pkgs, args.out_dir, pack_config=_load_pack(args.pack_json)
        )
        print(bundle.model_dump_json())
        return 0
    return 1

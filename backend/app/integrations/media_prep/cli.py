"""Command-line entry point for app.integrations.media_prep."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.integrations.plugin_contracts import PackConfig, validate_pack

from .pipeline import run_media_prep
from .vision_providers import build_vision_provider


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.integrations.media_prep",
        description="Local FFmpeg shot detection, 720p proxy, slicing, and dynamic vision tagging.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    run_cmd = sub.add_parser("run", help="Run media preprocessing and optional vision tagging.")
    run_cmd.add_argument("--video", type=Path, required=True, help="Input 1080p-4K source video.")
    run_cmd.add_argument("--out-dir", type=Path, required=True, help="Output artifact directory.")
    run_cmd.add_argument(
        "--pack-json",
        "--categories-json",
        dest="pack_json",
        type=Path,
        help="Path to PackConfig JSON containing `extensions.shot_categories`.",
    )
    run_cmd.add_argument(
        "--provider",
        choices=("none", "mock", "openai_astra", "gemini", "openai_compat"),
        default="none",
        help="Vision tagging provider (default: none = local FFmpeg prep only).",
    )
    run_cmd.add_argument("--model", type=str, help="Override vision model name.")
    run_cmd.add_argument("--base-url", type=str, help="Override provider API base URL.")
    run_cmd.add_argument("--scene-threshold", type=float, default=0.30)
    run_cmd.add_argument("--min-shot-ms", type=int, default=600)
    run_cmd.add_argument("--max-shot-ms", type=int, default=None)
    run_cmd.add_argument("--no-proxy", action="store_true", help="Skip 720p proxy generation.")
    run_cmd.add_argument("--slice-shots", action="store_true", help="Slice shots from source MP4.")
    run_cmd.add_argument(
        "--copy-streams", action="store_true", help="Use stream copy when slicing."
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command != "run":
        return 1

    pack_config = PackConfig()
    if args.pack_json:
        raw = json.loads(args.pack_json.read_text(encoding="utf-8"))
        pack_config = validate_pack(raw)

    provider = None
    if args.provider != "none":
        provider = build_vision_provider(
            args.provider,
            model=args.model,
            base_url=args.base_url,
        )

    result = run_media_prep(
        args.video,
        args.out_dir,
        pack_config=pack_config,
        provider=provider,
        scene_threshold=args.scene_threshold,
        min_shot_ms=args.min_shot_ms,
        max_shot_ms=args.max_shot_ms,
        make_proxy=not args.no_proxy,
        do_slice=args.slice_shots,
        copy_streams=args.copy_streams,
    )
    print(
        json.dumps(
            {
                "source_id": result.source_id,
                "shots": len(result.shots),
                "tagged": len(result.tags),
                "proxy": result.proxy.proxy_path if result.proxy else None,
                "cost_cents": result.cost_report.amount_cents if result.cost_report else 0,
                "report": str((args.out_dir / "media_prep_report.json").resolve()),
            },
            ensure_ascii=False,
        )
    )
    return 0

"""Command-line entry point for app.integrations.audio_kit."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .bed_synth import generate_ugc_bed
from .pipeline import run_audio_kit
from .schemas import VoiceLineInput
from .tts_providers import build_tts_provider


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.integrations.audio_kit",
        description="Zero-copyright UGC bed synthesis, timed TTS voiceover, and ducking mixer.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    bed_cmd = sub.add_parser("bed", help="Synthesize a standalone zero-copyright UGC music bed.")
    bed_cmd.add_argument("--out", type=Path, required=True)
    bed_cmd.add_argument("--duration-ms", type=int, default=15000)
    bed_cmd.add_argument(
        "--mood",
        choices=("lifestyle_warm", "upbeat_clean", "minimal_ambient"),
        default="lifestyle_warm",
    )
    bed_cmd.add_argument("--seed", type=int, default=24)

    run_cmd = sub.add_parser("run", help="Run timed TTS + optional zero-copyright bed + mix.")
    run_cmd.add_argument("--script", type=Path, required=True, help="JSON script with `lines`.")
    run_cmd.add_argument("--out-dir", type=Path, required=True)
    run_cmd.add_argument(
        "--provider",
        choices=("mock", "openai", "dashscope", "edge"),
        default="mock",
    )
    run_cmd.add_argument("--model", type=str)
    run_cmd.add_argument("--voice", type=str, default="alloy")
    run_cmd.add_argument("--gap-ms", type=int, default=180)
    run_cmd.add_argument("--no-bed", action="store_true")
    run_cmd.add_argument(
        "--mood",
        choices=("lifestyle_warm", "upbeat_clean", "minimal_ambient"),
        default="lifestyle_warm",
    )
    run_cmd.add_argument("--seed", type=int, default=24)
    run_cmd.add_argument("--music-volume", type=float, default=0.14)
    run_cmd.add_argument("--no-ducking", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "bed":
        out = generate_ugc_bed(
            args.out, duration_ms=args.duration_ms, mood=args.mood, seed=args.seed
        )
        print(json.dumps({"bed_path": str(out), "mood": args.mood}, ensure_ascii=False))
        return 0

    if args.command == "run":
        raw = json.loads(args.script.read_text(encoding="utf-8"))
        raw_lines = raw.get("lines", raw) if isinstance(raw, dict) else raw
        lines = [VoiceLineInput.model_validate(item) for item in raw_lines]
        provider = build_tts_provider(args.provider, model=args.model)
        result = run_audio_kit(
            lines,
            args.out_dir,
            provider=provider,
            voice=args.voice,
            default_gap_ms=args.gap_ms,
            include_bed=not args.no_bed,
            bed_mood=args.mood,
            bed_seed=args.seed,
            music_volume=args.music_volume,
            ducking_enabled=not args.no_ducking,
        )
        print(
            json.dumps(
                {
                    "voice_master": result.voice_master_path,
                    "mixed_master": result.mixed_master_path,
                    "duration_ms": result.voice_probe.duration_ms,
                    "commercial_cleared": result.clearance.all_layers_commercial_cleared,
                    "cost_cents": result.cost_report.amount_cents if result.cost_report else 0,
                },
                ensure_ascii=False,
            )
        )
        return 0
    return 1

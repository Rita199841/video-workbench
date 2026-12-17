"""Allow `python -m app.integrations.audio_kit ...` invocation."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())

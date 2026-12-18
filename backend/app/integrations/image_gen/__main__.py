"""Allow `python -m app.integrations.image_gen ...` invocation."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())

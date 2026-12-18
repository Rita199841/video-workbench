"""Allow `python -m app.integrations.analytics ...` invocation."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())

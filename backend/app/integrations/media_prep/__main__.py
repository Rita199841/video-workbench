"""Allow `python -m app.integrations.media_prep ...` invocation."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())

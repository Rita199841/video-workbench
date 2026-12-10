import argparse
import difflib
import json

from app.core.config import PROJECT_ROOT
from app.main import app

CONTRACT = PROJECT_ROOT / "contracts/openapi.json"


def main() -> int:
    parser = argparse.ArgumentParser(description="Export FastAPI's OpenAPI schema.")
    parser.add_argument("--check", action="store_true", help="Fail if the saved schema is stale.")
    args = parser.parse_args()
    schema = json.dumps(app.openapi(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"

    if not args.check:
        CONTRACT.write_text(schema, encoding="utf-8")
        return 0

    previous = CONTRACT.read_text(encoding="utf-8") if CONTRACT.exists() else ""
    if previous == schema:
        return 0

    print(
        "".join(
            difflib.unified_diff(
                previous.splitlines(keepends=True),
                schema.splitlines(keepends=True),
                fromfile="contracts/openapi.json",
                tofile="generated",
            )
        ),
        end="",
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

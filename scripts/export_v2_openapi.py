#!/usr/bin/env python3
"""Export the API v2 contract without opening a database or reading local configuration."""

import argparse
import json
from pathlib import Path

from fastapi import FastAPI

from Pelagia.api.routes.v2 import router


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Fail if the committed contract is stale.")
    args = parser.parse_args()
    app = FastAPI(title="Pelagia API v2", version="2")
    app.include_router(router)
    schema = json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n"
    output = Path(__file__).resolve().parents[1] / "contracts" / "pelagia-v2.openapi.json"
    if args.check:
        if not output.exists() or output.read_text(encoding="utf-8") != schema:
            raise SystemExit("Run npm run contracts:generate to refresh the v2 contract.")
    else:
        output.parent.mkdir(exist_ok=True)
        output.write_text(schema, encoding="utf-8")


if __name__ == "__main__":
    main()

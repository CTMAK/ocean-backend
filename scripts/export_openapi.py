import argparse
import json
from pathlib import Path
from types import SimpleNamespace

from ocean_backend.api import create_app


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    schema = create_app(SimpleNamespace(origins=())).openapi()
    path = Path("docs/openapi.json")
    if args.check:
        if not path.is_file() or json.loads(path.read_text(encoding="utf-8")) != schema:
            raise SystemExit("OpenAPI differs from the application")
        return
    path.write_text(json.dumps(schema, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()

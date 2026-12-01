"""Generate the actual current service schema, not the legacy Actions subset."""

import json
from pathlib import Path
from .api import app

PATH = Path(__file__).resolve().parents[1] / "docs/api/openapi-v1.json"


def generate():
    return (
        json.dumps(app.openapi(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    )


if __name__ == "__main__":
    PATH.parent.mkdir(parents=True, exist_ok=True)
    PATH.write_text(generate(), encoding="utf-8")
    print(PATH)

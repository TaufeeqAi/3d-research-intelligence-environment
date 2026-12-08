"""Write the OpenAPI document to a file, for generating the TypeScript client.

Usage:  uv run python -m app.openapi_export ../packages/contracts/openapi.json
"""

import json
import sys
from pathlib import Path

from app.core.config import Settings
from app.main import create_app


def export(destination: Path) -> None:
    # Fixed settings so the document does not depend on the local environment.
    app = create_app(Settings(environment="test", log_level="WARNING"))
    document = json.dumps(app.openapi(), indent=2, ensure_ascii=False) + "\n"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(document, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python -m app.openapi_export <destination.json>")
    export(Path(sys.argv[1]))

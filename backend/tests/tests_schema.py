import json
from pathlib import Path

SCHEMA = json.loads((Path(__file__).resolve().parents[2] / "schemas" / "approval_package.schema.json").read_text())

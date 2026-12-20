from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


def read_state(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text())
    except Exception:
        return default


def write_state(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(payload, indent=2, default=str))
    os.replace(tmp, path)


def state_path(context, key: str, default_name: str) -> Path:
    return context.state_files.get(key) or context.config.state_dir / default_name

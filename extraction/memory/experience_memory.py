from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class ExperienceMemory:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self.path.write_text("[]\n", encoding="utf-8")

    def add(self, experience: dict[str, Any]) -> None:
        data = json.loads(self.path.read_text(encoding="utf-8"))
        data.append(experience)
        self.path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

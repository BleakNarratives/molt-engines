"""Append-only JSONL store of accepted improvements.

The v4 scripts wrote to a fixed device path and swallowed every error, so a
failed write was invisible. This store reports success instead.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional


class ImprovementMemory:
    """One JSON object per line, keyed by a hash of the task."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    @staticmethod
    def task_key(task: str) -> str:
        return hashlib.sha256(task.strip()[:200].encode("utf-8")).hexdigest()[:12]

    def store(self, task: str, result: dict[str, Any]) -> bool:
        """Append one entry. Returns False on a write failure."""
        entry = {
            "task": task.strip()[:200],
            "task_key": self.task_key(task),
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "score": float(result.get("score", 0.0)),
            "reasoning": str(result.get("reasoning", ""))[:300],
            "output_preview": str(result.get("output", ""))[:500],
        }
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            return False
        return True

    def entries(self) -> list[dict[str, Any]]:
        """Read all valid entries. Bad lines are skipped, not fatal."""
        if not self.path.exists():
            return []
        rows: list[dict[str, Any]] = []
        try:
            with self.path.open("r", encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(row, dict):
                        rows.append(row)
        except OSError:
            return []
        return rows

    def best(self, task: str) -> Optional[dict[str, Any]]:
        """Highest-scoring entry for this task, or None."""
        key = self.task_key(task)
        matches = [row for row in self.entries() if row.get("task_key") == key]
        if not matches:
            return None
        return max(matches, key=lambda row: float(row.get("score", 0.0)))

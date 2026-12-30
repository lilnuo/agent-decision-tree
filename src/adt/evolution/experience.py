"""Append-only Experience Log (JSONL) for offline self-evolution memory."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


@dataclass
class ExperienceEntry:
    exp_id: str
    timestamp: str
    target_kind: str  # "behavior_tree" | "gateway"
    mutation_layer: str  # "L1_node" | "L2_route" | "L3_topology" | "gateway_policy" | "none"
    mutation_key: str  # deterministic fingerprint to prevent repeating failed mutations
    target_file: str
    hypothesis: str
    decision: str  # "promote_candidate" | "promote_candidate_with_warning" | "auto_rollback" | "paused_for_direction" | "no_change_needed"
    base_version: str
    candidate_version: str | None = None
    metrics_delta: dict[str, Any] = field(default_factory=dict)
    lesson: str = ""
    artifacts: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ExperienceLog:
    """Persistent append-only JSONL log storing outcomes & lessons of every evolution attempt."""

    def __init__(self, path: str | Path = "archive/experience_log.jsonl") -> None:
        self.path = Path(path)

    def load_all(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        entries: list[dict[str, Any]] = []
        for raw_line in self.path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return entries

    def append(self, entry: ExperienceEntry) -> ExperienceEntry:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry.to_dict(), ensure_ascii=False) + "\n")
        return entry

    def next_exp_id(self) -> str:
        existing = self.load_all()
        return f"exp-{len(existing) + 1:04d}"

    def has_rolled_back(self, mutation_key: str) -> bool:
        for item in self.load_all():
            if item.get("mutation_key") == mutation_key and item.get("decision") == "auto_rollback":
                return True
        return False

    def recent_lessons(self, limit: int = 5) -> list[str]:
        items = self.load_all()[-limit:]
        return [
            f"[{it.get('exp_id')}] ({it.get('decision')}) {it.get('mutation_key')}: {it.get('lesson')}"
            for it in items
        ]

    @staticmethod
    def now_iso() -> str:
        return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")

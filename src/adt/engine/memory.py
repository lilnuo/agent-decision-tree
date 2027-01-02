"""Zero-dependency durable repository memory store with namespace isolation,
write-protection, bidirectional provenance (source_doc + git_head_sha revision),
and idempotency-key deduplication.

Inspired by Redis Agent Memory / MemoryETL patterns for Software Engineering
agents: architectural decisions, system constraints, rejected approaches, and
verified facts stay durable across runs while remaining anchored to repo state.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
from typing import Any, Sequence
import uuid

VALID_MEMORY_TYPES: tuple[str, ...] = (
    "architectural_decision",
    "system_constraint",
    "rejected_approach",
    "verified_fact",
)

_TOKEN_RE = re.compile(r"[a-z0-9_]+|[\u4e00-\u9fff]{1,2}", re.IGNORECASE)
_NS_SAFE_RE = re.compile(r"[^a-zA-Z0-9._-]+")


class MemoryProtectionError(PermissionError):
    """Raised when an ordinary write/delete attempts to mutate a protected memory."""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _tokenize(text: str) -> set[str]:
    if not text:
        return set()
    tokens: set[str] = set()
    for match in _TOKEN_RE.findall(text.lower()):
        if len(match) >= 2 or ("\u4e00" <= match <= "\u9fff"):
            tokens.add(match)
        # Add single-char CJK fallback for better recall on short Chinese phrases
        if len(match) == 2 and "\u4e00" <= match[0] <= "\u9fff":
            tokens.add(match[0])
            tokens.add(match[1])
    return tokens


@dataclass
class RepoMemoryRecord:
    """Single typed, provenance-anchored durable repository memory."""

    memory_id: str
    namespace: str
    memory_type: str
    title: str
    content: str
    key: str | None = None
    tags: list[str] = field(default_factory=list)
    protected: bool = False
    source_doc: str = ""
    revision: str = ""
    idempotency_key: str = ""
    created_at: str = field(default_factory=_utc_now_iso)
    updated_at: str = field(default_factory=_utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "memory_id": self.memory_id,
            "namespace": self.namespace,
            "memory_type": self.memory_type,
            "key": self.key,
            "title": self.title,
            "content": self.content,
            "tags": list(self.tags),
            "protected": bool(self.protected),
            "source_doc": self.source_doc,
            "revision": self.revision,
            "idempotency_key": self.idempotency_key,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RepoMemoryRecord:
        return cls(
            memory_id=str(data.get("memory_id") or f"mem_{uuid.uuid4().hex[:12]}"),
            namespace=str(data.get("namespace") or "default"),
            memory_type=str(data.get("memory_type") or "verified_fact"),
            key=str(data["key"]) if data.get("key") else None,
            title=str(data.get("title") or ""),
            content=str(data.get("content") or ""),
            tags=[str(t) for t in (data.get("tags") or []) if str(t).strip()],
            protected=bool(data.get("protected", False)),
            source_doc=str(data.get("source_doc") or ""),
            revision=str(data.get("revision") or ""),
            idempotency_key=str(data.get("idempotency_key") or ""),
            created_at=str(data.get("created_at") or _utc_now_iso()),
            updated_at=str(data.get("updated_at") or _utc_now_iso()),
        )


class RepoMemoryStore:
    """File-backed, per-namespace durable repository memory store (stdlib only)."""

    def __init__(self, memory_dir: str | Path = ".adt/memory") -> None:
        self.memory_dir = Path(memory_dir)

    @staticmethod
    def derive_namespace(repo_path: str | Path | None) -> str:
        """Derive a clean, filesystem-safe namespace identifier from a repo path."""
        if not repo_path:
            return "default"
        resolved = Path(repo_path).expanduser().resolve()
        raw = resolved.name or "default"
        cleaned = _NS_SAFE_RE.sub("_", raw).strip("_.-").lower()
        return cleaned or "default"

    @staticmethod
    def normalize_namespace(namespace: str | None) -> str:
        if not namespace or not namespace.strip():
            return "default"
        cleaned = _NS_SAFE_RE.sub("_", namespace.strip()).strip("_.-").lower()
        return cleaned or "default"

    def _ns_file(self, namespace: str) -> Path:
        ns = self.normalize_namespace(namespace)
        return self.memory_dir / f"{ns}.json"

    def _load_namespace(self, namespace: str) -> list[RepoMemoryRecord]:
        path = self._ns_file(namespace)
        if not path.is_file():
            return []
        raw = json.loads(path.read_text(encoding="utf-8"))
        entries = raw.get("memories", []) if isinstance(raw, dict) else []
        return [RepoMemoryRecord.from_dict(item) for item in entries if isinstance(item, dict)]

    def _save_namespace(self, namespace: str, records: list[RepoMemoryRecord]) -> None:
        ns = self.normalize_namespace(namespace)
        self.memory_dir.mkdir(parents=True, exist_ok=True)
        target = self._ns_file(ns)
        payload = {
            "schema_version": 1,
            "namespace": ns,
            "updated_at": _utc_now_iso(),
            "memories": [r.to_dict() for r in records],
        }
        tmp = target.with_name(f"{target.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
        try:
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(str(tmp), str(target))
        except Exception:  # noqa: BLE001 - cleanup temp file before re-raising
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise

    def list_namespaces(self) -> list[str]:
        if not self.memory_dir.is_dir():
            return []
        return sorted(p.stem for p in self.memory_dir.glob("*.json") if p.is_file())

    def upsert(
        self,
        *,
        namespace: str,
        memory_type: str,
        title: str,
        content: str,
        key: str | None = None,
        tags: Sequence[str] | None = None,
        protected: bool = False,
        source_doc: str = "",
        revision: str = "",
        idempotency_key: str = "",
        force: bool = False,
        on_protected: str = "raise",
    ) -> tuple[dict[str, Any], str]:
        """Insert or update a typed repo memory with idempotency and write-protection.

        Returns `(record_or_error_dict, action)` where `action` is one of:
        `created`, `updated`, `idempotent_hit`, or `blocked_protected`.
        """
        ns = self.normalize_namespace(namespace)
        mtype = (memory_type or "").strip().lower()
        if mtype not in VALID_MEMORY_TYPES:
            raise ValueError(
                f"Invalid memory_type '{memory_type}'. Expected one of: {', '.join(VALID_MEMORY_TYPES)}"
            )
        clean_title = (title or "").strip()
        clean_content = (content or "").strip()
        if not clean_title or not clean_content:
            raise ValueError("Both 'title' and 'content' must be non-empty.")

        clean_key = (key or "").strip().lower() or None
        clean_tags = sorted({str(t).strip().lower() for t in (tags or []) if str(t).strip()})
        clean_source = (source_doc or "").strip()
        clean_rev = (revision or "").strip()
        clean_idem = (idempotency_key or "").strip()

        records = self._load_namespace(ns)

        # 1. Idempotency-key deduplication (safe retries without duplicating or triggering protection errors)
        if clean_idem:
            for existing in records:
                if existing.idempotency_key and existing.idempotency_key == clean_idem:
                    return existing.to_dict(), "idempotent_hit"

        # 2. Match existing record by semantic key or (memory_type, title)
        match_idx: int | None = None
        for idx, rec in enumerate(records):
            if clean_key and rec.key and rec.key == clean_key:
                match_idx = idx
                break
        if match_idx is None:
            low_title = clean_title.lower()
            for idx, rec in enumerate(records):
                if rec.memory_type == mtype and rec.title.lower() == low_title:
                    match_idx = idx
                    break

        now = _utc_now_iso()
        if match_idx is not None:
            existing = records[match_idx]
            # 3. Write-protection check: protected records cannot be overwritten by ordinary
            #    updates unless a strictly new `revision` is explicitly submitted (or `force=True`).
            if existing.protected and not force:
                has_new_revision = bool(clean_rev and clean_rev != existing.revision)
                same_source_ok = (not existing.source_doc) or (not clean_source) or (clean_source == existing.source_doc)
                if not (has_new_revision and same_source_ok):
                    msg = (
                        f"Memory '{existing.key or existing.title}' is protected "
                        f"(source_doc='{existing.source_doc}', revision='{existing.revision}'). "
                        "Submit an explicit new revision or pass force=True to update."
                    )
                    if on_protected == "block":
                        return {
                            "blocked": True,
                            "reason": "protected_memory",
                            "message": msg,
                            "existing": existing.to_dict(),
                        }, "blocked_protected"
                    raise MemoryProtectionError(msg)

            updated = RepoMemoryRecord(
                memory_id=existing.memory_id,
                namespace=ns,
                memory_type=mtype,
                key=clean_key or existing.key,
                title=clean_title,
                content=clean_content,
                tags=clean_tags if tags is not None else existing.tags,
                protected=bool(protected or existing.protected),
                source_doc=clean_source or existing.source_doc,
                revision=clean_rev or existing.revision,
                idempotency_key=clean_idem or existing.idempotency_key,
                created_at=existing.created_at,
                updated_at=now,
            )
            records[match_idx] = updated
            self._save_namespace(ns, records)
            return updated.to_dict(), "updated"

        created = RepoMemoryRecord(
            memory_id=f"mem_{uuid.uuid4().hex[:12]}",
            namespace=ns,
            memory_type=mtype,
            key=clean_key,
            title=clean_title,
            content=clean_content,
            tags=clean_tags,
            protected=bool(protected),
            source_doc=clean_source,
            revision=clean_rev,
            idempotency_key=clean_idem,
            created_at=now,
            updated_at=now,
        )
        records.append(created)
        self._save_namespace(ns, records)
        return created.to_dict(), "created"

    def delete(
        self,
        *,
        namespace: str,
        memory_id: str | None = None,
        key: str | None = None,
        force: bool = False,
    ) -> dict[str, Any] | None:
        """Delete a memory record by memory_id or key, guarding protected records."""
        if not memory_id and not key:
            raise ValueError("Provide either 'memory_id' or 'key' to delete a memory.")
        ns = self.normalize_namespace(namespace)
        records = self._load_namespace(ns)
        clean_key = (key or "").strip().lower() or None

        target_idx: int | None = None
        for idx, rec in enumerate(records):
            if memory_id and rec.memory_id == memory_id:
                target_idx = idx
                break
            if clean_key and rec.key == clean_key:
                target_idx = idx
                break

        if target_idx is None:
            return None

        target = records[target_idx]
        if target.protected and not force:
            raise MemoryProtectionError(
                f"Cannot delete protected memory '{target.key or target.title}' without force=True."
            )

        removed = records.pop(target_idx)
        self._save_namespace(ns, records)
        return removed.to_dict()

    def list_memories(
        self,
        *,
        namespace: str,
        memory_type: str | None = None,
        protected_only: bool = False,
    ) -> list[dict[str, Any]]:
        records = self._load_namespace(namespace)
        out: list[dict[str, Any]] = []
        mtype = (memory_type or "").strip().lower() or None
        for rec in records:
            if mtype and rec.memory_type != mtype:
                continue
            if protected_only and not rec.protected:
                continue
            out.append(rec.to_dict())
        out.sort(key=lambda r: (not r["protected"], r["updated_at"]), reverse=False)
        return out

    def query_by_source(
        self,
        source_doc: str,
        *,
        namespace: str | None = None,
        revision: str | None = None,
    ) -> list[dict[str, Any]]:
        """Bidirectional provenance lookup: list all memories derived from `source_doc`."""
        target_doc = (source_doc or "").strip()
        if not target_doc:
            return []
        target_rev = (revision or "").strip() or None
        namespaces = [self.normalize_namespace(namespace)] if namespace else self.list_namespaces()
        results: list[dict[str, Any]] = []
        for ns in namespaces:
            for rec in self._load_namespace(ns):
                if rec.source_doc != target_doc:
                    continue
                if target_rev and rec.revision != target_rev:
                    continue
                results.append(rec.to_dict())
        return results

    def recall(
        self,
        query: str,
        *,
        namespace: str,
        current_revision: str | None = None,
        memory_types: Sequence[str] | None = None,
        limit: int = 5,
        include_stale: bool = True,
    ) -> list[dict[str, Any]]:
        """Memory-first recall with token overlap scoring and git-revision staleness tagging."""
        records = self._load_namespace(namespace)
        if not records:
            return []

        allowed_types = {t.strip().lower() for t in memory_types} if memory_types else None
        q_tokens = _tokenize(query)
        cur_rev = (current_revision or "").strip()

        scored: list[tuple[float, dict[str, Any]]] = []
        for rec in records:
            if allowed_types and rec.memory_type not in allowed_types:
                continue
            is_stale = bool(cur_rev and rec.revision and rec.revision != cur_rev)
            if is_stale and not include_stale:
                continue

            if not q_tokens:
                score = 1.0 if rec.protected else 0.5
            else:
                title_tokens = _tokenize(rec.title)
                tag_tokens = _tokenize(" ".join(rec.tags))
                body_tokens = _tokenize(f"{rec.content} {rec.source_doc} {rec.key or ''}")
                title_hits = len(q_tokens & title_tokens)
                tag_hits = len(q_tokens & tag_tokens)
                body_hits = len(q_tokens & body_tokens)
                total_hits = title_hits + tag_hits + body_hits
                if total_hits == 0:
                    continue
                score = (title_hits * 2.5 + tag_hits * 2.0 + body_hits * 1.0) / max(1, len(q_tokens))
                if rec.protected:
                    score *= 1.15
                if is_stale:
                    score *= 0.85

            item = rec.to_dict()
            item["stale"] = is_stale
            item["relevance_score"] = round(score, 4)
            scored.append((score, item))

        scored.sort(key=lambda pair: (pair[0], pair[1]["protected"], pair[1]["updated_at"]), reverse=True)
        return [item for _, item in scored[: max(1, int(limit))]]

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from app.core.migrate_validate import load_portable_document_file
from app.core.portable_paths import PortableSchemaError

RESULT_SCHEMA_VERSION = 1
RESULT_KIND = "pathpilot.migrate_diff"

DiffChangeKind = Literal["only_left", "only_right", "unchanged", "changed"]


@dataclass(frozen=True)
class DiffEntry:
    id: str
    change: DiffChangeKind
    left_root: str | None = None
    left_relative: str | None = None
    right_root: str | None = None
    right_relative: str | None = None

    def to_dict(self) -> dict:
        payload: dict = {"id": self.id, "change": self.change}
        if self.left_root is not None:
            payload["left_root"] = self.left_root
        if self.left_relative is not None:
            payload["left_relative"] = self.left_relative
        if self.right_root is not None:
            payload["right_root"] = self.right_root
        if self.right_relative is not None:
            payload["right_relative"] = self.right_relative
        return payload


@dataclass(frozen=True)
class DiffResult:
    status: Literal["compared", "invalid"]
    left: str
    right: str
    error: str | None = None
    entries: tuple[DiffEntry, ...] = ()
    summary: dict[str, int] | None = None

    def to_dict(self) -> dict:
        payload: dict = {
            "schema_version": RESULT_SCHEMA_VERSION,
            "kind": RESULT_KIND,
            "status": self.status,
            "left": self.left,
            "right": self.right,
        }
        if self.error is not None:
            payload["error"] = self.error
        if self.summary is not None:
            payload["summary"] = dict(self.summary)
        if self.entries:
            payload["entries"] = [item.to_dict() for item in self.entries]
        return payload


def diff_portable_documents(
    left: str | Path,
    right: str | Path,
) -> DiffResult:
    """Compare two portable path JSON documents by entry id (read-only)."""
    left_path = Path(left)
    right_path = Path(right)
    left_display = str(left_path)
    right_display = str(right_path)

    try:
        left_doc = load_portable_document_file(left_path)
        right_doc = load_portable_document_file(right_path)
    except PortableSchemaError as exc:
        return DiffResult(
            status="invalid",
            left=left_display,
            right=right_display,
            error=str(exc),
        )

    left_map = {entry.id: entry for entry in left_doc.entries}
    right_map = {entry.id: entry for entry in right_doc.entries}
    all_ids = sorted(set(left_map) | set(right_map))

    changes: list[DiffEntry] = []
    counts = {
        "only_left": 0,
        "only_right": 0,
        "unchanged": 0,
        "changed": 0,
    }
    for entry_id in all_ids:
        left_entry = left_map.get(entry_id)
        right_entry = right_map.get(entry_id)
        if left_entry is not None and right_entry is None:
            kind: DiffChangeKind = "only_left"
            item = DiffEntry(
                id=entry_id,
                change=kind,
                left_root=left_entry.root,
                left_relative=left_entry.relative,
            )
        elif left_entry is None and right_entry is not None:
            kind = "only_right"
            item = DiffEntry(
                id=entry_id,
                change=kind,
                right_root=right_entry.root,
                right_relative=right_entry.relative,
            )
        else:
            assert left_entry is not None and right_entry is not None
            if (
                left_entry.root == right_entry.root
                and left_entry.relative == right_entry.relative
            ):
                kind = "unchanged"
            else:
                kind = "changed"
            item = DiffEntry(
                id=entry_id,
                change=kind,
                left_root=left_entry.root,
                left_relative=left_entry.relative,
                right_root=right_entry.root,
                right_relative=right_entry.relative,
            )
        counts[kind] += 1
        changes.append(item)

    return DiffResult(
        status="compared",
        left=left_display,
        right=right_display,
        entries=tuple(changes),
        summary=counts,
    )

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Mapping

from app.core.migrate_validate import load_portable_document_file
from app.core.portable_paths import (
    PathResolution,
    PortableSchemaError,
    resolve_document,
)

RESULT_SCHEMA_VERSION = 1
RESULT_KIND = "pathpilot.migrate_plan"

PlanOutcome = Literal[
    "ready",
    "absent-target",
    "unknown-existence",
    "needs-binding",
    "unavailable",
]


@dataclass(frozen=True)
class PlanItem:
    id: str
    root: str
    relative: str
    status: str
    exists: bool | None
    outcome: PlanOutcome
    path: str | None = None
    reason: str | None = None
    note: str | None = None

    def to_dict(self) -> dict:
        payload: dict = {
            "id": self.id,
            "root": self.root,
            "relative": self.relative,
            "status": self.status,
            "exists": self.exists,
            "outcome": self.outcome,
        }
        if self.path is not None:
            payload["path"] = self.path
        if self.reason is not None:
            payload["reason"] = self.reason
        if self.note is not None:
            payload["note"] = self.note
        return payload


@dataclass(frozen=True)
class PlanResult:
    status: Literal["planned", "invalid"]
    path: str
    error: str | None = None
    items: tuple[PlanItem, ...] = ()
    summary: dict[str, int] | None = None

    def to_dict(self) -> dict:
        payload: dict = {
            "schema_version": RESULT_SCHEMA_VERSION,
            "kind": RESULT_KIND,
            "status": self.status,
            "path": self.path,
        }
        if self.error is not None:
            payload["error"] = self.error
        if self.summary is not None:
            payload["summary"] = dict(self.summary)
        if self.items:
            payload["items"] = [item.to_dict() for item in self.items]
        return payload


def _classify(resolution: PathResolution) -> PlanItem:
    """Map library resolution to a descriptive, non-applying plan outcome."""
    status = resolution.status
    note: str | None
    outcome: PlanOutcome

    if status == "resolved":
        if resolution.exists is True:
            outcome = "ready"
            note = "Logical root resolved and the joined path exists on this machine."
        elif resolution.exists is False:
            outcome = "absent-target"
            note = (
                "Logical root resolved, but the joined path does not exist. "
                "This plan does not create directories or apply system changes."
            )
        else:
            outcome = "unknown-existence"
            note = (
                "Logical root resolved, but existence could not be determined. "
                "This is not a confirmed absence, and this plan does not create "
                "directories or apply system changes."
            )
    elif status == "missing-root" and resolution.root.startswith("NamedRoot:"):
        outcome = "needs-binding"
        note = (
            "Named root is not bound to an absolute path on this machine. "
            "Provide a binding before the path can be interpreted; this is not an apply step."
        )
    else:
        outcome = "unavailable"
        note = (
            "Entry cannot be interpreted on this machine with the current roots. "
            "Unknown or missing roots are not turned into apply steps."
        )

    return PlanItem(
        id=resolution.id,
        root=resolution.root,
        relative=resolution.relative,
        status=status,
        exists=resolution.exists,
        outcome=outcome,
        path=resolution.path,
        reason=resolution.reason,
        note=note,
    )


def plan_portable_document(
    path: str | Path,
    *,
    named_roots: Mapping[str, Path] | None = None,
) -> PlanResult:
    """Build a read-only migration interpretation plan for a portable path document."""
    document_path = Path(path)
    display = str(document_path)
    try:
        document = load_portable_document_file(document_path)
    except PortableSchemaError as exc:
        return PlanResult(status="invalid", path=display, error=str(exc))

    resolutions = resolve_document(document, named_roots=named_roots)
    items = tuple(_classify(item) for item in resolutions)
    summary = {
        "ready": 0,
        "absent-target": 0,
        "unknown-existence": 0,
        "needs-binding": 0,
        "unavailable": 0,
    }
    for item in items:
        summary[item.outcome] += 1

    return PlanResult(
        status="planned",
        path=display,
        items=items,
        summary=summary,
    )

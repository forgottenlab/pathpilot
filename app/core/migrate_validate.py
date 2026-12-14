from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Mapping

from app.core.portable_paths import (
    PortablePathDocument,
    PortableSchemaError,
    PathResolution,
    parse_portable_document,
    resolve_document,
)

RESULT_SCHEMA_VERSION = 1
RESULT_KIND = "pathpilot.migrate_validate"


@dataclass(frozen=True)
class ValidateResult:
    status: Literal["valid", "invalid"]
    path: str
    error: str | None = None
    document: PortablePathDocument | None = None
    resolutions: tuple[PathResolution, ...] | None = None

    def to_dict(self) -> dict:
        payload: dict = {
            "schema_version": RESULT_SCHEMA_VERSION,
            "kind": RESULT_KIND,
            "status": self.status,
            "path": self.path,
        }
        if self.error is not None:
            payload["error"] = self.error
        if self.document is not None:
            payload["document"] = {
                "schema_version": self.document.schema_version,
                "kind": self.document.kind,
                "named_root_count": len(self.document.named_roots),
                "entry_count": len(self.document.entries),
                "named_roots": [item.name for item in self.document.named_roots],
                "entry_ids": [entry.id for entry in self.document.entries],
            }
        if self.resolutions is not None:
            payload["resolutions"] = [item.to_dict() for item in self.resolutions]
        return payload


def load_portable_document_file(path: Path) -> PortablePathDocument:
    """Read a UTF-8 JSON portable-path document and parse it fail-closed."""
    try:
        raw_text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise PortableSchemaError(f"document file not found: {path}") from exc
    except OSError as exc:
        raise PortableSchemaError(f"document file is unreadable: {path}: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise PortableSchemaError(
            f"document file is not valid UTF-8: {path}: {exc}"
        ) from exc

    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise PortableSchemaError(
            f"document file is not valid JSON: {path}: {exc}"
        ) from exc

    if not isinstance(data, dict):
        raise PortableSchemaError("document must be a JSON object.")
    return parse_portable_document(data)


def validate_portable_document_file(
    path: str | Path,
    *,
    resolve: bool = False,
    named_roots: Mapping[str, Path] | None = None,
) -> ValidateResult:
    """Validate a portable path document file without writing state.

    Parsing uses parse_portable_document. Optional resolve is read-only and
    reports library statuses only; it does not write PATH, registry, or files.
    """
    document_path = Path(path)
    display = str(document_path)
    try:
        document = load_portable_document_file(document_path)
    except PortableSchemaError as exc:
        return ValidateResult(status="invalid", path=display, error=str(exc))

    resolutions: tuple[PathResolution, ...] | None = None
    if resolve:
        resolutions = tuple(
            resolve_document(document, named_roots=named_roots)
        )
    return ValidateResult(
        status="valid",
        path=display,
        document=document,
        resolutions=resolutions,
    )

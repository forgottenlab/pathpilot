from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Mapping, Sequence

from app.core.portable_paths import (
    DOCUMENT_KIND,
    NAMED_ROOT_PREFIX,
    NamedRootSpec,
    PortablePathDocument,
    PortablePathEntry,
    PortableSchemaError,
    SUPPORTED_SCHEMA_VERSION,
    encode_path,
    parse_root_ref,
)

RESULT_SCHEMA_VERSION = 1
RESULT_KIND = "pathpilot.migrate_export"

_ENTRY_ID_START_RE = re.compile(r"^[A-Za-z]")
_ENTRY_ID_SAFE_RE = re.compile(r"[^A-Za-z0-9._-]+")


class MigrateExportError(ValueError):
    """Raised when export inputs or the output path are invalid."""


@dataclass(frozen=True)
class ExportEntryResult:
    id: str
    root: str
    relative: str

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "root": self.root,
            "relative": self.relative,
        }


@dataclass(frozen=True)
class ExportResult:
    status: Literal["exported", "failed"]
    output: str
    error: str | None = None
    document: PortablePathDocument | None = None
    entries: tuple[ExportEntryResult, ...] = ()
    named_roots: tuple[str, ...] = ()
    overwritten: bool = False

    def to_dict(self) -> dict:
        payload: dict = {
            "schema_version": RESULT_SCHEMA_VERSION,
            "kind": RESULT_KIND,
            "status": self.status,
            "output": self.output,
            "overwritten": self.overwritten,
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
        if self.entries:
            payload["entries"] = [item.to_dict() for item in self.entries]
        if self.named_roots:
            payload["named_root_bindings"] = list(self.named_roots)
        return payload


def parse_named_root_binding(value: str) -> tuple[str, Path]:
    """Parse NAME=ABSOLUTE_PATH for optional encode bindings."""
    if not isinstance(value, str) or "=" not in value:
        raise MigrateExportError(
            "named root binding must look like NAME=ABSOLUTE_PATH."
        )
    name, raw_path = value.split("=", 1)
    name = name.strip()
    raw_path = raw_path.strip()
    if not name or not raw_path:
        raise MigrateExportError(
            "named root binding must look like NAME=ABSOLUTE_PATH."
        )
    try:
        parse_root_ref(f"{NAMED_ROOT_PREFIX}{name}")
    except PortableSchemaError as exc:
        raise MigrateExportError(str(exc)) from exc
    path = Path(raw_path)
    if not path.is_absolute():
        raise MigrateExportError(
            f"named root '{name}' must be bound to an absolute path."
        )
    return name, path


def make_entry_id(path: Path, used: set[str]) -> str:
    """Build a schema-safe entry id from the path basename."""
    stem = path.name.strip() or path.drive.rstrip(":\\/") or "path"
    stem = _ENTRY_ID_SAFE_RE.sub("-", stem).strip(".-_")
    if not stem:
        stem = "path"
    if not _ENTRY_ID_START_RE.match(stem):
        stem = f"p-{stem}"
    stem = stem[:64]
    candidate = stem
    index = 2
    while candidate in used:
        suffix = f"-{index}"
        candidate = f"{stem[: max(1, 64 - len(suffix))]}{suffix}"
        index += 1
    used.add(candidate)
    return candidate


def _publish_json_file(tmp_path: Path, path: Path, *, overwrite: bool) -> None:
    """Publish a complete temp JSON file onto path.

    Without overwrite, the publish step itself must refuse an existing destination
    and must not delete, truncate, or replace it. On Windows, os.rename provides
    that no-overwrite semantics. On POSIX, os.rename would replace the destination,
    so this path uses an exclusive hard link instead. PathPilot is Windows-first;
    the non-Windows branch is only a best-effort fallback, not a supported migrate
    runtime claim.
    """
    if overwrite:
        os.replace(tmp_path, path)
        return
    if os.name == "nt":
        os.rename(tmp_path, path)
        return
    os.link(tmp_path, path)
    os.unlink(tmp_path)


def _write_json_atomic(
    path: Path,
    data: Mapping[str, object],
    *,
    overwrite: bool = False,
) -> None:
    """Write UTF-8 JSON via temp file then publish; no PathPilot state locks.

    Without overwrite, publication fails if the destination already exists.
    Failure cleans only this process's temp file and leaves any existing
    destination untouched.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=str(path.parent),
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        _publish_json_file(tmp_path, path, overwrite=overwrite)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def export_portable_paths(
    paths: Sequence[str | Path],
    output: str | Path,
    *,
    overwrite: bool = False,
    named_roots: Mapping[str, Path] | None = None,
) -> ExportResult:
    """Encode absolute paths into a portable path document and write it.

    Writes only the explicit output path. Refuses an existing file unless
    overwrite is true. Does not write PATH, registry, or PathPilot state.
    Emits only allowlisted root + relative segments (no env values or secrets).
    """
    output_path = Path(output)
    display = str(output_path)
    bindings = dict(named_roots or {})

    try:
        if not paths:
            raise MigrateExportError("at least one absolute path is required.")

        existed = output_path.exists()
        if existed and not overwrite:
            raise MigrateExportError(
                f"output file already exists (pass --overwrite to replace): {output_path}"
            )
        if existed and not output_path.is_file():
            raise MigrateExportError(
                f"output path exists and is not a regular file: {output_path}"
            )

        used_ids: set[str] = set()
        entries: list[PortablePathEntry] = []
        entry_results: list[ExportEntryResult] = []
        for raw in paths:
            source = Path(raw)
            if not source.is_absolute():
                raise MigrateExportError(
                    f"export requires absolute paths; got relative: {source}"
                )
            encoded = encode_path(source, named_roots=bindings)
            if encoded is None:
                raise MigrateExportError(
                    "path is not under UserProfile, an allowlisted Known Folder, "
                    f"or a provided named root: {source}"
                )
            entry_id = make_entry_id(source, used_ids)
            entry = PortablePathEntry(
                id=entry_id,
                root=encoded.root,
                relative=encoded.relative,
            )
            entries.append(entry)
            entry_results.append(
                ExportEntryResult(
                    id=entry_id,
                    root=encoded.root,
                    relative=encoded.relative,
                )
            )

        referenced = {
            detail
            for entry in entries
            for kind_name, detail in [parse_root_ref(entry.root)]
            if kind_name == "named_root" and detail is not None
        }
        named_specs = tuple(
            NamedRootSpec(name=name, description=None)
            for name in sorted(referenced)
        )

        document = PortablePathDocument(
            schema_version=SUPPORTED_SCHEMA_VERSION,
            kind=DOCUMENT_KIND,
            entries=tuple(entries),
            named_roots=named_specs,
        )
        try:
            _write_json_atomic(
                output_path, document.to_dict(), overwrite=overwrite
            )
        except FileExistsError as exc:
            raise MigrateExportError(
                f"output file already exists (pass --overwrite to replace): {output_path}"
            ) from exc
        return ExportResult(
            status="exported",
            output=display,
            document=document,
            entries=tuple(entry_results),
            named_roots=tuple(sorted(bindings)),
            overwritten=bool(existed and overwrite),
        )
    except (MigrateExportError, PortableSchemaError, ValueError, OSError) as exc:
        return ExportResult(status="failed", output=display, error=str(exc))

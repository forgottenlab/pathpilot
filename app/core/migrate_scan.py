from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from app.core.migrate_export import _write_json_atomic
from app.core.portable_paths import (
    DOCUMENT_KIND,
    SUPPORTED_SCHEMA_VERSION,
    PortablePathDocument,
    PortablePathEntry,
)
from app.core.windows_discovery import known_folder

RESULT_SCHEMA_VERSION = 1
RESULT_KIND = "pathpilot.migrate_scan"

ScanItemStatus = Literal["resolved", "unavailable", "unsupported-platform"]

_SCAN_TARGETS: tuple[tuple[str, str, str], ...] = (
    ("Profile", "UserProfile", "Profile"),
    ("Downloads", "KnownFolder:Downloads", "Downloads"),
    ("Documents", "KnownFolder:Documents", "Documents"),
)


class MigrateScanError(ValueError):
    """Raised when scan output options are invalid."""


@dataclass(frozen=True)
class ScanItem:
    id: str
    root: str
    relative: str
    status: ScanItemStatus
    exists: bool | None
    reason: str | None = None

    def to_dict(self) -> dict:
        payload: dict = {
            "id": self.id,
            "root": self.root,
            "relative": self.relative,
            "status": self.status,
            "exists": self.exists,
        }
        if self.reason is not None:
            payload["reason"] = self.reason
        return payload


@dataclass(frozen=True)
class ScanResult:
    status: Literal["scanned", "failed"]
    error: str | None = None
    items: tuple[ScanItem, ...] = ()
    output: str | None = None
    overwritten: bool = False
    wrote_document: bool = False

    def to_dict(self) -> dict:
        payload: dict = {
            "schema_version": RESULT_SCHEMA_VERSION,
            "kind": RESULT_KIND,
            "status": self.status,
        }
        if self.error is not None:
            payload["error"] = self.error
        if self.items:
            payload["items"] = [item.to_dict() for item in self.items]
        if self.output is not None:
            payload["output"] = self.output
            payload["overwritten"] = self.overwritten
            payload["wrote_document"] = self.wrote_document
        return payload


def _exists(path: Path) -> bool | None:
    try:
        return path.exists()
    except OSError:
        return None


def scan_allowlisted_locations(
    *,
    output: str | Path | None = None,
    overwrite: bool = False,
) -> ScanResult:
    """Report allowlisted Profile, Downloads, and Documents locations.

    Does not recurse, inventory installed software, or read credentials.
    Writes a portable path document only when output is given.
    """
    if overwrite and output is None:
        return ScanResult(
            status="failed",
            error="--overwrite requires an explicit --output file.",
        )

    items: list[ScanItem] = []
    if os.name != "nt":
        for entry_id, root, _folder in _SCAN_TARGETS:
            items.append(
                ScanItem(
                    id=entry_id,
                    root=root,
                    relative="",
                    status="unsupported-platform",
                    exists=None,
                    reason="Known Folder scan requires Windows.",
                )
            )
        return ScanResult(
            status="failed",
            error="migrate scan requires Windows Known Folder lookup.",
            items=tuple(items),
        )

    for entry_id, root, folder in _SCAN_TARGETS:
        try:
            located = known_folder(folder)
        except (OSError, ValueError) as exc:
            items.append(
                ScanItem(
                    id=entry_id,
                    root=root,
                    relative="",
                    status="unavailable",
                    exists=None,
                    reason=str(exc),
                )
            )
            continue
        items.append(
            ScanItem(
                id=entry_id,
                root=root,
                relative="",
                status="resolved",
                exists=_exists(located),
            )
        )

    if output is None:
        return ScanResult(status="scanned", items=tuple(items))

    output_path = Path(output)
    display = str(output_path)
    try:
        existed = output_path.exists()
        if existed and not overwrite:
            raise MigrateScanError(
                f"output file already exists (pass --overwrite to replace): {output_path}"
            )
        if existed and not output_path.is_file():
            raise MigrateScanError(
                f"output path exists and is not a regular file: {output_path}"
            )
        entries = tuple(
            PortablePathEntry(id=item.id, root=item.root, relative=item.relative)
            for item in items
            if item.status == "resolved"
        )
        if not entries:
            raise MigrateScanError(
                "no allowlisted location could be resolved, so no document was written."
            )
        document = PortablePathDocument(
            schema_version=SUPPORTED_SCHEMA_VERSION,
            kind=DOCUMENT_KIND,
            entries=entries,
        )
        try:
            _write_json_atomic(
                output_path, document.to_dict(), overwrite=overwrite
            )
        except FileExistsError as exc:
            raise MigrateScanError(
                f"output file already exists (pass --overwrite to replace): {output_path}"
            ) from exc
    except (MigrateScanError, OSError) as exc:
        return ScanResult(
            status="failed",
            error=str(exc),
            items=tuple(items),
            output=display,
            overwritten=False,
            wrote_document=False,
        )

    return ScanResult(
        status="scanned",
        items=tuple(items),
        output=display,
        overwritten=bool(existed and overwrite),
        wrote_document=True,
    )

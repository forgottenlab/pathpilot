from __future__ import annotations

import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Literal, Mapping

from app.core.windows_discovery import ALLOWED_KNOWN_FOLDERS, known_folder

SUPPORTED_SCHEMA_VERSION = 1
DOCUMENT_KIND = "pathpilot.portable_paths"

USER_PROFILE_ROOT = "UserProfile"
KNOWN_FOLDER_PREFIX = "KnownFolder:"
NAMED_ROOT_PREFIX = "NamedRoot:"

_NAMED_ROOT_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
_ENTRY_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9._-]{0,63}$")

ResolutionStatus = Literal[
    # Root was available and relative segments were joined. Existence is separate (see PathResolution.exists).
    "resolved",
    "missing-root",
    "unknown-root",
    "unsupported-platform",
    # Emitted when a constructed entry has an invalid relative path (parse already rejects these).
    "unknown",
    # Reserved for later inventory/migrate stages; this foundation does not emit them.
    "software-absent",
    "version-mismatch",
    "excluded",
]


class PortableSchemaError(ValueError):
    """Raised when a portable-path document is structurally invalid."""


@dataclass(frozen=True)
class NamedRootSpec:
    name: str
    description: str | None = None


@dataclass(frozen=True)
class PortablePathEntry:
    id: str
    root: str
    relative: str = ""


@dataclass(frozen=True)
class PortablePathDocument:
    schema_version: int
    kind: str
    entries: tuple[PortablePathEntry, ...] = ()
    named_roots: tuple[NamedRootSpec, ...] = ()

    def to_dict(self) -> dict:
        return {
            "schema_version": self.schema_version,
            "kind": self.kind,
            "named_roots": {
                item.name: ({"description": item.description} if item.description else {})
                for item in self.named_roots
            },
            "entries": [
                {
                    "id": entry.id,
                    "root": entry.root,
                    "relative": entry.relative,
                }
                for entry in self.entries
            ],
        }


@dataclass(frozen=True)
class PathResolution:
    id: str
    root: str
    relative: str
    status: ResolutionStatus
    path: str | None = None
    exists: bool | None = None
    reason: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class EncodedPath:
    root: str
    relative: str
    matched_root_path: str


def validate_relative_path(relative: str) -> str:
    """Accept only portable relative segments separated by '/'.

    Rejects absolute paths, drive letters, UNC, '..', empty segments, and
    backslashes. Does not expand environment variables or shell syntax.
    """
    if not isinstance(relative, str):
        raise PortableSchemaError("relative must be a string.")
    if relative == "":
        return ""
    if chr(92) in relative:
        raise PortableSchemaError("relative must use '/' separators; backslashes are rejected.")
    if relative.startswith("/") or relative.startswith("~"):
        raise PortableSchemaError("relative must not be absolute or home-anchored.")
    if re.match(r"^[A-Za-z]:", relative):
        raise PortableSchemaError("relative must not include a drive letter.")
    if relative.startswith("//"):
        raise PortableSchemaError("relative must not be a UNC path.")

    parts = relative.split("/")
    for part in parts:
        if part == "" or part == "." or part == "..":
            raise PortableSchemaError(
                "relative segments must be non-empty and must not be '.' or '..'."
            )
        if ":" in part or any(ord(ch) == 0 for ch in part):
            raise PortableSchemaError("relative segments contain forbidden characters.")
    return relative


def _validate_named_root_name(name: str) -> str:
    if not isinstance(name, str) or not _NAMED_ROOT_RE.fullmatch(name):
        raise PortableSchemaError(
            "named root names must match [A-Z][A-Z0-9_]{0,63}."
        )
    return name


def parse_root_ref(root: str) -> tuple[str, str | None]:
    """Return (kind, detail) for an allowlisted logical root reference."""
    if not isinstance(root, str) or not root.strip():
        raise PortableSchemaError("root must be a non-empty string.")
    value = root.strip()
    if value == USER_PROFILE_ROOT:
        return ("user_profile", None)
    if value.startswith(KNOWN_FOLDER_PREFIX):
        folder = value[len(KNOWN_FOLDER_PREFIX):]
        if folder not in ALLOWED_KNOWN_FOLDERS:
            allowed = ", ".join(sorted(ALLOWED_KNOWN_FOLDERS))
            raise PortableSchemaError(
                f"Known Folder '{folder}' is not allowlisted. Allowed: {allowed}."
            )
        return ("known_folder", folder)
    if value.startswith(NAMED_ROOT_PREFIX):
        name = value[len(NAMED_ROOT_PREFIX):]
        return ("named_root", _validate_named_root_name(name))
    raise PortableSchemaError(
        "root must be UserProfile, KnownFolder:<Name>, or NamedRoot:<NAME>."
    )

def parse_portable_document(data: Mapping[str, object]) -> PortablePathDocument:
    if not isinstance(data, Mapping):
        raise PortableSchemaError("document must be a mapping.")

    unexpected_top = set(data) - {"schema_version", "kind", "named_roots", "entries"}
    if unexpected_top:
        raise PortableSchemaError(
            f"document has unsupported fields: {sorted(unexpected_top)}."
        )

    version = data.get("schema_version")
    # bool is a subclass of int; require an exact int so True/1.0 are rejected.
    if type(version) is not int or version != SUPPORTED_SCHEMA_VERSION:
        raise PortableSchemaError(
            f"Unsupported schema_version {version!r}; "
            f"supported: {SUPPORTED_SCHEMA_VERSION}."
        )

    kind = data.get("kind")
    if kind != DOCUMENT_KIND:
        raise PortableSchemaError(
            f"Unsupported kind {kind!r}; expected {DOCUMENT_KIND!r}."
        )

    named_roots_raw = data.get("named_roots", {})
    if not isinstance(named_roots_raw, Mapping):
        raise PortableSchemaError("named_roots must be an object.")
    named_roots: list[NamedRootSpec] = []
    for name, spec in named_roots_raw.items():
        root_name = _validate_named_root_name(str(name))
        description = None
        if spec is None:
            spec = {}
        if not isinstance(spec, Mapping):
            raise PortableSchemaError(f"named_roots.{root_name} must be an object.")
        if "description" in spec:
            if spec["description"] is not None and not isinstance(spec["description"], str):
                raise PortableSchemaError(
                    f"named_roots.{root_name}.description must be a string."
                )
            description = spec["description"]
        unexpected = set(spec) - {"description"}
        if unexpected:
            raise PortableSchemaError(
                f"named_roots.{root_name} has unsupported fields: {sorted(unexpected)}."
            )
        named_roots.append(NamedRootSpec(root_name, description))

    entries_raw = data.get("entries", [])
    if not isinstance(entries_raw, list):
        raise PortableSchemaError("entries must be a list.")
    seen_ids: set[str] = set()
    entries: list[PortablePathEntry] = []
    declared_named = {item.name for item in named_roots}
    for index, item in enumerate(entries_raw):
        if not isinstance(item, Mapping):
            raise PortableSchemaError(f"entries[{index}] must be an object.")
        entry_id = item.get("id")
        if not isinstance(entry_id, str) or not _ENTRY_ID_RE.fullmatch(entry_id):
            raise PortableSchemaError(
                f"entries[{index}].id must match [A-Za-z][A-Za-z0-9._-]{{0,63}}."
            )
        if entry_id in seen_ids:
            raise PortableSchemaError(f"duplicate entry id: {entry_id}")
        seen_ids.add(entry_id)
        root = item.get("root")
        if not isinstance(root, str):
            raise PortableSchemaError(f"entries[{index}].root must be a string.")
        kind_name, detail = parse_root_ref(root)
        if kind_name == "named_root" and detail not in declared_named:
            raise PortableSchemaError(
                f"entries[{index}] references undeclared NamedRoot:{detail}."
            )
        relative = item.get("relative", "")
        if not isinstance(relative, str):
            raise PortableSchemaError(f"entries[{index}].relative must be a string.")
        relative = validate_relative_path(relative)
        unexpected = set(item) - {"id", "root", "relative"}
        if unexpected:
            raise PortableSchemaError(
                f"entries[{index}] has unsupported fields: {sorted(unexpected)}."
            )
        entries.append(PortablePathEntry(entry_id, root.strip(), relative))

    return PortablePathDocument(
        schema_version=SUPPORTED_SCHEMA_VERSION,
        kind=DOCUMENT_KIND,
        entries=tuple(entries),
        named_roots=tuple(named_roots),
    )


def _path_key(path: Path) -> str:
    resolved = path if path.is_absolute() else path.absolute()
    value = os.path.normcase(os.path.normpath(str(resolved)))
    anchor = os.path.normcase(os.path.normpath(resolved.anchor)) if resolved.anchor else ""
    return anchor if anchor and value == anchor else value.rstrip("\\/")


def _is_same_or_child(path: Path, parent: Path) -> bool:
    try:
        path_key = _path_key(path)
        parent_key = _path_key(parent)
        return os.path.commonpath([path_key, parent_key]) == parent_key
    except ValueError:
        return False


def _join_relative(root: Path, relative: str) -> Path:
    result = root
    if relative:
        for part in relative.split("/"):
            result = result / part
    return result


def _resolve_logical_root(
    root: str,
    *,
    named_roots: Mapping[str, Path],
    known_folder_resolver: Callable[[str], Path],
    user_profile_resolver: Callable[[], Path],
) -> tuple[ResolutionStatus, Path | None, str | None]:
    try:
        kind_name, detail = parse_root_ref(root)
    except PortableSchemaError as exc:
        return ("unknown-root", None, str(exc))

    if kind_name == "user_profile":
        try:
            return ("resolved", user_profile_resolver(), None)
        except OSError as exc:
            return ("missing-root", None, str(exc))

    if kind_name == "known_folder":
        assert detail is not None
        if os.name != "nt" and known_folder_resolver is known_folder:
            return (
                "unsupported-platform",
                None,
                f"Known Folder '{detail}' requires Windows.",
            )
        try:
            return ("resolved", known_folder_resolver(detail), None)
        except ValueError as exc:
            return ("unknown-root", None, str(exc))
        except OSError as exc:
            return ("missing-root", None, str(exc))

    if kind_name == "named_root":
        assert detail is not None
        bound = named_roots.get(detail)
        if bound is None:
            return (
                "missing-root",
                None,
                f"Named root '{detail}' is not bound on this machine.",
            )
        bound_path = Path(bound)
        if not bound_path.is_absolute():
            return (
                "missing-root",
                None,
                f"Named root '{detail}' must be bound to an absolute path.",
            )
        return ("resolved", bound_path, None)

    return ("unknown-root", None, f"Unsupported root kind: {root}")


def resolve_entry(
    entry: PortablePathEntry,
    *,
    named_roots: Mapping[str, Path] | None = None,
    known_folder_resolver: Callable[[str], Path] = known_folder,
    user_profile_resolver: Callable[[], Path] | None = None,
) -> PathResolution:
    named = named_roots or {}
    profile = user_profile_resolver or (
        lambda: known_folder("Profile") if os.name == "nt" else Path.home()
    )
    status, root_path, reason = _resolve_logical_root(
        entry.root,
        named_roots=named,
        known_folder_resolver=known_folder_resolver,
        user_profile_resolver=profile,
    )
    if status != "resolved" or root_path is None:
        return PathResolution(
            id=entry.id,
            root=entry.root,
            relative=entry.relative,
            status=status,
            reason=reason,
        )

    try:
        relative = validate_relative_path(entry.relative)
    except PortableSchemaError as exc:
        return PathResolution(
            id=entry.id,
            root=entry.root,
            relative=entry.relative,
            status="unknown",
            reason=str(exc),
        )

    joined = _join_relative(root_path, relative)
    exists: bool | None
    try:
        exists = joined.exists()
    except OSError:
        exists = None
    return PathResolution(
        id=entry.id,
        root=entry.root,
        relative=relative,
        status="resolved",
        path=str(joined),
        exists=exists,
    )


def resolve_document(
    document: PortablePathDocument,
    *,
    named_roots: Mapping[str, Path] | None = None,
    known_folder_resolver: Callable[[str], Path] = known_folder,
    user_profile_resolver: Callable[[], Path] | None = None,
) -> list[PathResolution]:
    return [
        resolve_entry(
            entry,
            named_roots=named_roots,
            known_folder_resolver=known_folder_resolver,
            user_profile_resolver=user_profile_resolver,
        )
        for entry in document.entries
    ]


def _comparison_path(path: Path) -> Path:
    """Absolute path used for encode matching.

    On Windows, follow junctions/reparse points so a file reached through a
    profile Downloads junction can match a redirected KnownFolder:Downloads.
    Other platforms keep lexical absolute paths.
    """
    absolute = Path(os.path.abspath(path))
    if os.name != "nt":
        return absolute
    try:
        return absolute.resolve()
    except OSError:
        return absolute


def encode_path(
    path: str | os.PathLike[str],
    *,
    named_roots: Mapping[str, Path] | None = None,
    known_folders: Mapping[str, Path] | None = None,
    user_profile: Path | None = None,
) -> EncodedPath | None:
    """Encode an absolute path as allowlisted root + relative segments.

    Uses longest-prefix matching against concrete root locations. Never expands
    environment variables and never performs global username/drive rewriting.
    On Windows, matching follows junctions so redirected Known Folders win over
    a lexical UserProfile prefix that only reaches the file through a junction.
    """
    target = Path(path)
    if not target.is_absolute():
        raise ValueError("encode_path requires an absolute path.")

    candidates: list[tuple[str, Path]] = []
    profile = user_profile
    if profile is None:
        if os.name == "nt":
            try:
                profile = known_folder("Profile")
            except OSError:
                # Fail closed: do not substitute Path.home() for a failed Profile lookup.
                profile = None
        else:
            profile = Path.home()
    if profile is not None:
        candidates.append((USER_PROFILE_ROOT, Path(profile)))

    folder_map = dict(known_folders or {})
    if known_folders is None and os.name == "nt":
        for name in sorted(ALLOWED_KNOWN_FOLDERS):
            try:
                folder_map[name] = known_folder(name)
            except OSError:
                continue
    for name, folder_path in folder_map.items():
        candidates.append((f"{KNOWN_FOLDER_PREFIX}{name}", Path(folder_path)))

    for name, root_path in (named_roots or {}).items():
        _validate_named_root_name(name)
        bound = Path(root_path)
        # Match resolve: relative NamedRoot bindings are missing, not encode candidates.
        if not bound.is_absolute():
            continue
        candidates.append((f"{NAMED_ROOT_PREFIX}{name}", bound))

    best: EncodedPath | None = None
    best_len = -1
    abs_target = _comparison_path(target)
    for root_ref, root_path in candidates:
        abs_root = _comparison_path(root_path)
        if not _is_same_or_child(abs_target, abs_root):
            continue
        try:
            rel = abs_target.relative_to(abs_root)
        except ValueError:
            continue
        relative = "" if str(rel) == "." else "/".join(rel.parts)
        try:
            relative = validate_relative_path(relative)
        except PortableSchemaError:
            continue
        score = len(_path_key(abs_root))
        if score > best_len:
            best_len = score
            best = EncodedPath(
                root=root_ref,
                relative=relative,
                matched_root_path=str(abs_root),
            )
    return best


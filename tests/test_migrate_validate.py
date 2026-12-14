from __future__ import annotations

import json
import os
import stat
from pathlib import Path

from typer.testing import CliRunner

from app.cli import app
from app.core import migrate_validate as mv
from app.core.portable_paths import DOCUMENT_KIND, SUPPORTED_SCHEMA_VERSION


def _doc(**overrides):
    payload = {
        "schema_version": SUPPORTED_SCHEMA_VERSION,
        "kind": DOCUMENT_KIND,
        "named_roots": {"SDK_ROOT": {"description": "SDK"}},
        "entries": [
            {
                "id": "profile-docs",
                "root": "UserProfile",
                "relative": "Documents/notes",
            },
            {
                "id": "sdk-bin",
                "root": "NamedRoot:SDK_ROOT",
                "relative": "bin",
            },
        ],
    }
    payload.update(overrides)
    return payload


def _snapshot(path: Path) -> dict:
    state = {}

    def visit(entry: Path) -> None:
        info = entry.lstat()
        state[entry.relative_to(path)] = (info.st_mode, info.st_mtime_ns)
        if entry.is_symlink() or entry.is_junction():
            state[entry.relative_to(path)] += (os.readlink(entry),)
        elif stat.S_ISDIR(info.st_mode):
            for child in entry.iterdir():
                visit(child)
        elif stat.S_ISREG(info.st_mode):
            state[entry.relative_to(path)] += (entry.read_bytes(),)

    if path.exists():
        visit(path)
    return state


def _write_doc(tmp_path: Path, name: str, payload: dict) -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_validate_accepts_schema_v1_document(tmp_path: Path, isolated_pathpilot_home: Path):
    document = _write_doc(tmp_path, "portable-paths.json", _doc())
    before_doc_parent = _snapshot(tmp_path)
    home_existed = isolated_pathpilot_home.exists()
    before_home = _snapshot(isolated_pathpilot_home) if home_existed else None
    result = CliRunner().invoke(app, ["migrate", "validate", str(document), "--json"])
    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "valid"
    assert payload["kind"] == "pathpilot.migrate_validate"
    assert payload["schema_version"] == 1
    assert payload["document"]["entry_count"] == 2
    assert payload["document"]["named_roots"] == ["SDK_ROOT"]
    assert "resolutions" not in payload
    assert _snapshot(tmp_path) == before_doc_parent
    if home_existed:
        assert _snapshot(isolated_pathpilot_home) == before_home
    else:
        assert not isolated_pathpilot_home.exists()


def test_validate_rejects_unknown_schema_and_fields(tmp_path: Path):
    bad_version = _write_doc(tmp_path, "v2.json", _doc(schema_version=2))
    result = CliRunner().invoke(app, ["migrate", "validate", str(bad_version), "--json"])
    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "invalid"
    assert "Unsupported schema_version" in payload["error"]

    unknown = _write_doc(tmp_path, "unknown.json", _doc(extra={"nope": True}))
    result = CliRunner().invoke(app, ["migrate", "validate", str(unknown), "--json"])
    assert result.exit_code == 1
    assert "unsupported fields" in json.loads(result.stdout)["error"]


def test_validate_rejects_traversal_relative(tmp_path: Path):
    payload = _doc(
        named_roots={},
        entries=[
            {
                "id": "escape",
                "root": "UserProfile",
                "relative": "../outside",
            }
        ],
    )
    document = _write_doc(tmp_path, "escape.json", payload)
    result = CliRunner().invoke(app, ["migrate", "validate", str(document), "--json"])
    assert result.exit_code == 1
    assert "relative" in json.loads(result.stdout)["error"].lower() or ".." in json.loads(result.stdout)["error"]


def test_validate_fails_closed_on_missing_and_unreadable(tmp_path: Path):
    missing = tmp_path / "missing.json"
    result = CliRunner().invoke(app, ["migrate", "validate", str(missing), "--json"])
    assert result.exit_code == 1
    assert "not found" in json.loads(result.stdout)["error"]

    not_json = _write_doc(tmp_path, "broken.json", {})
    not_json.write_text("{not-json", encoding="utf-8")
    result = CliRunner().invoke(app, ["migrate", "validate", str(not_json), "--json"])
    assert result.exit_code == 1
    assert "not valid JSON" in json.loads(result.stdout)["error"]


def test_validate_resolve_reports_library_statuses_read_only(
    tmp_path: Path, isolated_pathpilot_home: Path
):
    named = tmp_path / "SdkRoot"
    named.mkdir()
    (named / "bin").mkdir()
    document = _write_doc(
        tmp_path,
        "resolve.json",
        {
            "schema_version": 1,
            "kind": DOCUMENT_KIND,
            "named_roots": {"SDK_ROOT": {}},
            "entries": [
                {"id": "sdk-bin", "root": "NamedRoot:SDK_ROOT", "relative": "bin"},
                {"id": "unbound", "root": "NamedRoot:OTHER", "relative": ""},
            ],
        },
    )
    # Fix: OTHER must be declared or parse fails. Use only declared unbound via missing binding.
    document = _write_doc(
        tmp_path,
        "resolve.json",
        {
            "schema_version": 1,
            "kind": DOCUMENT_KIND,
            "named_roots": {"SDK_ROOT": {}},
            "entries": [
                {"id": "sdk-bin", "root": "NamedRoot:SDK_ROOT", "relative": "bin"},
            ],
        },
    )
    before = _snapshot(tmp_path)
    helper = mv.validate_portable_document_file(
        document,
        resolve=True,
        named_roots={"SDK_ROOT": named},
    )
    assert helper.status == "valid"
    assert helper.resolutions is not None
    assert helper.resolutions[0].status == "resolved"
    assert helper.resolutions[0].exists is True

    # Unbound named root on this machine via CLI --resolve (no bindings passed).
    result = CliRunner().invoke(
        app, ["migrate", "validate", str(document), "--json", "--resolve"]
    )
    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "valid"
    assert payload["resolutions"][0]["status"] == "missing-root"
    assert _snapshot(tmp_path) == before
    assert not isolated_pathpilot_home.exists()


def test_human_output_mentions_validity(tmp_path: Path):
    document = _write_doc(
        tmp_path,
        "downloads.json",
        _doc(
            named_roots={},
            entries=[{"id": "downloads", "root": "KnownFolder:Downloads", "relative": ""}],
        ),
    )
    result = CliRunner().invoke(app, ["migrate", "validate", str(document)])
    assert result.exit_code == 0
    assert ("有效" in result.stdout) or ("valid" in result.stdout.lower())

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

from typer.testing import CliRunner

from app.cli import app
from app.core.portable_paths import DOCUMENT_KIND, SUPPORTED_SCHEMA_VERSION


def _doc(entries, named_roots=None):
    return {
        "schema_version": SUPPORTED_SCHEMA_VERSION,
        "kind": DOCUMENT_KIND,
        "named_roots": named_roots if named_roots is not None else {},
        "entries": entries,
    }


def _write(tmp_path: Path, name: str, payload: dict) -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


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


def test_diff_classifies_entries_and_stays_read_only(
    tmp_path: Path, isolated_pathpilot_home: Path
):
    left = _write(
        tmp_path,
        "left.json",
        _doc(
            [
                {"id": "same", "root": "UserProfile", "relative": "Docs"},
                {"id": "changed", "root": "UserProfile", "relative": "Old"},
                {"id": "gone", "root": "KnownFolder:Downloads", "relative": ""},
            ]
        ),
    )
    right = _write(
        tmp_path,
        "right.json",
        _doc(
            [
                {"id": "same", "root": "UserProfile", "relative": "Docs"},
                {"id": "changed", "root": "UserProfile", "relative": "New"},
                {"id": "added", "root": "NamedRoot:SDK_ROOT", "relative": "bin"},
            ],
            named_roots={"SDK_ROOT": {}},
        ),
    )
    before = _snapshot(tmp_path)
    home_existed = isolated_pathpilot_home.exists()
    before_home = _snapshot(isolated_pathpilot_home) if home_existed else None

    result = CliRunner().invoke(
        app, ["migrate", "diff", str(left), str(right), "--json"]
    )
    assert result.exit_code == 0, result.stdout
    payload = json.loads(result.stdout)
    assert payload["status"] == "compared"
    assert payload["kind"] == "pathpilot.migrate_diff"
    assert payload["summary"] == {
        "only_left": 1,
        "only_right": 1,
        "unchanged": 1,
        "changed": 1,
    }
    by_id = {item["id"]: item for item in payload["entries"]}
    assert by_id["gone"]["change"] == "only_left"
    assert by_id["added"]["change"] == "only_right"
    assert by_id["same"]["change"] == "unchanged"
    assert by_id["changed"]["change"] == "changed"
    assert by_id["changed"]["left_relative"] == "Old"
    assert by_id["changed"]["right_relative"] == "New"
    assert _snapshot(tmp_path) == before
    if home_existed:
        assert _snapshot(isolated_pathpilot_home) == before_home
    else:
        assert not isolated_pathpilot_home.exists()


def test_diff_fails_closed_on_invalid_document(tmp_path: Path):
    left = _write(tmp_path, "ok.json", _doc([{"id": "a", "root": "UserProfile", "relative": ""}]))
    bad = tmp_path / "bad.json"
    bad.write_text(
        json.dumps({"schema_version": 2, "kind": DOCUMENT_KIND, "named_roots": {}, "entries": []}),
        encoding="utf-8",
    )
    result = CliRunner().invoke(app, ["migrate", "diff", str(left), str(bad), "--json"])
    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "invalid"
    assert "schema_version" in payload["error"].lower() or "Unsupported" in payload["error"]


def test_diff_fails_closed_on_missing_file(tmp_path: Path):
    left = _write(tmp_path, "ok.json", _doc([{"id": "a", "root": "UserProfile", "relative": ""}]))
    missing = tmp_path / "missing.json"
    result = CliRunner().invoke(
        app, ["migrate", "diff", str(left), str(missing), "--json"]
    )
    assert result.exit_code == 1
    assert "not found" in json.loads(result.stdout)["error"]


def test_diff_human_output_mentions_summary(tmp_path: Path):
    left = _write(
        tmp_path,
        "l.json",
        _doc([{"id": "only", "root": "UserProfile", "relative": "a"}]),
    )
    right = _write(tmp_path, "r.json", _doc([]))
    result = CliRunner().invoke(app, ["migrate", "diff", str(left), str(right)])
    assert result.exit_code == 0
    assert ("差异" in result.stdout) or ("diff" in result.stdout.lower()) or ("only_left" in result.stdout)

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

from typer.testing import CliRunner

from app.cli import app
from app.core import migrate_plan as mp
from app.core.portable_paths import DOCUMENT_KIND, PathResolution, SUPPORTED_SCHEMA_VERSION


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


def test_plan_classifies_outcomes_without_install_actions(monkeypatch, tmp_path: Path):
    document = _write(
        tmp_path,
        "plan.json",
        _doc(
            [
                {"id": "ready", "root": "UserProfile", "relative": "Docs"},
                {"id": "absent", "root": "UserProfile", "relative": "Missing"},
                {"id": "sdk", "root": "NamedRoot:SDK_ROOT", "relative": "bin"},
                {"id": "bad", "root": "KnownFolder:Downloads", "relative": ""},
            ],
            named_roots={"SDK_ROOT": {}},
        ),
    )
    fake = [
        PathResolution(
            id="ready", root="UserProfile", relative="Docs", status="resolved",
            path=str(tmp_path / "Docs"), exists=True,
        ),
        PathResolution(
            id="absent", root="UserProfile", relative="Missing", status="resolved",
            path=str(tmp_path / "Missing"), exists=False,
        ),
        PathResolution(
            id="sdk", root="NamedRoot:SDK_ROOT", relative="bin", status="missing-root",
            reason="Named root not bound",
        ),
        PathResolution(
            id="bad", root="KnownFolder:Downloads", relative="", status="unsupported-platform",
            reason="requires Windows",
        ),
    ]
    monkeypatch.setattr(mp, "resolve_document", lambda document, named_roots=None: fake)
    result = mp.plan_portable_document(document)
    assert result.status == "planned"
    assert result.summary == {
        "ready": 1,
        "absent-target": 1,
        "unknown-existence": 0,
        "needs-binding": 1,
        "unavailable": 1,
    }
    by_id = {item.id: item for item in result.items}
    assert by_id["ready"].outcome == "ready"
    assert by_id["absent"].outcome == "absent-target"
    assert by_id["sdk"].outcome == "needs-binding"
    assert by_id["bad"].outcome == "unavailable"
    joined = " ".join(item.note or "" for item in result.items).lower()
    assert "would install" not in joined and "run installer" not in joined


def test_plan_cli_read_only_and_json(
    tmp_path: Path, isolated_pathpilot_home: Path
):
    document = _write(
        tmp_path,
        "downloads.json",
        _doc([{"id": "downloads", "root": "KnownFolder:Downloads", "relative": ""}]),
    )
    before = _snapshot(tmp_path)
    home_existed = isolated_pathpilot_home.exists()
    before_home = _snapshot(isolated_pathpilot_home) if home_existed else None
    result = CliRunner().invoke(app, ["migrate", "plan", str(document), "--json"])
    assert result.exit_code == 0, result.stdout
    payload = json.loads(result.stdout)
    assert payload["status"] == "planned"
    assert payload["kind"] == "pathpilot.migrate_plan"
    assert "summary" in payload
    assert _snapshot(tmp_path) == before
    if home_existed:
        assert _snapshot(isolated_pathpilot_home) == before_home
    else:
        assert not isolated_pathpilot_home.exists()


def test_plan_accepts_named_root_binding(tmp_path: Path):
    sdk = tmp_path / 'Sdk'
    (sdk / 'bin').mkdir(parents=True)
    document = _write(
        tmp_path,
        "sdk.json",
        _doc(
            [{"id": "sdk-bin", "root": "NamedRoot:SDK_ROOT", "relative": "bin"}],
            named_roots={"SDK_ROOT": {}},
        ),
    )
    result = CliRunner().invoke(
        app,
        [
            "migrate",
            "plan",
            str(document),
            "--named-root",
            f"SDK_ROOT={sdk}",
            "--json",
        ],
    )
    assert result.exit_code == 0, result.stdout
    payload = json.loads(result.stdout)
    assert payload["items"][0]["outcome"] == "ready"
    assert payload["items"][0]["exists"] is True


def test_plan_fails_closed_on_invalid_document(tmp_path: Path):
    bad = tmp_path / 'bad.json'
    bad.write_text(
        json.dumps({"schema_version": 2, "kind": DOCUMENT_KIND, "named_roots": {}, "entries": []}),
        encoding="utf-8",
    )
    result = CliRunner().invoke(app, ["migrate", "plan", str(bad), "--json"])
    assert result.exit_code == 1
    assert json.loads(result.stdout)["status"] == "invalid"


def test_plan_human_mentions_plan(tmp_path: Path):
    document = _write(
        tmp_path,
        "ok.json",
        _doc([{"id": "downloads", "root": "KnownFolder:Downloads", "relative": ""}]),
    )
    result = CliRunner().invoke(app, ["migrate", "plan", str(document)])
    assert result.exit_code == 0
    assert ("计划" in result.stdout) or ("plan" in result.stdout.lower())


def test_plan_unknown_existence_is_not_absent_target(monkeypatch, tmp_path: Path):
    document = _write(
        tmp_path,
        "unknown.json",
        _doc(
            [
                {"id": "missing", "root": "UserProfile", "relative": "Missing"},
                {"id": "unknown", "root": "UserProfile", "relative": "Unknown"},
            ]
        ),
    )
    fake = [
        PathResolution(
            id="missing",
            root="UserProfile",
            relative="Missing",
            status="resolved",
            path=str(tmp_path / "Missing"),
            exists=False,
        ),
        PathResolution(
            id="unknown",
            root="UserProfile",
            relative="Unknown",
            status="resolved",
            path=str(tmp_path / "Unknown"),
            exists=None,
        ),
    ]
    monkeypatch.setattr(mp, "resolve_document", lambda document, named_roots=None: fake)
    result = mp.plan_portable_document(document)
    assert result.status == "planned"
    assert result.summary == {
        "ready": 0,
        "absent-target": 1,
        "unknown-existence": 1,
        "needs-binding": 0,
        "unavailable": 0,
    }
    by_id = {item.id: item for item in result.items}
    assert by_id["missing"].outcome == "absent-target"
    assert by_id["unknown"].outcome == "unknown-existence"
    assert by_id["unknown"].exists is None
    assert "not a confirmed absence" in (by_id["unknown"].note or "")

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

from typer.testing import CliRunner

from app.cli import app
from app.core import migrate_export as me
from app.core.portable_paths import DOCUMENT_KIND, SUPPORTED_SCHEMA_VERSION
from app.core.migrate_validate import validate_portable_document_file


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


def test_export_encodes_under_named_root_and_validates(
    tmp_path: Path, isolated_pathpilot_home: Path
):
    sdk = tmp_path / "SdkRoot"
    (sdk / "bin").mkdir(parents=True)
    output = tmp_path / "out" / "portable-paths.json"
    before_home_existed = isolated_pathpilot_home.exists()
    before_home = _snapshot(isolated_pathpilot_home) if before_home_existed else None

    result = CliRunner().invoke(
        app,
        [
            "migrate",
            "export",
            str(sdk / "bin"),
            "--output",
            str(output),
            "--named-root",
            f"SDK_ROOT={sdk}",
            "--json",
        ],
    )
    assert result.exit_code == 0, result.stdout
    payload = json.loads(result.stdout)
    assert payload["status"] == "exported"
    assert payload["kind"] == "pathpilot.migrate_export"
    assert payload["document"]["entry_count"] == 1
    assert payload["entries"][0]["root"] == "NamedRoot:SDK_ROOT"
    assert payload["entries"][0]["relative"] == "bin"
    assert output.is_file()

    document = json.loads(output.read_text(encoding="utf-8"))
    assert document["schema_version"] == SUPPORTED_SCHEMA_VERSION
    assert document["kind"] == DOCUMENT_KIND
    assert document["named_roots"] == {"SDK_ROOT": {}}
    text = output.read_text(encoding="utf-8")
    assert "TOKEN" not in text
    assert "PASSWORD" not in text

    validated = validate_portable_document_file(output)
    assert validated.status == "valid"

    if before_home_existed:
        assert _snapshot(isolated_pathpilot_home) == before_home
    else:
        assert not isolated_pathpilot_home.exists()


def test_export_refuses_existing_output_without_overwrite(tmp_path: Path):
    sdk = tmp_path / "Sdk"
    sdk.mkdir()
    output = tmp_path / "portable-paths.json"
    output.write_text('{"keep": true}\n', encoding="utf-8")
    before = output.read_text(encoding="utf-8")

    result = CliRunner().invoke(
        app,
        [
            "migrate",
            "export",
            str(sdk),
            "--output",
            str(output),
            "--named-root",
            f"SDK_ROOT={sdk}",
            "--json",
        ],
    )
    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "failed"
    assert "already exists" in payload["error"]
    assert output.read_text(encoding="utf-8") == before


def test_export_overwrite_replaces_existing_file(tmp_path: Path):
    sdk = tmp_path / "Sdk"
    sdk.mkdir()
    output = tmp_path / "portable-paths.json"
    output.write_text('{"keep": true}\n', encoding="utf-8")

    result = CliRunner().invoke(
        app,
        [
            "migrate",
            "export",
            str(sdk),
            "--output",
            str(output),
            "--named-root",
            f"SDK_ROOT={sdk}",
            "--overwrite",
            "--json",
        ],
    )
    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "exported"
    assert payload["overwritten"] is True
    document = json.loads(output.read_text(encoding="utf-8"))
    assert document["kind"] == DOCUMENT_KIND


def test_export_rejects_relative_paths(tmp_path: Path):
    output = tmp_path / "out.json"
    relative = CliRunner().invoke(
        app,
        ["migrate", "export", "relative\\path", "--output", str(output), "--json"],
    )
    assert relative.exit_code == 1
    assert "absolute" in json.loads(relative.stdout)["error"].lower()
    assert not output.exists()


def test_export_fails_when_encode_returns_none(tmp_path: Path, monkeypatch):
    target = tmp_path / "somewhere"
    target.mkdir()
    output = tmp_path / "out.json"
    monkeypatch.setattr(me, "encode_path", lambda *args, **kwargs: None)
    result = me.export_portable_paths([target], output)
    assert result.status == "failed"
    assert "not under" in (result.error or "").lower()
    assert not output.exists()


def test_export_rejects_relative_named_root_binding(tmp_path: Path):
    sdk = tmp_path / "Sdk"
    sdk.mkdir()
    output = tmp_path / "out.json"
    result = CliRunner().invoke(
        app,
        [
            "migrate",
            "export",
            str(sdk),
            "--output",
            str(output),
            "--named-root",
            "SDK_ROOT=relative-sdk",
            "--json",
        ],
    )
    assert result.exit_code == 1
    assert "absolute" in json.loads(result.stdout)["error"].lower()
    assert not output.exists()


def test_make_entry_id_dedupes():
    used: set[str] = set()
    first = me.make_entry_id(Path("/tmp/bin"), used)
    second = me.make_entry_id(Path("/other/bin"), used)
    assert first == "bin"
    assert second == "bin-2"


def test_human_output_mentions_export(tmp_path: Path):
    sdk = tmp_path / "Tools"
    sdk.mkdir()
    output = tmp_path / "paths.json"
    result = CliRunner().invoke(
        app,
        [
            "migrate",
            "export",
            str(sdk),
            "--output",
            str(output),
            "--named-root",
            f"TOOLS={sdk}",
        ],
    )
    assert result.exit_code == 0
    assert ("导出" in result.stdout) or ("export" in result.stdout.lower())


def test_export_json_omits_source_absolute_paths(tmp_path: Path):
    source = tmp_path / "Downloads"
    source.mkdir()
    output = tmp_path / "portable-paths.json"
    result = CliRunner().invoke(
        app,
        [
            "migrate",
            "export",
            str(source),
            "--output",
            str(output),
            # Bind the source explicitly so the test does not depend on tmp_path
            # being under UserProfile or a Known Folder (CI basetemp is outside both).
            "--named-root",
            f"DOWNLOADS={source}",
            "--json",
        ],
    )
    assert result.exit_code == 0, result.stdout
    payload = json.loads(result.stdout)
    assert payload["status"] == "exported"
    assert payload["entries"]
    assert [item["root"] for item in payload["entries"]] == ["NamedRoot:DOWNLOADS"]
    for item in payload["entries"]:
        assert "source" not in item
        assert set(item) == {"id", "root", "relative"}
    encoded_source = json.dumps(str(source))[1:-1]
    assert str(source) not in result.stdout
    assert encoded_source not in result.stdout
    written = output.read_text(encoding="utf-8")
    assert str(source) not in written
    assert encoded_source not in written

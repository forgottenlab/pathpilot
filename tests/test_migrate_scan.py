from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from app.cli import app
from app.core import migrate_scan as ms


def test_scan_reports_allowlisted_roots_without_absolute_paths(monkeypatch, tmp_path: Path):
    profile = tmp_path / "Profile"
    downloads = profile / "Downloads"
    documents = profile / "Documents"
    downloads.mkdir(parents=True)
    documents.mkdir()

    def fake_known_folder(name: str) -> Path:
        return {"Profile": profile, "Downloads": downloads, "Documents": documents}[name]

    monkeypatch.setattr(ms.os, "name", "nt")
    monkeypatch.setattr(ms, "known_folder", fake_known_folder)
    result = ms.scan_allowlisted_locations()
    assert result.status == "scanned"
    assert [item.id for item in result.items] == ["Profile", "Downloads", "Documents"]
    assert [item.root for item in result.items] == [
        "UserProfile",
        "KnownFolder:Downloads",
        "KnownFolder:Documents",
    ]
    payload = result.to_dict()
    encoded = json.dumps(payload)
    assert str(profile) not in encoded
    assert str(downloads) not in encoded
    for item in payload["items"]:
        assert "path" not in item
        assert item["relative"] == ""
        assert item["status"] == "resolved"
        assert item["exists"] is True


def test_scan_cli_is_read_only_by_default(tmp_path: Path, isolated_pathpilot_home: Path):
    before = set(tmp_path.iterdir()) if tmp_path.exists() else set()
    home_existed = isolated_pathpilot_home.exists()
    result = CliRunner().invoke(app, ["migrate", "scan", "--json"])
    assert result.exit_code == 0, result.stdout
    payload = json.loads(result.stdout)
    assert payload["kind"] == "pathpilot.migrate_scan"
    assert payload["status"] == "scanned"
    assert "output" not in payload
    assert set(tmp_path.iterdir()) == before
    if not home_existed:
        assert not isolated_pathpilot_home.exists()


def test_scan_output_writes_portable_document(monkeypatch, tmp_path: Path):
    profile = tmp_path / "Profile"
    downloads = profile / "Downloads"
    documents = profile / "Documents"
    downloads.mkdir(parents=True)
    documents.mkdir()

    def fake_known_folder(name: str) -> Path:
        return {"Profile": profile, "Downloads": downloads, "Documents": documents}[name]

    monkeypatch.setattr(ms.os, "name", "nt")
    monkeypatch.setattr(ms, "known_folder", fake_known_folder)
    output = tmp_path / "scan.json"
    result = ms.scan_allowlisted_locations(output=output)
    assert result.status == "scanned"
    assert result.wrote_document is True
    document = json.loads(output.read_text(encoding="utf-8"))
    assert document["kind"] == "pathpilot.portable_paths"
    assert document["entries"] == [
        {"id": "Profile", "root": "UserProfile", "relative": ""},
        {"id": "Downloads", "root": "KnownFolder:Downloads", "relative": ""},
        {"id": "Documents", "root": "KnownFolder:Documents", "relative": ""},
    ]
    assert str(profile) not in output.read_text(encoding="utf-8")

    refused = ms.scan_allowlisted_locations(output=output)
    assert refused.status == "failed"
    assert "already exists" in (refused.error or "")


def test_scan_records_unavailable_known_folder(monkeypatch, tmp_path: Path):
    profile = tmp_path / "Profile"
    documents = profile / "Documents"
    documents.mkdir(parents=True)

    def fake_known_folder(name: str) -> Path:
        if name == "Downloads":
            raise OSError("SHGetKnownFolderPath failed for Downloads")
        return {"Profile": profile, "Documents": documents}[name]

    monkeypatch.setattr(ms.os, "name", "nt")
    monkeypatch.setattr(ms, "known_folder", fake_known_folder)
    result = ms.scan_allowlisted_locations()
    by_id = {item.id: item for item in result.items}
    assert result.status == "scanned"
    assert by_id["Downloads"].status == "unavailable"
    assert by_id["Downloads"].exists is None
    assert by_id["Profile"].status == "resolved"

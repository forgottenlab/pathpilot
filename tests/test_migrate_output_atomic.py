from __future__ import annotations

import json
import multiprocessing as mp
import os
from pathlib import Path

import pytest
from typer.testing import CliRunner

from app.cli import app
from app.core import migrate_export as me
from app.core import migrate_scan as ms
from app.core.portable_paths import DOCUMENT_KIND, SUPPORTED_SCHEMA_VERSION


def test_write_json_atomic_creates_new_document(tmp_path: Path):
    output = tmp_path / "out.json"
    me._write_json_atomic(
        output,
        {"schema_version": 1, "kind": "probe", "ok": True},
        overwrite=False,
    )
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["ok"] is True
    assert list(tmp_path.glob(".out.json.*.tmp")) == []


def test_write_json_atomic_refuses_existing_without_overwrite(tmp_path: Path):
    output = tmp_path / "out.json"
    output.write_text('{"keep": true}\n', encoding="utf-8")
    before = output.read_text(encoding="utf-8")
    with pytest.raises(FileExistsError):
        me._write_json_atomic(output, {"schema_version": 1}, overwrite=False)
    assert output.read_text(encoding="utf-8") == before
    assert list(tmp_path.glob(".out.json.*.tmp")) == []


def test_write_json_atomic_overwrite_replaces(tmp_path: Path):
    output = tmp_path / "out.json"
    output.write_text('{"keep": true}\n', encoding="utf-8")
    me._write_json_atomic(output, {"schema_version": 1, "replaced": True}, overwrite=True)
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["replaced"] is True


def test_write_json_atomic_failed_publish_preserves_existing_and_cleans_temp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    output = tmp_path / "out.json"
    output.write_text('{"keep": true}\n', encoding="utf-8")
    before = output.read_text(encoding="utf-8")

    def boom(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        raise OSError(999, "simulated publish failure")

    monkeypatch.setattr(me.os, "rename", boom)
    with pytest.raises(OSError, match="simulated publish failure"):
        me._write_json_atomic(output, {"schema_version": 1}, overwrite=False)
    assert output.read_text(encoding="utf-8") == before
    assert list(tmp_path.glob(".out.json.*.tmp")) == []


def test_export_and_scan_create_new_documents_alone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    lab = tmp_path / "LAB"
    lab.mkdir()
    export_out = tmp_path / "export.json"
    export_result = me.export_portable_paths(
        [lab],
        export_out,
        named_roots={"LAB": lab},
    )
    assert export_result.status == "exported", export_result.error
    assert export_result.overwritten is False
    export_doc = json.loads(export_out.read_text(encoding="utf-8"))
    assert export_doc["schema_version"] == SUPPORTED_SCHEMA_VERSION
    assert export_doc["kind"] == DOCUMENT_KIND
    assert export_doc["entries"][0]["root"] == "NamedRoot:LAB"
    assert str(lab) not in export_out.read_text(encoding="utf-8")

    profile = tmp_path / "Profile"
    downloads = profile / "Downloads"
    documents = profile / "Documents"
    downloads.mkdir(parents=True)
    documents.mkdir()

    def fake_known_folder(name: str) -> Path:
        return {"Profile": profile, "Downloads": downloads, "Documents": documents}[name]

    monkeypatch.setattr(ms.os, "name", "nt")
    monkeypatch.setattr(ms, "known_folder", fake_known_folder)
    scan_out = tmp_path / "scan.json"
    scan_result = ms.scan_allowlisted_locations(output=scan_out)
    assert scan_result.status == "scanned", scan_result.error
    assert scan_result.wrote_document is True
    assert scan_result.overwritten is False
    scan_doc = json.loads(scan_out.read_text(encoding="utf-8"))
    assert scan_doc["schema_version"] == SUPPORTED_SCHEMA_VERSION
    assert [entry["root"] for entry in scan_doc["entries"]] == [
        "UserProfile",
        "KnownFolder:Downloads",
        "KnownFolder:Documents",
    ]


def test_cli_refuses_existing_without_overwrite_and_overwrite_replaces(tmp_path: Path):
    lab = tmp_path / "LAB"
    lab.mkdir()
    output = tmp_path / "portable-paths.json"
    first = CliRunner().invoke(
        app,
        [
            "migrate",
            "export",
            str(lab),
            "--output",
            str(output),
            "--named-root",
            f"LAB={lab}",
            "--json",
        ],
    )
    assert first.exit_code == 0, first.stdout
    before = output.read_text(encoding="utf-8")

    refused = CliRunner().invoke(
        app,
        [
            "migrate",
            "export",
            str(lab),
            "--output",
            str(output),
            "--named-root",
            f"LAB={lab}",
            "--json",
        ],
    )
    assert refused.exit_code == 1
    payload = json.loads(refused.stdout)
    assert payload["status"] == "failed"
    assert "already exists" in payload["error"]
    assert output.read_text(encoding="utf-8") == before

    replaced = CliRunner().invoke(
        app,
        [
            "migrate",
            "export",
            str(lab),
            "--output",
            str(output),
            "--named-root",
            f"LAB={lab}",
            "--overwrite",
            "--json",
        ],
    )
    assert replaced.exit_code == 0, replaced.stdout
    assert json.loads(replaced.stdout)["overwritten"] is True
    assert json.loads(output.read_text(encoding="utf-8"))["kind"] == DOCUMENT_KIND


def _race_worker(role: str, output: str, lab: str, profile: str, result_path: str, barrier) -> None:
    """Child process: gate os.rename on a shared barrier, then publish."""
    import json as json_lib
    import os as os_mod
    from pathlib import Path as PathCls

    from app.core import migrate_export as export_mod
    from app.core import migrate_scan as scan_mod

    real_rename = os_mod.rename

    def gated_rename(src, dst):
        barrier.wait(timeout=60)
        return real_rename(src, dst)

    os_mod.rename = gated_rename
    export_mod.os.rename = gated_rename
    scan_mod.os.rename = gated_rename

    try:
        if role == "export":
            result = export_mod.export_portable_paths(
                [PathCls(lab)],
                PathCls(output),
                overwrite=False,
                named_roots={"LAB": PathCls(lab)},
            )
            payload = {
                "role": role,
                "status": result.status,
                "error": result.error,
                "overwritten": result.overwritten,
            }
        else:
            profile_path = PathCls(profile)
            downloads = profile_path / "Downloads"
            documents = profile_path / "Documents"

            def fake_known_folder(name: str) -> PathCls:
                return {
                    "Profile": profile_path,
                    "Downloads": downloads,
                    "Documents": documents,
                }[name]

            scan_mod.os.name = "nt"
            scan_mod.known_folder = fake_known_folder
            result = scan_mod.scan_allowlisted_locations(
                output=PathCls(output), overwrite=False
            )
            payload = {
                "role": role,
                "status": result.status,
                "error": result.error,
                "overwritten": result.overwritten,
                "wrote_document": result.wrote_document,
            }
    except Exception as exc:  # pragma: no cover - surface child failures
        payload = {"role": role, "status": "worker-exception", "error": repr(exc)}

    PathCls(result_path).write_text(json_lib.dumps(payload), encoding="utf-8")


def test_concurrent_export_and_scan_without_overwrite_exactly_one_wins(tmp_path: Path):
    lab = tmp_path / "LAB"
    lab.mkdir()
    profile = tmp_path / "Profile"
    (profile / "Downloads").mkdir(parents=True)
    (profile / "Documents").mkdir()
    output = tmp_path / "contended.json"
    export_result_path = tmp_path / "export-result.json"
    scan_result_path = tmp_path / "scan-result.json"

    ctx = mp.get_context("spawn")
    barrier = ctx.Barrier(2)
    export_proc = ctx.Process(
        target=_race_worker,
        args=(
            "export",
            str(output),
            str(lab),
            str(profile),
            str(export_result_path),
            barrier,
        ),
    )
    scan_proc = ctx.Process(
        target=_race_worker,
        args=(
            "scan",
            str(output),
            str(lab),
            str(profile),
            str(scan_result_path),
            barrier,
        ),
    )
    export_proc.start()
    scan_proc.start()
    export_proc.join(timeout=60)
    scan_proc.join(timeout=60)
    assert export_proc.exitcode == 0, export_proc.exitcode
    assert scan_proc.exitcode == 0, scan_proc.exitcode

    export_payload = json.loads(export_result_path.read_text(encoding="utf-8"))
    scan_payload = json.loads(scan_result_path.read_text(encoding="utf-8"))
    statuses = {export_payload["status"], scan_payload["status"]}
    assert statuses == {"exported", "failed"} or statuses == {"scanned", "failed"}

    winners = [
        payload
        for payload in (export_payload, scan_payload)
        if payload["status"] in {"exported", "scanned"}
    ]
    losers = [payload for payload in (export_payload, scan_payload) if payload["status"] == "failed"]
    assert len(winners) == 1
    assert len(losers) == 1
    assert winners[0]["overwritten"] is False
    assert "already exists" in (losers[0]["error"] or "")

    final_doc = json.loads(output.read_text(encoding="utf-8"))
    assert final_doc["schema_version"] == SUPPORTED_SCHEMA_VERSION
    assert final_doc["kind"] == DOCUMENT_KIND
    roots = [entry["root"] for entry in final_doc["entries"]]
    if winners[0]["role"] == "export":
        assert roots == ["NamedRoot:LAB"]
        assert final_doc["entries"][0]["relative"] == ""
    else:
        assert roots == [
            "UserProfile",
            "KnownFolder:Downloads",
            "KnownFolder:Documents",
        ]
    assert str(lab) not in output.read_text(encoding="utf-8")
    assert list(tmp_path.glob(".contended.json.*.tmp")) == []

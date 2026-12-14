from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from app.core import portable_paths as pp
from app.core import windows_discovery


def _doc(**kwargs):
    payload = {
        "schema_version": 1,
        "kind": "pathpilot.portable_paths",
        "named_roots": {},
        "entries": [],
    }
    payload.update(kwargs)
    return payload


def test_unknown_schema_version_is_rejected():
    with pytest.raises(pp.PortableSchemaError, match="Unsupported schema_version"):
        pp.parse_portable_document(_doc(schema_version=2))


def test_relative_rejects_traversal_absolute_and_env_looking_forms():
    for bad in [
        "..",
        "a/../b",
        "/etc/passwd",
        "C:/Windows",
        "foo" + chr(92) + "bar",
        "a//b",
        "~/.ssh",
        "foo/%USERPROFILE%/bar",  # percent forms are literal segments; still reject backslash variants separately
    ]:
        if bad == "foo/%USERPROFILE%/bar":
            # Percent-style text is not expanded, but ':' is forbidden only in segments with drive.
            # This value is a single relative path with slashes; '%' is allowed as a literal segment char.
            assert pp.validate_relative_path(bad) == bad
            continue
        with pytest.raises(pp.PortableSchemaError):
            pp.validate_relative_path(bad)


def test_spaces_and_unicode_relative_are_accepted():
    assert pp.validate_relative_path("My Tools/工具箱") == "My Tools/工具箱"


def test_parse_requires_declared_named_roots_and_allowlisted_folders():
    with pytest.raises(pp.PortableSchemaError, match="undeclared NamedRoot"):
        pp.parse_portable_document(
            _doc(
                entries=[
                    {"id": "sdk", "root": "NamedRoot:SDK_ROOT", "relative": "llvm"},
                ]
            )
        )
    with pytest.raises(pp.PortableSchemaError, match="not allowlisted"):
        pp.parse_portable_document(
            _doc(
                entries=[
                    {"id": "x", "root": "KnownFolder:Cookies", "relative": ""},
                ]
            )
        )


def test_resolve_renamed_profile_keeps_relative(tmp_path: Path):
    old_profile = tmp_path / "Users" / "Alice"
    new_profile = tmp_path / "Users" / "Bob"
    (old_profile / "Documents" / "notes").mkdir(parents=True)
    (new_profile / "Documents" / "notes").mkdir(parents=True)
    (new_profile / "Documents" / "notes" / "todo.txt").write_text("x", encoding="utf-8")

    document = pp.parse_portable_document(
        _doc(
            entries=[
                {
                    "id": "notes",
                    "root": "UserProfile",
                    "relative": "Documents/notes/todo.txt",
                }
            ]
        )
    )
    resolved = pp.resolve_document(
        document,
        user_profile_resolver=lambda: new_profile,
        known_folder_resolver=lambda name: (_ for _ in ()).throw(OSError("unused")),
    )[0]
    assert resolved.status == "resolved"
    assert Path(resolved.path) == new_profile / "Documents" / "notes" / "todo.txt"
    assert resolved.exists is True


def test_resolve_redirected_downloads(tmp_path: Path):
    redirected = tmp_path / "Redirected Downloads"
    redirected.mkdir()
    (redirected / "setup.exe").write_bytes(b"inert")
    document = pp.parse_portable_document(
        _doc(
            entries=[
                {"id": "downloads", "root": "KnownFolder:Downloads", "relative": "setup.exe"},
            ]
        )
    )
    folders = {"Downloads": redirected, "Documents": tmp_path / "Docs", "Profile": tmp_path / "Profile"}
    resolved = pp.resolve_entry(
        document.entries[0],
        known_folder_resolver=folders.__getitem__,
    )
    assert resolved.status == "resolved"
    assert Path(resolved.path) == redirected / "setup.exe"
    assert resolved.exists is True


def test_missing_named_root_status(tmp_path: Path):
    document = pp.parse_portable_document(
        _doc(
            named_roots={"SDK_ROOT": {"description": "toolchains"}},
            entries=[
                {"id": "llvm", "root": "NamedRoot:SDK_ROOT", "relative": "llvm"},
            ],
        )
    )
    resolved = pp.resolve_entry(document.entries[0], named_roots={})
    assert resolved.status == "missing-root"
    assert resolved.path is None
    assert "SDK_ROOT" in (resolved.reason or "")


def test_encode_prefers_longest_named_root_not_username_rewrite(tmp_path: Path):
    profile = tmp_path / "Users" / "Alice"
    sdk = tmp_path / "SDKs"
    target = sdk / "toolchains" / "llvm"
    target.mkdir(parents=True)
    encoded = pp.encode_path(
        target,
        user_profile=profile,
        known_folders={"Downloads": profile / "Downloads", "Documents": profile / "Documents", "Profile": profile},
        named_roots={"SDK_ROOT": sdk},
    )
    assert encoded is not None
    assert encoded.root == "NamedRoot:SDK_ROOT"
    assert encoded.relative == "toolchains/llvm"


def test_encode_and_resolve_round_trip_across_drive_change(tmp_path: Path):
    old_root = tmp_path / "OldDrive" / "SDKs"
    new_root = tmp_path / "NewDrive" / "SDKs"
    old_path = old_root / "My Tools" / "工具"
    old_path.mkdir(parents=True)
    new_path = new_root / "My Tools" / "工具"
    new_path.mkdir(parents=True)
    encoded = pp.encode_path(
        old_path,
        user_profile=tmp_path / "Users" / "Old",
        known_folders={},
        named_roots={"SDK_ROOT": old_root},
    )
    assert encoded is not None
    document = pp.parse_portable_document(
        _doc(
            named_roots={"SDK_ROOT": {}},
            entries=[
                {"id": "tools", "root": encoded.root, "relative": encoded.relative},
            ],
        )
    )
    resolved = pp.resolve_entry(
        document.entries[0],
        named_roots={"SDK_ROOT": new_root},
    )
    assert resolved.status == "resolved"
    assert Path(resolved.path) == new_path


def test_no_expandvars_or_home_string_expansion(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "ShouldNotUse"))
    monkeypatch.setenv("SECRET_TOKEN", "leak-me")
    marker = tmp_path / "literal_%USERPROFILE%"
    marker.mkdir()
    # A relative segment that looks like an env var stays literal.
    relative = "literal_%USERPROFILE%"
    assert pp.validate_relative_path(relative) == relative
    document = pp.parse_portable_document(
        _doc(
            entries=[
                {"id": "literal", "root": "UserProfile", "relative": relative},
            ]
        )
    )
    resolved = pp.resolve_entry(
        document.entries[0],
        user_profile_resolver=lambda: tmp_path,
    )
    assert Path(resolved.path) == marker
    assert "leak-me" not in json.dumps(resolved.to_dict())


def test_known_folder_failure_is_missing_root_not_silent_fallback(tmp_path: Path):
    document = pp.parse_portable_document(
        _doc(
            entries=[
                {"id": "downloads", "root": "KnownFolder:Downloads", "relative": ""},
            ]
        )
    )

    def boom(name: str):
        raise OSError("Simulated Known Folder failure")

    resolved = pp.resolve_entry(document.entries[0], known_folder_resolver=boom)
    assert resolved.status == "missing-root"
    assert resolved.path is None


def test_document_round_trip_dict():
    raw = _doc(
        named_roots={"SDK_ROOT": {"description": "sdks"}},
        entries=[
            {"id": "downloads", "root": "KnownFolder:Downloads", "relative": ""},
            {"id": "llvm", "root": "NamedRoot:SDK_ROOT", "relative": "llvm/bin"},
        ],
    )
    document = pp.parse_portable_document(raw)
    assert document.to_dict()["schema_version"] == 1
    again = pp.parse_portable_document(document.to_dict())
    assert again.entries == document.entries


@pytest.mark.skipif(os.name != "nt", reason="real Known Folder probe is Windows-only")
def test_real_known_folder_read_only_matches_adapter():
    downloads = windows_discovery.known_folder("Downloads")
    documents = windows_discovery.known_folder("Documents")
    profile = windows_discovery.known_folder("Profile")
    assert downloads.is_absolute()
    assert documents.is_absolute()
    assert profile.is_absolute()
    # Read-only comparison: encoding the Downloads folder itself.
    encoded = pp.encode_path(
        downloads,
        user_profile=profile,
        known_folders={"Downloads": downloads, "Documents": documents, "Profile": profile},
    )
    assert encoded is not None
    assert encoded.root == "KnownFolder:Downloads"
    assert encoded.relative == ""


def test_known_folder_documents_guid_wiring(monkeypatch: pytest.MonkeyPatch):
    import ctypes
    from types import SimpleNamespace

    redirected = "D:" + chr(92) + "Redirected" + chr(92) + "Documents"
    buffer = ctypes.create_unicode_buffer(redirected)
    freed = []

    def get_path(folder_id, flags, token, result):
        assert ctypes.string_at(folder_id, 16).hex() == "d09ad3fd8f23af46adb46c85480369c7"
        assert flags == 0x4000
        assert token is None
        ctypes.cast(result, ctypes.POINTER(ctypes.c_void_p))[0] = ctypes.addressof(buffer)
        return 0

    def free(pointer):
        freed.append(pointer.value)

    dlls = {
        "shell32": SimpleNamespace(SHGetKnownFolderPath=get_path),
        "ole32": SimpleNamespace(CoTaskMemFree=free),
    }
    monkeypatch.setattr(windows_discovery, "_windows_dll", dlls.__getitem__)
    assert windows_discovery.known_folder("Documents") == Path(redirected)
    assert freed == [ctypes.addressof(buffer)]

def test_encode_preserves_case_on_windows(tmp_path: Path):
    root = tmp_path / "SDKs"
    target = root / "My Tools" / "LLVM"
    target.mkdir(parents=True)
    encoded = pp.encode_path(
        target,
        user_profile=tmp_path / "Users" / "Alice",
        known_folders={},
        named_roots={"SDK_ROOT": root},
    )
    assert encoded is not None
    assert encoded.relative == "My Tools/LLVM"



def test_schema_version_rejects_bool_and_float():
    for bad in (True, False, 1.0, "1"):
        with pytest.raises(pp.PortableSchemaError, match="Unsupported schema_version"):
            pp.parse_portable_document(_doc(schema_version=bad))


def test_parse_rejects_unknown_top_level_fields():
    with pytest.raises(pp.PortableSchemaError, match="unsupported fields"):
        pp.parse_portable_document(_doc(extra_meta={"x": 1}))


def test_resolve_rejects_constructed_traversal_relative(tmp_path: Path):
    entry = pp.PortablePathEntry(
        id="escape",
        root="UserProfile",
        relative="../outside",
    )
    resolved = pp.resolve_entry(
        entry,
        user_profile_resolver=lambda: tmp_path / "Users" / "Alice",
    )
    assert resolved.status == "unknown"
    assert resolved.path is None
    assert ".." in (resolved.reason or "")


def test_named_root_relative_binding_is_missing_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    document = pp.parse_portable_document(
        _doc(
            named_roots={"SDK_ROOT": {}},
            entries=[{"id": "llvm", "root": "NamedRoot:SDK_ROOT", "relative": "llvm"}],
        )
    )
    monkeypatch.chdir(tmp_path)
    resolved = pp.resolve_entry(
        document.entries[0],
        named_roots={"SDK_ROOT": Path("relative-sdk")},
    )
    assert resolved.status == "missing-root"
    assert resolved.path is None
    assert "absolute" in (resolved.reason or "").lower()


def test_encode_does_not_fallback_to_home_when_profile_lookup_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    import os as os_mod

    home = tmp_path / "FakeHome"
    home.mkdir()
    target = home / "notes.txt"
    target.write_text("x", encoding="utf-8")

    class FakeOs:
        name = "nt"
        path = os_mod.path
        PathLike = os_mod.PathLike

    def boom(name: str):
        raise OSError(f"Simulated Profile failure for {name}")

    monkeypatch.setattr(pp, "known_folder", boom)
    monkeypatch.setattr(pp, "os", FakeOs())
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))

    encoded = pp.encode_path(target, known_folders={}, named_roots={})
    assert encoded is None


@pytest.mark.skipif(os.name != "nt", reason="junction encode probe is Windows-only")
def test_encode_prefers_known_folder_through_profile_downloads_junction(tmp_path: Path):
    import subprocess

    profile = tmp_path / "Users" / "Alice"
    profile.mkdir(parents=True)
    redirected = tmp_path / "RedirectedDownloads"
    redirected.mkdir()
    pkg = redirected / "pkg.txt"
    pkg.write_text("payload", encoding="utf-8")
    junction = profile / "Downloads"
    completed = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(junction), str(redirected)],
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        pytest.skip("mklink /J unavailable: " + (completed.stderr or completed.stdout))

    via_junction = junction / "pkg.txt"
    via_real = redirected / "pkg.txt"
    assert via_junction.exists()
    assert via_junction.resolve() == via_real.resolve()

    common = dict(
        user_profile=profile,
        known_folders={
            "Downloads": redirected,
            "Documents": profile / "Documents",
            "Profile": profile,
        },
        named_roots={},
    )
    encoded_junction = pp.encode_path(via_junction, **common)
    encoded_real = pp.encode_path(via_real, **common)
    assert encoded_junction is not None
    assert encoded_real is not None
    assert encoded_junction.root == "KnownFolder:Downloads"
    assert encoded_real.root == "KnownFolder:Downloads"
    assert encoded_junction.relative == "pkg.txt"
    assert encoded_real.relative == "pkg.txt"

def test_encode_skips_relative_named_root_binding(tmp_path: Path):
    # Relative NamedRoot bindings resolve as missing-root; encode must not use them.
    target = (tmp_path / "llvm").resolve()
    target.mkdir()
    encoded = pp.encode_path(
        target,
        named_roots={"SDK_ROOT": Path("relative-sdk")},
        known_folders={},
        user_profile=tmp_path.parent / "no-such-profile",
    )
    # Without usable roots, encode returns None rather than NamedRoot:SDK_ROOT.
    assert encoded is None

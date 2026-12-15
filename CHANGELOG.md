# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

## [0.3.0] - 2026-12-15

### Added

- `pathpilot migrate scan` reports the allowlisted Profile, Downloads, and
  Documents locations as portable roots. It does not recurse, inventory installed
  software, or read credentials. The default run only prints a report. Optional
  `--output` writes a schema version 1 portable path document and refuses to
  replace an existing file unless `--overwrite` is set. Apply remains future work.

- `pathpilot migrate plan <document>` builds a read-only interpretation plan for a schema version 1 portable
  path JSON document on this machine. Outcomes distinguish ready, absent-target,
  unknown-existence, needs-binding, and unavailable using existing resolution statuses; resolved is
  separate from exists. Optional `--named-root` bindings help resolve NamedRoot entries.
  The command does not create directories, write PATH or the registry, or install software.

- `pathpilot migrate diff <left> <right>` compares two schema version 1 portable
  path JSON documents by entry id. It reports only_left, only_right, unchanged,
  and changed root/relative pairs. Invalid or unreadable input fails closed with
  exit code 1. The command does not write files, PATH, or the registry.

- `pathpilot migrate export <path>... --output <file>` encodes absolute paths into a
  schema version 1 portable path JSON using the existing encode library. Output is
  written only to the explicit path; existing files are refused unless `--overwrite`
  is set. Optional `--named-root NAME=ABSOLUTE_PATH` bindings enable NamedRoot encoding.
  The command does not write PATH, the registry, or PathPilot state, and the document
  contains only allowlisted roots plus relative segments.

- `pathpilot migrate validate <document>` reads a schema version 1 portable
  path JSON document and reports whether it is valid. Unknown schema versions,
  unknown fields, traversal relatives, and unreadable input fail closed. Optional
  `--resolve` reports read-only library resolution statuses on this machine;
  the command does not write files, PATH, or the registry.

- Versioned portable path documents (`schema_version` 1) with allowlisted
  logical roots (`UserProfile`, `KnownFolder:*`, `NamedRoot:*`), relative
  path validation, target-machine resolution statuses, and longest-prefix
  encoding. Windows Known Folder lookup covers Downloads, Documents, and
  Profile without a silent `HOME\\Name` fallback.

- `pathpilot setup plan` can discover Windows Downloads and recommend a managed
  root, with optional overrides and selection reasons in JSON.
- `pathpilot setup plan --root <path> --source <path>` previews directory actions
  and blockers without writing state, with an optional versioned JSON result.

### Fixed

- `pathpilot migrate scan` and `pathpilot migrate export` now refuse to replace an
  existing output file without `--overwrite` using no-overwrite file publication,
  so concurrent writers cannot both report success for the same new path.

- `pathpilot migrate plan` now reports `unknown-existence` when a resolved path's
  existence could not be determined, instead of labeling that case `absent-target`.
  A confirmed missing target remains `absent-target`.

- `pathpilot migrate export --json` no longer includes each source absolute path
  in the result. The written portable document was already limited to allowlisted
  roots and relative segments.

- `encode_path` no longer treats relative NamedRoot bindings as encode candidates.
  Relative bindings already resolve as `missing-root`; encode now skips them so the
  two sides stay consistent.

- GUI installer suggestion pending counts on the install page and header now use the
  same queue snapshot so the two surfaces stay synchronized during automatic and
  manual refresh.

- Installer suggestion launch now claims a pending record atomically inside the
  queue lock before starting a process, so concurrent callers cannot launch the
  same suggestion from a stale pending snapshot.

- Portable path resolution now rejects constructed entries whose relative path
  would traverse (`..`) or otherwise fail the same validation as document parse.
  Named roots bound to relative paths are treated as missing. `schema_version`
  accepts only the integer `1` (not `True` or `1.0`). Encoding no longer
  substitutes `Path.home()` when the Profile Known Folder lookup fails, and on
  Windows it follows junctions so a file reached through a profile Downloads
  junction encodes as `KnownFolder:Downloads` when that folder is redirected.

- GUI CI now records the actual exit code of each Python command, and GUI
  regression tests close leftover Qt widgets before interpreter shutdown so a
  passing session cannot fail the job with a Windows access violation.

### Security

- Classification rule targets must resolve to a child of the managed archive
  root. Absolute paths, parent-directory traversal, other drive letters, and
  directory junctions or symbolic links that escape the archive tree are
  rejected before any file is moved.

## [0.2.2] - 2026-10-04

### Added

- Shared path-safety policy for roots, sources, installer containment, and Apps targets.
- Atomic JSON state persistence with process locks and corrupt-file retention.
- Windows CI for Python 3.12 and 3.13.
- Isolated queue, watcher, doctor, CLI, and packaging behavior tests.

### Changed

- Installer launch state now uses structured executable and argument lists.
- Every installer rule defaults to `suggest` mode.
- `doctor` is read-only and `test` runs isolated behavior checks.
- `PATHPILOT_HOME` is resolved dynamically and isolates runtime state.
- CLI and GUI share the same persistence and path-safety boundaries.
- PySide6 is provided through the optional `gui` extra instead of the core CLI install.

### Fixed

- Opening an installer location no longer risks launching the installer itself.
- Removed shell-command installer execution.
- Blocked legacy command-only records from execution.
- Prevented concurrent JSON writers from overwriting each other.
- Prevented corrupt configuration from being silently replaced by defaults.
- Prevented watcher and full-check tests from modifying real user state.

### Security

- Installer files must be contained by `_IncomingInstallers`.
- Installation targets must be proper children of the active `Apps` root.
- `--force` cannot bypass containment or structured-record validation.

### Limitations

- No Authenticode trust decision is implemented.
- A `launched` record does not indicate installation completion or success.

## [0.2.1]

- Initial Windows prototype with CLI, GUI prototype, watcher, file
  classification, and install suggestion queue.

[Unreleased]: https://github.com/forgottenlab/pathpilot/compare/v0.3.0...HEAD
[0.3.0]: https://github.com/forgottenlab/pathpilot/compare/v0.2.2...v0.3.0
[0.2.2]: https://github.com/forgottenlab/pathpilot/compare/v0.2.1...v0.2.2
[0.2.1]: https://github.com/forgottenlab/pathpilot/releases/tag/v0.2.1

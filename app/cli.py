from __future__ import annotations

import json
import importlib.util
import os
from pathlib import Path

import typer
from rich import box
from rich.table import Table
from rich.text import Text

from app import __version__
from app.core.console import (
    console,
    banner,
    ok,
    info,
    warn,
    error,
    kv_table,
    path_list,
    print_json_text,
)
from app.core.i18n import (
    get_lang,
    set_lang,
    normalize_lang,
    text,
    cell_text,
    title_text,
    status_text,
    message,
)
from app.core.path_policy import (
    PathPolicyError,
    normalize_path,
    resolve_configured_sources,
    validate_install_target,
    validate_root_directory,
    validate_runtime_layout,
    validate_source_directory,
)
from app.core.json_store import (
    JsonCorruptError,
    JsonLockTimeout,
    JsonStoreError,
    atomic_write_json,
    ensure_json_file,
    read_json,
)
from app.core.paths import DEFAULT_SETTINGS, get_settings_path
from app.core.planning import plan_setup
from app.core.migrate_export import export_portable_paths, parse_named_root_binding
from app.core.migrate_scan import scan_allowlisted_locations
from app.core.migrate_diff import diff_portable_documents
from app.core.migrate_plan import plan_portable_document
from app.core.migrate_validate import validate_portable_document_file
from app.core.settings import build_runtime_paths, load_rules, load_settings
from app.diagnostics import run_doctor_report, run_self_test
from app.files.watcher import start_watching
from app.guide import show_command_guide
from app.installers.queue import (
    get_pending_items,
    load_pending_installs,
    skip_install_suggestion,
)
from app.installers.runner import run_install_record
from app.installers.strategy import rebuild_execution_fields


app = typer.Typer(
    name="pathpilot",
    help="PathPilot - Downloads and installation path governance assistant.",
    no_args_is_help=False,
)

config_app = typer.Typer(help="配置管理 / Config management")
sources_app = typer.Typer(help="监听来源目录管理 / Source directory management")
installs_app = typer.Typer(help="安装建议管理 / Install suggestion management")
setup_app = typer.Typer(help="初始化预览 / Setup preview")
migrate_app = typer.Typer(help="只读迁移辅助 / Read-only migration helpers")

app.add_typer(config_app, name="config")
app.add_typer(sources_app, name="sources")
app.add_typer(installs_app, name="installs")
app.add_typer(setup_app, name="setup")
app.add_typer(migrate_app, name="migrate")

GLOBAL_LANG_OVERRIDE: str | None = None


def normalize_display_name(name: str) -> str:
    if name.endswith(")"):
        left = name.rfind(" (")
        if left != -1:
            tail = name[left + 2:-1]
            if tail.isdigit():
                return name[:left]
    return name


def apply_language(command_lang: str | None = None) -> str:
    if command_lang:
        final_lang = normalize_lang(command_lang)
    elif GLOBAL_LANG_OVERRIDE:
        final_lang = normalize_lang(GLOBAL_LANG_OVERRIDE)
    else:
        final_lang = "zh"

    set_lang(final_lang)
    return final_lang


def load_settings_file() -> dict:
    try:
        ensure_json_file(get_settings_path(), DEFAULT_SETTINGS, expected_type=dict)
        return read_json(get_settings_path(), expected_type=dict)
    except JsonStoreError as exc:
        fail_json_store(exc)


def save_settings_file(settings: dict) -> None:
    try:
        atomic_write_json(get_settings_path(), settings)
    except JsonStoreError as exc:
        fail_json_store(exc)


def format_gb(num_bytes: int) -> str:
    return f"{num_bytes / (1024 ** 3):.2f} GB"


def fail_path_policy(exc: PathPolicyError) -> None:
    error(exc.localized(get_lang()))
    raise typer.Exit(code=1)


def fail_json_store(exc: JsonStoreError) -> None:
    if isinstance(exc, JsonLockTimeout):
        detail = text(
            f"等待状态文件锁超时: {exc.path}",
            f"Timed out waiting for the state-file lock: {exc.path}",
        )
    elif isinstance(exc, JsonCorruptError):
        detail = text(
            f"状态文件错误: JSON 状态损坏，原内容已保留: {exc.backup_path or exc.path}",
            f"State file error: JSON state is corrupt; the original content was preserved: {exc.backup_path or exc.path}",
        )
    else:
        detail = text(f"状态文件错误: {exc}", f"State file error: {exc}")
    error(detail)
    raise typer.Exit(code=1) from exc


def load_install_items_or_exit() -> list[dict]:
    try:
        return load_pending_installs()
    except JsonStoreError as exc:
        fail_json_store(exc)


@app.callback(invoke_without_command=True)
def callback(
    ctx: typer.Context,
    lang: str | None = typer.Option(None, "--lang", "-l", help="Language: zh / en / bi"),
    version_flag: bool = typer.Option(False, "--version", "-v", help="Show PathPilot version and exit."),
) -> None:
    global GLOBAL_LANG_OVERRIDE

    GLOBAL_LANG_OVERRIDE = normalize_lang(lang or "zh")
    set_lang(GLOBAL_LANG_OVERRIDE)

    if version_flag:
        console.print(f"PathPilot {__version__}")
        raise typer.Exit()

    if ctx.invoked_subcommand is None:
        active_lang = apply_language(lang)
        console.print(f"[bold]{text('PathPilot 命令行工具', 'PathPilot command line tool', active_lang)}[/bold]")
        show_command_guide(active_lang)


@app.command()
def guide(
    lang: str | None = typer.Option(None, "--lang", "-l", help="Language: zh / en / bi"),
) -> None:
    active_lang = apply_language(lang)
    show_command_guide(active_lang)


@app.command()
def commands(
    lang: str | None = typer.Option(None, "--lang", "-l", help="Language: zh / en / bi"),
) -> None:
    active_lang = apply_language(lang)
    show_command_guide(active_lang)


@app.command()
def doctor(
    lang: str | None = typer.Option(None, "--lang", "-l", help="Language: zh / en / bi"),
) -> None:
    active_lang = apply_language(lang)
    passed = run_doctor_report(active_lang)
    if not passed:
        raise typer.Exit(code=1)


@app.command()
def test(
    lang: str | None = typer.Option(None, "--lang", "-l", help="Language: zh / en / bi"),
) -> None:
    active_lang = apply_language(lang)
    passed = run_self_test(active_lang)
    if not passed:
        raise typer.Exit(code=1)


@app.command()
def version(
    lang: str | None = typer.Option(None, "--lang", "-l", help="Language: zh / en / bi"),
) -> None:
    apply_language(lang)
    console.print(f"PathPilot {__version__}")


@app.command()
def status(
    lang: str | None = typer.Option(None, "--lang", "-l", help="Language: zh / en / bi"),
) -> None:
    active_lang = apply_language(lang)
    try:
        settings = load_settings()
        runtime = settings["runtime_paths"]
        pending_count = len(get_pending_items())
    except JsonStoreError as exc:
        fail_json_store(exc)

    banner(
        "PathPilot",
        text("下载与安装路径治理助手", "Downloads and installation path governance assistant", active_lang),
    )

    kv_table(
        title_text("运行状态", "Runtime Status", active_lang),
        [
            (cell_text("系统盘", "System Drive", active_lang), runtime["system_drive"]),
            (cell_text("根目录", "Root", active_lang), runtime["root_dir"]),
            ("Downloads", runtime["archive_root"]),
            ("Apps", runtime["apps_root"]),
            ("Incoming", runtime["incoming_root"]),
            (
                cell_text("根目录选择原因", "Root Selection Reason", active_lang),
                message(f"root_reason_{runtime['root_selection_reason']}", active_lang),
            ),
            (cell_text("待处理安装建议", "Pending Suggestions", active_lang), pending_count),
        ],
    )

    candidates = runtime.get("_disk_candidates", [])
    if candidates:
        table = Table(
            title=title_text("候选磁盘", "Candidate Disks", active_lang),
            box=box.SQUARE,
            show_lines=True,
            expand=False,
            border_style="cyan",
        )
        table.add_column(cell_text("盘符", "Drive", active_lang), style="cyan", width=8)
        table.add_column(cell_text("剩余空间", "Free Space", active_lang), justify="right", min_width=14)
        for item in candidates:
            table.add_row(item["drive"], format_gb(item["free_bytes"]))
        console.print(table)

    path_list(title_text("监听目录", "Source Directories", active_lang), settings.get("watch_directories", []))


@app.command()
def watch(
    lang: str | None = typer.Option(None, "--lang", "-l", help="Language: zh / en / bi"),
) -> None:
    active_lang = apply_language(lang)
    try:
        settings = load_settings()
        rules = load_rules()
    except PathPolicyError as exc:
        fail_path_policy(exc)
    except JsonStoreError as exc:
        fail_json_store(exc)

    banner("PathPilot Watcher", text("开始监听下载入口目录", "Start watching source directories", active_lang))
    path_list(title_text("监听目录", "Source Directories", active_lang), settings.get("watch_directories", []))
    info(text("按 Ctrl + C 可停止监听。", "Press Ctrl + C to stop watching.", active_lang))

    try:
        start_watching(settings, rules)
    except PathPolicyError as exc:
        fail_path_policy(exc)
    except JsonStoreError as exc:
        fail_json_store(exc)


@app.command()
def ui() -> None:
    if importlib.util.find_spec("PySide6") is None:
        error(message("gui_extra_missing"))
        raise typer.Exit(code=1)
    try:
        from app.gui.start_gui import main as start_gui
    except ModuleNotFoundError as exc:
        if exc.name and exc.name.startswith("PySide6"):
            error(message("gui_extra_missing"))
            raise typer.Exit(code=1) from None
        raise
    start_gui()


@setup_app.command("plan", help="只读预览受管目录 / Preview the managed layout without writing.")
def setup_plan(
    root: str | None = typer.Option(None, "--root", help="Override the saved or recommended managed root."),
    source: str | None = typer.Option(None, "--source", help="Override the saved source or Windows Downloads."),
    json_output: bool = typer.Option(False, "--json", help="Print a versioned JSON result."),
) -> None:
    plan = plan_setup(root, source)
    if json_output:
        typer.echo(json.dumps(plan.to_dict(), indent=2))
    else:
        lang = apply_language()
        table = Table(title=title_text("初始化预览", "Setup preview", lang))
        for label, path, reason in (
            (text("受管根目录", "Managed root", lang), plan.root, plan.root_reason),
            (text("来源目录", "Source directory", lang), plan.source, plan.source_reason),
        ):
            if reason:
                console.print(Text(f"{label} {path}\n  {reason}"))
        table.add_column(cell_text("路径", "Path", lang))
        table.add_column(cell_text("动作", "Action", lang))
        table.add_column(cell_text("应用前检查", "Apply checks", lang))
        labels = {
            "create": cell_text("将创建", "Create", lang),
            "reuse": cell_text("复用", "Reuse", lang),
            "blocked": cell_text("阻断", "Blocked", lang),
        }
        for item in plan.directories:
            check = cell_text("应用时验证", "Verify at apply time", lang) if item.verify_at_apply else ""
            table.add_row(Text(item.path), labels[item.action], check)
        if plan.directories:
            console.print(table)
        for blocker in plan.blockers:
            console.print(Text(f"[{blocker.code}] {blocker.path}\n{blocker.reason}", style="red"))

    if plan.blockers:
        raise typer.Exit(code=1)


@migrate_app.command(
    "validate",
    help="校验可移植路径文档 / Validate a portable path document without writing.",
)
def migrate_validate(
    document: Path = typer.Argument(..., help="Path to a schema version 1 portable path JSON document."),
    json_output: bool = typer.Option(False, "--json", help="Print a versioned JSON result."),
    resolve: bool = typer.Option(
        False,
        "--resolve",
        help="Also resolve entries on this machine (read-only; existence comes from the library).",
    ),
) -> None:
    result = validate_portable_document_file(document, resolve=resolve)
    if json_output:
        typer.echo(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
    else:
        lang = apply_language()
        if result.status == "valid" and result.document is not None:
            ok(
                text(
                    f"可移植路径文档有效：{result.path}",
                    f"Portable path document is valid: {result.path}",
                    lang,
                )
            )
            info(
                text(
                    f"条目 {len(result.document.entries)}，命名根 {len(result.document.named_roots)}",
                    f"{len(result.document.entries)} entries, {len(result.document.named_roots)} named roots",
                    lang,
                )
            )
            if result.resolutions is not None:
                table = Table(title=title_text("本机解析", "Local resolve", lang))
                table.add_column(cell_text("ID", "ID", lang))
                table.add_column(cell_text("状态", "Status", lang))
                table.add_column(cell_text("路径", "Path", lang))
                table.add_column(cell_text("存在", "Exists", lang))
                for item in result.resolutions:
                    exists = "" if item.exists is None else str(item.exists)
                    path_text = item.path or item.reason or ""
                    table.add_row(item.id, item.status, path_text, exists)
                console.print(table)
        else:
            error(
                text(
                    f"可移植路径文档无效：{result.path}",
                    f"Portable path document is invalid: {result.path}",
                    lang,
                )
            )
            if result.error:
                console.print(Text(result.error, style="red"))

    if result.status != "valid":
        raise typer.Exit(code=1)


@migrate_app.command(
    "export",
    help="导出可移植路径文档 / Encode absolute paths into a portable path document.",
)
def migrate_export(
    paths: list[Path] = typer.Argument(..., help="Absolute paths to encode."),
    output: Path = typer.Option(
        ...,
        "--output",
        "-o",
        help="Explicit JSON output path (required).",
    ),
    overwrite: bool = typer.Option(
        False,
        "--overwrite",
        help="Replace an existing output file. Refused by default.",
    ),
    named_root: list[str] = typer.Option(
        [],
        "--named-root",
        help="Optional encode binding NAME=ABSOLUTE_PATH (repeatable).",
    ),
    json_output: bool = typer.Option(False, "--json", help="Print a versioned JSON result."),
) -> None:
    bindings: dict[str, Path] = {}
    try:
        for item in named_root:
            name, bound = parse_named_root_binding(item)
            if name in bindings:
                raise ValueError(f"duplicate named root binding: {name}")
            bindings[name] = bound
    except ValueError as exc:
        failed = {
            "schema_version": 1,
            "kind": "pathpilot.migrate_export",
            "status": "failed",
            "output": str(output),
            "overwritten": False,
            "error": str(exc),
        }
        if json_output:
            typer.echo(json.dumps(failed, indent=2, ensure_ascii=False))
        else:
            lang = apply_language()
            error(text(f"导出失败：{output}", f"Export failed: {output}", lang))
            console.print(Text(str(exc), style="red"))
        raise typer.Exit(code=1)

    result = export_portable_paths(
        paths,
        output,
        overwrite=overwrite,
        named_roots=bindings,
    )
    if json_output:
        typer.echo(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
    else:
        lang = apply_language()
        if result.status == "exported" and result.document is not None:
            ok(
                text(
                    f"已导出可移植路径文档：{result.output}",
                    f"Exported portable path document: {result.output}",
                    lang,
                )
            )
            info(
                text(
                    f"条目 {len(result.document.entries)}，命名根 {len(result.document.named_roots)}",
                    f"{len(result.document.entries)} entries, {len(result.document.named_roots)} named roots",
                    lang,
                )
            )
        else:
            error(
                text(
                    f"导出失败：{result.output}",
                    f"Export failed: {result.output}",
                    lang,
                )
            )
            if result.error:
                console.print(Text(result.error, style="red"))

    if result.status != "exported":
        raise typer.Exit(code=1)


@migrate_app.command(
    "diff",
    help="比较两个可移植路径文档 / Compare two portable path documents descriptively.",
)
def migrate_diff(
    left: Path = typer.Argument(..., help="Left schema version 1 portable path JSON document."),
    right: Path = typer.Argument(..., help="Right schema version 1 portable path JSON document."),
    json_output: bool = typer.Option(False, "--json", help="Print a versioned JSON result."),
) -> None:
    result = diff_portable_documents(left, right)
    if json_output:
        typer.echo(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
    else:
        lang = apply_language()
        if result.status == "compared" and result.summary is not None:
            ok(
                text(
                    f"可移植路径文档比较完成：{result.left} → {result.right}",
                    f"Portable path document comparison finished: {result.left} -> {result.right}",
                    lang,
                )
            )
            info(
                text(
                    (
                        f"仅左 {result.summary['only_left']}，仅右 {result.summary['only_right']}，"
                        f"相同 {result.summary['unchanged']}，变更 {result.summary['changed']}"
                    ),
                    (
                        f"only_left {result.summary['only_left']}, only_right {result.summary['only_right']}, "
                        f"unchanged {result.summary['unchanged']}, changed {result.summary['changed']}"
                    ),
                    lang,
                )
            )
            table = Table(title=title_text("条目差异", "Entry diff", lang))
            table.add_column(cell_text("ID", "ID", lang))
            table.add_column(cell_text("变化", "Change", lang))
            table.add_column(cell_text("左", "Left", lang))
            table.add_column(cell_text("右", "Right", lang))
            for item in result.entries:
                left_text = ""
                if item.left_root is not None:
                    left_text = item.left_root
                    if item.left_relative:
                        left_text = f"{item.left_root}/{item.left_relative}"
                right_text = ""
                if item.right_root is not None:
                    right_text = item.right_root
                    if item.right_relative:
                        right_text = f"{item.right_root}/{item.right_relative}"
                table.add_row(item.id, item.change, left_text, right_text)
            console.print(table)
        else:
            error(
                text(
                    f"可移植路径文档比较失败：{result.left} / {result.right}",
                    f"Portable path document comparison failed: {result.left} / {result.right}",
                    lang,
                )
            )
            if result.error:
                console.print(Text(result.error, style="red"))

    if result.status != "compared":
        raise typer.Exit(code=1)


@migrate_app.command(
    "plan",
    help="解释可移植路径文档在本机的解读计划 / Describe how a portable path document would be interpreted here.",
)
def migrate_plan_cmd(
    document: Path = typer.Argument(..., help="Schema version 1 portable path JSON document."),
    named_root: list[str] = typer.Option(
        [],
        "--named-root",
        help="Optional resolve binding NAME=ABSOLUTE_PATH (repeatable).",
    ),
    json_output: bool = typer.Option(False, "--json", help="Print a versioned JSON result."),
) -> None:
    bindings: dict[str, Path] = {}
    try:
        for item in named_root:
            name, bound = parse_named_root_binding(item)
            if name in bindings:
                raise ValueError(f"duplicate named root binding: {name}")
            bindings[name] = bound
    except ValueError as exc:
        failed = {
            "schema_version": 1,
            "kind": "pathpilot.migrate_plan",
            "status": "invalid",
            "path": str(document),
            "error": str(exc),
        }
        if json_output:
            typer.echo(json.dumps(failed, indent=2, ensure_ascii=False))
        else:
            lang = apply_language()
            error(text(f"迁移计划失败：{document}", f"Migration plan failed: {document}", lang))
            console.print(Text(str(exc), style="red"))
        raise typer.Exit(code=1)

    result = plan_portable_document(document, named_roots=bindings)
    if json_output:
        typer.echo(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
    else:
        lang = apply_language()
        if result.status == "planned" and result.summary is not None:
            ok(
                text(
                    f"可移植路径解读计划：{result.path}",
                    f"Portable path interpretation plan: {result.path}",
                    lang,
                )
            )
            info(
                text(
                    (
                        f"就绪 {result.summary['ready']}，目标不存在 {result.summary['absent-target']}，"
                        f"存在性未知 {result.summary['unknown-existence']}，"
                        f"需绑定 {result.summary['needs-binding']}，不可用 {result.summary['unavailable']}"
                    ),
                    (
                        f"ready {result.summary['ready']}, absent-target {result.summary['absent-target']}, "
                        f"unknown-existence {result.summary['unknown-existence']}, "
                        f"needs-binding {result.summary['needs-binding']}, unavailable {result.summary['unavailable']}"
                    ),
                    lang,
                )
            )
            table = Table(title=title_text("解读计划", "Interpretation plan", lang))
            table.add_column(cell_text("ID", "ID", lang))
            table.add_column(cell_text("状态", "Status", lang))
            table.add_column(cell_text("结果", "Outcome", lang))
            table.add_column(cell_text("存在", "Exists", lang))
            table.add_column(cell_text("说明", "Note", lang))
            for item in result.items:
                exists = "" if item.exists is None else str(item.exists)
                table.add_row(
                    item.id,
                    item.status,
                    item.outcome,
                    exists,
                    item.note or item.reason or "",
                )
            console.print(table)
        else:
            error(
                text(
                    f"迁移计划失败：{result.path}",
                    f"Migration plan failed: {result.path}",
                    lang,
                )
            )
            if result.error:
                console.print(Text(result.error, style="red"))

    if result.status != "planned":
        raise typer.Exit(code=1)


@migrate_app.command(
    "scan",
    help="扫描允许列表中的已知文件夹 / Scan allowlisted Profile, Downloads, and Documents locations.",
)
def migrate_scan(
    output: Path | None = typer.Option(
        None,
        "--output",
        "-o",
        help="Optional portable path JSON output. Omitted means report only.",
    ),
    overwrite: bool = typer.Option(
        False,
        "--overwrite",
        help="Replace an existing output file. Refused by default.",
    ),
    json_output: bool = typer.Option(False, "--json", help="Print a versioned JSON result."),
) -> None:
    result = scan_allowlisted_locations(output=output, overwrite=overwrite)
    if json_output:
        typer.echo(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
    else:
        lang = apply_language()
        if result.status == "scanned":
            ok(
                text(
                    "已扫描允许列表中的已知文件夹",
                    "Scanned allowlisted known folders",
                    lang,
                )
            )
            table = Table(title=title_text("扫描结果", "Scan result", lang))
            table.add_column(cell_text("ID", "ID", lang))
            table.add_column(cell_text("逻辑根", "Root", lang))
            table.add_column(cell_text("状态", "Status", lang))
            table.add_column(cell_text("存在", "Exists", lang))
            for item in result.items:
                exists = "" if item.exists is None else str(item.exists)
                table.add_row(item.id, item.root, item.status, exists)
            console.print(table)
            if result.wrote_document and result.output is not None:
                info(
                    text(
                        f"已写入可移植路径文档：{result.output}",
                        f"Wrote portable path document: {result.output}",
                        lang,
                    )
                )
        else:
            error(text("扫描失败", "Scan failed", lang))
            if result.error:
                console.print(Text(result.error, style="red"))
    if result.status != "scanned":
        raise typer.Exit(code=1)


@config_app.command("show")
def config_show() -> None:
    banner("PathPilot Config", text("配置文件 settings.json", "Configuration file settings.json"))
    settings = load_settings_file()
    print_json_text(json.dumps(settings, ensure_ascii=False, indent=2))


@config_app.command("set-root")
def config_set_root(path: str) -> None:
    settings = load_settings_file()
    settings.setdefault("base_paths", {})
    settings["base_paths"]["root_dir"] = path
    runtime_paths = build_runtime_paths(settings)
    try:
        sources = resolve_configured_sources(settings, runtime_paths)
        validated = validate_root_directory(runtime_paths["root_dir"], sources)
        for source in sources:
            validate_source_directory(source, runtime_paths)
    except PathPolicyError as exc:
        fail_path_policy(exc)
    settings["base_paths"]["root_dir"] = str(validated).replace("\\", "/")
    save_settings_file(settings)

    ok(text(
        f"已设置 PathPilot 根目录: {settings['base_paths']['root_dir']}",
        f"PathPilot root set: {settings['base_paths']['root_dir']}",
    ))
    warn(message("restart_required"))


@config_app.command("reset-root")
def config_reset_root() -> None:
    settings = load_settings_file()
    settings.setdefault("base_paths", {})
    settings["base_paths"]["root_dir"] = ""
    save_settings_file(settings)

    ok(text("已重置为自动选择根目录。", "Root auto-selection has been restored."))
    warn(message("restart_required"))


@sources_app.command("list")
def sources_list() -> None:
    settings = load_settings_file()
    watch_dirs = settings.get("watch_directories", [])

    banner("PathPilot Sources", text("监听来源目录", "Source directories"))
    if not watch_dirs:
        warn(message("no_sources"))
        return

    path_list(text("当前监听目录", "Configured source directories"), watch_dirs)


@sources_app.command("add")
def sources_add(path: str) -> None:
    settings = load_settings_file()
    watch_dirs = settings.setdefault("watch_directories", [])

    runtime_paths = build_runtime_paths(settings)
    try:
        validate_runtime_layout(settings, runtime_paths)
        validated = validate_source_directory(path, runtime_paths)
    except PathPolicyError as exc:
        fail_path_policy(exc)
    final_path = str(validated).replace("\\", "/")
    existing = {
        str(normalize_path(item.format(**runtime_paths)))
        for item in watch_dirs
    }
    if str(validated) in existing:
        warn(text(f"监听目录已存在: {final_path}", f"Source directory already exists: {final_path}"))
        return

    watch_dirs.append(final_path)
    save_settings_file(settings)

    ok(text(f"已添加监听目录: {final_path}", f"Source directory added: {final_path}"))
    warn(message("watcher_restart_required"))


@sources_app.command("remove")
def sources_remove(path: str) -> None:
    settings = load_settings_file()
    watch_dirs = settings.setdefault("watch_directories", [])

    target = path.replace("\\", "/")
    if target not in watch_dirs:
        error(text(f"未找到监听目录: {target}", f"Source directory not found: {target}"))
        raise typer.Exit(code=1)
        return

    watch_dirs.remove(target)
    save_settings_file(settings)

    ok(text(f"已移除监听目录: {target}", f"Source directory removed: {target}"))
    warn(message("watcher_restart_required"))


def render_installs_table(items: list[dict]) -> None:
    active_lang = get_lang()
    table = Table(
        title=title_text("安装建议", "Install Suggestions", active_lang),
        box=box.SQUARE,
        show_lines=True,
        expand=False,
        border_style="cyan",
    )
    table.add_column("ID", justify="right", style="magenta", width=4)
    table.add_column(cell_text("名称", "Name", active_lang), style="cyan", min_width=14, overflow="fold")
    table.add_column(cell_text("来源", "Source", active_lang), min_width=10)
    table.add_column(cell_text("家族", "Family", active_lang), min_width=12)
    table.add_column(cell_text("模式", "Mode", active_lang), min_width=8)
    table.add_column(cell_text("状态", "Status", active_lang), min_width=8)
    table.add_column(cell_text("目标目录", "Target", active_lang), min_width=42, overflow="fold")

    for item in items:
        mode = item.get("mode", "")
        status = item.get("status", "")

        mode_text = mode
        if mode == "suggest":
            mode_text = f"[blue]{mode}[/blue]"

        status_style = {
            "pending": "yellow",
            "claimed": "yellow",
            "launching": "yellow",
            "launch_unknown": "red",
            "launched": "green",
            "launch_failed": "red",
            "blocked": "red",
            "legacy_unsafe": "red",
            "skipped": "dim",
        }.get(status, "white")

        table.add_row(
            str(item.get("id", "")),
            normalize_display_name(str(item.get("name", ""))),
            str(item.get("source", "")),
            str(item.get("installer_family", item.get("family", ""))),
            mode_text,
            f"[{status_style}]{status_text(status, active_lang)}[/{status_style}]",
            str(item.get("target_dir", item.get("target", ""))),
        )

    console.print(table)


@installs_app.command("list")
def installs_list(
    all_items: bool = typer.Option(False, "--all", help="Show all suggestions, not only pending."),
) -> None:
    items_all = load_install_items_or_exit()
    items = items_all if all_items else [item for item in items_all if item.get("status") == "pending"]

    banner("PathPilot Installs", text("安装建议管理", "Install suggestion management"))

    if not items:
        warn(message("no_suggestions"))
        return

    render_installs_table(items)


@installs_app.command("detail")
def installs_detail(id: int) -> None:
    items = load_install_items_or_exit()
    record = next((x for x in items if int(x["id"]) == int(id)), None)

    if not record:
        error(text(f"未找到安装建议 #{id}", f"Install suggestion #{id} was not found."))
        raise typer.Exit(code=1)

    banner(f"Install Suggestion #{record['id']}", normalize_display_name(record["name"]))

    kv_table(
        title_text("详情", "Details"),
        [
            (cell_text("名称", "Name"), normalize_display_name(record.get("name", ""))),
            (cell_text("来源", "Source"), record.get("source", "")),
            (cell_text("家族", "Family"), record.get("installer_family", record.get("family", ""))),
            (cell_text("模式", "Mode"), record.get("mode", "")),
            (cell_text("状态", "Status"), status_text(record.get("status", ""))),
            (cell_text("安装包", "Installer"), record.get("installer_path", record.get("installer", ""))),
            (cell_text("目标目录", "Target"), record.get("target_dir", record.get("target", ""))),
            (cell_text("命令预览（仅展示）", "Command preview (display only)"), record.get("preview", record.get("legacy_preview", ""))),
            (
                cell_text("旧记录说明", "Legacy note"),
                message("legacy_reason") if record.get("status") == "legacy_unsafe" else "",
            ),
            (cell_text("创建时间", "Created"), record.get("created_at", "")),
            (cell_text("更新时间", "Updated"), record.get("updated_at", "")),
        ],
    )


@installs_app.command("run")
def installs_run(
    id: int,
    target: str | None = typer.Option(None, "--target", help="Use a custom installation target."),
    force: bool = typer.Option(
        False,
        "--force",
        help="Confirm suggest-mode launch; core safety checks remain enforced.",
    ),
) -> None:
    items = load_install_items_or_exit()
    record = next((x for x in items if int(x["id"]) == int(id)), None)

    if not record:
        error(text(f"未找到安装建议 #{id}", f"Install suggestion #{id} was not found."))
        raise typer.Exit(code=1)

    if record.get("status") == "legacy_unsafe" or (
        "command" in record and "executable" not in record
    ):
        error(text(
            "旧版 command-only 安装建议不可信，必须重新生成后才能执行。",
            "Legacy command-only suggestions are unsafe and must be regenerated before execution.",
        ))
        raise typer.Exit(code=1)

    if record.get("status") != "pending":
        warn(text(
            f"安装建议 #{id} 当前状态不是 pending，而是 {record.get('status')}",
            f"Install suggestion #{id} is not pending; status is {record.get('status')}",
        ))
        raise typer.Exit(code=1)

    if record.get("mode") == "suggest" and not force:
        warn(message("suggest_confirmation"))
        info(message("force_safety"))
        raise typer.Exit(code=1)

    try:
        settings = load_settings()
        runtime_paths = settings["runtime_paths"]
        apps_root = runtime_paths["apps_root"]
        installers_root = str(
            Path(runtime_paths["archive_root"]) / "01-Software" / "_IncomingInstallers"
        )
        final_target = validate_install_target(
            target if target is not None else record["target_dir"],
            apps_root,
        )
        preview = rebuild_execution_fields(record, final_target)["preview"]
    except PathPolicyError as exc:
        fail_path_policy(exc)
    except JsonStoreError as exc:
        fail_json_store(exc)
    except (KeyError, TypeError, ValueError) as exc:
        error(text(f"安装建议结构无效: {exc}", f"Invalid install suggestion structure: {exc}"))
        raise typer.Exit(code=1) from exc

    ok(text(
        f"准备启动安装建议 #{record['id']}: {normalize_display_name(record['name'])}",
        f"Preparing to launch suggestion #{record['id']}: {normalize_display_name(record['name'])}",
    ))
    info(text(f"命令预览（仅展示）: {preview}", f"Command preview (display only): {preview}"))

    try:
        result = run_install_record(
            record,
            apps_root=apps_root,
            installers_root=installers_root,
            target_dir=final_target,
        )
    except JsonStoreError as exc:
        fail_json_store(exc)
    if result:
        ok(text(
            f"安装建议 #{id} 的进程已启动；这不代表安装成功。",
            f"The process for suggestion #{id} was launched; this does not mean installation succeeded.",
        ))
    else:
        error(text(
            f"此次请求未确认启动。可用 pathpilot installs detail {id} 查看当前状态。",
            f"Launch was not confirmed for this request. Check the current state with pathpilot installs detail {id}.",
        ))
        raise typer.Exit(code=1)


@installs_app.command("skip")
def installs_skip(id: int) -> None:
    try:
        updated = skip_install_suggestion(id)
    except JsonStoreError as exc:
        fail_json_store(exc)
    if not updated:
        error(text(
            f"安装建议 #{id} 不存在或其当前状态不允许跳过。",
            f"Suggestion #{id} is missing or its current state does not allow skipping.",
        ))
        raise typer.Exit(code=1)

    ok(text(f"安装建议 #{id} 已标记为 skipped。", f"Install suggestion #{id} was marked skipped."))


@installs_app.command("open")
def installs_open(id: int) -> None:
    items = load_install_items_or_exit()
    record = next((x for x in items if int(x["id"]) == int(id)), None)

    if not record:
        error(text(f"未找到安装建议 #{id}", f"Install suggestion #{id} was not found."))
        raise typer.Exit(code=1)

    installer_path = Path(record.get("installer_path", record.get("installer", "")))
    if installer_path.exists():
        os.startfile(str(installer_path.parent))
        ok(text(f"已打开安装包所在目录: {installer_path.parent}", f"Opened installer directory: {installer_path.parent}"))
    else:
        error(text(f"安装包不存在: {installer_path}", f"Installer does not exist: {installer_path}"))
        raise typer.Exit(code=1)


def main() -> None:
    app()


if __name__ == "__main__":
    main()


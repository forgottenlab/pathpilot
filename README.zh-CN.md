<h1 align="center">PathPilot for Windows</h1>

<p align="center">PathPilot 是一个面向 Windows 的下载整理与安全安装建议治理工具。</p>

<div align="center">

🌐 [English](README.md) | [简体中文](README.zh-CN.md)

</div>

<p align="center">
  <a href=".github/workflows/ci.yml"><img src="https://img.shields.io/badge/Python%20CI-3.12%20%7C%203.13-3776ab?style=flat-square&amp;labelColor=555555&amp;logo=python&amp;logoColor=white" alt="Windows CI 中的 Python 3.12 与 3.13"></a>
  <a href="https://github.com/forgottenlab/pathpilot/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/forgottenlab/pathpilot/ci.yml?branch=main&amp;style=flat-square&amp;label=Windows%20CI" alt="Windows CI 工作流状态"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-456e91?style=flat-square&amp;labelColor=555555" alt="MIT 许可证"></a>
</p>

它只监听用户明确配置的来源目录，将已稳定的文件先移入受管 Incoming 目录，再按文档、代码、压缩包、媒体和安装包进行分类。

遇到 `.exe` 或 `.msi` 时，PathPilot 只生成保守、可审查的安装建议。文件名、识别出的安装器家族和命令预览都不能建立信任。0.3.0 仍属于 alpha/prototype，建议先使用不可执行 fixture 验证规则，再评估实际使用方式。

## 🎯 PathPilot 解决什么问题

下载目录很容易混入文档、源码、压缩包、媒体和安装器。PathPilot 提供一条可观察的整理链路：稳定文件先经过 Incoming，再进入受管分类目录；安装器启动则始终受明确的安全边界约束。

它适合希望获得以下能力的 Windows 用户：

- 以一致规则整理新下载的文件；
- 通过可审计的 pending 队列管理安装建议；
- 在 CLI 和可选 GUI 中使用同一套安全检查；
- 在开发和 CI 中完整隔离配置与行为测试。

| 能力 | 当前行为 |
|---|---|
| 文件整理 | 稳定文件先进入 Incoming，再进行最终分类 |
| 安装器处理 | `.exe` 和 `.msi` 进入 `_IncomingInstallers` 并生成建议 |
| 命令执行 | 完成路径约束校验后，以结构化 argv 和 `shell=False` 启动 |
| 状态持久化 | JSON 原子写入，并使用有限超时的进程间锁 |
| 诊断与测试 | `doctor` 只读；`test` 使用完全隔离的临时状态 |

## 📋 环境要求

- Windows 11
- Python 3.12 或 3.13
- 普通安装推荐使用 `pipx`

PathPilot 当前以 Windows 为主，不承诺 Linux 或 macOS 上具有一致的 watcher 行为。

## 📦 安装

PathPilot 通过本 GitHub 仓库分发。PyPI 上的同名项目 `pathpilot` 是另一个产品（[zteinck/pathpilot](https://github.com/zteinck/pathpilot)），与 ForgottenLab PathPilot 无关。不要使用 `pip install pathpilot` 或 `pip install pathpilot==0.3.0` 安装本项目。

### 发布版本（固定标签）

从 `v0.3.0` 标签安装固定发布版。CLI-only 不会安装 PySide6：

```powershell
python -m pip install --user pipx
python -m pipx install git+https://github.com/forgottenlab/pathpilot.git@v0.3.0
```

需要运行 `pathpilot ui` 时，请安装 GUI extra：

```powershell
python -m pipx install "pathpilot[gui] @ git+https://github.com/forgottenlab/pathpilot.git@v0.3.0"
```

### 开发安装

未发布的 `main` 尖端或本地开发请使用未固定标签的 Git 地址或本地 checkout（不是发布钉扎）：

```powershell
python -m pipx install git+https://github.com/forgottenlab/pathpilot.git
python -m pipx install "pathpilot[gui] @ git+https://github.com/forgottenlab/pathpilot.git"
python -m pipx install .
python -m pipx install ".[gui]"
```

安装脚本默认安装 CLI 与 GUI；使用 `-CliOnly` 可只安装核心 CLI：

```powershell
.\scripts\install.ps1
.\scripts\install.ps1 -CliOnly
.\scripts\update.ps1
.\scripts\uninstall.ps1
```

卸载脚本默认只移除 pipx 程序。只有显式传入 `-RemoveUserConfig` 并确认后，才会删除 PathPilot 用户状态；受管 Downloads 和 Apps 目录不会被卸载脚本删除。

## 🚀 首次运行

自动发现受管根目录和来源，也可分别指定路径。

```powershell
pathpilot setup plan
pathpilot setup plan --json
pathpilot setup plan --root 'D:\PathPilot' --source 'C:\Users\Alice\Downloads' --json
```

路径优先级依次为显式参数、已保存配置和自动发现。未保存根目录时，PathPilot 按可用空间从大到小尝试可访问的非系统固定卷，最后尝试用户配置文件目录下的 `PathPilot`。默认来源是 Windows 当前的 Downloads Known Folder，包括已重定向的路径。查询失败或配置了多个外部来源时，可用 `--source` 指定一个来源。

预览读取配置快照并检查选定路径。预览期间不会创建文件或目录，损坏的配置也会原样保留。拟创建和复用的目录都需在应用时复核。JSON 版本 1 包含目录动作、阻断原因及选定路径的来源和依据。发生阻断时退出码为 1。

### 可移植路径基础

PathPilot 可以把选定路径记录成带版本的可移植文档：只保存允许列表中的逻辑根
和相对路径段，再在另一台机器上解析。不会展开 shell 变量，也不会全局改写用户名。

schema version 1 支持的根：

- `UserProfile`
- `KnownFolder:Downloads`、`KnownFolder:Documents`、`KnownFolder:Profile`
- `NamedRoot:NAME`（例如用户声明的 `SDK_ROOT`）

相对路径使用 `/`，拒绝 `..`，也不会自动展开 `%VAR%` 或 `$HOME`。Windows
Known Folder 通过系统 API 查询；查询失败会保持失败，而不是回退到
`HOME\Downloads`。可先导出可移植路径文档，再校验、比较或生成本机解读计划。其中 export 只会写入你显式指定的输出文件；scan 报告允许列表中的位置，只有指定 `--output` 时才写文件；validate / diff / plan 不写 PATH、注册表或 PathPilot 状态：

```powershell
pathpilot migrate export C:\Users\Example\Downloads --output .\portable-paths.json
pathpilot migrate export E:\SDKs\llvm --output .\portable-paths.json --named-root SDK_ROOT=E:\SDKs
pathpilot migrate validate .\portable-paths.json
pathpilot migrate validate .\portable-paths.json --json
pathpilot migrate validate .\portable-paths.json --resolve --json
pathpilot migrate diff .\old-paths.json .\new-paths.json
pathpilot migrate diff .\old-paths.json .\new-paths.json --json
pathpilot migrate plan .\portable-paths.json
pathpilot migrate plan .\portable-paths.json --named-root SDK_ROOT=E:\SDKs --json
pathpilot migrate scan
pathpilot migrate scan --json
pathpilot migrate scan --output .\scanned-paths.json
```

`migrate export` 只写入显式的 `--output` 文件；默认拒绝覆盖已存在文件，除非加上 `--overwrite`。
文档只保存白名单逻辑根和相对路径段，不会导出环境变量值、令牌或秘密。
未知 schema 版本、未知字段、含 `..` 的相对路径以及不可读输入都会失败并返回退出码 1。
可选 `--resolve` 只报告本机上的库解析状态；是否存在由库返回，validate 不写文件、PATH 或注册表。
`migrate diff` 按条目 id 比较两份文档且不写入状态。`migrate plan` 说明文档在本机将如何被解读（ready / absent-target / unknown-existence / needs-binding / unavailable），不执行变更。`migrate scan` 报告允许列表中的 Profile、Downloads 和 Documents，并把它们记成可移植逻辑根。它不递归这些目录，不做已安装软件清单，也不读取凭据。默认只打印报告；`--output` 写入可移植路径文档，默认拒绝覆盖已有文件，除非加上 `--overwrite`。apply 仍属后续工作。
`resolved` 只表示逻辑根可用且相对路径已拼接；目标是否存在由单独字段报告。

可继续查看当前配置和命令入口。

```powershell
pathpilot status
pathpilot doctor
pathpilot test
pathpilot commands
```

- `doctor` 执行只读诊断，不创建或重写配置。
- `test` 使用临时 `PATHPILOT_HOME` 和临时受管根目录执行隔离行为测试。
- `watch` 持续监听已配置的来源目录，直到用户主动停止。
- `ui` 启动可选 GUI。CLI-only 环境中会返回非零退出码，给出清晰的 `pathpilot[gui]` 提示，并且不显示 Python traceback。

启动 watcher 前，先确认当前根目录和来源目录：

```powershell
pathpilot config show
pathpilot sources list
pathpilot watch
```

## 🧭 命令参考

| 命令 | 作用 |
|---|---|
| `pathpilot` | 显示命令指引 |
| `pathpilot guide` | 显示详细命令指引 |
| `pathpilot commands` | 显示同一份受维护的命令指引 |
| `pathpilot setup plan` | 预览受管目录布局，可加 `--root`、`--source` 和 `--json` |
| `pathpilot migrate scan` | 报告允许列表中的 Profile、Downloads 和 Documents；可选 `--output`、`--overwrite`、`--json` |
| `pathpilot migrate export <path>... --output <file>` | 将绝对路径编码为可移植路径 JSON；可选 `--overwrite`、`--named-root`、`--json` |
| `pathpilot migrate diff <left> <right>` | 按条目 id 比较两份可移植路径 JSON；可选 `--json` |
| `pathpilot migrate plan <document>` | 说明可移植路径文档在本机的解读计划；可选 `--named-root`、`--json` |
| `pathpilot migrate validate <document>` | 校验可移植路径 JSON 文档；可选 `--json` 与 `--resolve` |
| `pathpilot doctor` | 执行只读诊断 |
| `pathpilot test` | 执行隔离行为测试 |
| `pathpilot status` | 显示当前配置和队列状态 |
| `pathpilot watch` | 持续监听已配置的来源目录 |
| `pathpilot ui` | 启动可选 GUI |
| `pathpilot version`、`pathpilot -v`、`pathpilot --version` | 显示版本 |
| `pathpilot config show` | 显示配置 |
| `pathpilot config set-root <path>` | 设置受管根目录 |
| `pathpilot config reset-root` | 恢复自动选择根目录 |
| `pathpilot sources list` | 列出来源目录 |
| `pathpilot sources add <path>` | 添加来源目录 |
| `pathpilot sources remove <path>` | 移除来源目录 |
| `pathpilot installs list [--all]` | 列出安装建议 |
| `pathpilot installs detail <id>` | 显示建议详情 |
| `pathpilot installs run <id> --force` | 明确确认启动符合条件的安装器 |
| `pathpilot installs skip <id>` | 跳过 pending 建议 |
| `pathpilot installs open <id>` | 打开安装器所在目录 |

非法输入和安全拒绝会返回非零退出码。`--force` 只确认启动意图，不能绕过 installer containment、Apps target containment、legacy 记录拒绝或结构化参数校验。

## 🌐 CLI 语言

PathPilot 自行维护的 CLI 输出支持中文 `zh`、英文 `en` 和先中文后英文的双语 `bi` 模式：

```powershell
pathpilot --lang zh status
pathpilot --lang en doctor
pathpilot --lang bi installs list --all
```

Typer 自动生成的部分框架 help 文本可能仍为英文。

## 🗂 状态目录与 PATHPILOT_HOME

默认用户状态位于：

```text
~/.pathpilot/
├─ config/
│  ├─ settings.json
│  ├─ rules.json
│  └─ installer_rules.json
└─ data/
   ├─ pending_installs.json
   └─ logs/pathpilot.log
```

设置 `PATHPILOT_HOME` 后，配置、数据、日志、pending 队列和默认运行时路径都会被隔离。相关路径在运行时动态解析，不会在模块 import 时永久缓存真实用户目录。

开发和测试必须使用临时值：

```powershell
$env:PATHPILOT_HOME = Join-Path $env:TEMP "pathpilot-dev"
pathpilot doctor
```

## 🛡 安装器安全模型

PathPilot 将分类结果视为建议，而不是信任判断：

- 所有安装建议默认都是 `mode=suggest`、`status=pending`；
- 文件名和 installer family 只影响推荐，不建立信任；
- `preview` 只用于展示，绝不会作为 shell 命令执行；
- 只有 command 字符串的 `legacy_unsafe` 旧记录不可执行；
- 安装器必须位于受管 `_IncomingInstallers` 内；
- 目标目录必须位于受管 `Apps` 内；
- `--force` 不能绕过任何路径约束或记录校验；
- PathPilot 当前不提供 Authenticode publisher/signature 信任判断；
- PathPilot 当前不跟踪安装是否完成。

| 状态 | 含义 |
|---|---|
| `pending` | 等待用户明确操作 |
| `claimed` | 一个调用方已领取该记录，尚未进入进程创建阶段 |
| `launching` | 即将创建进程或正在记录结果。此时若中断，进程可能已经启动 |
| `launch_unknown` | 调用方无法确定进程是否已启动 |
| `skipped` | 用户已跳过 |
| `blocked` | 被安全检查拒绝 |
| `launch_failed` | 进程未能启动 |
| `launched` | 只表示进程已经启动，不表示 installed、completed 或 success |
| `legacy_unsafe` | 旧式 command-only 记录，始终不可执行 |

只有 `pending` 记录可以领取。领取后若发生中断，记录保留在队列中，PathPilot 不会自动重试启动。可运行 `pathpilot installs detail <id>` 查看已记录的状态。

有关私下报告漏洞的方式和完整安全边界，请参阅 [SECURITY.md](SECURITY.md)。

## 🧪 开发、测试与 CI

请使用专用 venv 或 Conda 环境，并通过 extra 安装开发和 GUI 依赖：

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[all]"
$env:QT_QPA_PLATFORM = "offscreen"
$env:PATHPILOT_HOME = Join-Path $env:TEMP "pathpilot-dev"
python -m pytest -q -p no:cacheprovider
python -m build
.\scripts\full_check.ps1
```

Windows CI 在 Python 3.12 和 3.13 上运行核心测试，检查 PowerShell 语法，构建 wheel 与 sdist，验证全新的 CLI-only wheel，并单独执行一次 GUI extra offscreen smoke。所有测试都使用临时状态和不可执行 fixture，不会运行真实安装器。

发行物检查要求同时包含 `README.md` 和 `README.zh-CN.md`，并排除 `.ai`、tests、运行时 data、日志、备份和用户配置。

## 🗺 路线图

后续版本可以改进 watcher 重试、跨磁盘行为和 GUI 交互覆盖。Authenticode 判断与安装完成跟踪不属于当前 0.3.0 边界，也不能描述为已经实现。

## ⚠️ 原型限制

- 当前以 Windows 为主，不承诺 Linux 或 macOS watcher 行为一致。
- 跨磁盘移动和所有交互式 GUI 路径尚未实现完整自动化覆盖。
- 不提供 Authenticode 信任判断。
- 不提供安装完成状态跟踪。
- 文件被分类、生成建议或标记为 `launched`，都不能证明安装器安全或安装成功。
- `migrate scan` / `migrate export` 的 JSON 结果里，`overwritten` 反映写入前的存在性采样与覆盖授权，不能保证并发写入下一定替换了原文件内容。

## 📚 项目规范

- [CONTRIBUTING.md](CONTRIBUTING.md) 说明开发流程和 PR 门禁。
- [SECURITY.md](SECURITY.md) 说明漏洞私下报告方式与安全边界。
- [CHANGELOG.md](CHANGELOG.md) 记录版本变化。

## 📄 许可证

PathPilot 采用 [MIT License](LICENSE)。

Copyright (c) 2026 forgottenlab.

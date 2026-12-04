<p align="center">
  <img src="plugin/assets/logo.svg" width="96" height="96" alt="antigravity-codex-delegate logo" />
</p>

# antigravity-codex-delegate

<p align="center">
  <a href="README.md">English</a> | <strong>简体中文</strong>
</p>

**面向 Google Antigravity 的 Gemini × OpenAI Codex CLI 混合编排插件（v0.1.0）**

`antigravity-codex-delegate` 由 **Antigravity (Gemini)** 担任主控架构师与总协调者（Lead Orchestrator），按任务复杂度与读写边界自动调度本地 **OpenAI Codex CLI**（`codex-worker` / `codex-reviewer`）与原生 **Gemini 子代理**（`flash_lite` / `flash` / `pro` / `research` / `browser`）。通过动态 Preset 路由、Worktree 写入隔离、5 层上下文共享以及限定范围的跨模型互审闭环，在保证工程质量的同时显著降低高阶推理 Token 消耗。

---

## 1. 架构概览

```text
User ──▶ Antigravity Gemini (Lead Orchestrator: 需求对齐 / 架构设计 / 路由调度 / 合并验收)
           ├──▶ invoke_subagent("codex-worker")    ──▶ codex_runner.py execute / resume / fork (--worktree)
           ├──▶ invoke_subagent("codex-reviewer")  ──▶ codex_runner.py review (-s read-only, P0-P3)
           └──▶ Antigravity 原生子代理 / run_workflow (research / browser / flash_lite / flash / pro)
```

核心分工：
- **Gemini（主控编排者）**：掌控需求澄清、技术方案对齐、任务分包、并行调度、跨模块整合与最终验收。
- **`codex-worker`（受限写入执行代理）**：在 `workspace-write` 沙箱或独立 Git Worktree（`--worktree`）中执行有明确边界的实现、重构与 Bug 修复任务，输出结构化 JSON 执行报告。
- **`codex-reviewer`（严格只读审查代理）**：强制 `-s read-only` 运行设计审计、代码审查与红队对抗审查（`--adversarial`），仅在限定范围内扫描并输出 `P0`–`P3` 分级报告。
- **`codex_runner.py`**：零第三方依赖的纯 Python 标准库运行器，统一封装 `doctor`、`list-models`、`execute`、`review`、`resume`、`fork` 与 `cleanup-worktree`。

---

## 2. 跨平台安装方式（Linux / macOS / Windows）

前置条件：
1. **Python 3.10+**（纯标准库运行，无需额外 `pip` 安装依赖）
2. **Git**（使用 `--worktree` 隔离时必需）
3. **OpenAI Codex CLI**（如尚未安装，可执行 `npm install -g @openai/codex` 并完成登录）

提供三种安装方式，按需任选其一：

### 方式一：全平台一键远程安装（推荐，无需手动下载或 Clone）

自动从 GitHub Releases 下载最新版本（校验 `SHA256SUMS.txt`；若尚未发布 Release 则自动回退到 `main` 分支归档），原子化替换安装，并在结束时**自动运行零 Token 消费的本地自检面板与 Preset 解析汇报**：

#### macOS / Linux (`curl`)

```bash
# 全局安装（~/.gemini/config/plugins/antigravity-codex-delegate）并输出 0 Token 自检报告
curl -fsSL https://raw.githubusercontent.com/Plexora-Systems-Inc/antigravity-codex-delegate/main/scripts/install.sh | bash

# 安装到指定项目工作区或指定 Release 版本
curl -fsSL https://raw.githubusercontent.com/Plexora-Systems-Inc/antigravity-codex-delegate/main/scripts/install.sh | bash -s -- --workspace /path/to/your/project --version v0.1.0
```

#### Windows PowerShell (`irm | iex`)

```powershell
# 全局安装（$HOME\.gemini\config\plugins\antigravity-codex-delegate）并输出 0 Token 自检报告
irm https://raw.githubusercontent.com/Plexora-Systems-Inc/antigravity-codex-delegate/main/scripts/install.ps1 | iex

# 安装到指定项目工作区或指定 Release 版本
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/Plexora-Systems-Inc/antigravity-codex-delegate/main/scripts/install.ps1))) -Workspace C:\path\to\your\project -Version v0.1.0
```

> 传入 `--no-check`（Windows 为 `-NoCheck`）可跳过安装后自检；传入 `--dry-run`（`-DryRun`）可仅预览步骤而不下载或修改磁盘。

### 方式二：从本地仓库安装（Antigravity CLI 或本地安装脚本）

在仓库根目录执行：

```bash
# 通过 Antigravity CLI 安装
agy plugin install ./plugin

# 或使用本地安装脚本（支持 --dry-run / --workspace / --no-check / --uninstall）
./scripts/install.sh
```

```powershell
# Windows 本地安装脚本（兼容系统自带 powershell 与 pwsh）
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\install.ps1
```

### 方式三：手动下载 GitHub Release 压缩包安装

从 [Releases](../../releases) 下载 `antigravity-codex-delegate-v<version>.zip` 与 `SHA256SUMS.txt`，校验 SHA-256 后解压至插件目录：

- **全局安装路径**：
  - Linux / macOS：`~/.gemini/config/plugins/antigravity-codex-delegate`
  - Windows：`%USERPROFILE%\.gemini\config\plugins\antigravity-codex-delegate`
- **工作区级安装路径**：`<workspace>/.agents/plugins/antigravity-codex-delegate`

### 手动零 Token 自检命令

#### macOS / Linux（`python3`）

```bash
python3 ~/.gemini/config/plugins/antigravity-codex-delegate/skills/antigravity-codex-delegate/scripts/codex_runner.py doctor --json
```

#### Windows PowerShell（`python` 或 `py -3`）

```powershell
python "$HOME\.gemini\config\plugins\antigravity-codex-delegate\skills\antigravity-codex-delegate\scripts\codex_runner.py" doctor --json
```

---

## 3. 核心机制与编排策略

### 3.1 动态 Preset 模型路由（零硬编码模型名）

`codex_runner.py` 不在源码中硬编码具体 Codex 模型名，而是在运行时读取 `~/.codex/models_cache.json`（自动过滤隐藏/即将退役模型），按 `--preset` 动态解析当前可用最优模型：

| Preset | 解析目标 | 默认 `--effort` | 典型适用场景 |
| :--- | :--- | :--- | :--- |
| `fast` | 轻量级活跃模型 | `medium` | 轻度编码、小型重构与单元测试（纯样板/Schema/文档直接交由 Gemini `flash_lite`/`flash`） |
| `standard`（默认） | 主力编码模型 | `high` | 常规模块开发、缺陷修复与标准只读代码审查 |
| `deep` | 旗舰复杂编码模型 | `high`（极端场景可加 `--effort xhigh`） | 复杂架构设计、并发锁/安全边界实现、红队审计及高难返工升级 |

> 如审查打回或测试连续失败，主控在 `resume` 返工前会重新评估根因并动态升级 `--preset` 或 `--effort`，而非以同一低配档位盲目重试。

### 3.2 扁平并行 vs. `--allow-codex-subagents`

- **默认开启扁平并行**：Gemini 主控可同时启动多个平行的 `codex-worker --worktree` 实例分别处理互不重叠的子模块；每个写者在各自独立的 Git Worktree 中工作，绝不允许两个写者并发修改同一工作目录。
- **默认禁用 Codex 内部嵌套子代理**：`codex_runner.py` 默认强制注入 `-c features.multi_agent=false -c features.multi_agent_v2=false`，避免“Gemini 多代理 × Codex 多代理”双层嵌套引发不可控 Token 消耗。仅在面对超大规模子系统且**经过用户明确授权**后，才可显式传入 `--allow-codex-subagents` 开启 `features.multi_agent_v2=true`。

### 3.3 限定范围只读审查（Scoped Review）与 2 轮收敛闸门

- `codex-reviewer` 必须通过 `--base <branch>`、`--uncommitted` 或 `--prompt` 中明确列出的文件路径（及行号范围）限定审查范围，禁止对全仓进行无边界盲扫。
- 审查结果按 `P0`–`P3` 分级并给出 `approve` / `request_changes` / `blocked` 结论：
  - 仅 **`P0` / `P1`** 问题触发强制返工（固定通过原写者的 `resume` 会话修复）；
  - 最多允许 **2 轮跨模型返工闭环**，超出后由主控依据设计契约与自动化测试结果裁决或升级交由用户决策。

### 3.4 5 层跨代理上下文共享

1. **精简根目录 `AGENTS.md`（<= 100 行）**：仅沉淀仓库结构、规范与构建/测试入口。
2. **单写者热交接状态 `.agents/state.md`（<= 60 行）**：仅由主控维护当前里程碑、接口契约与已变更文件。
3. **限定范围任务包（Scoped Task Packets）**：明确目标文件列表与验收命令，避免子代理全仓漫游读盘。
4. **固定会话复用（Warm Prefix Cache）**：Codex 侧通过 `resume`、Gemini 侧通过 `send_message` 延续既有会话。
5. **仅返回结构化摘要（Summary-only Returns）**：完整 JSONL 事件流与冗长日志留在临时文件中，仅向主控回传 Schema JSON 与关键摘要。

---

## 4. 本地可视化演示与测试指南

可视化演示脚本 `visual_demo.py`（搭配 `sample-app/` 沙盒示例项目）**已直接内置在可安装插件包中**（`skills/antigravity-codex-delegate/scripts/visual_demo.py`），同时在仓库根目录提供 `demo/visual_demo.py` 入口。即使通过一键脚本安装、未 clone 完整仓库，也可在**零 Token 的离线 Mock 模式**或**真实调用本地 Codex CLI 的 Live 模式**下体验完整编排与互审流程。

### 4.1 在 `agy` CLI 终端中运行

#### macOS / Linux（`python3`）

```bash
# 从全局已安装插件目录直接运行（无需 clone 仓库）
python3 ~/.gemini/config/plugins/antigravity-codex-delegate/skills/antigravity-codex-delegate/scripts/visual_demo.py --mock

# 或在仓库根目录运行：
# 1. 离线 Mock 模式：终端彩色展示环境体检、Preset 路由表、并行 Worktree 与互审全流程
python3 demo/visual_demo.py --mock

# 2. Live 模式：真实调用本地 Codex CLI 在沙盒项目上执行一轮端到端协同演示
python3 demo/visual_demo.py --live
```

#### Windows PowerShell（`python` 或 `py -3`）

```powershell
# 从全局已安装插件目录直接运行（无需 clone 仓库）
python "$HOME\.gemini\config\plugins\antigravity-codex-delegate\skills\antigravity-codex-delegate\scripts\visual_demo.py" --mock

# 或在仓库根目录运行：
# 1. 离线 Mock 模式
python demo\visual_demo.py --mock

# 2. Live 模式
python demo\visual_demo.py --live
```

### 4.2 在 Antigravity Desktop App 中查看可视化报告

`visual_demo.py` 支持直接导出可在浏览器/侧栏打开的 **HTML 交互式仪表板** 与适合作为 **Antigravity Artifact** 展示的 **Markdown + Mermaid 报告**：

```bash
# macOS / Linux
python3 demo/visual_demo.py --mock \
  --html-report demo/reports/demo_report.html \
  --markdown-report demo/reports/demo_report.md
```

```powershell
# Windows PowerShell
python demo\visual_demo.py --mock `
  --html-report demo\reports\demo_report.html `
  --markdown-report demo\reports\demo_report.md
```

- **HTML 仪表板（`--html-report`）**：生成独立的交互式 HTML 报告，在浏览器或 Antigravity 预览窗格中直观查看环境状态、Preset 解析映射、并行任务时间线与 P0–P3 审查结果。
- **Markdown / Mermaid Artifact（`--markdown-report`）**：生成包含 Mermaid 流程图与结构化表格的 Markdown 报告，可直接作为 Antigravity 对话 Artifact 审阅。
- **Starter Prompt Chip 一键触发**：安装插件后，Antigravity Desktop App 的起始建议提示（`suggestedPrompts`）会自动包含：
  - *“运行本插件的本地可视化体检与演示，并用图表汇报动态预设和互审流程”*
  点击该提示芯片即可让 Agent 自动运行可视化体检并生成图表汇报。

---

## 5. CI/CD 自动化工作流

本仓库在 `.github/workflows/` 下配置了两套 GitHub Actions 工作流：

- **[`ci.yml`](.github/workflows/ci.yml)**（含 `concurrency` 并发取消）：
  - **`test-fast`**（每次 `push` 到 `main` 或 `pull_request` 时运行，覆盖 `ubuntu-latest` Python `3.10` / `3.13` 与 `windows-latest` Python `3.13`）：
    - `python -m unittest discover -s tests -v`
    - `python -m unittest discover -s demo/sample-app -v`
    - `python scripts/check_release.py`（发布规范与清单校验）
    - `python demo/visual_demo.py --mock --no-color --html-report demo_report.html --markdown-report demo_report.md`
    - 端到端安装脚本 `--dry-run`、管道远程 `--dry-run` 与临时工作区安装/升级/卸载验证（Unix 使用 `scripts/install.sh`；Windows 使用 `scripts/install.ps1`）
  - **`test-macos-offpeak`**（`macos-15` Python `3.13`，通过每日错峰 `schedule` 定时与手动 `workflow_dispatch` 触发，避免 PR 被 macOS 队列阻塞）
- **[`release.yml`](.github/workflows/release.yml)**（推送 `v*` 标签时触发）：
  - 校验 SemVer 标签格式，并在只读 `validate` 作业中执行单元测试与 `python scripts/check_release.py --tag "$TAG_NAME"`
  - 将纯净 `plugin/` 打包为 `dist/antigravity-codex-delegate-<tag>.zip`（保留脚本可执行权限位）并生成 `dist/SHA256SUMS.txt`
  - 在独立的 `publish` 作业中通过 `softprops/action-gh-release@v2` 自动发布 GitHub Release

---

## 6. 许可证

本项目基于 [Apache License 2.0](LICENSE)（`Apache-2.0`）开源。更多插件内部命令参数与任务包模板说明，请参阅 [plugin/README.md](plugin/README.md)。

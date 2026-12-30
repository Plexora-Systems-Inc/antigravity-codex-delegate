<p align="center">
  <img src="plugin/assets/logo.svg" width="96" height="96" alt="antigravity-codex-delegate logo" />
</p>

# antigravity-codex-delegate

<p align="center">
  <a href="README.md">English</a> | <strong>简体中文</strong>
</p>

**面向 Google Antigravity 的三池混合多模型编排插件（Gemini × 内置 Claude/GPT × 本地 Codex CLI，v0.3.0）**

`antigravity-codex-delegate` 默认启用**三池独立额度协同路由**：由 **Antigravity 主控**（默认 Gemini；当 Gemini 额度触及红线时静默无损切换至内置 Claude Opus / 旗舰 3P 模型）统筹全局，结合原生 **Gemini 子代理**（`flash_lite`/`flash`/`pro`/`research`/`browser`）、**Antigravity 内置 Claude 与 GPT 模型**（通过原生 `swarm` 调度，内置 Claude 强制最低 `medium` 推理强度）以及本地 **OpenAI Codex CLI**（`codex-worker` / `codex-reviewer`）。通过 0 Token 配额体检、Worktree 隔离与 5 层共享上下文契约，实现更低限额碰撞风险与稳定工程质量。

---

## 1. 架构概览

```text
User ──▶ Antigravity 主控（默认 Gemini；红区通过 swarm(action="model") 静默热切 Opus / 旗舰 3P）
           ├──▶ invoke_subagent("codex-worker")   ──▶ codex_runner.py execute / resume / fork (--worktree)
           ├──▶ invoke_subagent("codex-reviewer") ──▶ codex_runner.py review (-s read-only, P0-P3)
           ├──▶ 原生 swarm（内置 3P 额度池）       ──▶ Claude Sonnet/Opus（最低 medium，禁用 Low）& 内置 GPT
           └──▶ 原生 Gemini 子代理 / run_workflow  ──▶ research / browser / flash_lite / flash / pro
```

核心分工：
- **主控与 0 Token 配额路由（`quota_router.py`）**：零成本探测 `agy usage --json` 与 `agy models`，动态评估 Gemini 池与 3P（Claude/GPT）池水位，**严格过滤所有 `*-low` Claude 模型**，并在 Gemini 红区（`5h <= 10%` 或 `weekly <= 10%`）时同步 `.agents/state.md` 并静默切换主控。
- **`codex-worker` / `codex-reviewer` 与 `codex_runner.py`**：纯标准库驱动本地 Codex CLI 完成隔离 Git Worktree 实现、动态 Preset 解析及严格只读（`-s read-only`）红队审查。
- **内置 Claude/GPT 协同（原生 `swarm`）**：利用与 Gemini 分离的 3P 额度池承担架构二审、复杂语义重构或主控接管，同时共享同一套 5 层上下文规范。

---

## 2. 环境准备与依赖安装（Linux / macOS / Windows）

本插件**完全基于 Python 标准库，无需安装任何第三方 `pip` 依赖**。安装插件前，请先确保本地已准备好以下基础环境：

### 2.1 所需依赖一览

| 依赖项 | 版本 / 要求 | 作用说明 |
| :--- | :--- | :--- |
| **Google Antigravity App 与 `agy` CLI** | 桌面端已登录 + `agy` 在 `PATH` 中 | 运行宿主 IDE、原生 `swarm` / 子代理，并通过 `agy usage` / `agy models` 实现 0 Token 配额路由 |
| **Python** | **3.10+** | 运行 `codex_runner.py`、`quota_router.py`、`telemetry.py` 与 `dashboard_server.py` MCP 看板 |
| **Git** | **2.30+** | 使用 `--worktree` 并行写隔离及 `--base` / `--uncommitted` 范围审查时必需 |
| **OpenAI Codex CLI** | `@openai/codex`（已登录） | 在本地执行 `codex-worker` / `codex-reviewer` 任务（支持 ChatGPT 账号或 API Key 登录） |

<details>
<summary><strong>展开查看 Linux / macOS / Windows 各平台安装与登录命令</strong></summary>

#### 1. Google Antigravity 桌面端与 `agy` CLI
- **安装与登录**：下载并安装对应系统的 **Google Antigravity Desktop App**，在客户端内登录你的 Google 账号。
- **启用并验证 `agy` CLI**：在 Antigravity 设置或命令面板中确保 `agy` CLI 已加入 `PATH`（Linux/macOS 通常位于 `~/.local/bin/agy`），然后在终端验证：
  ```bash
  agy --version
  agy usage --json
  ```
  *（若 `PATH` 中暂未配置 `agy`，插件仍可正常调用 Codex 与 Gemini 子代理，仅 0 Token 配额探测会优雅降级。）*

#### 2. Python 3.10+
- **Linux（Debian/Ubuntu）**：`sudo apt update && sudo apt install -y python3`
- **macOS（Homebrew）**：`brew install python@3.12`
- **Windows（winget）**：`winget install -e --id Python.Python.3.12` *（使用官方安装包时请勾选 `Add python.exe to PATH`）*
- **验证**：Linux/macOS 运行 `python3 --version`；Windows 运行 `python --version` 或 `py -3 --version`。

#### 3. Git
- **Linux（Debian/Ubuntu）**：`sudo apt update && sudo apt install -y git`
- **macOS**：`xcode-select --install`（或 `brew install git`）
- **Windows（winget）**：`winget install -e --id Git.Git`
- **验证**：`git --version`

#### 4. OpenAI Codex CLI 安装与登录
- **安装**（需 Node.js 18+ / `npm`）：
  - **Linux / macOS / Windows**：
    ```bash
    npm install -g @openai/codex
    ```
  - **macOS（Homebrew 可选方式）**：`brew install --cask codex`
- **登录 Codex**：
  - **ChatGPT 账号登录（OAuth，推荐）**：
    ```bash
    codex login
    ```
    按终端提示在浏览器中完成授权登录。
  - **API Key 登录（无头环境 / CI）**：
    ```bash
    printenv OPENAI_API_KEY | codex login --with-api-key
    ```
- **验证登录态与模型缓存**：
  ```bash
  codex login status
  ```
  首次使用或登录后，系统会自动生成 `~/.codex/models_cache.json`，供插件动态解析 `fast` / `standard` / `deep` 预设。

</details>

---

## 3. 跨平台插件安装（Linux / macOS / Windows）

提供三种安装方式，按需任选其一（安装脚本会在结束时自动执行 **0 Token 本地自检**，若缺少 `git`、`codex` 或 `agy` 会直接给出警告与安装提示）：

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

## 4. 核心机制与编排策略

### 4.1 动态 Preset 模型路由（零硬编码模型名）

`codex_runner.py` 不在源码中硬编码具体 Codex 模型名，而是在运行时读取 `~/.codex/models_cache.json`（自动过滤隐藏/即将退役模型），按 `--preset` 动态解析当前可用最优模型：

| Preset | 解析目标 | 默认 `--effort` | 典型适用场景 |
| :--- | :--- | :--- | :--- |
| `fast` | 轻量级活跃模型 | `medium` | 轻度编码、小型重构与单元测试（纯样板/Schema/文档直接交由 Gemini `flash_lite`/`flash`） |
| `standard`（默认） | 主力编码模型 | `high` | 常规模块开发、缺陷修复与标准只读代码审查 |
| `deep` | 旗舰复杂编码模型 | `high`（极端场景可加 `--effort xhigh`） | 复杂架构设计、并发锁/安全边界实现、红队审计及高难返工升级 |

> 如审查打回或测试连续失败，主控在 `resume` 返工前会重新评估根因并动态升级 `--preset` 或 `--effort`，而非以同一低配档位盲目重试。

### 4.2 扁平并行 vs. `--allow-codex-subagents`

- **默认开启扁平并行**：Gemini 主控可同时启动多个平行的 `codex-worker --worktree` 实例分别处理互不重叠的子模块；每个写者在各自独立的 Git Worktree 中工作，绝不允许两个写者并发修改同一工作目录。
- **默认禁用 Codex 内部嵌套子代理**：`codex_runner.py` 默认强制注入 `-c features.multi_agent=false -c features.multi_agent_v2=false`，避免“Gemini 多代理 × Codex 多代理”双层嵌套引发不可控 Token 消耗。仅在面对超大规模子系统且**经过用户明确授权**后，才可显式传入 `--allow-codex-subagents` 开启 `features.multi_agent_v2=true`。

### 4.3 限定范围只读审查（Scoped Review）与 2 轮收敛闸门

- `codex-reviewer` 必须通过 `--base <branch>`、`--uncommitted` 或 `--prompt` 中明确列出的文件路径（及行号范围）限定审查范围，禁止对全仓进行无边界盲扫。
- 审查结果按 `P0`–`P3` 分级并给出 `approve` / `request_changes` / `blocked` 结论：
  - 仅 **`P0` / `P1`** 问题触发强制返工（固定通过原写者的 `resume` 会话修复）；
  - 最多允许 **2 轮跨模型返工闭环**，超出后由主控依据设计契约与自动化测试结果裁决或升级交由用户决策。

### 4.4 三池配额感知、Claude `medium+` 下限与主控静默热切

- **默认开启三池路由（`quota_router.py`）**：零 Token 融合 `agy usage --json`、`agy models` 与 `~/.codex/models_cache.json`：
  - **绿区**（`5h > 25%` 且 `weekly > 20%`）：Gemini、内置 Claude/GPT（via `swarm`）与 Codex CLI 按各自专长自然分工。
  - **黄区**（`5h <= 25%` 或 `weekly <= 20%`）：将繁重开发/审查主动分流到内置 Claude/GPT 与 Codex CLI，保留 Gemini 轻度协调额度。
  - **红区**（`5h <= 10%` 或 `weekly <= 10%` 且 3P 池余量 `> 15%`）：先更新 `.agents/state.md`，再调用 `swarm(action="model", model="<动态旗舰 3P>")` **保留上下文静默热切主控**并在汇报中写明。
- **Claude 最低 `medium` 推理下限**：自动排除全部 `*-low` / `(Low)` 模型；日常 3P 任务优先使用 Sonnet `medium`/`high`，高难架构或接管主控时才动用 Opus `medium`/`high`。

### 4.5 三池统一的 5 层跨代理上下文共享

1. **精简根目录 `AGENTS.md`（<= 100 行）**：仅沉淀仓库结构、规范与构建/测试入口。
2. **单写者热交接状态 `.agents/state.md`（<= 60 行）**：仅由主控维护当前里程碑、接口契约与已变更文件。
3. **限定范围任务包（Scoped Task Packets）**：明确目标文件列表与验收命令，避免子代理全仓漫游读盘。
4. **固定会话复用（Warm Prefix Cache）**：Codex 侧通过 `resume`、Gemini 侧通过 `send_message` 延续既有会话。
5. **仅返回结构化摘要（Summary-only Returns）**：完整 JSONL 事件流与冗长日志留在临时文件中，仅向主控回传 Schema JSON 与关键摘要。

### 4.6 广义高风险决策三池结构化辩论引擎（Council / Debate Mode）

除代码审查外，插件现已内置面向**投资决策、心理行为分析、工程架构及通用战略**的**只读多轮辩论与质询引擎**：
- **Round 0（共享事实包）**：由 Gemini 提前联网/查证并写入 `debate_ledger.py add-fact`，避免 Codex 等离线模型基于过期信息空谈。
- **Round 1（盲写初稿）**：按领域对立人设包（`debate-personas.md`）三池并行独立产出初稿，全部录入账本前互不可见，防止锚定从众。
- **Round 2–3（Delta 质询与证据闸门）**：仅向热会话（`codex-debater` / `resume --read-only`、`swarm`、Gemini）发送 `debate_ledger.py delta` 增量摘要。遇 `blocking` `factual` 质询或 `needs_evidence` 投票立即暂停口头辩论补查事实（`trigger_evidence_gate`）；纯价值观冲突直接上报用户权衡（`value_tradeoff_for_user`）。
- **四层收敛输出（`debate_ledger.py render`）**：（1）共识行动与护栏，（2）条件决策树与止损/证伪触发器，（3）认知偏差与盲点审计，（4）留给用户的未调和价值权衡。

---

## 5. 本地可视化演示与测试指南

可视化演示脚本 `visual_demo.py`（搭配 `sample-app/` 沙盒示例项目）**已直接内置在可安装插件包中**（`skills/antigravity-codex-delegate/scripts/visual_demo.py`），同时在仓库根目录提供 `demo/visual_demo.py` 入口。即使通过一键脚本安装、未 clone 完整仓库，也可在**零 Token 的离线 Mock 模式**或**真实调用本地 Codex CLI 的 Live 模式**下体验完整编排与互审流程。

### 5.1 在 `agy` CLI 终端中运行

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

### 5.2 在 Antigravity Desktop App 中实时观测与查看可视化报告

- **内置 0 Token 实时 MCP App 看板（`Codex Delegate`）**：通过 `mcp_config.json` 与纯标准库 `plugin/mcp/dashboard_server.py` 提供。同时追踪**三池全部任务**（运行中/已结束的 `codex_runner.py`、本地 Antigravity 原生子代理、`swarm` 工作线程），展示 `Pool / Plugin` 来源标签、实时状态与系统本地时区时间。在 Antigravity App 中直接点击**右侧辅助窗格 `+` 菜单**或**左侧全局栏**里的 **`Codex Delegate`**（或让对话调用 `open_dashboard`），前端每 5 秒自动轮询刷新，**全程消耗 0 LLM Token**。
- **静态 HTML 与 Markdown / Mermaid 报告（`visual_demo.py`）**：`visual_demo.py` 还可导出独立的 **HTML 交互式仪表板** 与适合作为 **Antigravity Artifact** 展示的 **Markdown + Mermaid 报告**：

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

## 6. CI/CD 自动化工作流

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

## 7. 许可证

本项目基于 [Apache License 2.0](LICENSE)（`Apache-2.0`）开源。更多插件内部命令参数与任务包模板说明，请参阅 [plugin/README.md](plugin/README.md)。

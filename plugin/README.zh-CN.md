# antigravity-codex-delegate (v0.3.0)

[English](README.md) | **简体中文**

`antigravity-codex-delegate` 是面向 Antigravity 的**默认开启三池协同**插件（Gemini × Antigravity 内置 Claude/GPT × 本地 OpenAI Codex CLI）：由主控编排者（Gemini 主导，Gemini 配额红区时自动静默热切至内置 Opus/旗舰 3P 模型）按任务特质与实时配额水位动态调度子任务，在保证写入隔离与 5 层共享上下文的前提下降低成本与限额碰撞风险。

---

## 1. 架构概览

```text
User ──▶ Antigravity Coordinator (Gemini 主控；红区自动静默热切内置 Claude Opus / 旗舰 GPT)
           ├──▶ invoke_subagent("codex-worker")   ──▶ codex_runner.py execute / resume / fork (--worktree)
           ├──▶ invoke_subagent("codex-reviewer") ──▶ codex_runner.py review (strict read-only)
           ├──▶ native swarm (内置 3P 池)          ──▶ Claude Sonnet/Opus (最低 medium，禁用 Low) & GPT
           └──▶ 原生 Gemini 子代理 / run_workflow  ──▶ research / browser / flash_lite / flash / pro
```

核心组件：
- **Antigravity Coordinator（主控编排者）**：负责需求对齐、架构设计、配额感知路由、跨模块集成与最终验证交付；通过 `quota_router.py` 实现 0 Token 配额探测与无损热切。
- **`quota_router.py`**：纯标准库 0 Token 路由器，解析 `agy usage --json` 与 `agy models`（自动排除一切 `*-low` Claude 模型），在绿/黄/红配额区间输出子任务分流与静默切主控计划。
- **`codex-worker` / `codex-reviewer` & `codex_runner.py`**：面向隔离 Git worktree 实现与严格只读（`-s read-only`）红队审查的 Codex CLI 调度层（每次运行自动记录到本地 `events.jsonl`）。
- **内置 Claude/GPT via 原生 `swarm`**：针对语义重构、二审或 Gemini 配额分流，直接启用 `swarm(action="add")` / `swarm(action="model")` 并共享 `.agents/state.md`。
- **内置 0 Token MCP App 实时看板（`Codex Delegate`）**：通过 `mcp_config.json` 与纯标准库 `mcp/dashboard_server.py` 提供右侧辅助窗格 `+` 菜单与左侧全局入口，前端面板通过 `open_dashboard` 通道以 **0 LLM token** 自动刷新三池配额、模型分配与 Token 用量。

---

## 2. 动态模型 Preset 路由与省 Token 层级

插件采用**零硬编码模型名**的动态路由策略：`codex_runner.py` 提供 `--preset fast | standard | deep`（默认 `standard`），在运行时直接从 `~/.codex/models_cache.json` 动态解析当前可用模型，新 Codex 模型上线即可自动生效，无需修改插件代码；Gemini 侧则使用 Antigravity 原生层级别名（`flash_lite` / `flash` / `pro` / `inherit`）。

### Gemini 子代理层级（Antigravity `invoke_subagent`）
| 层级 | 适用场景 | 典型用途 |
| :--- | :--- | :--- |
| `flash_lite` | 极轻量、高并发机械任务 | 纯样板代码、Schema/文档生成、格式提取、批量机械扇出 |
| `flash` | 常规调研与调度中转 | `research` / `browser`、驱动 `codex-worker` 与 `codex-reviewer` |
| `pro` | 复杂架构与深度综合 | 复杂多模块设计、疑难根因研判、安全与并发综合决策 |
| `inherit` | 继承主控当前模型 | 需与主控保持同等上下文理解力或策略一致性的子任务 |

### Codex 动态 Preset 与默认推理强度（`--preset`）
| Preset | 动态解析目标 | 默认 `--effort` | 适用场景 |
| :--- | :--- | :--- | :--- |
| `fast` | 轻量级活跃模型 | `medium` | 轻度编码与单元测试（纯样板代码、Schema、文档等直接交由 Gemini `flash_lite` / `flash`） |
| `standard`（默认） | 主力编码模型（go-to coding model） | `high` | 常规功能开发、重构、Bug 修复与标准只读审查 |
| `deep` | 旗舰复杂编码模型 | `high` | 复杂架构、并发锁、安全边界实现或红队审计（极端疑难场景可显式追加 `--effort xhigh`） |

> [!NOTE]
> **覆盖与返工升级规则**：显式传入 `--model`、`--effort` 或 `--use-config-effort` 时将覆盖 Preset 默认值；若审查未通过或测试失败，主控会重新评估复杂度并在 `resume` 时按需升级 `--preset` 或 `--effort`。

---

## 3. 扁平并行与 Codex 内部子代理管控

- **扁平并行（默认推荐）**：Gemini 主控可直接针对互不重叠的任务并行派发多个 `codex-worker --worktree` 实例，各自在独立 Git worktree 中安全编辑并由主控统一合并验收。
- **禁用嵌套子代理**：Codex 内部子代理特性（`features.multi_agent` / `features.multi_agent_v2`）**默认关闭**，以防止“Gemini 多代理 + Codex 内部多代理”双层嵌套导致 Token 消耗失控；仅在面对超大型子系统且经过**用户明确确认**后，方可传入 `--allow-codex-subagents` 启用。

---

## 4. 5 层跨代理上下文共享策略

为避免多代理重复读盘并最大化利用 Prefix Cache，编排层遵循以下 5 层上下文共享机制：
1. **精简根目录 `AGENTS.md`（<= 100 行）**：仅沉淀仓库级硬性规范、目录地图与构建/测试入口命令。
2. **单写者热交接状态 `.agents/state.md`（<= 60 行）**：仅由主控作为单一写者维护当前里程碑、已修改文件与关键接口契约。
3. **限定范围的任务包（Scoped Task Packets）**：任务包中必须给出精确的目标文件列表与验收命令，杜绝全仓漫游式搜索。
4. **固定会话复用（Pinned `resume` / `send_message`）**：返工或追问时，Codex 侧通过 `resume`、Gemini 侧通过 `send_message` 延续既有会话，保持 Prefix Cache 温热。
5. **仅返回结构化摘要（Summary-only Returns）**：子代理仅向上游返回精炼的结构化结论（Schema JSON / 要点），完整终端日志与 JSONL 事件流留在临时文件中按需查阅。

---

## 5. `codex_runner.py` 命令示例

默认全局安装后的脚本路径：
```bash
RUNNER=~/.gemini/config/plugins/antigravity-codex-delegate/skills/antigravity-codex-delegate/scripts/codex_runner.py
```

### 5.1 `doctor`：环境与登录态检查
```bash
python3 "$RUNNER" doctor --json
```

### 5.2 `list-models`：列出本地缓存模型与 Preset 映射
```bash
python3 "$RUNNER" list-models --json
```

### 5.3 `execute`：结构化编码与修复（支持 `--worktree` 隔离）
单写者常规任务使用默认 `--preset standard`：
```bash
python3 "$RUNNER" execute \
  --workspace /abs/path/to/repo \
  --prompt-file /abs/path/to/implementation-task.md \
  --out /abs/path/to/codex_out.md \
  --preset standard --structured --json-result
```

轻量编码/单元测试使用 `--preset fast`，多写者并行时追加 `--worktree`（非 Git 仓库会 fail-closed 拒绝执行）：
```bash
python3 "$RUNNER" execute \
  --workspace /abs/path/to/repo \
  --worktree \
  --prompt-file /abs/path/to/unit-test-task.md \
  --out /abs/path/to/codex_out.md \
  --preset fast --structured --json-result
```

### 5.4 `review`：限定范围的严格只读审查
> [!IMPORTANT]
> **Scoped Review 强制约束**：`codex-reviewer` / `codex_runner.py review` 必须通过 `--base <branch>`、`--uncommitted` 或在 `--prompt` 中明确指定目标文件路径限定审查范围，禁止对整个仓库做无边界盲扫。

```bash
# 审查未提交变更（可加 --adversarial 开启红队对抗模式，或使用 --preset deep）
python3 "$RUNNER" review \
  --workspace /abs/path/to/repo \
  --uncommitted --adversarial \
  --preset standard --structured --json-result

# 按分支基线或指定文件范围审查
python3 "$RUNNER" review \
  --workspace /abs/path/to/repo \
  --base main \
  --prompt "仅审查 src/auth/session.py 与 tests/test_session.py 中的并发与权限边界" \
  --preset standard --structured --json-result
```

### 5.5 `resume` 与 `fork`：继续或分叉已有会话
复用同目录下的 `<out>.session_id` 或显式传入 `--session <session_id>`（返工时主控可按需升级 `--preset` / `--effort`）：
```bash
# 沿用原会话修复审查指出的 P0/P1 问题（如测试或审查打回，可升级至 --preset deep）
python3 "$RUNNER" resume \
  --workspace /abs/path/to/repo \
  --prompt-file /abs/path/to/fix_instructions.md \
  --out /abs/path/to/codex_out.md \
  --preset standard --structured --json-result

# 从已有会话无损分叉，探索替代实现方案
python3 "$RUNNER" fork \
  --workspace /abs/path/to/repo \
  --session "<SESSION_ID>" \
  --prompt-file /abs/path/to/branch_task.md \
  --out /abs/path/to/fork_out.md \
  --preset fast --json-result
```

### 5.6 `cleanup-worktree`：合并后安全清理临时 Worktree
```bash
python3 "$RUNNER" cleanup-worktree /abs/path/to/worktree --delete-branch
```

---

## 6. 任务包模板（`resources/`）

所有模板与 Schema 均位于 `skills/antigravity-codex-delegate/resources/`：
- `report.schema.json` / `review.schema.json` / `debate.schema.json`：兼容 OpenAI Structured Outputs（Draft-07、`additionalProperties: false`、全字段 `required`）的 JSON Schema。
- `debate-personas.md` / `debate-round1-blind.md` / `debate-cross-exam.md`：面向 `debate_ledger.py` 与 `codex-debater` 的领域对立人设包（`investing`、`psychology-behavioral`、`engineering`、`general-strategy`）、Round 1 盲写模板与 Round 2–3 Delta 质询模板。
- `implementation-task.md`：功能实现任务包（目标与行为、精确文件清单、边界与护栏、禁止 `git commit` 或 `push`、自测验收命令）。
- `bugfix-task.md`：缺陷修复任务包（现象与复现、疑似根因、极窄改动范围、回归测试要求）。
- `design-critique-task.md`：实现前只读架构审查（竞态条件、遗漏边界、错误抽象、安全与权限漏洞）。
- `review-task.md`：标准只读代码审查（按 `P0`–`P3` 分级并附精确 `file:line` 与改进建议）。
- `adversarial-review-task.md`：红队对抗式只读审计（主动尝试击穿假设、并发锁、安全边界与静默失败路径）。

---

## 7. 与 `superpowers` 及 Antigravity 原生编排共存

`antigravity-codex-delegate` 作为跨模型执行与独立审查层，与现有工作流无缝协作：
1. **协同 `superpowers`**：在 `brainstorming`、`writing-plans` 或 `/plan` 阶段梳理方案时，可先用 `codex-reviewer` 跑一次 `design-critique-task.md` 排雷；执行阶段结合 `executing-plans` / `subagent-driven-development` 路由子任务，交付前以 `verification-before-completion` 实测为准。
2. **协同 `invoke_subagent`**：代码库调研优先用原生 `research`（`flash`），UI 联调交给 `browser`（`flash`），纯样板/Schema/文档交给 `flash_lite`/`flash`，有边界的独立实现或限定范围只读审查按需委派 `codex-worker` / `codex-reviewer`。
3. **协同 `run_workflow`**：面对高扇出或分阶段流水线任务时，通过 `run_workflow` 的 `phase()`、`parallel()`、`pipeline()` 编排多个隔离写入的 Gemini（`workspace: "share"` / `"branch"`）或 Codex（`--worktree`）任务，并由主控设置最多 2 轮 P0/P1 跨模型返工闭环后统一合并验收。

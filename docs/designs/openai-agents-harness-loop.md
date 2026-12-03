# Design · OpenAI Agents SDK + Harness + AgentLoop 演进架构

> 状态：阶段 1 / 2 / 3 及 Paper & Anchor API 测试报告重构已全部落地并通过全量离线验证（`tests/` 719 passed + `projects/demo` 4 passed）。
> 目标：在保持 `auto-api-test-harness` 确定性执行与 `LLMOFF=1` 零网络隔离底座不变的前提下，引入 **OpenAI Agents Python SDK (`openai-agents`)**，构建「确定性 Harness 围栏 + 可观测 AgentLoop 决策层」双层架构。

---

## 1. 背景与核心设计原则

当前代码库已具备完整的确定性测试底座（`ah.core.orchestrator`、`ah.harness`、`ah.failure.governor`、`ah.scenario`、`ah.quality`、`ah.observe`），但 AI 能力层（`ah.llm.agents`、`ah.predict.assist`、`ah.core.dispatch`、`ah.evolution`）仍停留在“原始 `chat.completions` 单轮 prompt 封装 + 固定流程外循环”阶段：

- Agent 无法在推理过程中按需调工具查证（查历史运行、拉契约定义、跑单条 stub 复现、比对快照）。
- 缺少跨 Agent 的原生 Handoffs、工具权限收窄、输入/输出 Guardrails 与运行态步数/超时预算控制。
- 缺少防止“AI 放大假绿”的机械门禁与快照级证据隔离。

### 四条不可动摇的设计原则

1. **Harness 与 AgentLoop 职责分离**：HTTP 执行、变量渲染、断言核验、回执签发、权限拦截全部留在确定性 Harness；AgentLoop 只负责规划、证据调查、候选生成与修复提案。
2. **权限只收窄、不放宽**：所有写操作（改用例、落盘演进、提缺陷单）在 Agent 工具层仅为 **Proposal/Draft**，必须经 Guardrail 校验或人工确认后才生效。
3. **证据同快照锁定**：禁止跨运行拼接请求/响应/断言日志；所有 RCA 与自愈输入必须绑定唯一 `snapshot_id`。
4. **Hermetic (`LLMOFF=1`) 零破坏**：所有框架单测、离线回归与 CI 默认路径在 `LLMOFF=1` 下 100% 零网络通过。

---

## 2. 总体架构

```mermaid
flowchart TB
    subgraph ENTRY["入口层"]
        CLI["ah CLI / ah agent"]
        PYTEST["pytest 插件 + 机械门禁 (--strict-review)"]
        CI["CI / Webhook (pipeline 模式)"]
    end

    subgraph LOOP["AgentLoop 层 (openai-agents SDK · src/ah/agent_loop/)"]
        COORD["CoordinatorAgent<br/>意图理解 + Handoffs"]
        RCA["RCAAgent<br/>证据索引根因定位"]
        HEAL["HealAgent<br/>红绿证明自愈提案"]
        AUTH["AuthorAgent<br/>契约/缺口驱动用例生成"]
        EVAL["EvaluatorAgent<br/>独立评审 (不自判)"]

        IN_G["InputGuardrail<br/>脱敏 / 域名白名单 / 快照校验"]
        OUT_G["OutputGuardrail<br/>禁删断言 / 反幻觉 / 机械门禁"]
        HOOKS["RunHooks & TracingProcessor<br/>步数/Token 预算 + 写入本地看板"]
        SESS["SQLiteSession<br/>绑定 snapshot_id"]
    end

    subgraph HARNESS["确定性 Harness 层 (src/ah/harness/ + src/ah/core/)"]
        TOOLS["@function_tool 工具网关<br/>只读 / 受控执行 / 提案写"]
        ORCH["Orchestrator & HTTPClient<br/>stub / live / 故障注入"]
        RCPT["VerificationReceipt<br/>三字段契约 + 假通过检测"]
        BUNDLE["Snapshot FailureBundle<br/>单快照自包含失败包"]
        GATE["Mechanical Quality Gate<br/>assert-valid / data-real / attributable"]
    end

    subgraph OBS["可观测与持久化"]
        DB["SQLite (ah.observe)"]
        WEB["本地看板 (web/)"]
        YAML["projects/*/data/*.yaml"]
    end

    CLI --> IN_G --> COORD
    CI --> ORCH
    PYTEST --> GATE --> ORCH
    COORD -->|handoff| RCA
    COORD -->|handoff| HEAL
    COORD -->|handoff| AUTH
    RCA & HEAL & AUTH --> OUT_G
    OUT_G --> EVAL
    RCA & HEAL & AUTH <--> TOOLS
    TOOLS --> ORCH & RCPT & BUNDLE & GATE
    HOOKS --> DB --> WEB
    SESS --> DB
    ORCH --> RCPT --> BUNDLE
    GATE --> YAML
```

---

## 3. 阶段 1：确定性 Harness 契约与机械门禁（当前已落地范围）

在接入自主 AgentLoop 之前，必须先加固 Harness 物理层，防止 Agent 把“没报错”当成“验证通过”。

### 3.1 三字段验证契约（`src/ah/core/receipt.py`）

保留现有 `verification-receipt/1` 全量字段向后兼容，补充快照标识与假通过检测器：

| 契约字段 | 核心字段 | 硬性规则 |
|---|---|---|
| **字段一（跑没跑完 & 覆盖哪版）** | `status`、`started_at`、`ended_at`、`commit`、`snapshot_id`、`environment` | 若传入 `commit_at` 且 `ended_at < commit_at`，判定为 **陈旧结果（STALE）**，禁止采信 |
| **字段二（过没过）** | `steps.{total,passed,failed}` 与 `assertions.{total,passed,failed}` 分离 | **`assertions.passed == 0` 禁止返回 `PASS`，强制判 `UNVERIFIED`** |
| **字段三（证据在哪）** | `evidence: dict[str, str]`（报告/日志/trace/失败包路径） | 若 `verdict` 为 `FAIL/ERROR` 但 `evidence` 为空，降级为 **`NEEDS_HUMAN_REVIEW`** |

核心接口：
- `build_verification_receipt(..., snapshot_id="") -> dict[str, Any]`
- `validate_receipt(receipt, *, commit_at="", require_evidence_on_fail=True) -> dict[str, Any]`
  - 返回 `{"valid": bool, "effective_verdict": str, "flags": list[str], "reasons": list[str]}`。

### 3.2 快照锁定自包含失败包（`src/ah/core/receipt.py`）

解决 Agent 排查失败时“上下文缺失”或“跨次运行拼凑日志产生幻觉”的问题：

- `SnapshotMismatchError(ValueError)`：当尝试向失败包合入不同 `snapshot_id` 的证据或跨快照校验失败时抛出。
- `build_failure_bundle(results, *, failure_index, snapshot_id, execution_id="", environment="", evidence=None) -> dict[str, Any]`
  - `bundle_schema`: `"failure-bundle/1"`
  - `snapshot_id`: 强锁定标识
  - `failing_step`: 失败步骤的完整请求摘要、状态码、错误文本、断言明细、失败断言子集
  - `adjacent_steps`: 同一快照下前一步（`previous`）与后一步（`next`）的摘要
  - `evidence`: 指向同一运行的可读回证据路径
- `verify_bundle_snapshot(bundle, expected_snapshot_id) -> None`
- `merge_bundle_evidence(bundle, extra_evidence, *, source_snapshot_id) -> dict[str, Any]`
- `write_failure_bundles(results, *, output_dir, snapshot_id, ...) -> list[str]`

### 3.3 Pytest 机械质量门禁（`src/ah/core/plugin.py` + `src/ah/quality/health.py`）

参考《Pytest 验收 AI 用例：把断言有效性做成机械门禁》，把“防绿壳用例”做成机器执行的收集期与静态校验门禁：

- **三项机械验收维度**：
  1. `assert-valid`：至少包含一条业务/响应体断言（不仅是 `status_code == 200`）。
  2. `data-real`：输入与预期具备来源依据（脱敏样本、规则表或显式标注的合成意图），而非无依据硬编码。
  3. `attributable`：失败信息自带业务规则与关键定位字段，不读源码也能归因。
- **Pytest 插件能力（opt-in，默认关闭不破坏现有测试）**：
  - 注册 marker：`@pytest.mark.review("assert-valid", "data-real", "attributable")`
  - `--strict-review`：在 `pytest_collection_modifyitems` 检查每条用例是否具备必需 review 标签；缺失标签自动打 `pytest.mark.skip(reason=...)` 并登记缺失清单。
  - `--strict-review-tags`：可自定义必需标签集合（默认 `assert-valid,data-real,attributable`）。
  - `--strict-review-fail-on-skip`（或环境变量 `AH_STRICT_REVIEW_FAIL_ON_SKIP=1`）：当 `--strict-review` 触发任何因缺失标签导致的 skip 时，在 `pytest_sessionfinish` 将退出码设为 `4`，让 CI 硬阻断。
- **YAML 用例静态机械门禁（`ah.quality.health.check_case_mechanical_gate`）**：
  - 对 YAML `Case` 对象做同口径检查，返回三项维度通过状态与缺失原因，供 `AuthorAgent`、`AutoEvolutionLoop` 与 CLI 审计复用。

---

## 4. 阶段 2：OpenAI Agents Python SDK 接入设计（`src/ah/agent_loop/`）

### 4.1 依赖与模型适配（兼容 OpenRouter 与 `LLMOFF=1`）

- `pyproject.toml` 在 `[project.optional-dependencies].llm` 中新增 `openai-agents>=0.1`。
- `src/ah/agent_loop/runtime.py`：
  - 真实模式：通过 `AsyncOpenAI(base_url=settings.llm.provider_base_url, api_key=settings.llm.api_key)` 构建 `OpenAIChatCompletionsModel`（支持 OpenRouter 及任意 OpenAI 兼容网关），按任务路由 `model_cheap` / `model_strong`。
  - 离线模式（`LLMOFF=1`）：注入 `DeterministicMockModel`（实现 `agents.Model` 协议，返回预设确定性 tool call / JSON 响应），确保 AgentLoop 单元测试与 CI 零网络。

### 4.2 双执行模式（`react` vs `pipeline`）

借鉴 AITS 架构，避免“所有任务都跑昂贵多轮循环”：

| 模式 | 适用场景 | 工具数 | 预算控制 |
|---|---|---|---|
| `pipeline` | Webhook 告警初筛、批量报告摘要、已知上下文完整 | 0（单次结构化输出） | `max_turns=1`，低延迟低成本 |
| `react` | 复杂失败 RCA、自愈修复验证、契约缺口补测 | 白名单子集 | `max_turns=6~12` + `timeout_sec` + 降级横幅 |

### 4.3 `@function_tool` 工具网关与权限分级（`src/ah/harness/tools.py`）

所有工具封装在 `RunContextWrapper[HarnessToolContext]` 之上，严格分三类：

| 级别 | 工具列表 | 权限与边界 |
|---|---|---|
| **L0 只读查证** | `get_execution_summary`, `get_failure_bundle`, `get_case_definition`, `query_history_runs`, `get_openapi_spec`, `check_case_gate`, `search_failure_knowledge` | 默认对所有 Agent 开放；强制带 `snapshot_id` 防跨运行混用 |
| **L1 受控执行** | `run_case_stub`, `run_case_live` | `run_case_stub` 默认允许；`run_case_live` 必须命中授权域名白名单且受 `ToolRisk` / `AH_RUN_LIVE=1` 约束 |
| **L2 提案写操作** | `propose_case_patch`, `propose_new_case`, `create_defect_draft` | **永不直接覆盖生产用例库或提交外部工单**，只写 `drafts/` 并返回 diff 供人工或门禁审核 |

> 运行时 Skill 配置只能从 Agent 允许的工具集合中**取交集收窄**，不能动态扩权。

### 4.4 多 Agent 角色与 Handoffs 设计

| Agent | 职责 | 替代/升级对象 | 输出契约 (`output_type`) |
|---|---|---|---|
| `CoordinatorAgent` | 解析自然语言/事件意图，决定走 `pipeline` 还是 `react` 并 handoff | 升级 `ah.core.dispatch.IntentRouter` | `RouteDecision` / 委托结果 |
| `RCAAgent` | 拉取同快照 `FailureBundle` + 历史运行 + 用例定义，做证据索引式根因分析 | 升级 `AgentTriage` | `RCAReport(category, confidence, verdict<=60字, evidence_refs, degraded)` |
| `HealAgent` | 仅在 `category == script_bug` 且历史护栏允许时生成补丁，执行**红绿验证** | 升级 `AgentHeal` | `HealProposal(patch, before_receipt, after_receipt, assertions_preserved)` |
| `AuthorAgent` | 基于 OpenAPI / 覆盖缺口生成 YAML 用例，自检 `check_case_mechanical_gate` | 升级 `AgentNL2Case` / `AgentCoverage` | `CaseDraftBatch(cases, modeling_notes, gate_results)` |
| `EvaluatorAgent` | 独立评测器：结合规则 + 语义评估生成质量与 RCA 准确率，绝不自判 | 新增 | `EvalScorecard` |

### 4.5 Guardrails 与可观测闭环

- **`InputGuardrail`**：
  - 敏感凭证拦截（检测明文 Bearer/API Key，强制脱敏或拒绝）。
  - Live 环境越权拦截（未显式授权时禁止非白名单域名与写方法）。
- **`OutputGuardrail`**：
  - **禁删断言护栏（`HealAgent`）**：对比修复前后 `case.assert_`，若删除或弱化了业务断言，直接 tripwire 拦截。
  - **反幻觉护栏（`AuthorAgent`）**：检查 `request.path/method` 是否存在于 OpenAPI 契约、是否存在孤立 `${var}`、是否满足 `assert-valid`。
  - **证据编号护栏（`RCAAgent`）**：要求结论必须引用本轮 tool call 产出的真实 `snapshot_id` 证据。
- **`TracingProcessor` + `RunHooks`（`src/ah/agent_loop/hooks.py`）**：
  - 将 OpenAI Agents SDK 的 `AgentSpan` / `FunctionSpan` / `GenerationSpan` 实时转写到现有 `llm_detail.jsonl` 与 `src/ah/observe/store.py`（SQLite `observations` 表），直接复用 `web/` 本地看板展示 Agent 思考链路、工具耗时与 Token 成本。

---

## 5. 阶段 3：横向能力扩展规划

1. **HAR 录制关联三态门禁**（`src/ah/scenario/capture.py`、`dependencies.py`）：
   - 增加常见值噪声过滤（`""`/`0`/`1`/`true`/`false`）、同义词典 `SEMANTIC_MAP` 与 `exact / semantic / failed` 三态关联率报告（≥80% 自动跑、50–80% 抽检、<50% 阻断进 CI）。
2. **契约与版本兼容性矩阵**（`src/ah/predict/contract.py`）：
   - 引入 `2×2` 客户端/服务端兼容矩阵（`Old×Old`/`Old×New`/`New×Old`/`New×New`），缺真实样本或兼容策略时强制标 `UNASSESSED`；契约 Diff 按 `Breaking / Warning / Info` 分级，仅 `Breaking` 阻断 CI。
3. **单变量故障注入中间件**（`src/ah/harness/http.py`）：
   - 支持按单变量变异响应（保留原信封仅改状态码/业务码/空列表/缺字段），并在 teardown 自动校验恢复正常。
4. **故障注入 Agent 评测集**（`tests/evals/`）：
   - 构建含已知缺陷模式（`wrong_number`、`missing_assert`、`hallucinated_path`、`stale_receipt`）的评测集，量化校验 `RCAAgent`、`HealAgent` 与 Guardrails 的真实检出率。

---

## 6. 参考资料映射（`docs/api-articles-汇总清单/`）

| 架构模块 | 借鉴来源 | 采纳机制 |
|---|---|---|
| `receipt.py` 三字段契约与假通过检测 | `AI 测试提效-让编码 Agent 自己跑回归：三个字段，缺一个就得人接.md` | 四态+时间戳、步骤/断言分离、0 断言=`UNVERIFIED`、证据指针 |
| `receipt.py` 快照锁定失败包 | `太强了！GitHub上开源了一款AI自动化测试框架...md` | 单 `snapshot_id` 失败包，禁止跨运行拼接证据 |
| `plugin.py` + `health.py` 机械门禁 | `Pytest 验收 AI 用例：把断言有效性做成机械门禁.md` | `assert-valid` / `data-real` / `attributable` + `--strict-review` |
| `agent_loop/` 双层治理与 RCA 工具 | `还在分开写 APIWebApp 自动化？AITS 实现测试全流程 AI 化...md` | `react`/`pipeline` 双模式、权限收窄、证据索引 RCA |
| `HealAgent` 红绿证明与 CI 分层 | `AI 时代的测试自动化策略.md` | Intentional Red-Green Proof、Not Yet 清单 |
| `EvaluatorAgent` 与故障注入评测 | `别再手写评测框架了——Vue3 + FastAPI + Harness...md` | 四角色隔离、故障注入评测集、数值容差 |
| 工具幂等与 `spec_hash` 增量记忆 | `AI驱动的零代码API测试：Hive + OInfer...md` | Query-before-create、命名空间隔离、`spec_hash` |
| 场景建模与 HAR 关联门禁 | `夯爆了！...业务场景接口串联测试Skill` + `API Capture & YAML Exporter` 系列 | R1–R7 规则、`modeling_notes.md`、三态关联率门禁 |
| 契约兼容矩阵与故障注入 | `API 版本兼容性测试 Skill` + `接口契约测试` + `Requestly` | 2×2 矩阵 `UNASSESSED`、单变量变异+恢复验证 |

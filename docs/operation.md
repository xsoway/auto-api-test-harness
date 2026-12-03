# 操作指南

日常安装、首次离线运行和项目接入见 [README](../README.md)。

交给编码 Agent 新建项目、编排接口或执行回归时，参见 [AI 项目接入与跑批规范](ai-api-testing.md)。

## Agent Loop 实操

第一次使用时，可以从 [商品分页闭环示例](../projects/demo/ai-loop.md) 开始。它提供一次完整演示的运行命令、修复前后的原生报告，以及可以直接交给编码 Agent 的提示词。

先用临时项目观察一次失败进入闭环。下面的用例期待 HTTP 503，离线传输返回 200，因此会产生失败记录：

```bash
work_dir="$(mktemp -d)"
mkdir -p "$work_dir/data"
cat > "$work_dir/data/health.yaml" <<'YAML'
name: health-check
request:
  method: GET
  path: /health
suite: smoke
assert:
  status_code: 503
YAML

LLMOFF=1 AH_LOCAL_OBS=0 uv run --locked ah evolve "$work_dir" --rounds 1
ls "$work_dir/issues"
cat "$work_dir/_evolution_log.jsonl"
```

本例应看到 1 条失败、0 条候选和停止原因。复现草稿保存在 `issues/`。审计日志记录本轮候选数量、筛选结果与回归计划。CLI 的退出码代表演进命令已返回，CI 门禁使用 pytest 或 `ah scheduled-run`。

用已有离线测试验证完整能力：

```bash
LLMOFF=1 AH_LOCAL_OBS=0 AH_TRACE_ENABLED=0 uv run --locked pytest -q \
  tests/test_evolution.py tests/test_predict.py \
  tests/test_failure_orchestrator.py tests/test_execution_contract.py tests/test_receipt.py
```

| 希望验证的能力 | 如何接入 |
|---|---|
| 失败分类与自检 | 调用 `run_single(..., governor=...)`。接入恢复器后，观察类问题可重跑原步骤。产品缺陷保留失败，修复候选按已配置的辅助钩子处理。 |
| AI 提出补测用例 | 给 `AutoEvolutionLoop` 注入 LLM 和专用测试客户端，通过 `Predictor` 或 `AgentCoverage` 生成并试跑。也可注入候选工厂实现团队规则。 |
| 质量门控与复跑 | 审查 `data/evolution.yaml` 与 `_evolution_log.jsonl`，关注实际验证结果和拒绝理由。独立的质量阈值用于筛选，复跑使用明确包含候选的套件范围。 |
| Agent 读取结果 | 在 Python 中使用 `build_verification_receipt` 汇总步骤和断言证据。准备给 CI 或 Agent 做决策时，检查实际执行数、断言与阻塞状态。 |

## 单接口与场景

- 单接口定义包含 `name`、`request` 和 `assert`，可用 `extract` 把响应字段写入上下文。
- 多步骤定义用 `scenario:` 表达顺序。通过 `${变量名}` 引用已提取字段。可按场景配置失败中止策略。
- 多项目复用的请求组可写成 API Skill，用 `flow:` 组合并显式传入输入，参见 [流程示例](../projects/demo/flows/order-create.yaml) 和 [Skill 定义](../projects/demo/skills/)。
- 用例字段、文件布局和 Python 执行入口分别见 [YAML 参考](../skills/auto-api-test-harness/references/cases.md) 和 [运行参考](../skills/auto-api-test-harness/references/run.md)。

## 选择执行方式

| 目的 | 入口 | 结果 |
|---|---|---|
| 离线体验 | `pytest projects/demo` | 用业务形状的桩验证请求渲染、提取、传递和中止，并输出报告 |
| 单条调试 | `ah debug <project> <case> --stub` | 打印请求、响应和断言。当前 CLI 调试使用终端的 PASS/FAIL 判定 |
| 批量回归 | `ah scheduled-run <project> --suite regression` | 请求配置的服务，报告与失败退出码可供 CI 使用。加 `--stub` 切换到通用空响应桩 |
| 组装场景 | `ah run <project> --flow <name>` | 输出流程汇总。缺省使用通用空响应桩，有字段提取的流程需要准备匹配业务的响应桩或显式使用 `--live` |
| 项目巡检 | `pytest projects/<project> --run-live` | 通过脚手架项目的测试入口执行真实请求，pytest 判定结果 |

`ah run` 的筛选条件可能匹配零条用例。用于巡检前先确认命中的用例数。CLI 的通用空响应桩用于接线调试，带响应体断言的业务场景优先参考 demo 的自定义桩。

## 服务与凭证配置

`AH_CONFIG` 可指定配置文件。环境变量 `AH_BASE_URL` 覆盖默认服务，`AH_PROFILE` 选择环境配置。各域可在 `settings.domains` 下配置服务地址和令牌名。真实令牌放在私有令牌存储中。通过环境变量管理的配置应引用变量名。配置示例见 [配置参考](../skills/auto-api-test-harness/references/config.md)。

## OpenAPI 和离线依赖链

```bash
uv run --locked ah openapi example_api openapi.yaml
uv run --locked ah scenario discover --openapi openapi.yaml --har example.har --output-dir drafts/order
uv run --locked ah scenario validate drafts/order/relationships.json
uv run --locked ah scenario compile drafts/order/relationships.json --output projects/example_api/data/order.yaml
```

`openapi` 生成用例骨架后，补齐认证、业务输入和预期。依赖链候选生成后，先确认字段生产者、列表选择条件和业务断言，再运行 `validate` 与 `compile`。使用去除真实凭证的 HAR。产物和命令参数见 [CLI 参考](../skills/auto-api-test-harness/references/cli.md)。

## 本地观察与 AI 辅助

```bash
uv run --locked ah observe seed --db observe-demo.sqlite3
uv run --locked ah observe serve --db observe-demo.sqlite3 --host 127.0.0.1
```

前端可在 `web/` 用 `npm ci` 和 `npm run build` 构建，随后通过 `--web web/dist` 指向构建目录。报告和观察数据可能包含输入和响应内容。模型配置及 Python 辅助接口见 [LLM 参考](../skills/auto-api-test-harness/references/llm.md)。

## API 测试报告（Paper & Anchor HTML）

每次运行在项目 `report/` 下自动产出 `report.html`、`report.md`、`report.json` 与 `run.log`（HTML 模板实现见 `src/ah/reporting/html_v2.py`，完全离线自包含、零外部 CDN）。HTML 报告聚焦 API 自动化测试核心视角，包含：

1. **顶部汇总条**：4 项核心指标（通过率、响应断言数、P95 耗时、Flaky 数）、通过/失败进度条，以及 `打印 PDF / 导出 CSV / Markdown / JSON` 按钮。
2. **接口用例明细表**：按 `状态 | HTTP 方法徽章（GET/POST/PUT/DELETE）+ 路径 | 用例名 | HTTP 状态码 | 断言数 | 耗时` 展示，支持关键词搜索与状态过滤；点击任意行展开 **Request & Response** 与 **Assertions & Diagnostics** 两栏抽屉（失败用例默认展开，自愈按触发条件/原因/修复方案展示）。
3. **接口健康与运行分析**：紧凑横向延迟分布内联 SVG 图、P95/P99 耗时、趋势图（有历史时）、运行分析及 LLM 成本/演进摘要。
4. **测试设计 & AgentLoop 运行状态**：展示目标环境、HTTP 方法分布、分层门禁（Tier 0/1/2）、演进闭环轮次、自愈/RCA 计数、护栏状态及 `report_dir/llm_detail.jsonl` 中的最近 AgentLoop 调用明细。
5. **Agent 监控 / 调度日志**：暖纸色轻量垂直时间轴（`调度启动 → 执行请求 → 门禁判定 → 调度完成`），绑定 `snapshot_id` 并支持一键复制 Trace JSON；28 项框架能力默认折叠在文末附录。

## OpenAI Agents SDK · AgentLoop 与 Harness 门禁

完整架构见 [OpenAI Agents SDK + Harness + AgentLoop 设计文档](designs/openai-agents-harness-loop.md)。框架在确定性 Harness 之上提供基于 `openai-agents` 的多 Agent 循环（`src/ah/agent_loop/`），支持 `react`（多轮工具查证）与 `pipeline`（0 工具单次推理）双模式，并在 `LLMOFF=1` 下通过 `DeterministicMockModel` 零网络运行：

```bash
# 1) 证据索引式根因分析（RCA）
LLMOFF=1 AH_LOCAL_OBS=0 uv run --locked ah agent rca demo --snapshot snap-demo-1 --mode react --json

# 2) 带「禁删断言」护栏的自愈提案（仅写 drafts/，绝不直接覆写用例库）
LLMOFF=1 AH_LOCAL_OBS=0 uv run --locked ah agent heal demo users_single --mode react --json

# 3) CoordinatorAgent 通过原生 Handoffs 自主分派
LLMOFF=1 AH_LOCAL_OBS=0 uv run --locked ah agent run demo "排查本次失败并定位根因" --json

# 4) SandboxAgent 隔离工作区（挂载项目/契约/延迟加载 Skills/长期记忆 Memory，支持 local/docker 切换）
LLMOFF=1 AH_LOCAL_OBS=0 uv run --locked ah agent sandbox author demo "补充库存不足负向用例" --backend local --json
LLMOFF=1 AH_LOCAL_OBS=0 uv run --locked ah agent sandbox heal demo users_single --backend local --json
```

### 机械质量门禁与快照失败包

- **三字段回执假通过拦截**：`ah.core.receipt.validate_receipt(receipt, commit_at=...)` 自动检测零断言假通过（降级 `UNVERIFIED`）、陈旧结果（`ended_at < commit_at` → `STALE`）与失败缺证据（`NEEDS_HUMAN_REVIEW`）。
- **快照锁定失败包**：`build_failure_bundle` / `write_failure_bundles` 将失败步、前后相邻步与证据锁定在单一 `snapshot_id` 下，`merge_bundle_evidence` 拒绝跨快照拼接。
- **Pytest 收集期机械门禁（opt-in）**：在用例上标注 `@pytest.mark.review("assert-valid", "data-real", "attributable")`，CI 中开启硬门禁：

```bash
# 缺失 review 标签的用例自动 skip；加 --strict-review-fail-on-skip 在 CI 中以退出码 4 阻断
LLMOFF=1 AH_LOCAL_OBS=0 uv run --locked pytest -q projects/demo --strict-review --strict-review-fail-on-skip
```

- **YAML 用例同口径核验**：`ah.quality.health.check_case_mechanical_gate(case)` 校验业务/响应体断言、数据来源与可归因命名。

### 扩展验证能力（阶段 3）

| 能力 | 入口模块 / API | 核心机制 |
|---|---|---|
| HAR 三态关联门禁 | `ah.scenario.capture.evaluate_correlation_links` | 过滤 `""`/`0`/`1`/`true`/`false` 噪声，支持语义同义词回退，按关联率输出 `green`（≥80%）/`amber`（50–80%）/`red`（<50% 阻断 CI） |
| 契约 Diff 与 2×2 兼容矩阵 | `ah.predict.contract.diff_openapi_specs` / `build_version_compat_matrix` | `Breaking`/`Warning`/`Info` 分级；缺实测样本或兼容策略的跨版本格强制标 `UNASSESSED` |
| 单变量故障注入 | `ah.harness.fault.FaultRule` / `FaultTransport` | 每次只变异一个条件（状态码/业务码/空列表/缺字段），GraphQL 强制声明 `operation_name`，支持 `verify_recovery()` 卸载恢复因果校验 |
| 故障注入 Agent 评测集 | `ah.agent_loop.eval.run_fault_injected_eval_suite` | 独立 Evaluator 校验 7 类注入故障（零断言/陈旧回执/跨快照/密钥泄露/弱化断言/幻觉路径/绿壳用例）的检出率 |

一键运行阶段 1/2/3 与故障注入评测回归：

```bash
LLMOFF=1 AH_LOCAL_OBS=0 AH_TRACE_ENABLED=0 uv run --locked pytest -q -p no:cacheprovider \
  tests/test_stage1_harness_gates.py tests/test_stage2_agent_loop.py \
  tests/test_stage3_extensions.py tests/evals/test_agent_eval_harness.py
```

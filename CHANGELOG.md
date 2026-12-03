# Changelog

All notable changes to `auto-api-test-harness` are documented in this file.

## [Unreleased]

### Added
- **OpenAI Agents SDK Sandbox Agents (`src/ah/agent_loop/sandbox.py`)**:
  - `build_project_manifest()` with declarative mounts (`project/`, `drafts/`, `memories/`, optional `openapi.yaml` & `failure_bundle.json`), explicit `SandboxPathGrant`, and automatic secret-env stripping.
  - `build_sandbox_capabilities()` combining `Filesystem`, `Shell`, `Compaction`, lazy-loaded `Skills` (`skills/auto-api-test-harness/`), and project `Memory` (`memories/MEMORY.md`).
  - `build_sandbox_run_config()` supporting `UnixLocalSandboxClient` (`local`) and lazy `DockerSandboxClient` (`docker`) + `LocalSnapshotSpec`.
  - `AgentLoopRunner.run_async(..., run_config=...)`, `run_sandbox_author()`, `run_sandbox_heal()`, and CLI `ah agent sandbox author / heal`.
  - Offline integration tests (`tests/test_sandbox_agents.py`, **728 passed** total).

## [2.0.0] — 2026-12-03 · OpenAI Agents SDK + Harness + AgentLoop & Paper & Anchor Report

### Added
- **Stage 1 · Harness Verification Contract & Mechanical Quality Gates**:
  - `src/ah/core/receipt.py`: added `snapshot_id`, 3 false-pass detectors (`validate_receipt`: `zero_assertion_pass` → `UNVERIFIED`, `stale_result` → `STALE`, `missing_failure_evidence` → `NEEDS_HUMAN_REVIEW`), and snapshot-locked failure bundles (`build_failure_bundle`, `verify_bundle_snapshot`, `merge_bundle_evidence`, `write_failure_bundles`, `SnapshotMismatchError`).
  - `src/ah/core/plugin.py`: added opt-in pytest mechanical review gates (`@pytest.mark.review("assert-valid", "data-real", "attributable")`, `--strict-review`, `--strict-review-tags`, `--strict-review-fail-on-skip` exiting with code `4`).
  - `src/ah/quality/health.py`: added `check_case_mechanical_gate(case)` for YAML cases.
- **Stage 2 · OpenAI Agents Python SDK AgentLoop**:
  - `pyproject.toml`: added `openai-agents>=0.1` (`openai-agents==0.26.2`) under `llm` and `all` extras.
  - `src/ah/agent_loop/`: added `DeterministicMockModel` (`LLMOFF=1` zero-network) + `OpenAIChatCompletionsModel` runtime adapter, `CoordinatorAgent` / `RCAAgent` / `HealAgent` / `AuthorAgent` with native Handoffs, `AgentLoopRunner` (`react` & `pipeline` dual modes, graceful `MaxTurnsExceeded` degradation), `HarnessRunHooks` observability bridge, and `ah agent rca / heal / run` CLI commands.
  - `src/ah/harness/tools.py`: tiered `@function_tool` gateway (L0 read-only / L1 controlled stub exec / L2 proposal-only writes to `drafts/`) with `narrow_tools()` permission narrowing.
  - `src/ah/agent_loop/guardrails.py`: `secret_input_guardrail`, `evidence_citation_guardrail`, `assertion_preservation_guardrail` (blocks deleting/weakening business assertions), and `anti_hallucination_case_guardrail`.
- **Stage 3 · Horizontal Extensions & Agent Eval Harness**:
  - `src/ah/scenario/capture.py`: HAR tri-state correlation quality gate (`exact` / `semantic` / `failed`, noise value filtering, semantic synonym groups, `green`/`amber`/`red` CI gate).
  - `src/ah/predict/contract.py`: OpenAPI tiered diff (`Breaking`/`Warning`/`Info`, `AVC-01`~`AVC-08`) and 2×2 API version compatibility matrix (enforcing `UNASSESSED` when cross-version evidence is absent).
  - `src/ah/harness/fault.py`: single-variable fault injection middleware (`FaultRule`, `FaultTransport`, GraphQL `operation_name` scoping, `verify_recovery()` causality check).
  - `src/ah/agent_loop/eval.py` & `tests/evals/test_agent_eval_harness.py`: independent fault-injected Agent Eval harness (7/7 failure modes detected).
- **Paper & Anchor API Test Report (`src/ah/reporting/html_v2.py`)**:
  - Redesigned self-contained HTML report tailored for API automated testing: 4 headline KPIs, HTTP method badges (`GET`/`POST`/`PUT`/`DELETE`), expandable Request/Response/Assertions drawers, compact horizontal latency SVG chart, Test Design, AgentLoop Run Status, vertical-timeline Agent Monitor & Trace Logs (`window.__FLOWS__` / `window.__TRACES__`), and PDF/CSV/MD/JSON export.
- **Documentation**:
  - Added `docs/designs/openai-agents-harness-loop.md`; updated `docs/operation.md`, `docs/ai-api-testing.md`, `skills/auto-api-test-harness/references/reports.md`, `README.md`, `README.zh-CN.md`, `index.html`, and `RELEASE_CHECKLIST.md`.

### Verified
- `LLMOFF=1 AH_LOCAL_OBS=0 AH_TRACE_ENABLED=0 uv run --locked pytest -q -p no:cacheprovider tests projects/demo` → **723 passed** (`tests/` 719 + `projects/demo` 4).
- `uv run --locked ruff check src tests` → All checks passed.

## [0.1.0] — Initial Public Release

- Core API test harness (`src/ah/`): YAML case & multi-step scenario execution, `LLMOFF=1` hermetic mode, failure governance, OpenAPI/HAR discovery, local SQLite observability + React dashboard, GitHub Pages homepage, and 698 passing tests.

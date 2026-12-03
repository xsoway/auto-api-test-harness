"""阶段 2 OpenAI Agents SDK + Harness + AgentLoop 离线单测（100% LLMOFF 零网络）。

覆盖：
1. RCAAgent 多轮 ReAct 工具调用（get_failure_bundle -> query_history_runs -> RCAReport）。
2. Pipeline 零工具模式（tools=[]，max_turns=1）。
3. 权限收窄 narrow_tools（只缩不扩）。
4. Guardrails 拦截：
   - InputGuardrail 拦截明文 Bearer Token / sk- 密钥；
   - OutputGuardrail（HealAgent）拦截删除/弱化原业务断言的自愈提案；
   - OutputGuardrail（RCAAgent）拦截跨快照或无证据引用的结论；
   - OutputGuardrail（AuthorAgent）拦截 OpenAPI 中不存在的幻觉路径与无体断言绿壳。
5. HealAgent 红绿验证闭环 + drafts/ 提案落盘（不覆写原用例）。
6. MaxTurnsExceeded 优雅降级（status="degraded"）。
7. CoordinatorAgent 原生 Handoff 移交至 RCAAgent。
8. ``ah agent rca demo --json`` CLI 离线集成。
"""

from __future__ import annotations

import json

import httpx

from ah.agent_loop import AgentLoopRunner, DeterministicMockModel
from ah.cli import main as cli_main
from ah.core.orchestrator import StepResult
from ah.core.receipt import build_failure_bundle, build_verification_receipt
from ah.harness.http import HTTPClient
from ah.harness.loader import Case
from ah.harness.tools import RCA_TOOLS, HarnessToolContext, narrow_tools


def _stub_http_client(handler) -> HTTPClient:
    return HTTPClient(
        "https://stub.local",
        client=httpx.Client(transport=httpx.MockTransport(handler), base_url="https://stub.local"),
    )


def _sample_context(tmp_path) -> HarnessToolContext:
    case = Case(
        name="create_order",
        request={"method": "POST", "path": "/api/orders", "json": {"sku": "A1", "qty": 1}},
        assert_={"status_code": 200, "jsonpath": {"$.code": 0, "$.data.status": "created"}},
        tags=["data:prod-sample"],
    )
    fail_step = StepResult(
        name="create_order",
        succeeded=False,
        status="executed",
        verdict="failed",
        assertions=[{"type": "eq", "passed": False, "path": "$.code"}],
        error=AssertionError("expected $.code==0, got 5001"),
        started_at="2026-12-03T10:00:00Z",
        ended_at="2026-12-03T10:00:02Z",
    )
    receipt = build_verification_receipt(
        [fail_step],
        execution_id="exec-1",
        snapshot_id="snap-42",
        evidence={"report_md": str(tmp_path / "report.md")},
    )
    bundle = build_failure_bundle(
        [fail_step],
        failure_index=0,
        snapshot_id="snap-42",
        evidence=receipt["evidence"],
    )
    return HarnessToolContext(
        snapshot_id="snap-42",
        project_dir=tmp_path,
        receipt=receipt,
        failure_bundles=[bundle],
        cases={"create_order": case},
        history_rows=[
            {"run_time": "2026-12-01", "cases": {"create_order": "PASS"}},
            {"run_time": "2026-12-02", "cases": {"create_order": "PASS"}},
        ],
        openapi_paths={"/api/orders", "/api/orders/{id}"},
        drafts_dir=tmp_path / "drafts",
        report_dir=tmp_path / "report",
    )


# ---------- 1. RCAAgent ReAct 多轮工具查证 ----------


def test_rca_agent_react_tool_loop_and_evidence(tmp_path):
    ctx = _sample_context(tmp_path)
    model = DeterministicMockModel(
        turns=[
            {
                "tool_calls": [
                    {"name": "get_failure_bundle", "arguments": {"step_name": "create_order"}}
                ]
            },
            {
                "tool_calls": [
                    {"name": "query_history_runs", "arguments": {"case_name": "create_order"}}
                ]
            },
            {
                "json": {
                    "snapshot_id": "snap-42",
                    "category": "SUT_BUG",
                    "confidence": "H",
                    "verdict": "订单创建接口业务码突变 5001，历史连续通过",
                    "evidence_refs": ["tool#1:get_failure_bundle", "tool#2:query_history_runs"],
                    "recommended_action": "block",
                    "degraded": False,
                }
            },
        ]
    )
    res = AgentLoopRunner().run_rca(ctx, mode="react", model=model)
    assert res.status == "completed"
    assert res.mode == "react"
    assert res.turns == 3
    assert [t["tool"] for t in res.tool_trace] == ["get_failure_bundle", "query_history_runs"]
    assert res.output["category"] == "SUT_BUG"
    assert res.output["snapshot_id"] == "snap-42"


# ---------- 2. Pipeline 零工具模式 & 权限收窄 ----------


def test_pipeline_mode_strips_all_tools_and_narrow_tools_intersects(tmp_path):
    ctx = _sample_context(tmp_path)
    model = DeterministicMockModel(
        turns=[
            {
                "json": {
                    "snapshot_id": "snap-42",
                    "category": "ENV_ISSUE",
                    "confidence": "M",
                    "verdict": "单次 pipeline 归因",
                    "evidence_refs": ["payload:webhook"],
                    "recommended_action": "observe",
                    "degraded": False,
                }
            }
        ]
    )
    res = AgentLoopRunner().run_rca(ctx, mode="pipeline", model=model)
    assert res.status == "completed"
    assert res.mode == "pipeline"
    assert model.calls[0]["tool_names"] == []

    narrowed = narrow_tools(RCA_TOOLS, ["get_failure_bundle", "non_existent_write_tool"])
    assert [t.name for t in narrowed] == ["get_failure_bundle"]


# ---------- 3. Guardrails 硬拦截 ----------


def test_input_guardrail_blocks_plaintext_secret(tmp_path):
    ctx = _sample_context(tmp_path)
    model = DeterministicMockModel()
    res = AgentLoopRunner().run_rca(
        ctx,
        prompt="请排查这个带凭证的请求 Authorization: Bearer abcdef1234567890xyz",
        model=model,
    )
    assert res.status == "blocked"
    assert "input_guardrail_blocked" in (res.degraded_reason or "")
    assert len(model.calls) == 0


def test_heal_output_guardrail_blocks_assertion_weakening(tmp_path):
    ctx = _sample_context(tmp_path)
    # 恶意/偷懒模型试图删掉 $.data.status 业务断言来凑通过 → 必须被拦截！
    model = DeterministicMockModel(
        turns=[
            {
                "json": {
                    "case_name": "create_order",
                    "snapshot_id": "snap-42",
                    "proposed_request": {"method": "POST", "path": "/api/orders"},
                    "proposed_assert": {"status_code": 200, "jsonpath": {"$.code": 0}},
                    "draft_path": "",
                    "red_green_verified": True,
                    "reason": "删除了 $.data.status 以让测试通过",
                }
            }
        ]
    )
    res = AgentLoopRunner().run_heal(ctx, "create_order", model=model)
    assert res.status == "blocked"
    assert "deleted jsonpath assertion: $.data.status" in (res.degraded_reason or "")


def test_author_output_guardrail_blocks_hallucinated_path_and_green_shell(tmp_path):
    ctx = _sample_context(tmp_path)
    bad_path_model = DeterministicMockModel(
        turns=[
            {
                "json": {
                    "case_name": "check_ghost_endpoint",
                    "method": "GET",
                    "path": "/api/not-in-openapi",
                    "request": {"method": "GET", "path": "/api/not-in-openapi"},
                    "assert_": {"status_code": 200, "jsonpath": {"$.ok": True}},
                    "tags": [],
                    "modeling_notes": [],
                }
            }
        ]
    )
    res1 = AgentLoopRunner().run_author(ctx, "生成用例", model=bad_path_model)
    assert res1.status == "blocked"
    assert "hallucinated path" in (res1.degraded_reason or "")

    green_shell_model = DeterministicMockModel(
        turns=[
            {
                "json": {
                    "case_name": "check_orders_status_only",
                    "method": "GET",
                    "path": "/api/orders",
                    "request": {"method": "GET", "path": "/api/orders"},
                    "assert_": {"status_code": 200},
                    "tags": [],
                    "modeling_notes": [],
                }
            }
        ]
    )
    res2 = AgentLoopRunner().run_author(ctx, "生成用例", model=green_shell_model)
    assert res2.status == "blocked"
    assert "output_guardrail_blocked" in (res2.degraded_reason or "")


# ---------- 4. HealAgent 合法闭环 + 草案落盘 + MaxTurns 降级 ----------


def test_heal_agent_verifies_with_stub_and_writes_draft(tmp_path):
    ctx = _sample_context(tmp_path)
    ctx.client = _stub_http_client(
        lambda req: httpx.Response(200, json={"code": 0, "data": {"status": "created"}})
    )
    preserved_assert = {"status_code": 200, "jsonpath": {"$.code": 0, "$.data.status": "created"}}
    model = DeterministicMockModel(
        turns=[
            {
                "tool_calls": [
                    {
                        "name": "run_case_stub",
                        "arguments": {
                            "case_name": "create_order",
                            "request_override_json": json.dumps({"json": {"sku": "A1", "qty": 2}}),
                        },
                    }
                ]
            },
            {
                "tool_calls": [
                    {
                        "name": "propose_case_patch",
                        "arguments": {
                            "case_name": "create_order",
                            "patch_json": json.dumps(
                                {"request": {"json": {"sku": "A1", "qty": 2}}}
                            ),
                            "reason": "更新测试商品数量后桩验证通过",
                        },
                    }
                ]
            },
            {
                "json": {
                    "case_name": "create_order",
                    "snapshot_id": "snap-42",
                    "proposed_request": {
                        "method": "POST",
                        "path": "/api/orders",
                        "json": {"sku": "A1", "qty": 2},
                    },
                    "proposed_assert": preserved_assert,
                    "draft_path": str(tmp_path / "drafts" / "patch_create_order_snap-42.json"),
                    "red_green_verified": True,
                    "reason": "保留全部原断言并完成桩验证",
                }
            },
        ]
    )
    res = AgentLoopRunner().run_heal(ctx, "create_order", model=model)
    assert res.status == "completed"
    assert [t["tool"] for t in res.tool_trace] == ["run_case_stub", "propose_case_patch"]
    draft_file = tmp_path / "drafts" / "patch_create_order_snap-42.json"
    assert draft_file.exists()
    draft = json.loads(draft_file.read_text(encoding="utf-8"))
    assert draft["requires_human_approval"] is True
    assert draft["snapshot_id"] == "snap-42"


def test_max_turns_exceeded_degrades_gracefully(tmp_path):
    ctx = _sample_context(tmp_path)
    # 连续两轮都只调工具不收敛，max_turns=1 触发优雅降级
    model = DeterministicMockModel(
        turns=[
            {"tool_calls": [{"name": "get_execution_summary", "arguments": {}}]},
            {"tool_calls": [{"name": "get_execution_summary", "arguments": {}}]},
        ]
    )
    res = AgentLoopRunner().run_rca(ctx, mode="react", max_turns=1, model=model)
    assert res.status == "degraded"
    assert "max_turns_exceeded" in (res.degraded_reason or "")


# ---------- 5. CoordinatorAgent 原生 Handoff ----------


def test_coordinator_handoffs_to_rca_agent(tmp_path):
    ctx = _sample_context(tmp_path)
    model = DeterministicMockModel(
        turns=[
            {"tool_calls": [{"name": "transfer_to_rcaagent", "arguments": {}}]},
            {
                "json": {
                    "snapshot_id": "snap-42",
                    "category": "TEST_DATA",
                    "confidence": "M",
                    "verdict": "由 Coordinator 移交 RCA 完成分析",
                    "evidence_refs": ["handoff:CoordinatorAgent->RCAAgent"],
                    "recommended_action": "observe",
                    "degraded": False,
                }
            },
        ]
    )
    res = AgentLoopRunner().run_coordinator(ctx, "帮我定位这次失败的根因", model=model)
    assert res.status == "completed"
    assert res.agent_name == "RCAAgent"
    assert res.handoffs == [{"from": "CoordinatorAgent", "to": "RCAAgent"}]
    assert res.output["category"] == "TEST_DATA"


# ---------- 6. CLI ah agent rca 离线集成 ----------


def test_cli_agent_rca_offline_json(monkeypatch, capsys):
    monkeypatch.setenv("LLMOFF", "1")
    monkeypatch.setenv("AH_LOCAL_OBS", "0")
    code = cli_main(["agent", "rca", "demo", "--snapshot", "snap-cli-1", "--json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "completed"
    assert payload["snapshot_id"] == "snap-cli-1"
    assert payload["output"]["degraded"] is True

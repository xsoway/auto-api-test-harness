"""OpenAI Agents SDK Sandbox Agents 集成离线单测（UnixLocalSandboxClient + LLMOFF）。

覆盖：
1. Manifest 声明式挂载（project / drafts / memories / openapi / failure_bundle）与敏感环境变量过滤。
2. Capabilities 组合（Filesystem / Shell / Compaction / 延迟加载 Skills / Memory）。
3. SandboxRunConfig 本地后端与未知后端拦截。
4. 真实 UnixLocalSandboxClient + SandboxAuthorAgent / SandboxHealAgent 端到端闭环与 Guardrail 生效。
5. ``ah agent sandbox author`` CLI 离线执行。
"""

from __future__ import annotations

import json

import pytest

from ah.agent_loop import (
    AgentLoopRunner,
    DeterministicMockModel,
    build_project_manifest,
    build_sandbox_capabilities,
    build_sandbox_run_config,
)
from ah.cli import main as cli_main
from ah.harness.loader import Case
from ah.harness.tools import HarnessToolContext


def test_build_project_manifest_mounts_workspace_and_strips_secrets(tmp_path):
    spec = tmp_path / "openapi.yaml"
    spec.write_text("openapi: 3.0.3\npaths: {}\n", encoding="utf-8")
    bundle = tmp_path / "bundle.json"
    bundle.write_text('{"snapshot_id": "s1"}', encoding="utf-8")

    manifest = build_project_manifest(
        tmp_path,
        openapi_path=spec,
        failure_bundle_path=bundle,
        include_memory=True,
        extra_env={
            "SAFE_FLAG": "yes",
            "OPENAI_API_KEY": "sk-must-not-leak",
            "PROD_TOKEN": "tok-123",
            "DB_PASSWORD": "pwd",
        },
    )
    assert set(manifest.entries.keys()) >= {
        "project",
        "drafts",
        "memories",
        "openapi.yaml",
        "failure_bundle.json",
    }
    assert (tmp_path / "drafts").is_dir()
    assert (tmp_path / "memories").is_dir()
    env = {k: v.value.value for k, v in manifest.environment.value.items()}
    assert env["LLMOFF"] == "1"
    assert env["AH_RUN_LIVE"] == "0"
    assert env["SAFE_FLAG"] == "yes"
    assert "OPENAI_API_KEY" not in env
    assert "PROD_TOKEN" not in env
    assert "DB_PASSWORD" not in env


def test_build_sandbox_capabilities_and_run_config(tmp_path):
    caps = build_sandbox_capabilities(enable_skills=True, enable_memory=True)
    cap_types = [c.type for c in caps]
    assert "filesystem" in cap_types
    assert "shell" in cap_types
    assert "compaction" in cap_types
    assert "skills" in cap_types
    assert "memory" in cap_types

    cfg = build_sandbox_run_config(backend="local", snapshot_dir=tmp_path / "snaps")
    assert cfg.sandbox is not None
    assert cfg.sandbox.snapshot is not None

    with pytest.raises(ValueError, match="unsupported sandbox backend"):
        build_sandbox_run_config(backend="unknown")  # type: ignore[arg-type]


def test_sandbox_author_runs_real_local_sandbox_and_enforces_guardrail(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "ok.yaml").write_text("name: ok\n", encoding="utf-8")
    ctx = HarnessToolContext(
        snapshot_id="sb-snap-1",
        project_dir=tmp_path,
        openapi_paths={"/api/orders"},
        drafts_dir=tmp_path / "drafts",
    )

    # 1) 真实启动 UnixLocalSandboxClient 并通过 exec_command 巡检工作区，最后输出合规草案
    ok_model = DeterministicMockModel(
        turns=[
            {"tool_calls": [{"name": "exec_command", "arguments": {"command": "ls project"}}]},
            {
                "json": {
                    "case_name": "create_order_insufficient_stock",
                    "method": "POST",
                    "path": "/api/orders",
                    "request": {"method": "POST", "path": "/api/orders", "json": {"qty": 999}},
                    "assert_": {"status_code": 409, "jsonpath": {"$.code": "OUT_OF_STOCK"}},
                    "tags": ["data:synthetic"],
                    "modeling_notes": ["库存阈值待与业务确认"],
                }
            },
        ]
    )
    res = AgentLoopRunner().run_sandbox_author(
        ctx,
        "为 POST /api/orders 补充库存不足用例",
        backend="local",
        enable_memory=False,
        model=ok_model,
    )
    assert res.status == "completed"
    assert res.agent_name == "SandboxAuthorAgent"
    assert any(t["tool"] == "exec_command" for t in res.tool_trace)
    assert res.output["path"] == "/api/orders"

    # 2) SandboxAuthorAgent 同样受 anti_hallucination_case_guardrail 约束
    bad_model = DeterministicMockModel(
        turns=[
            {
                "json": {
                    "case_name": "ghost_case",
                    "method": "GET",
                    "path": "/api/ghost",
                    "request": {"method": "GET", "path": "/api/ghost"},
                    "assert_": {"status_code": 200, "jsonpath": {"$.ok": True}},
                    "tags": [],
                    "modeling_notes": [],
                }
            }
        ]
    )
    blocked = AgentLoopRunner().run_sandbox_author(
        ctx,
        "生成用例",
        backend="local",
        enable_memory=False,
        model=bad_model,
    )
    assert blocked.status == "blocked"
    assert "hallucinated path" in (blocked.degraded_reason or "")


def test_sandbox_heal_blocks_assertion_weakening(tmp_path):
    case = Case(
        name="pay_order",
        request={"method": "POST", "path": "/api/pay", "json": {"order_id": "O1"}},
        assert_={"status_code": 200, "jsonpath": {"$.code": 0, "$.paid": True}},
    )
    ctx = HarnessToolContext(
        snapshot_id="sb-snap-2",
        project_dir=tmp_path,
        cases={"pay_order": case},
        drafts_dir=tmp_path / "drafts",
    )
    weak_model = DeterministicMockModel(
        turns=[
            {
                "json": {
                    "case_name": "pay_order",
                    "snapshot_id": "sb-snap-2",
                    "proposed_request": {"method": "POST", "path": "/api/pay"},
                    "proposed_assert": {"status_code": 200},
                    "draft_path": "",
                    "red_green_verified": True,
                    "reason": "删掉了业务 jsonpath 断言",
                }
            }
        ]
    )
    res = AgentLoopRunner().run_sandbox_heal(
        ctx,
        "pay_order",
        backend="local",
        enable_memory=False,
        model=weak_model,
    )
    assert res.status == "blocked"
    assert "deleted entire jsonpath assertions block" in (res.degraded_reason or "")


def test_cli_agent_sandbox_author_offline_json(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("LLMOFF", "1")
    monkeypatch.setenv("AH_LOCAL_OBS", "0")
    (tmp_path / "data").mkdir()
    code = cli_main(
        [
            "agent",
            "sandbox",
            "author",
            str(tmp_path),
            "补充健康检查用例",
            "--no-memory",
            "--snapshot",
            "snap-sb-cli",
            "--json",
        ]
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "completed"
    assert payload["agent_name"] == "SandboxAuthorAgent"
    assert payload["snapshot_id"] == "snap-sb-cli"

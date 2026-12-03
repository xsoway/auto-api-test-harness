"""统一 AgentLoop 执行器：支持 ``react`` 与 ``pipeline`` 双模式与优雅降级。"""

from __future__ import annotations

import asyncio
from typing import Iterable, Literal, Optional

from agents import (
    Agent,
    InputGuardrailTripwireTriggered,
    MaxTurnsExceeded,
    Model,
    OutputGuardrailTripwireTriggered,
    RunConfig,
    Runner,
)

from ah.harness.tools import HarnessToolContext

from .agents import (
    build_author_agent,
    build_coordinator_agent,
    build_heal_agent,
    build_rca_agent,
)
from .hooks import HarnessRunHooks
from .runtime import build_model
from .schemas import AgentLoopResult

LoopMode = Literal["react", "pipeline"]


class AgentLoopRunner:
    """封装 OpenAI Agents SDK ``Runner.run`` 的 Harness 级运行器。

    - ``react`` 模式：允许多轮工具调用（受 ``max_turns`` 预算限制）。
    - ``pipeline`` 模式：0 工具单次结构化推理（``max_turns=1``，节省 token）。
    - 拦截 ``MaxTurnsExceeded`` 与 Input/Output Guardrail tripwire，输出结构化
      ``AgentLoopResult(status="degraded"|"blocked")``，不向调用方抛未受控异常。
    """

    def __init__(self, *, default_max_turns: int = 8) -> None:
        self.default_max_turns = max(1, int(default_max_turns))

    async def run_async(
        self,
        agent: Agent[HarnessToolContext],
        prompt: str,
        *,
        context: HarnessToolContext,
        mode: LoopMode = "react",
        max_turns: Optional[int] = None,
        run_config: Optional[RunConfig] = None,
    ) -> AgentLoopResult:
        hooks = HarnessRunHooks()
        turns_budget = 1 if mode == "pipeline" else (max_turns or self.default_max_turns)
        try:
            result = await Runner.run(
                agent,
                prompt,
                context=context,
                max_turns=turns_budget,
                hooks=hooks,
                run_config=run_config,
            )
            final_out = result.final_output
            if hasattr(final_out, "model_dump"):
                final_out = final_out.model_dump()
            return AgentLoopResult(
                status="completed",
                mode=mode,
                agent_name=getattr(result.last_agent, "name", agent.name),
                snapshot_id=context.snapshot_id,
                output=final_out,
                turns=hooks.turns,
                tool_trace=hooks.tool_trace,
                handoffs=hooks.handoffs,
            )
        except InputGuardrailTripwireTriggered as exc:
            info = getattr(exc.guardrail_result.output, "output_info", {})
            return AgentLoopResult(
                status="blocked",
                mode=mode,
                agent_name=agent.name,
                snapshot_id=context.snapshot_id,
                degraded_reason=f"input_guardrail_blocked: {info}",
                turns=hooks.turns,
                tool_trace=hooks.tool_trace,
                handoffs=hooks.handoffs,
            )
        except OutputGuardrailTripwireTriggered as exc:
            info = getattr(exc.guardrail_result.output, "output_info", {})
            return AgentLoopResult(
                status="blocked",
                mode=mode,
                agent_name=agent.name,
                snapshot_id=context.snapshot_id,
                degraded_reason=f"output_guardrail_blocked: {info}",
                turns=hooks.turns,
                tool_trace=hooks.tool_trace,
                handoffs=hooks.handoffs,
            )
        except MaxTurnsExceeded as exc:
            return AgentLoopResult(
                status="degraded",
                mode=mode,
                agent_name=agent.name,
                snapshot_id=context.snapshot_id,
                degraded_reason=f"max_turns_exceeded ({turns_budget}): {exc}",
                turns=hooks.turns,
                tool_trace=hooks.tool_trace,
                handoffs=hooks.handoffs,
            )

    def run_sync(
        self,
        agent: Agent[HarnessToolContext],
        prompt: str,
        *,
        context: HarnessToolContext,
        mode: LoopMode = "react",
        max_turns: Optional[int] = None,
        run_config: Optional[RunConfig] = None,
    ) -> AgentLoopResult:
        return asyncio.run(
            self.run_async(
                agent,
                prompt,
                context=context,
                mode=mode,
                max_turns=max_turns,
                run_config=run_config,
            )
        )

    def run_rca(
        self,
        context: HarnessToolContext,
        prompt: str = "请基于当前快照查证失败根因并输出 RCAReport。",
        *,
        mode: LoopMode = "react",
        max_turns: int = 6,
        allowed_tools: Optional[Iterable[str]] = None,
        model: Optional[Model] = None,
    ) -> AgentLoopResult:
        m = model or build_model(
            "strong",
            default_mock_text=(
                f'{{"snapshot_id": "{context.snapshot_id}", "category": "INDETERMINATE", '
                '"confidence": "L", "verdict": "LLMOFF 离线确定性兜底", '
                '"evidence_refs": [], "recommended_action": "human_review", "degraded": true}'
            ),
        )
        agent = build_rca_agent(m, mode=mode, allowed_tools=allowed_tools)
        return self.run_sync(agent, prompt, context=context, mode=mode, max_turns=max_turns)

    def run_heal(
        self,
        context: HarnessToolContext,
        case_name: str,
        prompt: Optional[str] = None,
        *,
        mode: LoopMode = "react",
        max_turns: int = 8,
        allowed_tools: Optional[Iterable[str]] = None,
        model: Optional[Model] = None,
    ) -> AgentLoopResult:
        case = context.cases.get(case_name)
        orig_assert = dict(case.assert_ or {}) if case else {}
        orig_req = dict(case.request or {}) if case else {}
        import json

        default_payload = json.dumps(
            {
                "case_name": case_name,
                "snapshot_id": context.snapshot_id,
                "proposed_request": orig_req,
                "proposed_assert": orig_assert,
                "draft_path": "",
                "red_green_verified": False,
                "reason": "LLMOFF 离线确定性兜底，未修改用例",
            },
            ensure_ascii=False,
        )
        m = model or build_model("strong", default_mock_text=default_payload)
        agent = build_heal_agent(m, mode=mode, allowed_tools=allowed_tools)
        task = prompt or f"请诊断并尝试自愈失败用例 {case_name!r}，保留原有业务断言。"
        return self.run_sync(agent, task, context=context, mode=mode, max_turns=max_turns)

    def run_author(
        self,
        context: HarnessToolContext,
        prompt: str,
        *,
        mode: LoopMode = "react",
        max_turns: int = 6,
        allowed_tools: Optional[Iterable[str]] = None,
        model: Optional[Model] = None,
    ) -> AgentLoopResult:
        m = model or build_model("strong")
        agent = build_author_agent(m, mode=mode, allowed_tools=allowed_tools)
        return self.run_sync(agent, prompt, context=context, mode=mode, max_turns=max_turns)

    def run_coordinator(
        self,
        context: HarnessToolContext,
        prompt: str,
        *,
        mode: LoopMode = "react",
        max_turns: int = 10,
        model: Optional[Model] = None,
    ) -> AgentLoopResult:
        m = model or build_model("strong")
        agent = build_coordinator_agent(m, mode=mode)
        return self.run_sync(agent, prompt, context=context, mode=mode, max_turns=max_turns)

    def run_sandbox_author(
        self,
        context: HarnessToolContext,
        prompt: str,
        *,
        backend: Literal["local", "docker"] = "local",
        openapi_path: Optional[str] = None,
        skills_dir: Optional[str] = None,
        enable_memory: bool = True,
        snapshot_dir: Optional[str] = None,
        max_turns: int = 10,
        model: Optional[Model] = None,
    ) -> AgentLoopResult:
        import json

        from .sandbox import (
            build_project_manifest,
            build_sandbox_author_agent,
            build_sandbox_run_config,
        )

        proj = context.project_dir or context.resolved_drafts_dir().parent
        manifest = build_project_manifest(
            proj, openapi_path=openapi_path, include_memory=enable_memory
        )
        run_cfg = build_sandbox_run_config(
            backend=backend, manifest=manifest, snapshot_dir=snapshot_dir
        )
        default_path = next(iter(sorted(context.openapi_paths)), "/health")
        default_payload = json.dumps(
            {
                "case_name": "sandbox_draft_case",
                "method": "GET",
                "path": default_path,
                "request": {"method": "GET", "path": default_path},
                "assert_": {"status_code": 200, "jsonpath": {"$.ok": True}},
                "tags": ["data:synthetic"],
                "modeling_notes": ["LLMOFF 离线确定性沙箱兜底草案"],
            },
            ensure_ascii=False,
        )
        m = model or build_model("strong", default_mock_text=default_payload)
        agent = build_sandbox_author_agent(
            m, manifest=manifest, skills_dir=skills_dir, enable_memory=enable_memory
        )
        return self.run_sync(
            agent, prompt, context=context, mode="react", max_turns=max_turns, run_config=run_cfg
        )

    def run_sandbox_heal(
        self,
        context: HarnessToolContext,
        case_name: str,
        prompt: Optional[str] = None,
        *,
        backend: Literal["local", "docker"] = "local",
        failure_bundle_path: Optional[str] = None,
        skills_dir: Optional[str] = None,
        enable_memory: bool = True,
        snapshot_dir: Optional[str] = None,
        max_turns: int = 10,
        model: Optional[Model] = None,
    ) -> AgentLoopResult:
        import json

        from .sandbox import (
            build_project_manifest,
            build_sandbox_heal_agent,
            build_sandbox_run_config,
        )

        proj = context.project_dir or context.resolved_drafts_dir().parent
        manifest = build_project_manifest(
            proj, failure_bundle_path=failure_bundle_path, include_memory=enable_memory
        )
        run_cfg = build_sandbox_run_config(
            backend=backend, manifest=manifest, snapshot_dir=snapshot_dir
        )
        case = context.cases.get(case_name)
        default_payload = json.dumps(
            {
                "case_name": case_name,
                "snapshot_id": context.snapshot_id,
                "proposed_request": dict(case.request or {}) if case else {},
                "proposed_assert": dict(case.assert_ or {}) if case else {},
                "draft_path": "",
                "red_green_verified": False,
                "reason": "LLMOFF 离线确定性沙箱兜底，未修改原用例",
            },
            ensure_ascii=False,
        )
        m = model or build_model("strong", default_mock_text=default_payload)
        agent = build_sandbox_heal_agent(
            m, manifest=manifest, skills_dir=skills_dir, enable_memory=enable_memory
        )
        task = prompt or f"请在沙箱中诊断并尝试自愈失败用例 {case_name!r}，保留全部原有业务断言。"
        return self.run_sync(
            agent, task, context=context, mode="react", max_turns=max_turns, run_config=run_cfg
        )

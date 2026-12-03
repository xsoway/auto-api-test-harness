"""基于 OpenAI Agents Python SDK 的专职测试 Agent 工厂。

- ``build_rca_agent``：证据索引式根因定位（5 类枚举 + 快照证据引用护栏）。
- ``build_heal_agent``：带红绿验证与「禁删断言」护栏的自愈提案 Agent。
- ``build_author_agent``：契约/缺口驱动补测用例生成（反幻觉 + 业务断言护栏）。
- ``build_coordinator_agent``：意图分派与原生 Handoffs 协调器。
"""

from __future__ import annotations

from typing import Any, Iterable, Optional

from agents import Agent, AgentOutputSchema, Model

from ah.harness.tools import (
    AUTHOR_TOOLS,
    HEAL_TOOLS,
    RCA_TOOLS,
    HarnessToolContext,
    narrow_tools,
)

from .guardrails import (
    anti_hallucination_case_guardrail,
    assertion_preservation_guardrail,
    evidence_citation_guardrail,
    secret_input_guardrail,
)
from .schemas import AuthorProposal, HealProposal, RCAReport

_RCA_INSTRUCTIONS = (
    "You are an API Test Root Cause Analysis (RCA) Agent. "
    "Investigate the failure strictly within the current snapshot_id using your tools. "
    "Classify into one of SUT_BUG, TEST_SCRIPT, TEST_DATA, ENV_ISSUE, INDETERMINATE. "
    "Keep verdict <= 60 characters and cite concrete evidence_refs from tool outputs. "
    "Never stitch evidence from other runs. Only propose defects via create_defect_draft."
)

_HEAL_INSTRUCTIONS = (
    "You are an API Test Self-Healing Agent. "
    "Inspect the failure bundle and case definition, verify fixes via run_case_stub "
    "(red-green proof), and persist proposals via propose_case_patch. "
    "NEVER delete or weaken existing business assertions (status/jsonpath/schema). "
    "If the failure is a real SUT_BUG, do not weaken assertions."
)

_AUTHOR_INSTRUCTIONS = (
    "You are an API Test Authoring Agent. "
    "Design high-signal API test cases strictly grounded in the OpenAPI contract. "
    "Every case MUST include at least one body/business assertion (not status_code only). "
    "List any unverified preconditions explicitly in modeling_notes instead of guessing."
)

_COORDINATOR_INSTRUCTIONS = (
    "You are the Auto API Test Harness Coordinator. "
    "Route failure diagnosis to RCAAgent, script self-healing to HealAgent, "
    "and new case authoring to AuthorAgent via handoffs."
)


def build_rca_agent(
    model: Model,
    *,
    mode: str = "react",
    allowed_tools: Optional[Iterable[str]] = None,
) -> Agent[HarnessToolContext]:
    """构造证据索引式 RCA Agent（``pipeline`` 模式强制 0 工具）。"""
    tools = [] if mode == "pipeline" else narrow_tools(RCA_TOOLS, allowed_tools)
    return Agent[HarnessToolContext](
        name="RCAAgent",
        handoff_description="负责对当前快照中的失败步骤做证据索引式根因分析与 5 类归因。",
        instructions=_RCA_INSTRUCTIONS,
        model=model,
        tools=tools,
        output_type=RCAReport,
        input_guardrails=[secret_input_guardrail],
        output_guardrails=[evidence_citation_guardrail],
    )


def build_heal_agent(
    model: Model,
    *,
    mode: str = "react",
    allowed_tools: Optional[Iterable[str]] = None,
) -> Agent[HarnessToolContext]:
    """构造自愈提案 Agent（强制挂载禁删断言 OutputGuardrail）。"""
    tools = [] if mode == "pipeline" else narrow_tools(HEAL_TOOLS, allowed_tools)
    return Agent[HarnessToolContext](
        name="HealAgent",
        handoff_description="负责针对脚本问题提出自愈补丁、用桩重跑验证并写入 drafts/ 草案。",
        instructions=_HEAL_INSTRUCTIONS,
        model=model,
        tools=tools,
        output_type=AgentOutputSchema(HealProposal, strict_json_schema=False),
        input_guardrails=[secret_input_guardrail],
        output_guardrails=[assertion_preservation_guardrail],
    )


def build_author_agent(
    model: Model,
    *,
    mode: str = "react",
    allowed_tools: Optional[Iterable[str]] = None,
) -> Agent[HarnessToolContext]:
    """构造补测生成 Agent（强制挂载反幻觉 + 机械门禁 OutputGuardrail）。"""
    tools = [] if mode == "pipeline" else narrow_tools(AUTHOR_TOOLS, allowed_tools)
    return Agent[HarnessToolContext](
        name="AuthorAgent",
        handoff_description="负责基于接口契约与覆盖缺口生成符合机械门禁的补测用例草案。",
        instructions=_AUTHOR_INSTRUCTIONS,
        model=model,
        tools=tools,
        output_type=AgentOutputSchema(AuthorProposal, strict_json_schema=False),
        input_guardrails=[secret_input_guardrail],
        output_guardrails=[anti_hallucination_case_guardrail],
    )


def build_coordinator_agent(
    model: Model,
    *,
    rca_agent: Optional[Agent[HarnessToolContext]] = None,
    heal_agent: Optional[Agent[HarnessToolContext]] = None,
    author_agent: Optional[Agent[HarnessToolContext]] = None,
    mode: str = "react",
) -> Agent[HarnessToolContext]:
    """构造顶层协调 Agent，通过 OpenAI Agents SDK 原生 Handoffs 分派专职子 Agent。"""
    sub_agents: list[Any] = [
        rca_agent or build_rca_agent(model, mode=mode),
        heal_agent or build_heal_agent(model, mode=mode),
        author_agent or build_author_agent(model, mode=mode),
    ]
    return Agent[HarnessToolContext](
        name="CoordinatorAgent",
        instructions=_COORDINATOR_INSTRUCTIONS,
        model=model,
        handoffs=sub_agents,
        input_guardrails=[secret_input_guardrail],
    )

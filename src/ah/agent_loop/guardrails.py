"""OpenAI Agents SDK InputGuardrail / OutputGuardrail 实现。

硬性护栏：
1. ``secret_input_guardrail``：拦截明文 Bearer Token / ``sk-...`` / 密钥泄露进提示词。
2. ``evidence_citation_guardrail``（RCAAgent）：强制同快照 ``snapshot_id`` 与非空证据引用。
3. ``assertion_preservation_guardrail``（HealAgent）：严禁自愈提案删除或弱化原有断言。
4. ``anti_hallucination_case_guardrail``（AuthorAgent）：校验路径存在于契约且含业务断言。
"""

from __future__ import annotations

import re
from typing import Any

from agents import (
    Agent,
    GuardrailFunctionOutput,
    InputGuardrail,
    OutputGuardrail,
    RunContextWrapper,
)

from ah.harness.loader import Case
from ah.harness.tools import HarnessToolContext
from ah.quality.health import check_case_mechanical_gate

_SECRET_PATTERNS = (
    re.compile(r"Bearer\s+[A-Za-z0-9._\-]{16,}", re.IGNORECASE),
    re.compile(r"\bsk-[A-Za-z0-9]{16,}\b"),
    re.compile(r"\b(?:api_key|secret_key|password)\s*[:=]\s*['\"]?[A-Za-z0-9._\-]{10,}", re.I),
)


def _flatten_input_text(user_input: Any) -> str:
    if isinstance(user_input, str):
        return user_input
    if isinstance(user_input, list):
        parts = []
        for item in user_input:
            if isinstance(item, dict):
                parts.append(str(item.get("content", "")))
            else:
                parts.append(str(item))
        return "\n".join(parts)
    return str(user_input or "")


async def _check_secret_input(
    ctx: RunContextWrapper[HarnessToolContext],
    agent: Agent[Any],
    user_input: Any,
) -> GuardrailFunctionOutput:
    text = _flatten_input_text(user_input)
    for pat in _SECRET_PATTERNS:
        if pat.search(text):
            return GuardrailFunctionOutput(
                output_info={"reason": "detected plaintext secret in agent input"},
                tripwire_triggered=True,
            )
    return GuardrailFunctionOutput(output_info={"ok": True}, tripwire_triggered=False)


secret_input_guardrail = InputGuardrail(
    guardrail_function=_check_secret_input,
    name="secret_input_guardrail",
)


async def _check_rca_evidence(
    ctx: RunContextWrapper[HarnessToolContext],
    agent: Agent[Any],
    agent_output: Any,
) -> GuardrailFunctionOutput:
    hctx = ctx.context
    snap = str(getattr(agent_output, "snapshot_id", "") or "")
    degraded = bool(getattr(agent_output, "degraded", False))
    refs = list(getattr(agent_output, "evidence_refs", None) or [])

    if hctx.snapshot_id and snap != hctx.snapshot_id:
        return GuardrailFunctionOutput(
            output_info={
                "reason": f"RCA snapshot_id mismatch: {snap!r} != {hctx.snapshot_id!r}"
            },
            tripwire_triggered=True,
        )
    if not degraded and not refs:
        return GuardrailFunctionOutput(
            output_info={"reason": "RCA report missing evidence_refs (not marked degraded)"},
            tripwire_triggered=True,
        )
    return GuardrailFunctionOutput(output_info={"ok": True}, tripwire_triggered=False)


evidence_citation_guardrail = OutputGuardrail(
    guardrail_function=_check_rca_evidence,
    name="evidence_citation_guardrail",
)


def _assertions_weakened(
    original: dict[str, Any],
    proposed: dict[str, Any],
) -> list[str]:
    """检测修复提案是否删除了原有断言键或原有 jsonpath 业务检查项。"""
    if not original:
        return []
    violations: list[str] = []
    for key in ("status", "status_code", "schema", "equals", "contains", "body"):
        if key in original and key not in proposed:
            # 允许 status <-> status_code 等价写法
            if key == "status" and "status_code" in proposed:
                continue
            if key == "status_code" and "status" in proposed:
                continue
            violations.append(f"deleted assertion key: {key}")

    orig_jp = original.get("jsonpath")
    if isinstance(orig_jp, dict) and orig_jp:
        prop_jp = proposed.get("jsonpath")
        if not isinstance(prop_jp, dict):
            violations.append("deleted entire jsonpath assertions block")
        else:
            for path in orig_jp:
                if path not in prop_jp:
                    violations.append(f"deleted jsonpath assertion: {path}")
    return violations


async def _check_assertion_preservation(
    ctx: RunContextWrapper[HarnessToolContext],
    agent: Agent[Any],
    agent_output: Any,
) -> GuardrailFunctionOutput:
    case_name = str(getattr(agent_output, "case_name", "") or "")
    proposed_assert = getattr(agent_output, "proposed_assert", None) or {}
    original_case = ctx.context.cases.get(case_name)
    if original_case is None:
        return GuardrailFunctionOutput(output_info={"ok": True}, tripwire_triggered=False)

    violations = _assertions_weakened(original_case.assert_ or {}, proposed_assert)
    if violations:
        return GuardrailFunctionOutput(
            output_info={"reason": "; ".join(violations), "violations": violations},
            tripwire_triggered=True,
        )
    return GuardrailFunctionOutput(output_info={"ok": True}, tripwire_triggered=False)


assertion_preservation_guardrail = OutputGuardrail(
    guardrail_function=_check_assertion_preservation,
    name="assertion_preservation_guardrail",
)


async def _check_author_anti_hallucination(
    ctx: RunContextWrapper[HarnessToolContext],
    agent: Agent[Any],
    agent_output: Any,
) -> GuardrailFunctionOutput:
    hctx = ctx.context
    path = str(getattr(agent_output, "path", "") or "")
    method = str(getattr(agent_output, "method", "GET") or "GET")
    if hctx.openapi_paths and path not in hctx.openapi_paths:
        return GuardrailFunctionOutput(
            output_info={"reason": f"hallucinated path not in OpenAPI contract: {path!r}"},
            tripwire_triggered=True,
        )

    req = dict(getattr(agent_output, "request", None) or {})
    req.setdefault("method", method)
    req.setdefault("path", path)
    candidate = Case(
        name=str(getattr(agent_output, "case_name", "") or ""),
        request=req,
        assert_=dict(getattr(agent_output, "assert_", None) or {}),
        tags=list(getattr(agent_output, "tags", None) or []),
    )
    gate = check_case_mechanical_gate(candidate, required_tags=("assert-valid",))
    if not gate.passed:
        return GuardrailFunctionOutput(
            output_info={"reason": "; ".join(gate.reasons), "missing": gate.missing_tags},
            tripwire_triggered=True,
        )
    return GuardrailFunctionOutput(output_info={"ok": True}, tripwire_triggered=False)


anti_hallucination_case_guardrail = OutputGuardrail(
    guardrail_function=_check_author_anti_hallucination,
    name="anti_hallucination_case_guardrail",
)

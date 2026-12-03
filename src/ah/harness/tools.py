"""确定性 Harness 工具网关（OpenAI Agents SDK ``@function_tool`` 封装）。

所有工具按三层权限严格隔离：
- **L0 只读查证**：``get_execution_summary`` / ``get_failure_bundle`` /
  ``get_case_definition`` / ``query_history_runs`` / ``check_case_gate``。
- **L1 受控执行**：``run_case_stub``（隔离上下文 + 桩客户端，返回三字段验真回执）。
- **L2 提案写操作**：``propose_case_patch`` / ``create_defect_draft``
  （仅向 ``drafts/`` 写入草案 JSON，绝不直接覆写用例库或外部工单系统）。

同时提供 :func:`narrow_tools`，保证运行时权限配置只能从代码定义集合中**收窄**，
绝不能动态扩权。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional

from agents import RunContextWrapper, function_tool

from ah.core.orchestrator import run_single
from ah.core.receipt import build_verification_receipt, verify_bundle_snapshot
from ah.harness.http import HTTPClient
from ah.harness.loader import Case
from ah.quality.health import check_case_mechanical_gate
from ah.utils.context import Context


@dataclass
class HarnessToolContext:
    """注入给 ``Runner.run(..., context=...)`` 的确定性 Harness 运行时上下文。"""

    snapshot_id: str
    project_dir: Optional[Path] = None
    receipt: dict[str, Any] = field(default_factory=dict)
    failure_bundles: list[dict[str, Any]] = field(default_factory=list)
    cases: dict[str, Case] = field(default_factory=dict)
    history_rows: list[dict[str, Any]] = field(default_factory=list)
    openapi_paths: set[str] = field(default_factory=set)
    drafts_dir: Optional[Path] = None
    report_dir: Optional[Path] = None
    client: Optional[HTTPClient] = None
    ctx: Context = field(default_factory=Context)

    def resolved_drafts_dir(self) -> Path:
        if self.drafts_dir is not None:
            return Path(self.drafts_dir)
        if self.project_dir is not None:
            return Path(self.project_dir) / "drafts"
        return Path("drafts")


def _json_str(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False)


# ───────────────────────── L0 只读查证工具 ─────────────────────────


@function_tool
def get_execution_summary(wrapper: RunContextWrapper[HarnessToolContext]) -> str:
    """获取当前快照的三字段验真回执摘要（状态、步骤/断言计数、证据指针）。"""
    hctx = wrapper.context
    summary = {
        "snapshot_id": hctx.snapshot_id,
        "receipt": hctx.receipt,
        "failure_bundle_count": len(hctx.failure_bundles),
        "loaded_cases": sorted(hctx.cases.keys()),
    }
    return _json_str(summary)


@function_tool
def get_failure_bundle(
    wrapper: RunContextWrapper[HarnessToolContext],
    step_name: str = "",
) -> str:
    """获取锁定在当前 snapshot_id 下的自包含失败包（拒绝跨快照拼接）。"""
    hctx = wrapper.context
    if not hctx.failure_bundles:
        return _json_str({"snapshot_id": hctx.snapshot_id, "found": False, "bundle": None})

    chosen = None
    if step_name:
        for b in hctx.failure_bundles:
            if str((b.get("failing_step") or {}).get("name", "")) == step_name:
                chosen = b
                break
    if chosen is None:
        chosen = hctx.failure_bundles[0]

    verify_bundle_snapshot(chosen, hctx.snapshot_id)
    return _json_str({"snapshot_id": hctx.snapshot_id, "found": True, "bundle": chosen})


@function_tool
def get_case_definition(
    wrapper: RunContextWrapper[HarnessToolContext],
    case_name: str,
) -> str:
    """读取指定名称的 YAML 用例定义（request / assert / extract / tags）。"""
    case = wrapper.context.cases.get(case_name)
    if case is None:
        return _json_str({"found": False, "case_name": case_name})
    return _json_str(
        {
            "found": True,
            "name": case.name,
            "request": case.request,
            "assert": case.assert_,
            "extract": case.extract,
            "tags": list(getattr(case, "tags", None) or []),
            "source_path": str(case.source_path or ""),
        }
    )


@function_tool
def query_history_runs(
    wrapper: RunContextWrapper[HarnessToolContext],
    case_name: str,
    limit: int = 5,
) -> str:
    """查询指定用例的近期历史结果，区分首次回归失败与长期慢性失败。"""
    rows = wrapper.context.history_rows[-max(1, min(limit, 50)) :]
    outcomes: list[dict[str, Any]] = []
    for row in rows:
        cases_map = row.get("cases") or {}
        if case_name in cases_map:
            outcomes.append(
                {
                    "run_time": row.get("run_time", ""),
                    "result": cases_map[case_name],
                }
            )
    return _json_str(
        {
            "case_name": case_name,
            "samples": len(outcomes),
            "ever_passed": any(o["result"] == "PASS" for o in outcomes),
            "history": outcomes,
        }
    )


@function_tool
def check_case_gate(
    wrapper: RunContextWrapper[HarnessToolContext],
    case_name: str,
) -> str:
    """对指定用例执行三项机械质量门禁（assert-valid / data-real / attributable）。"""
    case = wrapper.context.cases.get(case_name)
    if case is None:
        return _json_str({"found": False, "case_name": case_name})
    gate = check_case_mechanical_gate(case)
    return _json_str({"found": True, "case_name": case_name, "gate": gate.to_dict()})


# ───────────────────────── L1 受控执行工具 ─────────────────────────


@function_tool
def run_case_stub(
    wrapper: RunContextWrapper[HarnessToolContext],
    case_name: str,
    request_override_json: str = "",
    assert_override_json: str = "",
) -> str:
    """在隔离副本上下文中用桩客户端试跑单条用例，返回三字段验真回执。"""
    hctx = wrapper.context
    case = hctx.cases.get(case_name)
    if case is None:
        return _json_str({"found": False, "error": f"unknown case: {case_name}"})
    if hctx.client is None:
        return _json_str({"found": True, "executed": False, "error": "no stub client bound"})

    req = dict(case.request)
    if request_override_json.strip():
        override_req = json.loads(request_override_json)
        if isinstance(override_req, dict):
            req.update(override_req)
            # 不可更改身份字段 method/path
            req["method"] = case.request.get("method")
            req["path"] = case.request.get("path")

    asserts = dict(case.assert_ or {})
    if assert_override_json.strip():
        override_assert = json.loads(assert_override_json)
        if isinstance(override_assert, dict):
            asserts = override_assert

    trial_case = Case(
        name=case.name,
        request=req,
        extract=case.extract,
        assert_=asserts,
        vars_req=case.vars_req,
        vars_output=case.vars_output,
        auth=case.auth,
        llm_gen=case.llm_gen,
        on_failure=case.on_failure,
        scenario=case.scenario,
        order=case.order,
        source_path=case.source_path,
    )
    result = run_single(trial_case, hctx.ctx.copy(), hctx.client)
    receipt = build_verification_receipt([result], snapshot_id=hctx.snapshot_id)
    return _json_str(
        {
            "found": True,
            "executed": True,
            "succeeded": result.succeeded,
            "error": str(result.error) if result.error else "",
            "receipt": receipt,
        }
    )


# ───────────────────────── L2 提案型写工具 ─────────────────────────


@function_tool
def propose_case_patch(
    wrapper: RunContextWrapper[HarnessToolContext],
    case_name: str,
    patch_json: str,
    reason: str = "",
) -> str:
    """将修复提案写入 drafts/ 目录（绝不直接覆写原用例文件），返回草案路径。"""
    hctx = wrapper.context
    drafts = hctx.resolved_drafts_dir()
    drafts.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^a-zA-Z0-9._-]+", "_", case_name).strip("_") or "case"
    path = drafts / f"patch_{safe}_{hctx.snapshot_id}.json"
    parsed = json.loads(patch_json) if patch_json.strip() else {}
    payload = {
        "draft_type": "case_patch",
        "snapshot_id": hctx.snapshot_id,
        "case_name": case_name,
        "patch": parsed,
        "reason": reason,
        "requires_human_approval": True,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return _json_str({"saved": True, "draft_path": str(path), "requires_human_approval": True})


@function_tool
def create_defect_draft(
    wrapper: RunContextWrapper[HarnessToolContext],
    title: str,
    category: str,
    summary: str,
    evidence_refs_json: str = "[]",
) -> str:
    """生成缺陷单提案草案写入 drafts/（需人工确认后方可提单）。"""
    hctx = wrapper.context
    drafts = hctx.resolved_drafts_dir()
    drafts.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^a-zA-Z0-9._-]+", "_", title).strip("_")[:48] or "defect"
    path = drafts / f"defect_{safe}_{hctx.snapshot_id}.json"
    refs = json.loads(evidence_refs_json) if evidence_refs_json.strip() else []
    payload = {
        "draft_type": "defect",
        "snapshot_id": hctx.snapshot_id,
        "title": title,
        "category": category,
        "summary": summary,
        "evidence_refs": refs,
        "requires_human_approval": True,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return _json_str({"saved": True, "draft_path": str(path), "requires_human_approval": True})


# ───────────────────────── 工具分组与权限收窄 ─────────────────────────

READ_ONLY_TOOLS = [
    get_execution_summary,
    get_failure_bundle,
    get_case_definition,
    query_history_runs,
    check_case_gate,
]

RCA_TOOLS = [
    *READ_ONLY_TOOLS,
    create_defect_draft,
]

HEAL_TOOLS = [
    get_failure_bundle,
    get_case_definition,
    query_history_runs,
    check_case_gate,
    run_case_stub,
    propose_case_patch,
]

AUTHOR_TOOLS = [
    get_execution_summary,
    get_case_definition,
    check_case_gate,
    propose_case_patch,
]


def narrow_tools(
    base_tools: list[Any],
    allowed_names: Optional[Iterable[str]] = None,
) -> list[Any]:
    """运行时权限收窄：只能从 ``base_tools`` 取交集子集，绝不扩权。"""
    if allowed_names is None:
        return list(base_tools)
    allow = {str(n).strip() for n in allowed_names if str(n).strip()}
    return [t for t in base_tools if getattr(t, "name", "") in allow]

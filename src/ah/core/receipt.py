#!/usr/bin/env python
# -*- coding: utf-8 -*-
# @Time     : 2026/06/26 13:30
# @Filename : receipt.py
# @Author   : Alan_Hsu

"""面向编码 Agent 的「验真回执」VerificationReceipt。

对齐《让 AI 编码 Agent 自己跑回归》的三字段契约：

- 字段一（跑没跑完）：``status`` + ``started_at``/``ended_at``，
  Agent 用结束时间与它的最后一次提交比对，判断这次回归覆盖了哪一版代码。
- 字段二（过没过）：``steps`` 与 ``assertions`` 分开计数，
  并内嵌硬规则——**断言通过数为 0 时禁止返回 PASS，只能返回 UNVERIFIED**，
  把「零断言假通过」挡在 Agent 的决策之外。
- 字段三（证据在哪）：``evidence`` 提供可读回的报告/日志/trace 地址，
  Agent 失败时能把现场直接交给人工，而不是一句「失败了」。

本模块不依赖 LLM、零网络，``LLMOFF=1`` 下可安全复用。输入采用鸭子类型
（凡具备 ``verdict`` / ``assertions`` / ``status`` 的对象即可），因此
既能消费 :class:`ah.core.orchestrator.StepResult`，也能消费
:class:`ah.reporting.writer.ResultRecord`。
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

#: 回执可通过的判定：断言总数必须 > 0，且全过、无失败；否则不是 PASS。
_VERDICT_PASS = "PASS"
_VERDICT_FAIL = "FAIL"
_VERDICT_UNVERIFIED = "UNVERIFIED"
_VERDICT_BLOCKED = "BLOCKED"
_VERDICT_SKIP = "SKIP"
_VERDICT_ERROR = "ERROR"
_VERDICT_STALE = "STALE"
_VERDICT_NEEDS_HUMAN_REVIEW = "NEEDS_HUMAN_REVIEW"


class SnapshotMismatchError(ValueError):
    """跨快照拼接或快照标识不一致时抛出，防止 Agent 基于混杂上下文产生幻觉。"""


def _iso_now() -> str:
    """UTC ISO 时间（``YYYY-mm-ddTHH:MM:SSZ``），用于回执时间戳。"""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _verdict_of(result: Any) -> str:
    """把一个结果对象归一成回执判定的五态 verdict。

    STATUS/BLOCKED 优先（未执行）、UNVERIFIED（零断言/未验证）、
    FAIL（含断言失败或终态失败）、其余为通过候选。返回大写的回执判定值。
    """
    status = str(getattr(result, "status", "executed") or "executed")
    if status == "blocked":
        return _VERDICT_BLOCKED
    if status == "skipped":
        return _VERDICT_SKIP

    verdict = str(getattr(result, "verdict", "") or "")
    # 历史/手工结果没有 verdict 时退化为 label 推断（兼容 ResultRecord.from_dict）。
    label = str(getattr(result, "result", "") or "")
    if not verdict:
        if label in {"FAIL", "ERROR"}:
            verdict = "failed"
        elif label in {"PASS", "SKIP", "BLOCKED", "UNVERIFIED"}:
            verdict = {"PASS": "passed", "SKIP": "skipped",
                       "BLOCKED": "blocked", "UNVERIFIED": "unverified"}[label]
        elif not getattr(result, "succeeded", False):
            verdict = "failed"
        else:
            verdict = "unverified"

    assertions = list(getattr(result, "assertions", None) or [])
    if verdict == "blocked":
        return _VERDICT_BLOCKED
    if verdict == "skipped":
        return _VERDICT_SKIP
    if verdict == "failed":
        return _VERDICT_FAIL
    # 断言数单独核验：即使上层标 passed，零断言也按硬规则判「未验证」。
    if not assertions or not any(a.get("passed") for a in assertions):
        return _VERDICT_UNVERIFIED
    if any(not a.get("passed") for a in assertions):
        return _VERDICT_FAIL
    return _VERDICT_PASS


def _counts(results: List[Any], key: str) -> Dict[str, int]:
    """把结果列表按某个判定态聚合成 ``{total, passed, failed}``。

    ``key`` 决定怎么分类每条：断言（一条断言一条）或步骤（一个结果一态）。
    步骤侧的 passed/failed 用 :func:`_verdict_of` 得到；断言侧从每条
    断言的 ``passed`` 布尔直接数。
    """
    out = {"total": 0, "passed": 0, "failed": 0}
    if key == "steps":
        for r in results:
            v = _verdict_of(r)
            out["total"] += 1
            if v == _VERDICT_PASS:
                out["passed"] += 1
            elif v in {_VERDICT_FAIL, _VERDICT_ERROR}:
                out["failed"] += 1
    elif key == "assertions":
        for r in results:
            for a in (getattr(r, "assertions", None) or []):
                out["total"] += 1
                if bool(a.get("passed")):
                    out["passed"] += 1
                else:
                    out["failed"] += 1
    return out


def build_verification_receipt(
    results: List[Any],
    *,
    execution_id: str = "",
    snapshot_id: str = "",
    environment: str = "",
    started_at: str = "",
    ended_at: str = "",
    evidence: Optional[Dict[str, str]] = None,
    commit_sha: str = "",
) -> Dict[str, Any]:
    """构建一次回归的机器可读「验真回执」。

    :param results: 本次执行的各步骤/用例结果（鸭子类型，见模块 docstring）。
    :param execution_id: 执行 ID（缺省按结束时间戳自动生成）。
    :param snapshot_id: 快照锁定 ID（缺省复用 execution_id，供失败包强绑定）。
    :param environment: 环境标记（如 test/prod），区分 staging 与生产结论。
    :param started_at: 本次回归开始时间（ISO）；缺省用最早一条结果的开始时间。
    :param ended_at: 本次回归结束时间（ISO）；缺省用最晚一条的结束时间/当前时间。
    :param evidence: 证据地址映射（如 report_md/report_html/report_json/run_log/trace_url）。
    :param commit_sha: 被验证的代码 commit（供 Agent 与 ended_at 交叉印证）。
    :return: 符合三字段契约的字典，可直接 ``json.dumps`` 输出给 Agent。
    """
    steps = _counts(results, "steps")
    assertions = _counts(results, "assertions")

# ---- 判定主结果：先看断言，再看步骤 ----
    # 通过的门槛：所有步骤都真通过（passed == total），且至少有一条通过断言
    # （断言通过数为 0 → 只能「未验证」，绝不「通过」）。
    all_steps_passed = (
        steps["total"] > 0 and steps["passed"] == steps["total"] and steps["failed"] == 0
    )
    has_positive_assertions = assertions["total"] > 0
    no_assertion_failure = assertions["failed"] == 0

    if steps["total"] == 0:
        status = "not_executed"
        verdict = _VERDICT_SKIP
    elif all_steps_passed and has_positive_assertions and no_assertion_failure:
        verdict = _VERDICT_PASS
        status = "completed"
    elif not has_positive_assertions and not any(
        _verdict_of(r) in {_VERDICT_FAIL, _VERDICT_BLOCKED, _VERDICT_ERROR}
        for r in results
    ):
        # 硬规则：一条断言都没有（且无明确失败）→ 只能是「未验证」，不是「通过」。
        verdict = _VERDICT_UNVERIFIED
        status = "completed"
    else:
        verdict = _VERDICT_FAIL
        status = "completed"

    resolved_started = started_at or _earliest_start(results)
    resolved_ended = ended_at or _latest_end(results) or _iso_now()
    resolved_exec_id = execution_id or f"run-{resolved_ended}"
    resolved_snapshot = snapshot_id or resolved_exec_id

    return {
        "receipt_schema": "verification-receipt/1",
        "execution_id": resolved_exec_id,
        "snapshot_id": resolved_snapshot,
        "environment": environment,
        "status": status,
        "verdict": verdict,
        "started_at": resolved_started,
        "ended_at": resolved_ended,
        "steps": steps,
        "assertions": assertions,
        "commit": commit_sha,
        "evidence": evidence or {},
    }


def _parse_iso_dt(value: str) -> Optional[datetime]:
    """解析 ISO-8601 时间串（兼容 ``Z`` 与无时区时间，无时区按 UTC 归一）。"""
    raw = str(value or "").strip()
    if not raw:
        return None
    normalized = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _has_retrievable_evidence(evidence: Any) -> bool:
    """至少存在一条非空可读回的证据路径/链接。"""
    if not isinstance(evidence, dict):
        return False
    for val in evidence.values():
        if isinstance(val, str) and val.strip():
            return True
        if isinstance(val, (list, tuple)) and any(str(item).strip() for item in val):
            return True
    return False


def validate_receipt(
    receipt: Dict[str, Any],
    *,
    commit_at: str = "",
    require_evidence_on_fail: bool = True,
) -> Dict[str, Any]:
    """对验真回执执行 3 类「假通过 / 完整性」检测器。

    1. ``zero_assertion_pass``：回执宣称 PASS 但 ``assertions.passed == 0`` → 降级 ``UNVERIFIED``。
    2. ``stale_result``：给定 ``commit_at`` 且 ``ended_at < commit_at`` → 降级 ``STALE``。
    3. ``missing_failure_evidence``：失败回执缺少任何可读回证据指针 → 降级 ``NEEDS_HUMAN_REVIEW``。
    """
    orig_verdict = str(receipt.get("verdict") or "")
    effective_verdict = orig_verdict
    flags: List[str] = []
    reasons: List[str] = []

    assertions = receipt.get("assertions") or {}
    assertions_passed = int(assertions.get("passed", 0) or 0)
    assertions_total = int(assertions.get("total", 0) or 0)

    if orig_verdict == _VERDICT_PASS and (assertions_passed <= 0 or assertions_total <= 0):
        flags.append("zero_assertion_pass")
        reasons.append("verdict=PASS 但通过断言数为 0，触发零断言假通过拦截")
        effective_verdict = _VERDICT_UNVERIFIED

    if commit_at:
        ended_dt = _parse_iso_dt(str(receipt.get("ended_at") or ""))
        commit_dt = _parse_iso_dt(commit_at)
        if ended_dt is not None and commit_dt is not None and ended_dt < commit_dt:
            flags.append("stale_result")
            reasons.append(
                f"回执结束时间 {receipt.get('ended_at')} 早于代码提交时间 {commit_at}，结果陈旧"
            )
            effective_verdict = _VERDICT_STALE

    if (
        require_evidence_on_fail
        and orig_verdict in {_VERDICT_FAIL, _VERDICT_ERROR}
        and not _has_retrievable_evidence(receipt.get("evidence"))
    ):
        flags.append("missing_failure_evidence")
        reasons.append("失败回执缺少可读回的证据路径/链接，降级为人工复核")
        if effective_verdict == orig_verdict:
            effective_verdict = _VERDICT_NEEDS_HUMAN_REVIEW

    return {
        "valid": len(flags) == 0,
        "original_verdict": orig_verdict,
        "effective_verdict": effective_verdict,
        "flags": flags,
        "reasons": reasons,
    }


def _response_excerpt(result: Any, max_chars: int = 800) -> str:
    """提取单步响应体截断摘要（兼容 StepResult / ResultRecord）。"""
    resp = getattr(result, "response", None)
    if resp is not None:
        text = getattr(resp, "text", None)
        if isinstance(text, str):
            return text[:max_chars]
    body = getattr(result, "response_body", None) or getattr(result, "body", None)
    return str(body)[:max_chars] if body else ""


def _step_summary(result: Any, index: int) -> Dict[str, Any]:
    """构建相邻步骤的轻量摘要（同快照上下文）。"""
    req = getattr(result, "request_detail", None)
    if not isinstance(req, dict):
        req = getattr(result, "request", None) or {}
    return {
        "index": index,
        "name": str(getattr(result, "name", "") or f"step-{index}"),
        "status": str(getattr(result, "status", "executed") or "executed"),
        "verdict": _verdict_of(result),
        "status_code": getattr(result, "status_code", None),
        "request": req if isinstance(req, dict) else {},
        "started_at": str(getattr(result, "started_at", "") or ""),
        "ended_at": str(getattr(result, "ended_at", "") or ""),
    }


def build_failure_bundle(
    results: List[Any],
    *,
    failure_index: int,
    snapshot_id: str,
    execution_id: str = "",
    environment: str = "",
    evidence: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """构建绑定单一 ``snapshot_id`` 的自包含失败包（Snapshot-Locked Failure Bundle）。

    打包失败步、相邻前后步、请求/响应摘要、失败断言与证据指针；禁止跨次运行拼装。
    """
    if not str(snapshot_id or "").strip():
        raise ValueError("snapshot_id must be a non-empty string")
    if failure_index < 0 or failure_index >= len(results):
        raise IndexError(f"failure_index {failure_index} out of range (len={len(results)})")

    step = results[failure_index]
    assertions = list(getattr(step, "assertions", None) or [])
    failed_assertions = [a for a in assertions if not bool(a.get("passed"))]
    error_obj = getattr(step, "error", None)
    error_text = (
        str(error_obj)
        if error_obj is not None
        else str(getattr(step, "failure_msg", "") or "")
    )
    req = getattr(step, "request_detail", None)
    if not isinstance(req, dict):
        req = getattr(step, "request", None) or {}

    return {
        "bundle_schema": "failure-bundle/1",
        "snapshot_id": snapshot_id,
        "execution_id": execution_id or snapshot_id,
        "environment": environment,
        "created_at": _iso_now(),
        "failing_step": {
            "index": failure_index,
            "name": str(getattr(step, "name", "") or f"step-{failure_index}"),
            "status": str(getattr(step, "status", "executed") or "executed"),
            "verdict": _verdict_of(step),
            "error": error_text,
            "reason": str(getattr(step, "reason", "") or ""),
            "status_code": getattr(step, "status_code", None),
            "request": req if isinstance(req, dict) else {},
            "response_excerpt": _response_excerpt(step),
            "assertions": assertions,
            "failed_assertions": failed_assertions,
            "started_at": str(getattr(step, "started_at", "") or ""),
            "ended_at": str(getattr(step, "ended_at", "") or ""),
            "case_source": str(getattr(step, "source_path", "") or ""),
        },
        "adjacent_steps": {
            "previous": _step_summary(results[failure_index - 1], failure_index - 1)
            if failure_index > 0
            else None,
            "next": _step_summary(results[failure_index + 1], failure_index + 1)
            if failure_index + 1 < len(results)
            else None,
        },
        "evidence": dict(evidence or {}),
    }


def verify_bundle_snapshot(bundle: Dict[str, Any], expected_snapshot_id: str) -> None:
    """强校验失败包归属的 ``snapshot_id``，不一致立即抛 :class:`SnapshotMismatchError`。"""
    actual = str(bundle.get("snapshot_id") or "")
    if not actual or actual != expected_snapshot_id:
        raise SnapshotMismatchError(
            f"snapshot mismatch: bundle has {actual!r}, expected {expected_snapshot_id!r}"
        )


def merge_bundle_evidence(
    bundle: Dict[str, Any],
    extra_evidence: Dict[str, str],
    *,
    source_snapshot_id: str,
) -> Dict[str, Any]:
    """向失败包追加证据指针，强制校验来源快照一致，拒绝跨运行拼接。"""
    expected = str(bundle.get("snapshot_id") or "")
    if not expected or source_snapshot_id != expected:
        raise SnapshotMismatchError(
            f"refuse cross-snapshot evidence merge: source={source_snapshot_id!r}, "
            f"bundle={expected!r}"
        )
    merged = dict(bundle)
    ev = dict(bundle.get("evidence") or {})
    ev.update(extra_evidence)
    merged["evidence"] = ev
    return merged


def write_failure_bundles(
    results: List[Any],
    *,
    output_dir: str | Path,
    snapshot_id: str,
    execution_id: str = "",
    environment: str = "",
    evidence: Optional[Dict[str, str]] = None,
) -> List[str]:
    """为本次运行中所有失败步骤落盘快照锁定失败包 JSON，返回可读回文件路径列表。"""
    out_dir = Path(output_dir)
    written: List[str] = []
    for idx, r in enumerate(results):
        if _verdict_of(r) not in {_VERDICT_FAIL, _VERDICT_ERROR}:
            continue
        out_dir.mkdir(parents=True, exist_ok=True)
        bundle = build_failure_bundle(
            results,
            failure_index=idx,
            snapshot_id=snapshot_id,
            execution_id=execution_id,
            environment=environment,
            evidence=evidence,
        )
        raw_name = str(getattr(r, "name", "") or f"step-{idx}")
        safe_name = re.sub(r"[^a-zA-Z0-9._-]+", "_", raw_name).strip("_") or f"step-{idx}"
        path = out_dir / f"failure_bundle_{idx}_{safe_name}.json"
        path.write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8")
        written.append(str(path))
    return written


def _earliest_start(results: List[Any]) -> str:
    """取所有结果里最早的非空 started_at；都缺省返回空串。"""
    vals = [str(r.started_at) for r in results if getattr(r, "started_at", "")]
    return min(vals) if vals else ""


def _latest_end(results: List[Any]) -> str:
    """取所有结果里最晚的非空 ended_at；都缺省返回空串。"""
    vals = [str(r.ended_at) for r in results if getattr(r, "ended_at", "")]
    return max(vals) if vals else ""

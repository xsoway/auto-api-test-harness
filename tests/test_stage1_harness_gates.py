"""阶段 1 Harness 契约与机械门禁单测。

覆盖：
1. 三字段回执增强（snapshot_id）与 3 类假通过/完整性检测器（validate_receipt）。
2. 快照锁定自包含失败包（build_failure_bundle / verify_bundle_snapshot /
   merge_bundle_evidence / write_failure_bundles）与跨快照拼接拦截。
3. YAML 用例三项机械门禁（check_case_mechanical_gate）。
4. Pytest 插件 --strict-review / --strict-review-fail-on-skip 端到端门禁。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from ah.core.orchestrator import StepResult
from ah.core.receipt import (
    SnapshotMismatchError,
    build_failure_bundle,
    build_verification_receipt,
    merge_bundle_evidence,
    validate_receipt,
    verify_bundle_snapshot,
    write_failure_bundles,
)
from ah.harness.loader import Case
from ah.quality.health import check_case_mechanical_gate


def _step(
    name: str = "step",
    *,
    verdict: str = "passed",
    status: str = "executed",
    assertions: tuple[bool, ...] = (True,),
    started: str = "2026-12-03T10:00:00Z",
    ended: str = "2026-12-03T10:00:05Z",
    error: Exception | None = None,
) -> StepResult:
    return StepResult(
        name=name,
        succeeded=verdict == "passed",
        status=status,
        verdict=verdict,
        assertions=[{"type": "eq", "passed": p} for p in assertions],
        started_at=started,
        ended_at=ended,
        error=error,
    )


# ---------- 1. 三字段回执 + 假通过检测器 ----------


def test_receipt_includes_snapshot_id_default_and_override():
    results = [_step()]
    r_default = build_verification_receipt(results, execution_id="exec-001")
    assert r_default["snapshot_id"] == "exec-001"

    r_custom = build_verification_receipt(
        results, execution_id="exec-001", snapshot_id="snap-abc"
    )
    assert r_custom["snapshot_id"] == "snap-abc"


def test_validate_receipt_clean_pass():
    receipt = build_verification_receipt(
        [_step(ended="2026-12-03T10:05:00Z")],
        evidence={"report_md": "/tmp/report.md"},
    )
    res = validate_receipt(receipt, commit_at="2026-12-03T10:00:00Z")
    assert res["valid"] is True
    assert res["effective_verdict"] == "PASS"
    assert res["flags"] == []


def test_validate_receipt_detects_zero_assertion_false_pass():
    tampered = {
        "verdict": "PASS",
        "assertions": {"total": 0, "passed": 0, "failed": 0},
        "ended_at": "2026-12-03T10:05:00Z",
        "evidence": {},
    }
    res = validate_receipt(tampered)
    assert res["valid"] is False
    assert "zero_assertion_pass" in res["flags"]
    assert res["effective_verdict"] == "UNVERIFIED"


def test_validate_receipt_detects_stale_result():
    receipt = build_verification_receipt([_step(ended="2026-12-03T09:59:59Z")])
    res = validate_receipt(receipt, commit_at="2026-12-03T10:00:00Z")
    assert res["valid"] is False
    assert "stale_result" in res["flags"]
    assert res["effective_verdict"] == "STALE"


def test_validate_receipt_detects_missing_failure_evidence():
    failed_receipt = build_verification_receipt(
        [_step(verdict="failed", assertions=(False,), error=AssertionError("boom"))],
        evidence={},
    )
    res = validate_receipt(failed_receipt)
    assert res["valid"] is False
    assert "missing_failure_evidence" in res["flags"]
    assert res["effective_verdict"] == "NEEDS_HUMAN_REVIEW"

    with_ev = build_verification_receipt(
        [_step(verdict="failed", assertions=(False,), error=AssertionError("boom"))],
        evidence={"report_md": "/tmp/fail.md"},
    )
    res_ok = validate_receipt(with_ev)
    assert res_ok["valid"] is True
    assert res_ok["effective_verdict"] == "FAIL"


# ---------- 2. 快照锁定自包含失败包 ----------


def test_failure_bundle_captures_adjacent_steps_and_blocks_cross_snapshot():
    steps = [
        _step("login", verdict="passed", assertions=(True,)),
        _step(
            "create-order",
            verdict="failed",
            assertions=(True, False),
            error=AssertionError("500"),
        ),
        _step("get-order", verdict="blocked", status="blocked", assertions=()),
    ]
    bundle = build_failure_bundle(
        steps,
        failure_index=1,
        snapshot_id="snap-100",
        environment="staging",
        evidence={"report_json": "/tmp/r.json"},
    )
    assert bundle["bundle_schema"] == "failure-bundle/1"
    assert bundle["snapshot_id"] == "snap-100"
    assert bundle["failing_step"]["name"] == "create-order"
    assert len(bundle["failing_step"]["failed_assertions"]) == 1
    assert bundle["adjacent_steps"]["previous"]["name"] == "login"
    assert bundle["adjacent_steps"]["next"]["name"] == "get-order"

    verify_bundle_snapshot(bundle, "snap-100")
    with pytest.raises(SnapshotMismatchError):
        verify_bundle_snapshot(bundle, "snap-999")

    merged = merge_bundle_evidence(
        bundle, {"trace": "/tmp/trace.json"}, source_snapshot_id="snap-100"
    )
    assert merged["evidence"]["trace"] == "/tmp/trace.json"

    with pytest.raises(SnapshotMismatchError):
        merge_bundle_evidence(
            bundle, {"trace": "/tmp/other.json"}, source_snapshot_id="snap-200"
        )


def test_write_failure_bundles_persists_only_failed_steps(tmp_path):
    steps = [
        _step("ok-step", verdict="passed", assertions=(True,)),
        _step(
            "bad step/1",
            verdict="failed",
            assertions=(False,),
            error=AssertionError("mismatch"),
        ),
    ]
    paths = write_failure_bundles(
        steps,
        output_dir=tmp_path / "bundles",
        snapshot_id="snap-write-1",
        environment="test",
    )
    assert len(paths) == 1
    data = json.loads((tmp_path / "bundles" / "failure_bundle_1_bad_step_1.json").read_text())
    assert data["snapshot_id"] == "snap-write-1"
    assert data["failing_step"]["name"] == "bad step/1"


# ---------- 3. YAML 用例三项机械门禁 ----------


def test_yaml_case_mechanical_gate_passes_and_rejects_green_shell():
    good_case = Case(
        name="create_order_deducts_stock",
        request={"method": "POST", "path": "/api/orders", "json": {"sku": "A1", "qty": 1}},
        assert_={"status_code": 200, "jsonpath": {"$.code": 0, "$.data.stock_after": 9}},
    )
    good = check_case_mechanical_gate(good_case)
    assert good.passed is True
    assert good.missing_tags == []

    green_shell = Case(
        name="/api/health",
        request={"method": "GET", "path": "/api/health"},
        assert_={"status_code": 200},
    )
    bad = check_case_mechanical_gate(green_shell)
    assert bad.passed is False
    assert set(bad.missing_tags) == {"assert-valid", "data-real", "attributable"}

    tagged_get = Case(
        name="list_orders_returns_items",
        request={"method": "GET", "path": "/api/orders"},
        assert_={"status_code": 200, "jsonpath": {"$.items": []}},
        tags=["data:prod-sample"],
    )
    assert check_case_mechanical_gate(tagged_get).passed is True


# ---------- 4. Pytest 插件 --strict-review 端到端 ----------


def _run_pytest_subprocess(test_file, *extra_args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["LLMOFF"] = "1"
    env["AH_LOCAL_OBS"] = "0"
    env["AH_TRACE_ENABLED"] = "0"
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "-p",
        "no:cacheprovider",
        str(test_file),
        *extra_args,
    ]
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def test_plugin_strict_review_gate_skips_and_fails_on_skip(tmp_path):
    sample = tmp_path / "test_sample_gate.py"
    sample.write_text(
        "import pytest\n\n"
        "@pytest.mark.review('assert-valid', 'data-real', 'attributable')\n"
        "def test_reviewed():\n"
        "    assert 1 + 1 == 2\n\n"
        "def test_unreviewed():\n"
        "    assert True\n",
        encoding="utf-8",
    )

    # 1) 默认模式：向后兼容，两条都跑且全过。
    default_run = _run_pytest_subprocess(sample)
    assert default_run.returncode == 0
    assert "2 passed" in default_run.stdout

    # 2) --strict-review：未标注用例被机械门禁 skip，已标注用例通过。
    strict_run = _run_pytest_subprocess(sample, "--strict-review")
    assert strict_run.returncode == 0
    assert "1 passed" in strict_run.stdout
    assert "1 skipped" in strict_run.stdout

    # 3) --strict-review --strict-review-fail-on-skip：存在缺失标签 skip → 退出码 4 阻断 CI。
    hard_gate = _run_pytest_subprocess(sample, "--strict-review", "--strict-review-fail-on-skip")
    assert hard_gate.returncode == 4

"""故障注入 Agent Eval Harness 回归验证（独立 Evaluator 校验 100% 缺陷检出率）。"""

from __future__ import annotations

from ah.agent_loop.eval import EVAL_DATASET_VERSION, run_fault_injected_eval_suite


def test_fault_injected_eval_suite_achieves_full_detection(tmp_path):
    scorecard = run_fault_injected_eval_suite(tmp_path, min_detection_rate=1.0)
    data = scorecard.to_dict()
    assert data["dataset_version"] == EVAL_DATASET_VERSION
    assert data["total"] == 7
    assert data["detected"] == 7
    assert data["missed"] == 0
    assert data["detection_rate"] == 1.0
    assert data["passed"] is True

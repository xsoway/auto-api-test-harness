# ruff: noqa: E501
"""Paper & Anchor 暖纸锚青 8 标签页统一报告模板与视图模型。

严格对齐 ``agent-eval-report`` 规范：
- 视觉主题：Paper & Anchor 暖纸色基底（``#faf7f1`` / ``#fffdfa`` / ``#f3efe7`` / ``#f7f4ed``）
  与锚青主色（``#0e6e63``），5 级语义标题色（``#1d345c`` / ``#52377a`` / ``#0e6e63`` /
  ``#ce5567`` / ``#9c6b1e``），全程零纯黑/深炭黑底色，支持 ``@media print`` 导出 PDF。
- 固定 8 标签页信息架构：
  1. 概览（``tab-overview``）
  2. 测试结论（``tab-conclusion``）
  3. 测试设计（``tab-design``）
  4. 指标统计（``tab-metrics``）
  5. 状态流图（``tab-flow``，驱动 ``window.__FLOWS__``）
  6. 用例判定（``tab-cases``，搜索 / 筛选 / UTF-8 BOM CSV 导出）
  7. 调度监控 & 日志（``tab-trace``，暖纸垂直时间轴 + ``window.__TRACES__``）
  8. 下一步（``tab-next``，5 项准出清单 + P0/P1/P2 路线图 + 复测命令）
- 内联 SVG 图表：判定分布环形图、断言密度柱状图、端到端延迟分布图（含 P50/P95 标尺）、
  失败归因柱状图。
- 100% 离线自包含（``<head>`` 零外链 ``<link>`` / ``<script>``）。
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from ah.core.receipt import build_verification_receipt, validate_receipt


def _load_agent_loop_logs(report_dir: str | Path | None, limit: int = 20) -> list[dict[str, Any]]:
    """从 report_dir/llm_detail.jsonl 读取 AgentLoop 运行日志（缺失返回空列表，零网络）。"""
    if not report_dir:
        return []
    path = Path(report_dir) / "llm_detail.jsonl"
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
                if isinstance(rec, dict):
                    rows.append(rec)
            except json.JSONDecodeError:
                continue
    except OSError:
        return []
    return rows[-limit:]


def _svg_donut_chart(passed: int, failed: int, unverified: int, skipped: int) -> str:
    """生成判定分布内联 SVG 环形图（Paper & Anchor 语义色）。"""
    total = max(1, passed + failed + unverified + skipped)
    segments = [
        ("PASS", passed, "#286442"),
        ("FAIL", failed, "#a12e3b"),
        ("UNVERIFIED", unverified, "#b97722"),
        ("SKIPPED", skipped, "#b5ada3"),
    ]
    r = 46.0
    circ = 2.0 * math.pi * r
    offset = 0.0
    circles = [
        f'<circle cx="64" cy="64" r="{r}" fill="none" stroke="#f3efe7" stroke-width="14"/>'
    ]
    for _label, val, color in segments:
        if val <= 0:
            continue
        dash = circ * (val / total)
        circles.append(
            f'<circle cx="64" cy="64" r="{r}" fill="none" stroke="{color}" '
            f'stroke-width="14" stroke-dasharray="{dash:.2f} {circ:.2f}" '
            f'stroke-dashoffset="{-offset:.2f}" transform="rotate(-90 64 64)"/>'
        )
        offset += dash
    eff_denom = passed + failed
    rate_txt = f"{round(passed / eff_denom * 100)}%" if eff_denom > 0 else "N/A"
    legend_rows = []
    for idx, (label, val, color) in enumerate(segments):
        y = 28 + idx * 24
        legend_rows.append(
            f'<rect x="148" y="{y - 10}" width="10" height="10" rx="2" fill="{color}"/>'
            f'<text x="164" y="{y - 1}" font-size="12" fill="#3d3730">{label}</text>'
            f'<text x="275" y="{y - 1}" font-size="12" font-family="Menlo,Consolas,monospace" '
            f'text-anchor="end" fill="#665f54">{val}</text>'
        )
    return (
        '<svg viewBox="0 0 300 128" width="100%" height="128" role="img" '
        'aria-label="判定分布环形图">'
        + "".join(circles)
        + f'<text x="64" y="61" text-anchor="middle" font-size="18" font-weight="700" '
        f'font-family="Menlo,Consolas,monospace" fill="#1d345c">{rate_txt}</text>'
        + '<text x="64" y="77" text-anchor="middle" font-size="10" fill="#857d70">有效通过率</text>'
        + "".join(legend_rows)
        + "</svg>"
    )


def _svg_assert_bars(assert_density: dict[str, Any], total: int) -> str:
    """生成断言覆盖分级内联 SVG 横向柱状图。"""
    denom = max(1, total)
    rows = [
        ("高密度 (≥3)", int(assert_density.get("high", 0) or 0), "#0e6e63"),
        ("中密度 (1-2)", int(assert_density.get("medium", 0) or 0), "#254e78"),
        ("零断言 (0)", int(assert_density.get("none", 0) or 0), "#b97722"),
    ]
    parts = []
    for idx, (label, val, color) in enumerate(rows):
        y = 18 + idx * 34
        w = round((val / denom) * 140, 1)
        parts.append(
            f'<text x="4" y="{y + 12}" font-size="12" fill="#3d3730">{label}</text>'
            f'<rect x="108" y="{y}" width="140" height="16" rx="4" fill="#f4f2ee"/>'
            f'<rect x="108" y="{y}" width="{w}" height="16" rx="4" fill="{color}"/>'
            f'<text x="292" y="{y + 12}" text-anchor="end" font-size="12" '
            f'font-family="Menlo,Consolas,monospace" fill="#665f54">{val}/{total}</text>'
        )
    return (
        '<svg viewBox="0 0 300 128" width="100%" height="128" role="img" '
        'aria-label="断言密度柱状图">'
        + "".join(parts)
        + "</svg>"
    )


def _svg_latency_bars(interface_health: dict[str, Any]) -> str:
    """生成紧凑横向延迟分布内联 SVG 图（避免竖柱过大占屏）。"""
    buckets = list(interface_health.get("buckets") or [])[:5]
    if not buckets:
        buckets = [{"label": "<5ms", "count": 0, "pct": 0}]
    max_cnt = max(1, max(int(b.get("count", 0) or 0) for b in buckets))
    row_h = 17
    height = len(buckets) * row_h + 6
    parts = []
    for idx, b in enumerate(buckets):
        cnt = int(b.get("count", 0) or 0)
        y = 4 + idx * row_h
        w = round((cnt / max_cnt) * 210, 1) if cnt > 0 else 0
        parts.append(
            f'<text x="0" y="{y + 10}" font-size="10.5" '
            f'font-family="Menlo,Consolas,monospace" fill="#665f54">{b.get("label", "")}</text>'
            f'<rect x="76" y="{y + 3}" width="210" height="7" rx="3.5" fill="#f3efe7"/>'
            f'<rect x="76" y="{y + 3}" width="{w}" height="7" rx="3.5" fill="#0e6e63"/>'
            f'<text x="356" y="{y + 10}" text-anchor="end" font-size="10.5" '
            f'font-family="Menlo,Consolas,monospace" fill="#3d3730">{cnt}</text>'
        )
    return (
        f'<svg viewBox="0 0 360 {height}" style="width:100%;max-width:440px;height:auto;'
        f'display:block;margin:2px 0 10px" role="img" aria-label="延迟分布柱状图">'
        + "".join(parts)
        + "</svg>"
    )


def _svg_failure_buckets(fail_buckets: Any) -> str:
    """生成失败归因分类内联 SVG 条形图（兼容 dict / list[tuple] / list[dict]）。"""
    items: list[tuple[str, int]] = []
    if isinstance(fail_buckets, dict):
        items = [(str(k), int(v)) for k, v in fail_buckets.items()]
    elif isinstance(fail_buckets, list):
        for entry in fail_buckets:
            if isinstance(entry, (list, tuple)) and len(entry) >= 2:
                items.append((str(entry[0]), int(entry[1])))
            elif isinstance(entry, dict):
                label = str(entry.get("label") or entry.get("name") or entry.get("category") or "unknown")
                items.append((label, int(entry.get("count", 0) or 0)))
    items = items[:5]
    if not items:
        return (
            '<svg viewBox="0 0 320 124" width="100%" height="124" role="img" '
            'aria-label="失败归因分布">'
            '<rect x="12" y="38" width="296" height="44" rx="6" fill="#f6ffed" '
            'stroke="#b7eb8f"/>'
            '<text x="160" y="65" text-anchor="middle" font-size="13" fill="#286442">'
            "本轮 0 失败 · 无异常归因分布</text></svg>"
        )
    max_v = max(1, max(int(v) for _, v in items))
    parts = []
    for idx, (cat, val) in enumerate(items):
        y = 14 + idx * 21
        w = round((int(val) / max_v) * 150, 1)
        parts.append(
            f'<text x="4" y="{y + 11}" font-size="11.5" fill="#3d3730">{cat[:14]}</text>'
            f'<rect x="122" y="{y}" width="150" height="14" rx="3" fill="#f4f2ee"/>'
            f'<rect x="122" y="{y}" width="{w}" height="14" rx="3" fill="#a12e3b"/>'
            f'<text x="312" y="{y + 11}" text-anchor="end" font-size="11.5" '
            f'font-family="Menlo,Consolas,monospace" fill="#a12e3b">{val}</text>'
        )
    return (
        '<svg viewBox="0 0 320 124" width="100%" height="124" role="img" '
        'aria-label="失败归因分布">'
        + "".join(parts)
        + "</svg>"
    )


def _build_flows_and_traces(
    render_results: list[dict[str, Any]],
    snapshot_id: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """构建符合规范契约的 ``window.__FLOWS__`` 与 ``window.__TRACES__`` 数据。"""
    flows: list[dict[str, Any]] = []
    traces: list[dict[str, Any]] = []
    for idx, r in enumerate(render_results):
        name = str(r.get("name", f"case-{idx}"))
        res = str(r.get("result", "PASS"))
        dur_ms = round(float(r.get("duration", 0.0) or 0.0) * 1000.0, 2)
        req = r.get("request") or {}
        resp = r.get("response") or {}
        asserts = list(r.get("assertions") or [])
        fail_msg = str(r.get("failure_msg") or "")
        verdict = (
            "FAIL"
            if res in {"FAIL", "ERROR"}
            else ("UNVERIFIED" if not asserts else "PASS")
        )
        req_desc = (
            f"{str(req.get('method', 'GET')).upper()} {req.get('path', '')}"
            if req
            else "pytest 执行节点"
        )
        resp_desc = (
            f"HTTP {resp.get('status_code')}" if resp.get("status_code") is not None else "无 HTTP 响应体"
        )
        assert_status = (
            "fail"
            if res in {"FAIL", "ERROR"}
            else ("pending" if not asserts else "pass")
        )
        nodes = [
            {
                "id": f"n-{idx}-req",
                "stage": "request",
                "label": "请求发送",
                "desc": req_desc,
                "status": "pass",
                "evidence": req_desc,
                "reason": "",
                "events": [f"dispatch {req_desc}"],
                "detail": {"request": req},
                "duration_ms": round(dur_ms * 0.3, 2),
            },
            {
                "id": f"n-{idx}-resp",
                "stage": "response",
                "label": "响应接收",
                "desc": resp_desc,
                "status": "fail" if (resp.get("status_code") or 200) >= 500 else "pass",
                "evidence": resp_desc,
                "reason": fail_msg if (resp.get("status_code") or 200) >= 500 else "",
                "events": [f"received {resp_desc}"],
                "detail": {"status_code": resp.get("status_code"), "excerpt": str(resp.get("text") or "")[:300]},
                "duration_ms": round(dur_ms * 0.5, 2),
            },
            {
                "id": f"n-{idx}-assert",
                "stage": "assert",
                "label": "断言门禁",
                "desc": f"{len(asserts)} 条断言" if asserts else "0 条断言 (UNVERIFIED)",
                "status": assert_status,
                "evidence": f"assertions={len(asserts)}",
                "reason": fail_msg or ("缺少结构化断言" if not asserts else ""),
                "events": [f"evaluated {len(asserts)} assertions"],
                "detail": {"assertions": asserts, "failure_msg": fail_msg},
                "duration_ms": round(dur_ms * 0.2, 2),
            },
        ]
        key = f"{name}#0"
        flows.append(
            {
                "key": key,
                "case_id": name,
                "trial_index": 0,
                "verdict": verdict,
                "duration_ms": dur_ms,
                "nodes": nodes,
            }
        )
        timeline = [
            {"kind": "start", "title": "调度启动", "detail": f"snapshot={snapshot_id} · case={name}", "ms": 0},
            {"kind": "step", "title": f"执行请求 · {req_desc}", "detail": resp_desc, "ms": dur_ms},
            {
                "kind": "error" if verdict == "FAIL" else ("warn" if verdict == "UNVERIFIED" else "eval"),
                "title": f"门禁判定 · {verdict}",
                "detail": fail_msg or f"评估断言 {len(asserts)} 条",
                "ms": dur_ms,
            },
            {"kind": "done", "title": "调度完成", "detail": f"耗时 {dur_ms} ms", "ms": dur_ms},
        ]
        traces.append(
            {
                "key": key,
                "case_id": name,
                "trial_index": 0,
                "trace_id": str(r.get("trace_id") or f"{snapshot_id}-{idx}"),
                "verdict": verdict,
                "duration_ms": dur_ms,
                "steps": nodes,
                "evaluators": [
                    {"name": "AssertionGate", "verdict": verdict, "count": len(asserts)}
                ],
                "timeline": timeline,
            }
        )
    return flows, traces


def build_v2_report_extras(
    results: list[Any],
    *,
    render_results: list[dict[str, Any]],
    run_time: str,
    target: str,
    passed: int,
    failed: int,
    total: int,
    flaky_count: int,
    assert_density: dict[str, Any],
    execution_counts: dict[str, Any],
    interface_health: dict[str, Any],
    fail_buckets: dict[str, int],
    llm_enabled: bool,
    unverified_count: int,
    capabilities: dict[str, Any],
    report_dir: str | Path | None = None,
) -> dict[str, Any]:
    """为 Paper & Anchor 8 标签页报告计算裁决、三栏指标、SVG 图表与流图/轨迹数据。"""
    snapshot_id = f"run-{run_time.replace(' ', 'T').replace(':', '')}"
    receipt = build_verification_receipt(
        results,
        execution_id=snapshot_id,
        snapshot_id=snapshot_id,
        environment=target or "local",
        evidence={"report_md": "report.md", "report_json": "report.json", "report_html": "report.html"},
    )
    receipt_check = validate_receipt(receipt, require_evidence_on_fail=False)

    zero_assert_count = int(assert_density.get("none", 0) or 0)
    total_asserts = int(assert_density.get("total_asserts", 0) or 0)
    unverified_steps = int(execution_counts.get("unverified", 0) or 0)
    skipped_steps = int(execution_counts.get("skipped", 0) or 0)
    blocked_steps = int(execution_counts.get("blocked", 0) or 0)

    # 严格遵守缺数据纪律：不把 UNVERIFIED/SKIPPED 折算为有效通过率
    verified_passed = max(0, passed - unverified_steps) if unverified_steps <= passed else 0
    if failed > 0 or blocked_steps > 0:
        verdict = "BLOCK"
        verdict_label = f"存在 {failed} 条失败 / {blocked_steps} 条阻塞，禁止放行"
        verdict_cls = "fail"
    elif total == 0:
        verdict = "REVIEW"
        verdict_label = "未执行任何用例（Not Executed）"
        verdict_cls = "pending"
    elif total_asserts == 0 or unverified_steps == total:
        verdict = "REVIEW"
        verdict_label = "步骤全绿但 0 条结构化断言，按三字段契约判为 UNVERIFIED（需补齐断言）"
        verdict_cls = "pending"
    elif unverified_count > 0 or flaky_count > 0:
        verdict = "REVIEW"
        verdict_label = f"存在 {unverified_count} 条语义待复核 / {flaky_count} 条抖动，需人工确认"
        verdict_cls = "pending"
    else:
        verdict = "PASS"
        verdict_label = "全部步骤、业务断言与硬门禁均通过"
        verdict_cls = "pass"

    is_local_target = any(
        h in (target or "")
        for h in ("127.0.0.1", "localhost", "stub.local", "example.test", "example.com")
    )
    if not llm_enabled and is_local_target:
        boundary_mode = "离线 / 本地桩验证（LLMOFF=1）"
        boundary_note = (
            "本次运行处于离线或本地桩边界，仅证明请求编排、变量提取与本地协议行为，"
            "不能替代真实线上环境的业务验收。"
        )
    elif not llm_enabled:
        boundary_mode = "确定性回归（LLMOFF=1）"
        boundary_note = "模型辅助关闭，结论完全由确定性断言与规则得出，不伪造未采集的 LLM 遥测。"
    else:
        boundary_mode = "实连 + LLM 辅助"
        boundary_note = "模型诊断与自愈提案仅作辅助证据，不替代确定性断言或人工发布审批。"

    recommendations: list[dict[str, str]] = []
    if failed > 0:
        recommendations.append(
            {
                "priority": "P0",
                "title": f"排查 {failed} 条失败用例并锁定快照证据",
                "action": "运行 `ah agent rca <project> --json` 定位根因，区分产品缺陷与脚本问题。",
                "acceptance": "所有失败完成归因，脚本问题定向复跑转绿，产品缺陷生成草案留档。",
            }
        )
    if zero_assert_count > 0:
        recommendations.append(
            {
                "priority": "P0",
                "title": f"为 {zero_assert_count} 条零断言用例补齐业务不变量断言",
                "action": "补充状态码 + 响应体 `jsonpath` 断言，并在 CI 开启 `--strict-review --strict-review-fail-on-skip`。",
                "acceptance": "报告中 `UNVERIFIED == 0` 且平均断言密度 ≥ 2.0。",
            }
        )
    if flaky_count > 0:
        recommendations.append(
            {
                "priority": "P1",
                "title": f"隔离并治理 {flaky_count} 条抖动用例",
                "action": "运行 `ah flaky-quarantine` 隔离抖动用例，排查共享状态或时序依赖。",
                "acceptance": "连续 3 次回归无跨 run 抖动。",
            }
        )
    if unverified_count > 0:
        recommendations.append(
            {
                "priority": "P1",
                "title": f"人工复核 {unverified_count} 条语义待确认条目",
                "action": "在「用例判定」页核对 `assert_llm` 判定理由并决定是否固化为规则断言。",
                "acceptance": "所有 flagged 条目完成人工确认。",
            }
        )
    if not recommendations:
        recommendations.append(
            {
                "priority": "P2",
                "title": "保持回归基线并开启 CI 机械门禁",
                "action": "将本次套件接入 `ah ci-trigger` 与 `--strict-review`，守住断言质量红线。",
                "acceptance": "PR 与主干回归维持 100% 通过且零绿壳用例。",
            }
        )

    checklist = [
        {"item": "无硬失败或阻塞步骤（failed == 0 && blocked == 0）", "ok": failed == 0 and blocked_steps == 0},
        {"item": "无零断言假通过（assertions_total > 0 && unverified == 0）", "ok": total_asserts > 0 and unverified_steps == 0},
        {"item": "无未处理抖动用例（flaky == 0）", "ok": flaky_count == 0},
        {"item": "无语义待人工复核阻塞（semantic_flagged == 0）", "ok": unverified_count == 0},
        {"item": "目标环境为真实授权验收环境（非本地桩）", "ok": not is_local_target},
    ]

    flows_data, traces_data = _build_flows_and_traces(render_results, snapshot_id)
    flows_json = (
        json.dumps(flows_data, ensure_ascii=False)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
    )
    traces_json = (
        json.dumps(traces_data, ensure_ascii=False)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
    )

    method_counts: dict[str, int] = {}
    for r in render_results:
        m = str(((r.get("request") or {}).get("method") or "CASE")).upper()
        method_counts[m] = method_counts.get(m, 0) + 1
    agent_logs = _load_agent_loop_logs(report_dir)

    return {
        "receipt": receipt,
        "receipt_check": receipt_check,
        "overall_verdict": verdict,
        "overall_label": verdict_label,
        "overall_cls": verdict_cls,
        "boundary_mode": boundary_mode,
        "boundary_note": boundary_note,
        "recommendations": recommendations,
        "checklist": checklist,
        "capabilities": capabilities,
        "method_counts": method_counts,
        "agent_logs": agent_logs,
        "svg_donut": _svg_donut_chart(verified_passed, failed, unverified_steps, skipped_steps),
        "svg_assert_bars": _svg_assert_bars(assert_density, total),
        "svg_latency_bars": _svg_latency_bars(interface_health),
        "svg_failure_buckets": _svg_failure_buckets(fail_buckets),
        "flows_json": flows_json,
        "flows_list": flows_data,
        "traces_json": traces_json,
        "traces_list": traces_data,
    }


HTML_REPORT_TEMPLATE_V2 = r"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>API Test Report · {{ run_time }}</title>
  <style>
    /* Paper & Anchor · 极简 API 接口自动化测试报告 */
    :root{
      --bg:#faf7f1;--card:#fffdfa;--surface:#f3efe7;--inset:#f4f2ee;--code:#f7f4ed;
      --border:#e7e1d8;--border-strong:#cfc6b9;
      --ink:#3d3730;--ink-sub:#665f54;--muted:#857d70;
      --h1:#1d345c;--h2:#52377a;--accent:#0e6e63;--accent-hover:#0b5f56;
      --pass:#286442;--pass-bg:#f6ffed;--pass-bd:#b7eb8f;
      --fail:#a12e3b;--fail-bg:#fff1f0;--fail-bd:#ffa39e;
      --warn:#805319;--warn-bg:#fff7e6;--warn-bd:#ffd591;
      --info:#254e78;--info-bg:#e6f4ff;--info-bd:#91caff;
      --font:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei","Noto Sans CJK SC",sans-serif;
      --mono:"SF Mono",Menlo,Consolas,ui-monospace,monospace;
    }
    *{box-sizing:border-box}
    body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.6 var(--font);-webkit-font-smoothing:antialiased}
    code,pre,.mono{font-family:var(--mono);font-size:12px}
    a{color:var(--accent);text-decoration:none}
    a:hover{text-decoration:underline}
    [hidden]{display:none!important}

    .wrap{max-width:1100px;margin:0 auto;padding:24px 20px 56px}

    /* 顶部标题与操作行 */
    .hdr{display:flex;justify-content:space-between;align-items:flex-end;gap:16px;flex-wrap:wrap;padding-bottom:16px;border-bottom:2px solid var(--border);margin-bottom:20px}
    .hdr h1{margin:0;font-size:24px;color:var(--h1);line-height:1.25}
    .hdr-sub{margin-top:4px;color:var(--muted);font:12.5px var(--mono)}
    .hdr-actions{display:flex;gap:8px;flex-wrap:wrap}
    .btn{padding:6px 12px;border:1px solid var(--border-strong);border-radius:6px;background:var(--card);color:var(--ink);font-size:12.5px;font-weight:600;cursor:pointer}
    .btn:hover{border-color:var(--accent);color:var(--accent);background:var(--surface)}
    .btn.primary{background:var(--accent);border-color:var(--accent);color:#fffdfa}
    .btn.primary:hover{background:var(--accent-hover);color:#fffdfa}

    /* 4 列接口汇总统计条 */
    .summary-bar{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin-bottom:20px}
    .stat{background:var(--card);border:1px solid var(--border);border-radius:8px;padding:14px 16px}
    .stat small{display:block;color:var(--muted);font-size:12px}
    .stat b{display:block;margin-top:4px;font:700 26px/1.2 var(--mono);color:var(--h1)}
    .stat b.pass{color:var(--pass)}
    .stat b.fail{color:var(--fail)}
    .stat b.warn{color:var(--warn)}
    .stat span{display:block;margin-top:4px;color:var(--ink-sub);font-size:12px}

    /* 进度条 */
    .pass-bar{height:8px;border-radius:999px;background:var(--surface);overflow:hidden;display:flex;margin-bottom:22px;border:1px solid var(--border)}
    .pass-bar .seg-pass{background:var(--pass)}
    .pass-bar .seg-fail{background:var(--fail)}
    .pass-bar .seg-warn{background:#b97722}

    /* HTTP 方法徽章 & 状态徽章 */
    .method{display:inline-block;min-width:52px;text-align:center;padding:2px 6px;border-radius:4px;font:700 11px var(--mono);letter-spacing:.03em}
    .method.GET{color:var(--accent);background:#e6ede8;border:1px solid #c3d7cb}
    .method.POST{color:var(--info);background:var(--info-bg);border:1px solid var(--info-bd)}
    .method.PUT,.method.PATCH{color:var(--warn);background:var(--warn-bg);border:1px solid var(--warn-bd)}
    .method.DELETE{color:var(--fail);background:var(--fail-bg);border:1px solid var(--fail-bd)}
    .method.OTHER{color:var(--ink-sub);background:var(--surface);border:1px solid var(--border-strong)}

    .badge{display:inline-flex;align-items:center;padding:2px 8px;border-radius:4px;font:600 11.5px var(--mono);border:1px solid transparent;white-space:nowrap}
    .badge.pass{color:var(--pass);background:var(--pass-bg);border-color:var(--pass-bd)}
    .badge.fail{color:var(--fail);background:var(--fail-bg);border-color:var(--fail-bd)}
    .badge.flaky,.badge.review{color:var(--warn);background:var(--warn-bg);border-color:var(--warn-bd)}
    .badge.skip{color:var(--ink-sub);background:var(--surface);border-color:var(--border-strong)}

    /* 主接口用例表格卡片 */
    .section-hdr{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;margin:24px 0 10px}
    .section-hdr h2{margin:0;font-size:16px;color:var(--h2)}
    .filters{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
    .filters input,.filters select{padding:6px 10px;border:1px solid var(--border-strong);border-radius:6px;background:var(--card);color:var(--ink);font-size:13px}
    .filters input{min-width:220px}

    .api-list{border:1px solid var(--border);border-radius:8px;background:var(--card);overflow:hidden}
    .api-head{display:grid;grid-template-columns:82px 1.6fr 1.1fr 78px 72px 82px;gap:10px;padding:9px 14px;background:var(--surface);border-bottom:1px solid var(--border);font-size:12px;font-weight:700;color:var(--ink-sub)}
    details.api-row{border-bottom:1px solid var(--border)}
    details.api-row:last-child{border-bottom:0}
    details.api-row>summary{list-style:none;display:grid;grid-template-columns:82px 1.6fr 1.1fr 78px 72px 82px;gap:10px;align-items:center;padding:10px 14px;cursor:pointer}
    details.api-row>summary::-webkit-details-marker{display:none}
    details.api-row>summary:hover{background:var(--inset)}
    details.api-row[open]>summary{background:var(--surface);border-bottom:1px solid var(--border)}
    .ep-cell{display:flex;align-items:center;gap:8px;min-width:0}
    .ep-path{font:600 12.5px var(--mono);color:var(--ink);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
    .case-name{font-size:13px;color:var(--ink-sub);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
    .num-cell{font:12.5px var(--mono);color:var(--ink-sub);text-align:right}

    /* 展开后的 API 请求/响应/断言检视抽屉 */
    .drawer{padding:14px 16px;background:var(--bg);display:grid;grid-template-columns:1fr 1fr;gap:14px}
    .box{background:var(--card);border:1px solid var(--border);border-radius:7px;padding:12px 14px;min-width:0}
    .box h3{margin:0 0 8px;font-size:12.5px;color:var(--accent);text-transform:uppercase;letter-spacing:.04em}
    pre{margin:6px 0 0;padding:8px 10px;background:var(--code);border:1px solid var(--border);border-radius:5px;font:12px/1.5 var(--mono);color:var(--ink);overflow:auto;max-height:220px;white-space:pre-wrap;overflow-wrap:anywhere}
    .lbl{font-weight:700;color:var(--accent)}
    .assert-list{margin:0;padding:0;list-style:none;display:grid;gap:6px}
    .assert-list li{display:flex;align-items:center;gap:8px;font-size:12.5px}

    /* 底部紧凑健康与扩展面板 */
    .panels-2{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-top:22px}
    .card{background:var(--card);border:1px solid var(--border);border-radius:8px;padding:14px 16px}
    .card h2{margin:0 0 10px;font-size:15px;color:var(--h2);padding-bottom:6px;border-bottom:1px solid var(--border)}
    .kv{display:flex;justify-content:space-between;padding:5px 0;border-bottom:1px solid var(--border);font-size:13px}
    .kv:last-child{border-bottom:0}
    .kv span:first-child{color:var(--muted)}
    .trend-wrap{margin-top:10px;padding-top:8px;border-top:1px solid var(--border)}
    .trend-wrap svg{width:100%;max-height:110px;height:auto;display:block}

    table.simple{width:100%;border-collapse:collapse;font-size:12.5px}
    table.simple th,table.simple td{padding:7px 10px;border-bottom:1px solid var(--border);text-align:left}
    table.simple th{background:var(--surface);color:var(--ink-sub);font-size:12px}
    table.simple tr:last-child td{border-bottom:0}

    details.cap-fold{margin-top:18px;border:1px solid var(--border);border-radius:8px;background:var(--card)}
    details.cap-fold>summary{padding:10px 14px;cursor:pointer;font-size:13px;font-weight:600;color:var(--ink-sub);display:flex;justify-content:space-between}
    details.cap-fold[open]>summary{border-bottom:1px solid var(--border);background:var(--surface)}

    /* Agent 监控垂直时间轴（暖纸轻量样式） */
    .tl-card{border:1px solid var(--border);border-radius:7px;background:var(--bg);padding:10px 12px;margin-bottom:8px}
    .tl-card:last-child{margin-bottom:0}
    .tl-hdr{display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:6px;font-size:12.5px}
    .timeline{position:relative;margin:4px 0 0 8px;padding-left:14px;border-left:2px solid var(--border)}
    .tl-item{position:relative;margin-bottom:6px;font-size:12px}
    .tl-item:last-child{margin-bottom:0}
    .tl-dot{position:absolute;left:-19px;top:4px;width:8px;height:8px;border-radius:50%;background:var(--card);border:2px solid var(--accent)}
    .tl-dot.error{border-color:var(--fail)}
    .tl-dot.warn{border-color:var(--warn)}
    .tl-dot.done{border-color:var(--muted)}
    .pill-row{display:flex;flex-wrap:wrap;gap:6px;margin-top:6px}

    @media(max-width:860px){
      .summary-bar{grid-template-columns:repeat(2,1fr)}
      .api-head{display:none}
      details.api-row>summary{grid-template-columns:76px 1fr auto}
      .case-name,.hide-sm{display:none}
      .drawer,.panels-2{grid-template-columns:1fr}
    }
    @media print{
      body{background:#fff}
      .hdr-actions,.filters{display:none!important}
      details.api-row,.card{break-inside:avoid}
    }
  </style>
</head>
<body>
  <div id="view-overview" class="wrap report">
    <!-- 1. 报告头 -->
    <header class="hdr">
      <div>
        <h1>API Test Report · {{ passed }}/{{ total }} passed, {{ failed }} failed</h1>
        <div class="hdr-sub">
          {{ run_time }} · Base URL: {{ target or base_url }} · Snapshot: {{ receipt.snapshot_id }}
          {% if hero_line %} · {{ hero_line }}{% endif %}
          {% if unverified_count %} · 语义复核 {{ unverified_count }}{% endif %}
          {% if laya_insight %} · 决策模型 Laya{% endif %}
        </div>
      </div>
      <div class="hdr-actions">
        <button class="btn" type="button" onclick="window.print()">打印 PDF</button>
        <button class="btn" type="button" onclick="exportCsv()">导出 CSV</button>
        <button class="btn" type="button" onclick="downloadBlob('report.md', mdPayload, 'text/markdown')">Markdown</button>
        <button class="btn primary" type="button" onclick="downloadBlob('report.json', jsonPayload, 'application/json')">JSON</button>
      </div>
    </header>

    <!-- 2. 核心 4 指标 + 通过率进度条 -->
    <section class="summary-bar">
      <div class="stat">
        <small>通过率 ({{ passed }}/{{ total }})</small>
        <b class="{{ 'pass' if failed == 0 else 'fail' }}">{{ pass_rate }}%</b>
        <span>失败 {{ failed }} · 跳过 {{ execution_counts.skipped }} · 阻塞 {{ execution_counts.blocked }}</span>
      </div>
      <div class="stat">
        <small>响应断言</small>
        <b class="{{ 'warn' if assert_density.total_asserts == 0 else '' }}">{{ assert_density.total_asserts }}</b>
        <span>均值 {{ assert_density.avg_per_case }}/用例 · 0 断言 {{ assert_density.none }} 例</span>
      </div>
      <div class="stat">
        <small>响应耗时 (P95)</small>
        <b>{{ interface_health.p95_ms }} ms</b>
        <span>平均 {{ interface_health.avg_ms }} ms · 最大 {{ interface_health.max_ms }} ms</span>
      </div>
      <div class="stat">
        <small>稳定性与环境</small>
        <b class="{{ 'warn' if flaky_count > 0 else 'pass' }}">{{ flaky_count }} flaky</b>
        <span>{{ 'LLMOFF 离线' if not llm_enabled else 'LLM 已启用' }} · 回执 {{ receipt.verdict }}</span>
      </div>
    </section>

    <div class="pass-bar" title="Passed {{ passed }} / Failed {{ failed }} / Total {{ total }}">
      <div class="seg-pass" style="width:{{ (passed / total * 100) if total else 0 }}%"></div>
      <div class="seg-fail" style="width:{{ (failed / total * 100) if total else 0 }}%"></div>
    </div>

    <!-- 3. 主体：API 用例列表与请求/响应检视 -->
    <section id="view-cases">
      <div class="section-hdr">
        <h2>接口用例明细 · 详情（请求/响应/自愈）</h2>
        <div class="filters">
          <input id="case-search" type="search" placeholder="搜索接口路径、用例名或报错..." oninput="filterCases()">
          <select id="case-status" onchange="filterCases()">
            <option value="ALL">全部状态 ({{ total }})</option>
            <option value="PASS">PASS ({{ passed }})</option>
            <option value="FAIL">FAIL ({{ failed }})</option>
            <option value="FLAKY">FLAKY ({{ flaky_count }})</option>
          </select>
          <span id="case-count" class="mono" style="color:var(--muted)">{{ total }}/{{ total }}</span>
        </div>
      </div>

      <div class="api-list">
        <div class="api-head">
          <span>状态</span>
          <span>接口 / 请求</span>
          <span>用例名称</span>
          <span style="text-align:right">HTTP</span>
          <span style="text-align:right">断言</span>
          <span style="text-align:right">耗时</span>
        </div>

        {% for r in results %}
        {% set req_method = ((r.request.method if r.request else '') or 'CASE')|upper %}
        {% set method_cls = req_method if req_method in ['GET', 'POST', 'PUT', 'PATCH', 'DELETE'] else 'OTHER' %}
        {% set req_path = (r.request.path if r.request else r.name) %}
        <details class="api-row case-row" data-name="{{ (r.name ~ ' ' ~ req_path)|e|lower }}" data-result="{{ r.result }}" data-flaky="{{ '1' if r.flaky else '0' }}" {% if r.result in ['FAIL', 'ERROR'] %}open{% endif %}>
          <summary>
            <span>
              <span class="badge {{ r.badge_cls }}">{{ r.result }}</span>
              {% if r.flaky %}<span class="badge flaky">FLAKY</span>{% endif %}
              {% if r.semantic and r.semantic.flag %}<span class="badge review">语义需复核</span>{% endif %}
            </span>
            <span class="ep-cell">
              <span class="method {{ method_cls }}">{{ req_method }}</span>
              <span class="ep-path" title="{{ req_path|e }}">{{ req_path|e }}</span>
            </span>
            <span class="case-name" title="{{ r.name|e }}">{{ r.name|e }}</span>
            <span class="num-cell hide-sm">{{ r.response.status_code if r.response and r.response.status_code is not none else '—' }}</span>
            <span class="num-cell hide-sm">{{ (r.assertions or [])|length }}</span>
            <span class="num-cell">{{ "%.1f"|format(r.duration * 1000) }} ms</span>
          </summary>

          <div class="drawer">
            <div class="box">
              <h3>Request &amp; Response</h3>
              {% if r.request %}
              <div class="mono"><b>{{ req_method }} {{ r.request.path|e }}</b></div>
              {% if r.request.params %}<pre>params: {{ r.request.params|tojson|e }}</pre>{% endif %}
              {% if r.request.json %}<pre>{{ r.request.json|tojson|e }}</pre>{% endif %}
              {% else %}
              <div style="color:var(--muted);font-size:12.5px">无结构化 HTTP 请求记录（pytest 函数节点）</div>
              {% endif %}
              {% if r.response %}
              <div class="mono" style="margin-top:8px">status {{ r.response.status_code }}</div>
              {% if r.response.text %}<pre>{{ r.response.text|e }}</pre>{% endif %}
              {% endif %}
            </div>

            <div class="box">
              <h3>Assertions &amp; Diagnostics</h3>
              {% if r.assertions %}
              <ul class="assert-list">
                {% for a in r.assertions %}
                <li>
                  <span class="badge {{ 'pass' if a.passed else 'fail' }}">{{ 'PASS' if a.passed else 'FAIL' }}</span>
                  <span class="mono">{{ (a.type or 'assert')|e }} {{ (a.path or '')|e }}</span>
                </li>
                {% endfor %}
              </ul>
              {% else %}
              <div style="color:var(--warn);font-size:12.5px">0 条结构化断言（建议补充状态码与响应体断言）</div>
              {% endif %}

              {% if r.failure_msg %}
              <h3 style="margin-top:12px;color:var(--fail)">Failure</h3>
              <pre>{{ r.failure_msg|e }}</pre>
              {% endif %}

              {% if r.heal_fields %}
              <div style="margin-top:10px;font-size:12.5px">
                {% for hf in r.heal_fields %}
                <div><span class="lbl">{{ hf.k|e }}</span>：{{ hf.v|e }}</div>
                {% endfor %}
              </div>
              {% elif r.heal %}
              <div style="margin-top:10px;font-size:12.5px"><span class="lbl">自愈</span>：{{ r.heal|e }}</div>
              {% endif %}

              {% if r.semantic and r.semantic.flag %}
              <div style="margin-top:10px;font-size:12.5px"><span class="badge review">语义需复核</span> {{ r.semantic.reason|e }}</div>
              {% endif %}
            </div>
          </div>
        </details>
        {% endfor %}
      </div>
    </section>

    <!-- 4. 性能分布与运行摘要（紧凑双栏） -->
    <section id="view-metrics" class="panels-2">
      <div id="interface-health" class="card">
        <h2>接口健康画像 · 延迟分布</h2>
        {{ svg_latency_bars }}
        <div class="kv"><span>平均耗时</span><span class="mono">{{ interface_health.avg_ms }} ms</span></div>
        <div class="kv"><span>P95 / P99</span><span class="mono">{{ interface_health.p95_ms }} ms / {{ interface_health.p99_ms }} ms</span></div>
        <div class="kv"><span>最大耗时</span><span class="mono">{{ interface_health.max_ms }} ms</span></div>
        {% if trend_svg %}<div class="trend-wrap">{{ trend_svg }}</div>{% endif %}
      </div>

      <div id="llm-usage" class="card">
        <h2>运行分析 · LLM 用途分布 · 时延</h2>
        {% if analysis %}
        <div style="font-size:13px;margin-bottom:10px">{{ analysis_html }}</div>
        {% endif %}
        {% if evo_insight %}
        <div class="kv"><span>自主演进</span><span class="mono">{{ evo_insight.rounds }} 轮（采纳 {{ evo_insight.accepted }} / 拒绝 {{ evo_insight.rejected }}）</span></div>
        {% endif %}
        {% if tel_insight %}
        <div class="kv"><span>LLM 成本</span><span class="mono">${{ "%.4f"|format(tel_insight.cost) }}（{{ tel_insight.requests }} 调用 · 成功率 {{ "%.0f"|format(tel_insight.success_rate * 100) }}%）</span></div>
        {% endif %}
        {% if tel_usage_rows %}
        <table class="simple" style="margin-top:8px">
          <thead><tr><th>任务</th><th>调用</th><th>均耗时</th><th>最大</th></tr></thead>
          <tbody>
            {% for row in tel_usage_rows %}
            <tr><td class="mono">{{ row.task|e }}</td><td class="mono">{{ row.requests }}</td><td class="mono">{{ "%.1f"|format(row.avg_ms) }}ms</td><td class="mono">{{ "%.1f"|format(row.max_ms) }}ms</td></tr>
            {% endfor %}
          </tbody>
        </table>
        {% endif %}
        {% if not evo_insight and not tel_insight %}
        <div class="kv"><span>执行模式</span><span class="mono">LLMOFF 确定性回归（0 模型调用）</span></div>
        {% endif %}
      </div>
    </section>

    <!-- 5. 测试设计 & AgentLoop 运行 -->
    <section id="view-design" class="panels-2">
      <div class="card">
        <h2>测试设计 · 范围与分层门禁</h2>
        <div class="kv"><span>目标环境</span><span class="mono">{{ target or base_url }}</span></div>
        <div class="kv"><span>方法分布</span><span class="mono">{% for m, c in method_counts.items() %}{{ m }}:{{ c }}{% if not loop.last %} · {% endif %}{% endfor %}</span></div>
        <div class="kv"><span>验收口径</span><span class="mono">planned={{ execution_counts.planned }} · executed={{ execution_counts.executed }} · unverified={{ execution_counts.unverified }}</span></div>
        <div class="kv"><span>回执契约</span><span class="mono">{{ receipt.receipt_schema }} ({{ receipt.verdict }})</span></div>
        <table class="simple" style="margin-top:10px">
          <thead><tr><th>层级</th><th>职责</th><th>门禁规则</th></tr></thead>
          <tbody>
            <tr><td><span class="badge pass">Tier 0</span></td><td>HTTP 执行与响应断言</td><td>0 断言强制 <code>UNVERIFIED</code></td></tr>
            <tr><td><span class="badge skip">Tier 1</span></td><td>失败聚类 / 契约 Diff / 故障注入</td><td>缺跨版本证据标 <code>UNASSESSED</code></td></tr>
            <tr><td><span class="badge review">Tier 2</span></td><td>OpenAI Agents SDK (RCA / Heal)</td><td>禁删断言 + 仅写 <code>drafts/</code></td></tr>
          </tbody>
        </table>
      </div>

      <div id="view-loop" class="card">
        <h2>AgentLoop 运行状态</h2>
        <div class="kv"><span>运行模式</span><span class="mono">{{ 'React / Pipeline (LLM On)' if llm_enabled else 'LLMOFF 离线确定性模式' }}</span></div>
        <div class="kv"><span>演进闭环</span><span class="mono">{% if evo_insight %}{{ evo_insight.rounds }} 轮 · 采纳 {{ evo_insight.accepted }} / 拒绝 {{ evo_insight.rejected }}{% else %}本轮未触发 evolve{% endif %}</span></div>
        <div class="kv"><span>自愈与根因</span><span class="mono">自愈 {{ healed_count }} 次 · RCA 诊断 {{ triage_count }} 次</span></div>
        <div class="kv"><span>失败治理</span><span class="mono">阻塞 {{ gov_stats.blocks if gov_stats else 0 }} · 无侵入恢复 {{ gov_stats.recovered if gov_stats else 0 }}</span></div>
        <div class="kv"><span>护栏状态</span><span class="mono">密钥拦截 · 禁删断言 · 反幻觉 · 快照锁定</span></div>
        {% if agent_logs %}
        <table class="simple" style="margin-top:10px">
          <thead><tr><th>Agent 任务</th><th>状态</th><th>耗时</th></tr></thead>
          <tbody>
            {% for lg in agent_logs[-5:] %}
            <tr>
              <td class="mono">{{ (lg.task or 'agent')|e }}</td>
              <td><span class="badge {{ 'pass' if lg.status == 'success' else 'fail' }}">{{ lg.status|e }}</span></td>
              <td class="mono">{{ "%.1f"|format(lg.latency_ms or 0) }} ms</td>
            </tr>
            {% endfor %}
          </tbody>
        </table>
        {% endif %}
      </div>
    </section>

    <!-- 6. Agent 监控 / 调度日志 -->
    <section id="view-trace" class="card" style="margin-top:14px">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:10px;padding-bottom:6px;border-bottom:1px solid var(--border)">
        <h2 style="margin:0;border:0;padding:0">Agent 监控 / 调度日志（Snapshot: {{ receipt.snapshot_id }}）</h2>
        <button class="btn" type="button" onclick="copyTraceJson()">复制 Trace JSON</button>
      </div>
      {% for tr in traces_list %}
      <div class="tl-card">
        <div class="tl-hdr">
          <span><span class="badge skip">{{ tr.trace_id }}</span> <b class="mono">{{ tr.case_id|e }}</b></span>
          <span><span class="badge {{ 'pass' if tr.verdict == 'PASS' else ('fail' if tr.verdict == 'FAIL' else 'review') }}">{{ tr.verdict }}</span> <span class="mono" style="color:var(--muted)">{{ tr.duration_ms }} ms</span></span>
        </div>
        <div class="timeline">
          {% for ev in tr.timeline %}
          <div class="tl-item">
            <span class="tl-dot {{ ev.kind }}"></span>
            <b>{{ ev.title|e }}</b> <span class="mono" style="color:var(--muted)">({{ ev.ms }}ms)</span> · <span style="color:var(--ink-sub)">{{ ev.detail|e }}</span>
          </div>
          {% endfor %}
        </div>
      </div>
      {% endfor %}
    </section>

    <!-- 仅在有历史预测或 Laya 信号时显示 -->
    {% if pred_has_history %}
    <section id="sec-prediction" class="card" style="margin-top:14px">
      <h2>预测分析 · 历史高风险接口</h2>
      {% if prediction %}
      <table class="simple">
        <thead><tr><th>接口</th><th>风险分</th><th>置信度</th><th>失败/总数</th><th>主要类别</th></tr></thead>
        <tbody>
          {% for p in prediction %}
          <tr><td class="mono">{{ p.interface|e }}</td><td class="mono">{{ p.risk }}</td><td class="mono">{{ p.confidence }}</td><td class="mono">{{ p.failures }}/{{ p.total }}</td><td>{{ p.classes|e }}</td></tr>
          {% endfor %}
        </tbody>
      </table>
      {% endif %}
      {% if llm_advice_html %}<div style="margin-top:8px;font-size:13px">{{ llm_advice_html }}</div>{% endif %}
    </section>
    {% endif %}

    {% if laya_insight %}
    <section id="laya-gate" class="card" style="margin-top:14px">
      <h2>决策模型前置层 · Laya（{{ laya_insight.stages|length }} 环节）</h2>
      <div class="kv"><span>分流信号 / 严重度采纳</span><span class="mono">{{ laya_insight.signal_types }} 次 · 严重度采纳 {{ laya_insight.severity_adopted }}</span></div>
      <div class="kv"><span>触发环节</span><span class="mono">{{ laya_insight.points|join(' · ') if laya_insight.points else '—' }}</span></div>
    </section>
    {% endif %}

    <!-- 折叠附录：框架能力（默认不展开，不干扰接口报告阅读） -->
    <details id="view-governance" class="cap-fold">
      <summary>
        <span>框架能力明细（已用 {{ capabilities.used }} / {{ capabilities.total }}）</span>
        <span>展开</span>
      </summary>
      <div style="padding:12px 14px">
        <table class="simple">
          <thead><tr><th>#</th><th>能力</th><th>模块</th><th>状态与证据</th></tr></thead>
          <tbody>
            {% for row in capabilities.rows %}
            <tr>
              <td class="mono">{{ row.id }}</td>
              <td><b>{{ row.name|e }}</b></td>
              <td class="mono">{{ row.module|e }}</td>
              <td>{% if row.used %}<span class="badge pass">已用</span> <span style="font-size:12px;color:var(--ink-sub)">{{ row.evidence|e }}</span>{% else %}<span class="badge skip">可用</span>{% endif %}</td>
            </tr>
            {% endfor %}
          </tbody>
        </table>
      </div>
    </details>
  </div>

  <script type="application/json" id="ah-report-json">{{ json_payload|replace('<', '\\u003c')|replace('>', '\\u003e') }}</script>
  <textarea hidden id="ah-report-md">{{ md_payload|e }}</textarea>
  <script>
    window.__FLOWS__ = {{ flows_json }};
    window.__TRACES__ = {{ traces_json }};
    const jsonPayload = document.getElementById('ah-report-json').textContent;
    const mdPayload = document.getElementById('ah-report-md').value;

    function filterCases() {
      const q = (document.getElementById('case-search').value || '').trim().toLowerCase();
      const st = document.getElementById('case-status').value;
      const rows = document.querySelectorAll('.case-row');
      let shown = 0;
      rows.forEach(el => {
        const ok = (!q || (el.dataset.name || '').includes(q))
          && (st === 'ALL' || (st === 'FLAKY' ? el.dataset.flaky === '1' : el.dataset.result === st));
        el.hidden = !ok;
        if (ok) shown++;
      });
      document.getElementById('case-count').textContent = `${shown}/${rows.length}`;
    }

    function exportCsv() {
      const lines = ['case_id,verdict,duration_ms,trace_id'];
      window.__TRACES__.forEach(t => {
        lines.push(`"${String(t.case_id).replace(/"/g, '""')}",${t.verdict},${t.duration_ms},"${t.trace_id}"`);
      });
      downloadBlob('report_cases.csv', '\uFEFF' + lines.join('\n'), 'text/csv');
    }

    function copyTraceJson() {
      const txt = JSON.stringify(window.__TRACES__, null, 2);
      if (navigator.clipboard) {
        navigator.clipboard.writeText(txt);
      } else {
        downloadBlob('agent_traces.json', txt, 'application/json');
      }
    }

    function downloadBlob(filename, content, mime) {
      const blob = new Blob([content], { type: mime + ';charset=utf-8' });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = filename;
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 500);
    }
  </script>
</body>
</html>
"""

"""``ah agent`` CLI 子命令：通过 OpenAI Agents SDK AgentLoop 执行 RCA / 自愈 / 协调任务。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from ah.evolution import load_project_cases, resolve_project_dir
from ah.harness.tools import HarnessToolContext

from .loop import AgentLoopRunner


def _build_context(project: str, *, snapshot_id: str = "") -> HarnessToolContext:
    proj_dir = resolve_project_dir(project)
    data_dir = proj_dir / "data"
    cases_list = load_project_cases(data_dir) if data_dir.exists() else []
    cases_map = {c.name: c for c in cases_list}
    snap = snapshot_id or f"cli-{proj_dir.name}"
    return HarnessToolContext(
        snapshot_id=snap,
        project_dir=proj_dir,
        cases=cases_map,
        drafts_dir=proj_dir / "drafts",
        report_dir=proj_dir / "report",
    )


def _emit(result: Any, *, as_json: bool) -> int:
    data = result.model_dump() if hasattr(result, "model_dump") else dict(result)
    if as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(
            f"[ah agent] status={data['status']} mode={data['mode']} "
            f"agent={data['agent_name']} turns={data['turns']} "
            f"tools={len(data.get('tool_trace') or [])}"
        )
        if data.get("degraded_reason"):
            print(f"reason: {data['degraded_reason']}")
        if data.get("output") is not None:
            print(json.dumps(data["output"], ensure_ascii=False, indent=2))
    return 3 if data.get("status") == "blocked" else 0


def _cmd_rca(args: argparse.Namespace) -> int:
    ctx = _build_context(args.project, snapshot_id=args.snapshot or "")
    runner = AgentLoopRunner(default_max_turns=args.max_turns)
    res = runner.run_rca(
        ctx,
        prompt=args.prompt or "请基于当前快照查证失败根因并输出 RCAReport。",
        mode=args.mode,
        max_turns=args.max_turns,
    )
    return _emit(res, as_json=args.json)


def _cmd_heal(args: argparse.Namespace) -> int:
    ctx = _build_context(args.project, snapshot_id=args.snapshot or "")
    runner = AgentLoopRunner(default_max_turns=args.max_turns)
    res = runner.run_heal(
        ctx,
        case_name=args.case,
        mode=args.mode,
        max_turns=args.max_turns,
    )
    return _emit(res, as_json=args.json)


def _cmd_run(args: argparse.Namespace) -> int:
    ctx = _build_context(args.project, snapshot_id=args.snapshot or "")
    runner = AgentLoopRunner(default_max_turns=args.max_turns)
    res = runner.run_coordinator(
        ctx,
        prompt=args.prompt,
        mode=args.mode,
        max_turns=args.max_turns,
    )
    return _emit(res, as_json=args.json)


def _add_common_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument("--snapshot", default="", help="锁定快照 ID（缺省按项目生成）。")
    p.add_argument(
        "--mode",
        choices=["react", "pipeline"],
        default="react",
        help="执行模式：react（多轮工具循环）或 pipeline（零工具单次推理）。",
    )
    p.add_argument("--max-turns", type=int, default=6, help="最大 AgentLoop 轮数预算。")
    p.add_argument("--json", action="store_true", help="以 JSON 格式输出 AgentLoopResult。")


def _cmd_sandbox_author(args: argparse.Namespace) -> int:
    ctx = _build_context(args.project, snapshot_id=args.snapshot or "")
    runner = AgentLoopRunner(default_max_turns=args.max_turns)
    res = runner.run_sandbox_author(
        ctx,
        prompt=args.prompt,
        backend=args.backend,
        openapi_path=args.openapi or None,
        enable_memory=not args.no_memory,
        max_turns=args.max_turns,
    )
    return _emit(res, as_json=args.json)


def _cmd_sandbox_heal(args: argparse.Namespace) -> int:
    ctx = _build_context(args.project, snapshot_id=args.snapshot or "")
    runner = AgentLoopRunner(default_max_turns=args.max_turns)
    res = runner.run_sandbox_heal(
        ctx,
        case_name=args.case,
        backend=args.backend,
        failure_bundle_path=args.bundle or None,
        enable_memory=not args.no_memory,
        max_turns=args.max_turns,
    )
    return _emit(res, as_json=args.json)


def _add_sandbox_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--backend",
        choices=["local", "docker"],
        default="local",
        help="沙箱后端：local（UnixLocalSandboxClient）或 docker（DockerSandboxClient）。",
    )
    p.add_argument("--no-memory", action="store_true", help="关闭沙箱长期记忆 Memory。")
    _add_common_flags(p)


def register(subparsers: Any) -> None:
    """将 ``ah agent`` 子命令树挂载到统一 CLI。"""
    agent_p = subparsers.add_parser(
        "agent",
        help="OpenAI Agents SDK AgentLoop 入口（rca / heal / run / sandbox）。",
    )
    sub = agent_p.add_subparsers(dest="agent_action", metavar="<action>")

    p_rca = sub.add_parser("rca", help="对项目快照运行证据索引式根因分析。")
    p_rca.add_argument("project", help="项目名或路径（如 demo）。")
    p_rca.add_argument("--prompt", default="", help="可选自定义分析指令。")
    _add_common_flags(p_rca)
    p_rca.set_defaults(func=_cmd_rca)

    p_heal = sub.add_parser("heal", help="针对指定用例运行带禁删断言护栏的自愈提案。")
    p_heal.add_argument("project", help="项目名或路径（如 demo）。")
    p_heal.add_argument("case", help="目标用例名。")
    _add_common_flags(p_heal)
    p_heal.set_defaults(func=_cmd_heal)

    p_run = sub.add_parser("run", help="由 CoordinatorAgent 通过 Handoffs 自主分派任务。")
    p_run.add_argument("project", help="项目名或路径（如 demo）。")
    p_run.add_argument("prompt", help="自然语言测试指令。")
    _add_common_flags(p_run)
    p_run.set_defaults(func=_cmd_run)

    p_sb = sub.add_parser("sandbox", help="在隔离沙箱（工作区/Shell/Skills/Memory）中执行。")
    sb_sub = p_sb.add_subparsers(dest="sandbox_action", metavar="<sandbox_action>")

    p_sb_auth = sb_sub.add_parser("author", help="沙箱内读取契约与 Skills 生成并验证用例草案。")
    p_sb_auth.add_argument("project", help="项目名或路径（如 demo）。")
    p_sb_auth.add_argument("prompt", help="补测需求描述。")
    p_sb_auth.add_argument("--openapi", default="", help="可选 OpenAPI 契约文件路径。")
    _add_sandbox_flags(p_sb_auth)
    p_sb_auth.set_defaults(func=_cmd_sandbox_author)

    p_sb_heal = sb_sub.add_parser("heal", help="沙箱内诊断并自愈失败用例（禁删断言）。")
    p_sb_heal.add_argument("project", help="项目名或路径（如 demo）。")
    p_sb_heal.add_argument("case", help="目标用例名。")
    p_sb_heal.add_argument("--bundle", default="", help="可选失败包 JSON 文件路径。")
    _add_sandbox_flags(p_sb_heal)
    p_sb_heal.set_defaults(func=_cmd_sandbox_heal)

    p_sb.set_defaults(func=lambda _a: (p_sb.print_help(), 2)[1])
    agent_p.set_defaults(func=lambda _a: (agent_p.print_help(), 2)[1])


__all__ = ["Path", "register"]

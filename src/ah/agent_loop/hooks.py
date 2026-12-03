"""AgentLoop 运行期可观测 Hooks（接入现有 ``ah.observe.llmdetail`` 看板）。"""

from __future__ import annotations

import os
import time
from typing import Any

from agents import RunContextWrapper, RunHooks

from ah.harness.tools import HarnessToolContext


class HarnessRunHooks(RunHooks[HarnessToolContext]):
    """采集工具调用树、Agent Handoff 与耗时，并按需落盘到 ``llm_detail.jsonl``。"""

    def __init__(self) -> None:
        self.tool_trace: list[dict[str, Any]] = []
        self.handoffs: list[dict[str, str]] = []
        self.turns: int = 0
        self._tool_starts: dict[str, float] = {}
        self._run_start: float = time.perf_counter()

    async def on_llm_start(
        self,
        context: RunContextWrapper[HarnessToolContext],
        agent: Any,
        system_prompt: str | None,
        input_items: list[Any],
    ) -> None:
        self.turns += 1

    async def on_tool_start(
        self,
        context: RunContextWrapper[HarnessToolContext],
        agent: Any,
        tool: Any,
    ) -> None:
        tool_name = getattr(tool, "name", str(tool))
        key = f"{getattr(agent, 'name', 'agent')}:{tool_name}:{len(self.tool_trace)}"
        self._tool_starts[key] = time.perf_counter()
        self.tool_trace.append(
            {
                "id": len(self.tool_trace) + 1,
                "agent": getattr(agent, "name", "agent"),
                "tool": tool_name,
                "status": "running",
                "latency_ms": 0.0,
                "output_preview": "",
                "_key": key,
            }
        )

    async def on_tool_end(
        self,
        context: RunContextWrapper[HarnessToolContext],
        agent: Any,
        tool: Any,
        result: object,
    ) -> None:
        tool_name = getattr(tool, "name", str(tool))
        for entry in reversed(self.tool_trace):
            if entry["tool"] == tool_name and entry["status"] == "running":
                start = self._tool_starts.pop(entry.pop("_key", ""), time.perf_counter())
                entry["status"] = "completed"
                entry["latency_ms"] = round((time.perf_counter() - start) * 1000.0, 2)
                entry["output_preview"] = str(result)[:300]
                break

    async def on_handoff(
        self,
        context: RunContextWrapper[HarnessToolContext],
        from_agent: Any,
        to_agent: Any,
    ) -> None:
        self.handoffs.append(
            {
                "from": getattr(from_agent, "name", str(from_agent)),
                "to": getattr(to_agent, "name", str(to_agent)),
            }
        )

    async def on_agent_end(
        self,
        context: RunContextWrapper[HarnessToolContext],
        agent: Any,
        output: Any,
    ) -> None:
        if os.getenv("AH_LOCAL_OBS", "").strip() in {"0", "false", "no", "off"}:
            return
        report_dir = getattr(context.context, "report_dir", None)
        if report_dir is None:
            return
        try:
            from ah.observe.llmdetail import record_llm_detail

            latency_ms = round((time.perf_counter() - self._run_start) * 1000.0, 2)
            record_llm_detail(
                model=str(getattr(getattr(agent, "model", None), "model_name", "openai-agents")),
                task=f"agent_loop:{getattr(agent, 'name', 'agent')}",
                status="success",
                latency_ms=latency_ms,
                input_text=f"snapshot_id={context.context.snapshot_id}",
                output_text=str(output)[:1000],
                metadata={
                    "snapshot_id": context.context.snapshot_id,
                    "turns": self.turns,
                    "tool_calls": len(self.tool_trace),
                    "handoffs": list(self.handoffs),
                },
                report_dir=report_dir,
            )
        except Exception:
            # 观测落盘绝不中断 Agent 主流程
            pass

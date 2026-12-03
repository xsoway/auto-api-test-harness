"""OpenAI Agents SDK 模型适配与 LLMOFF 确定性 MockModel。

- 真实模式：通过 ``OpenAIChatCompletionsModel`` + ``AsyncOpenAI(base_url=...)``
  兼容 OpenRouter 及任意 OpenAI 兼容端点，按任务路由 ``model_cheap`` / ``model_strong``。
- 离线模式（``LLMOFF=1`` / 无 key / 显式 mock）：返回 :class:`DeterministicMockModel`，
  严格实现 ``agents.Model`` 协议，支持多轮工具调用脚本或确定性兜底响应，零网络。
"""

from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator, Callable, Sequence
from typing import Any, Optional

from agents import (
    Model,
    ModelResponse,
    OpenAIChatCompletionsModel,
    Usage,
    set_tracing_disabled,
)
from openai import AsyncOpenAI
from openai.types.responses import (
    ResponseFunctionToolCall,
    ResponseOutputMessage,
    ResponseOutputText,
)

from ah.core.config import settings
from ah.llm.openai import llm_enabled

ScriptedTurn = dict[str, Any] | Callable[[str | None, Any, list[Any]], list[Any]]


def make_text_output(text: str, *, msg_id: str = "msg_mock") -> ResponseOutputMessage:
    """构造 OpenAI Responses 协议的文本输出消息（供 MockModel 使用）。"""
    return ResponseOutputMessage(
        id=msg_id,
        role="assistant",
        status="completed",
        type="message",
        content=[ResponseOutputText(text=text, type="output_text", annotations=[])],
    )


def make_tool_call(
    name: str,
    arguments: dict[str, Any] | str = "{}",
    *,
    call_id: str = "call_mock_1",
) -> ResponseFunctionToolCall:
    """构造 OpenAI Responses 协议的工具调用项（供 MockModel 驱动真实 AgentLoop）。"""
    args_str = (
        arguments
        if isinstance(arguments, str)
        else json.dumps(arguments, ensure_ascii=False)
    )
    return ResponseFunctionToolCall(
        id=f"fc_{call_id}",
        call_id=call_id,
        name=name,
        arguments=args_str,
        type="function_call",
        status="completed",
    )


class DeterministicMockModel(Model):
    """零网络确定性 ``agents.Model`` 实现，支持脚本化多轮 tool-call / 文本输出。

    ``turns`` 列表中的每一项可以是：
    - ``{"tool_calls": [{"name": ..., "arguments": {...}}]}``：触发真实工具调用。
    - ``{"text": "..."}`` 或 ``{"json": {...}}``：产出最终助手文本/结构化 JSON。
    - 可调用对象 ``fn(system_instructions, input, tools) -> list[ResponseOutputItem]``。

    当 ``turns`` 耗尽或未提供时，返回确定性离线兜底 JSON。
    """

    def __init__(
        self,
        turns: Optional[Sequence[ScriptedTurn]] = None,
        *,
        default_text: str = '{"status": "llm_off", "note": "deterministic mock response"}',
        model_name: str = "mock-deterministic",
    ) -> None:
        self._turns: list[ScriptedTurn] = list(turns or [])
        self._default_text = default_text
        self.model_name = model_name
        self.calls: list[dict[str, Any]] = []

    def _build_items_from_turn(
        self,
        turn: ScriptedTurn,
        turn_idx: int,
        system_instructions: str | None,
        input_data: Any,
        tools: list[Any],
    ) -> list[Any]:
        if callable(turn):
            return list(turn(system_instructions, input_data, tools))
        if "tool_calls" in turn:
            items = []
            for idx, tc in enumerate(turn["tool_calls"]):
                items.append(
                    make_tool_call(
                        name=str(tc["name"]),
                        arguments=tc.get("arguments", {}),
                        call_id=str(tc.get("call_id") or f"call_{turn_idx}_{idx}"),
                    )
                )
            return items
        if "json" in turn:
            text = json.dumps(turn["json"], ensure_ascii=False)
            return [make_text_output(text, msg_id=f"msg_{turn_idx}")]
        text = str(turn.get("text", self._default_text))
        return [make_text_output(text, msg_id=f"msg_{turn_idx}")]

    async def get_response(
        self,
        system_instructions: str | None,
        input: str | list[Any],
        model_settings: Any,
        tools: list[Any],
        output_schema: Any,
        handoffs: list[Any],
        tracing: Any,
        *,
        previous_response_id: str | None = None,
        conversation_id: str | None = None,
        prompt: Any = None,
    ) -> ModelResponse:
        turn_idx = len(self.calls)
        self.calls.append(
            {
                "turn": turn_idx,
                "system_instructions": system_instructions,
                "input": input,
                "tool_names": [getattr(t, "name", str(t)) for t in tools],
                "handoff_names": [getattr(h, "tool_name", str(h)) for h in handoffs],
            }
        )
        if turn_idx < len(self._turns):
            output_items = self._build_items_from_turn(
                self._turns[turn_idx],
                turn_idx,
                system_instructions,
                input,
                tools,
            )
        else:
            output_items = [make_text_output(self._default_text, msg_id=f"msg_{turn_idx}")]

        return ModelResponse(
            output=output_items,
            usage=Usage(requests=1, input_tokens=0, output_tokens=0, total_tokens=0),
            response_id=f"resp_mock_{turn_idx}",
        )

    def stream_response(self, *args: Any, **kwargs: Any) -> AsyncIterator[Any]:
        raise NotImplementedError("DeterministicMockModel does not support streaming")


def build_model(
    tier: str = "strong",
    *,
    mock_turns: Optional[Sequence[ScriptedTurn]] = None,
    default_mock_text: str = '{"status": "llm_off"}',
    force_mock: bool = False,
) -> Model:
    """按当前环境与路由档位构造 ``agents.Model``。

    - ``LLMOFF=1``、无 key、``force_mock=True`` 或传入 ``mock_turns`` 时，
      关闭远程 tracing 并返回零网络 :class:`DeterministicMockModel`。
    - 否则返回指向 ``settings.llm.provider_base_url`` 的 ``OpenAIChatCompletionsModel``。
    """
    if force_mock or mock_turns is not None or not llm_enabled():
        set_tracing_disabled(True)
        return DeterministicMockModel(
            turns=mock_turns,
            default_text=default_mock_text,
            model_name=f"mock-{tier}",
        )

    if os.getenv("AH_TRACE_ENABLED", "").strip() in {"0", "false", "no", "off"} or (
        settings.llm.provider_base_url
        and "api.openai.com" not in settings.llm.provider_base_url
    ):
        set_tracing_disabled(True)

    model_name = (
        settings.llm.model_cheap
        if tier == "cheap"
        else settings.llm.model_strong
        if tier == "strong"
        else tier
    )
    client = AsyncOpenAI(
        base_url=settings.llm.provider_base_url,
        api_key=settings.llm.api_key,
        timeout=settings.llm.timeout,
    )
    return OpenAIChatCompletionsModel(model=model_name, openai_client=client)

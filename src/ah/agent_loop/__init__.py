"""OpenAI Agents Python SDK 驱动的 AgentLoop 层。

职责边界：
- 确定性执行、回执签发、快照锁定与机械门禁留在 ``ah.harness`` / ``ah.core``；
- 本包提供基于 ``openai-agents`` 的 ``Agent`` / ``Runner`` / ``Guardrail`` /
  ``RunHooks`` 编排层，支持 ``react``（多轮工具查证）与 ``pipeline``（零工具单次）
  双模式，并在 ``LLMOFF=1`` 下提供完全确定性的零网络 MockModel。
"""

from __future__ import annotations

from .loop import AgentLoopRunner
from .runtime import DeterministicMockModel, build_model
from .sandbox import (
    build_project_manifest,
    build_sandbox_author_agent,
    build_sandbox_capabilities,
    build_sandbox_heal_agent,
    build_sandbox_run_config,
)
from .schemas import AgentLoopResult, AuthorProposal, HealProposal, RCAReport

__all__ = [
    "AgentLoopResult",
    "AgentLoopRunner",
    "AuthorProposal",
    "DeterministicMockModel",
    "HealProposal",
    "RCAReport",
    "build_model",
    "build_project_manifest",
    "build_sandbox_author_agent",
    "build_sandbox_capabilities",
    "build_sandbox_heal_agent",
    "build_sandbox_run_config",
]

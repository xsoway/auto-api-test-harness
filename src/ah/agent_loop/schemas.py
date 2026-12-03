"""AgentLoop 结构化输出契约（Pydantic v2）。"""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class RCAReport(BaseModel):
    """证据索引式根因分析输出（对齐 AITS 5 类分类 + 快照锁定证据）。"""

    snapshot_id: str = Field(description="本次分析锁定的快照 ID")
    category: Literal[
        "SUT_BUG",
        "TEST_SCRIPT",
        "TEST_DATA",
        "ENV_ISSUE",
        "INDETERMINATE",
    ] = Field(description="失败根因 5 类规范枚举")
    confidence: Literal["H", "M", "L"] = Field(default="M", description="置信度 H/M/L")
    verdict: str = Field(description="不超过 60 字的核心根因结论")
    evidence_refs: list[str] = Field(
        default_factory=list,
        description="引用的工具调用或证据编号/路径清单",
    )
    recommended_action: Literal["heal", "observe", "block", "human_review"] = Field(
        default="observe",
        description="收敛后的治理动作",
    )
    degraded: bool = Field(default=False, description="是否发生降级（缺证据/超步数/离线）")


class HealProposal(BaseModel):
    """带红绿证明与断言保护的自愈提案（仅产出草案，不直接覆写用例库）。"""

    case_name: str = Field(description="目标用例名")
    snapshot_id: str = Field(description="原失败所属快照 ID")
    proposed_request: dict[str, Any] = Field(
        default_factory=dict, description="建议修正的 request 字段"
    )
    proposed_assert: dict[str, Any] = Field(
        default_factory=dict, description="建议保留或补强的 assert 字段（严禁弱化原断言）"
    )
    draft_path: str = Field(default="", description="落盘的提案草案文件路径")
    red_green_verified: bool = Field(
        default=False, description="是否已完成原失败(红)→重跑通过(绿)闭环验证"
    )
    reason: str = Field(default="", description="修复原因与依据")


class AuthorProposal(BaseModel):
    """契约/覆盖缺口驱动的补测用例草案。"""

    case_name: str = Field(description="新用例名")
    method: str = Field(description="HTTP 方法")
    path: str = Field(description="接口路径（必须来自已知契约）")
    request: dict[str, Any] = Field(default_factory=dict)
    assert_: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)
    modeling_notes: list[str] = Field(
        default_factory=list,
        description="显式声明的存疑前提或未确认业务规则（禁止静默猜测）",
    )


class AgentLoopResult(BaseModel):
    """AgentLoop 单次执行的统一回执（无论成功、降级或被 Guardrail 拦截均不崩栈）。"""

    status: Literal["completed", "degraded", "blocked"] = "completed"
    mode: Literal["react", "pipeline"] = "react"
    agent_name: str = ""
    snapshot_id: str = ""
    output: Any = None
    degraded_reason: Optional[str] = None
    turns: int = 0
    tool_trace: list[dict[str, Any]] = Field(default_factory=list)
    handoffs: list[dict[str, str]] = Field(default_factory=list)

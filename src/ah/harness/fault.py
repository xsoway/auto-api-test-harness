"""单变量故障注入中间件与恢复因果验证（阶段 3）。

对齐《Requestly：不改后端，也能把真实页面的异常分支测出来》三条工程纪律：
1. **单变量变异**：每次注入只改一个异常条件（HTTP 状态码 / 业务码 / 空列表 / 缺字段 /
   未知枚举），其余响应信封与字段保持原样。
2. **GraphQL 操作作用域限制**：对 ``/graphql`` 注入必须显式声明 ``operation_name``，
   禁止全局污染所有 GraphQL 请求。
3. **卸载恢复因果验证（Teardown Causality）**：注入验证完成后卸载规则并复查接口恢复，
   证明异常确由注入触发而非缓存或环境残留。
"""

from __future__ import annotations

import copy
import json
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Callable, Iterator, Optional

import httpx


@dataclass
class FaultRule:
    """单变量响应变异规则。"""

    name: str
    path: str
    method: Optional[str] = None
    operation_name: Optional[str] = None
    status_code: Optional[int] = None
    business_code: Optional[Any] = None
    empty_list_path: Optional[str] = None
    drop_field: Optional[str] = None
    override_field: Optional[tuple[str, Any]] = None

    def __post_init__(self) -> None:
        if self.path.rstrip("/").endswith("/graphql") and not self.operation_name:
            raise ValueError(
                "GraphQL fault rule must specify operation_name (never match /graphql globally)"
            )
        active = [
            k
            for k, v in (
                ("status_code", self.status_code),
                ("business_code", self.business_code),
                ("empty_list_path", self.empty_list_path),
                ("drop_field", self.drop_field),
                ("override_field", self.override_field),
            )
            if v is not None
        ]
        if len(active) != 1:
            raise ValueError(
                f"FaultRule {self.name!r} must specify exactly ONE mutation variable, got {active}"
            )

    def matches(self, request: httpx.Request) -> bool:
        if self.method and request.method.upper() != self.method.upper():
            return False
        if request.url.path != self.path:
            return False
        if self.operation_name:
            try:
                body = json.loads(request.content.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return False
            if body.get("operationName") != self.operation_name:
                return False
        return True


def _set_dot_path(obj: dict[str, Any], dot_path: str, value: Any) -> None:
    parts = [p for p in dot_path.split(".") if p]
    cur: Any = obj
    for part in parts[:-1]:
        if not isinstance(cur, dict) or part not in cur:
            return
        cur = cur[part]
    if isinstance(cur, dict) and parts:
        cur[parts[-1]] = value


def _delete_dot_path(obj: dict[str, Any], dot_path: str) -> None:
    parts = [p for p in dot_path.split(".") if p]
    cur: Any = obj
    for part in parts[:-1]:
        if not isinstance(cur, dict) or part not in cur:
            return
        cur = cur[part]
    if isinstance(cur, dict) and parts:
        cur.pop(parts[-1], None)


def mutate_response(
    response: httpx.Response,
    rule: FaultRule,
    *,
    request: Optional[httpx.Request] = None,
) -> httpx.Response:
    """对单条 HTTP 响应执行单变量变异，保留原始信封与其他字段。"""
    req = request if request is not None else getattr(response, "_request", None)
    if rule.status_code is not None:
        return httpx.Response(
            status_code=rule.status_code,
            headers=response.headers,
            content=response.content,
            request=req,
        )

    try:
        payload = copy.deepcopy(response.json())
    except ValueError:
        return response

    if not isinstance(payload, dict):
        return response

    if rule.business_code is not None:
        payload["code"] = rule.business_code
    elif rule.empty_list_path is not None:
        _set_dot_path(payload, rule.empty_list_path, [])
    elif rule.drop_field is not None:
        _delete_dot_path(payload, rule.drop_field)
    elif rule.override_field is not None:
        target_path, new_val = rule.override_field
        _set_dot_path(payload, target_path, new_val)

    headers = dict(response.headers)
    headers.pop("content-length", None)
    return httpx.Response(
        status_code=response.status_code,
        headers=headers,
        json=payload,
        request=req,
    )


class FaultTransport(httpx.BaseTransport):
    """可插拔的单变量故障注入 httpx Transport 中间件。"""

    def __init__(self, inner: httpx.BaseTransport) -> None:
        self._inner = inner
        self._rules: list[FaultRule] = []
        self.hit_log: list[str] = []

    def enable(self, rule: FaultRule) -> None:
        self.disable(rule.name)
        self._rules.append(rule)

    def disable(self, rule_name: str) -> None:
        self._rules = [r for r in self._rules if r.name != rule_name]

    def clear(self) -> None:
        self._rules.clear()

    @contextmanager
    def inject(self, rule: FaultRule) -> Iterator[FaultRule]:
        """作用域注入：退出 ``with`` 块时自动卸载规则。"""
        self.enable(rule)
        try:
            yield rule
        finally:
            self.disable(rule.name)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        resp = self._inner.handle_request(request)
        for rule in self._rules:
            if rule.matches(request):
                self.hit_log.append(rule.name)
                return mutate_response(resp, rule, request=request)
        return resp

    def verify_recovery(
        self,
        request_fn: Callable[[], Any],
        is_healthy_fn: Callable[[Any], bool],
    ) -> bool:
        """卸载全部注入规则后复查接口恢复健康（因果闭环校验）。"""
        self.clear()
        resp = request_fn()
        return bool(is_healthy_fn(resp))

"""阶段 3 横向能力扩展单测（HAR 关联门禁 / 2×2 版本兼容矩阵 / 单变量故障注入）。"""

from __future__ import annotations

import httpx
import pytest

from ah.harness.fault import FaultRule, FaultTransport
from ah.predict.contract import build_version_compat_matrix, diff_openapi_specs
from ah.scenario.capture import (
    are_semantic_synonyms,
    evaluate_correlation_links,
    is_noise_value,
)

# ---------- 1. HAR 三态关联质量门禁 ----------


def test_noise_filtering_and_semantic_synonyms():
    assert is_noise_value("") is True
    assert is_noise_value(0) is True
    assert is_noise_value(1) is True
    assert is_noise_value(True) is True
    assert is_noise_value("ORD-99881") is False

    assert are_semantic_synonyms("user_id", "buyerId") is True
    assert are_semantic_synonyms("orderId", "trade_id") is True
    assert are_semantic_synonyms("skuId", "addressId") is False


def test_evaluate_correlation_links_green_amber_red_gates():
    upstream = [
        {"step_id": "s1", "field": "orderId", "selector": "$.data.orderId", "value": "ORD-100"},
        {"step_id": "s1", "field": "userId", "selector": "$.data.userId", "value": "USR-200"},
    ]
    # 2/2 命中（1 exact + 1 semantic）+ 1 个噪声值被跳过 → 关联率 1.0 → green
    green = evaluate_correlation_links(
        [
            {"field": "order_id", "value": "ORD-100"},
            {"field": "buyerId", "value": "USR-999"},
            {"field": "flag", "value": 1},
        ],
        upstream,
    )
    assert green["counts"]["exact"] == 1
    assert green["counts"]["semantic"] == 1
    assert green["counts"]["noise_skipped"] == 1
    assert green["gate"] == "green"
    assert green["ci_blocked"] is False

    # 1/2 命中 → 关联率 0.50 → amber (spot_check)
    amber = evaluate_correlation_links(
        [
            {"field": "order_id", "value": "ORD-100"},
            {"field": "couponCode", "value": "CPN-XYZ"},
        ],
        upstream,
    )
    assert amber["gate"] == "amber"
    assert amber["action"] == "spot_check"
    assert amber["ci_blocked"] is False

    # 0/2 命中 → 关联率 0.0 → red (block_ci)
    red = evaluate_correlation_links(
        [
            {"field": "couponCode", "value": "CPN-1"},
            {"field": "promoId", "value": "PRM-2"},
        ],
        upstream,
    )
    assert red["gate"] == "red"
    assert red["action"] == "block_ci"
    assert red["ci_blocked"] is True


# ---------- 2. OpenAPI Diff 分级 & 2×2 版本兼容矩阵 ----------


def _base_spec() -> dict:
    return {
        "openapi": "3.0.3",
        "paths": {
            "/api/orders": {
                "post": {
                    "requestBody": {
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["sku"],
                                    "properties": {"sku": {"type": "string"}},
                                }
                            }
                        }
                    },
                    "responses": {
                        "200": {
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "properties": {
                                            "id": {"type": "string"},
                                            "status": {
                                                "type": "string",
                                                "enum": ["CREATED", "PAID"],
                                            },
                                        },
                                    }
                                }
                            }
                        }
                    },
                }
            }
        },
    }


def test_openapi_diff_tiers_and_2x2_compat_matrix():
    old_spec = _base_spec()
    # 仅新增一个可选响应字段（无 Breaking）→ 缺样本的跨版本格必须标 UNASSESSED
    additive_spec = _base_spec()
    additive_spec["paths"]["/api/orders"]["post"]["responses"]["200"]["content"][
        "application/json"
    ]["schema"]["properties"]["currency"] = {"type": "string"}

    mat_additive = build_version_compat_matrix(old_spec, additive_spec)
    assert mat_additive["ci_blocked"] is False
    assert mat_additive["matrix"]["Old×Old"]["status"] == "PASS"
    assert mat_additive["matrix"]["New×New"]["status"] == "PASS"
    assert mat_additive["matrix"]["Old×New"]["status"] == "UNASSESSED"
    assert mat_additive["matrix"]["New×Old"]["status"] == "UNASSESSED"
    assert mat_additive["has_unassessed"] is True

    # 破坏性变更：新增必填请求字段 + 删除响应字段 + 枚举新增(Warning)
    breaking_spec = _base_spec()
    breaking_spec["paths"]["/api/orders"]["post"]["requestBody"]["content"][
        "application/json"
    ]["schema"]["required"].append("tenant_id")
    del breaking_spec["paths"]["/api/orders"]["post"]["responses"]["200"]["content"][
        "application/json"
    ]["schema"]["properties"]["id"]
    breaking_spec["paths"]["/api/orders"]["post"]["responses"]["200"]["content"][
        "application/json"
    ]["schema"]["properties"]["status"]["enum"].append("REFUNDED")

    diff = diff_openapi_specs(old_spec, breaking_spec)
    assert diff["ci_blocked"] is True
    assert diff["counts"]["Breaking"] == 2
    assert diff["counts"]["Warning"] == 1

    mat_break = build_version_compat_matrix(old_spec, breaking_spec)
    assert mat_break["matrix"]["Old×New"]["status"] == "INCOMPATIBLE"
    assert "AVC-02" in mat_break["matrix"]["Old×New"]["evidence"]
    assert "AVC-03" in mat_break["matrix"]["Old×New"]["evidence"]


# ---------- 3. 单变量故障注入中间件 + 卸载恢复因果校验 ----------


def test_fault_rule_enforces_single_variable_and_graphql_scope():
    with pytest.raises(ValueError, match="exactly ONE mutation variable"):
        FaultRule(name="multi", path="/api/orders", status_code=500, business_code=9999)

    with pytest.raises(ValueError, match="operation_name"):
        FaultRule(name="gql-global", path="/graphql", status_code=500)


def test_fault_transport_mutates_single_variable_and_verifies_recovery():
    def backend(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"code": 0, "data": {"items": [1, 2, 3], "nickname": "alice", "total": 3}},
        )

    transport = FaultTransport(httpx.MockTransport(backend))
    client = httpx.Client(transport=transport, base_url="https://stub.local")

    # 1) 注入空列表（保留 code=0、nickname、total）
    rule = FaultRule(name="empty-list", path="/api/orders", empty_list_path="data.items")
    with transport.inject(rule):
        mutated = client.get("/api/orders").json()
        assert mutated["code"] == 0
        assert mutated["data"]["items"] == []
        assert mutated["data"]["nickname"] == "alice"
        assert mutated["data"]["total"] == 3

    # 2) 退出 with 自动卸载，验证因果恢复
    recovered = transport.verify_recovery(
        lambda: client.get("/api/orders").json(),
        lambda body: body["code"] == 0 and body["data"]["items"] == [1, 2, 3],
    )
    assert recovered is True
    assert transport.hit_log == ["empty-list"]

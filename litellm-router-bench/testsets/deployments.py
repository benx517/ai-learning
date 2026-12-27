"""评测部署（deployment）注册表：用有含义的模型名描述 mock 部署。

三个 mock 部署对应样本 `ref_matrix` 的某一列（由 `ref_matrix.deployment_cols[部署 id]` 指定，
每个来源显式选 cheap/mid/flagship 三列），沿用原基准的逐样本结果；
mock 上游只按部署标识（id）取对应列，不在本地重新评测任何模型。

模型命名沿用官方 auto_router 示例的 luna / sol 体系，第三个 aster 作为高价旗舰档，
用于单部署基线、负载均衡与成本/延迟路由的第三选项（fast/capable 复杂度路由只使用前两个）。
"""
from __future__ import annotations

import re

DEPLOYMENTS = (
    {
        "id": "mock-gpt-6-luna",
        "short": "luna",
        "model": "openai/mock-gpt-6-luna",
        "tier": "fast",
        "price_mult": 1,
        "delay_ms": 5,
        "note": "低价快速档；列号由样本 deployment_cols 指定",
    },
    {
        "id": "mock-gpt-6.1-sol",
        "short": "sol",
        "model": "openai/mock-gpt-6.1-sol",
        "tier": "capable",
        "price_mult": 4,
        "delay_ms": 80,
        "note": "中价能力档；列号由样本 deployment_cols 指定",
    },
    {
        "id": "mock-gpt-6.1-aster",
        "short": "aster",
        "model": "openai/mock-gpt-6.1-aster",
        "tier": "flagship",
        "price_mult": 10,
        "delay_ms": 250,
        "note": "高价旗舰档；列号由样本 deployment_cols 指定",
    },
)

DEP_BY_ID = {d["id"]: d for d in DEPLOYMENTS}
DEP_BY_SHORT = {d["short"]: d for d in DEPLOYMENTS}
DEP_BY_MODEL = {d["model"]: d for d in DEPLOYMENTS}


def resolve_dep(value):
    """把输入（部署 id / 短名 / 模型名 / URL / [mock:xxx] 文本）解析为部署 dict；失败返回 None。"""
    if isinstance(value, dict):
        return value
    if value is None:
        return None
    s = str(value).strip().lower()
    if not s:
        return None
    for d in DEPLOYMENTS:
        if s == d["id"].lower() or s == d["short"].lower() or s == d["model"].lower():
            return d
    # URL 中的 /deploy/<tag>（tag 可带 __k=v 行为参数）
    m = re.search(r"/deploy/([^/?#]+)", s)
    if m:
        tag = m.group(1).split("__")[0]
        for d in DEPLOYMENTS:
            if tag in (d["id"].lower(), d["short"].lower()):
                return d
    # [mock:mock-gpt-6-luna] / 响应 model / x-litellm-model-id 等文本
    for d in DEPLOYMENTS:
        if d["id"].lower() in s:
            return d
    for d in DEPLOYMENTS:
        if re.search(r"(?<![a-z0-9])" + re.escape(d["short"].lower()) + r"(?![a-z0-9])", s):
            return d
    return None


def ref_slot(row: dict, dep) -> int:
    """部署在该样本 ref_matrix 中使用的列号（read `ref_matrix.deployment_cols[部署 id]`）；越界取最后一列。"""
    d = resolve_dep(dep) or DEPLOYMENTS[0]
    rm = row.get("ref_matrix") or {}
    arr = rm.get("scores") or rm.get("costs") or []
    if not arr:
        return 0
    cols = rm.get("deployment_cols") or {}
    k = cols.get(d["id"], 0)
    return min(int(k), len(arr) - 1)

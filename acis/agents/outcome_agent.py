"""OutcomeAgent - 记忆层 经验回放（ACIS 2.0）

查询历史高相似度案例中 outcome 为"有效"的案例，提取其行动建议，作为新的证据传递
给 Judge。与 RAG、KG 并列于记忆层节点。无有效案例时返回低置信度空结果，不干扰主流程。
"""
from __future__ import annotations

from acis.core.types import AgentOutput, RequestContext
from acis.knowledge.storage.repository import search_outcome_cases


class OutcomeAgent:
    name = "经验回放Agent"

    def run(self, context: RequestContext) -> AgentOutput:
        error = None
        try:
            cases = search_outcome_cases(context.crop, context.query, limit=3)
        except Exception as exc:
            cases = []
            error = exc
        if not cases:
            return AgentOutput(
                layer="记忆层", agent=self.name,
                claim="经验回放查询失败" if error else "无历史有效结果案例可回放",
                confidence=0.0 if error else 0.3,
                evidence={
                    "cases": [],
                    "backend": "sqlite",
                    "retrieval_status": "failed" if error else "no_results",
                    "error_type": type(error).__name__ if error else None,
                },
                warnings=[f"SQLite 经验回放不可用：{type(error).__name__}"] if error else [],
                recommendations=[],
                execution={
                    "status": "degraded" if error else "no_results",
                    "mode": "sqlite",
                    "error_type": type(error).__name__ if error else None,
                },
            )
        actions: list[str] = []
        decisions: list[str] = []
        for c in cases:
            if c.get("decision") and c["decision"] not in decisions:
                decisions.append(c["decision"])
            for a in (c.get("action_plan") or []):
                if a not in actions:
                    actions.append(a)
        return AgentOutput(
            layer="记忆层", agent=self.name,
            claim=f"回放{len(cases)}条历史有效案例，提取{len(actions)}条行动建议",
            confidence=0.6,
            evidence={"cases": cases, "backend": "sqlite", "historical_decisions": decisions},
            warnings=[],
            recommendations=actions[:3],
            execution={"status": "success", "mode": "sqlite", "case_count": len(cases)},
        )

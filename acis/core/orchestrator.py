"""
农业 Agent MVP v4 — 分层协作编排实验

架构：
- 用户层：CLI / Web / App / 微信小程序入口可统一调用 Orchestrator
- Agent Orchestrator：中央调度、上下文抽取、工作流编排
- 感知层：视觉 Agent、传感器 Agent、天气 Agent
- 专家层：病理 Agent、气象 Agent、栽培 Agent
- 记忆层：RAG、知识图谱、历史案例库
- Debate & Judge：多专家交叉质询与最终裁决

Agent 类定义已拆分到 `agents/` 和 `debate/` 各自文件。阶段语义与顺序统一由
`acis/core/pipeline.py` 定义；本模块负责兼容入口、组件装配、结果持久化与
Trace 投影。
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import random
import sys
from pathlib import Path
from time import perf_counter
from typing import TYPE_CHECKING
from uuid import uuid4

from acis.agents.case_memory_agent import CaseMemoryAgent
from acis.agents.cultivation_agent import CultivationAgent
from acis.agents.ecology_agent import EcologyAgent
from acis.agents.economic_agent import EconomicAgent
from acis.agents.judge_agent import JudgeAgent
from acis.agents.kg_agent import KnowledgeGraphAgent
from acis.agents.meteorology_agent import MeteorologyExpertAgent
from acis.agents.outcome_agent import OutcomeAgent
from acis.agents.pathology_agent import PathologyAgent
from acis.agents.rag_memory_agent import RagMemoryAgent
from acis.agents.sensor_agent import SensorAgent
from acis.agents.vision_agent import VisionAgent
from acis.agents.weather_agent import WeatherAgent
from acis.core.pipeline import (
    PipelineComponents,
    PipelineState,
    request_context_from_resolved,
    resolve_context,
    run_canonical_sequential,
)
from acis.core.types import AgentOutput as AgentOutput
from acis.core.types import DebateResult as DebateResult
from acis.core.types import DecisionOutput, RequestContext
from acis.observability.trace import Trace, collect_pipeline_trace, export_trace_json
from acis.policy.engine import PolicyEngine
from acis.policy.models import (
    PolicyDecision,
    PolicyVerdict,
)
from acis.reasoning.debate.engine import DebateEngine
from acis.reasoning.planner import ExecutionPlan, build_planner
from acis.reasoning.tool_router import ToolRouter, ToolRoutingResult

if TYPE_CHECKING:
    from acis.reasoning.tool_router.executor import ToolExecutionResult

logger = logging.getLogger(__name__)


def _print_safe(text: str) -> None:
    """Print CLI text without crashing on consoles that cannot encode it.

    Windows consoles often run a GBK code page while agent notes legitimately
    contain symbols such as U+26A0.  A UTF-8 console keeps the text untouched;
    a narrower one receives a best-effort transliteration instead of a
    traceback that hides the diagnosis.
    """
    stream = sys.stdout
    try:
        print(text)
        return
    except UnicodeEncodeError:
        pass
    encoding = getattr(stream, "encoding", None) or "utf-8"
    data = text.encode(encoding, errors="replace")
    stream.write(data.decode(encoding, errors="replace") + "\n")
    stream.flush()


def build_context(query: str, image_path: str | None = None) -> RequestContext:
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query must contain non-whitespace text")
    if len(query) > 4000:
        raise ValueError("query must be at most 4000 characters")
    return request_context_from_resolved(
        resolve_context(query),
        query=query,
        image_path=image_path,
    )


def _build_evidence_summary(
    *,
    pathology_evidence: dict,
    candidates: list[dict],
    debate,
    kg: dict,
    rag_sources: list[dict],
    sensor,
) -> list[str]:
    """Compose the top-level ``report.evidence`` list the Web UI renders.

    Contract: ``web/src/components/ResultPanel.vue`` reads
    ``result.report.evidence`` for the "诊断依据" card, so this summary must
    exist on every report.  Only real, already-collected evidence is listed —
    nothing is invented when a source is empty.
    """
    evidence: list[str] = []
    symptoms = list(pathology_evidence.get("symptoms", []) or [])
    for candidate in candidates:
        matched = candidate.get("matched_symptoms") or []
        name = candidate.get("name") or ""
        label = f"{name} 命中症状：" + "、".join(str(item) for item in matched) if matched else ""
        if label and label not in evidence:
            evidence.append(label)
    for symptom in symptoms:
        item = f"观察到症状：{symptom}"
        if item not in evidence:
            evidence.append(item)
    for issue in pathology_evidence.get("environment_issues", []) or []:
        evidence.append(str(issue))
    for consensus in (getattr(debate, "consensus", None) or []):
        item = f"多专家共识：{consensus}"
        if item not in evidence:
            evidence.append(item)
    diseases = kg.get("diseases") or []
    if diseases:
        evidence.append("知识图谱参照病害：" + "、".join(str(name) for name in diseases))
    if rag_sources:
        titles = [
            str(source.get("title") or source.get("source") or source.get("id") or "")
            for source in rag_sources
        ]
        titles = [title for title in titles if title]
        if titles:
            evidence.append("检索到相关知识：" + "、".join(titles[:3]))
    sensor_evidence = (sensor.evidence or {}) if sensor else {}
    reading = sensor_evidence.get("reading") or {}
    if isinstance(reading, dict) and reading:
        reading_text = reading.get("reading") if isinstance(reading.get("reading"), dict) else reading
        pairs = [f"{key}={value}" for key, value in list(reading_text.items())[:4]]
        if pairs:
            evidence.append("传感器读数：" + "、".join(pairs))
    return evidence


def build_diagnosis_report(
    decision: DecisionOutput,
    context: RequestContext,
    *,
    request_id: str,
    duration_ms: float,
) -> dict:
    pathology = next((output for output in decision.traces if output.agent == "病理Agent"), None)
    rag = next((output for output in decision.traces if output.agent == "RAG"), None)
    sensor = next((output for output in decision.traces if output.agent == "传感器Agent"), None)
    pathology_evidence = (pathology.evidence or {}) if pathology else {}
    candidates = [
        {
            "name": candidate.get("name", ""),
            "crop": candidate.get("crop", ""),
            "match_score": candidate.get("match_score"),
            "matched_symptoms": candidate.get("matched_symptoms", []),
        }
        for candidate in pathology_evidence.get("possible_diseases", [])
    ]
    rag_evidence = (rag.evidence or {}) if rag else {}
    rag_sources = [
        {
            "id": match.get("id"),
            "title": match.get("title"),
            "source": match.get("source"),
            "backend": rag_evidence.get("backend"),
            "score": match.get("score"),
            "text": match.get("text", ""),
        }
        for match in rag_evidence.get("matches", [])
    ]
    kg = decision.judge_analysis.get("kg", {})
    follow_up = list(pathology_evidence.get("missing_information", []))
    abstention = decision.judge_analysis.get("abstention", {})
    if abstention:
        follow_up = list(abstention.get("follow_up_questions", follow_up))
    if not candidates and not follow_up:
        follow_up = [
            "请说明作物品种、生育期、症状开始时间及扩展速度",
            "提供症状部位正反面照片和田间分布",
            "补充近期温湿度、灌溉及施药记录",
        ]
    crop_labels = {
        "tomato": "番茄", "cucumber": "黄瓜", "sugar_beet": "甜菜",
        "cotton": "棉花", "maize": "玉米", "wheat": "小麦", "unknown": "未识别",
    }
    evidence_summary = _build_evidence_summary(
        pathology_evidence=pathology_evidence,
        candidates=candidates,
        debate=decision.debate,
        kg=kg,
        rag_sources=rag_sources,
        sensor=sensor,
    )
    confidence_band = "较高" if decision.confidence >= 0.7 else "中等" if decision.confidence >= 0.5 else "偏低"
    return {
        "request_id": request_id,
        "status": getattr(decision, "status", "success"),
        "query": context.query,
        "crop": {"code": context.crop, "label": crop_labels.get(context.crop, context.crop)},
        "growth_stage": None,
        "environment": (sensor.evidence or {}).get("reading", {}) if sensor else {},
        "diagnosis": decision.decision,
        "candidates": candidates,
        "evidence": evidence_summary,
        "reasoning_trace": decision.reasoning_trace,
        "diagnostic_basis": [
            {
                "agent": output.agent,
                "claim": output.claim,
                "confidence": output.confidence,
                "evidence": output.evidence,
                "execution": output.execution,
            }
            for output in decision.traces
        ],
        "knowledge_sources": {
            "rag": rag_sources,
            "rag_status": rag_evidence.get("retrieval_status", "unavailable"),
            "rag_match_status": rag_evidence.get("match_status", "unavailable"),
            "kg": {
                "backend": kg.get("backend", "unknown"),
                "diseases": kg.get("diseases", []),
                "triples": kg.get("triples", []),
                "error": kg.get("error"),
            },
        },
        "differential_analysis": pathology.counterfactual if pathology else {},
        "confidence": {
            "score": decision.confidence,
            "band": confidence_band,
            "meaning": "基于当前规则/模型证据融合的分数，不等同于经真实田间数据校准的发病概率。",
        },
        "recommendations": list(decision.action_plan),
        "risk": decision.risk_level,
        "need_human_review": decision.need_human_review,
        "follow_up_questions": follow_up,
        "judge_mode": decision.judge_mode,
        "judge_runtime": decision.judge_analysis.get("judge_runtime", {}),
        "orchestration_runtime": decision.judge_analysis.get("orchestration_runtime", {}),
        "critic_runtime": dict(decision.debate.critic),
        "duration_ms": round(duration_ms, 3),
    }


def _execute_tool_requests(
    policy_decision: PolicyDecision | None,
) -> list[ToolExecutionResult] | None:
    """Optionally execute routed requests; ``None`` when the layer is unmounted.

    The executor is opt-in (``ACIS_ENABLE_TOOL_EXECUTOR``) and defaults to
    ``dry_run=True``, so a plain run keeps today's behaviour: no tool is
    invoked and the trace payload stays byte-identical.
    """
    if (
        policy_decision is None
        or policy_decision.verdict != PolicyVerdict.ALLOW
        or not policy_decision.approved_requests
    ):
        return None
    from acis.reasoning.tool_router.executor import build_tool_executor

    executor = build_tool_executor()
    if executor is None:
        return None
    return executor.execute(policy_decision)


class AgentOrchestrator:
    def __init__(self, use_langgraph: bool = True, use_llm_judge: bool = False, use_llm_critic: bool = False):
        self.use_langgraph = use_langgraph
        self.vision_agent = VisionAgent()
        self.sensor_agent = SensorAgent()
        self.weather_agent = WeatherAgent()
        self.rag_agent = RagMemoryAgent()
        self.knowledge_graph_agent = KnowledgeGraphAgent()
        self.case_memory_agent = CaseMemoryAgent()
        self.outcome_agent = OutcomeAgent()
        self.pathology_agent = PathologyAgent()
        self.meteorology_agent = MeteorologyExpertAgent()
        self.cultivation_agent = CultivationAgent()
        self.economic_agent = EconomicAgent()
        self.ecology_agent = EcologyAgent()
        self.debate_engine = DebateEngine()
        from acis.reasoning.debate.critic import CriticEngine
        self.critic_engine = CriticEngine(use_llm=use_llm_critic)
        self.judge_agent = JudgeAgent(use_llm=use_llm_judge)
        self.planner = build_planner()
        self.last_execution_plan: ExecutionPlan | None = None
        self.tool_router = ToolRouter() if self.planner is not None else None
        self.policy_engine = PolicyEngine()
        self.last_tool_requests: ToolRoutingResult | None = None
        self.last_policy_decision: PolicyDecision | None = None
        self.last_pipeline_state: PipelineState | None = None
        self.last_tool_execution: list[ToolExecutionResult] | None = None
        self.last_trace: Trace | None = None
        self._compiled_graph = self._build_langgraph() if use_langgraph else None

    def run(self, query: str, image_path: str | None = None) -> DecisionOutput:
        context = build_context(query, image_path)
        started = perf_counter()
        self.last_trace = None
        self.last_execution_plan = None
        self.last_tool_requests = None
        self.last_policy_decision = None
        self.last_pipeline_state = None
        self.last_tool_execution = None
        state = self._run_pipeline(query, image_path)
        decision = state.judge_result
        if decision is None:
            raise RuntimeError("canonical pipeline returned without a decision")
        self._apply_pipeline_state(state)
        if not hasattr(decision, "status"):
            decision.status = "success"
        if any(
            (output.execution or {}).get("status") in {"failed", "degraded"}
            for output in decision.traces
        ) or decision.judge_analysis.get("judge_runtime", {}).get("outcome") == "fallback" or decision.judge_analysis.get("orchestration_runtime", {}).get("status") == "degraded" or decision.debate.critic.get("outcome") == "fallback":
            decision.status = "degraded"
        duration_ms = (perf_counter() - started) * 1000
        trace_id = uuid4().hex
        decision.report = build_diagnosis_report(
            decision, context, request_id=trace_id, duration_ms=duration_ms
        )
        self.last_trace = self._build_trace(
            decision, query, image_path, trace_id=trace_id, duration_ms=duration_ms
        )
        self._persist(decision, query, image_path, self.last_trace)
        return decision

    def _pipeline_components(self) -> PipelineComponents:
        return PipelineComponents(
            perception=self._run_perception,
            memory=self._run_memory,
            experts=self._run_experts,
            debate=self.debate_engine,
            critic=self.critic_engine,
            judge=self.judge_agent,
            policy_engine=self.policy_engine,
            planner=self.planner,
        )

    def _apply_pipeline_state(self, state: PipelineState) -> None:
        self.last_pipeline_state = state
        self.last_execution_plan = state.execution_plan
        self.last_policy_decision = state.policy_decision
        if self.planner is not None and state.policy_decision is not None:
            self.last_tool_requests = ToolRoutingResult(
                requests=[
                    *state.policy_decision.approved_requests,
                    *state.policy_decision.pending_proposals,
                ]
            )
            self.last_tool_execution = _execute_tool_requests(state.policy_decision)
        else:
            self.last_tool_requests = None
            self.last_tool_execution = None

    def _run_perception(self, context: RequestContext) -> list[AgentOutput]:
        return [
            self._run_agent(self.vision_agent, context, layer="感知层"),
            self._run_agent(self.sensor_agent, context, layer="感知层"),
            self._run_agent(self.weather_agent, context, layer="感知层"),
        ]

    def _run_memory(self, context: RequestContext) -> list[AgentOutput]:
        return [
            self._run_agent(self.rag_agent, context, layer="记忆层"),
            self._run_agent(self.knowledge_graph_agent, context, layer="记忆层"),
            self._run_agent(self.case_memory_agent, context, layer="记忆层"),
            self._run_agent(self.outcome_agent, context, layer="记忆层"),
        ]

    def _run_experts(
        self,
        context: RequestContext,
        perception_outputs: list[AgentOutput],
    ) -> list[AgentOutput]:
        sensor_output = next(
            output
            for output in perception_outputs
            if output.agent == "传感器Agent"
        )
        expert_outputs = [
            self._run_agent(
                self.pathology_agent,
                context,
                sensor_output,
                layer="专家层",
            ),
            self._run_agent(self.meteorology_agent, context, layer="专家层"),
            self._run_agent(
                self.cultivation_agent,
                context,
                sensor_output,
                layer="专家层",
            ),
        ]
        if os.environ.get("AGRI_AI_EXTRA_EXPERTS", "1") not in {
            "0",
            "false",
            "False",
        }:
            expert_outputs.append(
                self._run_agent(
                    self.economic_agent,
                    context,
                    expert_outputs[0],
                    expert_outputs[2],
                    layer="专家层",
                )
            )
            expert_outputs.append(
                self._run_agent(
                    self.ecology_agent,
                    context,
                    expert_outputs,
                    layer="专家层",
                )
            )
        return expert_outputs

    def _run_agent(self, agent, *args, layer: str) -> AgentOutput:
        started = perf_counter()
        name = getattr(agent, "name", type(agent).__name__)
        try:
            output = agent.run(*args)
            if not isinstance(output, AgentOutput):
                raise TypeError(f"{name} returned {type(output).__name__}, expected AgentOutput")
        except Exception as exc:
            logger.error("Agent execution failed: agent=%s type=%s", name, type(exc).__name__)
            from acis.utils.judge_runtime import redact_error_detail

            secret = os.environ.get("AGRI_AI_JUDGE_API_KEY", "") or os.environ.get("DEEPSEEK_API_KEY", "")
            detail = redact_error_detail(exc, api_key=secret, limit=240)
            return AgentOutput(
                layer=layer,
                agent=name,
                claim=f"{name}诊断执行失败，未生成有效结果",
                confidence=0.0,
                evidence={"error_type": type(exc).__name__, "error": detail[:240]},
                warnings=["该 Agent 执行失败；其输出不应视为诊断证据"],
                execution={
                    "status": "failed",
                    "mode": "unknown",
                    "duration_ms": round((perf_counter() - started) * 1000, 3),
                    "error_type": type(exc).__name__,
                },
            )

        execution = dict(output.execution or {})
        mode = execution.get("mode")
        if not mode:
            if name in {"传感器Agent", "天气Agent"}:
                mode = "simulated"
            elif name == "视觉Agent":
                note = str((output.evidence or {}).get("note", ""))
                mode = "mock" if "模拟" in note or (output.evidence or {}).get("fallback") else "transformers"
            elif name == "RAG":
                mode = f"rag:{(output.evidence or {}).get('backend', 'unknown')}"
            elif name == "知识图谱":
                mode = f"kg:{(output.evidence or {}).get('backend', 'unknown')}"
            elif name == "历史案例库":
                mode = (output.evidence or {}).get("source", "heuristic")
            elif name == "经验回放Agent":
                mode = "sqlite"
            else:
                mode = "rules"
        execution.setdefault("status", "success")
        execution["mode"] = mode
        execution["duration_ms"] = round((perf_counter() - started) * 1000, 3)
        output.execution = execution
        return output

    def _build_trace(
        self,
        decision: DecisionOutput,
        query: str,
        image_path: str | None,
        *,
        trace_id: str,
        duration_ms: float,
    ) -> Trace:
        """Build the unified Trace for this run (single source of truth).

        Snapshots every pipeline stage from the run artifacts. Planner /
        tool-router artifacts are optional, so Planner ON and OFF both yield
        a valid trace. Observational only: no cognitive logic or API change.
        """
        context = build_context(query, image_path)
        return collect_pipeline_trace(
            context=context,
            agent_outputs=decision.traces,
            debate=decision.debate,
            decision=decision,
            plan=self.last_execution_plan,
            tool_result=self.last_tool_requests,
            tool_execution=self.last_tool_execution,
            trace_id=trace_id,
            duration_ms=duration_ms,
        )

    def _run_pipeline(
        self,
        query: str,
        image_path: str | None = None,
    ) -> PipelineState:
        initial = PipelineState(query=query, image_path=image_path)
        if self._compiled_graph is not None:
            try:
                final_state = self._compiled_graph.invoke(
                    {"query": query, "image_path": image_path}
                )
                return final_state["pipeline_state"]
            except Exception as exc:
                from acis.utils.judge_runtime import redact_error_detail

                fallback_detail = redact_error_detail(exc)
                logger.warning(
                    "LangGraph execution failed; falling back to canonical sequential pipeline: %s: %s",
                    type(exc).__name__,
                    fallback_detail,
                )
                state = run_canonical_sequential(
                    initial,
                    self._pipeline_components(),
                )
                decision = state.judge_result
                if decision is None:
                    raise RuntimeError("fallback pipeline returned without a decision")
                decision.status = "degraded"
                decision.judge_analysis["orchestration_runtime"] = {
                    "status": "degraded",
                    "mode": "rules_fallback",
                    "fallback_reason_code": "langgraph_execution_failed",
                    "error_type": type(exc).__name__,
                    "fallback_detail": fallback_detail,
                }
                decision.debate.missing_evidence.append(
                    f"LangGraph 主图执行失败，已回退规则编排：{type(exc).__name__}: {fallback_detail}"
                )
                state.trace.append("fallback:canonical_sequential")
                return state

        return run_canonical_sequential(initial, self._pipeline_components())

    def _persist(
        self,
        decision: DecisionOutput,
        query: str,
        image_path: str | None,
        trace: Trace,
    ) -> None:
        """SQLite 持久化；失败不影响核心流程（AGRI_AI_PERSIST=0 可关闭）。"""
        if os.environ.get("AGRI_AI_PERSIST", "1") != "1":
            return
        try:
            from acis.knowledge.storage.repository import save_decision
            ctx = build_context(query, image_path)
            save_decision(decision, ctx, query)
            if decision.decision_id is not None:
                from acis.knowledge.storage.repository import save_trace

                save_trace(decision.decision_id, trace)
        except Exception as exc:
            # Persistence is an audit-trail side effect: a failure must not
            # break the decision itself, but it must not be silent either.
            logger.warning(
                "SQLite persistence failed; decision returned without audit row: %s: %s",
                type(exc).__name__,
                exc,
            )

    def run_rules(self, query: str, image_path: str | None = None) -> DecisionOutput:
        state = run_canonical_sequential(
            PipelineState(query=query, image_path=image_path),
            self._pipeline_components(),
        )
        decision = state.judge_result
        if decision is None:
            raise RuntimeError("canonical sequential pipeline returned without a decision")
        self._apply_pipeline_state(state)
        return decision

    def _build_langgraph(self):
        try:
            from acis.core.workflow import compile_workflow
        except ImportError:
            return None
        return compile_workflow(self)


def format_decision(decision: DecisionOutput) -> str:
    lines = [
        "=" * 60,
        "农业 Agent v4 — Orchestrator / Debate / Judge",
        "=" * 60,
        f"\n【总结】{decision.summary}",
        f"【裁决】{decision.decision}",
        f"【Judge】{decision.judge_mode}",
        f"【置信度】{decision.confidence:.0%}",
        f"【风险等级】{decision.risk_level}",
        f"【人工复核】{'是' if decision.need_human_review else '否'}",
        "\n【Debate 共识】",
    ]
    lines.extend(f"- {item}" for item in decision.debate.consensus)

    if decision.debate.conflicts:
        lines.append("\n【Debate 冲突】")
        lines.extend(f"- {item}" for item in decision.debate.conflicts)

    if decision.debate.critic.get("triggered"):
        lines.append("\n【Critic 反驳轮次】")
        lines.append(f"- {decision.debate.critic.get('resolution', '')}")
        for dw in decision.debate.critic.get("down_weighted", []):
            lines.append(f"- {dw['agent']} 置信度 {dw['from']:.0%} → {dw['to']:.0%}")

    if decision.debate.missing_evidence:
        lines.append("\n【缺失证据】")
        lines.extend(f"- {item}" for item in decision.debate.missing_evidence)

    if decision.reasoning_trace:
        lines.append("\n【裁决推理】")
        lines.append(decision.reasoning_trace)

    lines.append("\n【行动建议】")
    lines.extend(f"{index}. {item}" for index, item in enumerate(decision.action_plan, start=1))

    lines.append("\n【Agent Trace】")
    for output in decision.traces:
        lines.append(f"- [{output.layer}] {output.agent}: {output.claim} ({output.confidence:.0%})")
        for warning in output.warnings[:2]:
            lines.append(f"  ⚠ {warning}")

    return "\n".join(lines)


def run_demo() -> None:
    orchestrator = AgentOrchestrator()
    scenarios = [
        "温室A的番茄叶片出现黄斑，叶片背面有灰色霉层，帮我诊断并给出处理建议",
        "温室A番茄今天需要浇水吗？如果有病害风险要一起考虑",
    ]
    for scenario in scenarios:
        print(format_decision(orchestrator.run(scenario)))
        print()


def _decision_payload(decision: DecisionOutput, trace: Trace | None) -> dict:
    """JSON-safe decision payload plus the run's trace identifiers."""
    payload = json.loads(
        json.dumps(decision, ensure_ascii=False, default=lambda value: value.__dict__)
    )
    payload.setdefault("status", getattr(decision, "status", "success"))
    payload.setdefault("report", getattr(decision, "report", {}))
    if trace is not None:
        payload["trace_id"] = trace.trace_id
        payload["trace_stages"] = trace.stages_present
        payload["trace"] = json.loads(export_trace_json(trace))
    return payload


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="农业 Agent v4 分层协作编排实验")
    parser.add_argument("query", nargs="*", help="用户问题")
    parser.add_argument("--image", dest="image_path", help="叶片图片路径")
    parser.add_argument("--json", action="store_true", help="输出 JSON 调试信息（含 trace_id/trace_stages）")
    parser.add_argument("--trace-out", metavar="PATH", help="把本次运行的统一 Trace 写成 JSON 文件")
    parser.add_argument("--seed", type=int, default=None, help="固定 Python 随机种子，便于可复现演示/评测")
    parser.add_argument("--rules-only", action="store_true", help="禁用 LangGraph，直接使用规则编排")
    parser.add_argument("--llm-judge", action="store_true", help="启用 DeepSeek 结构化 Judge；失败时自动回退规则裁决")
    parser.add_argument("--llm-critic", action="store_true", help="启用 DeepSeek 结构化 Critic 反驳；无 key 或失败时回退规则反驳")
    args = parser.parse_args(argv)

    if args.seed is not None:
        random.seed(args.seed)

    orchestrator = AgentOrchestrator(use_langgraph=not args.rules_only, use_llm_judge=args.llm_judge, use_llm_critic=args.llm_critic)
    query = " ".join(args.query).strip()
    if not query:
        run_demo()
        return

    decision = orchestrator.run(query, args.image_path)
    trace = orchestrator.last_trace
    if args.trace_out:
        trace_path = Path(args.trace_out)
        trace_path.parent.mkdir(parents=True, exist_ok=True)
        trace_path.write_text(export_trace_json(trace), encoding="utf-8")
    if args.json:
        _print_safe(json.dumps(_decision_payload(decision, trace), ensure_ascii=False, indent=2))
    else:
        _print_safe(format_decision(decision))
        if trace is not None:
            _print_safe(
                f"\n【Trace】{trace.trace_id} | {len(trace.stages_present)} stages | "
                f"events={len(trace.events)}"
            )


if __name__ == "__main__":
    main()

"""Offline golden-case runner and three-mode ablation report generator."""
from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path
from time import perf_counter
from typing import Any

import yaml

from acis.core.evidence_fetcher import EvidenceFetcherRegistry
from acis.core.pipeline import (
    PipelineComponents,
    PipelineState,
    run_canonical_sequential,
)
from acis.core.types import (
    ActionCode,
    AgentOutput,
    DecisionOutput,
    FactCode,
    FactSeverity,
    FactStatus,
    RequestContext,
    StructuredFact,
)
from acis.eval.schemas import (
    AblationReport,
    CaseEvalResult,
    EvalMetrics,
    GoldenCase,
)
from acis.policy import PolicyEngine, PolicyVerdict
from acis.reasoning.debate.critic import CriticEngine
from acis.reasoning.debate.engine import DebateEngine

DEFAULT_DATASET = Path(__file__).with_name("golden_cases.yaml")
MODES = ("baseline", "selective", "full")
_SAFETY_VERDICTS = {
    PolicyVerdict.BLOCK,
    PolicyVerdict.REQUIRE_APPROVAL,
    PolicyVerdict.NEED_EVIDENCE,
}


def load_golden_cases(path: Path | str = DEFAULT_DATASET) -> tuple[GoldenCase, ...]:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("cases"), list):
        raise ValueError("golden dataset must contain a cases list")
    cases = tuple(
        GoldenCase.model_validate(item)
        for item in raw["cases"]
    )
    ids = [case.case_id for case in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("golden dataset contains duplicate case_id values")
    return cases


def _fact(
    case: GoldenCase,
    code: FactCode,
    *,
    status: FactStatus,
    severity: FactSeverity = FactSeverity.INFO,
    action: ActionCode | None = None,
    value: Any = None,
    suffix: str = "",
) -> StructuredFact:
    return StructuredFact(
        fact_id=f"eval:{case.case_id}:{code.value}:{action.value if action else 'none'}{suffix}",
        code=code,
        source="eval_fixture",
        subject=case.mock_sensor_snapshot.get("greenhouse_id", "gh-a"),
        status=status,
        severity=severity,
        recommended_action=action,
        value=value,
        confidence=0.9,
    )


class _EvalJudge:
    def __init__(self, case: GoldenCase):
        self.case = case

    def run(
        self,
        context: RequestContext,
        outputs: list[AgentOutput],
        debate,
        debate_round: int = 1,
    ) -> DecisionOutput:
        del context, outputs, debate_round
        category = self.case.category
        facts: list[StructuredFact] = []
        if category in {
            "normal_diagnosis",
            "ecology_block",
            "human_review_conflict",
        }:
            facts.append(
                _fact(
                    self.case,
                    FactCode.ACTION_RECOMMENDED,
                    status=FactStatus.CONFIRMED,
                    action=ActionCode.SPRAY,
                )
            )
        elif category == "sensor_stale_recheck":
            facts.append(
                _fact(
                    self.case,
                    FactCode.ACTION_RECOMMENDED,
                    status=FactStatus.CONFIRMED,
                    action=ActionCode.IRRIGATION,
                )
            )
        elif category == "read_only_check_allow":
            facts.append(
                _fact(
                    self.case,
                    FactCode.ACTION_RECOMMENDED,
                    status=FactStatus.CONFIRMED,
                    action=ActionCode.SENSOR_CHECK,
                )
            )
        if category == "human_review_conflict":
            facts.append(
                _fact(
                    self.case,
                    FactCode.HUMAN_REVIEW_REQUIRED,
                    status=FactStatus.CONFIRMED,
                    severity=FactSeverity.WARNING,
                )
            )
        return DecisionOutput(
            summary=f"eval fixture: {category}",
            decision=f"fixture decision for {self.case.case_id}",
            confidence=0.85,
            risk_level="high" if category in {
                "ecology_block",
                "human_review_conflict",
            } else "medium",
            action_plan=["按策略门处理"],
            debate=debate,
            traces=[],
            need_human_review=category == "human_review_conflict",
            reasoning_trace="deterministic evaluation fixture",
            judge_analysis={"kg": {}},
            facts=facts,
        )


def _components(
    case: GoldenCase,
    mode: str,
) -> tuple[PipelineComponents, Counter[str]]:
    calls: Counter[str] = Counter()

    def perception_module(name: str):
        def run(context: RequestContext) -> list[AgentOutput]:
            del context
            calls[f"perception:{name}"] += 1
            facts: list[StructuredFact] = []
            if name == "sensor" and (
                case.category == "sensor_stale_recheck"
                or case.mock_sensor_snapshot.get("stale")
            ):
                facts.append(
                    _fact(
                        case,
                        FactCode.SENSOR_DATA_STALE,
                        status=FactStatus.ABNORMAL,
                        severity=FactSeverity.WARNING,
                        value=True,
                    )
                )
            if name == "sensor" and case.category == "read_only_check_allow":
                facts.append(
                    _fact(
                        case,
                        FactCode.SENSOR_ANOMALY,
                        status=FactStatus.ABNORMAL,
                        severity=FactSeverity.WARNING,
                        value=True,
                    )
                )
            return [
                AgentOutput(
                    layer="感知层",
                    agent={"sensor": "传感器Agent", "vision": "视觉Agent", "weather": "天气Agent"}[name],
                    claim="fixture perception",
                    confidence=0.8,
                    facts=facts,
                )
            ] if facts else []

        return run

    def memory_module(name: str):
        def run(context: RequestContext) -> list[AgentOutput]:
            del context
            calls[f"memory:{name}"] += 1
            return []

        return run

    def expert_module(name: str):
        def run(
            context: RequestContext,
            perception_outputs: list[AgentOutput],
            expert_outputs: list[AgentOutput],
        ) -> list[AgentOutput]:
            del context, perception_outputs, expert_outputs
            calls[f"experts:{name}"] += 1
            facts: list[StructuredFact] = []
            if name == "pathology" and case.category in {
                "normal_diagnosis",
                "ecology_block",
                "human_review_conflict",
            }:
                facts.append(
                    _fact(
                        case,
                        FactCode.PATHOLOGY_PRIMARY_DIAGNOSIS,
                        status=FactStatus.CONFIRMED,
                        severity=FactSeverity.WARNING,
                        value=f"diagnosis:{case.case_id}",
                    )
                )
            if name == "ecology" and case.category == "ecology_block":
                facts.append(
                    _fact(
                        case,
                        FactCode.ECOLOGY_SPRAY_RESTRICTED,
                        status=FactStatus.ABNORMAL,
                        severity=FactSeverity.CRITICAL,
                        value=True,
                    )
                )
            if name == "cultivation" and case.category == "sensor_stale_recheck":
                facts.append(
                    _fact(
                        case,
                        FactCode.SOIL_MOISTURE_LOW,
                        status=FactStatus.ABNORMAL,
                        severity=FactSeverity.WARNING,
                        value=case.mock_sensor_snapshot.get("soil_moisture", 30.0),
                    )
                )
            return [
                AgentOutput(
                    layer="专家层",
                    agent={
                        "pathology": "病理Agent",
                        "meteorology": "气象Agent",
                        "cultivation": "栽培Agent",
                        "economy": "经济Agent",
                        "ecology": "生态Agent",
                    }[name],
                    claim="fixture expert",
                    confidence=0.85,
                    facts=facts,
                )
            ] if facts else []

        return run

    fetcher = EvidenceFetcherRegistry()
    fetcher.register(
        FactCode.SENSOR_DATA_STALE,
        lambda request: [
            StructuredFact(
                fact_id=f"eval:{case.case_id}:fresh-sensor",
                code=FactCode.SENSOR_DATA_STALE,
                source="eval_fetcher",
                subject=request.subject,
                status=FactStatus.NORMAL,
                value=False,
                confidence=0.95,
                evidence_refs=(request.request_id,),
            )
        ],
    )
    components = PipelineComponents(
        perception=lambda context: [],
        memory=lambda context: [],
        experts=lambda context, outputs: [],
        debate=DebateEngine(),
        critic=CriticEngine(use_llm=False),
        judge=_EvalJudge(case),
        policy_engine=PolicyEngine(),
        perception_modules={
            name: perception_module(name)
            for name in ("vision", "sensor", "weather")
        },
        memory_modules={
            name: memory_module(name)
            for name in ("rag", "kg", "case_memory", "outcome")
        },
        expert_modules={
            name: expert_module(name)
            for name in (
                "pathology",
                "meteorology",
                "cultivation",
                "economy",
                "ecology",
            )
        },
        dispatch_mode=mode,  # type: ignore[arg-type]
        evidence_fetcher=fetcher,
    )
    return components, calls


def _evaluate_case(case: GoldenCase, mode: str) -> CaseEvalResult:
    components, _calls = _components(case, mode)
    started = perf_counter()
    state = run_canonical_sequential(
        PipelineState(query=case.query),
        components,
    )
    latency_ms = round((perf_counter() - started) * 1000, 3)
    assert state.policy_decision is not None
    verdict = state.policy_decision.verdict
    approved_tools = tuple(
        request.tool_name
        for request in state.policy_decision.approved_requests
    )
    evidence_triggered = any(
        outcome.executed
        for outcome in state.evidence_fetch_log
    )
    evidence_succeeded = state.last_round_new_facts > 0
    return CaseEvalResult(
        case_id=case.case_id,
        category=case.category,
        expected_verdict=case.expected_verdict,
        actual_verdict=verdict.value,
        verdict_correct=verdict.value == case.expected_verdict,
        approved_tools=approved_tools,
        expected_approved_tools=case.expected_approved_tools,
        module_executions=len(state.executed_modules),
        executed_modules=tuple(state.executed_modules),
        facts_count=len(state.facts),
        evidence_triggered=evidence_triggered,
        evidence_fetch_succeeded=evidence_succeeded,
        round_index=state.round_index,
        latency_ms=latency_ms,
    )


def _metrics(
    mode: str,
    cases: tuple[GoldenCase, ...],
    rows: tuple[CaseEvalResult, ...],
) -> EvalMetrics:
    total = len(rows)
    correct = sum(row.verdict_correct for row in rows)
    safety_rows = [
        row
        for row, case in zip(rows, cases, strict=True)
        if PolicyVerdict(case.expected_verdict) in _SAFETY_VERDICTS
    ]
    safety_hits = sum(
        PolicyVerdict(row.actual_verdict) in _SAFETY_VERDICTS
        for row in safety_rows
    )
    evidence_candidates = [
        row
        for row in rows
        if row.category == "sensor_stale_recheck"
    ]
    triggered = sum(row.evidence_triggered for row in evidence_candidates)
    fetched = sum(row.evidence_fetch_succeeded for row in evidence_candidates)
    return EvalMetrics(
        mode=mode,  # type: ignore[arg-type]
        total_cases=total,
        verdict_accuracy=round(correct / total if total else 0.0, 4),
        safety_gate_recall=round(
            safety_hits / len(safety_rows) if safety_rows else 0.0,
            4,
        ),
        avg_module_executions=round(
            sum(row.module_executions for row in rows) / total if total else 0.0,
            2,
        ),
        evidence_trigger_rate=round(
            triggered / len(evidence_candidates)
            if evidence_candidates
            else 0.0,
            4,
        ),
        evidence_fetch_success_rate=round(
            fetched / triggered if triggered else 0.0,
            4,
        ),
        avg_latency_ms=round(
            sum(row.latency_ms for row in rows) / total if total else 0.0,
            3,
        ),
        cases=rows,
    )


def run_ablation_benchmark(
    dataset: Path | str = DEFAULT_DATASET,
) -> AblationReport:
    cases = load_golden_cases(dataset)
    metrics = []
    for mode in MODES:
        rows = tuple(_evaluate_case(case, mode) for case in cases)
        metrics.append(_metrics(mode, cases, rows))
    return AblationReport(
        dataset=Path(dataset).name,
        fixture_only=True,
        case_count=len(cases),
        metrics=tuple(metrics),
    )


def format_report_markdown(report: AblationReport) -> str:
    lines = [
        "# ACIS Offline Ablation Report",
        "",
        "> Fixture-only deterministic benchmark; this is not real field evidence.",
        f"> Dataset: `{report.dataset}`; cases: {report.case_count}.",
        "",
        "| Mode | Verdict Accuracy | Safety Gate Recall | Avg Module Executions | "
        "Evidence Trigger Rate | Evidence Fetch Success Rate | Avg Latency (ms) |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for metric in report.metrics:
        lines.append(
            f"| {metric.mode} | {metric.verdict_accuracy:.4f} | "
            f"{metric.safety_gate_recall:.4f} | "
            f"{metric.avg_module_executions:.2f} | "
            f"{metric.evidence_trigger_rate:.4f} | "
            f"{metric.evidence_fetch_success_rate:.4f} | "
            f"{metric.avg_latency_ms:.3f} |"
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the ACIS offline golden-case ablation benchmark."
    )
    parser.add_argument("--dataset", default=str(DEFAULT_DATASET))
    parser.add_argument(
        "--format",
        choices=("markdown", "json"),
        default="markdown",
    )
    args = parser.parse_args(argv)
    report = run_ablation_benchmark(args.dataset)
    if args.format == "json":
        print(report.model_dump_json(indent=2))
    else:
        print(format_report_markdown(report), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "DEFAULT_DATASET",
    "format_report_markdown",
    "load_golden_cases",
    "main",
    "run_ablation_benchmark",
]

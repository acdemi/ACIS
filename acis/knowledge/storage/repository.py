"""Repository: save / list / get decisions."""
from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime

from acis.core.types import DecisionOutput, RequestContext
from acis.knowledge.storage.db import connection

_JSON_FIELDS = ("action_plan", "traces", "debate", "judge_analysis", "trace_json", "report_json")


def save_decision(decision: DecisionOutput, context: RequestContext, query: str) -> int:
    """Persist a decision and stamp its ``decision_id``. Returns the new row id."""
    traces_json = json.dumps([asdict(t) for t in decision.traces], ensure_ascii=False, default=str)
    debate_json = json.dumps(asdict(decision.debate), ensure_ascii=False, default=str)
    analysis_json = json.dumps(decision.judge_analysis, ensure_ascii=False, default=str)
    actions_json = json.dumps(decision.action_plan, ensure_ascii=False)
    report_json = json.dumps(getattr(decision, "report", {}), ensure_ascii=False, default=str)
    with connection() as conn:
        cur = conn.execute(
            """INSERT INTO decisions
               (created_at, greenhouse_id, crop, intent, query, decision, confidence,
                 risk_level, judge_mode, need_human_review, action_plan, traces, debate,
                 judge_analysis, report_json)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                datetime.now().isoformat(timespec="seconds"),
                context.greenhouse_id, context.crop, context.intent, query,
                decision.decision, decision.confidence, decision.risk_level,
                decision.judge_mode, int(decision.need_human_review),
                actions_json, traces_json, debate_json, analysis_json, report_json,
            ),
        )
        conn.commit()
        did = cur.lastrowid
    decision.decision_id = did
    return did


def save_trace(decision_id: int, trace) -> None:
    """Persist the complete unified Trace against its decision row."""
    from acis.observability.trace.exporter import trace_to_dict

    with connection() as conn:
        conn.execute(
            "UPDATE decisions SET trace_id=?, trace_json=? WHERE id=?",
            (
                trace.trace_id,
                json.dumps(trace_to_dict(trace), ensure_ascii=False, default=str),
                decision_id,
            ),
        )
        conn.commit()


def list_decisions(limit: int = 50) -> list[dict]:
    """Return recent decisions (summary fields, newest first).

    Must expose ``query`` (frontend history cards render and search it) and
    ``outcome`` (ACIS 2.0 field-effect replay) alongside the review fields.
    """
    with connection() as conn:
        rows = conn.execute(
            """SELECT id, created_at, greenhouse_id, crop, intent, query, decision,
                      confidence, risk_level, judge_mode, need_human_review,
                      feedback, feedback_note, outcome
               FROM decisions ORDER BY id DESC LIMIT ?""",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def get_decision(decision_id: int) -> dict | None:
    """Return a full decision by id, with JSON fields parsed."""
    with connection() as conn:
        row = conn.execute("SELECT * FROM decisions WHERE id=?", (decision_id,)).fetchone()
    if row is None:
        return None
    d = dict(row)
    for k in _JSON_FIELDS:
        v = d.get(k)
        if v:
            try:
                d[k] = json.loads(v)
            except (ValueError, TypeError):
                pass
    return d


def set_feedback(decision_id: int, feedback: str, note: str = "") -> dict | None:
    """Record human-review feedback on a decision (correct/incorrect/partial)."""
    with connection() as conn:
        conn.execute(
            "UPDATE decisions SET feedback=?, feedback_note=?, feedback_at=? WHERE id=?",
            (feedback, note, datetime.now().isoformat(timespec="seconds"), decision_id),
        )
        conn.commit()
    return get_decision(decision_id)


def search_confirmed_cases(crop: str, query: str, limit: int = 3) -> list[dict]:
    """Return human-confirmed decisions for the same crop (case-memory recall)."""
    with connection() as conn:
        rows = conn.execute(
            """SELECT id, created_at, crop, intent, query, decision, confidence,
                      risk_level, feedback_note
               FROM decisions
               WHERE feedback='correct' AND crop=?
               ORDER BY id DESC LIMIT ?""",
            (crop, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def set_outcome(decision_id: int, outcome: str, note: str = "") -> dict | None:
    """ACIS 2.0: 记录决策的实际结果（有效/无效/部分有效），用于经验回放。"""
    with connection() as conn:
        conn.execute(
            "UPDATE decisions SET outcome=?, feedback_note=COALESCE(NULLIF(?, ''), feedback_note), feedback_at=? WHERE id=?",
            (outcome, note, datetime.now().isoformat(timespec="seconds"), decision_id),
        )
        conn.commit()
    return get_decision(decision_id)


def search_outcome_cases(crop: str, query: str, limit: int = 3) -> list[dict]:
    """ACIS 2.0: 返回同作物且 outcome='有效' 的历史案例（含解析后的 action_plan）。"""
    with connection() as conn:
        rows = conn.execute(
            """SELECT id, created_at, crop, intent, query, decision, confidence,
                      risk_level, action_plan, outcome
               FROM decisions
               WHERE outcome='有效' AND crop=?
               ORDER BY id DESC LIMIT ?""",
            (crop, limit),
        ).fetchall()
    results = []
    for r in rows:
        d = dict(r)
        ap = d.get("action_plan")
        if ap:
            try:
                d["action_plan"] = json.loads(ap)
            except (ValueError, TypeError):
                pass
        results.append(d)
    return results

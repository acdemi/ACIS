from __future__ import annotations

from acis.core.orchestrator import build_context


def test_explicit_greenhouse_takes_priority_and_conflicting_crop_alias_is_ambiguous():
    context = build_context("温室A里的黄瓜叶片出现黄斑，怎么处理？")

    assert context.greenhouse_id == "gh-a"
    assert context.crop == "cucumber"
    assert context.resolution_status == "ambiguous"
    assert "gh-b" in (context.resolution_conflict_reason or "")


def test_missing_greenhouse_is_unknown_not_silent_gh_a():
    context = build_context("番茄叶片出现黄斑，如何处理？")

    assert context.greenhouse_id is None
    assert context.resolution_status == "unknown"
    assert context.resolution_conflict_reason


def test_multiple_explicit_greenhouses_are_ambiguous():
    context = build_context("温室A和温室B的番茄分别怎么处理？")

    assert context.resolution_status == "ambiguous"
    assert context.greenhouse_id in {"gh-a", "gh-b"}
    assert context.resolution_conflict_reason


def test_compound_intents_are_preserved_while_legacy_primary_stays_stable():
    context = build_context("温室A番茄叶片有霉层，今天需要浇水吗？")

    assert context.intent == "irrigate"
    assert set(context.intents) == {"irrigate", "diagnose"}


def test_explicit_gh_identifier_is_normalised():
    context = build_context("GH_B 当前湿度怎么样")

    assert context.greenhouse_id == "gh-b"
    assert context.resolution_status == "resolved"
    assert "monitor" in context.intents

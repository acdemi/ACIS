"""Arm-root input tests for the Phase 4 stability report.

The report generator must consume the per-case JSON written by
scripts/run_challenge_evaluation directly, without the throwaway adapter.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.generate_stability_report import build_report, load_arm_results, main

ARMS: dict[str, str] = {
    "c0_bare_baseline": "C0",
    "c1_all_on": "C1",
    "c2_no_memory": "C2",
}


def _case(
    case_id: str,
    *,
    factors: list[str] | None = None,
    reasoning: str = "",
    **extra: object,
) -> dict:
    payload = {
        "case_id": case_id,
        "expected_key_factors": ["yellow_spot"] if factors is None else factors,
        "ground_truth": "早疫病",
        "difficulty": 2,
        "decision": "病理判断首选：番茄早疫病",
        "confidence": 0.75,
        "judge_mode": "rules",
        "judge_runtime": {},
        "reasoning_trace": reasoning,
        "summary": "",
        "action_plan": [],
    }
    payload.update(extra)
    return payload


def _write_arm(arm_dir: Path, seed: int, cases: list[dict]) -> None:
    arm_dir.mkdir(parents=True)
    for case in cases:
        (arm_dir / f"{case['case_id']}.json").write_text(
            json.dumps({**case, "arm": arm_dir.name}, ensure_ascii=False),
            encoding="utf-8",
        )
    (arm_dir / "run_manifest.json").write_text(
        json.dumps({"arm": arm_dir.name, "seed": seed}), encoding="utf-8"
    )


def _two_seed_tree(root: Path) -> Path:
    """seed7/seed42 x three arms; factor text differs per arm."""
    for seed in (7, 42):
        for arm in ARMS:
            covered = "叶片有黄斑" if arm != "c0_bare_baseline" else ""
            partially = "叶片有黄斑" if arm == "c1_all_on" else ""
            _write_arm(
                root / f"seed{seed}" / arm,
                seed,
                [
                    _case("case_b_blight", reasoning=covered),
                    _case("case_a_mold", reasoning=partially),
                ],
            )
    return root


def test_parent_tree_covers_both_seeds_and_all_arms(tmp_path: Path) -> None:
    root = _two_seed_tree(tmp_path / "l2-3seeds")
    output = tmp_path / "out" / "stability_report.md"
    metrics = tmp_path / "out" / "stability_metrics.json"

    build_report(
        arm_roots=[root],
        output_path=output,
        use_llm=False,
        metrics_json_path=metrics,
    )

    payload = json.loads(metrics.read_text(encoding="utf-8"))
    assert payload["seeds"] == [7, 42]
    assert list(payload["configs"]) == ["C0", "C1", "C2"]
    assert payload["configs"]["C1"]["factor_coverage"]["mean"] == 1.0
    assert payload["configs"]["C1"]["factor_coverage"]["std"] == 0.0
    assert payload["configs"]["C0"]["factor_coverage"]["mean"] == 0.0
    assert payload["configs"]["C2"]["factor_coverage"]["mean"] == 0.5
    assert payload["factor_scored_cases"] == {"C0": 4, "C1": 4, "C2": 4}

    text = output.read_text(encoding="utf-8")
    assert "seeds: [7, 42]" in text
    assert "configs: ['C0', 'C1', 'C2']" in text
    assert "## 1c. factor_coverage (explicit metric)" in text
    assert "| C1 | factor_coverage | 1.0000 | 0.0000 | 4 |" in text
    assert "| C0 | factor_coverage | 0.0000 | 0.0000 | 4 |" in text


def test_single_run_dir_maps_arms_and_sorts_cases(tmp_path: Path) -> None:
    root = tmp_path / "run"
    for arm in ARMS:
        _write_arm(root / arm, 7, [_case(case_id) for case_id in ("case_c", "case_a", "case_b")])

    results, manifest = load_arm_results([root])

    assert manifest["seeds"] == [7]
    assert manifest["configs"] == ["C0", "C1", "C2"]
    for arm, config in ARMS.items():
        rows = [row for row in results if row["config"] == config]
        assert [row["case_id"] for row in rows] == ["case_a", "case_b", "case_c"]
        assert [row["case_index"] for row in rows] == [0, 1, 2]
        assert {row["seed"] for row in rows} == {7}

    again, _ = load_arm_results([root])
    assert again == results


def test_seed_falls_back_to_label_directory_digits(tmp_path: Path) -> None:
    root = tmp_path / "seed42"
    arm = root / "c2_no_memory"
    arm.mkdir(parents=True)
    (arm / "case_a.json").write_text(json.dumps(_case("case_a")), encoding="utf-8")

    results, manifest = load_arm_results([root])

    assert manifest["seeds"] == [42]
    assert results[0]["config"] == "C2"


def test_missing_optional_fields_are_tolerated(tmp_path: Path) -> None:
    root = tmp_path / "run"
    arm = root / "c0_bare_baseline"
    arm.mkdir(parents=True)
    (arm / "case_only.json").write_text(
        json.dumps({"case_id": "case_only"}), encoding="utf-8"
    )
    (arm / "run_manifest.json").write_text(json.dumps({"seed": 7}), encoding="utf-8")

    output = tmp_path / "report.md"
    metrics = tmp_path / "metrics.json"
    build_report(
        arm_roots=[root],
        output_path=output,
        use_llm=False,
        metrics_json_path=metrics,
    )

    payload = json.loads(metrics.read_text(encoding="utf-8"))
    assert payload["configs"]["C0"]["factor_coverage"]["mean"] is None
    assert payload["configs"]["C0"]["label_accuracy"]["mean"] is None
    assert payload["configs"]["C0"]["ece"]["mean"] is None
    assert "factor_coverage: N/A" in output.read_text(encoding="utf-8")


def test_unknown_arm_directories_are_skipped(tmp_path: Path) -> None:
    root = tmp_path / "run"
    _write_arm(root / "c0_bare_baseline", 7, [_case("case_a")])
    unknown = root / "mystery_arm"
    unknown.mkdir()
    (unknown / "case_a.json").write_text(json.dumps(_case("case_a")), encoding="utf-8")

    results, manifest = load_arm_results([root])

    assert manifest["configs"] == ["C0"]
    assert {row["config"] for row in results} == {"C0"}


def test_legacy_input_payload_still_builds_report(tmp_path: Path) -> None:
    legacy = {
        "manifest": {"started": "legacy", "configs": ["C1"], "seeds": [42]},
        "results": [
            {
                "seed": 42,
                "config": "C1",
                "case_index": 3,
                "case_id": "ms_tomato_blight_stem",
                "ground_truth": "早疫病",
                "expected_key_factors": ["yellow_spot"],
                "decision": "病理判断首选：番茄早疫病",
                "confidence": 0.75,
                "judge_mode": "rules",
                "judge_runtime": {},
                "reasoning_trace": "叶片有黄斑",
                "action_plan": [],
            }
        ],
    }
    input_path = tmp_path / "raw_results.json"
    input_path.write_text(json.dumps(legacy, ensure_ascii=False), encoding="utf-8")
    pilot = tmp_path / "pilot.json"
    pilot.write_text(
        json.dumps({"configs": {}, "observed_rankings": {}}), encoding="utf-8"
    )
    output = tmp_path / "legacy_report.md"
    metrics = tmp_path / "legacy_metrics.json"

    code = main(
        [
            "--input",
            str(input_path),
            "--pilot-reference",
            str(pilot),
            "--output",
            str(output),
            "--metrics-json",
            str(metrics),
            "--rules-only",
        ]
    )

    assert code == 0
    text = output.read_text(encoding="utf-8")
    assert "legacy" in text
    payload = json.loads(metrics.read_text(encoding="utf-8"))
    assert payload["seeds"] == [42]
    assert payload["configs"]["C1"]["factor_coverage"]["mean"] == 1.0


def test_cli_help_documents_arm_root(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["--help"])

    assert excinfo.value.code == 0
    assert "--arm-root" in capsys.readouterr().out


def test_missing_seed_is_an_explicit_error(tmp_path: Path) -> None:
    arm = tmp_path / "run" / "c1_all_on"
    arm.mkdir(parents=True)
    (arm / "case_a.json").write_text(json.dumps(_case("case_a")), encoding="utf-8")

    with pytest.raises(ValueError, match="cannot determine seed"):
        load_arm_results([tmp_path / "run"])

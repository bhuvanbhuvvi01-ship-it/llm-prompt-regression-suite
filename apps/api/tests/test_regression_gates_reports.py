"""Regression detection, gates, JUnit XML validity and the Markdown summary."""

import xml.etree.ElementTree as ET

import pytest

from promptsuite.engine.assertions import AssertionResult
from promptsuite.engine.gates import GateConfig, evaluate_gates
from promptsuite.engine.regression import compare, metric_delta, pair_models
from promptsuite.engine.reports import junit_xml, markdown_summary
from promptsuite.engine.results import CaseResult, RunSnapshot, percentile, summarize


def res(
    key: str, model: str, status: str = "passed", score: float = 1.0, latency: float = 100, cost: float = 0.001, output: str = "out"
) -> CaseResult:
    failed = (
        [AssertionResult(type="exact", name="label", passed=False, score=0, message="expected 'billing', got 'other'")]
        if status == "failed"
        else []
    )
    return CaseResult(
        case_key=key,
        case_name=key.title(),
        model=model,
        status=status,
        output=output,
        score=score,
        assertions=failed,
        latency_ms=latency,
        prompt_tokens=100,
        completion_tokens=20,
        cost_usd=cost,
        attempts=1,
        error="boom" if status == "error" else None,
    )


BASE = RunSnapshot(
    run_id="run_base",
    suite="triage",
    prompt_version=2,
    models=["v1"],
    results=[res("a", "v1"), res("b", "v1"), res("c", "v1", "failed", 0.5), res("gone", "v1")],
)
CAND = RunSnapshot(
    run_id="run_cand",
    suite="triage",
    prompt_version=3,
    models=["v2"],
    results=[
        res("a", "v2", latency=300, cost=0.003),
        res("b", "v2", "failed", 0.5, latency=320, cost=0.003),
        res("c", "v2", latency=280, cost=0.003),
        res("new", "v2", "error", 0.0, latency=None, cost=0),  # type: ignore[arg-type]
    ],
)


def test_percentile_and_summaries() -> None:
    assert percentile([], 50) is None
    assert percentile([5], 95) == 5
    assert percentile([1, 2, 3, 4], 50) == 2.5
    assert percentile([10, 20, 30, 40, 50], 95) == pytest.approx(48)
    (s,) = summarize(CAND.results, CAND.models)
    assert (s.total, s.passed, s.failed, s.errors) == (4, 2, 1, 1)
    assert s.pass_rate == 0.5 and s.avg_score == 0.625 and s.latency_p50_ms == 300 and s.cost_usd == pytest.approx(0.009)


def test_compare_classifies_every_case() -> None:
    cmp = compare(BASE, CAND)
    changes = {(c.case_key, c.change) for c in cmp.cases}
    assert changes == {
        ("a", "still_passing"),
        ("b", "newly_failing"),
        ("c", "newly_passing"),
        ("new", "new_case"),
        ("gone", "removed_case"),
    }
    assert cmp.newly_failing == 1 and cmp.newly_passing == 1 and cmp.has_regressions
    (m,) = cmp.models
    assert m.model == "v2" and m.baseline_model == "v1"  # unmatched model compares against the baseline's primary model
    assert m.pass_rate.baseline == 0.75 and m.pass_rate.candidate == 0.5 and m.pass_rate.delta == pytest.approx(-0.25)
    assert m.latency_p50_ms.delta_pct == pytest.approx(200.0)
    assert m.cost_usd.delta_pct == pytest.approx(125.0)  # $0.004 -> $0.009
    b = next(c for c in cmp.cases if c.case_key == "b")
    assert b.score_delta == -0.5 and b.latency_delta_ms == 220 and b.cost_delta_usd == pytest.approx(0.002)


def test_compare_identical_runs_has_no_regressions() -> None:
    cmp = compare(BASE, BASE)
    assert cmp.newly_failing == 0 and not cmp.has_regressions
    assert all(m.pass_rate.delta == 0 for m in cmp.models)


def test_pairing_and_metric_delta() -> None:
    assert pair_models(["v1", "v2"], ["v2", "v3"]) == {"v2": "v2", "v3": "v1"}
    assert pair_models([], ["x"]) == {}
    assert metric_delta(None, 1).delta is None
    assert metric_delta(0, 5).delta_pct is None
    assert metric_delta(4, 5).delta_pct == 25.0


def test_gates_fail_on_regressions() -> None:
    cmp = compare(BASE, CAND)
    gate = evaluate_gates(summarize(CAND.results, CAND.models), cmp, GateConfig())
    status = {c.name: c.status for c in gate.checks}
    assert not gate.passed
    assert status == {
        "min_pass_rate": "fail",
        "max_error_rate": "fail",
        "max_new_failures": "fail",
        "max_score_drop": "fail",
        "max_latency_p95_increase_pct": "fail",
        "max_cost_increase_pct": "fail",
    }
    assert {c.name for c in gate.failures} == set(status)


def test_gates_pass_and_disabled_checks() -> None:
    cmp = compare(BASE, BASE)
    lenient = GateConfig(min_pass_rate=0.7, max_error_rate=None, max_score_drop=None)
    gate = evaluate_gates(summarize(BASE.results, BASE.models), cmp, lenient)
    assert gate.passed and {c.name for c in gate.checks} == {
        "min_pass_rate",
        "max_new_failures",
        "max_latency_p95_increase_pct",
        "max_cost_increase_pct",
    }


def test_gates_without_baseline_skip_or_require() -> None:
    summaries = summarize(BASE.results, BASE.models)
    skipped = evaluate_gates(summaries, None, GateConfig(min_pass_rate=0.5))
    assert skipped.passed and {c.status for c in skipped.checks if c.name.startswith("max_") and c.name != "max_error_rate"} == {"skip"}
    required = evaluate_gates(summaries, None, GateConfig(min_pass_rate=0.5, require_baseline=True))
    assert not required.passed


def test_junit_xml_is_valid_and_counts_match() -> None:
    cmp = compare(BASE, CAND)
    gate = evaluate_gates(summarize(CAND.results, CAND.models), cmp, GateConfig(max_cost_increase_pct=None))
    snapshot = CAND.model_copy(
        update={"results": [*CAND.results[:-1], res("new", "v2", "error", 0.0).model_copy(update={"error": "bad \x07 byte"})]}
    )
    xml = junit_xml(snapshot, gate)
    root = ET.fromstring(xml.encode())
    assert root.tag == "testsuites"
    suites = root.findall("testsuite")
    assert [s.get("name") for s in suites] == ["triage [v2]", "triage [gates]"]
    model_suite, gate_suite = suites
    cases = model_suite.findall("testcase")
    assert len(cases) == int(model_suite.get("tests", "0")) == 4
    assert len(model_suite.findall("testcase/failure")) == int(model_suite.get("failures", "0")) == 1
    assert len(model_suite.findall("testcase/error")) == int(model_suite.get("errors", "0")) == 1
    assert "\x07" not in xml  # control characters stripped
    assert model_suite.find("properties/property[@name='model']").get("value") == "v2"  # type: ignore[union-attr]
    assert int(gate_suite.get("failures", "0")) == len(gate.failures) > 0
    total = sum(int(s.get("tests", "0")) for s in suites)
    assert int(root.get("tests", "0")) == total
    assert int(root.get("failures", "0")) == sum(int(s.get("failures", "0")) for s in suites)
    for case in root.iter("testcase"):
        assert case.get("classname") and case.get("name") and float(case.get("time", "x")) >= 0


def test_junit_without_gate() -> None:
    root = ET.fromstring(junit_xml(BASE).encode())
    assert len(root.findall("testsuite")) == 1 and root.get("skipped") == "0"


def test_markdown_summary() -> None:
    cmp = compare(BASE, CAND)
    gate = evaluate_gates(summarize(CAND.results, CAND.models), cmp, GateConfig())
    md = markdown_summary(CAND, gate, cmp)
    assert md.startswith("## PromptSuite · triage — ❌ Gate failed")
    assert "baseline `run_base`" in md and "| `v2` | 2/4 (50.0%) (-25.0 pp)" in md
    assert "### Newly failing vs baseline (1)" in md and "**B** on `v2`" in md
    assert "<details><summary>Failing cases (2)</summary>" in md and "boom" in md
    ok = markdown_summary(BASE, evaluate_gates(summarize(BASE.results, BASE.models), None, GateConfig(min_pass_rate=0.5)))
    assert "✅ Gate passed" in ok and "⏭️ skip" in ok
    plain = markdown_summary(BASE)
    assert "Gate" not in plain.splitlines()[0]

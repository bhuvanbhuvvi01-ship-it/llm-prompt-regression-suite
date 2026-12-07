"""CI artefacts: JUnit XML (for test-report UIs) and a Markdown summary (for PR comments / job summaries)."""

import xml.etree.ElementTree as ET
from collections.abc import Sequence

from promptsuite.engine.gates import GateResult
from promptsuite.engine.regression import Comparison, MetricDelta
from promptsuite.engine.results import CaseResult, ModelSummary, RunSnapshot, summarize

# Control characters other than tab/newline/carriage return are not allowed in XML 1.0.
_XML_BAD = {c: None for c in range(32) if c not in (9, 10, 13)}


def _clean(text: str) -> str:
    return text.translate(_XML_BAD)


def _seconds(ms: float | None) -> str:
    return f"{(ms or 0) / 1000:.3f}"


def junit_xml(snapshot: RunSnapshot, gate: GateResult | None = None) -> str:
    root = ET.Element("testsuites", name=f"promptsuite:{snapshot.suite}")
    totals = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
    total_ms = 0.0
    for model in snapshot.models:
        results = [r for r in snapshot.results if r.model == model]
        suite_ms = sum(r.latency_ms or 0 for r in results)
        suite = ET.SubElement(
            root,
            "testsuite",
            name=f"{snapshot.suite} [{model}]",
            tests=str(len(results)),
            failures=str(sum(1 for r in results if r.status == "failed")),
            errors=str(sum(1 for r in results if r.status == "error")),
            skipped="0",
            time=_seconds(suite_ms),
        )
        props = ET.SubElement(suite, "properties")
        for name, value in (("model", model), ("run_id", snapshot.run_id or ""), ("prompt_version", str(snapshot.prompt_version or ""))):
            ET.SubElement(props, "property", name=name, value=value)
        for r in results:
            case = ET.SubElement(suite, "testcase", classname=f"{snapshot.suite}.{model}", name=r.case_name, time=_seconds(r.latency_ms))
            if r.status == "error":
                err = ET.SubElement(case, "error", message=_clean((r.error or "error")[:500]), type="ModelCallError")
                err.text = _clean(r.error or "")
            elif r.status == "failed":
                failed = [a for a in r.assertions if not a.passed]
                fail = ET.SubElement(
                    case, "failure", message=_clean("; ".join(f"{a.name}: {a.message}" for a in failed)[:500]), type="AssertionFailed"
                )
                fail.text = _clean("\n".join(f"[{a.type}] {a.name}: {a.message}" for a in failed) + f"\n\nOutput:\n{r.output or ''}")
            out = ET.SubElement(case, "system-out")
            out.text = _clean(r.output or "")
        totals["tests"] += len(results)
        totals["failures"] += int(suite.get("failures", "0"))
        totals["errors"] += int(suite.get("errors", "0"))
        total_ms += suite_ms
    if gate is not None:
        failing = [c for c in gate.checks if c.status == "fail"]
        skipped = [c for c in gate.checks if c.status == "skip"]
        gs = ET.SubElement(
            root,
            "testsuite",
            name=f"{snapshot.suite} [gates]",
            tests=str(len(gate.checks)),
            failures=str(len(failing)),
            errors="0",
            skipped=str(len(skipped)),
            time="0.000",
        )
        for c in gate.checks:
            case = ET.SubElement(gs, "testcase", classname=f"{snapshot.suite}.gates", name=f"{c.name} [{c.model or 'all'}]", time="0.000")
            if c.status == "fail":
                ET.SubElement(case, "failure", message=_clean(c.message), type="GateFailed").text = _clean(c.message)
            elif c.status == "skip":
                ET.SubElement(case, "skipped", message=_clean(c.message))
        totals["tests"] += len(gate.checks)
        totals["failures"] += len(failing)
        totals["skipped"] += len(skipped)
    for key, total in totals.items():
        root.set(key, str(total))
    root.set("time", _seconds(total_ms))
    ET.indent(root)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def _fmt_pct(v: float | None) -> str:
    return "–" if v is None else f"{v * 100:.1f}%"


def _fmt_ms(v: float | None) -> str:
    return "–" if v is None else f"{v:,.0f} ms"


def _fmt_usd(v: float | None) -> str:
    return "–" if v is None else f"${v:,.6f}".rstrip("0").rstrip(".") if v else "$0"


def _delta(d: MetricDelta | None, kind: str) -> str:
    if d is None or d.delta is None:
        return ""
    if kind == "rate":
        return f" ({d.delta * 100:+.1f} pp)"
    if d.delta_pct is None:
        return ""
    return f" ({d.delta_pct:+.1f}%)"


def _escape(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def markdown_summary(
    snapshot: RunSnapshot,
    gate: GateResult | None = None,
    comparison: Comparison | None = None,
    *,
    title: str | None = None,
    max_failures: int = 25,
) -> str:
    summaries: Sequence[ModelSummary] = summarize(snapshot.results, snapshot.models)
    deltas = {m.model: m for m in comparison.models} if comparison else {}
    verdict = "" if gate is None else ("✅ Gate passed" if gate.passed else "❌ Gate failed")
    lines = [f"## {title or f'PromptSuite · {snapshot.suite}'}" + (f" — {verdict}" if verdict else ""), ""]
    meta = [
        f"run `{snapshot.run_id}`" if snapshot.run_id else None,
        f"prompt v{snapshot.prompt_version}" if snapshot.prompt_version else None,
    ]
    if comparison and comparison.baseline_run_id:
        meta.append(f"baseline `{comparison.baseline_run_id}`")
    if any(meta):
        lines += [" · ".join(m for m in meta if m), ""]
    lines += ["| Model | Pass rate | Avg score | p95 latency | Cost | Newly failing |", "|---|---|---|---|---|---|"]
    for s in summaries:
        d = deltas.get(s.model)
        lines.append(
            f"| `{s.model}` | {s.passed}/{s.total} ({_fmt_pct(s.pass_rate)}){_delta(d.pass_rate if d else None, 'rate')} "
            f"| {s.avg_score:.3f}{'' if not d or d.avg_score.delta is None else f' ({d.avg_score.delta:+.3f})'} "
            f"| {_fmt_ms(s.latency_p95_ms)}{_delta(d.latency_p95_ms if d else None, 'pct')} "
            f"| {_fmt_usd(s.cost_usd)}{_delta(d.cost_usd if d else None, 'pct')} "
            f"| {d.newly_failing if d else '–'} |"
        )
    if gate is not None:
        lines += ["", "### Gates", "", "| Check | Model | Result | Detail |", "|---|---|---|---|"]
        icon = {"pass": "✅ pass", "fail": "❌ fail", "skip": "⏭️ skip"}
        for c in gate.checks:
            lines.append(f"| `{c.name}` | `{c.model or 'all'}` | {icon[c.status]} | {_escape(c.message)} |")
    if comparison:
        newly = [c for c in comparison.cases if c.change == "newly_failing"]
        if newly:
            lines += ["", f"### Newly failing vs baseline ({len(newly)})", ""]
            lines += [
                f"- **{_escape(c.case_name)}** on `{c.model}` (baseline `{c.baseline_model}`: {c.baseline_status})"
                for c in newly[:max_failures]
            ]
    failures: list[CaseResult] = [r for r in snapshot.results if r.status != "passed"]
    if failures:
        lines += ["", f"<details><summary>Failing cases ({len(failures)})</summary>", ""]
        for r in failures[:max_failures]:
            reason = r.error if r.status == "error" else "; ".join(f"{a.name}: {a.message}" for a in r.assertions if not a.passed)
            lines.append(f"- `{r.model}` · **{_escape(r.case_name)}** — {_escape(reason or '')}")
        if len(failures) > max_failures:
            lines.append(f"- … and {len(failures) - max_failures} more")
        lines += ["", "</details>"]
    return "\n".join(lines) + "\n"

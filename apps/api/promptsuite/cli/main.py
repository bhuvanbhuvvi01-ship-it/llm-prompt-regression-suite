"""`promptsuite` command-line interface.

    promptsuite run --suite ticket-triage --gate --config promptsuite.yaml       # local mode, no server
    promptsuite run --suite ticket-triage --gate --api-url https://ps.example.com # remote mode (token in PROMPTSUITE_TOKEN)

Exit codes: 0 success (and gate passed when --gate), 1 gate failed, 2 usage or configuration
error, 3 the run could not be executed (API unreachable, run failed, timeout).
"""

import argparse
import asyncio
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from promptsuite import __version__
from promptsuite.cli.remote import ApiClient, ApiClientError
from promptsuite.engine.executor import Executor
from promptsuite.engine.gates import GateConfig, GateResult, evaluate_gates
from promptsuite.engine.providers import ProviderEnv, build_provider
from promptsuite.engine.regression import Comparison, compare
from promptsuite.engine.reports import junit_xml, markdown_summary
from promptsuite.engine.results import RunSnapshot, summarize
from promptsuite.project import load_project, resolve

EXIT_OK, EXIT_GATE_FAILED, EXIT_USAGE, EXIT_RUN_FAILED = 0, 1, 2, 3


class CliError(Exception):
    def __init__(self, message: str, code: int = EXIT_USAGE) -> None:
        super().__init__(message)
        self.code = code


def _log(args: argparse.Namespace, message: str) -> None:
    if not getattr(args, "quiet", False):
        print(message, file=sys.stderr)


def _default_config() -> str | None:
    for candidate in ("promptsuite.yaml", "promptsuite.yml"):
        if Path(candidate).exists():
            return candidate
    return None


def _write(path: str | None, content: str) -> None:
    if path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


def _emit(args: argparse.Namespace, snapshot: RunSnapshot, gate: GateResult, comparison: Comparison | None) -> int:
    markdown = markdown_summary(snapshot, gate if args.gate else None, comparison)
    _write(args.junit, junit_xml(snapshot, gate if args.gate else None))
    _write(args.markdown, markdown)
    step_summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if step_summary and not args.no_step_summary:
        with open(step_summary, "a", encoding="utf-8") as fh:
            fh.write(markdown + "\n")
    if args.json:
        print(
            json.dumps(
                {
                    "run_id": snapshot.run_id,
                    "gate": gate.model_dump(mode="json"),
                    "summaries": [s.model_dump(mode="json") for s in summarize(snapshot.results, snapshot.models)],
                    "comparison": comparison.model_dump(mode="json") if comparison else None,
                },
                indent=2,
            )
        )
    else:
        print(markdown)
    if args.gate and not gate.passed:
        _log(args, f"✖ gate failed: {len(gate.failures)} check(s) failed")
        return EXIT_GATE_FAILED
    if args.gate:
        _log(args, "✔ gate passed")
    return EXIT_OK


def _run_local(args: argparse.Namespace) -> int:
    config = args.config or _default_config()
    if not config:
        raise CliError("no project file: pass --config FILE (or create promptsuite.yaml), or use --api-url for remote mode")
    try:
        project = load_project(config)
        resolved = resolve(project, args.suite, args.model or None, args.prompt_version)
    except FileNotFoundError as exc:
        raise CliError(f"project file not found: {exc.filename}") from exc
    except (ValidationError, ValueError) as exc:
        raise CliError(f"invalid project file {config}:\n{exc}") from exc
    except KeyError as exc:
        raise CliError(str(exc.args[0])) from exc
    env = ProviderEnv.from_env()
    executor = Executor(
        resolved.prompt,
        resolved.targets,
        resolved.policy,
        lambda spec: build_provider(spec, env),
        default_assertions=resolved.suite.default_assertions,
        judge_targets=resolved.judges,
    )
    total = len(resolved.cases) * len(resolved.targets)
    done = 0

    async def progress(_: Any) -> None:
        nonlocal done
        done += 1
        if not args.quiet and sys.stderr.isatty():
            print(f"\r  {done}/{total} executions", end="", file=sys.stderr)

    _log(
        args, f"▶ {resolved.suite.slug}: {len(resolved.cases)} cases × {len(resolved.targets)} model(s), prompt v{resolved.prompt_version}"
    )
    results = asyncio.run(executor.run(resolved.cases, on_result=progress))
    if not args.quiet and sys.stderr.isatty():
        print(file=sys.stderr)
    snapshot = RunSnapshot(
        run_id=None,
        suite=resolved.suite.slug,
        prompt_version=resolved.prompt_version,
        models=[t.name for t in resolved.targets],
        results=results,
    )

    baseline_path = Path(args.baseline) if args.baseline else Path(".promptsuite") / "baselines" / f"{resolved.suite.slug}.json"
    comparison = None
    if baseline_path.exists() and not args.update_baseline:
        baseline = RunSnapshot.model_validate_json(baseline_path.read_text(encoding="utf-8"))
        comparison = compare(baseline, snapshot)
        _log(args, f"  comparing against baseline {baseline_path}")
    elif not args.update_baseline:
        _log(args, f"  no baseline at {baseline_path}: regression checks are skipped")
    gate = evaluate_gates(summarize(snapshot.results, snapshot.models), comparison, resolved.suite.gate)
    if args.update_baseline:
        _write(str(baseline_path), snapshot.model_dump_json(indent=2) + "\n")
        _log(args, f"  baseline written to {baseline_path}")
    return _emit(args, snapshot, gate, comparison)


def _run_remote(args: argparse.Namespace) -> int:
    token = args.token or os.environ.get("PROMPTSUITE_TOKEN")
    if not token:
        raise CliError("remote mode needs an API token: pass --token or set PROMPTSUITE_TOKEN")
    client = ApiClient(args.api_url, token)
    try:
        suite = client.suite(args.suite)
        in_ci = bool(os.environ.get("CI"))
        body: dict[str, Any] = {
            "label": args.label or ("CI gate" if in_ci else "CLI run"),
            "source": "ci" if in_ci else "cli",
        }
        if args.model:
            body["models"] = args.model
        if args.prompt_version:
            body["promptVersion"] = args.prompt_version
        sha = os.environ.get("GITHUB_SHA")
        ref = os.environ.get("GITHUB_HEAD_REF") or os.environ.get("GITHUB_REF_NAME")
        if sha:
            body["gitSha"] = sha
        if ref:
            body["gitRef"] = ref
        run = client.start_run(args.suite, body)
        _log(args, f"▶ queued run {run['id']} ({run['totalJobs']} executions)")
        last = -1

        def progress(r: dict[str, Any]) -> None:
            nonlocal last
            if r["completedJobs"] != last:
                last = r["completedJobs"]
                _log(args, f"  {r['status']}: {r['completedJobs']}/{r['totalJobs']}")

        run = client.wait(run["id"], timeout_s=args.timeout, poll_s=args.poll_interval, on_progress=progress)
        if run["status"] != "completed":
            raise CliError(f"run {run['id']} ended with status {run['status']}: {run.get('error') or 'no details'}", EXIT_RUN_FAILED)
        snapshot = client.snapshot(run["id"])
        baseline_id = args.baseline or suite.get("baselineRunId")
        comparison = None
        if baseline_id and baseline_id != run["id"]:
            comparison = compare(client.snapshot(baseline_id), snapshot)
            _log(args, f"  comparing against baseline run {baseline_id}")
        else:
            _log(args, "  suite has no pinned baseline: regression checks are skipped")
        gate = evaluate_gates(summarize(snapshot.results, snapshot.models), comparison, GateConfig.model_validate(suite.get("gate") or {}))
        return _emit(args, snapshot, gate, comparison)
    except ApiClientError as exc:
        raise CliError(str(exc), EXIT_RUN_FAILED) from exc
    finally:
        client.close()


def cmd_run(args: argparse.Namespace) -> int:
    if args.api_url and args.config:
        raise CliError("use either --config (local mode) or --api-url (remote mode), not both")
    # PROMPTSUITE_API_URL only selects remote mode when no project file was given explicitly.
    if not args.api_url and not args.config:
        args.api_url = os.environ.get("PROMPTSUITE_API_URL") or None
    if args.api_url:
        if args.update_baseline:
            raise CliError(
                "--update-baseline is for local mode; pin a baseline run in the dashboard or via PUT /api/suites/{slug}/baseline"
            )
        return _run_remote(args)
    return _run_local(args)


def cmd_validate(args: argparse.Namespace) -> int:
    config = args.config or _default_config()
    if not config:
        raise CliError("pass --config FILE")
    try:
        project = load_project(config)
    except FileNotFoundError as exc:
        raise CliError(f"project file not found: {exc.filename}") from exc
    except (ValidationError, ValueError) as exc:
        raise CliError(f"invalid project file {config}:\n{exc}") from exc
    cases = sum(len(s.cases) for s in project.suites)
    print(f"✔ {config}: {len(project.models)} models, {len(project.prompts)} prompts, {len(project.suites)} suites, {cases} cases")
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="promptsuite", description="LLM prompt regression testing and CI gates.")
    parser.add_argument("--version", action="version", version=f"promptsuite {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="run a suite and optionally enforce its gate")
    run.add_argument("--suite", required=True, help="suite slug")
    run.add_argument("--config", help="project file for local mode (default: ./promptsuite.yaml)")
    run.add_argument("--api-url", help="server URL for remote mode (default: env PROMPTSUITE_API_URL, unless --config is given)")
    run.add_argument("--token", help="API token for remote mode (prefer env PROMPTSUITE_TOKEN)")
    run.add_argument("--model", action="append", help="model target to run (repeatable; default: the suite's models)")
    run.add_argument("--prompt-version", type=int, help="prompt version to test (default: suite's pinned version or latest)")
    run.add_argument("--gate", action="store_true", help="exit 1 when any gate check fails")
    run.add_argument("--baseline", help="local mode: baseline snapshot file; remote mode: baseline run id (default: pinned baseline)")
    run.add_argument("--update-baseline", action="store_true", help="local mode: write this run as the new baseline snapshot")
    run.add_argument("--junit", help="write JUnit XML to this path")
    run.add_argument("--markdown", help="write the Markdown summary to this path")
    run.add_argument("--json", action="store_true", help="print machine-readable JSON instead of Markdown")
    run.add_argument("--label", help="run label (remote mode)")
    run.add_argument("--timeout", type=float, default=900, help="remote mode: seconds to wait for the run (default 900)")
    run.add_argument("--poll-interval", type=float, default=1.0, help=argparse.SUPPRESS)
    run.add_argument("--no-step-summary", action="store_true", help="do not append to $GITHUB_STEP_SUMMARY")
    run.add_argument("--quiet", "-q", action="store_true", help="only print the report")
    run.set_defaults(func=cmd_run)

    validate = sub.add_parser("validate", help="validate a project file")
    validate.add_argument("--config", help="project file (default: ./promptsuite.yaml)")
    validate.set_defaults(func=cmd_validate)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        code: int = args.func(args)
    except CliError as exc:
        print(f"promptsuite: error: {exc}", file=sys.stderr)
        return exc.code
    return code


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())

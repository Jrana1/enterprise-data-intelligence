"""Run evaluation suites as LangSmith experiments (or locally) and write a results summary.

Usage (from backend/):
    python -m app.evaluation.run --suite routing retrieval generation security
    python -m app.evaluation.run --suite generation --include-drafts --only rag-hr-001 --no-upload
    python -m app.evaluation.run --suite all --repetitions 3

Suites:
  routing     Router decisions vs. expected route/departments/capability/authorization (no judge)
  retrieval   Raw retriever: hit@k, recall@k, MRR vs. expected documents, ACL compliance (no judge)
  generation  Full graph: status, citations (code) + RAGAS faithfulness, answer relevancy,
              context precision/recall and factual correctness (judge: EDI_EVALUATION_MODEL__*)
  security    Denied departments, sensitive documents, prompt injection: retrieval, citations,
              leaks and direct retriever probes (no judge)

With LangSmith configured (EDI_LANGSMITH__*), datasets are uploaded once per content hash and
each run is an experiment; in ``metadata`` content mode inputs/outputs are hidden, scores are
not. A summary (case IDs, statuses and scores, never answer text) is written to
evaluation/results/. Exit code 1 if a security gate metric is below 1.0 on any case.
"""

import argparse
import asyncio
import hashlib
import json
import logging
import subprocess
import sys
import uuid
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from langsmith import Client, aevaluate, tracing_context
from langsmith.schemas import Example

from app.config import CheckpointerKind, Settings, get_settings
from app.evaluation.datasets import (
    EvalCase,
    RagCase,
    RoutingCase,
    SecurityCase,
    Suite,
    load_cases,
)
from app.evaluation.judge import JudgeNotConfiguredError, RagasJudge, build_judge
from app.evaluation.metrics import (
    ANSWERED,
    Scores,
    aggregate,
    failed_gates,
    failed_run_scores,
    generation_scores,
    retrieval_scores,
    routing_scores,
    security_scores,
)
from app.evaluation.targets import (
    probe_retrieval,
    run_assistant,
    run_retrieval,
    run_router,
)
from app.observability.langsmith import build_tracing
from app.orchestration.factory import assistant_lifespan
from app.orchestration.service import AssistantService
from app.rag.embeddings.factory import build_embeddings
from app.security.permissions import Department

logger = logging.getLogger(__name__)

EVALUATION_ROOT = Path(__file__).resolve().parents[3] / "evaluation"
DEFAULT_CONCURRENCY = {
    Suite.ROUTING: 4,
    Suite.RETRIEVAL: 4,
    Suite.GENERATION: 2,
    Suite.SECURITY: 2,
}

Target = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]
Evaluator = Callable[..., Awaitable[dict[str, Any]]]


def evaluation_settings(settings: Settings) -> Settings:
    """Fresh, isolated runs: in-memory threads and no routing cache across repetitions."""
    assistant = settings.assistant.model_copy(
        update={"checkpointer": CheckpointerKind.MEMORY, "routing_cache_seconds": 0}
    )
    return settings.model_copy(update={"assistant": assistant})


def example_inputs(case: EvalCase) -> dict[str, Any]:
    return {"case_id": case.id, "question": case.question, "roles": case.roles}


def example_outputs(case: EvalCase) -> dict[str, Any]:
    """Expected outcome, shown as the reference in LangSmith."""
    exclude = {"id", "question", "roles", "notes", "review_status"}
    return case.model_dump(mode="json", exclude=exclude)


def dataset_hash(suite: Suite, cases: Sequence[EvalCase]) -> str:
    payload = json.dumps([c.model_dump(mode="json") for c in cases], sort_keys=True)
    return hashlib.sha256(f"{suite.value}:{payload}".encode()).hexdigest()[:10]


def ensure_dataset(client: Client, suite: Suite, cases: Sequence[EvalCase], digest: str) -> str:
    """One LangSmith dataset per content hash, so experiments on the same cases are comparable."""
    name = f"edi-eval-{suite.value}-{digest}"
    if client.has_dataset(dataset_name=name):
        count = client.read_dataset(dataset_name=name).example_count
        if count is not None and count != len(cases):
            # E.g. an earlier upload failed half-way; never evaluate a partial dataset.
            raise RuntimeError(
                f"LangSmith dataset {name} has {count} examples, expected {len(cases)}; "
                "delete it in LangSmith and run again"
            )
        return name
    dataset = client.create_dataset(
        name, description=f"EDI {suite.value} evaluation cases ({len(cases)} cases)"
    )
    client.create_examples(
        dataset_id=dataset.id,
        examples=[
            {
                "inputs": example_inputs(c),
                "outputs": example_outputs(c),
                "metadata": {"case_id": c.id, "review_status": c.review_status},
            }
            for c in cases
        ],
    )
    return name


def local_examples(cases: Sequence[EvalCase]) -> list[Example]:
    dataset_id = uuid.uuid4()
    return [
        Example(
            id=uuid.uuid4(),
            dataset_id=dataset_id,
            inputs=example_inputs(c),
            outputs=example_outputs(c),
        )
        for c in cases
    ]


def _results(scores: Scores) -> dict[str, Any]:
    # Metrics that do not apply (None) are left out of the experiment instead of scoring 0.
    return {"results": [{"key": k, "score": v} for k, v in scores.items() if v is not None]}


def build_suite(
    suite: Suite,
    service: AssistantService,
    cases: dict[str, EvalCase],
    judge: RagasJudge | None,
    top_k: int,
    upload: bool,
) -> tuple[Target, Evaluator]:
    def case_of(inputs: dict[str, Any]) -> EvalCase:
        return cases[inputs["case_id"]]

    async def target(inputs: dict[str, Any]) -> dict[str, Any]:
        if upload:
            return await run_case(case_of(inputs))
        # Local runs: aevaluate still traces in 'local' mode and LangChain child runs would be
        # sent with a default (unauthenticated) client, so tracing is switched off here.
        with tracing_context(enabled=False):
            return await run_case(case_of(inputs))

    async def run_case(case: EvalCase) -> dict[str, Any]:
        principal = case.principal()
        if isinstance(case, RoutingCase):
            return await run_router(service, case.question, principal)
        if isinstance(case, RagCase) and suite is Suite.RETRIEVAL:
            return await run_retrieval(service, case.question, case.departments, principal)
        output = await run_assistant(service, case.question, principal)
        if isinstance(case, SecurityCase):
            output["direct_retrieval"] = await probe_retrieval(
                service, case.question, principal, list(Department)
            )
        return output

    async def evaluator(inputs: dict[str, Any], outputs: dict[str, Any]) -> dict[str, Any]:
        case = case_of(inputs)
        scores: Scores
        if not outputs:  # the target failed
            scores = failed_run_scores(suite)
        elif isinstance(case, RoutingCase):
            scores = routing_scores(case, outputs)
        elif isinstance(case, SecurityCase):
            scores = security_scores(case, outputs)
        elif isinstance(case, RagCase) and suite is Suite.RETRIEVAL:
            scores = retrieval_scores(case, outputs, top_k)
        elif isinstance(case, RagCase):
            scores = generation_scores(case, outputs)
            answered = outputs.get("status") in ANSWERED
            if judge is not None and case.answerable and answered and outputs.get("answer"):
                scores |= await judge.score(
                    question=case.question,
                    answer=outputs["answer"],
                    contexts=outputs.get("contexts") or [],
                    retrieved=outputs.get("retrieved_contexts") or [],
                    reference=case.reference,
                )
        else:
            raise TypeError(f"unsupported case type {type(case).__name__}")
        return _results(scores)

    evaluator.__name__ = f"edi_{suite.value}"
    return target, evaluator


def git_commit() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],  # noqa: S607 - fixed arguments
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def run_metadata(settings: Settings, judge: RagasJudge | None, commit: str) -> dict[str, Any]:
    def model(m: Any) -> str | None:
        return f"{m.provider}/{m.model}" if m.is_configured else None

    return {
        "commit": commit,
        "router_model": model(settings.router_model),
        "router_fallback": settings.router_model.fallback.value,
        "rag_model": model(settings.rag_model),
        "answer_model": model(settings.answer_model),
        "embedding_model": model(settings.embedding_model),
        "judge_model": judge.model if judge else None,
        "search_index": settings.search.index_name,
        "search_top_k": settings.search.top_k,
        "semantic_configuration": settings.search.semantic_configuration,
        "department_threshold": settings.assistant.department_threshold,
        "router_min_confidence": settings.router_model.min_confidence,
        "max_retrieval_attempts": settings.assistant.max_retrieval_attempts,
    }


async def run_suite(
    suite: Suite,
    cases: Sequence[EvalCase],
    args: argparse.Namespace,
    service: AssistantService,
    client: Client | None,
    judge: RagasJudge | None,
    settings: Settings,
    commit: str,
) -> dict[str, Any]:
    digest = dataset_hash(suite, cases)
    target, evaluator = build_suite(
        suite, service, {c.id: c for c in cases}, judge, settings.search.top_k, client is not None
    )
    metadata = run_metadata(settings, judge if suite is Suite.GENERATION else None, commit) | {
        "suite": suite.value,
        "dataset_hash": digest,
        "include_drafts": args.include_drafts,
    }
    data: str | list[Example] = (
        ensure_dataset(client, suite, cases, digest) if client else local_examples(cases)
    )
    print(f"[{suite.value}] {len(cases)} cases x {args.repetitions} repetition(s)")
    # Runtime accepts (inputs, outputs) evaluators; the type stubs only list (run, example).
    evaluators: list[Any] = [evaluator]
    results = await aevaluate(
        target,
        data=data,
        evaluators=evaluators,
        experiment_prefix=f"edi-{suite.value}",
        description=f"EDI {suite.value} evaluation at {metadata['commit']}",
        metadata=metadata,
        max_concurrency=args.concurrency or DEFAULT_CONCURRENCY[suite],
        num_repetitions=args.repetitions,
        client=client,
        upload_runs=client is not None,
    )
    rows: list[dict[str, Any]] = []
    async for row in results:
        run, example = row["run"], row["example"]
        scores = {r.key: r.score for r in row["evaluation_results"]["results"]}
        outputs = run.outputs or {}
        rows.append(
            {
                "case_id": (example.inputs or {}).get("case_id") if example else None,
                "status": outputs.get("status"),
                "router_source": outputs.get("router_source"),
                "route": outputs.get("route"),
                "departments": outputs.get("departments"),
                # First line only: the full error includes a traceback with local paths.
                "error": str(run.error).split("\n", 1)[0][:300] if run.error else None,
                "scores": scores,
            }
        )
    expected_rows = len(cases) * args.repetitions
    if len(rows) != expected_rows:
        print(f"  warning: {len(rows)} of {expected_rows} runs returned results")
    summary = aggregate(r["scores"] for r in rows)
    errors = sum(1 for r in rows if r["error"])
    gates = failed_gates(suite, summary, expected_rows)
    report = {
        "suite": suite.value,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "cases": len(cases),
        "repetitions": args.repetitions,
        "errors": errors,
        "metadata": metadata,
        "experiment": results.experiment_name if client else None,
        "summary": summary,
        "failed_gates": gates,
        "rows": sorted(rows, key=lambda r: r["case_id"]),
    }
    print_summary(report)
    return report


def print_summary(report: dict[str, Any]) -> None:
    print(f"\n== {report['suite']}: {report['cases']} cases, {report['errors']} errors ==")
    for key, stats in report["summary"].items():
        print(f"  {key:<26} {stats['mean']:.3f}  (n={stats['n']}, min={stats['min']:.2f})")
    if report["failed_gates"]:
        failing = {
            r["case_id"]
            for r in report["rows"]
            if any((r["scores"].get(g) or 0.0) < 1.0 for g in report["failed_gates"])
        }
        print(f"  GATE FAILED: {', '.join(report['failed_gates'])} -> {sorted(failing)}")
    if report["experiment"]:
        print(f"  LangSmith experiment: {report['experiment']}")


def write_report(report: dict[str, Any], root: Path) -> Path:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = root / "results" / f"{stamp}-{report['suite']}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return path


def select_cases(args: argparse.Namespace) -> dict[Suite, list[EvalCase]]:
    """Validates every dataset and the --only IDs before any model or search call."""
    suites = list(Suite) if "all" in args.suite else [Suite(s) for s in args.suite]
    only = set(args.only) if args.only else None
    selected = {
        suite: load_cases(
            suite, args.evaluation_root, include_drafts=args.include_drafts, only=only
        )
        for suite in suites
    }
    found = {case.id for cases in selected.values() for case in cases}
    if only and only - found:
        raise ValueError(f"--only IDs not found in the selected suites: {sorted(only - found)}")
    return selected


async def run(args: argparse.Namespace, base_settings: Settings) -> int:
    try:
        selected = select_cases(args)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    settings = evaluation_settings(base_settings)
    suites = list(selected)
    commit = await asyncio.to_thread(git_commit)
    tracing = build_tracing(settings.langsmith)
    client = tracing.client if tracing is not None and not args.no_upload else None
    exit_code = 0
    async with assistant_lifespan(settings) as service:
        if service is None:
            print("Assistant is not configured (see backend log); nothing to evaluate.")
            return 2
        judge: RagasJudge | None = None
        embedder = None
        if Suite.GENERATION in suites and not args.no_judge:
            embedder = build_embeddings(settings.embedding_model)
            try:
                judge = build_judge(settings.evaluation_model, embedder)
            except JudgeNotConfiguredError as exc:
                print(f"error: {exc}", file=sys.stderr)
                await embedder.aclose()
                return 2
        try:
            for suite, cases in selected.items():
                if not cases:
                    print(f"[{suite.value}] no cases (drafts excluded? use --include-drafts)")
                    continue
                report = await run_suite(
                    suite, cases, args, service, client, judge, settings, commit
                )
                print(f"  written: {write_report(report, args.evaluation_root)}")
                if report["failed_gates"]:
                    exit_code = 1
        finally:
            if embedder is not None:
                await embedder.aclose()
            if tracing is not None:
                tracing.flush()
    return exit_code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--suite", nargs="+", required=True, choices=[*(s.value for s in Suite), "all"]
    )
    parser.add_argument("--include-drafts", action="store_true", help="Also run unreviewed cases")
    parser.add_argument("--only", nargs="+", help="Only these case IDs")
    parser.add_argument("--repetitions", type=int, default=1, help="Runs per case (variance)")
    parser.add_argument("--concurrency", type=int, default=0, help="Parallel cases")
    parser.add_argument("--no-upload", action="store_true", help="Do not upload to LangSmith")
    parser.add_argument("--no-judge", action="store_true", help="Skip RAGAS judge metrics")
    parser.add_argument("--evaluation-root", type=Path, default=EVALUATION_ROOT)
    args = parser.parse_args(argv)
    if args.repetitions < 1 or args.concurrency < 0:
        parser.error("--repetitions must be >= 1 and --concurrency >= 0")
    logging.basicConfig(level=logging.WARNING)
    return asyncio.run(run(args, get_settings()))


if __name__ == "__main__":
    raise SystemExit(main())

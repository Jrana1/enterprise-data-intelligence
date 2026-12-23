"""LangSmith dataset versioning for the evaluation suites.

One stable dataset per suite (``edi-eval-<suite>``) holds every case of the suite file, drafts
included, keyed by ``case_id``. Each run syncs it (create / update / delete examples, which makes
LangSmith record a new dataset version), tags the version with the cases' content hash, and
evaluates the selected examples, so all experiments of a suite are comparable in one view.
"""

import subprocess
from collections.abc import Sequence
from typing import Any

from langsmith import Client
from langsmith.schemas import Example

from app.evaluation.datasets import EvalCase, Suite

_MANAGED_METADATA = ("case_id", "review_status")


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


def dataset_name(suite: Suite) -> str:
    return f"edi-eval-{suite.value}"


def example_inputs(case: EvalCase) -> dict[str, Any]:
    return {"case_id": case.id, "question": case.question, "roles": case.roles}


def example_outputs(case: EvalCase) -> dict[str, Any]:
    """Expected outcome, shown as the reference in LangSmith."""
    exclude = {"id", "question", "roles", "notes", "review_status"}
    return case.model_dump(mode="json", exclude=exclude)


def example_metadata(case: EvalCase) -> dict[str, Any]:
    return {"case_id": case.id, "review_status": case.review_status}


def _unchanged(example: Example, case: EvalCase) -> bool:
    metadata = example.metadata or {}
    return (
        example.inputs == example_inputs(case)
        and (example.outputs or {}) == example_outputs(case)
        and {k: metadata.get(k) for k in _MANAGED_METADATA} == example_metadata(case)
    )


def plan_sync(
    existing: Sequence[Example], cases: Sequence[EvalCase]
) -> tuple[list[EvalCase], list[tuple[Example, EvalCase]], list[Example]]:
    """(cases to create, examples to update, examples to delete), matched by case_id."""
    by_case: dict[str, Example] = {}
    deletes: list[Example] = []
    for example in existing:
        case_id = (example.metadata or {}).get("case_id")
        if not isinstance(case_id, str) or case_id in by_case:
            deletes.append(example)  # unmanaged or duplicate example
        else:
            by_case[case_id] = example
    wanted = {case.id: case for case in cases}
    creates = [case for case_id, case in wanted.items() if case_id not in by_case]
    updates = [
        (example, wanted[case_id])
        for case_id, example in by_case.items()
        if case_id in wanted and not _unchanged(example, wanted[case_id])
    ]
    deletes += [example for case_id, example in by_case.items() if case_id not in wanted]
    return creates, updates, deletes


def sync_dataset(
    client: Client, suite: Suite, cases: Sequence[EvalCase], digest: str
) -> tuple[list[Example], str]:
    """Brings the suite's dataset in line with ``cases``; returns its examples and version tag."""
    name = dataset_name(suite)
    if client.has_dataset(dataset_name=name):
        dataset = client.read_dataset(dataset_name=name)
    else:
        dataset = client.create_dataset(
            name,
            description=(
                f"EDI {suite.value} evaluation cases (source of truth: "
                f"evaluation/ in the repository; synced by app.evaluation.run)"
            ),
        )
    creates, updates, deletes = plan_sync(list(client.list_examples(dataset_id=dataset.id)), cases)
    if creates:
        client.create_examples(
            dataset_id=dataset.id,
            examples=[
                {
                    "inputs": example_inputs(c),
                    "outputs": example_outputs(c),
                    "metadata": example_metadata(c),
                }
                for c in creates
            ],
        )
    if updates:
        client.update_examples(
            dataset_id=dataset.id,
            updates=[
                {
                    "id": example.id,
                    "inputs": example_inputs(case),
                    "outputs": example_outputs(case),
                    "metadata": example_metadata(case),
                }
                for example, case in updates
            ],
        )
    if deletes:
        client.delete_examples([example.id for example in deletes])
    tag = f"cases-{digest}"
    latest = next(iter(client.list_dataset_versions(dataset_id=dataset.id, limit=1)), None)
    if latest is not None:
        client.update_dataset_tag(dataset_id=dataset.id, as_of=latest.as_of, tag=tag)
    examples = list(client.list_examples(dataset_id=dataset.id))
    if len(examples) != len(cases):
        # Never evaluate a partially synced dataset.
        raise RuntimeError(f"{name} has {len(examples)} examples after sync, expected {len(cases)}")
    print(
        f"[{suite.value}] dataset {name}: +{len(creates)} ~{len(updates)} -{len(deletes)}, "
        f"version tag {tag}"
    )
    return examples, tag


def select_examples(examples: Sequence[Example], case_ids: set[str]) -> list[Example]:
    return [e for e in examples if (e.metadata or {}).get("case_id") in case_ids]

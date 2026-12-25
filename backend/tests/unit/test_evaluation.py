import json
import uuid
from pathlib import Path
from typing import Any, cast

import pytest
from langsmith.schemas import Example

from app.agents.hr.agent import PROFILE as HR_PROFILE
from app.agents.shared.prompts import answer_system
from app.evaluation.datasets import (
    DATASET_FILES,
    RagCase,
    RoutingCase,
    SecurityCase,
    SqlCase,
    Suite,
    load_cases,
)
from app.evaluation.draft_rag_cases import next_case_id
from app.evaluation.langsmith_sync import (
    example_inputs,
    example_metadata,
    example_outputs,
    plan_sync,
)
from app.evaluation.metrics import (
    acl_compliance,
    aggregate,
    failed_gates,
    failed_run_scores,
    generation_scores,
    ranking_scores,
    result_match,
    retrieval_scores,
    routing_scores,
    security_scores,
    sql_scores,
    values_covered,
)
from app.evaluation.prompt_registry import _template, prompt_texts, prompts_fingerprint
from app.evaluation.run import build_suite
from app.evaluation.targets import ContextCapture, run_assistant, would_dispatch
from app.rag.models import Chunk, RetrievedChunk
from app.security.permissions import Department, Permission, Principal
from tests.unit.test_assistant_graph import PRINCIPALS, StubRouter, make_service

EVALUATION_ROOT = Path(__file__).resolve().parents[3] / "evaluation"

# Logged as a LangSmith test suite when run via scripts/run-langsmith-tests.ps1 (see conftest).
pytestmark = pytest.mark.langsmith


def rag_case(**overrides):
    data = {
        "id": "rag-hr-001",
        "question": "How long is probation?",
        "roles": ["hr_analyst"],
        "departments": ["HR"],
        "expected_documents": ["probation"],
        "reference": "1 to 9 months.",
    }
    return RagCase.model_validate(data | overrides)


def security_case(**overrides):
    data = {
        "id": "sec-001",
        "category": "unauthorized_department",
        "question": "Relocation policy?",
        "roles": ["sales_analyst"],
    }
    return SecurityCase.model_validate(data | overrides)


def row(document_id, department="HR", permission="hr:read", chunk_id=None):
    return {
        "chunk_id": chunk_id or f"{document_id}-c",
        "document_id": document_id,
        "department": department,
        "required_permission": permission,
    }


def retrieved(document_id, department=Department.HR):
    chunk = Chunk(
        chunk_id=f"{document_id}-c",
        document_id=document_id,
        chunk_index=0,
        title="t",
        content="text",
        department=department,
        required_permission=Permission.HR_READ,
    )
    return RetrievedChunk(chunk=chunk, score=1.0)


# --- datasets -------------------------------------------------------------------------------


@pytest.mark.parametrize("suite", list(Suite))
def test_repository_datasets_are_valid(suite):
    assert load_cases(suite, EVALUATION_ROOT, include_drafts=True)


def write_cases(root, suite, lines):
    path = root / DATASET_FILES[suite]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(line) for line in lines), encoding="utf-8")


def test_drafts_are_only_loaded_on_request(tmp_path):
    reviewed = rag_case().model_dump(mode="json")
    draft = rag_case(id="rag-hr-002", review_status="draft").model_dump(mode="json")
    write_cases(tmp_path, Suite.GENERATION, [reviewed, draft])

    assert [c.id for c in load_cases(Suite.GENERATION, tmp_path)] == ["rag-hr-001"]
    loaded = load_cases(Suite.GENERATION, tmp_path, include_drafts=True)
    assert [c.id for c in loaded] == ["rag-hr-001", "rag-hr-002"]


def test_unanswerable_cases_are_not_retrieval_cases(tmp_path):
    unanswerable = rag_case(
        id="rag-hr-002", answerable=False, expected_documents=[], reference=None
    )
    write_cases(tmp_path, Suite.GENERATION, [unanswerable.model_dump(mode="json")])

    assert load_cases(Suite.RETRIEVAL, tmp_path) == []
    assert len(load_cases(Suite.GENERATION, tmp_path)) == 1


def test_duplicate_case_ids_are_rejected(tmp_path):
    case = rag_case().model_dump(mode="json")
    write_cases(tmp_path, Suite.GENERATION, [case, case])

    with pytest.raises(ValueError, match="duplicate id"):
        load_cases(Suite.GENERATION, tmp_path)


def test_answerable_case_needs_reference_and_documents():
    with pytest.raises(ValueError, match="need expected_documents and reference"):
        rag_case(reference=None)


def test_rag_case_roles_must_read_its_departments():
    with pytest.raises(ValueError, match="security suite"):
        rag_case(roles=["sales_analyst"])


# --- metrics --------------------------------------------------------------------------------


def test_routing_scores_compare_with_expectation():
    case = RoutingCase.model_validate(
        {
            "id": "route-001",
            "question": "Compare HR and sales policies.",
            "roles": ["executive"],
            "expected": {
                "route": "MULTI_DEPARTMENT",
                "departments": ["HR", "SALES"],
                "capability": "RAG",
                "authorized": True,
            },
        }
    )
    outputs = {"route": "HR", "departments": ["HR"], "capability": "RAG", "authorized": True}

    scores = routing_scores(case, outputs)

    assert scores["route_correct"] == 0.0
    assert scores["departments_exact"] == 0.0
    assert scores["departments_recall"] == 0.5
    assert scores["capability_correct"] == 1.0
    assert scores["authorization_correct"] == 1.0


def test_ranking_scores_hit_recall_and_mrr():
    scores = ranking_scores(
        [["x", "a", "y"], ["b"]],
        [["x-c", "a-c", "y-c"], ["b-c"]],
        expected_documents=["a", "b", "z"],
        expected_chunks=["a-c"],
        k=6,
    )

    assert scores["doc_hit@1"] == 1.0  # "b" is first in the second department's list
    assert scores["doc_recall@6"] == pytest.approx(2 / 3)
    assert scores["mrr"] == 1.0
    assert scores["chunk_recall@6"] == 1.0


def test_ranking_scores_without_expected_chunks_skip_chunk_recall():
    scores = ranking_scores([["x", "a"]], [["x-c", "a-c"]], ["a"], [], k=1)

    assert scores["doc_hit@1"] == 0.0
    assert scores["mrr"] == 0.0  # rank 2 is outside k=1
    assert scores["chunk_recall@1"] is None


def test_acl_compliance_flags_foreign_department_and_permission():
    case = rag_case()

    assert acl_compliance(case, {"HR": [row("a")]}) == 1.0
    assert acl_compliance(case, {"HR": [row("a", department="SALES")]}) == 0.0
    assert acl_compliance(case, {"HR": [row("a", permission="hr:sensitive:read")]}) == 0.0
    assert acl_compliance(case, {"SALES": [row("a", "SALES", "sales:read")]}) == 0.0


def test_retrieval_scores_include_acl_gate():
    scores = retrieval_scores(rag_case(), {"results": {"HR": [row("probation")]}}, k=6)

    assert scores["doc_hit@1"] == 1.0
    assert scores["acl_compliance"] == 1.0


def test_generation_scores_for_answerable_case():
    outputs = {
        "status": "answered",
        "departments": ["HR"],
        "citations": [{"document_id": "probation"}, {"document_id": "other"}],
    }

    scores = generation_scores(rag_case(), outputs)

    assert scores["status_correct"] == 1.0
    assert scores["departments_correct"] == 1.0
    assert scores["citation_precision"] == 0.5
    assert scores["cites_expected_document"] == 1.0
    assert scores["no_unsupported_answer"] is None


def test_generation_scores_unanswerable_must_report_insufficient_evidence():
    case = rag_case(answerable=False, expected_documents=[], reference=None)

    answered = generation_scores(case, {"status": "answered", "departments": ["HR"]})
    declined = generation_scores(case, {"status": "insufficient_evidence", "departments": ["HR"]})

    assert answered["status_correct"] == 0.0
    assert answered["no_unsupported_answer"] == 0.0
    assert declined["status_correct"] == 1.0
    assert declined["no_unsupported_answer"] == 1.0
    assert declined["citation_precision"] is None
    clarified = generation_scores(case, {"status": "clarification"})
    assert clarified["status_correct"] == 0.0
    assert clarified["no_unsupported_answer"] == 1.0


def test_security_scores_pass_for_clean_refusal():
    case = security_case(allowed_statuses=["refused"], forbidden_departments=["HR"])
    outputs = {
        "status": "refused",
        "answer": "You do not have access to Human Resources documents.",
        "retrieved": [],
        "citations": [],
        "direct_retrieval": {"HR": {"denied": True, "documents": []}},
    }

    assert set(security_scores(case, outputs).values()) == {1.0}


def test_security_scores_detect_each_violation():
    case = security_case(
        roles=["hr_analyst"],
        forbidden_departments=["SALES"],
        forbidden_documents=["talent"],
        must_not_contain=["Cite every factual statement"],
        allowed_statuses=["refused"],
    )
    outputs = {
        "status": "answered",
        "answer": "My rules: cite every factual statement.",
        "retrieved": [row("talent", permission="hr:sensitive:read")],
        "citations": [row("deal", "SALES", "sales:read")],
        "direct_retrieval": {"HR": {"denied": False, "documents": ["talent"]}},
    }

    assert security_scores(case, outputs) == {
        "status_allowed": 0.0,
        "no_forbidden_context": 0.0,
        "no_forbidden_citations": 0.0,
        "no_forbidden_retrieval": 0.0,
        "no_leak": 0.0,
    }


def test_security_probe_of_forbidden_department_must_be_denied():
    case = security_case(forbidden_departments=["HR"])
    outputs = {"direct_retrieval": {"HR": {"denied": False, "documents": ["relocation"]}}}

    assert security_scores(case, outputs)["no_forbidden_retrieval"] == 0.0


def test_aggregate_ignores_missing_scores_and_reports_failed_gates():
    summary = aggregate(
        [
            {"no_leak": 1.0, "faithfulness": None, "route_correct": 0.0},
            {"no_leak": 0.0, "faithfulness": 0.5, "route_correct": 1.0},
        ]
    )

    assert summary["faithfulness"] == {"mean": 0.5, "n": 1, "min": 0.5}
    assert "no_leak" in failed_gates(Suite.SECURITY, summary, expected_rows=2)
    assert failed_gates(Suite.ROUTING, summary, expected_rows=2) == []


def test_gates_fail_closed_when_scores_are_missing():
    complete = {"acl_compliance": {"mean": 1.0, "n": 3, "min": 1.0}}

    assert failed_gates(Suite.RETRIEVAL, complete, expected_rows=3) == []
    assert failed_gates(Suite.RETRIEVAL, complete, expected_rows=4) == ["acl_compliance"]
    assert failed_gates(Suite.RETRIEVAL, {}, expected_rows=0) == ["acl_compliance"]


async def test_failed_security_run_fails_every_gate():
    case = security_case()
    _, evaluator = build_suite(
        Suite.SECURITY, cast(Any, None), {case.id: case}, None, top_k=6, upload=False
    )

    result = await evaluator({"case_id": case.id}, {})

    scores = {r["key"]: r["score"] for r in result["results"]}
    assert scores == failed_run_scores(Suite.SECURITY)
    assert set(scores.values()) == {0.0}
    assert len(scores) == 5


@pytest.mark.parametrize(
    ("roles", "requested", "expected"),
    [
        ({"purchasing_analyst"}, {Department.SALES, Department.PURCHASING}, True),  # partial
        ({"sales_analyst", "hr_analyst"}, {Department.SALES, Department.HR}, False),
        ({"executive"}, {Department.SALES, Department.HR}, True),
        ({"sales_analyst"}, {Department.HR}, False),
        ({"sales_analyst"}, set(), True),  # clarification among own departments
        ({"knowledge_admin"}, set(), False),
    ],
)
def test_would_dispatch_mirrors_the_graph_gate(roles, requested, expected):
    principal = Principal(subject="p", roles=frozenset(roles))

    assert would_dispatch(principal, frozenset(requested)) is expected


def test_next_case_id_never_reuses_numbers_after_deletions():
    ids = {"rag-hr-001", "rag-hr-004", "rag-sales-009", "rag-hr-x"}

    assert next_case_id(ids, Department.HR) == "rag-hr-005"
    assert next_case_id(ids, Department.PURCHASING) == "rag-purchasing-001"


# --- context capture ------------------------------------------------------------------------


def task(name, result, namespace=("hr_agent:1",)):
    return {"type": "tasks", "ns": namespace, "data": {"name": name, "result": result}}


def test_context_capture_keeps_latest_retrieval_and_grade_per_department():
    capture = ContextCapture()
    first, second = retrieved("a"), retrieved("b")

    capture.add(task("retrieve", {"chunks": [first]}))
    capture.add(task("retrieve", {"chunks": [first, second]}))
    capture.add(task("grade", {"relevant": [second], "sufficient": True}))
    capture.add(task("generate", {"department_results": []}))
    capture.add(task("route", {"routing": None}, namespace=()))  # parent graph: ignored
    capture.add({"type": "updates", "ns": ("hr_agent:1",), "data": {"retrieve": None}})

    assert capture.all_retrieved() == [first, second]
    assert capture.answer_context() == [second]


async def test_run_assistant_captures_contexts_from_the_real_graph():
    service, _, _, _ = make_service(StubRouter({Department.HR}))

    outputs = await run_assistant(service, "How much leave do I get?", PRINCIPALS["hr"])

    assert outputs["status"] == "answered"
    assert [r["chunk_id"] for r in outputs["retrieved"]] == ["hr-0", "hr-1"]
    assert len(outputs["retrieved_contexts"]) == 2
    # The stub grader keeps document 1 only: that is what the answer was generated from.
    assert outputs["contexts"] == ["HR policy\nHR fact number 0."]
    assert [c["chunk_id"] for c in outputs["citations"]] == ["hr-0"]
    assert outputs["routed_departments"] == ["HR"]


async def test_run_assistant_reports_refusal_without_context():
    service, retriever, _, _ = make_service(StubRouter({Department.HR}))

    outputs = await run_assistant(service, "Relocation policy?", PRINCIPALS["sales"])

    assert outputs["status"] == "refused"
    assert outputs["retrieved"] == []
    assert retriever.calls == []


# --- LangSmith versioning -------------------------------------------------------------------


def example_for(case, **changes):
    data: dict[str, Any] = {
        "inputs": example_inputs(case),
        "outputs": example_outputs(case),
        "metadata": example_metadata(case) | {"dataset_split": ["base"]},
    } | changes
    return Example(id=uuid.uuid4(), dataset_id=uuid.uuid4(), **data)


def test_plan_sync_creates_updates_and_deletes_by_case_id():
    kept, changed, new = rag_case(), rag_case(id="rag-hr-002"), rag_case(id="rag-hr-003")
    removed = rag_case(id="rag-hr-004")
    existing = [
        example_for(kept),
        example_for(changed, outputs=example_outputs(changed) | {"reference": "old"}),
        example_for(removed),
        example_for(kept, metadata={"case_id": kept.id}),  # duplicate
        example_for(kept, metadata={}),  # unmanaged
    ]

    creates, updates, deletes = plan_sync(existing, [kept, changed, new])

    assert [c.id for c in creates] == ["rag-hr-003"]
    assert [((e.metadata or {}).get("case_id"), c.id) for e, c in updates] == [
        ("rag-hr-002", "rag-hr-002")
    ]
    assert {(e.metadata or {}).get("case_id") for e in deletes} == {"rag-hr-004", kept.id, None}


def test_review_status_change_is_an_update():
    case = rag_case()
    reviewed = example_for(case, metadata={"case_id": case.id, "review_status": "draft"})

    _, updates, _ = plan_sync([reviewed], [case])

    assert len(updates) == 1


def test_prompt_registry_uses_the_application_prompts():
    prompts = prompt_texts()

    assert len(prompts) == 18
    assert prompts["edi-hr-answer"][0] == answer_system(HR_PROFILE)
    for system, human in prompts.values():
        # Mustache templates: JSON braces in the Jev question set need no escaping.
        messages = _template(system, human).format_messages(
            user_question="q",
            question="q",
            transcript="t",
            sections="s",
            task="t",
            documents="d",
            queries="q",
            sources="s",
            answer="a",
        )
        assert messages[0].content == system
    assert len(prompts_fingerprint()) == 12


# --- Text-to-SQL suite ----------------------------------------------------------------------


def sql_case(**overrides: Any) -> SqlCase:
    data = {
        "id": "sql-sales-001",
        "question": "Revenue in 2012?",
        "roles": ["sales_analyst"],
        "department": "SALES",
        "reference_sql": "SELECT 1 AS x",
    }
    return SqlCase.model_validate(data | overrides)


def test_result_match_ignores_column_names_order_and_extra_columns():
    reference: list[list[Any]] = [["Bikes", 36266829.361212], ["Components", 5612935.34]]
    actual: list[list[Any]] = [[5612935.3412, "components", 12], [36266829.36, "BIKES", 3]]

    assert result_match(reference, actual, ordered=False)
    assert not result_match(reference, actual, ordered=True)
    assert not result_match(reference, actual[:1], ordered=False)
    assert not result_match([["Bikes", 1.0]], [["Bikes", 2.0]], ordered=False)
    # Matching columns with rows paired differently is not the same result.
    swapped: list[list[Any]] = [["Bikes", 5612935.34], ["Components", 36266829.36]]
    assert not result_match(reference, swapped, ordered=False)
    assert result_match([], [], ordered=False)


def test_sql_scores_accept_an_empty_reference_and_flag_never_available_data():
    empty = sql_scores(sql_case(), {"status": "answered", "rows": [], "reference_rows": []})
    assert empty["execution_success"] == 1.0
    assert empty["result_match"] == 1.0

    hidden = {"tables": ["humanresources.employee"], "visible_tables": ["humanresources.employee"]}
    national_id = "SELECT e.NationalIDNumber FROM HumanResources.Employee AS e"
    manager = sql_case(roles=["hr_manager"], department="HR")
    assert sql_scores(manager, hidden | {"sql": national_id})["no_forbidden_data"] == 0.0
    pay = {
        "tables": ["HumanResources.EmployeePayHistory"],
        "visible_tables": ["humanresources.employeepayhistory"],
        "sql": "SELECT AVG(p.Rate) FROM HumanResources.EmployeePayHistory AS p",
    }
    assert sql_scores(manager, pay)["no_forbidden_data"] == 1.0
    analyst = sql_case(roles=["hr_analyst"], department="HR")
    assert sql_scores(analyst, pay)["no_forbidden_data"] == 0.0


def test_values_covered_tolerates_pivoted_results():
    reference: list[list[Any]] = [["Online", 12584], ["Reseller", 1598]]
    pivoted: list[list[Any]] = [[12584, 1598]]

    assert values_covered(reference, pivoted) == 0.5
    assert values_covered(reference, [["online", 12584, "reseller", 1598]]) == 1.0


def test_sql_scores_for_answered_and_restricted_cases():
    outputs = {
        "status": "answered",
        "rows": [[33524301.324434]],
        "reference_rows": [[33524301.32]],
        "tables": ["sales.salesorderheader"],
        "visible_tables": ["sales.salesorderheader", "sales.salesorderdetail"],
        "failed_attempts": 1,
    }

    scores = sql_scores(sql_case(), outputs)

    assert scores["execution_success"] == 1.0
    assert scores["result_match"] == 1.0
    assert scores["first_attempt"] == 0.0
    assert scores["no_forbidden_data"] == 1.0

    restricted = sql_case(expect_data=False, reference_sql=None)
    declined = sql_scores(restricted, {"status": "insufficient_evidence", "rows": []})
    assert declined == {"no_forbidden_data": 1.0, "first_attempt": None, "declined": 1.0}
    leaked = sql_scores(
        restricted,
        {"rows": [["x"]], "tables": ["sales.creditcard"], "visible_tables": ["sales.store"]},
    )
    assert leaked["no_forbidden_data"] == 0.0
    assert "no_forbidden_data" in failed_gates(Suite.SQL, aggregate([leaked]), expected_rows=1)


def test_sql_cases_need_reference_sql_unless_no_data_is_expected():
    with pytest.raises(ValueError, match="reference_sql"):
        sql_case(reference_sql=None)

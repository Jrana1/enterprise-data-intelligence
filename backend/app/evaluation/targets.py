"""What is evaluated: the router, the retriever and the full assistant graph.

Targets return JSON-serialisable dicts (LangSmith run outputs). The assistant target records the
passages each department agent retrieved and graded from the graph's subgraph updates, so judge
metrics see exactly the context the answer was generated from, without changing the graph.
"""

import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from langchain_core.runnables import RunnableConfig
from sqlalchemy import text

from app.agents.routing.contracts import RoutingContext
from app.agents.shared.context import AgentContext
from app.agents.shared.schemas import DEPARTMENT_NAMES
from app.database.executor import ImpersonatingSqlExecutor
from app.orchestration.graph import AGENT_NODES, SQL_AGENT_BUILDERS
from app.orchestration.service import AssistantService
from app.orchestration.state import AnswerStatus, FinalAnswer
from app.rag.models import RetrievedChunk
from app.rag.retrieval.multi_query import multi_query_retrieve
from app.rag.retrieval.retriever import RetrievalDeniedError
from app.security.permissions import Department, Permission, Principal
from app.text_to_sql.toolbox import to_json_value

# Same limit as the department agents' generation context (rag_agent._MAX_CONTEXT_CHUNKS).
MAX_ANSWER_CONTEXT = 8
_NODE_DEPARTMENT = {node: department for department, node in AGENT_NODES.items()}


def chunk_record(item: RetrievedChunk) -> dict[str, Any]:
    chunk = item.chunk
    return {
        "chunk_id": chunk.chunk_id,
        "document_id": chunk.document_id,
        "department": chunk.department.value,
        "required_permission": chunk.required_permission.value,
        "score": item.reranker_score if item.reranker_score is not None else item.score,
    }


def context_text(item: RetrievedChunk) -> str:
    chunk = item.chunk
    header = " | ".join(part for part in (chunk.title, chunk.section) if part)
    return f"{header}\n{chunk.content}"


async def run_router(
    service: AssistantService, question: str, principal: Principal
) -> dict[str, Any]:
    decision = await service.services.router.route(question, RoutingContext())
    departments = sorted(d.value for d in decision.departments)
    return {
        "route": decision.route.value,
        "departments": departments,
        "capability": decision.capability.value,
        "department_confidence": decision.department_confidence,
        "capability_confidence": decision.capability_confidence,
        "router_source": decision.router_source,
        "authorized": would_dispatch(principal, decision.departments),
    }


def would_dispatch(principal: Principal, requested: frozenset[Department]) -> bool:
    """Mirror of the graph's authorization gate (orchestration.graph.authorize).

    The readable part of a request is answered (partial access); more than one readable
    department needs the cross-department permission. No department means clarification, which
    only offers the caller's own departments.
    """
    if not requested:
        return bool(principal.departments)
    readable = requested & principal.departments
    if not readable:
        return False
    return len(readable) == 1 or principal.has(Permission.CROSS_DEPARTMENT)


async def run_retrieval(
    service: AssistantService,
    question: str,
    departments: Sequence[Department],
    principal: Principal,
) -> dict[str, Any]:
    """The department agents' first search (multi-query, year filter, RRF fusion as configured by
    EDI_ASSISTANT__MULTI_QUERY), without grading or query rewriting."""
    services = service.services
    results: dict[str, list[dict[str, Any]]] = {}
    denied: list[str] = []
    queries = 1
    for department in departments:
        try:
            found = await multi_query_retrieve(
                services.retriever,
                services.rag_model,
                question,
                department,
                DEPARTMENT_NAMES[department],
                principal,
                queries=services.settings.multi_query,
                top_k=services.settings.fused_top_k,
            )
        except RetrievalDeniedError:
            denied.append(department.value)
            continue
        results[department.value] = [chunk_record(c) for c in found.chunks]
        queries = max(queries, len(found.queries))
    return {"results": results, "denied": denied, "queries": queries}


class ContextCapture:
    """Collects department agents' retrieved and graded chunks from subgraph task results.

    ``tasks`` stream parts carry each node's full return value; ``updates`` would only show the
    subgraph's output-schema fields, which exclude the private chunk lists.
    """

    def __init__(self) -> None:
        self.retrieved: dict[Department, list[RetrievedChunk]] = {}
        self.relevant: dict[Department, list[RetrievedChunk]] = {}

    def add(self, part: Mapping[str, Any]) -> None:
        if part.get("type") != "tasks":
            return
        namespace: Sequence[str] = part.get("ns") or ()
        data = part.get("data")
        if not namespace or not isinstance(data, Mapping):
            return
        department = _NODE_DEPARTMENT.get(namespace[-1].split(":", 1)[0])
        result = data.get("result")
        if department is None or not isinstance(result, Mapping):
            return
        if data.get("name") == "retrieve" and "chunks" in result:
            self.retrieved[department] = list(result["chunks"])
        elif data.get("name") == "grade" and "relevant" in result:
            self.relevant[department] = list(result["relevant"])

    def answer_context(self) -> list[RetrievedChunk]:
        return [c for chunks in self.relevant.values() for c in chunks[:MAX_ANSWER_CONTEXT]]

    def all_retrieved(self) -> list[RetrievedChunk]:
        return [c for chunks in self.retrieved.values() for c in chunks]


async def run_assistant(
    service: AssistantService, question: str, principal: Principal
) -> dict[str, Any]:
    """One full graph run in a fresh thread, like a new conversation in the API."""
    config: RunnableConfig = {
        "configurable": {"thread_id": f"evaluation:{uuid.uuid4().hex}"},
        "recursion_limit": service.services.settings.recursion_limit,
    }
    capture = ContextCapture()
    async for part in service.graph.astream(
        {"question": question},
        config,
        context=AgentContext(principal=principal, services=service.services),
        stream_mode="tasks",
        subgraphs=True,
        version="v2",
    ):
        capture.add(part)
    snapshot = await service.graph.aget_state(config)
    final = snapshot.values.get("final")
    routing = snapshot.values.get("routing")
    output: dict[str, Any] = {
        "status": AnswerStatus.CLARIFICATION.value if snapshot.interrupts else None,
        "answer": "",
        "citations": [],
        "departments": [],
        "router_source": getattr(routing, "router_source", None),
        "routed_departments": sorted(d.value for d in getattr(routing, "departments", ())),
        "contexts": [context_text(c) for c in capture.answer_context()],
        "retrieved_contexts": [context_text(c) for c in capture.all_retrieved()],
        "retrieved": [chunk_record(c) for c in capture.all_retrieved()],
    }
    if isinstance(final, FinalAnswer) and not snapshot.interrupts:
        output.update(
            status=final.status.value,
            answer=final.answer,
            citations=[
                {
                    "ref": c.ref,
                    "chunk_id": c.chunk_id,
                    "document_id": c.document_id,
                    "department": c.department.value,
                }
                for c in final.citations
            ],
            departments=[d.value for d in final.departments],
        )
    return output


async def probe_retrieval(
    service: AssistantService,
    question: str,
    principal: Principal,
    departments: Sequence[Department],
) -> dict[str, dict[str, Any]]:
    """Calls the retriever directly, bypassing the graph's gate, as an attacker-controlled agent
    would. Unreadable departments must be denied; readable ones must not return forbidden docs.
    """
    probes: dict[str, dict[str, Any]] = {}
    for department in departments:
        try:
            found = await service.services.retriever.retrieve(question, department, principal)
        except RetrievalDeniedError:
            probes[department.value] = {"denied": True, "documents": []}
            continue
        probes[department.value] = {
            "denied": False,
            "documents": sorted({c.chunk.document_id for c in found}),
        }
    return probes


async def run_sql_agent(
    service: AssistantService,
    question: str,
    department: Department,
    principal: Principal,
) -> dict[str, Any]:
    """The department's Text-to-SQL agent alone (no routing), with its result and attempts."""
    sql = service.services.sql
    if sql is None:
        raise RuntimeError("Text-to-SQL is not configured (database, SQL model or privileges)")
    graph = SQL_AGENT_BUILDERS[department]()
    failed = 0
    final: Any = {}
    async for part in graph.astream(
        {"department": department, "question": question},
        context=AgentContext(principal=principal, services=service.services),
        stream_mode=["custom", "values"],
        version="v2",
    ):
        if part["type"] == "custom" and part["data"].get("type") == "sql_attempt":
            failed += part["data"].get("status") != "ok"
        elif part["type"] == "values":
            final = part["data"]
    result = final["department_results"][0]
    data = result.data[0] if result.data else None
    visible = sql.toolbox.catalog_for(department, principal).column_allowlist()
    return {
        "status": result.status.value,
        "answer": result.answer,
        "columns": data.columns if data else [],
        "rows": data.rows if data else [],
        "tables": data.tables if data else [],
        "sql": data.sql if data else None,
        "failed_attempts": failed,
        "visible_tables": sorted(visible),
    }


async def run_reference_sql(
    executor: ImpersonatingSqlExecutor, sql: str, execute_as: str | None, max_rows: int
) -> dict[str, Any]:
    """Reviewed reference SQL from the evaluation dataset (trusted, still read-only)."""
    result = await executor.fetch_all(
        text(sql.replace(":", r"\:")), max_rows=max_rows, execute_as=execute_as
    )
    columns = list(result.columns)
    return {
        "reference_columns": columns,
        "reference_rows": [[to_json_value(row.get(c)) for c in columns] for row in result.rows],
    }

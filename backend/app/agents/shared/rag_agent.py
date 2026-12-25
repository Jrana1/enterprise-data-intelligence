"""Department RAG agent as a LangGraph subgraph.

    START -> prepare -> retrieve -> grade --(sufficient | out of attempts)--> generate -> END
                          ^           |
                          +- rewrite <+ (insufficient, attempts left)

- Input/output schemas keep the subgraph's private state (chunks, grades) out of the parent.
- Retrieval re-checks authorization (DepartmentRetriever) with the principal from the runtime
  context, so a Send with a forged department cannot read another department's documents.
- Citations are validated against the retrieved chunks; unknown markers are removed.
"""

import logging
import re
from collections.abc import Sequence
from typing import Any, NotRequired, TypedDict

from azure.core.exceptions import HttpResponseError, ServiceRequestError
from httpx import HTTPError
from langchain_core.exceptions import OutputParserException
from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.config import get_stream_writer
from langgraph.errors import NodeTimeoutError
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import RetryPolicy
from pydantic import ValidationError

from app.agents.shared.context import AgentContext, GuardrailServices
from app.agents.shared.llm import visible_text
from app.agents.shared.prompts import (
    DepartmentProfile,
    RelevanceGrade,
    RewrittenQuery,
    answer_system,
    format_documents,
    grade_system,
    rewrite_system,
)
from app.agents.shared.schemas import (
    CITATION_PREFIX,
    DEPARTMENT_NAMES,
    AgentStatus,
    Citation,
    DepartmentResult,
)
from app.guardrails.input import screen_documents
from app.observability.graph_tracing import traced_node
from app.rag.models import RetrievedChunk
from app.rag.retrieval.multi_query import multi_query_retrieve
from app.security.permissions import Department

_MARKER = re.compile(r"\[(\d{1,3})\]")
_MAX_CONTEXT_CHUNKS = 8
MAX_QUERY_CHARS = 300
# Tags the department's answer generation so the API can stream it (single-department runs).
DEPARTMENT_ANSWER_TAG = "department_answer"
# error_code of a department stopped by the question's token budget.
BUDGET_EXCEEDED = "budget_exceeded"
logger = logging.getLogger(__name__)


class DepartmentAgentInput(TypedDict):
    department: Department
    question: str
    # Other departments answering the same question in parallel (multi-department questions).
    other_departments: NotRequired[list[Department]]
    # Agents answering for this department: ["documents"], ["database"] or both (HYBRID).
    sources: NotRequired[list[str]]


class DepartmentAgentOutput(TypedDict):
    department_results: list[DepartmentResult]


class DepartmentAgentState(DepartmentAgentInput, total=False):
    query: str
    attempts: int
    queries: list[str]
    chunks: list[RetrievedChunk]
    relevant: list[RetrievedChunk]
    sufficient: bool
    # Chunk IDs removed by Prompt Shields (not screened or used again).
    withheld: list[str]
    department_results: list[DepartmentResult]


def is_transient(exc: Exception) -> bool:
    """Retry network hiccups and throttling, never authorization or validation errors."""
    if isinstance(exc, HttpResponseError):
        return exc.status_code is None or exc.status_code == 429 or exc.status_code >= 500
    return isinstance(exc, (ServiceRequestError, HTTPError, TimeoutError, NodeTimeoutError))


TRANSIENT_RETRY = RetryPolicy(max_attempts=3, initial_interval=0.5, retry_on=is_transient)

DepartmentAgentGraph = CompiledStateGraph[
    DepartmentAgentState, AgentContext, DepartmentAgentInput, DepartmentAgentOutput
]


def build_department_agent(profile: DepartmentProfile) -> DepartmentAgentGraph:
    department = profile.department

    @traced_node(f"{department.value.lower()}.prepare")
    async def prepare(state: DepartmentAgentState) -> dict[str, Any]:
        if state["department"] is not department:
            raise ValueError("department agent received a request for another department")
        get_stream_writer()({"type": "department_started", "department": department.value})
        return {"query": state["question"], "attempts": 0, "queries": [], "chunks": []}

    @traced_node(f"{department.value.lower()}.retrieve")
    async def retrieve(
        state: DepartmentAgentState, runtime: Runtime[AgentContext]
    ) -> dict[str, Any]:
        ctx = runtime.context
        services = ctx.services
        writer = get_stream_writer()
        queries = [state["query"]]
        if state.get("attempts", 0) == 0:
            expanded = await multi_query_retrieve(
                services.retriever,
                services.rag_model,
                state["query"],
                department,
                profile.display_name,
                ctx.principal,
                queries=services.settings.multi_query,
                top_k=services.settings.fused_top_k,
            )
            results, queries = expanded.chunks, expanded.queries
            if len(queries) > 1 or expanded.since_year is not None:
                writer(
                    {
                        "type": "query_expanded",
                        "department": department.value,
                        "queries": len(queries),
                        "since_year": expanded.since_year,
                    }
                )
        else:
            results = list(
                await services.retriever.retrieve(state["query"], department, ctx.principal)
            )
        results, removed = await _screen(results, state, services.guardrails)
        merged = _merge_chunks(state.get("chunks", []), results)
        attempts = state.get("attempts", 0) + 1
        if removed:
            writer(
                {
                    "type": "guardrail",
                    "stage": "documents",
                    "action": "removed",
                    "department": department.value,
                    "count": len(removed),
                }
            )
        writer(
            {
                "type": "retrieval",
                "department": department.value,
                "attempt": attempts,
                "results": len(results),
            }
        )
        return {
            "chunks": merged,
            "attempts": attempts,
            "queries": [*state.get("queries", []), *queries],
            "withheld": [*state.get("withheld", []), *removed],
        }

    @traced_node(f"{department.value.lower()}.grade")
    async def grade(state: DepartmentAgentState, runtime: Runtime[AgentContext]) -> dict[str, Any]:
        chunks = state.get("chunks", [])
        if not chunks:
            return {"relevant": [], "sufficient": False}
        model = runtime.context.services.rag_model.with_structured_output(RelevanceGrade)
        try:
            raw = await model.ainvoke(
                [
                    SystemMessage(grade_system(profile)),
                    HumanMessage(
                        f"{department_task(state, profile)}\n\n"
                        f"Documents:\n{format_documents(chunks)}"
                    ),
                ]
            )
            result = raw if isinstance(raw, RelevanceGrade) else RelevanceGrade.model_validate(raw)
        except (ValidationError, OutputParserException) as exc:
            # Unusable grade: answer from the top results; generation still validates citations.
            logger.warning(
                "Relevance grading output invalid; using top results",
                extra={"department": department.value, "error": type(exc).__name__},
            )
            return {"relevant": chunks[:_MAX_CONTEXT_CHUNKS], "sufficient": True}
        keep = {n for n in result.relevant_documents if 1 <= n <= len(chunks)}
        relevant = [c for n, c in enumerate(chunks, start=1) if n in keep]
        return {"relevant": relevant, "sufficient": result.sufficient and bool(relevant)}

    def after_grade(state: DepartmentAgentState, runtime: Runtime[AgentContext]) -> str:
        max_attempts = runtime.context.services.settings.max_retrieval_attempts
        if state.get("sufficient") or state.get("attempts", 0) >= max_attempts:
            return "generate"
        return "rewrite"

    @traced_node(f"{department.value.lower()}.rewrite")
    async def rewrite(
        state: DepartmentAgentState, runtime: Runtime[AgentContext]
    ) -> dict[str, Any]:
        model = runtime.context.services.rag_model.with_structured_output(RewrittenQuery)
        tried = "\n".join(f"- {q}" for q in state.get("queries", []))
        raw = await model.ainvoke(
            [
                SystemMessage(rewrite_system(profile)),
                HumanMessage(f"{department_task(state, profile)}\nQueries already tried:\n{tried}"),
            ]
        )
        result = raw if isinstance(raw, RewrittenQuery) else RewrittenQuery.model_validate(raw)
        query = clamp_query(result.query)
        if query.lower() in {q.lower() for q in state.get("queries", [])}:
            query = f"{query} {profile.display_name} policy"
        get_stream_writer()({"type": "query_rewritten", "department": department.value})
        return {"query": query}

    @traced_node(f"{department.value.lower()}.generate")
    async def generate(
        state: DepartmentAgentState, runtime: Runtime[AgentContext]
    ) -> dict[str, Any]:
        relevant = _top(state.get("relevant") or [])
        attempts = state.get("attempts", 0)
        queries = state.get("queries", [])
        if not relevant:
            result = DepartmentResult(
                department=department,
                status=AgentStatus.INSUFFICIENT_EVIDENCE,
                answer=(
                    f"I could not find {profile.display_name} documents that answer this question."
                ),
                retrieval_attempts=attempts,
                queries=queries,
            )
        else:
            # Plain text (not structured output) so the answer can be streamed token by token;
            # citations and the evidence status are derived from the [n] markers in code.
            model = runtime.context.services.rag_model.with_config(
                tags=[DEPARTMENT_ANSWER_TAG, f"department:{department.value}"]
            )
            message = await model.ainvoke(
                [
                    SystemMessage(answer_system(profile)),
                    HumanMessage(
                        f"{department_task(state, profile)}\n\n"
                        f"Documents:\n{format_documents(relevant)}"
                    ),
                ]
            )
            text = visible_text(message.content)
            result = build_result(department, text, relevant, attempts, queries)
            passages = {c.chunk.chunk_id: c.chunk.content for c in relevant}
            runtime.context.evidence.update(
                {c.ref: passages[c.chunk_id] for c in result.citations if c.chunk_id in passages}
            )
        withheld = len(state.get("withheld", []))
        if withheld:
            result = result.model_copy(update={"withheld_passages": withheld})
        get_stream_writer()(
            {
                "type": "department_finished",
                "department": department.value,
                "status": result.status.value,
            }
        )
        return {"department_results": [result]}

    builder = StateGraph(
        DepartmentAgentState,
        context_schema=AgentContext,
        input_schema=DepartmentAgentInput,
        output_schema=DepartmentAgentOutput,
    )
    builder.add_node("prepare", prepare)
    builder.add_node("retrieve", retrieve, retry_policy=TRANSIENT_RETRY, timeout=30)
    builder.add_node("grade", grade, retry_policy=TRANSIENT_RETRY, timeout=60)
    builder.add_node("rewrite", rewrite, retry_policy=TRANSIENT_RETRY, timeout=60)
    builder.add_node("generate", generate, retry_policy=TRANSIENT_RETRY, timeout=90)
    builder.add_edge(START, "prepare")
    builder.add_edge("prepare", "retrieve")
    builder.add_edge("retrieve", "grade")
    builder.add_conditional_edges("grade", after_grade, ["generate", "rewrite"])
    builder.add_edge("rewrite", "retrieve")
    builder.add_edge("generate", END)
    # The subgraph's private state (retrieved chunks, grades) is not checkpointed: it is only
    # needed within one run, and persisting document text per conversation costs memory/storage.
    return builder.compile(checkpointer=False, name=f"{department.value.lower()}_agent")


def build_result(
    department: Department,
    text: str,
    chunks: Sequence[RetrievedChunk],
    attempts: int,
    queries: list[str],
) -> DepartmentResult:
    """Keep only citations of documents that were provided; rewrite [n] to department refs.

    The answer counts as answered only if at least one valid citation remains.
    """
    prefix = CITATION_PREFIX[department]
    used = sorted({int(n) for n in _MARKER.findall(text) if 1 <= int(n) <= len(chunks)})

    def replace(match: re.Match[str]) -> str:
        number = int(match.group(1))
        return f"[{prefix}{number}]" if 1 <= number <= len(chunks) else ""

    answer = _MARKER.sub(replace, text).strip()
    citations = [_citation(f"{prefix}{n}", chunks[n - 1]) for n in used]
    status = AgentStatus.ANSWERED if citations else AgentStatus.INSUFFICIENT_EVIDENCE
    return DepartmentResult(
        department=department,
        status=status,
        answer=answer,
        citations=citations,
        retrieval_attempts=attempts,
        queries=queries,
    )


def department_task(
    state: DepartmentAgentInput, profile: DepartmentProfile, source: str = "documents"
) -> str:
    """The question, scoped to this department (and this source) when others answer the rest."""
    lines = [f"Question: {state['question']}"]
    others = state.get("other_departments") or []
    if others:
        names = ", ".join(DEPARTMENT_NAMES[d] for d in others)
        lines.append(
            f"Scope: this question also involves {names}, whose specialists answer their part "
            f"separately. Address only the {profile.display_name} part; do not treat the other "
            "parts as missing evidence."
        )
    if len(state.get("sources") or []) > 1:
        lines.append(
            "Scope: a database analyst computes the figures for this question; answer only "
            "what the documents say (policies, definitions, rules)."
            if source == "documents"
            else "Scope: a document specialist covers policies, definitions and rules; compute "
            "only the figures from the database."
        )
    return "\n".join(lines)


def clamp_query(query: str, limit: int = MAX_QUERY_CHARS) -> str:
    """Search queries are bounded in code; models sometimes return long keyword lists."""
    query = " ".join(query.split())
    if len(query) <= limit:
        return query
    return query[:limit].rsplit(" ", 1)[0] or query[:limit]


def failed_result(
    department: Department, error_code: str, *, database: bool = False
) -> DepartmentResult:
    source = "database query" if database else "document search"
    answer = (
        f"The {DEPARTMENT_NAMES[department]} {source} stopped: the token budget for this "
        "question is used up."
        if error_code == BUDGET_EXCEEDED
        else f"The {DEPARTMENT_NAMES[department]} {source} is temporarily unavailable."
    )
    return DepartmentResult(
        department=department,
        status=AgentStatus.FAILED,
        source="database" if database else "documents",
        answer=answer,
        error_code=error_code,
    )


def _citation(ref: str, item: RetrievedChunk) -> Citation:
    chunk = item.chunk
    return Citation(
        ref=ref,
        chunk_id=chunk.chunk_id,
        document_id=chunk.document_id,
        title=chunk.title,
        section=chunk.section,
        department=chunk.department,
        source_url=chunk.source_url,
        synthetic=chunk.synthetic,
        snippet=chunk.content[:400],
    )


async def _screen(
    results: Sequence[RetrievedChunk],
    state: DepartmentAgentState,
    guards: GuardrailServices,
) -> tuple[list[RetrievedChunk], list[str]]:
    """Removes passages with injected instructions before any model sees them.

    Passages screened in an earlier attempt are not sent again. Without a verdict and with
    fail-closed Prompt Shields, ContentSafetyError fails this department's search.
    """
    withheld = set(state.get("withheld", []))
    screened = {c.chunk.chunk_id for c in state.get("chunks", [])}
    kept = [r for r in results if r.chunk.chunk_id not in withheld]
    fresh = [r for r in kept if r.chunk.chunk_id not in screened]
    # Section headings reach the prompt too and come from document content.
    flags = await screen_documents([f"{r.chunk.section}\n{r.chunk.content}" for r in fresh], guards)
    removed = [r.chunk.chunk_id for r, attack in zip(fresh, flags, strict=True) if attack]
    if removed:
        logger.warning(
            "Prompt Shields removed retrieved passages",
            extra={"chunk_ids": removed, "department": state["department"].value},
        )
    return [r for r in kept if r.chunk.chunk_id not in removed], removed


def _merge_chunks(
    existing: Sequence[RetrievedChunk], new: Sequence[RetrievedChunk]
) -> list[RetrievedChunk]:
    best: dict[str, RetrievedChunk] = {c.chunk.chunk_id: c for c in existing}
    for item in new:
        current = best.get(item.chunk.chunk_id)
        if current is None or _rank(item) > _rank(current):
            best[item.chunk.chunk_id] = item
    return sorted(best.values(), key=_rank, reverse=True)


def _rank(item: RetrievedChunk) -> float:
    return item.reranker_score if item.reranker_score is not None else item.score


def _top(chunks: Sequence[RetrievedChunk]) -> list[RetrievedChunk]:
    return list(chunks)[:_MAX_CONTEXT_CHUNKS]

"""Purchasing RAG agent."""

from app.agents.shared.prompts import DepartmentProfile
from app.agents.shared.rag_agent import DepartmentAgentGraph, build_department_agent
from app.security.permissions import Department

PROFILE = DepartmentProfile(
    department=Department.PURCHASING,
    display_name="Purchasing",
    scope=(
        "procurement processes, vendor and reseller agreements, consultants, anti-corruption "
        "rules, acquisition regulations and bicycle product safety requirements"
    ),
    guidance=(
        "Answer questions about procurement rules, supplier contracts and product requirements. "
        "Name the exact section or clause when the documents provide one."
    ),
)


def build_agent() -> DepartmentAgentGraph:
    return build_department_agent(PROFILE)

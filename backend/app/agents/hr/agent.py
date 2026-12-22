"""Human Resources RAG agent."""

from app.agents.shared.prompts import DepartmentProfile
from app.agents.shared.rag_agent import DepartmentAgentGraph, build_department_agent
from app.security.permissions import Department

PROFILE = DepartmentProfile(
    department=Department.HR,
    display_name="Human Resources",
    scope=(
        "employment policies, leave, compensation and incentives, promotions, relocation, "
        "talent assessment, anti-harassment, workplace safety and payroll taxes"
    ),
    guidance=(
        "Answer questions about employment policies and HR processes. Do not speculate about "
        "individual employees and do not give legal advice beyond what the documents state."
    ),
)


def build_agent() -> DepartmentAgentGraph:
    return build_department_agent(PROFILE)

"""Sales RAG agent."""

from app.agents.shared.prompts import DepartmentProfile
from app.agents.shared.rag_agent import DepartmentAgentGraph, build_department_agent
from app.security.permissions import Department

PROFILE = DepartmentProfile(
    department=Department.SALES,
    display_name="Sales",
    scope=(
        "sales processes, negotiations, qualification, territories, revenue and company "
        "financial reports such as 10-K and 10-Q filings"
    ),
    guidance=(
        "Answer questions about sales policies, sales processes and financial reports. Quote "
        "figures exactly as they appear in the documents, including their units and periods."
    ),
)


def build_agent() -> DepartmentAgentGraph:
    return build_department_agent(PROFILE)

"""Presentation adapters for the stable comparison schema."""
from typing import Dict, List
from common.schemas import ContractReport


def build_tabular_report(report: ContractReport) -> List[Dict[str, str]]:
    return [{"Clause": item.clause_type, "Status": item.verdict.value, "Risk": item.risk_level,
             "Retrieval score": "" if item.retrieval_score is None else f"{item.retrieval_score:.3f}",
             "Retrieval method": item.retrieval_mode,
             "Analysis method": item.analysis_method,
             "Explanation": item.explanation,
             "Playbook Position": item.playbook_text or "Not provided",
             "Citation": item.citation_text or "No text retrieved",
             "Source": item.source_reference or "Unavailable",
             "Citation Start": "" if not item.citation_offset else str(item.citation_offset[0]),
             "Citation End": "" if not item.citation_offset else str(item.citation_offset[1]),
             "Recommendation": item.recommendation or "Manual review"}
            for item in report.results]

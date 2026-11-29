import pytest
from common.schemas import ContractReport, ClauseResult, ClauseVerdict
from reporting.report_builder import build_tabular_report
from reporting.pdf_report import render_pdf_report
from io import BytesIO
import pdfplumber

def test_build_tabular_report():
    report = ContractReport(
        contract_id="test",
        results=[
            ClauseResult(
                clause_type="Governing Law",
                contract_id="test",
                verdict=ClauseVerdict.MATCH,
                explanation="Matches.",
                citation_text="Delaware.",
                citation_offset=(0, 10)
            )
        ]
    )
    
    rows = build_tabular_report(report)
    assert len(rows) == 1
    assert rows[0]["Clause"] == "Governing Law"
    assert rows[0]["Status"] == "MATCH"
    assert rows[0]["Explanation"] == "Matches."
    assert rows[0]["Citation"] == "Delaware."


def test_pdf_report_contains_all_findings_and_spans_multiple_pages():
    results = [
        ClauseResult(
            clause_type=f"Long clause {index}",
            contract_id="test",
            verdict=ClauseVerdict.DEVIATION,
            explanation="This evidence requires review. " * 35,
            citation_text="Retrieved contract language. " * 40,
            playbook_text="Approved position. " * 30,
            source_reference=f"contract.pdf, page {index}",
            recommendation="Compare the text with the approved position.",
            risk_level="HIGH",
        )
        for index in range(1, 10)
    ]
    report = ContractReport(contract_id="test", results=results, summary="Review all clauses.", overall_status="requires_review")
    pdf_bytes = render_pdf_report(report)
    with pdfplumber.open(BytesIO(pdf_bytes)) as pdf:
        assert len(pdf.pages) > 1
        extracted = "\n".join(page.extract_text() or "" for page in pdf.pages)
    assert "Long clause 1" in extracted
    assert "Long clause 9" in extracted
    assert "Approved position." in extracted


def test_review_required_report_shows_method_and_unassessed_risk():
    result = ClauseResult(
        clause_type="Data Processing", contract_id="test", verdict=ClauseVerdict.REVIEW_REQUIRED,
        explanation="The retrieved evidence is ambiguous.", risk_level="UNASSESSED",
        retrieval_mode="bm25", retrieval_score=0.42, analysis_method="rule_review_required",
    )
    report = ContractReport(contract_id="test", results=[result])
    row = build_tabular_report(report)[0]
    assert row["Status"] == "REVIEW_REQUIRED"
    assert row["Risk"] == "UNASSESSED"
    assert row["Retrieval method"] == "bm25"
    assert row["Retrieval score"] == "0.420"
    assert row["Analysis method"] == "rule_review_required"
    assert report.overall_risk == "UNASSESSED"


def test_unassessed_finding_is_not_hidden_by_a_low_risk_match():
    report = ContractReport(contract_id="test", results=[
        ClauseResult(clause_type="Governing Law", contract_id="test", verdict=ClauseVerdict.MATCH,
                     explanation="The evidence matches.", risk_level="LOW"),
        ClauseResult(clause_type="Liability", contract_id="test", verdict=ClauseVerdict.REVIEW_REQUIRED,
                     explanation="The evidence is incomplete.", risk_level="UNASSESSED"),
    ])
    assert report.overall_risk == "UNASSESSED"

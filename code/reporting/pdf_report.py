"""Generate a readable multi-page reviewer report using the comparison result object."""
from fpdf import FPDF
from common.schemas import ContractReport


def _write_block(pdf: FPDF, height: float, text: str) -> None:
    """Write a full-width block and reset x for the next block."""
    pdf.set_x(pdf.l_margin)
    safe_text = str(text).encode("latin-1", errors="replace").decode("latin-1")
    pdf.multi_cell(pdf.epw, height, safe_text, new_x="LMARGIN", new_y="NEXT")


def render_pdf_report(report: ContractReport) -> bytes:
    pdf = FPDF(format="A4")
    pdf.set_auto_page_break(auto=True, margin=16)
    pdf.add_page()
    pdf.set_font("helvetica", "B", 18)
    _write_block(pdf, 10, "Contract Playbook Comparison")
    pdf.set_font("helvetica", "", 10)
    _write_block(pdf, 6, f"Contract: {report.contract_id}\nPlaybook: {report.playbook_name or 'Provided playbook'}\nStatus: {(report.overall_status or 'review').replace('_', ' ').title()}\nOverall risk: {report.overall_risk}\nGenerated: {report.created_at or 'Not recorded'}")
    pdf.ln(2)
    pdf.set_font("helvetica", "B", 12)
    pdf.cell(0, 8, "Executive summary", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("helvetica", "", 10)
    _write_block(pdf, 6, report.summary or f"{len(report.results)} clause findings are included.")
    counts = {key: sum(item.verdict.value == key for item in report.results)
              for key in ("MATCH", "DEVIATION", "MISSING", "REVIEW_REQUIRED")}
    _write_block(pdf, 6, " | ".join(f"{key.title()}: {value}" for key, value in counts.items()))
    for index, item in enumerate(report.results, 1):
        pdf.ln(4)
        pdf.set_font("helvetica", "B", 12)
        _write_block(pdf, 7, f"{index}. {item.clause_type} - {item.verdict.value} ({item.risk_level} risk)")
        pdf.set_font("helvetica", "", 10)
        _write_block(pdf, 5.5, f"Finding: {item.explanation}")
        if item.citation_text:
            pdf.set_font("helvetica", "I", 9)
            _write_block(pdf, 5, f"Evidence: \"{item.citation_text}\"")
        pdf.set_font("helvetica", "", 9)
        if item.playbook_text:
            _write_block(pdf, 5, f"Playbook position: {item.playbook_text}")
        details = [f"Source: {item.source_reference or 'Unavailable'}"]
        if item.citation_offset:
            details.append(f"Character offsets: {item.citation_offset[0]}-{item.citation_offset[1]}")
        if item.recommendation:
            details.append(f"Suggested action: {item.recommendation}")
        score = f"{item.retrieval_score:.3f}" if item.retrieval_score is not None else "unavailable"
        details.append(f"Retrieval: {item.retrieval_mode} (score {score}); analysis: {item.analysis_method}")
        _write_block(pdf, 5, "\n".join(details))
        pdf.set_draw_color(210, 215, 222)
        pdf.line(10, pdf.get_y() + 2, 200, pdf.get_y() + 2)
    return bytes(pdf.output())


def write_pdf_report(report: ContractReport, output_path: str):
    with open(output_path, "wb") as target:
        target.write(render_pdf_report(report))

"""Streamlit workflow for uploading, comparing, reviewing, and exporting contracts."""
import csv
import io
import json
import tempfile
from pathlib import Path

import pandas as pd
import streamlit as st

from common.config import SYNTHETIC_DATA_DIR
from common.llm import ollama_status
from common.schemas import PlaybookClause
from comparison.pipeline import run_pipeline
from ingestion.pdf_parser import extract_text, extract_uploaded_text
from reporting.pdf_report import write_pdf_report
from reporting.report_builder import build_tabular_report

st.set_page_config(page_title="Contract Playbook Review", page_icon="📄", layout="wide")
st.title("Contract Playbook Comparison")
st.caption("Compare a contract with your approved positions. Decisions require source evidence; uncertain results stay marked for review.")


def parse_playbook(data: bytes, filename: str) -> list[PlaybookClause]:
    try:
        raw = json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Could not read {filename} as UTF-8 JSON: {exc}") from exc
    if isinstance(raw, dict):
        raw = raw.get("clauses", [])
    if not isinstance(raw, list) or not raw:
        raise ValueError("The playbook must be a non-empty JSON array or contain a 'clauses' array.")
    clauses = [PlaybookClause(**item) for item in raw]
    if len({clause.clause_type.casefold() for clause in clauses}) != len(clauses):
        raise ValueError("Each playbook clause_type must be unique.")
    return clauses


def csv_bytes(report) -> bytes:
    buffer = io.StringIO(newline="")
    rows = build_tabular_report(report)
    writer = csv.DictWriter(buffer, fieldnames=list(rows[0]) if rows else ["Clause", "Status", "Explanation", "Citation"])
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8-sig")


with st.sidebar:
    st.header("Documents")
    playbook_upload = st.file_uploader("Playbook positions (JSON)", type=["json"], key="playbook")
    contract_uploads = st.file_uploader(
        "Contract documents (PDF, TXT, or MD)",
        type=["pdf", "txt", "md"],
        accept_multiple_files=True,
        key="contracts",
    )
    st.divider()
    st.header("Comparison settings")
    ollama_ready, message = ollama_status()
    (st.success if ollama_ready else st.warning)(message)
    use_llm = st.checkbox("Analyze clauses with local Ollama", value=ollama_ready, disabled=not ollama_ready)
    use_local_embeddings = st.checkbox(
        "Use local semantic embeddings",
        value=True,
        help="Combines local embedding similarity with BM25 keyword search. If the embedding model cannot load, the report will identify BM25 fallback.",
    )
    if not use_llm:
        st.info("Rule mode only decides supported numeric or governing-law comparisons. Other clause types are explicitly marked for manual review.")

try:
    if playbook_upload:
        playbook = parse_playbook(playbook_upload.getvalue(), playbook_upload.name)
        playbook_name = playbook_upload.name
    else:
        bundled_path = Path(SYNTHETIC_DATA_DIR) / "playbook.json"
        playbook = [PlaybookClause(**item) for item in json.loads(bundled_path.read_text(encoding="utf-8"))]
        playbook_name = "Sample playbook"
except Exception as exc:
    st.error(f"Unable to load playbook: {exc}")
    st.stop()

if contract_uploads:
    contract_names = [item.name for item in contract_uploads]
    upload_choices = {f"{index + 1}. {item.name}": item for index, item in enumerate(contract_uploads)}
    selected_contract_name = st.selectbox("Choose a contract", list(upload_choices))
    selected_upload = upload_choices[selected_contract_name]
    try:
        upload_bytes = selected_upload.getvalue()
        if len(upload_bytes) > 50 * 1024 * 1024:
            raise ValueError("Each contract must be 50 MB or smaller.")
        contract_text = extract_uploaded_text(selected_upload.name, upload_bytes)
    except Exception as exc:
        st.error(f"Unable to process contract: {exc}")
        st.stop()
    contract_id = Path(selected_upload.name).stem
else:
    contracts_dir = Path(SYNTHETIC_DATA_DIR) / "contracts"
    sample_names = sorted(path.name for path in contracts_dir.glob("*.txt"))
    if not sample_names:
        st.error("No contract was uploaded and no bundled sample contracts are available.")
        st.stop()
    selected_name = st.selectbox("Or try a sample contract", sample_names)
    selected_path = contracts_dir / selected_name
    try:
        contract_text = extract_text(str(selected_path))
    except Exception as exc:
        st.error(f"Unable to read sample contract: {exc}")
        st.stop()
    contract_id = selected_path.stem

st.info(f"Ready to compare **{contract_id}** against **{playbook_name}** ({len(playbook)} playbook positions).")
if st.button("Run comparison", type="primary", use_container_width=True):
    st.session_state.pop("comparison_report", None)
    st.session_state.pop("comparison_source", None)
    try:
        with st.spinner("Extracting relevant clauses and comparing the evidence…"):
            report = run_pipeline(contract_text, contract_id, playbook, use_llm=use_llm,
                                  playbook_name=playbook_name,
                                  use_local_embeddings=use_local_embeddings)
            if hasattr(report, "playbook_name"):
                report.playbook_name = playbook_name
        st.session_state["comparison_report"] = report
        st.session_state["comparison_source"] = (contract_id, playbook_name)
    except Exception as exc:
        st.error(f"Comparison could not be completed: {exc}")

report = st.session_state.get("comparison_report")
if report and st.session_state.get("comparison_source") == (contract_id, playbook_name):
    st.divider()
    st.subheader("Review summary")
    summary = getattr(report, "summary", None) or "Review each clause finding and its source evidence below."
    st.write(summary)
    results = getattr(report, "results", [])
    retrieval_modes = {getattr(item, "retrieval_mode", "unknown") for item in results}
    if retrieval_modes == {"hybrid"}:
        st.success("Hybrid retrieval was active: local semantic embeddings combined with BM25 keyword search.")
    elif "bm25" in retrieval_modes:
        st.warning("This comparison used BM25 keyword retrieval only. Check the Streamlit terminal for why semantic embeddings could not load.")
    counts = {status: sum(item.verdict.value == status for item in results)
              for status in ("MATCH", "DEVIATION", "MISSING", "REVIEW_REQUIRED")}
    cols = st.columns(5)
    cols[0].metric("Overall status", (getattr(report, "overall_status", None) or "Review").replace("_", " ").title())
    cols[1].metric("Matches", counts["MATCH"])
    cols[2].metric("Deviations", counts["DEVIATION"])
    cols[3].metric("Not located", counts["MISSING"])
    cols[4].metric("Manual review required", counts["REVIEW_REQUIRED"])

    st.subheader("Clause findings")
    rows = build_tabular_report(report)
    if rows:
        table_rows = [
            {**row,
             "Risk": getattr(item, "risk_level", "Review"),
             "Retrieval method": getattr(item, "retrieval_mode", "unknown"),
             "Source": getattr(item, "source_reference", None) or "Unavailable",
             "Recommendation": getattr(item, "recommendation", None) or "Manual review as needed"}
            for row, item in zip(rows, results)
        ]
        st.dataframe(pd.DataFrame(table_rows), use_container_width=True, hide_index=True)
        for item in results:
            with st.expander(f"{item.clause_type} · {item.verdict.value} · {getattr(item, 'risk_level', 'Review')} risk"):
                st.write(item.explanation)
                score = f"{item.retrieval_score:.3f}" if item.retrieval_score is not None else "unavailable"
                st.caption(f"Retrieval: {item.retrieval_mode} · Analysis method: {item.analysis_method} · Score: {score}")
                if getattr(item, "playbook_text", None):
                    st.markdown("**Approved playbook position**")
                    st.code(item.playbook_text, language=None)
                if getattr(item, "citation_text", None):
                    st.markdown("**Contract evidence**")
                    st.code(item.citation_text, language=None)
                st.caption(f"Source: {getattr(item, 'source_reference', None) or 'Reference unavailable'}")
                if getattr(item, "recommendation", None):
                    st.markdown(f"**Suggested action:** {item.recommendation}")
    else:
        st.warning("The comparison returned no findings.")

    col_csv, col_pdf = st.columns(2)
    with col_csv:
        st.download_button("Download CSV", csv_bytes(report), file_name=f"{report.contract_id}_comparison.csv", mime="text/csv", use_container_width=True)
    with col_pdf:
        try:
            with tempfile.TemporaryDirectory() as temp_dir:
                pdf_path = Path(temp_dir) / "comparison.pdf"
                write_pdf_report(report, str(pdf_path))
                pdf_data = pdf_path.read_bytes()
            st.download_button("Download PDF report", pdf_data, file_name=f"{report.contract_id}_comparison.pdf", mime="application/pdf", type="primary", use_container_width=True)
        except Exception as exc:
            st.error(f"PDF generation failed: {exc}")

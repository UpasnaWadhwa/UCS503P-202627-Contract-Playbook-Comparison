import pytest
from common.schemas import ClauseVerdict, Chunk
from comparison.rule_fallback import compare_fallback
from common.schemas import PlaybookClause
from comparison.pipeline import run_pipeline
from common import llm
from common.llm import LLMUnavailableError
from comparison.llm_comparison import compare_llm
from comparison.llm_comparison import ClauseAnalysis

def test_rule_fallback_governing_law():
    chunk = "This agreement shall be governed by the laws of the State of Delaware."
    standard = "This agreement shall be governed by the laws of the State of Delaware."
    verdict, expl = compare_fallback("Governing Law", standard, chunk)
    assert verdict == ClauseVerdict.MATCH
    
    chunk_dev = "This agreement shall be governed by the laws of California."
    verdict_dev, expl_dev = compare_fallback("Governing Law", standard, chunk_dev)
    assert verdict_dev == ClauseVerdict.DEVIATION

def test_rule_fallback_termination():
    chunk = "Either party may terminate this agreement upon 30 days prior written notice."
    standard = "Either party may terminate this agreement upon 30 days prior written notice."
    verdict, expl = compare_fallback("Termination Notice", standard, chunk)
    assert verdict == ClauseVerdict.MATCH
    
    chunk_dev = "Either party may terminate this agreement upon 90 days prior written notice."
    verdict_dev, expl_dev = compare_fallback("Termination Notice", standard, chunk_dev)
    assert verdict_dev == ClauseVerdict.DEVIATION


def test_rule_fallback_uses_supplied_standard_not_hardcoded_defaults():
    standard = "Either party may terminate this agreement upon 90 days prior written notice."
    evidence = "Termination: 90 days prior written notice. Other notice is due in 30 days."
    verdict, explanation = compare_fallback("Termination Notice", standard, evidence)
    assert verdict == ClauseVerdict.MATCH
    assert "90 days" in explanation


def test_rule_fallback_reports_uncertainty_without_inventing_position():
    verdict, explanation = compare_fallback("Data Processing", "Use reasonable safeguards.", "Security terms are discussed.")
    assert verdict == ClauseVerdict.REVIEW_REQUIRED
    assert "manual" in explanation.lower()


def test_rule_fallback_never_uses_token_overlap_as_a_general_clause_decision():
    verdict, _ = compare_fallback(
        "Data Processing", "Use strong safeguards for personal data.",
        "The processor shall use strong safeguards for personal data.",
    )
    assert verdict == ClauseVerdict.REVIEW_REQUIRED


def test_pipeline_returns_exact_clause_citation_offsets():
    text = ("Termination: Either party may terminate this agreement with 30 days prior written notice. "
            "Liability: total liability is limited to fees paid in the prior 12 months.")
    clause = PlaybookClause(
        clause_type="Termination Notice",
        query_text="terminate with prior written notice",
        standard_position="Either party may terminate with 30 days prior written notice.",
    )
    report = run_pipeline(text, "upload.txt", [clause])
    result = report.results[0]
    assert result.citation_text == "Termination: Either party may terminate this agreement with 30 days prior written notice."
    assert text[slice(*result.citation_offset)] == result.citation_text


def test_pipeline_uses_page_of_cited_excerpt():
    text = "[Page 1]\nIntroduction.\n\n[Page 2]\nTermination: Either party may terminate with 30 days prior written notice."
    clause = PlaybookClause(
        clause_type="Termination Notice",
        query_text="terminate with prior written notice",
        standard_position="Either party may terminate with 30 days prior written notice.",
    )
    result = run_pipeline(text, "contract.pdf", [clause]).results[0]
    assert result.source_reference == "contract.pdf, page 2"


def test_pipeline_marks_unrelated_retrieval_as_missing(monkeypatch):
    import ingestion.embedding_index as embedding_index
    monkeypatch.setattr(embedding_index, "USE_LOCAL_EMBEDDINGS", "false")
    clause = PlaybookClause(
        clause_type="Termination Notice",
        query_text="terminate with prior written notice",
        standard_position="Either party may terminate with 30 days prior written notice.",
    )
    report = run_pipeline("This agreement automatically renews for one year terms.", "upload.txt", [clause])
    assert report.results[0].verdict == ClauseVerdict.MISSING
    assert report.results[0].citation_text is None


def test_local_llm_client_rejects_remote_hosts(monkeypatch):
    monkeypatch.setattr(llm, "OLLAMA_BASE_URL", "https://example.com")
    with pytest.raises(LLMUnavailableError, match="loopback"):
        llm.generate_json("private contract text")


def test_llm_structured_response_is_validated(monkeypatch):
    import comparison.llm_comparison as llm_comparison
    monkeypatch.setattr(llm_comparison, "generate_json", lambda _prompt, **_kwargs: {"verdict": "NOT_A_STATUS", "explanation": "x"})
    with pytest.raises(ValueError):
        compare_llm("Termination", "30 days", [Chunk(
            chunk_id="x", contract_id="c", text="30 days", start_offset=0, end_offset=7
        )])


def test_llm_requires_verifiable_exact_evidence_quote(monkeypatch):
    import comparison.llm_comparison as llm_comparison
    chunk = Chunk(chunk_id="x", contract_id="c", text="Notice is 30 days.", start_offset=0, end_offset=18)
    monkeypatch.setattr(llm_comparison, "generate_json", lambda _prompt, **_kwargs: {
        "verdict": "MATCH", "explanation": "The notice period matches.", "evidence_quote": "It is 30 days."
    })
    with pytest.raises(ValueError, match="does not exactly match"):
        compare_llm("Termination Notice", "30 days", [chunk])


def test_llm_passes_all_retrieved_chunks_to_analysis(monkeypatch):
    import comparison.llm_comparison as llm_comparison
    chunks = [
        Chunk(chunk_id="a", contract_id="c", text="Section A says thirty days.", start_offset=0, end_offset=27),
        Chunk(chunk_id="b", contract_id="c", text="Section B limits termination.", start_offset=28, end_offset=57),
    ]
    prompts = []
    monkeypatch.setattr(llm_comparison, "generate_json", lambda prompt, **_kwargs: (
        prompts.append(prompt) or {"verdict": "MATCH", "explanation": "It matches.",
                                   "evidence_quote": "Section A says thirty days."}
    ))
    analysis = compare_llm("Termination", "Thirty days", chunks)
    assert analysis.verdict == ClauseVerdict.MATCH
    assert "Section B limits termination." in prompts[0]


def test_pipeline_uses_model_quote_and_verifies_source_offsets(monkeypatch):
    import comparison.pipeline as pipeline
    from comparison.llm_comparison import ClauseAnalysis
    text = "Termination: Either party may terminate with 30 days written notice."
    clause = PlaybookClause(
        clause_type="Termination Notice", query_text="terminate written notice",
        standard_position="Either party may terminate with 30 days written notice.",
    )
    monkeypatch.setattr(pipeline, "compare_llm", lambda *_args: ClauseAnalysis(
        verdict=ClauseVerdict.MATCH,
        explanation="The cited text provides the required notice period.",
        evidence_quote="Either party may terminate with 30 days written notice.",
    ))
    result = pipeline.run_pipeline(text, "contract.txt", [clause], use_llm=True).results[0]
    assert result.verdict == ClauseVerdict.MATCH
    assert text[slice(*result.citation_offset)] == result.citation_text
    assert result.analysis_method == "ollama"


def test_pipeline_does_not_mark_unknown_rule_clause_as_aligned():
    clause = PlaybookClause(
        clause_type="Data Processing", query_text="personal data processing safeguards",
        standard_position="Use appropriate safeguards for personal data.",
    )
    result = run_pipeline(
        "The processor protects personal data using its security program.", "contract.txt", [clause]
    ).results[0]
    assert result.verdict in (ClauseVerdict.REVIEW_REQUIRED, ClauseVerdict.MISSING)
    assert result.verdict != ClauseVerdict.MATCH


def test_pipeline_uses_explicit_rule_fallback_when_local_llm_fails(monkeypatch):
    import comparison.pipeline as pipeline
    clause = PlaybookClause(
        clause_type="Termination Notice",
        query_text="terminate with prior written notice",
        standard_position="Either party may terminate with 30 days prior written notice.",
    )
    monkeypatch.setattr(pipeline, "compare_llm", lambda *_args: (_ for _ in ()).throw(RuntimeError("offline")))
    report = pipeline.run_pipeline(
        "Termination: Either party may terminate with 30 days prior written notice.",
        "contract.txt", [clause], use_llm=True,
    )
    assert report.results[0].verdict == ClauseVerdict.MATCH
    assert "Local Ollama analysis failed" in report.results[0].explanation
    assert report.results[0].analysis_method == "rule_fallback_after_ollama_error"


@pytest.mark.parametrize("clause_type,query,standard,evidence,expected", [
    ("Liability Cap", "total liability fees paid",
     "Total liability shall not exceed total fees paid in the 12 months preceding the claim.",
     "Total liability shall not exceed total fees paid in the 12 months preceding the claim.", ClauseVerdict.MATCH),
    ("Termination Notice", "terminate prior written notice", "Either party may terminate with 30 days prior written notice.",
     "Either party may terminate with 60 days prior written notice.", ClauseVerdict.DEVIATION),
    ("Liability Cap", "total liability cap fees", "Total liability is capped at fees paid in the 12 months before a claim.",
     "Total liability shall be limited to $10,000.", ClauseVerdict.DEVIATION),
    ("Governing Law", "governed laws jurisdiction", "This agreement is governed by the laws of Delaware.",
     "This agreement is governed by the laws of New York.", ClauseVerdict.DEVIATION),
    ("Auto-Renewal", "automatically renew one-year notice", "This agreement automatically renews for one-year terms unless either party gives 60 days written notice not to renew.",
     "This agreement automatically renews for one-year terms unless either party gives 30 days written notice not to renew.", ClauseVerdict.DEVIATION),
    ("Auto-Renewal", "automatic renewal terms", "This agreement shall automatically renew for successive one-year terms unless either party provides 60 days written notice of intent not to renew.",
     "This agreement will not automatically renew.", ClauseVerdict.DEVIATION),
])
def test_pipeline_resolves_supported_results_when_ollama_is_uncertain(
    monkeypatch, clause_type, query, standard, evidence, expected
):
    import ingestion.embedding_index as embedding_index
    import comparison.pipeline as pipeline
    monkeypatch.setattr(embedding_index, "USE_LOCAL_EMBEDDINGS", "false")
    monkeypatch.setattr(pipeline, "compare_llm", lambda *_args: ClauseAnalysis(
        verdict=ClauseVerdict.REVIEW_REQUIRED,
        explanation="The model could not confidently compare this clause.",
    ))
    clause = PlaybookClause(clause_type=clause_type, query_text=query, standard_position=standard)
    text = f"Services Agreement.\n\n{evidence}"
    result = pipeline.run_pipeline(text, "short-contract", [clause], use_llm=True).results[0]
    assert result.verdict == expected
    assert result.analysis_method == "rule_verified_after_ollama"
    assert result.citation_text == evidence
    assert text[slice(*result.citation_offset)] == evidence

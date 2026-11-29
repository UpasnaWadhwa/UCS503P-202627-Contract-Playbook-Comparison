"""End-to-end adapter: document text -> retrieval -> auditable comparison report."""
from datetime import datetime, timezone
import re
from typing import List

from common.schemas import ContractReport, PlaybookClause, ClauseResult, ClauseVerdict
from common.config import SIMILARITY_THRESHOLD
from comparison.rule_fallback import compare_fallback, select_clause_evidence
from comparison.llm_comparison import compare_llm


def _first_clause_evidence(clause_type: str, candidates):
    for chunk in candidates:
        excerpt = select_clause_evidence(clause_type, chunk.text)
        if excerpt:
            return chunk, excerpt
    return None, None


def _resolve_with_explicit_rules(clause: PlaybookClause, candidates):
    """Apply exact-text and narrow, auditable checks for supported clause conflicts."""
    evidence_chunk, excerpt = _first_clause_evidence(clause.clause_type, candidates)
    if not evidence_chunk or not excerpt:
        return None
    normalize = lambda value: re.sub(r"\s+", " ", value.strip()).casefold().rstrip(" .;")
    if normalize(excerpt) == normalize(clause.standard_position):
        return (ClauseVerdict.MATCH,
                "The cited contract sentence states the approved playbook position exactly.",
                evidence_chunk, excerpt)

    kind = clause.clause_type.casefold()
    supported = any(term in kind for term in ("termination", "terminate", "renew", "governing", "jurisdiction", "liability", "liable"))
    if not supported:
        return None
    verdict, explanation = compare_fallback(clause.clause_type, clause.standard_position, excerpt)
    if verdict == ClauseVerdict.DEVIATION:
        return verdict, explanation, evidence_chunk, excerpt
    return None


def run_pipeline(contract_text: str, contract_id: str, playbook: List[PlaybookClause], use_llm: bool = False,
                 playbook_name: str | None = None,
                 use_local_embeddings: bool | None = None) -> ContractReport:
    if not contract_text or not contract_text.strip():
        raise ValueError("The contract contains no readable text.")
    if not playbook:
        raise ValueError("The playbook must contain at least one clause position.")
    clause_names = [clause.clause_type.casefold().strip() for clause in playbook]
    if any(not name for name in clause_names) or len(set(clause_names)) != len(clause_names):
        raise ValueError("Playbook clause types must be non-empty and unique.")

    from ingestion.retrieval import retrieve_all_clauses

    retrieval_results = retrieve_all_clauses(contract_text, contract_id, playbook, source_name=contract_id,
                                             use_local_embeddings=use_local_embeddings)
    if len(retrieval_results) != len(playbook):
        raise RuntimeError("Retrieval returned an incomplete result set for the playbook.")

    results: list[ClauseResult] = []
    for clause, retrieved in zip(playbook, retrieval_results):
        candidates = retrieved.candidates
        retrieval_score = max(0.0, min(1.0, retrieved.top_score))
        if not candidates or retrieved.top_score < SIMILARITY_THRESHOLD:
            results.append(ClauseResult(
                clause_type=clause.clause_type,
                contract_id=contract_id,
                verdict=ClauseVerdict.MISSING,
                explanation=("No sufficiently relevant text was retrieved. This means the clause was not located, "
                             "not that the complete contract was proven to omit it; verify manually."),
                playbook_text=clause.standard_position,
                risk_level="HIGH",
                recommendation="Search the full contract for alternate wording before concluding this clause is absent.",
                retrieval_score=retrieval_score,
                retrieval_mode=retrieved.retrieval_mode,
                analysis_method="retrieval_only",
            ))
            continue

        best = candidates[0]
        evidence_text: str | None = None
        method: str
        if use_llm:
            try:
                analysis = compare_llm(clause.clause_type, clause.standard_position, candidates)
                verdict = analysis.verdict
                explanation = analysis.explanation
                method = "ollama" if verdict != ClauseVerdict.REVIEW_REQUIRED else "ollama_review_required"
                if analysis.evidence_quote:
                    quoted_chunk = next((chunk for chunk in candidates if analysis.evidence_quote in chunk.text), None)
                    if quoted_chunk is None:
                        verdict = ClauseVerdict.REVIEW_REQUIRED
                        explanation = "The model's quotation could not be verified against retrieved source text; manual review is required."
                        method = "ollama_unverified"
                    else:
                        best = quoted_chunk
                        evidence_text = analysis.evidence_quote
                if verdict == ClauseVerdict.REVIEW_REQUIRED and not evidence_text:
                    evidence_text = best.text
                resolved = _resolve_with_explicit_rules(clause, candidates)
                if resolved:
                    verdict, explanation, best, evidence_text = resolved
                    method = "rule_verified_after_ollama"
            except Exception as exc:
                evidence_chunk, fallback_excerpt = _first_clause_evidence(clause.clause_type, candidates)
                best = evidence_chunk or best
                evidence_text = fallback_excerpt or best.text
                verdict, explanation = compare_fallback(clause.clause_type, clause.standard_position, evidence_text)
                explanation += f" Local Ollama analysis failed ({exc}); this result uses the limited rule fallback."
                method = "rule_fallback_after_ollama_error"
        else:
            evidence_chunk, fallback_excerpt = _first_clause_evidence(clause.clause_type, candidates)
            if fallback_excerpt:
                evidence_text = fallback_excerpt
                best = evidence_chunk
                verdict, explanation = compare_fallback(clause.clause_type, clause.standard_position, evidence_text)
                method = "rule_fallback" if verdict != ClauseVerdict.REVIEW_REQUIRED else "rule_review_required"
            else:
                evidence_text = best.text
                verdict = ClauseVerdict.REVIEW_REQUIRED
                explanation = "Retrieved context could not be reduced to a verifiable clause excerpt; manual review is required."
                method = "rule_review_required"

        if not evidence_text or evidence_text not in best.text:
            evidence_text = best.text
            verdict = ClauseVerdict.REVIEW_REQUIRED
            explanation = "The comparison did not produce a verifiable source quotation; manual review is required."
            method = "unverified_evidence"

        excerpt_start = best.text.find(evidence_text)
        citation_offset = (best.start_offset + excerpt_start, best.start_offset + excerpt_start + len(evidence_text))
        prior_text = best.text[:excerpt_start]
        page_markers = list(re.finditer(r"\[Page\s+(\d+)\]", prior_text, re.IGNORECASE))
        page_number = int(page_markers[-1].group(1)) if page_markers else best.page_number
        heading_pattern = r"(?im)^\s*(?:section\s+)?\d+(?:\.\d+)*[.)]?\s+[^\n]{2,100}$"
        all_headings = list(re.finditer(heading_pattern, best.text))
        prior_headings = list(re.finditer(heading_pattern, prior_text))
        section = prior_headings[-1].group(0).strip() if prior_headings else (best.section if not all_headings else None)
        source = best.source_name or contract_id
        location = source
        if page_number:
            location += f", page {page_number}"
        if section:
            location += f", {section}"

        if verdict == ClauseVerdict.MATCH:
            risk = "LOW"
            recommendation = "No action suggested by this comparison; reviewer confirmation is still recommended."
        elif verdict == ClauseVerdict.MISSING:
            risk = "HIGH"
            recommendation = "Search the complete contract and confirm whether the clause is absent."
        elif verdict == ClauseVerdict.REVIEW_REQUIRED:
            risk = "UNASSESSED"
            recommendation = "Review the cited contract text against the playbook position."
        else:
            risk = clause.risk_level.upper()
            if risk == "LOW":
                risk = "MEDIUM"
            recommendation = "Review and negotiate this clause against the approved playbook position."

        results.append(ClauseResult(
            clause_type=clause.clause_type,
            contract_id=contract_id,
            verdict=verdict,
            explanation=explanation,
            citation_text=evidence_text,
            playbook_text=clause.standard_position,
            citation_offset=citation_offset,
            source_reference=location,
            recommendation=recommendation,
            risk_level=risk,
            retrieval_score=retrieval_score,
            retrieval_mode=retrieved.retrieval_mode,
            analysis_method=method,
        ))

    deviations = sum(r.verdict == ClauseVerdict.DEVIATION for r in results)
    missing = sum(r.verdict == ClauseVerdict.MISSING for r in results)
    matches = sum(r.verdict == ClauseVerdict.MATCH for r in results)
    review = sum(r.verdict == ClauseVerdict.REVIEW_REQUIRED for r in results)
    status = "requires_review" if deviations or missing or review else "aligned"
    summary = (
        f"{matches} match(es), {deviations} deviation(s), {missing} clause(s) not located, "
        f"and {review} finding(s) requiring manual review across {len(results)} playbook positions."
    )
    return ContractReport(
        contract_id=contract_id,
        playbook_name=playbook_name,
        results=results,
        summary=summary,
        overall_status=status,
        created_at=datetime.now(timezone.utc).isoformat(),
    )

"""Conservative, playbook-driven comparison used when local inference is off."""
import re
from typing import Tuple

from common.schemas import ClauseVerdict

_STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in", "is", "it",
    "of", "on", "or", "shall", "the", "this", "to", "under", "upon", "with", "will",
}
_QUANTITIES = re.compile(
    r"\b(\d+(?:\.\d+)?|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"
    r"(?:\s+|-)?\s*(days?|months?|years?|weeks?|percent|%)(?=\W|$)", re.I,
)
_NUMBER_WORDS = {
    "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6",
    "seven": "7", "eight": "8", "nine": "9", "ten": "10", "eleven": "11", "twelve": "12",
}
_FEE_BASIS = re.compile(r"\b(?:fees?|charges|amounts?|payments?|revenue)\b.{0,50}\b(?:paid|payable|received|earned)\b", re.I)
_FIXED_CURRENCY = re.compile(r"(?:[$€£]\s?\d[\d,]*(?:\.\d+)?|\b\d[\d,]*(?:\.\d+)?\s*(?:USD|US dollars?|dollars?|EUR|euros?|GBP|pounds?)\b)", re.I)
_RENEWAL_DENIAL = re.compile(r"\b(?:will|shall|does|do)\s+not\s+(?:automatically\s+)?renew\b|\bno\s+automatic(?:ally)?\s+renew(?:al)?\b", re.I)


def _quantities(text: str) -> set[tuple[str, str]]:
    found = set()
    for amount, unit in _QUANTITIES.findall(text.lower()):
        value = _NUMBER_WORDS.get(amount, amount)
        normalized_unit = unit.rstrip("s")
        found.add((value, normalized_unit))
    return found


def _format_quantity(value: str, unit: str) -> str:
    suffix = "" if value == "1" or unit == "%" else "s"
    return f"{value} {unit}{suffix}"


def _jurisdiction(text: str) -> str | None:
    match = re.search(r"\blaws?\s+of\s+(?:the\s+)?([^.;,\n]+)", text, re.I)
    if not match:
        return None
    value = re.sub(r"\s+", " ", match.group(1)).strip().lower()
    value = re.split(r"\b(?:and|without|excluding)\b", value)[0].strip()
    return value.rstrip(" .") or None


def _content_words(text: str) -> set[str]:
    return {word for word in re.findall(r"[a-z0-9]+", text.lower()) if word not in _STOP_WORDS}


def _clause_evidence(clause_type: str, text: str) -> str:
    key = clause_type.lower()
    if "termination" in key or "terminate" in key:
        keywords = {"terminate", "termination", "terminated"}
    elif "liability" in key or "liable" in key:
        keywords = {"liability", "liable", "liabilities"}
    elif "renew" in key:
        keywords = {"renew", "renewal", "renews", "renewed", "nonrenewal"}
    elif "governing" in key or "jurisdiction" in key:
        keywords = {"governing", "governed", "law", "laws", "jurisdiction"}
    else:
        keywords = _content_words(clause_type)
    sentences = re.split(r"(?<=[.!?])\s+|\n+", text)
    scored = [(len(keywords & _content_words(sentence)), sentence.strip()) for sentence in sentences]
    best = max(scored, default=(0, ""), key=lambda item: item[0])
    return best[1] if best[0] else ""


def select_clause_evidence(clause_type: str, text: str) -> str | None:
    """Return the best clause-specific sentence suitable for a source citation."""
    return _clause_evidence(clause_type, text) or None


def compare_fallback(clause_type: str, standard_position: str, chunk_text: str) -> Tuple[ClauseVerdict, str]:
    """Apply narrow explicit rules; unsupported clause types require human review."""
    if not standard_position.strip() or not chunk_text.strip():
        return ClauseVerdict.REVIEW_REQUIRED, "Insufficient playbook or contract text for reliable comparison; manual review is required."

    evidence = select_clause_evidence(clause_type, chunk_text)
    if not evidence:
        return ClauseVerdict.REVIEW_REQUIRED, "The retrieved text did not yield a verifiable clause excerpt; manual review is required."

    if ("liability" in clause_type.lower() or "liable" in clause_type.lower()) and _FEE_BASIS.search(standard_position):
        if _FIXED_CURRENCY.search(evidence) and not _FEE_BASIS.search(evidence):
            return ClauseVerdict.DEVIATION, (
                "The contract states a fixed monetary liability cap, while the playbook defines a fee-based cap."
            )

    if "renew" in clause_type.lower() and re.search(r"\b(?:automatically|auto)\s+renew", standard_position, re.I):
        if _RENEWAL_DENIAL.search(evidence):
            return ClauseVerdict.DEVIATION, (
                "The contract expressly says it will not automatically renew, while the playbook requires automatic renewal."
            )

    standard_quantities = _quantities(standard_position)
    evidence_quantities = _quantities(evidence)
    if standard_quantities:
        if standard_quantities == evidence_quantities:
            return ClauseVerdict.MATCH, f"The retrieved text states {', '.join(_format_quantity(n, u) for n, u in sorted(evidence_quantities))}, matching the playbook position."
        if evidence_quantities:
            expected = ", ".join(_format_quantity(n, u) for n, u in sorted(standard_quantities))
            observed = ", ".join(_format_quantity(n, u) for n, u in sorted(evidence_quantities))
            return ClauseVerdict.DEVIATION, f"The retrieved text states {observed}; the playbook specifies {expected}."
        return ClauseVerdict.REVIEW_REQUIRED, "The retrieved text does not provide a comparable quantity; manual review is required."

    if "governing law" in clause_type.lower() or "jurisdiction" in clause_type.lower():
        expected, observed = _jurisdiction(standard_position), _jurisdiction(evidence)
        if expected and observed and expected == observed:
            return ClauseVerdict.MATCH, f"The governing-law text names {observed}, matching the playbook position."
        if expected and observed:
            return ClauseVerdict.DEVIATION, f"The governing-law text names {observed}; the playbook specifies {expected}."

    return ClauseVerdict.REVIEW_REQUIRED, (
        f"No deterministic comparison rule is configured for '{clause_type}'. "
        "Use the local language model or review the cited text manually."
    )

"""Measure labelled synthetic outcomes and retrieval quality on official CUAD splits."""
import argparse
import json
from pathlib import Path
from collections import defaultdict

from common.config import RETRIEVAL_TOP_K, SIMILARITY_THRESHOLD
from common.schemas import PlaybookClause
from comparison.pipeline import run_pipeline
from ingestion.cuad_dataset import CUAD_CATEGORIES, category_counts, load_cuad_dataset
from ingestion.loaders import load_synthetic_dataset
from ingestion.retrieval import retrieve_all_clauses


def evaluate() -> dict[str, float]:
    contracts, playbook, ground_truth = load_synthetic_dataset()
    total = correct = labelled_spans = retrieval_hits = 0
    reciprocal_rank_sum = 0.0
    confident = 0
    per_category = defaultdict(lambda: {"labelled": 0, "hits": 0, "rr": 0.0})

    for contract_id, text in contracts.items():
        retrieved = retrieve_all_clauses(text, contract_id, playbook)
        report = run_pipeline(text, contract_id, playbook, use_llm=False)
        retrieval_by_type = {item.clause_type: item for item in retrieved}
        findings_by_type = {item.clause_type: item for item in report.results}
        for clause in playbook:
            clause_type = clause.clause_type
            expected = ground_truth.get(contract_id, {}).get(clause_type, {})
            finding = findings_by_type.get(clause_type)
            if finding is not None:
                total += 1
                correct += finding.verdict.value == expected.get("verdict")
            retrieval = retrieval_by_type.get(clause_type)
            if retrieval and retrieval.top_score >= SIMILARITY_THRESHOLD:
                confident += 1
            span = expected.get("text_span")
            if not span:
                continue
            labelled_spans += 1
            category = per_category[clause_type]
            category["labelled"] += 1
            rank = next((index for index, chunk in enumerate(retrieval.candidates, 1)
                         if span.casefold() in chunk.text.casefold()), None) if retrieval else None
            if rank:
                retrieval_hits += 1
                category["hits"] += 1
                reciprocal_rank_sum += 1 / rank
                category["rr"] += 1 / rank

    metrics = {
        "classification_accuracy": correct / total if total else 0.0,
        "recall_at_k": retrieval_hits / labelled_spans if labelled_spans else 0.0,
        "mrr_at_k": reciprocal_rank_sum / labelled_spans if labelled_spans else 0.0,
        "retrieval_coverage": confident / total if total else 0.0,
    }
    print(f"Evaluated {len(contracts)} synthetic contracts; retrieval k={RETRIEVAL_TOP_K}.")
    print(f"Classification agreement: {correct}/{total} ({metrics['classification_accuracy']:.2%})")
    print(f"Recall@{RETRIEVAL_TOP_K}: {retrieval_hits}/{labelled_spans} labelled spans ({metrics['recall_at_k']:.2%})")
    print(f"MRR@{RETRIEVAL_TOP_K}: {metrics['mrr_at_k']:.3f}")
    print(f"Retrieval coverage above threshold: {confident}/{total} ({metrics['retrieval_coverage']:.2%})")
    print("Per-clause retrieval:")
    for clause_type, values in sorted(per_category.items()):
        recall = values["hits"] / values["labelled"] if values["labelled"] else 0.0
        mrr = values["rr"] / values["labelled"] if values["labelled"] else 0.0
        print(f"  {clause_type}: Recall@{RETRIEVAL_TOP_K}={recall:.2%}, MRR@{RETRIEVAL_TOP_K}={mrr:.3f} ({values['labelled']} labelled)")
    print("Note: These metrics describe only the bundled synthetic fixtures, not CUAD or real contracts.")
    return metrics


def _fully_retrieved(span_start: int, span_end: int, chunks) -> bool:
    """Return true only when the retrieved chunk union covers the complete gold span."""
    intervals = sorted((max(span_start, chunk.start_offset), min(span_end, chunk.end_offset))
                       for chunk in chunks if chunk.end_offset > span_start and chunk.start_offset < span_end)
    cursor = span_start
    for start, end in intervals:
        if start > cursor:
            return False
        cursor = max(cursor, end)
        if cursor >= span_end:
            return True
    return cursor >= span_end


def _rank_for_span(span, ranked_chunks) -> int | None:
    """Find first rank at which cumulative retrieved context covers the gold span."""
    for rank in range(1, len(ranked_chunks) + 1):
        if _fully_retrieved(span.start, span.end, ranked_chunks[:rank]):
            return rank
    return None


def evaluate_cuad(
    *,
    split: str = "test",
    categories: tuple[str, ...] = CUAD_CATEGORIES,
    top_k: int = RETRIEVAL_TOP_K,
    mode: str = "hybrid",
    data_dir: str | Path | None = None,
) -> dict:
    """Run retrieval Recall@k/MRR on the held-out CUAD contract split.

    The official training split is used only to report category support. The
    official test split is never sampled or used to tune categories/positions.
    """
    if split != "test":
        raise ValueError("Benchmark evaluation is restricted to the official test split")
    if top_k < 1:
        raise ValueError("top_k must be at least 1")
    unknown = set(categories).difference(CUAD_CATEGORIES)
    if not categories or unknown:
        raise ValueError(f"Select one or more supported CUAD categories; unknown: {sorted(unknown)}")

    train = load_cuad_dataset("train", data_dir=data_dir, categories=categories)
    train_counts = category_counts(train)
    missing = [name for name in categories if train_counts.get(name, 0) == 0]
    if missing:
        raise ValueError(f"Selected CUAD categories have no positive training labels: {missing}")
    contracts = load_cuad_dataset("test", data_dir=data_dir, categories=categories)
    query_playbook = [PlaybookClause(clause_type=name, query_text=name, standard_position="") for name in categories]
    metrics = {name: {"positive_contracts": 0, "gold_spans": 0, "hits_at_k": 0,
                      "reciprocal_rank_sum": 0.0} for name in categories}

    for contract in contracts:
        retrievals = retrieve_all_clauses(contract.text, contract.contract_id, query_playbook,
                                          top_k=top_k, source_name=contract.title, mode=mode)
        by_category = {item.clause_type: item for item in retrievals}
        for category in categories:
            spans = contract.spans_by_category.get(category, [])
            if not spans:
                continue
            bucket = metrics[category]
            bucket["positive_contracts"] += 1
            ranked = by_category[category].candidates[:top_k]
            for span in spans:
                bucket["gold_spans"] += 1
                rank = _rank_for_span(span, ranked)
                if rank is not None:
                    bucket["hits_at_k"] += 1
                    bucket["reciprocal_rank_sum"] += 1.0 / rank

    per_category = {}
    span_total = hit_total = 0
    reciprocal_total = 0.0
    for category, values in metrics.items():
        total = values["gold_spans"]
        hits = values["hits_at_k"]
        rr_sum = values["reciprocal_rank_sum"]
        per_category[category] = {
            "train_positive_spans": train_counts.get(category, 0),
            "test_positive_contracts": values["positive_contracts"],
            "test_gold_spans": total,
            f"recall_at_{top_k}": hits / total if total else None,
            f"mrr_at_{top_k}": rr_sum / total if total else None,
        }
        span_total += total
        hit_total += hits
        reciprocal_total += rr_sum
    return {
        "dataset": "Contract Understanding Atticus Dataset (CUAD) v1",
        "dataset_split": "official test split; official training split used only for category support counts",
        "retrieval_mode": mode,
        "top_k": top_k,
        "test_contracts": len(contracts),
        "categories": list(categories),
        "test_gold_spans": span_total,
        "recall_at_k": hit_total / span_total if span_total else None,
        "mrr_at_k": reciprocal_total / span_total if span_total else None,
        "per_category": per_category,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate Contract Playbook retrieval.")
    parser.add_argument("--dataset", choices=("synthetic", "cuad"), default="synthetic")
    parser.add_argument("--split", choices=("test",), default="test")
    parser.add_argument("--mode", choices=("hybrid", "semantic", "bm25"), default="hybrid")
    parser.add_argument("--top-k", type=int, default=RETRIEVAL_TOP_K)
    parser.add_argument("--categories", nargs="+", choices=CUAD_CATEGORIES, default=list(CUAD_CATEGORIES))
    parser.add_argument("--data-dir", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()
    if args.dataset == "synthetic":
        result = evaluate()
    else:
        result = evaluate_cuad(split=args.split, categories=tuple(args.categories), top_k=args.top_k,
                               mode=args.mode, data_dir=args.data_dir)
        print(json.dumps(result, indent=2))
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(f"Metrics written to {args.output}")


if __name__ == "__main__":
    main()

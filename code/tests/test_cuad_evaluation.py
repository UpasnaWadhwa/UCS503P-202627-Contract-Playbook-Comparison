import json

import pytest

from comparison import evaluation
from common.schemas import Chunk, RetrievalResult


def _write_split(path, answer_text="Delaware law"):
    context = f"Governing law is {answer_text}. Some unrelated terms follow."
    answer_start = context.index(answer_text)
    path.write_text(json.dumps({"data": [{"title": "Contract-A.pdf", "paragraphs": [{
        "context": context,
        "qas": [{"question": "Governing Law", "is_impossible": False,
                 "answers": [{"text": answer_text, "answer_start": answer_start}]}],
    }]}]}), encoding="utf-8")


def test_cuad_metrics_use_training_counts_and_test_spans_only(tmp_path, monkeypatch):
    _write_split(tmp_path / "train_separate_questions.json")
    _write_split(tmp_path / "test.json")

    def retrieval(text, contract_id, playbook, **kwargs):
        span_start = text.index("Delaware law")
        chunk = Chunk(chunk_id="test-hit", contract_id=contract_id, text="Delaware law",
                      start_offset=span_start, end_offset=span_start + len("Delaware law"))
        return [RetrievalResult(clause_type="Governing Law", contract_id=contract_id,
                                candidates=[chunk], scores=[0.9], top_score=0.9)]

    monkeypatch.setattr(evaluation, "retrieve_all_clauses", retrieval)
    result = evaluation.evaluate_cuad(categories=("Governing Law",), data_dir=tmp_path, top_k=1)

    assert result["test_contracts"] == 1
    assert result["test_gold_spans"] == 1
    assert result["recall_at_k"] == 1.0
    assert result["mrr_at_k"] == 1.0
    assert result["per_category"]["Governing Law"]["train_positive_spans"] == 1


def test_cuad_benchmark_refuses_train_split(tmp_path):
    with pytest.raises(ValueError, match="official test split"):
        evaluation.evaluate_cuad(split="train", data_dir=tmp_path)


def test_span_recall_can_be_covered_by_adjacent_chunks():
    span_start, span_end = 10, 20
    chunks = [
        Chunk(chunk_id="a", contract_id="c", text="first", start_offset=8, end_offset=15),
        Chunk(chunk_id="b", contract_id="c", text="second", start_offset=15, end_offset=22),
    ]
    assert evaluation._fully_retrieved(span_start, span_end, chunks)
    assert not evaluation._fully_retrieved(span_start, span_end, chunks[:1])

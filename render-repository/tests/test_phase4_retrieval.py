"""Phase 4 tests: Deterministic hybrid retrieval, metadata filters, zero-match, and latency."""

from __future__ import annotations

import pytest

from src.app.retriever import NOT_AVAILABLE_MSG, PlacementRetriever


@pytest.fixture(scope="module")
def retriever() -> PlacementRetriever:
    return PlacementRetriever()


def test_top_cse_company_2024_25(retriever: PlacementRetriever) -> None:
    res = retriever.retrieve("Which company hired the most CSE students in 2024-25?", top_k=5)
    assert res.matched is True
    assert len(res.hits) > 0
    assert res.hits[0].metadata["department"] == "CSE"
    assert res.hits[0].metadata["academic_year"] == "2024-25"
    assert res.latency_ms < 1000


def test_ece_four_year_trend_and_ec_alias(retriever: PlacementRetriever) -> None:
    res = retriever.retrieve("How did ECE placements change over four years?", top_k=5)
    assert res.matched is True
    assert any(h.metadata["fact_type"] == "branch_trend" and h.metadata["department"] == "ECE" for h in res.hits)

    res_alias = retriever.retrieve("How many EC students were placed in 2023-24?", top_k=5)
    assert res_alias.matched is True
    assert res_alias.hits[0].metadata["department"] == "ECE"
    assert res_alias.hits[0].metadata["academic_year"] == "2023-24"


def test_compare_cse_and_ece_four_years(retriever: PlacementRetriever) -> None:
    res = retriever.retrieve("Compare CSE and ECE placements across all four years.", top_k=5)
    assert res.matched is True
    depts_returned = {h.metadata["department"] for h in res.hits}
    assert "CSE" in depts_returned and "ECE" in depts_returned


def test_unknown_company_and_unavailable_metrics_return_not_available(
    retriever: PlacementRetriever,
) -> None:
    for q in (
        "How many students did Google hire?",
        "What was the highest salary package in 2024-25?",
        "What was the placement percentage in 2024-25?",
        "Show me the names and USNs of placed students.",
        "Tell me about placements in 2019-20.",
    ):
        res = retriever.retrieve(q, top_k=5)
        assert res.matched is False, q
        assert res.hits == [], q
        assert res.message == NOT_AVAILABLE_MSG, q

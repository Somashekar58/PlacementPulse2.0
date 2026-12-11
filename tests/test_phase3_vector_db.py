"""Phase 3 tests: FastEmbed ONNX embeddings and persistent ChromaDB in data/chroma/."""

from __future__ import annotations

import json

from src.app.config import settings
from src.ingest.build_index import (
    COLLECTION_NAME,
    get_chroma_client,
    get_embedding_model,
)


def test_chroma_persisted_and_count_matches_chunks() -> None:
    chunks = json.loads(
        (settings.processed_dir / "chunks.json").read_text(encoding="utf-8")
    )
    assert settings.chroma_dir.is_dir()
    assert any(settings.chroma_dir.iterdir())

    # Open a fresh PersistentClient to verify persistence without re-embedding
    client = get_chroma_client()
    collection = client.get_collection(name=COLLECTION_NAME)
    assert collection.count() == len(chunks)


def test_semantic_search_and_metadata_filters() -> None:
    embedder = get_embedding_model()
    client = get_chroma_client()
    collection = client.get_collection(name=COLLECTION_NAME)

    # 1. Filtered search: ECE in 2023-24
    q_vec = next(embedder.embed(["ECE placements 2023-24"])).tolist()
    res = collection.query(
        query_embeddings=[q_vec],
        n_results=5,
        where={"$and": [{"academic_year": "2023-24"}, {"department": "ECE"}]},
    )
    docs = res["documents"][0]
    assert len(docs) > 0
    assert any("ECE" in d and "2023-24" in d for d in docs)

    # 2. Metadata filter by company
    res_comp = collection.get(where={"company": "Tech Mahindra"})
    assert len(res_comp["ids"]) >= 1
    assert all(m["company"] == "Tech Mahindra" for m in res_comp["metadatas"])

    # 3. Four-year trend query
    q_trend = next(embedder.embed(["How did ECE placements change over four years?"])).tolist()
    res_trend = collection.query(
        query_embeddings=[q_trend],
        n_results=3,
        where={"$and": [{"fact_type": "branch_trend"}, {"department": "ECE"}]},
    )
    assert len(res_trend["documents"][0]) == 1
    assert "Four-year placement trend for ECE" in res_trend["documents"][0][0]

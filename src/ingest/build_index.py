"""Phase 3: Embed atomic fact chunks with FastEmbed (ONNX CPU) and persist in ChromaDB."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

import chromadb
from chromadb.config import Settings as ChromaSettings
from fastembed import TextEmbedding

from src.app.config import settings

COLLECTION_NAME = "placement_pulse_facts"


def _dir_size_mb(path: Path) -> float:
    """Compute total disk size in MB for a directory."""
    if not path.exists():
        return 0.0
    total_bytes = sum(p.stat().st_size for p in path.rglob("*") if p.is_file())
    return round(total_bytes / (1024 * 1024), 3)


def get_chroma_client(chroma_dir: Path | None = None) -> chromadb.PersistentClient:
    """Create a local persistent ChromaDB client with telemetry disabled."""
    target = chroma_dir or settings.chroma_dir
    target.mkdir(parents=True, exist_ok=True)
    return chromadb.PersistentClient(
        path=str(target),
        settings=ChromaSettings(anonymized_telemetry=False),
    )


def get_embedding_model(
    model_name: str | None = None, cache_dir: Path | None = None
) -> TextEmbedding:
    """Load FastEmbed ONNX model on CPU with local cache."""
    m_name = model_name or settings.embedding_model
    c_dir = cache_dir or settings.model_cache_dir
    c_dir.mkdir(parents=True, exist_ok=True)
    return TextEmbedding(
        model_name=m_name,
        cache_dir=str(c_dir),
        threads=1,
        providers=["CPUExecutionProvider"],
    )


def build_vector_index(
    processed_dir: Path | None = None,
    chroma_dir: Path | None = None,
    rebuild: bool = True,
    batch_size: int = 64,
) -> dict[str, Any]:
    """Embed all chunks from chunks.json and store them in persistent ChromaDB."""
    proc_path = processed_dir or settings.processed_dir
    chr_path = chroma_dir or settings.chroma_dir
    chunks_path = proc_path / "chunks.json"

    if not chunks_path.is_file():
        raise FileNotFoundError(
            f"Chunks file not found at {chunks_path}. Run Phase 2 chunk_data.py first."
        )

    chunks = json.loads(chunks_path.read_text(encoding="utf-8"))
    if not chunks:
        raise ValueError("chunks.json is empty.")

    t0 = time.perf_counter()
    embedder = get_embedding_model()

    documents = [c["document"] for c in chunks]
    ids = [c["chunk_id"] for c in chunks]
    metadatas = [c["metadata"] for c in chunks]

    embeddings = [
        vec.tolist() for vec in embedder.embed(documents, batch_size=batch_size)
    ]
    embed_dim = len(embeddings[0]) if embeddings else 0

    client = get_chroma_client(chr_path)
    if rebuild:
        existing = [c.name for c in client.list_collections()]
        if COLLECTION_NAME in existing:
            client.delete_collection(name=COLLECTION_NAME)

    collection = client.get_or_create_collection(
        name=COLLECTION_NAME,
        metadata={"hnsw:space": "cosine"},
    )

    for start in range(0, len(ids), batch_size):
        end = start + batch_size
        collection.upsert(
            ids=ids[start:end],
            embeddings=embeddings[start:end],
            documents=documents[start:end],
            metadatas=metadatas[start:end],
        )

    build_seconds = round(time.perf_counter() - t0, 3)

    # Warm sample query latency check
    q_start = time.perf_counter()
    q_vec = next(embedder.embed(["ECE placements 2023-24"])).tolist()
    sample_res = collection.query(
        query_embeddings=[q_vec],
        n_results=3,
        where={"$and": [{"academic_year": "2023-24"}, {"department": "ECE"}]},
    )
    query_ms = round((time.perf_counter() - q_start) * 1000, 2)

    report = {
        "collection_name": COLLECTION_NAME,
        "embedding_model": settings.embedding_model,
        "embedding_dimension": embed_dim,
        "chroma_dir": str(chr_path),
        "total_indexed": collection.count(),
        "build_seconds": build_seconds,
        "chroma_disk_mb": _dir_size_mb(chr_path),
        "sample_query_ms": query_ms,
        "sample_top_doc": (
            sample_res["documents"][0][0]
            if sample_res.get("documents") and sample_res["documents"][0]
            else ""
        ),
    }

    (proc_path / "index_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return report


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build persistent ChromaDB index for PlacementPulse."
    )
    parser.add_argument(
        "--no-rebuild",
        action="store_true",
        help="Upsert into existing collection without deleting it first.",
    )
    args = parser.parse_args()
    report = build_vector_index(rebuild=not args.no_rebuild)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()

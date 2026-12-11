"""Phase 4: Deterministic hybrid retrieval over ChromaDB (zero LLM, free ONNX CPU)."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from rank_bm25 import BM25Okapi

from src.app.config import settings
from src.ingest.build_index import (
    COLLECTION_NAME,
    get_chroma_client,
    get_embedding_model,
)

NOT_AVAILABLE_MSG = "Not available in the placement data"

DEPARTMENT_ALIASES: list[tuple[str, str]] = [
    (r"\bcomputer\s+science(?:\s+and\s+engineering)?\b", "CSE"),
    (r"\bcomp\s*sci\b", "CSE"),
    (r"\bcse\b", "CSE"),
    (r"\belectronics\s+and\s+communication(?:\s+engineering)?\b", "ECE"),
    (r"\belectronics\b", "ECE"),
    (r"\bece\b", "ECE"),
    (r"\bec\b", "ECE"),
    (r"\binformation\s+science(?:\s+and\s+engineering)?\b", "ISE"),
    (r"\binfo\s+science\b", "ISE"),
    (r"\bise\b", "ISE"),
    (r"\bmechanical(?:\s+engineering)?\b", "Mechanical"),
    (r"\bmech\b", "Mechanical"),
    (r"\bcivil(?:\s+engineering)?\b", "CIVIL"),
    (r"\bartificial\s+intelligence\b", "AI"),
    (r"\bcse[-\s]?ai\b", "AI"),
    (r"\bai\b", "AI"),
    (r"\bdata\s+science\b", "DS"),
    (r"\bcsds\b", "DS"),
    (r"\bds\b", "DS"),
    (r"\bcsbs\b", "CSBS"),
    (r"\bmba\b", "MBA"),
    (r"\bmca\b", "MCA"),
    (r"\bbca\b", "BCA"),
]

UNAVAILABLE_METRIC_PATTERNS: list[tuple[str, str]] = [
    (r"\b(placement\s+percentage|percentage|percent|%)\b", "Placement percentage is not in the dataset."),
    (r"\b(salary|ctc|package|lpa|compensation|pay|stipend)\b", "Salary/CTC data is not in the dataset."),
    (r"\b(usns?|emails?|phones?|mobile|student\s+names?|names?\s+(?:and\s+usns?\s+)?of\s+placed)\b", "Student PII is excluded."),
    (r"\b(another\s+college|other\s+college|vtu|nie|sjce|pes|rvce|bms)\b", "External college data is not in the dataset."),
]

YEAR_STOPWORDS = {"2022-23", "2023-24", "2024-25", "2025-26"}


@dataclass(frozen=True)
class ParsedQuery:
    """Structured entities and intent extracted deterministically from a user question."""

    raw_query: str
    years: list[str] = field(default_factory=list)
    departments: list[str] = field(default_factory=list)
    companies: list[str] = field(default_factory=list)
    fact_types: list[str] = field(default_factory=list)
    is_trend_or_compare: bool = False
    is_ranking: bool = False
    unavailable_reason: str | None = None
    unknown_entity_reason: str | None = None


@dataclass(frozen=True)
class RetrievedFact:
    """Single retrieved fact chunk with similarity score and metadata."""

    chunk_id: str
    document: str
    score: float
    distance: float
    metadata: dict[str, Any]


@dataclass(frozen=True)
class RetrievalResult:
    """Result returned by PlacementRetriever.retrieve()."""

    query: str
    matched: bool
    hits: list[RetrievedFact]
    parsed: ParsedQuery
    message: str
    latency_ms: float


def matching_retrieved_facts(retrieval: RetrievalResult) -> list[RetrievedFact]:
    """Return retrieved facts whose types match the parsed query intent."""
    fact_types = set(retrieval.parsed.fact_types)
    if not fact_types:
        return []
    return [
        hit
        for hit in retrieval.hits
        if hit.metadata.get("fact_type") in fact_types
    ]


def _extract_years(q_lower: str) -> tuple[list[str], str | None]:
    """Extract canonical academic years or flag out-of-range years."""
    found: list[str] = []
    # Match full or short forms: 2024-25, 2024–25, 2024/25, 24-25
    for m in re.finditer(r"\b(?:20)?(2[2-5])\s*[-–/]\s*(2[3-6])\b", q_lower):
        y1, y2 = int(m.group(1)), int(m.group(2))
        if y2 == y1 + 1:
            canon = f"20{y1}-{y2}"
            if canon in YEAR_STOPWORDS and canon not in found:
                found.append(canon)

    if not found and re.search(r"\b(last\s+year|latest\s+year|recent\s+year)\b", q_lower):
        found.append("2025-26")

    # Flag explicit out-of-range years (e.g., 2019-20, 2020-21, 2021-22, 2026-27)
    for m in re.finditer(r"\b(20\d{2})\s*[-–/]\s*(\d{2})\b", q_lower):
        yr_str = f"{m.group(1)}-{m.group(2)}"
        if yr_str not in YEAR_STOPWORDS:
            return [], f"Academic year {yr_str} is outside 2022-23 to 2025-26."

    return found, None


def _extract_departments(q_lower: str) -> list[str]:
    """Extract canonical department codes in order of appearance."""
    depts: list[str] = []
    for pattern, code in DEPARTMENT_ALIASES:
        if re.search(pattern, q_lower) and code not in depts:
            depts.append(code)
    return depts


def _extract_companies(q_lower: str, known_companies: list[str]) -> tuple[list[str], str | None]:
    """Match known companies (longest-first) or detect explicit unknown company mentions."""
    matched: list[str] = []
    # Sort longest first so 'TCS Digital' matches before 'TCS'
    for comp in sorted(known_companies, key=len, reverse=True):
        c_low = comp.lower()
        # Use word-boundary match for short names, substring for longer names
        if len(c_low) <= 4:
            if re.search(rf"\b{re.escape(c_low)}\b", q_lower):
                matched.append(comp)
        else:
            if re.search(rf"\b{re.escape(c_low)}\b", q_lower):
                matched.append(comp)

    if matched:
        # Remove shorter company if a more specific one containing it already matched
        filtered: list[str] = []
        for comp in matched:
            if not any(comp != other and comp.lower() in other.lower() for other in matched):
                filtered.append(comp)
        return filtered, None

    # Check if user explicitly asked about an unknown company via common phrasing
    unknown_patterns = [
        r"\b(?:did|does|has|have)\s+([A-Z][A-Za-z0-9&.\- ]{1,30}?)\s+(?:hire|recruit|visit|provide|offer)",
        r"\b(?:statistics|stats|placements?|offers?|students?)\s+(?:for|by|from|at)\s+([A-Z][A-Za-z0-9&.\- ]{2,30})\b",
    ]
    ignore_words = {
        "mit", "mysore", "cse", "ece", "ise", "civil", "mechanical", "mba", "mca",
        "bca", "ai", "ds", "csbs", "company", "companies", "a", "particular",
        "which", "what", "how", "the", "all", "four", "years",
    }
    return [], None


class PlacementRetriever:
    """Deterministic hybrid retriever over PlacementPulse ChromaDB facts."""

    def __init__(
        self,
        processed_dir: Path | None = None,
        chroma_dir: Path | None = None,
        min_similarity: float = 0.40,
    ) -> None:
        self.processed_dir = processed_dir or settings.processed_dir
        self.chroma_dir = chroma_dir or settings.chroma_dir
        self.min_similarity = min_similarity

        self.embedder = get_embedding_model()
        self.client = get_chroma_client(self.chroma_dir)
        self.collection = self.client.get_collection(name=COLLECTION_NAME)

        # Build keyword index from the complete persisted corpus once at startup.
        corpus = self.collection.get(include=["documents", "metadatas"])
        self.bm25_ids = corpus.get("ids", [])
        self.bm25_documents = corpus.get("documents", [])
        self.bm25_metadatas = corpus.get("metadatas", [])
        self.bm25 = BM25Okapi([re.findall(r"[A-Za-z0-9]+", (doc or "").lower()) for doc in self.bm25_documents])

        chunks_path = self.processed_dir / "chunks.json"
        chunks = json.loads(chunks_path.read_text(encoding="utf-8"))
        self.known_companies = sorted(
            {
                c["metadata"]["company"]
                for c in chunks
                if c["metadata"]["company"] != "ALL"
            }
        )

    def parse_query(self, query: str) -> ParsedQuery:
        """Deterministically parse years, departments, companies, and fact_type intent."""
        q_clean = re.sub(r"\s+", " ", query).strip()
        q_lower = q_clean.lower()

        # 1. Check unavailable metrics / PII / external colleges
        for pattern, reason in UNAVAILABLE_METRIC_PATTERNS:
            if re.search(pattern, q_lower):
                return ParsedQuery(raw_query=q_clean, unavailable_reason=reason)

        # 2. Extract years, departments, companies
        years, bad_year_reason = _extract_years(q_lower)
        if bad_year_reason:
            return ParsedQuery(raw_query=q_clean, unknown_entity_reason=bad_year_reason)

        departments = _extract_departments(q_lower)
        companies, _ = _extract_companies(q_lower, self.known_companies)

        # Detect explicit unknown company when no known company/dept/year-only stats match
        # e.g., "How many students did Google hire?" or "stats for Microsoft"
        if not companies:
            for pat in (
                r"\b(?:did|does)\s+([A-Z][A-Za-z0-9&.\-]+(?:\s+[A-Z][A-Za-z0-9&.\-]+)?)\s+(?:hire|recruit|offer)",
                r"\b(?:for|by|at)\s+(?:company\s+)?([A-Z][A-Za-z0-9&.\-]+(?:\s+[A-Z][A-Za-z0-9&.\-]+)?)\b",
            ):
                m = re.search(pat, q_clean)
                if m:
                    candidate = m.group(1).strip()
                    cand_low = candidate.lower()
                    if cand_low not in {
                        "mit", "mysore", "cse", "ece", "ise", "civil", "mechanical",
                        "mba", "mca", "bca", "ai", "ds", "csbs", "ec", "a",
                    } and not any(c.lower() == cand_low for c in self.known_companies):
                        return ParsedQuery(
                            raw_query=q_clean,
                            years=years,
                            departments=departments,
                            unknown_entity_reason=f"Company '{candidate}' is not in the dataset.",
                        )

        is_trend_or_compare = bool(
            re.search(
                r"\b(four\s+years|4\s+years|all\s+(?:four\s+)?years|over\s+time|trend|change|compare|comparison|across\s+years)\b",
                q_lower,
            )
        )
        is_ranking = bool(
            re.search(r"\b(most|highest|top|lowest|least|maximum|minimum|best)\b", q_lower)
        )
        is_meta = bool(
            re.search(
                r"\b(difference\s+between|offers\s+and\s+placed|unique\s+placed)\b",
                q_lower,
            )
        )

        # 3. Route to target fact_types
        fact_types: list[str] = []
        if is_meta:
            fact_types = ["dataset_meta"]
        elif companies:
            if departments and years:
                fact_types = ["company_branch_year"]
            elif years:
                fact_types = ["company_year", "company_branch_year"]
            else:
                fact_types = ["company_overall", "company_year"]
        elif departments:
            if is_trend_or_compare and not years:
                fact_types = ["branch_trend", "branch_overall"]
            elif years:
                fact_types = ["branch_year", "company_branch_year"]
            else:
                fact_types = ["branch_overall", "branch_trend"]
        elif years:
            if is_ranking:
                fact_types = ["top_recruiters", "year_summary"]
            else:
                fact_types = ["year_summary", "top_recruiters"]
        else:
            if is_ranking or is_trend_or_compare:
                fact_types = ["overall_summary", "top_recruiters", "year_summary"]

        return ParsedQuery(
            raw_query=q_clean,
            years=years,
            departments=departments,
            companies=companies,
            fact_types=fact_types,
            is_trend_or_compare=is_trend_or_compare,
            is_ranking=is_ranking,
        )

    def _build_where(
        self,
        parsed: ParsedQuery,
        use_fact_types: bool = True,
    ) -> dict[str, Any] | None:
        """Construct a ChromaDB where filter from parsed entities."""
        clauses: list[dict[str, Any]] = []

        if parsed.years and not parsed.is_trend_or_compare:
            if len(parsed.years) == 1:
                clauses.append({"academic_year": {"$eq": parsed.years[0]}})
            else:
                clauses.append({"academic_year": {"$in": parsed.years}})

        if parsed.departments:
            if len(parsed.departments) == 1:
                clauses.append({"department": {"$eq": parsed.departments[0]}})
            else:
                clauses.append({"department": {"$in": parsed.departments}})

        if parsed.companies:
            if len(parsed.companies) == 1:
                clauses.append({"company": {"$eq": parsed.companies[0]}})
            else:
                clauses.append({"company": {"$in": parsed.companies}})

        if use_fact_types and parsed.fact_types:
            if len(parsed.fact_types) == 1:
                clauses.append({"fact_type": {"$eq": parsed.fact_types[0]}})
            else:
                clauses.append({"fact_type": {"$in": parsed.fact_types}})

        if not clauses:
            return None
        if len(clauses) == 1:
            return clauses[0]
        return {"$and": clauses}

    def retrieve(self, query: str, top_k: int = 5) -> RetrievalResult:
        """Retrieve up to top_k grounded facts or return 'Not available in the placement data'."""
        t0 = time.perf_counter()
        parsed = self.parse_query(query)

        if not parsed.raw_query or parsed.unavailable_reason or parsed.unknown_entity_reason:
            return RetrievalResult(
                query=query,
                matched=False,
                hits=[],
                parsed=parsed,
                message=NOT_AVAILABLE_MSG,
                latency_ms=round((time.perf_counter() - t0) * 1000, 2),
            )

        q_vec = next(self.embedder.embed([parsed.raw_query])).tolist()
        where_filter = self._build_where(parsed, use_fact_types=True)

        raw_res = self.collection.query(
            query_embeddings=[q_vec],
            n_results=top_k,
            where=where_filter,
        )

        # If strict fact_type filter returned 0 rows, relax only fact_type (keep entity filters!)
        if not raw_res.get("ids") or not raw_res["ids"][0]:
            relaxed_where = self._build_where(parsed, use_fact_types=False)
            if relaxed_where != where_filter:
                raw_res = self.collection.query(
                    query_embeddings=[q_vec],
                    n_results=top_k,
                    where=relaxed_where,
                )

        # Metadata-constrained BM25 search complements dense search for acronyms.
        tokens = re.findall(r"[A-Za-z0-9]+", parsed.raw_query.lower())
        bm25_scores = self.bm25.get_scores(tokens) if tokens else []
        dense_hits: dict[str, tuple[int, RetrievedFact]] = {}
        ids = raw_res.get("ids", [[]])[0]
        docs = raw_res.get("documents", [[]])[0]
        dists = raw_res.get("distances", [[]])[0]
        metas = raw_res.get("metadatas", [[]])[0]
        for rank, (cid, doc, dist, meta) in enumerate(zip(ids, docs, dists, metas), 1):
            sim = round(1.0 - float(dist), 4)
            if sim >= self.min_similarity:
                dense_hits[cid] = (rank, RetrievedFact(cid, doc, sim, round(float(dist), 4), meta))

        # BM25 top candidates are checked against the same metadata filter via Chroma.
        bm25_order = sorted(range(len(bm25_scores)), key=lambda i: bm25_scores[i], reverse=True)
        bm25_candidates = []
        for idx in bm25_order:
            meta = self.bm25_metadatas[idx] or {}
            if bm25_scores[idx] <= 0:
                break
            if parsed.years and not parsed.is_trend_or_compare and meta.get("academic_year") not in parsed.years:
                continue
            if parsed.departments and meta.get("department") not in parsed.departments:
                continue
            if parsed.companies and meta.get("company") not in parsed.companies:
                continue
            if parsed.fact_types and meta.get("fact_type") not in parsed.fact_types:
                continue
            bm25_candidates.append(idx)
            if len(bm25_candidates) >= top_k * 5:
                break
        candidate_hits: dict[str, RetrievedFact] = {cid: item[1] for cid, item in dense_hits.items()}
        for idx in bm25_candidates:
            cid = self.bm25_ids[idx]
            candidate_hits[cid] = RetrievedFact(cid, self.bm25_documents[idx], 0.0, 1.0, self.bm25_metadatas[idx] or {})
        dense_rank = {cid: value[0] for cid, value in dense_hits.items()}
        bm_rank = {self.bm25_ids[i]: rank for rank, i in enumerate(bm25_candidates, 1)}
        fused = sorted(
            candidate_hits,
            key=lambda cid: (1 / (60 + dense_rank[cid]) if cid in dense_rank else 0)
            + (1 / (60 + bm_rank[cid]) if cid in bm_rank else 0),
            reverse=True,
        )
        hits = [candidate_hits[cid] for cid in fused[:top_k]]

        latency_ms = round((time.perf_counter() - t0) * 1000, 2)
        if not hits:
            return RetrievalResult(
                query=query,
                matched=False,
                hits=[],
                parsed=parsed,
                message=NOT_AVAILABLE_MSG,
                latency_ms=latency_ms,
            )

        return RetrievalResult(
            query=query,
            matched=True,
            hits=hits,
            parsed=parsed,
            message="OK",
            latency_ms=latency_ms,
        )


if __name__ == "__main__":
    retriever = PlacementRetriever()
    sample_questions = [
        "Which company hired the most CSE students in 2024-25?",
        "How did ECE placements change over four years?",
        "How many students did Tech Mahindra recruit?",
    ]
    for q in sample_questions:
        res = retriever.retrieve(q, top_k=5)
        print(
            f"\nQ: {q} | matched={res.matched} | latency={res.latency_ms}ms | msg={res.message}"
        )
        for rank, hit in enumerate(res.hits, start=1):
            print(
                f"  #{rank} score={hit.score:.4f} id={hit.chunk_id} "
                f"type={hit.metadata.get('fact_type')} | {hit.document}"
            )

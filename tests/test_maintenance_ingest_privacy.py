"""Maintenance safeguards: privacy, Excel-derived analytics, and exact acronym retrieval."""

from __future__ import annotations

import json
import re
from collections import defaultdict

import openpyxl
import pytest

from src.app.admin_ingest import resolve_active_paths
from src.app.config import settings
from src.app.retriever import PlacementRetriever
from src.ingest.build_index import get_chroma_client
from src.ingest.chunk_data import classify_retention_cohort
from src.ingest.clean_data import (
    _find_header_index,
    anonymize_student,
    deduplicate_companies_fuzzy,
    extract_academic_year,
    normalize_company,
    normalize_department,
)
from rank_bm25 import BM25Okapi


def _source_student_names(workbook_dir) -> set[str]:
    names: set[str] = set()
    for path in workbook_dir.glob("Placements-Summary-*.xlsx"):
        workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            for sheet in workbook.worksheets:
                rows = list(sheet.iter_rows(values_only=True))
                header_idx = _find_header_index(rows)
                headers = [" ".join(str(value or "").split()).lower() for value in rows[header_idx]]
                name_idx = headers.index("student name")
                for row in rows[header_idx + 1 :]:
                    name = " ".join(str(row[name_idx] or "").split()).strip()
                    if len(name) >= 5 and len(name.split()) >= 2:
                        names.add(name.casefold())
        finally:
            workbook.close()
    return names


def test_student_names_do_not_leak_into_generated_assets_or_chroma() -> None:
    _, workbook_dir, processed_dir, chroma_dir = resolve_active_paths()
    names = _source_student_names(workbook_dir)
    generated_text = []
    for path in processed_dir.rglob("*.json"):
        generated_text.append(path.read_text(encoding="utf-8"))
    facts_path = processed_dir / "facts.jsonl"
    if facts_path.is_file():
        generated_text.append(facts_path.read_text(encoding="utf-8"))

    client = get_chroma_client(chroma_dir)
    collection = client.get_collection(name="placement_pulse_facts")
    stored = collection.get(include=["documents", "metadatas"])
    generated_text.extend(stored.get("documents") or [])
    generated_text.extend(json.dumps(meta, ensure_ascii=False) for meta in stored.get("metadatas") or [])
    corpus = "\n".join(generated_text).casefold()
    leaked = [name for name in names if name in corpus]
    assert leaked == []


def _ground_truth_from_workbooks(workbook_dir):
    records = []
    for path in sorted(workbook_dir.glob("Placements-Summary-*.xlsx")):
        year = extract_academic_year(path.name)
        workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            for sheet in workbook.worksheets:
                rows = list(sheet.iter_rows(values_only=True))
                header_idx = _find_header_index(rows)
                headers = [" ".join(str(value or "").split()).lower() for value in rows[header_idx]]
                name_idx, dept_idx, company_idx = (
                    headers.index("student name"),
                    headers.index("department"),
                    headers.index("company name"),
                )
                for row in rows[header_idx + 1 :]:
                    student = " ".join(str(row[name_idx] or "").split()).strip()
                    department = " ".join(str(row[dept_idx] or "").split()).strip()
                    company = " ".join(str(row[company_idx] or "").split()).strip()
                    if not student or not department or not company:
                        continue
                    dept_code, _ = normalize_department(department)
                    records.append({
                        "academic_year": year,
                        "student_uid": anonymize_student(student, dept_code, year),
                        "department": dept_code,
                        "company": normalize_company(company),
                    })
        finally:
            workbook.close()
    cleaned, _, _ = deduplicate_companies_fuzzy(records)
    return cleaned


def test_recruiter_cohorts_and_multi_offer_ratios_match_excel() -> None:
    _, workbook_dir, processed_dir, _ = resolve_active_paths()
    records = _ground_truth_from_workbooks(workbook_dir)
    charts = json.loads((processed_dir / "charts.json").read_text(encoding="utf-8"))

    companies: dict[str, dict[str, list[dict[str, str]]]] = defaultdict(lambda: defaultdict(list))
    years: dict[str, list[dict[str, str]]] = defaultdict(list)
    for record in records:
        companies[record["company"]][record["academic_year"]].append(record)
        years[record["academic_year"]].append(record)

    cohort_totals = {
        cohort: {"company_count": 0, "total_offers": 0, "unique_placed_students": 0}
        for cohort in ("Loyal", "Returning", "New Entrant", "Churned")
    }
    latest_year = max(years)
    for per_company in companies.values():
        active_years = sorted(per_company)
        cohort = classify_retention_cohort(active_years, latest_year)
        cohort_totals[cohort]["company_count"] += 1
        cohort_totals[cohort]["total_offers"] += sum(len(rows) for rows in per_company.values())
        cohort_totals[cohort]["unique_placed_students"] += sum(
            len({row["student_uid"] for row in rows}) for rows in per_company.values()
        )

    for cohort, expected in cohort_totals.items():
        actual = charts["retention_cohorts"][cohort]
        assert actual["company_count"] == expected["company_count"]
        assert actual["total_offers"] == expected["total_offers"]
        assert actual["unique_placed_students"] == expected["unique_placed_students"]

    ratios = {item["academic_year"]: item for item in charts["multi_offer_ratios"]["by_year"]}
    for year, rows in years.items():
        offers = len(rows)
        unique = len({row["student_uid"] for row in rows})
        assert ratios[year]["total_offers"] == offers
        assert ratios[year]["unique_placed_students"] == unique
        assert ratios[year]["offers_per_placed_student"] == round(offers / unique, 3)


@pytest.mark.parametrize("acronym", ["TCS", "EY", "L&T"])
def test_hybrid_retrieval_finds_exact_acronym_company(acronym: str) -> None:
    retriever = PlacementRetriever()
    company = next((name for name in retriever.known_companies if name.casefold() == acronym.casefold()), None)
    if company is None:
        # EY is absent from current source files; exercise its exact-token BM25 path
        # with one isolated fact so the regression remains covered before that recruiter appears.
        company = acronym
        retriever.known_companies.append(company)
        retriever.bm25_ids.append("test_ey_acronym")
        retriever.bm25_documents.append("EY recruited 1 unique placed student and provided 1 total offer during 2024-25.")
        retriever.bm25_metadatas.append({
            "fact_type": "company_overall",
            "academic_year": "ALL",
            "department": "ALL",
            "company": company,
            "total_offers": 1,
            "unique_placed_students": 1,
        })
        retriever.bm25 = BM25Okapi([
            re.findall(r"[A-Za-z0-9]+", (doc or "").lower())
            for doc in retriever.bm25_documents
        ])

    result = retriever.retrieve(f"How many offers did {company} provide?", top_k=5)
    assert result.matched
    assert any(hit.metadata.get("company") == company for hit in result.hits)

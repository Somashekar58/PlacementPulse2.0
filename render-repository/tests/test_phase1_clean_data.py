"""Phase 1 tests: Excel multi-sheet ingestion, data cleaning, normalization, and PII removal."""

from __future__ import annotations

import json

import pytest

from src.app.config import settings
from src.ingest.clean_data import clean_all_workbooks


def test_clean_all_workbooks_outputs_and_counts() -> None:
    if not list(settings.data_dir.glob("Placements-Summary-*.xlsx")):
        pytest.skip("Source workbooks contain private student records and are not committed.")
    report = clean_all_workbooks()

    assert report["files_processed"] == 4
    assert report["sheets_processed"] == 4
    assert report["total_raw_rows"] == 1564
    assert report["dropped_invalid_count"] == 2
    assert report["duplicates_removed_count"] == 2
    assert report["total_clean_offers"] == 1560

    clean_json = settings.processed_dir / "placements_clean.json"
    clean_csv = settings.processed_dir / "placements_clean.csv"
    report_json = settings.processed_dir / "cleaning_report.json"
    assert clean_json.is_file()
    assert clean_csv.is_file()
    assert report_json.is_file()

    records = json.loads(clean_json.read_text(encoding="utf-8"))
    assert len(records) == 1560


def test_no_pii_and_required_fields_present() -> None:
    records = json.loads(
        (settings.processed_dir / "placements_clean.json").read_text(encoding="utf-8")
    )
    required_keys = {
        "offer_id",
        "academic_year",
        "student_uid",
        "department",
        "department_full",
        "company",
        "source_file",
        "source_sheet",
    }
    for rec in records:
        assert required_keys.issubset(rec.keys())
        assert "student_name" not in rec
        assert "Student Name" not in rec
        assert all(str(rec[k]).strip() != "" for k in required_keys)


def test_departments_and_companies_normalized() -> None:
    records = json.loads(
        (settings.processed_dir / "placements_clean.json").read_text(encoding="utf-8")
    )
    depts = {r["department"] for r in records}
    assert depts == {
        "AI",
        "BCA",
        "CIVIL",
        "CSBS",
        "CSE",
        "DS",
        "ECE",
        "ISE",
        "MBA",
        "MCA",
        "Mechanical",
    }

    companies = {r["company"] for r in records}
    assert "Tech Mahindra" in companies
    assert "TECH-MAHINDRA" not in companies
    assert "TECH MAHINDRA" not in companies
    assert "Anasol Consultancy Services" in companies
    assert "Anasol Counsultancy Services" not in companies
    assert "IQVIA" in companies
    assert "IQVIA, as Software developer" not in companies


def test_offers_always_gte_unique_placed_students() -> None:
    report = json.loads(
        (settings.processed_dir / "cleaning_report.json").read_text(encoding="utf-8")
    )
    for yr, stats in report["year_summary"].items():
        assert stats["total_offers"] >= stats["unique_placed_students"], yr
        assert stats["unique_placed_students"] > 0, yr

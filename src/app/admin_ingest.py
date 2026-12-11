from __future__ import annotations

import json
import re
import shutil
import uuid
from io import BytesIO
from pathlib import Path
from typing import Any

import openpyxl

from src.app.config import settings
from src.ingest.build_index import build_vector_index
from src.ingest.chunk_data import build_fact_chunks
from src.ingest.clean_data import clean_all_workbooks, extract_academic_year

_VERSION_RE = re.compile(r"^[0-9a-f]{32}$")
_WORKBOOK_RE = re.compile(r"^Placements-Summary-(20\d{2}-\d{2})\.xlsx$", re.IGNORECASE)
REQUIRED_HEADERS = {"sl. no.", "student name", "department", "company name"}


def resolve_active_paths() -> tuple[str | None, Path, Path, Path]:
    """Return version ID, workbook directory, processed directory, and Chroma directory."""
    pointer = settings.data_dir / ".active_version.json"
    if pointer.is_file():
        manifest = json.loads(pointer.read_text(encoding="utf-8"))
        version_id = manifest.get("version_id", "")
        if not _VERSION_RE.fullmatch(version_id):
            raise RuntimeError("Active placement-data manifest is invalid.")
        root = settings.data_dir / ".versions" / version_id
        return version_id, root / "workbooks", root / "processed", root / "chroma"
    return None, settings.data_dir, settings.processed_dir, settings.chroma_dir


def _validate_workbook(filename: str, payload: bytes) -> str:
    match = _WORKBOOK_RE.fullmatch(Path(filename).name)
    if not match or not filename.lower().endswith(".xlsx"):
        raise ValueError("Upload a workbook named Placements-Summary-YYYY-YY.xlsx.")
    academic_year = match.group(1)
    try:
        workbook = openpyxl.load_workbook(BytesIO(payload), read_only=True, data_only=True)
    except Exception as exc:
        raise ValueError("The uploaded file is not a readable Excel workbook.") from exc
    try:
        if not workbook.worksheets:
            raise ValueError("The workbook has no worksheets.")
        for sheet in workbook.worksheets:
            found = False
            for row in sheet.iter_rows(values_only=True):
                values = {" ".join(str(value or "").split()).lower() for value in row}
                if REQUIRED_HEADERS.issubset(values):
                    found = True
                    break
            if not found:
                raise ValueError(
                    f"Worksheet '{sheet.title}' must include Sl. No., Student Name, Department, and Company Name headers."
                )
    finally:
        workbook.close()
    return academic_year


def prepare_staged_ingest(
    filename: str,
    payload: bytes,
    source_dir: Path,
    before_company_names: set[str],
) -> dict[str, Any]:
    """Build a complete immutable replacement under data/.versions without touching live data."""
    if not payload or len(payload) > 25 * 1024 * 1024:
        raise ValueError("The workbook must be non-empty and no larger than 25 MB.")
    academic_year = _validate_workbook(filename, payload)
    version_id = uuid.uuid4().hex
    root = settings.data_dir / ".versions" / version_id
    workbooks = root / "workbooks"
    processed = root / "processed"
    chroma = root / "chroma"
    workbooks.mkdir(parents=True, exist_ok=False)
    try:
        existing: list[Path] = []
        if source_dir.is_dir():
            existing = list(source_dir.glob("Placements-Summary-*.xlsx"))
        replaced = False
        for workbook_path in existing:
            try:
                same_year = extract_academic_year(workbook_path.name) == academic_year
            except ValueError:
                same_year = False
            if same_year:
                replaced = True
                continue
            shutil.copy2(workbook_path, workbooks / workbook_path.name)
        destination_name = f"Placements-Summary-{academic_year}.xlsx"
        (workbooks / destination_name).write_bytes(payload)
        if not replaced:
            raise ValueError("Upload must replace an existing academic-year workbook in the 2022-23 to 2025-26 dataset.")

        clean_report = clean_all_workbooks(data_dir=workbooks, processed_dir=processed)
        build_fact_chunks(processed_dir=processed)
        index_report = build_vector_index(
            processed_dir=processed, chroma_dir=chroma, rebuild=True
        )
        rankings = json.loads((processed / "rankings.json").read_text(encoding="utf-8"))
        company_names = set(rankings.get("company_profiles", {}))
        return {
            "version_id": version_id,
            "root": root,
            "workbooks_dir": workbooks,
            "processed_dir": processed,
            "chroma_dir": chroma,
            "replaced_year": academic_year,
            "before": {},
            "after": {
                "total_offers": int(clean_report["total_clean_offers"]),
                "unique_placed_students": int(clean_report["total_unique_placed_students"]),
                "distinct_companies": len(company_names),
                "new_companies": sorted(company_names - before_company_names),
            },
            "indexed_chunks": int(index_report["total_indexed"]),
        }
    except Exception:
        shutil.rmtree(root, ignore_errors=True)
        raise


def activate_version(version_id: str) -> None:
    """Atomically switch the active-version manifest after the staged runtime is ready."""
    if not _VERSION_RE.fullmatch(version_id):
        raise ValueError("Invalid staged version identifier.")
    versions = settings.data_dir / ".versions"
    target = versions / version_id
    if not all((target / name).is_dir() for name in ("workbooks", "processed", "chroma")):
        raise FileNotFoundError("The staged placement dataset is incomplete.")
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    pointer = settings.data_dir / ".active_version.json"
    temporary = settings.data_dir / f".active_version-{uuid.uuid4().hex}.tmp"
    temporary.write_text(json.dumps({"version_id": version_id}), encoding="utf-8")
    temporary.replace(pointer)

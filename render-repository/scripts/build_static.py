from __future__ import annotations

import json
import os
import shutil
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "ui"
OUT = Path(os.getenv("STATIC_OUTPUT_DIR", ROOT / "dist"))


def company_rankings(companies: dict[str, dict[str, int]]) -> dict[str, list[dict[str, object]]]:
    offers = sorted(companies.items(), key=lambda item: (-item[1]["total_offers"], item[0]))
    placed = sorted(companies.items(), key=lambda item: (-item[1]["unique_placed_students"], item[0]))
    return {
        "companies_by_offers": [{"company": name, **values} for name, values in offers],
        "companies_by_unique_placed": [
            {"company": name, "unique_placed_students": values["unique_placed_students"]}
            for name, values in placed
        ],
    }


def main() -> None:
    pointer = ROOT / "data" / ".active_version.json"
    if pointer.is_file():
        version_id = json.loads(pointer.read_text(encoding="utf-8"))["version_id"]
        processed_dir = ROOT / "data" / ".versions" / version_id / "processed"
    else:
        processed_dir = ROOT / "data" / "processed"
    OUT.mkdir(parents=True, exist_ok=True)
    for filename in ("index.html", "styles.css", "app.js"):
        shutil.copy2(UI / filename, OUT / filename)

    charts = json.loads((processed_dir / "charts.json").read_text(encoding="utf-8"))
    rankings = json.loads((processed_dir / "rankings.json").read_text(encoding="utf-8"))
    charts["kpis"] = {
        "total_offers": sum(item["total_offers"] for item in charts["year_totals"]),
        "unique_placed_students": sum(item["unique_placed_students"] for item in charts["year_totals"]),
        "distinct_companies": len(rankings["overall"]["companies_by_offers"]),
        "distinct_departments": len(charts["department_trends"]),
    }
    charts["top_companies"] = rankings["overall"]["companies_by_offers"][:10]
    total = charts["kpis"]["total_offers"]
    charts["department_shares"] = [
        {
            "department": department,
            "total_offers": sum(item["total_offers"] for item in trend),
            "share_percent": round(sum(item["total_offers"] for item in trend) / total * 100, 1) if total else 0,
        }
        for department, trend in charts["department_trends"].items()
    ]

    department_companies: dict[str, dict[str, object]] = defaultdict(lambda: {"overall": {}, "by_year": {}})
    chunks = json.loads((processed_dir / "chunks.json").read_text(encoding="utf-8"))
    for chunk in chunks:
        metadata = chunk["metadata"]
        if metadata.get("fact_type") != "company_branch_year":
            continue
        department, year, company = metadata["department"], metadata["academic_year"], metadata["company"]
        data = department_companies[department]
        year_data = data["by_year"].setdefault(year, {})
        for company_data in (data["overall"], year_data):
            counts = company_data.setdefault(company, {"total_offers": 0, "unique_placed_students": 0})
            counts["total_offers"] += int(metadata["total_offers"])
            counts["unique_placed_students"] += int(metadata["unique_placed_students"])
    rankings["by_department"] = {
        department: {
            "overall": company_rankings(data["overall"]),
            "by_year": {year: company_rankings(companies) for year, companies in data["by_year"].items()},
        }
        for department, data in department_companies.items()
    }
    (OUT / "charts.json").write_text(json.dumps(charts, ensure_ascii=False), encoding="utf-8")
    (OUT / "rankings.json").write_text(json.dumps(rankings, ensure_ascii=False), encoding="utf-8")

    api_base = os.getenv("API_BASE_URL", "").strip().rstrip("/")
    (OUT / "config.js").write_text(
        "window.PLACEMENTPULSE_API_BASE_URL = " + json.dumps(api_base) + ";\n",
        encoding="utf-8",
    )
    print(f"Static PlacementPulse frontend built at {OUT}")


if __name__ == "__main__":
    main()

"""Phase 2: Deterministic Python statistics and hybrid atomic fact-sentence chunking."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path
from typing import Any

import pandas as pd

from src.app.config import settings


def classify_retention_cohort(
    active_years: list[str], latest_year: str = "2025-26"
) -> str:
    """Classify a company into Loyal, Returning, New Entrant, or Churned."""
    if len(active_years) >= 4:
        return "Loyal"
    if active_years == [latest_year]:
        return "New Entrant"
    if latest_year in active_years:
        return "Returning"
    return "Churned"


def classify_branch_diversity(branch_count: int) -> str:
    """Label a company as Single-Branch (1), Multi-Branch (2-3), or Campus-Wide (4+)."""
    if branch_count >= 4:
        return "Campus-Wide"
    if branch_count >= 2:
        return "Multi-Branch"
    return "Single-Branch"


def _compute_company_pair_overlaps(df: pd.DataFrame) -> list[dict[str, Any]]:
    """Count unique placed students holding offers from pairs of companies in the same year."""
    pair_counts: list[dict[str, Any]] = []
    for yr, yr_df in df.groupby("academic_year"):
        student_companies = yr_df.groupby("student_uid")["company"].apply(
            lambda s: sorted(set(s))
        )
        pair_counter: Counter[tuple[str, str]] = Counter()
        for comps in student_companies:
            if len(comps) > 1:
                for pair in combinations(comps, 2):
                    pair_counter[pair] += 1
        for (comp_a, comp_b), shared in pair_counter.most_common():
            pair_counts.append(
                {
                    "academic_year": str(yr),
                    "company_a": comp_a,
                    "company_b": comp_b,
                    "shared_students": int(shared),
                }
            )
    pair_counts.sort(
        key=lambda x: (-x["shared_students"], x["academic_year"], x["company_a"], x["company_b"])
    )
    return pair_counts


def _format_top_list(pairs: list[tuple[str, int]], unit: str, limit: int = 3) -> str:
    """Format top (name, count) pairs with tie awareness."""
    if not pairs:
        return "none"
    return ", ".join(f"{name} ({cnt} {unit})" for name, cnt in pairs[:limit])


def _make_chunk(
    idx: int,
    fact_type: str,
    document: str,
    academic_year: str = "ALL",
    department: str = "ALL",
    company: str = "ALL",
    total_offers: int = 0,
    unique_placed_students: int = 0,
) -> dict[str, Any]:
    """Build a ChromaDB-safe atomic fact chunk with scalar metadata."""
    words = len(document.split())
    return {
        "chunk_id": f"fact_{idx:04d}",
        "document": document,
        "metadata": {
            "chunk_id": f"fact_{idx:04d}",
            "fact_type": fact_type,
            "academic_year": academic_year,
            "department": department,
            "company": company,
            "total_offers": int(total_offers),
            "unique_placed_students": int(unique_placed_students),
            "word_count": int(words),
        },
    }


def build_fact_chunks(processed_dir: Path | None = None) -> dict[str, Any]:
    """Compute deterministic placement stats and emit atomic fact-sentence chunks."""
    out_dir = processed_dir or settings.processed_dir
    clean_path = out_dir / "placements_clean.json"
    if not clean_path.is_file():
        raise FileNotFoundError(
            f"Cleaned data not found at {clean_path}. Run Phase 1 clean_data.py first."
        )

    records = json.loads(clean_path.read_text(encoding="utf-8"))
    df = pd.DataFrame(records)
    years = sorted(df["academic_year"].unique().tolist())
    departments = sorted(df["department"].unique().tolist())
    companies = sorted(df["company"].unique().tolist())

    chunks: list[dict[str, Any]] = []

    def add_chunk(**kwargs: Any) -> None:
        chunks.append(_make_chunk(idx=len(chunks) + 1, **kwargs))

    # 1. Overall 4-year summary + year rankings
    total_offers_all = int(len(df))
    # Note: student_uid is scoped per academic year, so sum of per-year unique students
    per_year_stats: list[tuple[str, int, int, int]] = []
    for yr in years:
        sub = df[df["academic_year"] == yr]
        offers = int(len(sub))
        placed = int(sub["student_uid"].nunique())
        n_comp = int(sub["company"].nunique())
        per_year_stats.append((yr, offers, placed, n_comp))

    total_placed_all = sum(x[2] for x in per_year_stats)
    highest_placed_yr = max(per_year_stats, key=lambda x: x[2])
    lowest_placed_yr = min(per_year_stats, key=lambda x: x[2])
    highest_offers_yr = max(per_year_stats, key=lambda x: x[1])

    add_chunk(
        fact_type="overall_summary",
        document=(
            f"Across all four academic years ({years[0]} to {years[-1]}), MIT Mysore recorded "
            f"{total_offers_all} total placement offers and {total_placed_all} unique placed students "
            f"across {len(companies)} companies and {len(departments)} departments. "
            f"The highest number of placed students was in {highest_placed_yr[0]} ({highest_placed_yr[2]} "
            f"placed students, {highest_placed_yr[1]} offers), and the lowest was in {lowest_placed_yr[0]} "
            f"({lowest_placed_yr[2]} placed students, {lowest_placed_yr[1]} offers). "
            f"The highest total offers occurred in {highest_offers_yr[0]} ({highest_offers_yr[1]} offers)."
        ),
        total_offers=total_offers_all,
        unique_placed_students=total_placed_all,
    )

    # 2. Year-level summaries + per-year top/lowest recruiters
    for yr, offers, placed, n_comp in per_year_stats:
        sub = df[df["academic_year"] == yr]
        multi_offer = int((sub.groupby("student_uid").size() > 1).sum())
        yr_depts = sorted(sub["department"].unique().tolist())

        comp_placed = (
            sub.groupby("company")["student_uid"]
            .nunique()
            .sort_values(ascending=False)
        )
        comp_offers = sub.groupby("company").size().sort_values(ascending=False)
        top_placed_pairs = list(comp_placed.items())
        top_offer_pairs = list(comp_offers.items())
        min_placed_val = int(comp_placed.min())
        lowest_comps = sorted(comp_placed[comp_placed == min_placed_val].index.tolist())

        add_chunk(
            fact_type="year_summary",
            academic_year=yr,
            document=(
                f"During academic year {yr}, MIT Mysore recorded {placed} unique placed students and "
                f"{offers} total job offers across {n_comp} recruiting companies and {len(yr_depts)} "
                f"departments ({', '.join(yr_depts)}). {multi_offer} students received multiple offers in {yr}."
            ),
            total_offers=offers,
            unique_placed_students=placed,
        )

        add_chunk(
            fact_type="top_recruiters",
            academic_year=yr,
            document=(
                f"In {yr}, the top recruiting companies by unique placed students were "
                f"{_format_top_list(top_placed_pairs, 'placed students', 5)}. "
                f"By total offers in {yr}, the top recruiters were "
                f"{_format_top_list(top_offer_pairs, 'offers', 5)}. "
                f"The lowest recruiting count in {yr} was {min_placed_val} placed student(s) "
                f"({len(lowest_comps)} companies, including {', '.join(lowest_comps[:5])})."
            ),
            total_offers=offers,
            unique_placed_students=placed,
        )

    # 3. Overall 4-year top recruiters
    overall_comp_offers = df.groupby("company").size().sort_values(ascending=False)
    overall_comp_placed = (
        df.groupby(["company", "academic_year"])["student_uid"]
        .nunique()
        .groupby("company")
        .sum()
        .sort_values(ascending=False)
    )
    add_chunk(
        fact_type="top_recruiters",
        document=(
            f"Across all four academic years ({years[0]} to {years[-1]}), the companies providing the "
            f"highest total offers were {_format_top_list(list(overall_comp_offers.items()), 'offers', 5)}. "
            f"By unique placed students across all four years, the top recruiters were "
            f"{_format_top_list(list(overall_comp_placed.items()), 'placed students', 5)}."
        ),
        total_offers=total_offers_all,
        unique_placed_students=total_placed_all,
    )

    # 4. Branch overall, 4-year trend, and branch-year + branch-year top recruiters
    for dept in departments:
        d_sub = df[df["department"] == dept]
        d_offers = int(len(d_sub))
        d_placed = int(
            d_sub.groupby("academic_year")["student_uid"].nunique().sum()
        )
        d_years = sorted(d_sub["academic_year"].unique().tolist())

        d_top_comp = (
            d_sub.groupby(["company", "academic_year"])["student_uid"]
            .nunique()
            .groupby("company")
            .sum()
            .sort_values(ascending=False)
        )
        add_chunk(
            fact_type="branch_overall",
            department=dept,
            document=(
                f"Across {years[0]} to {years[-1]}, the {dept} department recorded {d_placed} unique "
                f"placed students and {d_offers} total offers across {d_sub['company'].nunique()} "
                f"companies (active years: {', '.join(d_years)}). Top recruiters for {dept} overall: "
                f"{_format_top_list(list(d_top_comp.items()), 'placed students', 3)}."
            ),
            total_offers=d_offers,
            unique_placed_students=d_placed,
        )

        # 4-year trend sentence for this branch
        trend_parts: list[str] = []
        for yr in years:
            dy_sub = d_sub[d_sub["academic_year"] == yr]
            if dy_sub.empty:
                trend_parts.append(f"{yr}: 0 placed students (0 offers)")
            else:
                dy_placed = int(dy_sub["student_uid"].nunique())
                dy_offers = int(len(dy_sub))
                trend_parts.append(
                    f"{yr}: {dy_placed} placed students ({dy_offers} offers)"
                )
        add_chunk(
            fact_type="branch_trend",
            department=dept,
            document=(
                f"Four-year placement trend for {dept} ({years[0]} to {years[-1]}): "
                + "; ".join(trend_parts)
                + f". Four-year total for {dept}: {d_placed} placed students and {d_offers} offers."
            ),
            total_offers=d_offers,
            unique_placed_students=d_placed,
        )

        # Branch-year chunks & branch-year top recruiters
        for yr in d_years:
            dy_sub = d_sub[d_sub["academic_year"] == yr]
            dy_offers = int(len(dy_sub))
            dy_placed = int(dy_sub["student_uid"].nunique())
            dy_comp_placed = (
                dy_sub.groupby("company")["student_uid"]
                .nunique()
                .sort_values(ascending=False)
            )
            dy_comp_offers = dy_sub.groupby("company").size().sort_values(ascending=False)

            add_chunk(
                fact_type="branch_year",
                academic_year=yr,
                department=dept,
                document=(
                    f"The {dept} branch recorded {dy_placed} unique placed students and {dy_offers} total "
                    f"offers across {dy_sub['company'].nunique()} companies during {yr}. "
                    f"Top recruiters for {dept} in {yr} by placed students: "
                    f"{_format_top_list(list(dy_comp_placed.items()), 'placed students', 3)}; "
                    f"by total offers: {_format_top_list(list(dy_comp_offers.items()), 'offers', 3)}."
                ),
                total_offers=dy_offers,
                unique_placed_students=dy_placed,
            )

    # 5. Company overall, company-year, and company-branch-year chunks
    for comp in companies:
        c_sub = df[df["company"] == comp]
        c_offers = int(len(c_sub))
        c_placed = int(
            c_sub.groupby("academic_year")["student_uid"].nunique().sum()
        )
        c_years = sorted(c_sub["academic_year"].unique().tolist())
        c_depts = sorted(c_sub["department"].unique().tolist())

        add_chunk(
            fact_type="company_overall",
            company=comp,
            document=(
                f"{comp} recruited {c_placed} unique placed students and provided {c_offers} total offers "
                f"across academic years {', '.join(c_years)} in departments {', '.join(c_depts)}."
            ),
            total_offers=c_offers,
            unique_placed_students=c_placed,
        )

        for yr in c_years:
            cy_sub = c_sub[c_sub["academic_year"] == yr]
            cy_offers = int(len(cy_sub))
            cy_placed = int(cy_sub["student_uid"].nunique())
            dept_breakdown = [
                f"{d} ({int(g['student_uid'].nunique())} placed, {int(len(g))} offers)"
                for d, g in cy_sub.groupby("department")
            ]
            add_chunk(
                fact_type="company_year",
                academic_year=yr,
                company=comp,
                document=(
                    f"{comp} recruited {cy_placed} unique placed students and provided {cy_offers} "
                    f"total offers during {yr} across: {', '.join(sorted(dept_breakdown))}."
                ),
                total_offers=cy_offers,
                unique_placed_students=cy_placed,
            )

            for dept, cdy_sub in cy_sub.groupby("department"):
                cdy_offers = int(len(cdy_sub))
                cdy_placed = int(cdy_sub["student_uid"].nunique())
                add_chunk(
                    fact_type="company_branch_year",
                    academic_year=yr,
                    department=str(dept),
                    company=comp,
                    document=(
                        f"{comp} recruited {cdy_placed} {dept} student(s) and provided {cdy_offers} "
                        f"offer(s) during {yr}."
                    ),
                    total_offers=cdy_offers,
                    unique_placed_students=cdy_placed,
                )

    # 6. Methodology & dataset scope metadata chunks
    add_chunk(
        fact_type="dataset_meta",
        document=(
            "In PlacementPulse MIT Mysore data (2022-23 to 2025-26), total offers count every job offer "
            "row in the placement sheets, whereas unique placed students deduplicate students who received "
            "multiple offers in the same academic year. One offer does not always equal one unique student."
        ),
        total_offers=total_offers_all,
        unique_placed_students=total_placed_all,
    )
    add_chunk(
        fact_type="dataset_meta",
        document=(
            "The MIT Mysore placement dataset (2022-23 to 2025-26) contains company name, department, "
            "and academic year offer records only. Placement percentage, total eligible student strength, "
            "salary/CTC packages, job roles, and student PII (names, USNs, emails, phone numbers) are "
            "not available in the placement data."
        ),
    )

    # 7. New Phase 2 Analytics: Retention Cohorts, Branch Diversity, Multi-Offer Ratios, Overlaps
    company_profiles: dict[str, dict[str, Any]] = {}
    cohort_buckets: dict[str, list[tuple[str, int, int]]] = defaultdict(list)
    diversity_buckets: dict[str, list[tuple[str, int, int]]] = defaultdict(list)

    for comp in companies:
        c_sub = df[df["company"] == comp]
        c_offers = int(len(c_sub))
        c_placed = int(
            c_sub.groupby("academic_year")["student_uid"].nunique().sum()
        )
        c_years = sorted(c_sub["academic_year"].unique().tolist())
        c_depts = sorted(c_sub["department"].unique().tolist())
        cohort = classify_retention_cohort(c_years, latest_year=years[-1])
        diversity = classify_branch_diversity(len(c_depts))

        company_profiles[comp] = {
            "retention_cohort": cohort,
            "branch_diversity": diversity,
            "active_years": c_years,
            "branches_count": len(c_depts),
            "departments": c_depts,
            "total_offers": c_offers,
            "unique_placed_students": c_placed,
        }
        cohort_buckets[cohort].append((comp, c_placed, c_offers))
        diversity_buckets[diversity].append((comp, c_placed, c_offers))

    # Recruiter retention cohort fact sentences (<= 96 words each)
    add_chunk(
        fact_type="recruiter_cohort",
        document=(
            f"Across {years[0]} to {years[-1]}, the {len(companies)} recruiting companies break down into "
            f"{len(cohort_buckets['Loyal'])} Loyal (hired all 4 years), "
            f"{len(cohort_buckets['Returning'])} Returning (2-3 years including {years[-1]}), "
            f"{len(cohort_buckets['New Entrant'])} New Entrant (first appeared in {years[-1]}), and "
            f"{len(cohort_buckets['Churned'])} Churned (0 offers in {years[-1]})."
        ),
        total_offers=total_offers_all,
        unique_placed_students=total_placed_all,
    )
    for cohort_name in ("Loyal", "Returning", "New Entrant", "Churned"):
        items = sorted(cohort_buckets[cohort_name], key=lambda x: (-x[2], x[0]))
        c_offers = sum(x[2] for x in items)
        c_placed = sum(x[1] for x in items)
        top_names = ", ".join(f"{name} ({offers} offers)" for name, _, offers in items[:5])
        add_chunk(
            fact_type="recruiter_cohort",
            document=(
                f"In the {cohort_name} recruiter cohort ({years[0]} to {years[-1]}), "
                f"{len(items)} companies provided {c_offers} total offers ({c_placed} student placements). "
                f"Top {cohort_name} recruiters: {top_names}."
            ),
            total_offers=c_offers,
            unique_placed_students=c_placed,
        )

    # Branch diversity fact sentences (<= 96 words each)
    add_chunk(
        fact_type="branch_diversity",
        document=(
            f"Across {years[0]} to {years[-1]}, {len(diversity_buckets['Campus-Wide'])} companies were "
            f"Campus-Wide (4+ branches), {len(diversity_buckets['Multi-Branch'])} were Multi-Branch "
            f"(2-3 branches), and {len(diversity_buckets['Single-Branch'])} were Single-Branch (1 branch)."
        ),
        total_offers=total_offers_all,
        unique_placed_students=total_placed_all,
    )
    campus_wide_top = sorted(
        diversity_buckets["Campus-Wide"], key=lambda x: (-x[2], x[0])
    )
    if campus_wide_top:
        add_chunk(
            fact_type="branch_diversity",
            document=(
                f"Top Campus-Wide recruiters (4+ branches, {years[0]} to {years[-1]}): "
                + ", ".join(
                    f"{name} ({offers} offers, {placed} placed)"
                    for name, placed, offers in campus_wide_top[:5]
                )
                + "."
            ),
            total_offers=sum(x[2] for x in campus_wide_top),
            unique_placed_students=sum(x[1] for x in campus_wide_top),
        )

    # Multi-offer ratios per academic year and per department (<= 96 words each)
    year_ratios: list[dict[str, Any]] = []
    for yr, offers, placed, _ in per_year_stats:
        ratio = round(offers / placed, 3) if placed else 0.0
        year_ratios.append(
            {
                "academic_year": yr,
                "total_offers": offers,
                "unique_placed_students": placed,
                "offers_per_placed_student": ratio,
            }
        )
        add_chunk(
            fact_type="multi_offer_ratio",
            academic_year=yr,
            document=(
                f"During {yr}, MIT Mysore recorded {ratio:.3f} offers per unique placed student "
                f"({offers} total offers across {placed} unique placed students)."
            ),
            total_offers=offers,
            unique_placed_students=placed,
        )

    dept_ratios: list[dict[str, Any]] = []
    for dept in departments:
        d_sub = df[df["department"] == dept]
        d_offers = int(len(d_sub))
        d_placed = int(d_sub.groupby("academic_year")["student_uid"].nunique().sum())
        ratio = round(d_offers / d_placed, 3) if d_placed else 0.0
        dept_ratios.append(
            {
                "department": dept,
                "total_offers": d_offers,
                "unique_placed_students": d_placed,
                "offers_per_placed_student": ratio,
            }
        )
        add_chunk(
            fact_type="multi_offer_ratio",
            department=dept,
            document=(
                f"Across {years[0]} to {years[-1]}, the {dept} branch averaged {ratio:.3f} offers per "
                f"unique placed student ({d_offers} total offers across {d_placed} unique placed students)."
            ),
            total_offers=d_offers,
            unique_placed_students=d_placed,
        )

    # Aggregate same-year company-pair overlaps (zero PII)
    company_overlaps = _compute_company_pair_overlaps(df)
    significant_overlaps = [o for o in company_overlaps if o["shared_students"] >= 2][:20]
    for ov in significant_overlaps:
        add_chunk(
            fact_type="company_pair_overlap",
            academic_year=ov["academic_year"],
            document=(
                f"In {ov['academic_year']}, {ov['shared_students']} unique placed students held "
                f"simultaneous offers from both {ov['company_a']} and {ov['company_b']}."
            ),
            unique_placed_students=ov["shared_students"],
        )

    # Build structured rankings and chart series for the dashboard (zero PII)
    rankings: dict[str, Any] = {
        "overall": {
            "companies_by_offers": [
                {
                    "company": c,
                    "total_offers": int(v),
                    "retention_cohort": company_profiles[c]["retention_cohort"],
                    "branch_diversity": company_profiles[c]["branch_diversity"],
                }
                for c, v in overall_comp_offers.items()
            ],
            "companies_by_unique_placed": [
                {
                    "company": c,
                    "unique_placed_students": int(v),
                    "retention_cohort": company_profiles[c]["retention_cohort"],
                    "branch_diversity": company_profiles[c]["branch_diversity"],
                }
                for c, v in overall_comp_placed.items()
            ],
            "departments_multi_offer_ratios": dept_ratios,
        },
        "company_profiles": company_profiles,
        "by_year": {},
    }
    for yr in years:
        sub = df[df["academic_year"] == yr]
        yr_comp_offers = sub.groupby("company").size().sort_values(ascending=False)
        yr_comp_placed = (
            sub.groupby("company")["student_uid"]
            .nunique()
            .sort_values(ascending=False)
        )
        yr_dept_offers = sub.groupby("department").size().sort_values(ascending=False)
        yr_dept_placed = (
            sub.groupby("department")["student_uid"]
            .nunique()
            .sort_values(ascending=False)
        )
        rankings["by_year"][yr] = {
            "companies_by_offers": [
                {
                    "company": c,
                    "total_offers": int(v),
                    "retention_cohort": company_profiles[c]["retention_cohort"],
                    "branch_diversity": company_profiles[c]["branch_diversity"],
                }
                for c, v in yr_comp_offers.items()
            ],
            "companies_by_unique_placed": [
                {
                    "company": c,
                    "unique_placed_students": int(v),
                    "retention_cohort": company_profiles[c]["retention_cohort"],
                    "branch_diversity": company_profiles[c]["branch_diversity"],
                }
                for c, v in yr_comp_placed.items()
            ],
            "departments_by_offers": [
                {
                    "department": d,
                    "total_offers": int(v),
                    "offers_per_placed_student": round(
                        int(v) / int(yr_dept_placed[d]), 3
                    )
                    if int(yr_dept_placed[d])
                    else 0.0,
                }
                for d, v in yr_dept_offers.items()
            ],
            "departments_by_unique_placed": [
                {"department": d, "unique_placed_students": int(v)}
                for d, v in yr_dept_placed.items()
            ],
        }

    charts: dict[str, Any] = {
        "years": years,
        "year_totals": [
            {
                "academic_year": yr,
                "total_offers": offers,
                "unique_placed_students": placed,
                "distinct_companies": n_comp,
                "offers_per_placed_student": round(offers / placed, 3) if placed else 0.0,
            }
            for yr, offers, placed, n_comp in per_year_stats
        ],
        "department_trends": {
            dept: [
                {
                    "academic_year": yr,
                    "total_offers": int(
                        len(df[(df["department"] == dept) & (df["academic_year"] == yr)])
                    ),
                    "unique_placed_students": int(
                        df[(df["department"] == dept) & (df["academic_year"] == yr)][
                            "student_uid"
                        ].nunique()
                    ),
                }
                for yr in years
            ]
            for dept in departments
        },
        "retention_cohorts": {
            cohort_name: {
                "company_count": len(cohort_buckets[cohort_name]),
                "total_offers": sum(x[2] for x in cohort_buckets[cohort_name]),
                "unique_placed_students": sum(x[1] for x in cohort_buckets[cohort_name]),
            }
            for cohort_name in ("Loyal", "Returning", "New Entrant", "Churned")
        },
        "branch_diversity_counts": {
            div_name: {
                "company_count": len(diversity_buckets[div_name]),
                "total_offers": sum(x[2] for x in diversity_buckets[div_name]),
            }
            for div_name in ("Campus-Wide", "Multi-Branch", "Single-Branch")
        },
        "multi_offer_ratios": {
            "by_year": year_ratios,
            "by_department": dept_ratios,
        },
        "top_company_overlaps": significant_overlaps,
    }

    # Persist chunks, facts.jsonl, rankings.json, charts.json, and report
    fact_type_counts = Counter(c["metadata"]["fact_type"] for c in chunks)
    word_counts = [c["metadata"]["word_count"] for c in chunks]
    char_counts = [len(c["document"]) for c in chunks]

    report = {
        "chunking_strategy": "hybrid_atomic_fact_sentence",
        "embedding_model": settings.embedding_model,
        "total_chunks": len(chunks),
        "fact_type_counts": dict(sorted(fact_type_counts.items())),
        "max_words_per_chunk": max(word_counts),
        "avg_words_per_chunk": round(sum(word_counts) / len(word_counts), 2),
        "max_chars_per_chunk": max(char_counts),
        "years_covered": years,
        "departments_covered": departments,
        "companies_covered": len(companies),
    }

    (out_dir / "chunks.json").write_text(
        json.dumps(chunks, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (out_dir / "facts.jsonl").write_text(
        "\n".join(json.dumps(c, ensure_ascii=False) for c in chunks) + "\n",
        encoding="utf-8",
    )
    (out_dir / "rankings.json").write_text(
        json.dumps(rankings, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (out_dir / "charts.json").write_text(
        json.dumps(charts, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (out_dir / "chunking_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return report


if __name__ == "__main__":
    summary = build_fact_chunks()
    print(json.dumps(summary, indent=2))

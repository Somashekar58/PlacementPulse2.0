"""Phase 7: Lightweight FastAPI server connecting ui/index.html to PlacementPulse."""

from __future__ import annotations

import json
import time
import hashlib
import re
import secrets
import html
import io
import wave
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from threading import Lock, RLock, Thread
from queue import Queue
from typing import Any

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from src.app.config import settings
from src.app.admin_ingest import activate_version, prepare_staged_ingest, resolve_active_paths

_runtime_lock = Lock()
_active_data_lock = RLock()
_admin_basic = HTTPBasic(auto_error=False)


class ChatRequest(BaseModel):
    """Incoming user question payload."""

    query: str | None = Field(default=None, min_length=0, max_length=1000)
    question: str | None = Field(default=None, min_length=0, max_length=1000)
    language: str = Field(default="auto", pattern="^(auto|en|kn)$")

    def question_text(self) -> str:
        return self.question if self.question is not None else (self.query or "")


class TTSRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=4000)
    lang: str = Field(default="en", pattern="^(kn|en)$")
    gender: str = Field(default="female", pattern="^(female|male)$")
    voice_gender: str | None = Field(default=None, pattern="^(female|male)$")

    @property
    def selected_gender(self) -> str:
        return self.voice_gender or self.gender


class TranslateRequest(BaseModel):
    english_answer: str = Field(..., min_length=1, max_length=4000)


_translation_cache: dict[str, str] = {}
_translation_lock = Lock()


def _translate_grounded_answer(english_answer: str) -> str | None:
    """Translate already-retrieved English facts, reusing the per-process cache."""
    key = hashlib.sha256(english_answer.encode("utf-8")).hexdigest()
    with _translation_lock:
        cached = _translation_cache.get(key)
    if cached:
        return cached
    try:
        generator = _get_chat_runtime()[1]
        response = generator._get_client().chat.completions.create(
            model="openai/gpt-oss-120b",
            messages=[
                {"role": "system", "content": (
                    "Translate the supplied grounded MIT Mysore placement answer into natural, clear Kannada. "
                    "Do not add, remove, calculate, or reinterpret facts. Preserve every number, date, academic year, "
                    "company name, and department code exactly in English script. Keep total offers and unique placed "
                    "students separate. Return only the Kannada translation."
                )},
                {"role": "user", "content": english_answer},
            ], temperature=0, max_tokens=1200,
        )
        choices = getattr(response, "choices", [])
        translated = choices[0].message.content.strip() if choices else ""
        if not translated or not any(0x0C80 <= ord(char) <= 0x0CFF for char in translated):
            return None
    except Exception:
        return None
    with _translation_lock:
        if len(_translation_cache) >= 256:
            _translation_cache.pop(next(iter(_translation_cache)))
        _translation_cache[key] = translated
    return translated


class ChatResponse(BaseModel):
    """Structured response returned to the PlacementPulse UI."""

    query: str
    status: str
    answer: str
    facts_used: list[str]
    guardrail_reason: str
    model_used: str
    latency_ms: float
    language: str = "en"
    suggestions: list[str] = Field(default_factory=list)


def _load_json_file(filename: str) -> dict[str, Any]:
    path = getattr(app.state, "processed_dir", settings.processed_dir) / filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"Missing data file: {filename}")
    return json.loads(path.read_text(encoding="utf-8"))


def _company_rankings(companies: dict[str, dict[str, int]]) -> dict[str, list[dict[str, Any]]]:
    by_offers = sorted(
        companies.items(), key=lambda item: (-item[1]["total_offers"], item[0])
    )
    by_students = sorted(
        companies.items(),
        key=lambda item: (-item[1]["unique_placed_students"], item[0]),
    )
    return {
        "companies_by_offers": [
            {"company": name, "total_offers": values["total_offers"]}
            for name, values in by_offers
        ],
        "companies_by_unique_placed": [
            {"company": name, "unique_placed_students": values["unique_placed_students"]}
            for name, values in by_students
        ],
    }


def _build_department_company_rankings(chunks: list[dict[str, Any]]) -> dict[str, Any]:
    department_companies: dict[str, dict[str, Any]] = {}
    for chunk in chunks:
        metadata = chunk["metadata"]
        if metadata["fact_type"] != "company_branch_year":
            continue
        department = metadata["department"]
        year = metadata["academic_year"]
        company = metadata["company"]
        department_data = department_companies.setdefault(department, {"overall": {}, "by_year": {}})
        for companies in (department_data["overall"], department_data["by_year"].setdefault(year, {})):
            counts = companies.setdefault(company, {"total_offers": 0, "unique_placed_students": 0})
            counts["total_offers"] += int(metadata["total_offers"])
            counts["unique_placed_students"] += int(metadata["unique_placed_students"])
    return {
        department: {
            "overall": _company_rankings(data["overall"]),
            "by_year": {year: _company_rankings(companies) for year, companies in data["by_year"].items()},
        }
        for department, data in department_companies.items()
    }


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Load small dashboard assets while deferring the embedding model until chat."""
    active_version, source_dir, processed_dir, chroma_dir = resolve_active_paths()
    app.state.active_version_id = active_version
    app.state.source_dir = source_dir
    app.state.processed_dir = processed_dir
    app.state.chroma_dir = chroma_dir
    app.state.pending_ingests = {}
    app.state.admin_nonces = {}
    app.state.charts_data = _load_json_file("charts.json")
    app.state.rankings_data = _load_json_file("rankings.json")
    chunks_path = processed_dir / "chunks.json"
    if not chunks_path.is_file():
        raise RuntimeError("Required placement data is missing.")
    if not (chroma_dir / "chroma.sqlite3").is_file():
        raise RuntimeError("The committed placement index is missing.")
    chunks = json.loads(chunks_path.read_text(encoding="utf-8"))
    app.state.indexed_chunks = len(chunks)
    app.state.retriever = None
    app.state.generator = None
    app.state.department_company_rankings = _build_department_company_rankings(chunks)
    del chunks
    # Keep health checks and the dashboard lightweight on Render's 512 MB tier.
    # Chroma, BM25, and the embedding model are initialized on the first chat request.
    yield


app = FastAPI(
    title="PlacementPulse — MIT Mysore Placement Assistant",
    version="1.0.0",
    lifespan=lifespan,
)
if settings.allowed_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.allowed_origins),
        allow_credentials=True,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Audio-Duration-Ms"],
    )


@app.get("/")
def serve_index() -> FileResponse:
    """Serve the PlacementPulse single-page dashboard."""
    index_path = settings.base_dir / "ui" / "index.html"
    if not index_path.is_file():
        raise HTTPException(status_code=404, detail="ui/index.html not found")
    return FileResponse(index_path)


@app.get("/app.js")
def serve_app_script() -> FileResponse:
    """Serve the dashboard's same-origin API client."""
    app_path = settings.base_dir / "ui" / "app.js"
    if not app_path.is_file():
        raise HTTPException(status_code=404, detail="ui/app.js not found")
    return FileResponse(app_path, media_type="application/javascript")


@app.get("/styles.css")
def serve_stylesheet() -> FileResponse:
    """Serve the responsive dashboard stylesheet."""
    css_path = settings.base_dir / "ui" / "styles.css"
    if not css_path.is_file():
        raise HTTPException(status_code=404, detail="ui/styles.css not found")
    return FileResponse(css_path, media_type="text/css")


@app.get("/config.js")
def serve_frontend_config() -> Response:
    value = json.dumps(settings.api_base_url)
    return Response(f"window.PLACEMENTPULSE_API_BASE_URL={value};", media_type="application/javascript")


@app.get("/charts.json")
def serve_charts_json() -> dict[str, Any]:
    """Serve the precomputed chart file with the dashboard's derived display fields."""
    return get_charts()


@app.get("/rankings.json")
def serve_rankings_json() -> FileResponse:
    return FileResponse(app.state.processed_dir / "rankings.json", media_type="application/json")


@app.get("/health")
def health_check() -> dict[str, Any]:
    """Provide a lightweight health response without loading the embedding model."""
    with _active_data_lock:
        facts_loaded = app.state.indexed_chunks
    return {
        "status": "ok",
        "facts_loaded": facts_loaded,
    }


@app.get("/api/config")
def public_config() -> dict[str, str]:
    """Expose the configured API base for split static frontend deployments."""
    return {"api_base_url": settings.api_base_url}


def _require_admin(credentials: HTTPBasicCredentials | None = Depends(_admin_basic)) -> str:
    if not settings.admin_password:
        raise HTTPException(status_code=503, detail="Coordinator ingestion is disabled: ADMIN_PASSWORD is not configured.")
    if credentials is None or not secrets.compare_digest(credentials.password, settings.admin_password):
        raise HTTPException(status_code=401, detail="Coordinator authentication required.", headers={"WWW-Authenticate": "Basic"})
    return credentials.username


def _new_admin_nonce(username: str) -> str:
    nonce = secrets.token_urlsafe(32)
    app.state.admin_nonces[username] = (nonce, datetime.now(timezone.utc) + timedelta(minutes=30))
    return nonce


def _check_admin_nonce(username: str, nonce: str) -> bool:
    saved = app.state.admin_nonces.get(username)
    valid = bool(saved and datetime.now(timezone.utc) < saved[1] and secrets.compare_digest(saved[0], nonce))
    if valid:
        app.state.admin_nonces.pop(username, None)
    return valid


def _admin_page(username: str, message: str = "", preview: dict[str, Any] | None = None) -> str:
    nonce = _new_admin_nonce(username)
    safe_message = f'<p class="notice">{html.escape(message)}</p>' if message else ""
    if preview:
        before, after = preview["before"], preview["after"]
        names = preview["new_companies"]
        company_list = "".join(f"<li>{html.escape(name)}</li>" for name in names) or "<li>None</li>"
        content = (
            f"<h2>Before vs. after</h2><table><thead><tr><th>Metric</th><th>Before</th><th>After</th><th>Change</th></tr></thead><tbody>"
            f"<tr><td>Total offers</td><td>{before['total_offers']}</td><td>{after['total_offers']}</td><td>{after['total_offers']-before['total_offers']:+d}</td></tr>"
            f"<tr><td>Unique placed students</td><td>{before['unique_placed_students']}</td><td>{after['unique_placed_students']}</td><td>{after['unique_placed_students']-before['unique_placed_students']:+d}</td></tr>"
            f"<tr><td>Distinct companies</td><td>{before['distinct_companies']}</td><td>{after['distinct_companies']}</td><td>{after['distinct_companies']-before['distinct_companies']:+d}</td></tr></tbody></table>"
            f"<h3>New companies ({len(names)})</h3><ul>{company_list}</ul>"
            f"<form method=\"post\" action=\"/admin/ingest/commit\"><input type=\"hidden\" name=\"nonce\" value=\"{html.escape(nonce)}\">"
            f"<input type=\"hidden\" name=\"staging_id\" value=\"{html.escape(preview['version_id'])}\">"
            "<button class=\"primary\" type=\"submit\">Confirm and activate this dataset</button></form>"
            "<p class=\"muted\">The live dataset remains active until you confirm.</p>"
        )
    else:
        content = (
            "<h2>Upload updated workbook</h2><p>Upload a workbook named Placements-Summary-YYYY-YY.xlsx. "
            "The existing workbook for that year will be replaced in a staging build.</p>"
            f"<form method=\"post\" action=\"/admin/ingest\" enctype=\"multipart/form-data\"><input type=\"hidden\" name=\"nonce\" value=\"{html.escape(nonce)}\">"
            "<input type=\"file\" name=\"workbook\" accept=\".xlsx\" required><button class=\"primary\" type=\"submit\">Validate and preview</button></form>"
        )
    return (
        "<!doctype html><html lang=\"en\"><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width\">"
        "<title>PlacementPulse Coordinator Upload</title><style>"
        "body{margin:0;background:#f4f3ff;color:#201d43;font:15px Inter,system-ui;padding:28px}"
        "main{max-width:760px;margin:5vh auto;padding:28px;border:1px solid #fff;border-radius:22px;background:rgba(255,255,255,.86);box-shadow:0 18px 50px #4338ca20;backdrop-filter:blur(18px)}"
        "h1{margin-top:0}p{line-height:1.6}.muted{color:#686583}.notice{color:#9a3412}form{display:flex;flex-wrap:wrap;gap:12px;align-items:center;margin:20px 0}"
        ".primary{border:0;border-radius:12px;padding:12px 18px;color:#fff;background:linear-gradient(120deg,#4338ca,#8b5cf6);font-weight:700;cursor:pointer}"
        "table{width:100%;border-collapse:collapse;margin:16px 0}th,td{text-align:left;padding:10px;border-bottom:1px solid #ddd}ul{columns:2}input[type=file]{max-width:100%}"
        "@media(max-width:600px){body{padding:12px}main{padding:18px}ul{columns:1}}</style><main><h1>PlacementPulse Coordinator</h1>"
        f"{safe_message}{content}</main></html>"
    )


@app.get("/admin/ingest", response_class=HTMLResponse)
def admin_ingest_page(username: str = Depends(_require_admin)) -> HTMLResponse:
    return HTMLResponse(_admin_page(username))


@app.post("/admin/ingest", response_class=HTMLResponse)
def admin_ingest_preview(
    workbook: UploadFile = File(...),
    nonce: str = Form(...),
    username: str = Depends(_require_admin),
) -> HTMLResponse:
    if not _check_admin_nonce(username, nonce):
        raise HTTPException(status_code=403, detail="The upload form expired. Reload it and try again.")
    try:
        content = workbook.file.read(25 * 1024 * 1024 + 1)
        with _active_data_lock:
            source_dir = app.state.source_dir
            expected_active_version = app.state.active_version_id
            current_charts = app.state.charts_data
            before_names = set(app.state.rankings_data.get("company_profiles", {}))
            before_summary = {
                "total_offers": sum(item["total_offers"] for item in current_charts["year_totals"]),
                "unique_placed_students": sum(item["unique_placed_students"] for item in current_charts["year_totals"]),
                "distinct_companies": len(before_names),
            }
        staged = prepare_staged_ingest(workbook.filename or "", content, source_dir, before_names)
        staged["before"] = {
            **before_summary,
        }
        staged["new_companies"] = staged["after"].pop("new_companies")
        staged["expected_active_version"] = expected_active_version
        app.state.pending_ingests[staged["version_id"]] = staged
        return HTMLResponse(_admin_page(username, "Staging build completed. Review the summary before activation.", staged))
    except (ValueError, FileNotFoundError) as exc:
        return HTMLResponse(_admin_page(username, str(exc)), status_code=400)
    except Exception:
        return HTMLResponse(_admin_page(username, "Staging failed. The live placement data was not changed."), status_code=500)


@app.post("/admin/ingest/commit", response_class=HTMLResponse)
def admin_ingest_commit(
    staging_id: str = Form(...),
    nonce: str = Form(...),
    username: str = Depends(_require_admin),
) -> HTMLResponse:
    if not _check_admin_nonce(username, nonce):
        raise HTTPException(status_code=403, detail="The confirmation form expired. Reload the upload page.")
    pending = app.state.pending_ingests.get(staging_id)
    if not pending:
        return HTMLResponse(_admin_page(username, "This staging build is missing or already activated."), status_code=404)
    if pending["expected_active_version"] != app.state.active_version_id:
        return HTMLResponse(_admin_page(username, "The live dataset changed after this preview. Upload again to review the latest diff."), status_code=409)
    try:
        from src.app.generator import PlacementGenerator
        from src.app.retriever import PlacementRetriever

        chunks = json.loads((pending["processed_dir"] / "chunks.json").read_text(encoding="utf-8"))
        next_retriever = PlacementRetriever(processed_dir=pending["processed_dir"], chroma_dir=pending["chroma_dir"])
        if next_retriever.collection.count() != len(chunks) or len(chunks) != pending["indexed_chunks"]:
            raise RuntimeError("Staged vector index and fact files do not match.")
        next_charts = json.loads((pending["processed_dir"] / "charts.json").read_text(encoding="utf-8"))
        next_rankings = json.loads((pending["processed_dir"] / "rankings.json").read_text(encoding="utf-8"))
        next_dept_rankings = _build_department_company_rankings(chunks)
        next_generator = PlacementGenerator()
        with _active_data_lock:
            if pending["expected_active_version"] != app.state.active_version_id:
                raise RuntimeError("The active dataset changed while confirming this upload.")
            activate_version(staging_id)
            app.state.active_version_id = staging_id
            app.state.source_dir = pending["workbooks_dir"]
            app.state.processed_dir = pending["processed_dir"]
            app.state.chroma_dir = pending["chroma_dir"]
            app.state.charts_data = next_charts
            app.state.rankings_data = next_rankings
            app.state.indexed_chunks = len(chunks)
            app.state.retriever = next_retriever
            app.state.generator = next_generator
            app.state.department_company_rankings = next_dept_rankings
            app.state.pending_ingests.pop(staging_id, None)
        return HTMLResponse(_admin_page(username, "Dataset activated. The API and in-memory BM25 index now use the new workbook."))
    except Exception:
        return HTMLResponse(_admin_page(username, "Activation failed. The previous active dataset remains selected."), status_code=500)


@app.get("/api/charts")
def get_charts() -> dict[str, Any]:
    """Return chart series, KPI totals, and top companies."""
    with _active_data_lock:
        charts = dict(app.state.charts_data)
        rankings = app.state.rankings_data
    charts["kpis"] = {
        "total_offers": sum(item["total_offers"] for item in charts["year_totals"]),
        "unique_placed_students": sum(
            item["unique_placed_students"] for item in charts["year_totals"]
        ),
        "distinct_companies": len(rankings["overall"]["companies_by_offers"]),
        "distinct_departments": len(charts["department_trends"]),
    }
    charts["top_companies"] = rankings["overall"]["companies_by_offers"][:10]
    total_offers = charts["kpis"]["total_offers"]
    charts["department_shares"] = [
        {
            "department": name,
            "total_offers": sum(row["total_offers"] for row in trend),
            "share_percent": round(sum(row["total_offers"] for row in trend) / total_offers * 100, 1) if total_offers else 0,
        }
        for name, trend in charts["department_trends"].items()
    ]
    return charts


@app.get("/api/rankings")
def get_rankings() -> dict[str, Any]:
    """Return pre-computed company and department rankings."""
    with _active_data_lock:
        rankings = dict(app.state.rankings_data)
        department_rankings = app.state.department_company_rankings
    rankings["by_department"] = department_rankings
    return rankings


@app.get("/api/comparisons")
def get_comparisons() -> dict[str, Any]:
    """Expose comparison-ready records sourced from the precomputed JSON assets."""
    with _active_data_lock:
        charts = app.state.charts_data
        rankings = app.state.rankings_data
    years = charts["years"]
    department_ratios = {
        item["department"]: item
        for item in charts.get("multi_offer_ratios", {}).get("by_department", [])
    }
    departments = {}
    for name, yearly in charts["department_trends"].items():
        ratio = department_ratios.get(name, {})
        peak = max(yearly, key=lambda item: item["total_offers"], default={})
        departments[name] = {
            "total_offers": ratio.get("total_offers", 0),
            "unique_placed_students": ratio.get("unique_placed_students", 0),
            "offers_per_placed_student": ratio.get("offers_per_placed_student", 0),
            "peak_year": peak.get("academic_year", "—"),
            "trend": yearly,
        }
    companies = {}
    for name, profile in rankings.get("company_profiles", {}).items():
        trend = []
        for year in years:
            year_data = rankings["by_year"][year]
            offers = next((item["total_offers"] for item in year_data["companies_by_offers"] if item["company"] == name), 0)
            unique = next((item["unique_placed_students"] for item in year_data["companies_by_unique_placed"] if item["company"] == name), 0)
            trend.append({"academic_year": year, "total_offers": offers, "unique_placed_students": unique})
        peak = max(trend, key=lambda item: item["total_offers"], default={})
        placed = profile.get("unique_placed_students", 0)
        companies[name] = {
            **profile,
            "offers_per_placed_student": round(profile.get("total_offers", 0) / placed, 3) if placed else 0,
            "peak_year": peak.get("academic_year", "—"),
            "trend": trend,
        }
    return {"years": years, "departments": departments, "companies": companies}


def _get_chat_runtime() -> tuple[Any, Any]:
    if app.state.retriever is None:
        with _runtime_lock:
            if app.state.retriever is None:
                from src.app.generator import PlacementGenerator
                from src.app.retriever import PlacementRetriever

                retriever = PlacementRetriever(
                    processed_dir=app.state.processed_dir,
                    chroma_dir=app.state.chroma_dir,
                )
                if retriever.collection.count() != app.state.indexed_chunks:
                    raise RuntimeError("The placement index does not match the data.")
                app.state.retriever = retriever
                app.state.generator = PlacementGenerator()
    return app.state.retriever, app.state.generator


def _handle_chat(query: str, language: str = "auto", on_token: Any = None) -> ChatResponse:
    from src.app.guardrails import check_input, verify_output
    from src.app.retriever import NOT_AVAILABLE_MSG, matching_retrieved_facts

    t0 = time.perf_counter()

    detected_kn = any(chr(0x0C80) <= char <= chr(0x0CFF) for char in query)
    response_language = "kn" if language == "kn" or (language == "auto" and (detected_kn or _looks_like_kanglish(query))) else "en"
    retriever, generator = _get_chat_runtime()
    canonical_query = query
    if detected_kn or language == "kn" or _looks_like_kanglish(query):
        canonical_query = generator.normalize_query(query)
        if canonical_query == query:
            if detected_kn:
                canonical_query = query
                for source, target in _KANNADA_REPLACEMENTS:
                    canonical_query = canonical_query.replace(source, target)
                if "CSE" in canonical_query.upper() and "4" in query and "trend" in canonical_query:
                    canonical_query = "How did CSE placements change over four years?"
                elif "2025-26" in query and "companies" in canonical_query:
                    canonical_query = "Which companies hired the most students in 2025-26?"
            else:
                canonical_query = query
                for source, target in _KANGGLISH_REPLACEMENTS:
                    canonical_query = re.sub(re.escape(source), target, canonical_query, flags=re.IGNORECASE)

    # Guardrails and retrieval operate on the canonical English intent.
    inp = check_input(canonical_query)
    if not inp.allowed:
        status = "not_available" if inp.reason == "unavailable_metric" else "blocked"
        return ChatResponse(
            query=query,
            status=status,
            answer=_localized_fallback(response_language) if status == "not_available" else inp.reply,
            facts_used=[],
            guardrail_reason=inp.reason,
            model_used="none",
            latency_ms=round((time.perf_counter() - t0) * 1000, 2),
        )

    # Phase 4: Deterministic hybrid retrieval
    retrieval = retriever.retrieve(canonical_query, top_k=settings.retrieval_top_k)

    # Phase 5: Grounded Groq generation
    gen = generator.generate(retrieval, on_token=on_token, language=response_language)
    facts = [hit.document for hit in retrieval.hits]

    if gen.error:
        # Retrieval is already deterministic and grounded. If both language-model
        # providers are unavailable, show only facts matching the parsed intent
        # instead of replacing a useful result with a transient-service error.
        fallback_hits = matching_retrieved_facts(retrieval) or retrieval.hits
        if fallback_hits:
            fallback_answer = "\n".join(hit.document for hit in fallback_hits)
            if response_language == "kn":
                fallback_answer = _translate_grounded_answer(fallback_answer) or fallback_answer
            fallback_out = verify_output(fallback_answer, retrieval)
            if fallback_out.passed:
                clean_fallback = fallback_out.answer
                suggestions = _suggestions(retrieval)
                if "FOLLOWUP:" in clean_fallback:
                    clean_fallback = clean_fallback.split("FOLLOWUP:", 1)[0]
                return ChatResponse(
                    query=query,
                    status="ok",
                    answer=clean_fallback.strip(),
                    facts_used=[hit.document for hit in fallback_hits],
                    guardrail_reason="llm_unavailable_grounded_fallback",
                    model_used="retrieved_facts",
                    latency_ms=round((time.perf_counter() - t0) * 1000, 2),
                    suggestions=suggestions,
                )
        return ChatResponse(
            query=query,
            status="error",
            answer=gen.answer,
            facts_used=facts,
            guardrail_reason="generation_error",
            model_used=gen.model_used,
            latency_ms=round((time.perf_counter() - t0) * 1000, 2),
        )

    # Phase 6: Post-LLM output guardrail
    generated_answer = gen.answer
    if response_language == "kn" and not any(0x0C80 <= ord(char) <= 0x0CFF for char in generated_answer):
        generated_answer = _translate_grounded_answer(generated_answer) or generated_answer
    out = verify_output(generated_answer, retrieval)
    used_retrieved_facts = False
    if not out.passed:
        fallback_hits = matching_retrieved_facts(retrieval)
        if fallback_hits:
            fallback_answer = "\n".join(hit.document for hit in fallback_hits)
            if response_language == "kn":
                fallback_answer = _translate_grounded_answer(fallback_answer) or fallback_answer
            fallback_out = verify_output(fallback_answer, retrieval)
            if fallback_out.passed:
                out = fallback_out
                used_retrieved_facts = True

    if not retrieval.matched or not out.passed or out.answer == NOT_AVAILABLE_MSG:
        return ChatResponse(
            query=query,
            status="not_available",
            answer=_localized_fallback(response_language) if response_language == "kn" and out.answer == NOT_AVAILABLE_MSG else out.answer,
            facts_used=facts,
            guardrail_reason=out.reason,
            model_used=gen.model_used,
            latency_ms=round((time.perf_counter() - t0) * 1000, 2),
        )

    clean_answer = out.answer
    suggestions = _suggestions(retrieval)
    if "FOLLOWUP:" in clean_answer:
        clean_answer = clean_answer.split("FOLLOWUP:", 1)[0]
    out_answer = clean_answer.strip()
    return ChatResponse(
        query=query,
        status="ok",
        answer=out_answer,
        facts_used=facts,
        guardrail_reason="retrieved_facts_fallback" if used_retrieved_facts else "ok",
        model_used="retrieved_facts" if used_retrieved_facts else gen.model_used,
        latency_ms=round((time.perf_counter() - t0) * 1000, 2),
        suggestions=suggestions,
    )


def _suggestions(retrieval: Any) -> list[str]:
    """Create clickable follow-ups solely from entities present in retrieved facts."""
    if not retrieval.matched:
        return []
    companies = list(dict.fromkeys(h.metadata.get("company") for h in retrieval.hits if h.metadata.get("company") not in (None, "ALL")))
    departments = list(dict.fromkeys(h.metadata.get("department") for h in retrieval.hits if h.metadata.get("department") not in (None, "ALL")))
    years = list(dict.fromkeys(h.metadata.get("academic_year") for h in retrieval.hits if h.metadata.get("academic_year") not in (None, "ALL")))
    options = []
    if companies and years:
        options.append(f"How many offers did {companies[0]} make in {years[0]}?")
    if departments and years:
        options.append(f"How many placements were recorded for {departments[0]} in {years[0]}?")
    if companies and departments and len(options) < 2:
        options.append(f"How many offers did {companies[0]} make for {departments[0]}?")
    if departments and not years and len(options) < 2:
        options.append(f"How many placements were recorded for {departments[0]}?")
    return options[:2]


_KANGGLISH_REPLACEMENTS = (
    ("yaava company", "which company"), ("yava company", "which company"),
    ("hechchu students", "most students"), ("students na hire", "students hired"),
    ("yestu", "how many"), ("kaleda 4 varshagalalli", "over four years"),
    ("placement trend", "placement trend"), ("placement", "placements"),
)
_KANNADA_REPLACEMENTS = (
    ("ಅತಿ ಹೆಚ್ಚು", "most"), ("ವಿದ್ಯಾರ್ಥಿಗಳನ್ನು", "students"), ("ವಿದ್ಯಾರ್ಥಿಗಳು", "students"),
    ("ನೇಮಿಸಿಕೊಂಡ", "hired"), ("ಕಂಪನಿಗಳು", "companies"), ("ಕಂಪನಿ", "company"),
    ("ಯಾವುವು", "which"), ("ಕಳೆದ", "last"), ("ವರ್ಷಗಳಲ್ಲಿ", "years"),
    ("ವಿಭಾಗದ", "department"), ("ಪ್ಲೇಸ್‌ಮೆಂಟ್", "placement"), ("ಟ್ರೆಂಡ್", "trend"), ("ಹೇಗಿದೆ", "how"),
)


def _looks_like_kanglish(query: str) -> bool:
    lowered = query.casefold()
    return bool(re.search(
        r"\b(yava|yaava|yavudu|hechchu|hecchu|yestu|eshtu|hegide|ralli|varshagalalli|ati)\b|students\s+na\s+hire",
        lowered,
    ))


def _localized_fallback(language: str) -> str:
    return (_translate_grounded_answer("Not available in the placement data") or "Not available in the placement data") if language == "kn" else "Not available in the placement data"

@app.post("/translate-kn")
def translate_to_kannada(payload: TranslateRequest) -> dict[str, str]:
    """Translate an already-grounded English answer; cache by exact source text."""
    translated = _translate_grounded_answer(payload.english_answer)
    if not translated:
        raise HTTPException(status_code=503, detail="Kannada translation is unavailable right now.") from None
    return {"kannada_answer": translated}


@app.post("/transcribe")
async def transcribe_audio(request: Request) -> dict[str, str]:
    """Transcribe short browser audio in memory; never persist or log audio bytes."""
    content_type = request.headers.get("content-type", "audio/webm").split(";", 1)[0]
    if content_type not in {"audio/webm", "audio/wav", "audio/x-wav", "audio/ogg", "audio/mp4"}:
        raise HTTPException(status_code=415, detail="Use webm, wav, ogg, or mp4 audio.")
    audio = await request.body()
    if not audio:
        raise HTTPException(status_code=400, detail="Audio is empty.")
    if len(audio) >= 2 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Audio recording is too large.")
    try:
        duration_ms = int(request.headers.get("x-audio-duration-ms", "0"))
    except ValueError:
        duration_ms = 0
    if duration_ms <= 0 or duration_ms > 25_000:
        raise HTTPException(status_code=413, detail="Audio must be 25 seconds or shorter.")
    if content_type in {"audio/wav", "audio/x-wav"}:
        try:
            with wave.open(io.BytesIO(audio), "rb") as wav:
                if wav.getnframes() / max(wav.getframerate(), 1) > 25:
                    raise HTTPException(status_code=413, detail="Audio must be 25 seconds or shorter.")
        except wave.Error:
            raise HTTPException(status_code=400, detail="Invalid WAV audio.") from None
    try:
        client = _get_chat_runtime()[1]._get_client()
        extension = {
            "audio/wav": "wav", "audio/x-wav": "wav", "audio/mp4": "mp4",
            "audio/ogg": "ogg", "audio/webm": "webm",
        }[content_type]
        result = client.audio.transcriptions.create(
            file=("placement-audio." + extension, audio),
            model="whisper-large-v3-turbo",
            prompt="MIT Mysore, CSE, ECE, ISE, Civil, Mechanical, AI, DS, CSBS, BCA, MCA, MBA, placements, offers",
            response_format="json",
        )
        return {"text": str(result.text)}
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=503, detail="Speech transcription is unavailable right now.") from None


@app.post("/tts")
async def text_to_speech(payload: TTSRequest) -> StreamingResponse:
    """Stream Edge neural speech directly to the browser as MP3."""
    voices = {
        ("kn", "female"): "kn-IN-SapnaNeural", ("kn", "male"): "kn-IN-GaganNeural",
        ("en", "female"): "en-IN-NeerjaNeural", ("en", "male"): "en-IN-PrabhatNeural",
    }
    clean_text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", payload.text)
    clean_text = re.sub(r"(?m)^\s*[-*#>]+\s*|[*_`#]", "", clean_text).strip()
    if not clean_text:
        raise HTTPException(status_code=422, detail="Text must contain readable content.")
    try:
        import edge_tts
    except ImportError:
        raise HTTPException(status_code=503, detail="Speech synthesis is not installed.") from None

    try:
        communicator = edge_tts.Communicate(clean_text, voices[(payload.lang, payload.selected_gender)])
        audio_chunks = [part["data"] async for part in communicator.stream() if part.get("type") == "audio"]
    except Exception:
        raise HTTPException(status_code=503, detail="Speech synthesis service is unavailable right now.") from None
    if not audio_chunks:
        raise HTTPException(status_code=503, detail="Speech synthesis returned no audio.")
    return StreamingResponse(iter(audio_chunks), media_type="audio/mpeg", headers={"Cache-Control": "no-store"})


def _redis_command(*args: Any) -> Any:
    if not (settings.upstash_url and settings.upstash_token):
        return None
    try:
        response = __import__("httpx").post(
            settings.upstash_url, headers={"Authorization": f"Bearer {settings.upstash_token}"}, json=list(args), timeout=3
        )
        response.raise_for_status()
        return response.json().get("result")
    except Exception:  # Redis is optional; local and API operation continue without it.
        return None


@app.post("/chat")
@app.post("/api/chat")
def chat_endpoint(payload: ChatRequest, request: Request) -> StreamingResponse:
    """Stream answer text as SSE and finish with structured response metadata."""
    question = payload.question_text()
    if settings.upstash_url and settings.upstash_token:
        ip = request.client.host if request.client else "unknown"
        bucket = int(time.time() // 60)
        count = int(_redis_command("INCR", f"pp:rate:{ip}:{bucket}") or 0)
        if count == 1:
            _redis_command("EXPIRE", f"pp:rate:{ip}:{bucket}", 65)
        if count > 20:
            raise HTTPException(status_code=429, detail="Rate limit exceeded. Try again in a minute.")
    with _active_data_lock:
        retriever, _ = _get_chat_runtime()
        parsed = retriever.parse_query(question)
    normalized = json.dumps(["bilingual-v2", parsed.years, parsed.departments, parsed.companies, payload.language, hashlib.sha256(re.sub(r"\s+", " ", question.lower()).strip().encode()).hexdigest()], separators=(",", ":"))
    cache_key = "pp:chat:" + hashlib.sha256(normalized.encode()).hexdigest()
    cached = _redis_command("GET", cache_key) if settings.upstash_url and settings.upstash_token else None
    def events():
        # Relay live Groq deltas from a worker thread while retrieval/generation runs.
        result = ChatResponse.model_validate_json(cached) if cached else None
        if result is None:
            pending: Queue[Any] = Queue()
            def run_chat() -> None:
                try:
                    with _active_data_lock:
                        completed = _handle_chat(question, language=payload.language, on_token=lambda token: pending.put(("token", token)))
                    if settings.upstash_url and settings.upstash_token:
                        _redis_command("SET", cache_key, completed.model_dump_json(), "EX", 86400)
                    pending.put(("done", completed))
                except Exception as exc:  # noqa: BLE001
                    pending.put(("error", str(exc)))
                finally:
                    pending.put(("stop", None))
            Thread(target=run_chat, daemon=True).start()
            while True:
                kind, item = pending.get()
                if kind == "stop":
                    break
                if kind == "token":
                    yield "data: " + json.dumps({"reset": True} if item is None else {"token": item}) + "\n\n"
                elif kind == "done":
                    result = item
                elif kind == "error":
                    result = ChatResponse(query=question, status="error", answer="PlacementPulse could not complete this request.", facts_used=[], guardrail_reason="request_error", model_used="none", latency_ms=0)
        if result is None:
            result = ChatResponse(query=question, status="error", answer="PlacementPulse could not complete this request.", facts_used=[], guardrail_reason="request_error", model_used="none", latency_ms=0)
        has_kn_answer = any(chr(0x0C80) <= char <= chr(0x0CFF) for char in result.answer)
        result.language = "kn" if has_kn_answer else "en"
        if cached:
            for start in range(0, len(result.answer), 32):
                yield "data: " + json.dumps({"token": result.answer[start:start + 32]}) + "\n\n"
        yield "event: done\ndata: " + result.model_dump_json() + "\n\n"
    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

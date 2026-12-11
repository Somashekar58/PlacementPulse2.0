# PlacementPulse — Implementation Plan

> Step-by-step build plan for the MIT Mysore Placement Assistant. Based on `docs/architecture.md` and `docs/problemStatement.md`. Every tool and model used is **free**.

---

## 1. Phase Overview

```mermaid
flowchart LR
    subgraph OFF["Offline Ingestion"]
        P0["Phase 0<br/>Setup"] --> P1["Phase 1<br/>Load and clean"]
        P1 --> P2["Phase 2<br/>Chunking"]
        P2 --> P3["Phase 3<br/>Embeddings and<br/>vector DB"]
    end

    subgraph ON["Online Retrieval"]
        P4["Phase 4<br/>Retrieval"] --> P5["Phase 5<br/>Generation<br/>with Groq"]
        P5 --> P6["Phase 6<br/>Guardrails"]
        P6 --> P7["Phase 7<br/>UI"]
    end

    subgraph REL["Release"]
        P8["Phase 8<br/>Testing"] --> P9["Phase 9<br/>Deploy on Render"]
    end

    P3 --> P4
    P7 --> P8
```

| Phase | Name | Part |
| :---: | :--- | :--- |
| 0 | Setup | Offline |
| 1 | Load and clean the data | Offline |
| 2 | Chunking | Offline |
| 3 | Embeddings and vector database | Offline |
| 4 | Retrieval | Online |
| 5 | Generation with Groq | Online |
| 6 | Guardrails | Online |
| 7 | UI | Online |
| 8 | Testing | Release |
| 9 | Deploy on Render | Release |

## 2. Free Tools and Models

| Layer | Free choice | Notes |
| :--- | :--- | :--- |
| Language | Python 3.11 | |
| Data | `pandas`, `openpyxl` | Read and clean the `.xlsx` files |
| Embedding model | `BAAI/bge-small-en-v1.5` via **FastEmbed** | Small ONNX model, runs on CPU, no PyTorch |
| Vector database | **ChromaDB** (local, persistent) | Stored on disk |
| LLM | **Groq free tier**: `openai/gpt-oss-20b` (default), `llama-3.1-8b-instant` (fallback) | Runs remotely via HTTPS (0 MB local RAM) |
| Backend | **FastAPI** + Uvicorn | |
| Frontend | HTML, CSS, JavaScript, **Chart.js** (CDN) | Glassmorphism styling |
| Testing | `pytest` | |
| Hosting | **Render free web service** | Free tier sleeps when idle and has limited memory |

## 3. Target Folder Structure

```text
Placementpulse/
├── data/                      # 4 Excel workbooks + processed/ + chroma/
│   ├── processed/             # placements_clean.json, chunks.json, facts.jsonl, rankings.json, charts.json
│   └── chroma/                # Persistent ChromaDB vector store
├── docs/                      # problemStatement.md, architecture.md, implementation.md, edgecases.md
├── src/
│   ├── ingest/
│   │   ├── clean_data.py      # Phase 1: load, clean, normalize, anonymize
│   │   ├── chunk_data.py      # Phase 2: stats, rankings, charts, atomic fact chunks
│   │   └── build_index.py     # Phase 3: FastEmbed + ChromaDB index
│   ├── app/
│   │   ├── config.py          # Phase 0: paths, free-tier model names, env validation
│   │   ├── retriever.py       # Phase 4: 4-stage deterministic hybrid retrieval
│   │   ├── generator.py       # Phase 5: Groq free-tier grounded generation
│   │   ├── guardrails.py      # Phase 6: input/output privacy, math & scope checks
│   │   └── main.py            # Phase 7: FastAPI app
├── ui/
│   ├── index.html             # Phase 7: dashboard markup and styling
│   └── app.js                 # Phase 7: live API client
├── tests/                     # Phase 0–8 pytest suite
├── requirements.txt
├── .env.example
├── .gitignore
└── render.yaml                # Phase 9
```

---

## Phase 0 — Setup

**Task**
1. Create the repository layout from section 3.
2. Create a Python 3.11 virtual environment.
3. Write `requirements.txt`: `pandas`, `openpyxl`, `fastembed`, `chromadb`, `groq`, `fastapi`, `uvicorn`, `python-dotenv`, `pytest`.
4. Create `.env.example` with `GROQ_API_KEY=` and `.gitignore` with `.env`, `venv/`, `__pycache__/`.
5. Get a free Groq API key and store it in `.env`.
6. Copy the 4 workbooks into `data/`.
7. Write `config.py` with file paths, model names and the canonical department mapping.

**Goal**
A clean, reproducible project where every later phase can run.

**Exit Criteria**
- `pip install -r requirements.txt` succeeds on Python 3.11.
- `.env` is listed in `.gitignore` and the API key is not in the repository.
- A test Groq call returns a response.
- All 4 `.xlsx` files are present in `data/`.

---

## Phase 1 — Load and Clean the Data

**Task**
1. Read each workbook with the banner and blank rows skipped (header is row 2).
2. Add a `year` column (`2022–23`, `2023–24`, `2024–25`, `2025–26`).
3. Map every raw `Department` label to its canonical label, including `EC` to `ECE`, `AI` and `CSE-AI` to `AI`, `DS` and `CSDS` to `DS`, `CSBS`, `CB` and `BS` to `CSBS`, and `BCA` kept separate.
4. Normalize company names (case, whitespace, legal suffixes such as `Pvt Ltd`).
5. Combine all years into one table.
6. Keep `Student Name` in memory only, for deduplication in Phase 2.
7. Report any unmapped department or company label.

**Goal**
One clean table of offer records with consistent departments, companies and years.

**Exit Criteria**
- Offer rows per year are 348, 233, 379 and 604 (1,564 total).
- Canonical departments are 7, 7, 7 and 11 for the four years.
- Offer rows per department match the table in `architecture.md`.
- No unmapped department labels remain, and no empty company names.
- `EC` and `ECE` appear as a single department.

---

## Phase 2 — Chunking

**Chosen Strategy (Free Hybrid Model): Hybrid Atomic Fact-Sentence Chunking + Scalar Metadata**
- Rather than fixed-size text chunking (which splits tables mid-thought and forces the LLM to count at query time) or raw-row chunking (which violates the zero-AI-math rule), every pre-calculated statistical unit is emitted as **one self-contained atomic fact sentence** paired with **ChromaDB-safe scalar metadata** (`chunk_id`, `fact_type`, `academic_year`, `department`, `company`, `total_offers`, `unique_placed_students`, `word_count`).
- All chunks stay well under `BAAI/bge-small-en-v1.5`'s 512-token limit (`max_words_per_chunk <= 100`), enabling Phase 4 to combine **semantic vector search** (FastEmbed ONNX, free) with **exact metadata filtering** (`where=` clauses in ChromaDB, free).
- All numbers are calculated deterministically in Python (`src/ingest/chunk_data.py`), so the LLM never calculates anything.

**Task**
1. Compute, for **total offers** (row count) and **unique placed students** (deduplicated by `student_uid` and department within each year):
   - Overall 4-year summary and year-by-year totals (`overall_summary`, `year_summary`).
   - Department-wise totals and 4-year trends (`branch_overall`, `branch_trend`, `branch_year`).
   - Company-wise totals: overall, per year, and per department by year (`company_overall`, `company_year`, `company_branch_year`).
   - Pre-computed company-wise and department-wise rankings (`top_recruiters`), plus dataset scope/definition chunks (`dataset_meta`).
2. Turn each statistic into one standalone, year-explicit fact sentence that keeps `total_offers` and `unique_placed_students` distinct.
3. Attach ChromaDB-safe scalar metadata (`str`, `int` only — no `None` values) to every chunk.
4. Keep all PII (`Student Name`) completely excluded from every output file.
5. Save all outputs to `data/processed/`:
   - `data/processed/chunks.json` (all atomic fact chunks + metadata)
   - `data/processed/facts.jsonl` (JSONL export of all chunks for line-by-line review)
   - `data/processed/rankings.json` (company and department rankings by offers and unique placed students)
   - `data/processed/charts.json` (year-wise and branch-wise trend series for dashboard charts)
   - `data/processed/chunking_report.json` (chunk counts, max/avg word counts, and coverage summary)

**Goal**
A complete set of deterministic, PII-free atomic fact chunks in `data/processed/`, plus pre-computed rankings and chart data for the dashboard.

**Exit Criteria**
- Clean offer rows per year (`347`, `232`, `379`, `602` = `1,560` total after dropping 2 null-company rows and 2 exact duplicates) and unique placed students (`309`, `217`, `330`, `519` = `1,375` total) match `cleaning_report.json`.
- Every fact states its academic year(s) and never conflates offers with unique placed students.
- Zero student names or PII appear in `chunks.json`, `facts.jsonl`, `rankings.json`, or `charts.json`.
- Sum of department offers equals the year total for every academic year.
- `chunks.json`, `facts.jsonl`, `rankings.json`, `charts.json`, and `chunking_report.json` are all created in `data/processed/` and verified by `tests/test_phase2_chunking.py`.

---

## Phase 3 — Embeddings and Vector Database

**Chosen Stack (Free, Local CPU, Zero PyTorch, < 512 MB RAM)**
- **Embedding Model:** `BAAI/bge-small-en-v1.5` via **FastEmbed** (ONNX Runtime CPU, 384 dimensions, MIT license, no PyTorch, no API key required).
- **Vector Database:** **ChromaDB** (local persistent SQLite + HNSW with `hnsw:space: cosine`, Apache 2.0), persisted inside **`data/chroma/`** (collection: `placement_pulse_facts`).

**Task**
1. Load `BAAI/bge-small-en-v1.5` using `fastembed.TextEmbedding` with local model caching (`.model_cache/`).
2. Embed all **892** atomic fact chunks from `data/processed/chunks.json` in batches on CPU.
3. Create a persistent ChromaDB collection (`placement_pulse_facts`) in **`data/chroma/`** with `hnsw:space: cosine`.
4. Store each chunk's `chunk_id`, embedding vector, document text, and ChromaDB-safe scalar metadata (`fact_type`, `academic_year`, `department`, `company`, `total_offers`, `unique_placed_students`, `word_count`).
5. Implement `src/ingest/build_index.py` with `--rebuild` support and save build metrics to `data/processed/index_report.json`.
6. Verify persistence across fresh client restarts, metadata filtering (`academic_year`, `department`, `company`), and test searches (e.g., `"ECE placements 2023-24"`).

**Goal**
A persistent, local, zero-cost searchable knowledge base in `data/chroma/` that fits comfortably inside Render's 512 MB RAM free tier.

**Exit Criteria**
- `data/chroma/` exists on disk and ChromaDB `collection.count()` equals `892` (matching `data/processed/chunks.json`).
- Re-opening `chromadb.PersistentClient(path="data/chroma")` loads all `892` vectors without re-embedding.
- Test searches return the right facts in the top results.
- Metadata filters (`where=`) on `academic_year`, `department`, and `company` work accurately.
- `tests/test_phase3_vector_db.py` passes completely.

---

## Phase 4 — Retrieval

**Chosen Strategy: 4-Stage Deterministic Hybrid Retrieval (No LLM, Zero Cost, < 1s Runtime)**
1. **Stage 1 — Rule & Catalog Entity Parser (`parse_query`):** Detects academic years (`2022-23`..`2025-26`, `24-25`, en-dash variants), canonical departments & aliases (`EC` → `ECE`, `Comp Sci` → `CSE`, `Mech` → `Mechanical`, etc.), canonical companies (212-company catalog), `fact_type` intent (`top_recruiters`, `branch_trend`, `branch_year`, `company_branch_year`, `year_summary`, `overall_summary`, `dataset_meta`), and unavailable metrics/out-of-range years/unknown companies.
2. **Stage 2 — ChromaDB Metadata Pre-Filtered Vector Search (`where=`):** Embeds the query with `FastEmbed` (`BAAI/bge-small-en-v1.5`, ONNX CPU) and queries `placement_pulse_facts` in `data/chroma/` using `$and` / `$eq` / `$in` metadata filters.
3. **Stage 3 — Similarity Thresholding & Verification:** Scores each hit (`similarity = 1 - cosine_distance`), enforces a minimum similarity cutoff, and verifies requested entities.
4. **Stage 4 — Explicit Zero-Match Handling:** When `0` hits pass or an unavailable metric / unknown company / out-of-range year is requested, returns `matched=False`, `hits=[]`, and `"Not available in the placement data"` without falling back to unrelated chunks.

**Task**
1. Implement `src/app/retriever.py` with `parse_query()`, `PlacementRetriever.retrieve(query, top_k=5)`, and deterministic scoring.
2. Support multi-branch comparisons (e.g., *"Compare CSE and ECE across all four years"*), `"EC"` → `"ECE"` alias mapping, and top-recruiter routing.
3. Add `tests/test_phase4_retrieval.py` covering ranking, 4-year trends, alias mapping, unknown companies, unavailable metrics (salary/percentage), and latency (`< 1s` warm).

**Goal**
For any placement question, deterministically retrieve the exact top-K pre-calculated facts needed to answer it—or explicitly report `"Not available in the placement data"` when nothing matches.

**Exit Criteria**
- *"Which company hired the most CSE students in 2024–25?"* retrieves `CSE` + `2024-25` facts in the top results.
- *"How did ECE placements change over four years?"* retrieves the `ECE` four-year `branch_trend` fact.
- Questions using `EC` retrieve `ECE` facts.
- Unknown companies (e.g., *"Google"*) or unavailable metrics (e.g., salary, placement percentage) return `matched=False`, `hits=[]`, and `"Not available in the placement data"`.
- Warm retrieval takes under 1 second per question and `tests/test_phase4_retrieval.py` passes completely.

---

## Phase 5 — Generation with Groq

**Task**
1. Write the system prompt for the Groq model, with these rules:
   - Use only the retrieved facts.
   - Never calculate, add, average or estimate.
   - Always state the academic year(s).
   - Keep offers and unique placed students separate.
   - If the facts do not answer the question, reply exactly `"Not available in the placement data"`.
   - Never mention student names.
2. Build the prompt from the question and the numbered retrieved facts.
3. Call Groq free tier with `openai/gpt-oss-20b` (`temperature=0.2`, `max_tokens=500`).
4. Fall back to `llama-3.1-8b-instant`, or return a clear friendly error, when rate limits or errors occur.
5. Return the answer together with the facts used.

**Goal**
Short, accurate, year-explicit answers written only from retrieved facts.

**Exit Criteria**
- Every number in an answer appears in a retrieved fact.
- Every answer names its academic year(s).
- Offers and unique placed students are not confused in any test answer.
- If generation refuses or the output guardrail rejects an answer despite intent-matching retrieved facts, return those facts verbatim; otherwise missing data returns exactly `"Not available in the placement data"`.
- Groq errors and rate limits produce a friendly message, not a crash.
- Typical response time is under 3 seconds.

---

## Phase 6 — Guardrails

**Chosen Design: Two-Boundary Plain-Python Guardrails + System Prompt (Zero Extra Libraries, Zero Paid Services)**
- Uses only Python standard library (`re`, `dataclasses`) paired with `SYSTEM_PROMPT` in `src/app/generator.py` — adding **0 MB** RAM and **0** external dependencies.
  1. **Pre-Retrieval Input Gate (`check_input`):** Runs before embedding/ChromaDB/Groq to block empty/noise inputs, prompt-injection/secret exfiltration, student PII requests, external-college or off-topic questions, and unavailable metrics (salary/CTC/percentage/CGPA/role/location → exact `"Not available in the placement data"`).
  2. **Post-LLM Output Gate (`verify_output`):** Runs after Groq generation to verify every number in the answer appears in the retrieved facts, ensure academic year(s) are stated, enforce `"Not available in the placement data"` on zero-match retrieval, and scrub any accidental secret or PII pattern.

**Task**
1. Implement `src/app/guardrails.py` with `check_input(query)` and `verify_output(answer, retrieval)`.
2. Enforce all 10 guardrails from `docs/problemStatement.md` without external guardrail libraries or paid APIs.
3. Add `tests/test_phase6_guardrails.py` testing PII refusal, prompt-injection defense, external-college & off-topic refusal, unavailable metrics (`"Not available in the placement data"`), invented-number blocking, and missing-year rejection.

**Goal**
The assistant stays strictly inside the MIT Mysore dataset, protects student privacy, and never invents numbers.

**Exit Criteria**
- All 10 guardrails from `docs/problemStatement.md` have a matching check in `src/app/guardrails.py` + `SYSTEM_PROMPT`.
- PII requests, prompt-injection attempts, external-college questions, and off-topic questions are all refused politely without calling Groq.
- *"What is the placement percentage?"* and salary/CTC queries return `"Not available in the placement data"` verbatim.
- An LLM answer containing an invented number or missing academic year is blocked by `verify_output()` in `tests/test_phase6_guardrails.py`.

---

## Phase 7 — UI & FastAPI Backend

**Task**
1. Implement `src/app/main.py` as the FastAPI server:
   - `GET /` serves `ui/index.html`; `GET /app.js` serves the same-origin UI client.
   - `POST /chat` and `/api/chat` run the Phase 6 → Phase 4 → Phase 5 → Phase 6 pipeline.
   - `GET /api/charts` and `/api/rankings` serve the PII-free precomputed data.
   - `GET /health` reports index status for Render.
2. Connect `ui/index.html` and `ui/app.js` to these endpoints without changing the existing visual design:
   - Load KPIs, charts, ticker and rankings from the live APIs; do not show fabricated starter totals or answers.
   - Send typed questions and all 4 example prompts to `/chat`; show each returned answer and `facts_used` in the existing answer/fact-card layout.
   - Keep service/generation failures distinct from the valid `"Not available in the placement data"` response.
3. Configure `render.yaml` to install dependencies, use the committed ChromaDB without rebuilding it, run one Uvicorn worker on `0.0.0.0:$PORT`, and health-check `/health`. Load the embedding model lazily on the first valid chat request.
4. Add `tests/test_phase7_ui_api.py` for dashboard endpoints, UI integration, chat aliases, guardrails and generation failures.

**Goal**
A clear, attractive dashboard where users can chat, see charts and browse rankings.

**Exit Criteria**
- The 4 example questions work with one click.
- All 4 charts and both ranking tables load from the live API data.
- Offers and unique placed students are shown separately everywhere.
- The layout works at phone width and desktop width.
- Errors, loading and the missing-data state all display correctly.

---

## Phase 8 — Testing

**Task**
1. Write `pytest` tests for:
   - **Ingestion:** row counts, department mapping (including `EC` to `ECE`), company normalization, offers vs. unique placed.
   - **Privacy:** no student names in facts, JSON files or ChromaDB.
   - **Retrieval:** correct facts for company, department, year and trend questions.
   - **Guardrails:** PII refusal, injection refusal, external-college refusal, missing metric.
   - **API:** `/chat`, `/api/charts`, `/api/rankings`, `/health`.
2. Write at least 12 scenario tests, including:
   - Top recruiting companies per year.
   - Four-year department trend.
   - Offers vs. unique placed students.
   - PII refusal.
   - Missing percentage.
   - External college refusal.
3. Check manually that each answer states its year and uses only retrieved numbers.

**Goal**
Proof that the system is correct, private and safe before release.

**Exit Criteria**
- All `pytest` tests pass.
- All 12+ scenario tests pass.
- No test finds student names in any output.
- Manual review finds no invented numbers.

---

## Phase 9 — Deploy on Render

**Task**
1. Push the project to GitHub without `.env` and without the API key.
2. Commit the existing ChromaDB directory as-is plus the PII-free `data/processed/chunks.json`, `charts.json`, and `rankings.json`. Keep source workbooks containing student names and `.env` out of the repository. Do not rebuild the index during deployment.
3. Configure the Render service in `render.yaml`:
   - Runtime: Python 3.11.
   - Build command: `pip install --no-cache-dir -r requirements.txt`.
   - Start command: `uvicorn src.app.main:app --host 0.0.0.0 --port $PORT --workers 1`.
   - Health check path: `/health`.
4. Add `GROQ_API_KEY` as a secret environment variable in Render.
5. Keep one worker and load the CPU embedding model on the first valid chat request to fit the free memory limit. Health and dashboard endpoints must remain light.
6. Deploy and test the public URL.
7. Note that the free service sleeps when idle, so the first request after a pause is slow.

**Goal**
A publicly available, working PlacementPulse app.

**Exit Criteria**
- The public Render URL loads the dashboard.
- Chat answers, charts and rankings work on the live site.
- The API key is not visible in the repository or the browser.
- The app starts within the free memory limit.
- The 4 example questions and the key test scenarios pass on the live site.

---

## Final Definition of Done

- All 4 years (`2022–23` to `2025–26`) are processed and every statistic is computed in Python.
- Fact sentences are stored in ChromaDB and retrieved accurately.
- The LLM never does math and never reveals student PII.
- Missing data returns `"Not available in the placement data"` exactly.
- Charts and company-wise and department-wise rankings display correctly.
- All tests pass and the app is live on a public Render URL.

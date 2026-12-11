# PlacementPulse — Architecture

> **MIT Mysore Placement Assistant**: a RAG chatbot over four academic years (`2022–23` to `2025–26`) of Maharaja Institute of Technology Mysore placement data. Built with **free tools only**. Derived from `docs/problemStatement.md`.

---

## 1. System Overview

The system is split into two independent stages so that **no numerical computation happens at query time**.

| Stage | Runs when | Purpose | Output |
| :--- | :--- | :--- | :--- |
| **1. Offline Ingestion** | Once, before deployment (and whenever data changes) | Load, clean, deduplicate, compute every statistic, write fact sentences, embed and store them | ChromaDB store and ranking/chart JSON files |
| **2. Online Retrieval** | On every user question | Check guardrails, parse entities, retrieve facts, let the LLM format them | Grounded, year-explicit answer and UI data |

```mermaid
flowchart LR
    subgraph OFFLINE["1. Offline Ingestion - Python"]
        A["Excel files<br/>4 workbooks"] --> B["Clean and normalize"]
        B --> C["Compute statistics"]
        C --> D["Fact sentences<br/>and metadata"]
        D --> E["Embed and persist"]
    end

    subgraph STORE["Persistent Local Store"]
        F[("ChromaDB<br/>fact vectors")]
        G["Ranking and chart<br/>JSON files"]
    end

    subgraph ONLINE["2. Online Retrieval - FastAPI and Groq"]
        H["User question"] --> I["Guardrails<br/>and entity parse"]
        I --> J["Retrieve top-K facts"]
        J --> K["LLM formats<br/>retrieved facts only"]
        K --> L["Final answer"]
    end

    E --> F
    C --> G
    F -->|"similarity search"| J
    G -->|"dashboard data"| M["Charts and rankings UI"]
```

### Core Design Rules

- All numbers (totals, unique placed students, offers, rankings, trends) are computed **deterministically in Python during offline ingestion**.
- The **LLM never performs math**. It only interprets the question and formats retrieved facts.
- `Student Name` is used **in memory only** for deduplication and is never stored or returned.
- Offers and unique placed students are always kept separate.

### Target Users

- MIT Mysore students seeking placement insights and preparing for campus drives.
- Faculty and placement coordinators reviewing historical recruitment trends.
- Anyone exploring historical placement patterns at MIT Mysore.

---

## 2. Data Source & Verified Schema

### 2.1 Workspace Layout

```text
Placementpulse/
├── data/
│   ├── Placements-Summary-2022-23.xlsx   # 348 rows
│   ├── Placements-Summary-2023-24.xlsx   # 233 rows
│   ├── Placements-Summary-2024-25.xlsx   # 379 rows
│   └── Placements-Summary-2025-26.xlsx   # 604 rows
└── docs/
    ├── problemStatement.md
    └── architecture.md                   # This document
```

### 2.2 Workbook Layout

All four workbooks share the same layout:

- **Row 0:** Institution banner (`Maharaja Institute of Technology Mysore `)
- **Row 1:** Blank separator row
- **Row 2:** Header row (`Sl. No.`, `Student Name`, `Department`, `Company Name`)
- **Rows 3+:** One row per offer. A student with multiple offers appears in multiple rows.

### 2.3 Workbook Breakdown

| File | Academic Year | Sheet Name | Offer Rows | Unique `(Student, Dept)` | Multi-Offer Students | Distinct Raw Companies | Raw Dept Labels | Canonical Depts |
| :--- | :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `Placements-Summary-2022-23.xlsx` | `2022–23` | `Placements 2022-23` | 348 | 310 | 30 | 62 | 7 | 7 |
| `Placements-Summary-2023-24.xlsx` | `2023–24` | `Placements` | 233 | 218 | 14 | 61 | 7 | 7 |
| `Placements-Summary-2024-25.xlsx` | `2024–25` | `Placements` | 379 | 331 | 39 | 42 | 10 | 7 |
| `Placements-Summary-2025-26.xlsx` | `2025–26` | `Placements` | 604 | 523 | 66 | 88 | 21 | 11 |
| **Total** | **4 Years** | — | **1,564** | **1,382** | **149** | — | — | — |

> [!IMPORTANT]
> **Offers vs. Unique Placed Students:** Each row is one **job offer**, not necessarily a unique student. Ingestion must compute both `total_offers` (row count) and `unique_placed_students` (deduplicated by `(Student Name, Department)` within each year) and never conflate them.
> After Phase 1 cleaning (`2` null-company rows dropped in `2022–23`/`2023–24` and `2` exact duplicates removed in `2025–26`), the clean dataset has **1,560 offers** (`347`, `232`, `379`, `602`) and **1,375 unique placed students** (`309`, `217`, `330`, `519`), with canonical department code `CIVIL`.

### 2.4 Fields Not Present in the Dataset

- No USNs, emails, phone numbers, or CGPA.
- No salary, CTC or package figures.
- No total eligible or registered student counts, so **placement percentages cannot be calculated**.
- No job roles, work locations, or internship/full-time flags.
- Any query for these must return exactly: `"Not available in the placement data"`.

---

# Part A — Offline Ingestion

Runs once in Python. No LLM is involved. Every number the system will ever state is produced here.

## 3. Offline Pipeline

```mermaid
flowchart TD
    A["Load 4 Excel files<br/>pandas and openpyxl"] --> B["Skip banner and blank rows<br/>use row 2 as header"]
    B --> C["Normalize departments<br/>canonical mapping"]
    C --> D["Normalize company names<br/>case, whitespace, suffixes"]
    D --> E["Deduplicate in memory<br/>by student name and dept"]
    E --> F["Drop student names<br/>no PII beyond this point"]
    F --> G["Compute statistics<br/>offers and unique placed"]
    G --> H["Generate fact sentences<br/>with metadata"]
    G --> I["Write ranking and<br/>chart JSON files"]
    H --> J["Embed with FastEmbed<br/>bge-small-en-v1.5"]
    J --> K[("Persist in ChromaDB")]
```

### 3.1 Load, Clean and Validate (Phase 1)

1. Read each workbook with `pandas` and `openpyxl`, skipping the banner and blank rows.
2. Map every raw `Department` label to a canonical label (section 3.2).
3. Normalize company names so cross-year trends aggregate correctly (section 3.3).
4. Validate row counts against the table in section 2.3.

### 3.2 Department Normalization

Raw `Department` values vary across years and must be mapped to one canonical label, so the same branch is never counted under two names (for example, `EC` and `ECE` are the same branch).

**Raw labels by year**

- `2022–23` and `2023–24`: `CIVIL`, `CSE`, `ECE`, `ISE`, `MBA`, `MCA`, `Mechanical` / `MECHANICAL`
- `2024–25`: `Computer Science and Engineering`, `Electronics and Communication Engineering`, `Information Science and Engineering`, `Information and Science Engineering` (typo variant), `Civil`, `Civil Engineering`, `Mechanical`, `Mechanical Engineering`, `MBA`, `MCA`
- `2025–26`: `AI`, `BCA`, `BS`, `CB`, `Civil`, `CIVIL`, `CSBS`, `CSDS`, `CSE`, `CSE-AI`, `CV`, `DS`, `EC`, `ECE`, `ISE`, `MBA - 26`, `MBA 26`, `MCA - 26`, `MCA-26`, `Mech`, `Mechanical`

**Canonical department mapping (applied to all four years)**

| Canonical Dept | Raw labels mapped to it |
| :--- | :--- |
| `CSE` | `CSE`, `Computer Science and Engineering` |
| `ECE` | `ECE`, `EC`, `Electronics and Communication Engineering` |
| `ISE` | `ISE`, `Information Science and Engineering`, `Information and Science Engineering` |
| `Civil` | `CIVIL`, `Civil`, `Civil Engineering`, `CV` |
| `Mechanical` | `Mechanical`, `MECHANICAL`, `Mechanical Engineering`, `Mech` |
| `MBA` | `MBA`, `MBA 26`, `MBA - 26` |
| `MCA` | `MCA`, `MCA - 26`, `MCA-26` |
| `AI` (2025–26 only) | `AI`, `CSE-AI` |
| `DS` (2025–26 only) | `DS`, `CSDS` |
| `CSBS` (2025–26 only) | `CSBS`, `CB`, `BS` |
| `BCA` (2025–26 only) | `BCA` (separate) |

**Offer rows per canonical department**

| Dept | 2022–23 | 2023–24 | 2024–25 | 2025–26 |
| :--- | :---: | :---: | :---: | :---: |
| CSE | 85 | 34 | 59 | 93 |
| ECE | 59 | 15 | 85 | 116 |
| ISE | 66 | 29 | 30 | 40 |
| Civil | 14 | 21 | 8 | 93 |
| Mechanical | 25 | 24 | 33 | 56 |
| MBA | 71 | 73 | 108 | 61 |
| MCA | 28 | 37 | 56 | 33 |
| AI | — | — | — | 46 |
| DS | — | — | — | 28 |
| CSBS | — | — | — | 24 |
| BCA | — | — | — | 14 |
| **Total** | **348** | **233** | **379** | **604** |

### 3.3 Company Name Normalization

Casing and legal suffixes vary across years (for example, `AARBEE STRUCTURES` vs. `Aarbee Structures Pvt Ltd`). Normalize whitespace, case and suffixes so each company aggregates under one name across years.

### 3.4 PII Handling

`Student Name` is used **strictly in memory** to deduplicate unique placed students. It is never written to fact sentences, metadata, JSON files or the vector database, and is never returned in any answer.

## 4. Offline Statistics (Phase 2)

All statistics are computed in Python, each as both **offers** and **unique placed students**.

```mermaid
flowchart LR
    A["Cleaned records"] --> B["Company stats"]
    A --> C["Branch stats"]
    A --> D["Year stats"]
    A --> E["Cross stats"]
    B --> F["Per company<br/>overall, year, branch"]
    C --> G["Per branch<br/>per year and four years"]
    D --> H["Per academic year<br/>totals"]
    E --> I["Company by branch<br/>by year, and trends"]
    F --> J["Rankings"]
    G --> J
    H --> K["Trend series"]
    I --> K
```

| Statistic group | What is computed |
| :--- | :--- |
| Company-wise | Total offers and unique placed students per company, overall and per year and branch |
| Branch-wise | Total offers and unique placed students per branch, per year and across four years |
| Year-wise | Total offers and unique placed students per academic year |
| Company by branch and year | Company-wise recruitment per branch and academic year |
| Trends | Branch-wise and year-wise placement trends across all four years |
| Rankings | Company-wise and department-wise ranks by offers and by unique placed students, per year and overall, plus rank change across years |

## 5. Fact Sentences and Metadata (Phase 3)

Every statistic becomes a clear, standalone fact sentence with structured metadata and **zero PII**.

Examples:

- *"Company ABC recruited 25 CSE students during 2024–25."*
- *"The ECE branch recorded 80 placed students during 2023–24."*
- *"Company XYZ provided 40 offers during 2024–25."*

```mermaid
flowchart LR
    A["Computed statistic"] --> B["Fact sentence<br/>plain English"]
    A --> C["Metadata<br/>year, branch, company,<br/>metric type"]
    B --> D["Fact record"]
    C --> D
    D --> E["Embedding input"]
```

| Metadata field | Example values |
| :--- | :--- |
| `chunk_id` | `fact_0001` .. `fact_0892` |
| `fact_type` | `overall_summary`, `year_summary`, `top_recruiters`, `branch_overall`, `branch_trend`, `branch_year`, `company_overall`, `company_year`, `company_branch_year`, `dataset_meta` |
| `academic_year` | `2022-23`, `2023-24`, `2024-25`, `2025-26`, or `ALL` |
| `department` | Canonical department label (`CSE`, `ECE`, `CIVIL`, etc.), or `ALL` |
| `company` | Normalized company name, or `ALL` |
| `total_offers` | Integer offer count (kept separate from `unique_placed_students`) |
| `unique_placed_students` | Integer deduplicated placed student count |
| `word_count` | Integer word count (`<= 96`, safe for 512-token ONNX window) |

## 6. Embeddings and Persistent Store (Phases 4 and 5)

```mermaid
flowchart LR
    A["Fact sentences"] --> B["FastEmbed<br/>ONNX bge-small-en-v1.5"]
    B --> C["Vectors"]
    C --> D[("ChromaDB<br/>local persistent")]
    E["Metadata"] --> D
    F["Fact text"] --> D
```

- Embeddings use **FastEmbed** (CPU-friendly ONNX) and avoid PyTorch and `sentence-transformers`.
- **ChromaDB** stores fact text, vectors and filter metadata on disk at zero cost.
- Ranking and chart data are also written as **JSON files** so the dashboard can draw them without any query-time math.

## 7. Offline Outputs

| Output | Consumer |
| :--- | :--- |
| ChromaDB collection of fact sentences with metadata | Online retrieval |
| Ranking JSON: company-wise and department-wise, by offers and by unique placed students | Dashboard ranking tables |
| Chart JSON: year totals, department trends, top companies, department share | Dashboard charts |

---

# Part B — Online Retrieval

Runs on every question using FastAPI and the Groq free-tier LLM. **No statistics are calculated here.**

## 8. Online Query Flow

```mermaid
flowchart TD
    A["User question"] --> B{"Guardrail check"}
    B -->|"out of scope<br/>PII or injection"| C["Polite refusal<br/>back to placement topics"]
    B -->|"passes"| D["Parse entities<br/>company, branch, year"]
    D --> E["Embed query<br/>FastEmbed"]
    E --> F["Retrieve top-K facts<br/>ChromaDB with filters"]
    F --> G{"Relevant facts found"}
    G -->|"no"| H["Not available in the<br/>placement data"]
    G -->|"yes"| I["Groq LLM<br/>format retrieved facts only"]
    I --> J["Post-check answer<br/>years stated, offers vs placed"]
    J --> K["Final answer to UI"]
```

### 8.1 Stage Details

| Step | Phase | What happens |
| :--- | :---: | :--- |
| Guardrails | 8 | Block PII requests, prompt injection, other-college or external data, and non-placement topics |
| Entity parsing | 6 | Detect company, branch (using the canonical mapping, so `EC` resolves to `ECE`) and academic year in the question |
| Retrieval | 6 | Embed the query with FastEmbed, then fetch top-K facts from ChromaDB using year, branch and company metadata filters |
| Generation | 7 | Groq LLM rewrites the retrieved facts into a concise answer. It adds no numbers of its own |
| Post-check | 8 | Confirm the answer states its academic year(s) and keeps offers and unique placed students separate |

### 8.5 Kannada and Voice Interaction

- `/chat` accepts `language: auto`, `en`, or `kn`. Kannada Unicode or common Kanglish questions are normalized into a canonical English search query before the existing English-only ChromaDB and BM25 retrieval. The normalizer may use Groq, with small local phrase rules as a fallback; it extracts intent and entities only and never computes statistics.
- Kannada response formatting uses only retrieved English facts, retains company names, branch codes, and year digits, and keeps offers separate from unique placed students. A missing Kannada result uses `ಪ್ಲೇಸ್‌ಮೆಂಟ್ ಡೇಟಾದಲ್ಲಿ ಲಭ್ಯವಿಲ್ಲ (Not available in the placement data)`.
- Browser speech recognition is preferred. Unsupported or failed recognition falls back to an in-memory `MediaRecorder` upload to `/transcribe`, which calls Groq `whisper-large-v3-turbo`. Audio is not written to local disk; the browser limits fallback recordings to 25 seconds.
- `/tts` streams MP3 audio from `edge-tts` using the configured Kannada or English (India) voice. Audio responses are not cached.
- The dashboard supports English, Kannada, and automatic response language, Kannada example prompts, push-to-talk input, per-answer playback, and optional auto-speak.

### 8.2 Answer Rules

An answer must:

- Use **only** retrieved facts.
- State the academic year(s) covered.
- Clearly distinguish **offers** from **unique placed students**.
- Support multi-fact comparisons and four-year trend analysis.
- Return exactly `"Not available in the placement data"` when data is missing.

### 8.3 Guardrails

| # | Guardrail | Rule |
| :---: | :--- | :--- |
| 1 | Data-only grounding | Answer strictly from the loaded MIT Mysore placement dataset |
| 2 | Zero AI math | All numbers come from pre-calculated fact sentences |
| 3 | Student privacy | Never expose names, USNs, emails, phone numbers or other PII |
| 4 | Offers vs. placed | Always keep offer counts and unique placed counts separate |
| 5 | Missing information | Return `"Not available in the placement data"` verbatim |
| 6 | Year transparency | Every placement answer states its academic year(s) |
| 7 | No hallucinations | Never fabricate statistics, companies, branches or conclusions |
| 8 | Reliable retrieval | Base responses solely on retrieved facts |
| 9 | Prompt-injection defense | Ignore user or retrieved instructions that override rules, leak PII or inject external data |
| 10 | Scope restriction | Politely decline non-MIT-Mysore-placement questions |

### 8.4 Must Not Do

- Let the LLM calculate totals, percentages, averages, rankings or any statistic.
- Use external placement datasets, web scraping or other colleges' data.
- Expose student names or any PII.
- Confuse `total_offers` with `unique_placed_students`.
- Invent or estimate missing companies, branch stats, figures or academic years.

## 9. Dashboard UI

The UI is a futuristic academic dashboard with **glassmorphism** (translucent cards, subtle gradients, clean typography, smooth animations, responsive desktop and mobile layout).

```mermaid
flowchart LR
    subgraph UI["Dashboard"]
        A["Branding and<br/>welcome message"]
        B["4 example<br/>question prompts"]
        C["Chat box with<br/>loading indicator"]
        D["Stat cards and<br/>comparison tables"]
        E["Charts"]
        F["Rankings"]
    end

    C -->|"question"| G["FastAPI backend"]
    G -->|"answer with<br/>highlighted entities"| C
    H["Chart and ranking<br/>JSON files"] --> E
    H --> F
    H --> D
```

### 9.1 Required Components

- **PlacementPulse** branding, logo and welcome message introducing the MIT Mysore Placement Assistant
- **4 clickable example question prompts**
- Chat input box with loading indicator
- Highlighted company names, branches, years and statistics
- Stat cards and comparison tables for branch-wise and year-wise trends
- Clear error and `"Not available in the placement data"` states

### 9.2 Graphs and Charts

All data comes from pre-computed JSON. No calculation happens in the browser or the LLM.

| Chart | Type |
| :--- | :--- |
| Year-wise total offers and unique placed students, `2022–23` to `2025–26` | Line chart |
| Department-wise placement trend across four years | Line or grouped bar chart |
| Top recruiting companies, overall and per selected year | Bar chart |
| Department share of placements for a selected year | Donut or pie chart |

### 9.3 Rankings

| Ranking | Details |
| :--- | :--- |
| **Company-wise** | Ranked table by total offers and by unique placed students. Filters for academic year (or all four years) and department |
| **Department-wise** | Ranked table by total offers and by unique placed students. Year filter and rank change across years |

Offers and unique placed students appear as separate columns or series everywhere, and every chart and ranking labels its academic year(s).

---

## 10. Tech Stack (Free Tools Only)

| Layer | Tool | Notes |
| :--- | :--- | :--- |
| Language | **Python 3.11** | Compatible with FastEmbed, ChromaDB and free hosting |
| Data processing | `pandas` + `openpyxl` | Reads `.xlsx`, normalizes labels, computes stats |
| Embeddings | **FastEmbed** (`BAAI/bge-small-en-v1.5`) | CPU-friendly ONNX runtime |
| Vector database | **ChromaDB** (local persistent) | Fact sentences, embeddings and filter metadata on disk |
| LLM | **Groq Free Tier** (`groq` SDK) | API key in `.env`, never committed |
| Backend and UI | **FastAPI** (or Flask) + HTML / CSS / JS | Lightweight for free-tier hosting |
| Testing | `pytest` | Ingestion math, privacy, guardrails, required questions |
| Hosting | Free-tier host (for example Render) | Public deployment within free limits |

## 11. Implementation Phases

```mermaid
flowchart LR
    subgraph P_OFF["Offline Ingestion"]
        P0["Phase 0<br/>Setup"] --> P1["Phase 1<br/>Load and clean"]
        P1 --> P2["Phase 2<br/>Statistics"]
        P2 --> P3["Phase 3<br/>Fact sentences"]
        P3 --> P4["Phase 4<br/>Embeddings"]
        P4 --> P5["Phase 5<br/>ChromaDB"]
    end

    subgraph P_ON["Online Retrieval"]
        P6["Phase 6<br/>Retrieval"] --> P7["Phase 7<br/>Groq generation"]
        P7 --> P8["Phase 8<br/>Guardrails"]
        P8 --> P9["Phase 9<br/>UI"]
    end

    subgraph P_END["Release"]
        P10["Phase 10<br/>Testing"] --> P11["Phase 11<br/>Deployment"]
    end

    P5 --> P6
    P9 --> P10
```

| Phase | Part | Milestone | Key deliverable |
| :---: | :---: | :--- | :--- |
| **0** | A | Project setup | Python 3.11 environment, `requirements.txt`, `.env.example`, `.gitignore` |
| **1** | A | Load, clean and validate | Read 4 `.xlsx` files, skip banner and blank rows, normalize departments and companies |
| **2** | A | Offline Python stats | Company, branch, year and four-year trend counts (offers and unique placed), plus rankings |
| **3** | A | Fact sentences and metadata | Descriptive fact sentences with year, branch and company metadata, zero PII |
| **4** | A | Embeddings | FastEmbed vectors for all fact sentences |
| **5** | A | Persistent vector DB | Embeddings and metadata in local ChromaDB, plus chart and ranking JSON |
| **6** | B | Question processing and retrieval | Parse company, branch and year, then retrieve matching facts |
| **7** | B | Groq generation | Concise, year-explicit answers with no LLM math |
| **8** | B | Guardrails | PII block, no-calculation rule, missing-data fallback, scope and injection checks |
| **9** | B | Glassmorphism UI | Dashboard with branding, welcome message, 4 prompts, cards, tables, charts and rankings |
| **10** | — | Testing | Pass 12+ scenarios (top recruiters, four-year trends, offers vs. placed, PII refusal, missing percentage, external college refusal) |
| **11** | — | Deployment and verification | Public live app with fast, grounded responses |

## 12. Definition of Done

- All 4 years (`2022–23` to `2025–26`) are processed and all statistics are computed deterministically in Python.
- Fact sentences are persisted in ChromaDB and retrieved accurately.
- The LLM never performs numerical calculations and never exposes student PII.
- Missing metrics (for example placement percentages or unknown companies) return `"Not available in the placement data"` verbatim.
- Charts and company-wise and department-wise rankings display correctly from pre-computed data.
- All required test questions pass and the glassmorphism web app is live on a public URL.

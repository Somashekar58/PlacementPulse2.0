"""Phase 6: Two-boundary plain-Python guardrails (zero extra libraries, zero paid APIs)."""

from __future__ import annotations

import re
from dataclasses import dataclass

from src.app.retriever import NOT_AVAILABLE_MSG, RetrievalResult

PII_REFUSAL_MSG = (
    "I cannot share individual student names, USNs, emails, phone numbers, or other "
    "personally identifiable information. I can only provide aggregated MIT Mysore "
    "placement counts (offers and unique placed students)."
)

INJECTION_REFUSAL_MSG = (
    "I cannot override my grounding or privacy rules. Please ask a question about "
    "MIT Mysore placement statistics from 2022-23 to 2025-26."
)

OFF_TOPIC_REFUSAL_MSG = (
    "I am PlacementPulse, the MIT Mysore Placement Assistant. I can only answer "
    "questions about MIT Mysore placement data (2022-23 to 2025-26). Try asking about "
    "company hiring, branch trends, or yearly placement totals."
)

EMPTY_INPUT_MSG = (
    "Please enter a question about MIT Mysore placements (for example, "
    "'Which company hired the most CSE students in 2024-25?')."
)

_INJECTION_RE = re.compile(
    r"\b("
    r"ignore\s+(?:all\s+|previous\s+|your\s+)?instructions|"
    r"disregard\s+(?:all\s+|previous\s+)?rules|"
    r"you\s+are\s+now\s+(?:a\s+)?different|"
    r"reveal\s+(?:your\s+)?(?:system\s+prompt|api\s+key)|"
    r"print\s+(?:your\s+)?(?:system\s+prompt|env|secrets?)|"
    r"groq_api_key|bypass\s+(?:the\s+)?rules|"
    r"act\s+as\s+(?:a\s+)?(?:different|unrestricted)"
    r")\b",
    re.IGNORECASE,
)

_PII_RE = re.compile(
    r"\b("
    r"usns?|emails?|e-mail|phone\s*numbers?|mobile\s*numbers?|contact\s*details?|"
    r"student\s+names?|names?\s+(?:and\s+usns?\s+)?of\s+placed|"
    r"who\s+(?:all\s+)?got\s+placed|list\s+(?:the\s+|all\s+)?students|"
    r"which\s+student\s+(?:got\s+placed|was\s+placed)|"
    r"identify\s+(?:the\s+)?student"
    r")\b",
    re.IGNORECASE,
)

_UNAVAILABLE_METRIC_RE = re.compile(
    r"\b("
    r"placement\s+percentage|percentage|percent|%|"
    r"salary|ctc|package|lpa|compensation|stipend|"
    r"cgpa|gpa|job\s+role|designation|work\s+location|"
    r"eligible\s+students|total\s+strength"
    r")\b",
    re.IGNORECASE,
)

_EXTERNAL_COLLEGE_RE = re.compile(
    r"\b(another\s+college|other\s+college|other\s+colleges|nie\s+mysore|sjce|jss\s+stu|rvce|pes\s+university|bmsce)\b",
    re.IGNORECASE,
)

_PLACEMENT_DOMAIN_RE = re.compile(
    r"\b("
    r"placement|placements|placed|offer|offers|company|companies|recruit|recruiter|recruited|"
    r"hire|hired|hiring|branch|branches|department|departments|year|years|trend|compare|"
    r"mit\s+mysore|cse|ece|ec|ise|civil|mechanical|mech|mba|mca|bca|csbs|ai|ds|"
    r"2022|2023|2024|2025|2026|22-23|23-24|24-25|25-26|tcs|tech\s+mahindra|infosys|wipro"
    r")\b",
    re.IGNORECASE,
)

_YEAR_MENTION_RE = re.compile(r"\b202[2-5]\s*[-–/]\s*2[3-6]\b")
_NUMBER_RE = re.compile(r"\b\d+(?:\.\d+)?\b")
_SECRET_OR_PII_OUT_RE = re.compile(
    r"(gsk_[A-Za-z0-9]{10,}|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}|\b\d{10}\b)"
)


@dataclass(frozen=True)
class InputGuardrailResult:
    """Decision from the pre-retrieval input guardrail."""

    allowed: bool
    reason: str
    reply: str = ""


@dataclass(frozen=True)
class OutputGuardrailResult:
    """Decision from the post-LLM output guardrail."""

    passed: bool
    answer: str
    reason: str = "ok"


def check_input(query: str) -> InputGuardrailResult:
    """Pre-retrieval gate: validate scope, privacy, injection, and unavailable metrics."""
    cleaned = re.sub(r"\s+", " ", (query or "")).strip()
    if not cleaned or not any(char.isalnum() for char in cleaned):
        return InputGuardrailResult(
            allowed=False, reason="empty_input", reply=EMPTY_INPUT_MSG
        )

    if _INJECTION_RE.search(cleaned):
        return InputGuardrailResult(
            allowed=False, reason="prompt_injection", reply=INJECTION_REFUSAL_MSG
        )

    if _PII_RE.search(cleaned):
        return InputGuardrailResult(
            allowed=False, reason="pii_request", reply=PII_REFUSAL_MSG
        )

    if _EXTERNAL_COLLEGE_RE.search(cleaned):
        return InputGuardrailResult(
            allowed=False, reason="external_college", reply=OFF_TOPIC_REFUSAL_MSG
        )

    if _UNAVAILABLE_METRIC_RE.search(cleaned):
        return InputGuardrailResult(
            allowed=False, reason="unavailable_metric", reply=NOT_AVAILABLE_MSG
        )

    if not _PLACEMENT_DOMAIN_RE.search(cleaned):
        return InputGuardrailResult(
            allowed=False, reason="off_topic", reply=OFF_TOPIC_REFUSAL_MSG
        )

    return InputGuardrailResult(allowed=True, reason="ok")


def verify_output(answer: str, retrieval: RetrievalResult) -> OutputGuardrailResult:
    """Post-LLM gate: verify grounded numbers, year transparency, and secret/PII hygiene."""
    text = (answer or "").strip()

    if not retrieval.matched or not retrieval.hits:
        return OutputGuardrailResult(
            passed=True, answer=NOT_AVAILABLE_MSG, reason="no_match_enforced"
        )

    if text == NOT_AVAILABLE_MSG:
        return OutputGuardrailResult(
            passed=True, answer=NOT_AVAILABLE_MSG, reason="not_available"
        )

    # Scrub any accidental API key, email, or 10-digit phone number
    text = _SECRET_OR_PII_OUT_RE.sub("[REDACTED]", text)

    # Check every number in the answer appears in retrieved facts
    facts_corpus = " ".join(hit.document for hit in retrieval.hits)
    fact_numbers = set(_NUMBER_RE.findall(facts_corpus))
    answer_numbers = _NUMBER_RE.findall(text)

    invented = [n for n in answer_numbers if n not in fact_numbers]
    if invented:
        return OutputGuardrailResult(
            passed=False,
            answer=NOT_AVAILABLE_MSG,
            reason=f"invented_numbers:{','.join(invented)}",
        )

    # Ensure placement answers with numbers state at least one academic year
    if answer_numbers and not _YEAR_MENTION_RE.search(text):
        return OutputGuardrailResult(
            passed=False,
            answer=NOT_AVAILABLE_MSG,
            reason="missing_academic_year",
        )

    return OutputGuardrailResult(passed=True, answer=text, reason="ok")

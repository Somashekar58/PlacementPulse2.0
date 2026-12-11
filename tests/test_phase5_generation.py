"""Phase 5 tests: Groq free-tier grounded generation, fallback, and exit criteria."""

from __future__ import annotations

import re
from types import SimpleNamespace

import pytest

from src.app.config import settings
from src.app.generator import PlacementGenerator, SYSTEM_PROMPT, build_user_prompt
from src.app.guardrails import verify_output
from src.app.retriever import NOT_AVAILABLE_MSG, PlacementRetriever


class _FakeCompletions:
    def __init__(self, fail_primary: bool = False, fail_all: bool = False) -> None:
        self.fail_primary = fail_primary
        self.fail_all = fail_all
        self.calls: list[dict] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        model = kwargs["model"]
        if self.fail_all:
            raise RuntimeError("429 Rate limit exceeded")
        if self.fail_primary and model == settings.groq_model:
            raise RuntimeError("429 Rate limit exceeded on primary model")

        user_msg = kwargs["messages"][1]["content"]
        # Return a grounded answer echoing numbers & year from the first retrieved fact
        if "2024-25" in user_msg and "Teachnook" in user_msg:
            text = (
                "In 2024-25, Teachnook hired the most CSE students with 31 unique placed "
                "students (31 offers), followed by WizzyBox with 9 placed students (9 offers)."
            )
        elif "Four-year placement trend for ECE" in user_msg:
            text = (
                "Across 2022-23 to 2025-26, ECE recorded: 2022-23 had 54 placed students (59 offers), "
                "2023-24 had 14 placed students (15 offers), 2024-25 had 73 placed students (85 offers), "
                "and 2025-26 had 98 placed students (115 offers)."
            )
        else:
            text = NOT_AVAILABLE_MSG
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=text))]
        )


class _FakeGroqClient:
    def __init__(self, fail_primary: bool = False, fail_all: bool = False) -> None:
        self.chat = SimpleNamespace(
            completions=_FakeCompletions(fail_primary=fail_primary, fail_all=fail_all)
        )


class _UnavailableGroqClient:
    def __init__(self) -> None:
        self.chat = SimpleNamespace(completions=self)

    def create(self, **kwargs):
        return SimpleNamespace(
            choices=[
                SimpleNamespace(message=SimpleNamespace(content=NOT_AVAILABLE_MSG))
            ]
        )


@pytest.fixture(scope="module")
def retriever() -> PlacementRetriever:
    return PlacementRetriever()


def test_system_prompt_and_grounded_generation(retriever: PlacementRetriever) -> None:
    assert "NEVER calculate" in SYSTEM_PROMPT
    assert NOT_AVAILABLE_MSG in SYSTEM_PROMPT

    retrieval = retriever.retrieve(
        "Which company hired the most CSE students in 2024-25?", top_k=5
    )
    fake_client = _FakeGroqClient()
    gen = PlacementGenerator(client=fake_client)
    result = gen.generate(retrieval)

    assert result.matched is True
    assert result.model_used == settings.groq_model
    assert "2024-25" in result.answer
    assert "31" in result.answer
    assert "offers" in result.answer.lower()
    assert "placed students" in result.answer.lower()

    # Every number in the answer must appear in the retrieved facts
    facts_text = " ".join(h.document for h in result.facts_used)
    for num in re.findall(r"\b\d+\b", result.answer):
        assert num in facts_text, f"Number {num} not found in retrieved facts"

    # Prompt includes numbered facts
    prompt = build_user_prompt(retrieval.query, retrieval.hits)
    assert "[1]" in prompt


def test_missing_data_short_circuits_without_calling_groq(
    retriever: PlacementRetriever,
) -> None:
    retrieval = retriever.retrieve("What was the highest salary package in 2024-25?")
    fake_client = _FakeGroqClient()
    gen = PlacementGenerator(client=fake_client)
    result = gen.generate(retrieval)

    assert result.matched is False
    assert result.answer == NOT_AVAILABLE_MSG
    assert result.model_used == "none"
    assert len(fake_client.chat.completions.calls) == 0


def test_model_false_unavailable_uses_matching_retrieved_facts(
    retriever: PlacementRetriever,
) -> None:
    retrieval = retriever.retrieve(
        "How did ECE placements change over four years?", top_k=5
    )
    result = PlacementGenerator(client=_UnavailableGroqClient()).generate(retrieval)

    assert retrieval.matched is True
    assert result.matched is True
    assert "Four-year placement trend for ECE" in result.answer
    assert "2022-23" in result.answer
    assert "2025-26" in result.answer
    assert verify_output(result.answer, retrieval).passed is True


def test_rate_limit_falls_back_to_second_free_model(
    retriever: PlacementRetriever,
) -> None:
    retrieval = retriever.retrieve("How did ECE placements change over four years?")
    fake_client = _FakeGroqClient(fail_primary=True)
    gen = PlacementGenerator(client=fake_client)
    result = gen.generate(retrieval)

    assert result.matched is True
    assert result.model_used == settings.groq_fallback_model
    assert "2022-23" in result.answer and "2025-26" in result.answer
    assert len(fake_client.chat.completions.calls) == 2


def test_all_models_failing_returns_friendly_error(
    retriever: PlacementRetriever,
) -> None:
    retrieval = retriever.retrieve("How did ECE placements change over four years?")
    fake_client = _FakeGroqClient(fail_all=True)
    gen = PlacementGenerator(client=fake_client)
    result = gen.generate(retrieval)

    assert result.model_used == "none"
    assert result.error is not None
    assert "Unable to generate" in result.answer

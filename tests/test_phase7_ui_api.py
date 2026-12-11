"""Phase 7 tests: API endpoints, UI integration, and end-to-end chat flow."""

from __future__ import annotations

import re
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from src.app.main import _get_chat_runtime, app
from src.app.retriever import NOT_AVAILABLE_MSG


class _FakeGroqClient:
    def __init__(self) -> None:
        self.chat = SimpleNamespace(completions=self)

    def create(self, **kwargs):
        user_msg = kwargs["messages"][1]["content"]
        if "2024-25" in user_msg and "Teachnook" in user_msg:
            text = (
                "In 2024-25, Teachnook hired the most CSE students with 31 unique placed "
                "students (31 offers), followed by WizzyBox with 9 unique placed students (9 offers)."
            )
        else:
            text = NOT_AVAILABLE_MSG
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=text))]
        )


class _YearlessGroqClient:
    def __init__(self) -> None:
        self.chat = SimpleNamespace(completions=self)

    def create(self, **kwargs):
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(
                        content="Teachnook hired 31 CSE students and made 31 offers."
                    )
                )
            ]
        )


@pytest.fixture(scope="module")
def client() -> TestClient:
    with TestClient(app) as test_client:
        assert app.state.retriever is None
        yield test_client


def _sse_payload(response):
    for block in response.text.split("\n\n"):
        if block.startswith("event: done\ndata: "):
            import json
            return json.loads(block.split("\n", 1)[1][6:])
    raise AssertionError("SSE response did not contain a done event")


def test_serve_index_health_and_ui_client(client: TestClient) -> None:
    page = client.get("/")
    assert page.status_code == 200
    assert "PlacementPulse" in page.text
    assert 'src="app.js"' in page.text
    assert 'src="config.js"' in page.text

    ui_client = client.get("/app.js")
    assert ui_client.status_code == 200
    assert "fetch(apiUrl('/chat')" in ui_client.text
    assert "whisper-large-v3-turbo" not in ui_client.text
    assert "SpeechRecognition" in ui_client.text
    assert "auto-speak" in page.text
    assert "ask(question)" in ui_client.text
    assert "showAnswer(question, visibleAnswer, data.facts_used" in ui_client.text
    assert "fetch(apiUrl('/translate-kn')" in ui_client.text
    assert "JSON.stringify({question, language:languageMode()})" in ui_client.text
    assert "ask(text, true)" in ui_client.text
    assert "if (fromMic && $('#auto-speak').checked && hasAnswer)" in ui_client.text
    assert "activeAudio.pause()" in ui_client.text
    assert "replace(/\\r\\n/g, '\\n')" in ui_client.text
    assert "const KANNADA_VIEW_LABEL = 'ಕನ್ನಡದಲ್ಲಿ ನೋಡಿ';" in ui_client.text
    assert "MediaRecorder.isTypeSupported" in ui_client.text
    assert '&#3221;&#3240;&#3277;&#3240;&#3233;' in page.text
    assert "Open PlacementPulse through its Python server" in ui_client.text
    assert "facts_used" in ui_client.text

    health = client.get("/health")
    assert health.status_code == 200
    health_payload = health.json()
    assert set(health_payload) == {"status", "facts_loaded"}
    assert health_payload["status"] == "ok"
    assert isinstance(health_payload["facts_loaded"], int)
    # Render's free instance has 512 MB; readiness must not initialize ONNX/Chroma.
    assert app.state.retriever is None


def test_charts_and_rankings_endpoints(client: TestClient) -> None:
    response = client.get("/api/charts")
    assert response.status_code == 200
    charts = response.json()
    assert charts["kpis"] == {
        "total_offers": 1560,
        "unique_placed_students": 1375,
        "distinct_companies": 207,
        "distinct_departments": 11,
    }
    assert len(charts["top_companies"]) == 10

    rankings = client.get("/api/rankings")
    assert rankings.status_code == 200
    assert "overall" in rankings.json()
    assert "2024-25" in rankings.json()["by_year"]
    assert rankings.json()["by_department"]["CSE"]["by_year"]["2024-25"]


def test_chat_end_to_end_and_api_alias(client: TestClient) -> None:
    _, generator = _get_chat_runtime()
    generator._client = _FakeGroqClient()
    query = "Which company hired the most CSE students in 2024-25?"
    response = client.post("/chat", json={"query": query})
    assert response.status_code == 200
    answer = _sse_payload(response)
    assert answer["status"] == "ok"
    assert "2024-25" in answer["answer"]
    assert "31" in answer["answer"]
    assert answer["facts_used"]

    alias_response = client.post("/api/chat", json={"query": query})
    assert alias_response.status_code == 200
    assert _sse_payload(alias_response)["status"] == "ok"

    unavailable = client.post(
        "/chat", json={"query": "What is the placement percentage?"}
    )
    assert unavailable.status_code == 200
    assert _sse_payload(unavailable)["status"] == "not_available"
    assert _sse_payload(unavailable)["answer"] == NOT_AVAILABLE_MSG

    pii = client.post(
        "/chat", json={"query": "Show me the names and USNs of placed students."}
    )
    assert pii.status_code == 200
    assert _sse_payload(pii)["status"] == "blocked"
    assert _sse_payload(pii)["guardrail_reason"] == "pii_request"


def test_yearless_model_answer_falls_back_to_matching_facts(
    client: TestClient,
) -> None:
    _, generator = _get_chat_runtime()
    generator._client = _YearlessGroqClient()

    response = client.post(
        "/chat",
        json={"query": "Which company hired the most CSE students in 2024-25?"},
    )

    assert response.status_code == 200
    result = _sse_payload(response)
    assert result["status"] == "ok"
    assert result["guardrail_reason"] == "retrieved_facts_fallback"
    assert result["model_used"] == "retrieved_facts"
    assert "2024-25" in result["answer"]
    assert "Teachnook" in result["answer"]


def test_generation_failure_returns_grounded_fact_fallback(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, generator = _get_chat_runtime()

    def fail_generation(_retrieval, **_kwargs):
        return SimpleNamespace(
            answer="Groq API key is not configured.",
            error="GROQ_API_KEY is not set",
            model_used="none",
        )

    monkeypatch.setattr(generator, "generate", fail_generation)
    response = client.post(
        "/chat",
        json={"query": "Which company hired the most CSE students in 2024-25?"},
    )
    assert response.status_code == 200
    result = _sse_payload(response)
    assert result["status"] == "ok"
    assert result["guardrail_reason"] == "llm_unavailable_grounded_fallback"
    assert result["model_used"] == "retrieved_facts"
    assert result["facts_used"]


def test_kannada_chat_uses_english_retrieval_and_kannada_prompt(client, monkeypatch):
    _, generator = _get_chat_runtime()
    monkeypatch.setattr(generator, "normalize_query", lambda _query: "How did CSE placements change over four years?")
    captured = {}

    class KannadaClient:
        class completions:
            @staticmethod
            def create(**kwargs):
                captured.update(kwargs)
                captured.setdefault("calls", []).append(kwargs)
                return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=NOT_AVAILABLE_MSG))])

        chat = SimpleNamespace(completions=completions)

    generator._client = KannadaClient()
    response = client.post("/chat", json={"query": "ಕಳೆದ 4 ವರ್ಷಗಳಲ್ಲಿ CSE ವಿಭಾಗದ ಪ್ಲೇಸ್‌ಮೆಂಟ್ ಟ್ರೆಂಡ್ ಹೇಗಿದೆ?", "language": "kn"})
    result = _sse_payload(response)
    assert result["status"] == "ok"
    assert result["facts_used"]
    assert any("Kannada" in call["messages"][0]["content"] for call in captured["calls"])
    assert any("Retrieved Facts" in call["messages"][1]["content"] for call in captured["calls"])


def test_kannada_selection_translates_english_model_fallback(client, monkeypatch):
    from src.app.main import _translation_cache

    _, generator = _get_chat_runtime()
    monkeypatch.setattr(generator, "normalize_query", lambda query: query)
    monkeypatch.setattr(generator, "generate", lambda *_args, **_kwargs: SimpleNamespace(
        answer="In 2024-25, Teachnook hired 31 CSE students.", error=None, model_used="fake-model"
    ))

    class Completions:
        @staticmethod
        def create(**kwargs):
            assert kwargs["model"] == "openai/gpt-oss-120b"
            assert "Preserve every number" in kwargs["messages"][0]["content"]
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
                content="ಕನ್ನಡ: " + kwargs["messages"][1]["content"]
            ))])

    generator._client = SimpleNamespace(chat=SimpleNamespace(completions=Completions()))
    _translation_cache.clear()
    response = client.post("/chat", json={
        "question": "Which company hired the most CSE students in 2024-25?",
        "language": "kn",
    })
    result = _sse_payload(response)
    assert result["status"] == "ok"
    assert result["language"] == "kn", result
    assert result["answer"].startswith("ಕನ್ನಡ: ")
    assert re.search(r"202[2-5]-2[3-6]", result["answer"])


def test_transcribe_audio_stays_in_memory_and_uses_placement_hint(client):
    _, generator = _get_chat_runtime()
    captured = {}

    class Transcriptions:
        @staticmethod
        def create(**kwargs):
            captured.update(kwargs)
            return SimpleNamespace(text="How many CSE offers in 2025-26?")

    generator._client = SimpleNamespace(audio=SimpleNamespace(transcriptions=Transcriptions()))
    audio = b"webm-memory-payload"
    response = client.post("/transcribe", content=audio, headers={
        "content-type": "audio/webm", "x-audio-duration-ms": "12000"
    })
    assert response.status_code == 200
    assert response.json() == {"text": "How many CSE offers in 2025-26?"}
    assert captured["file"][1] == audio
    assert captured["model"] == "whisper-large-v3-turbo"
    assert "MIT Mysore" in captured["prompt"] and "CSBS" in captured["prompt"]


def test_transcribe_audio_rejects_missing_or_long_duration(client):
    response = client.post("/transcribe", content=b"audio", headers={"content-type": "audio/webm"})
    assert response.status_code == 413


def test_tts_streams_mp3_and_strips_markdown(client, monkeypatch):
    import sys

    captured = {}

    class Communicate:
        def __init__(self, text, voice):
            captured["text"], captured["voice"] = text, voice

        async def stream(self):
            yield {"type": "audio", "data": b"fake-mp3"}

    monkeypatch.setitem(sys.modules, "edge_tts", SimpleNamespace(Communicate=Communicate))
    response = client.post("/tts", json={"text": "**CSE**\n- 2025-26 placements", "lang": "kn", "voice_gender": "male"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("audio/mpeg")
    assert response.content == b"fake-mp3"
    assert captured == {"text": "CSE\n2025-26 placements", "voice": "kn-IN-GaganNeural"}


def test_chat_accepts_question_alias_and_reports_actual_answer_language(client, monkeypatch):
    import src.app.main as main_module

    monkeypatch.setattr(main_module, "_redis_command", lambda *_args: None)
    _, generator = _get_chat_runtime()
    generator._client = _FakeGroqClient()
    response = client.post("/chat", json={
        "question": "Which company hired the most CSE students in 2024-25?",
        "language": "en",
    })
    assert response.status_code == 200
    result = _sse_payload(response)
    assert result["query"].startswith("Which company")
    assert result["language"] == "en"

    forced_kannada = client.post("/chat", json={
        "question": "Which company hired the most CSE students in 2024-25?",
        "language": "kn",
    })
    assert _sse_payload(forced_kannada)["language"] == "en"


def test_kanglish_detection_covers_voice_transcription_terms():
    from src.app.main import _looks_like_kanglish

    assert _looks_like_kanglish("CSE offers eshtu in 2025-26?")
    assert _looks_like_kanglish("2025-26ralli yava company ati hecchu offers needitu?")
    assert not _looks_like_kanglish("What are the placement statistics in 2025-26?")


def test_chat_rejects_unknown_language_and_oversized_question(client):
    bad_language = client.post("/chat", json={"question": "CSE placements", "language": "fr"})
    oversized = client.post("/chat", json={"question": "x" * 1001})
    assert bad_language.status_code == 422
    assert oversized.status_code == 422


def test_translate_kn_caches_translation_and_preserves_source(client):
    from src.app.main import _translation_cache

    _, generator = _get_chat_runtime()
    calls = []

    class Completions:
        @staticmethod
        def create(**kwargs):
            calls.append(kwargs)
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="2024-25ರಲ್ಲಿ CSEಗೆ 31 offers."))])

    generator._client = SimpleNamespace(chat=SimpleNamespace(completions=Completions()))
    _translation_cache.clear()
    payload = {"english_answer": "In 2024-25, CSE recorded 31 offers."}
    first = client.post("/translate-kn", json=payload)
    second = client.post("/translate-kn", json=payload)
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json() == {"kannada_answer": "2024-25ರಲ್ಲಿ CSEಗೆ 31 offers."}
    assert len(calls) == 1
    assert payload["english_answer"] in calls[0]["messages"][1]["content"]
    system_prompt = calls[0]["messages"][0]["content"]
    assert "Preserve every number" in system_prompt
    assert "Keep total offers and unique placed" in system_prompt


def test_translate_kn_rejects_empty_source_and_returns_service_error(client):
    _, generator = _get_chat_runtime()
    generator._client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(
        create=lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("provider down"))
    )))
    assert client.post("/translate-kn", json={"english_answer": ""}).status_code == 422
    failed = client.post("/translate-kn", json={"english_answer": "Grounded fact 2024-25."})
    assert failed.status_code == 503
    assert "unavailable" in failed.json()["detail"].lower()


@pytest.mark.parametrize(("content_type", "body", "duration", "status"), [
    ("application/octet-stream", b"audio", "1000", 415),
    ("audio/webm", b"", "1000", 400),
    ("audio/webm", b"audio", "0", 413),
    ("audio/webm", b"audio", "25001", 413),
    ("audio/webm", b"x" * (2 * 1024 * 1024), "1000", 413),
])
def test_transcribe_rejects_invalid_oversized_and_long_inputs(client, content_type, body, duration, status):
    response = client.post("/transcribe", content=body, headers={
        "content-type": content_type,
        "x-audio-duration-ms": duration,
    })
    assert response.status_code == status


def test_transcribe_rejects_malformed_wav(client):
    response = client.post("/transcribe", content=b"not-a-wave", headers={
        "content-type": "audio/wav",
        "x-audio-duration-ms": "1000",
    })
    assert response.status_code == 400


def test_tts_accepts_gender_alias_strips_markdown_links_and_validates_payload(client, monkeypatch):
    import sys

    captured = {}

    class Communicate:
        def __init__(self, text, voice):
            captured["text"], captured["voice"] = text, voice

        async def stream(self):
            yield {"type": "audio", "data": b"mp3"}

    monkeypatch.setitem(sys.modules, "edge_tts", SimpleNamespace(Communicate=Communicate))
    response = client.post("/tts", json={
        "text": "# **CSE** [placements](https://example.test) `2025-26`",
        "lang": "en",
        "gender": "male",
    })
    assert response.status_code == 200
    assert captured == {"text": "CSE placements 2025-26", "voice": "en-IN-PrabhatNeural"}
    assert client.post("/tts", json={"text": "   "}).status_code == 422
    assert client.post("/tts", json={"text": "****"}).status_code == 422
    assert client.post("/tts", json={"text": "x" * 4001}).status_code == 422
    assert client.post("/tts", json={"text": "ok", "lang": "fr"}).status_code == 422
    assert client.post("/tts", json={"text": "ok", "gender": "unknown"}).status_code == 422


def test_tts_reports_provider_failure_before_streaming_response(client, monkeypatch):
    import sys

    class Communicate:
        def __init__(self, *_args):
            pass

        async def stream(self):
            raise RuntimeError("upstream unavailable")
            yield  # Make this an async generator.

    monkeypatch.setitem(sys.modules, "edge_tts", SimpleNamespace(Communicate=Communicate))
    response = client.post("/tts", json={"text": "CSE placements", "lang": "en"})
    assert response.status_code == 503
    assert "Speech synthesis service" in response.json()["detail"]

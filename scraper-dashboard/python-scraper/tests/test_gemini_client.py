from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx
import pytest

from scraper.enrichment.gemini_client import (
    GEMINI_MODEL,
    MAX_ATTEMPTS,
    REQUEST_TIMEOUT_MS,
    GeminiStructuredOutputError,
    generate_structured_output,
)
from scraper.enrichment.llm_extractor import ExtractedJob


def _valid_response():
    return SimpleNamespace(
        parsed=ExtractedJob(
            title="Desenvolvedor Python",
            company="Empresa Exemplo",
            description="Descrição de vaga de teste.",
            is_valid_job=True,
        ),
        text=None,
    )


def test_gemini_client_retries_timeout_and_uses_structured_output_config():
    generate_content = SimpleNamespace(
        generate_content=Mock(
            side_effect=[httpx.TimeoutException("timeout"), _valid_response()]
        )
    )
    fake_client = SimpleNamespace(models=generate_content)

    with (
        patch(
            "scraper.enrichment.gemini_client.get_api_key",
            return_value="test-key",
        ),
        patch(
            "scraper.enrichment.gemini_client.genai.Client",
            return_value=fake_client,
        ) as create_client,
    ):
        result = generate_structured_output("prompt", ExtractedJob)

    assert result.title == "Desenvolvedor Python"
    assert generate_content.generate_content.call_count == 2
    assert create_client.call_args.kwargs["http_options"].timeout == REQUEST_TIMEOUT_MS
    request = generate_content.generate_content.call_args.kwargs
    assert request["model"] == GEMINI_MODEL
    assert request["config"].temperature == 0
    assert request["config"].response_schema is ExtractedJob


def test_gemini_client_fails_after_two_timeouts():
    fake_client = SimpleNamespace(
        models=SimpleNamespace(
            generate_content=Mock(side_effect=httpx.TimeoutException("timeout"))
        )
    )

    with pytest.raises(GeminiStructuredOutputError):
        generate_structured_output(
            "prompt",
            ExtractedJob,
            client=fake_client,
        )

    assert fake_client.models.generate_content.call_count == MAX_ATTEMPTS

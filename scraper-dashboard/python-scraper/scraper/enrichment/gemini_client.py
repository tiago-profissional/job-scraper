from typing import TypeVar

import httpx
from google import genai
from google.genai import errors, types
from pydantic import BaseModel, ValidationError

from scraper.settings import get_api_key

GEMINI_MODEL = "gemini-2.5-flash-lite"
REQUEST_TIMEOUT_MS = 15_000
MAX_ATTEMPTS = 2
ModelT = TypeVar("ModelT", bound=BaseModel)


class GeminiStructuredOutputError(RuntimeError):
    pass


def generate_structured_output(
    prompt: str,
    response_schema: type[ModelT],
    *,
    client: genai.Client | None = None,
) -> ModelT:
    if client is None:
        api_key = get_api_key("GEMINI_API_KEY")
        if not api_key:
            raise GeminiStructuredOutputError("GEMINI_API_KEY is not configured.")
        client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(timeout=REQUEST_TIMEOUT_MS),
        )

    config = types.GenerateContentConfig(
        temperature=0,
        response_mime_type="application/json",
        response_schema=response_schema,
    )
    last_error: Exception | None = None

    for attempt in range(MAX_ATTEMPTS):
        try:
            response = client.models.generate_content(
                model=GEMINI_MODEL,
                contents=prompt,
                config=config,
            )
            parsed = getattr(response, "parsed", None)
            if isinstance(parsed, response_schema):
                return parsed
            if isinstance(parsed, dict):
                return response_schema.model_validate(parsed)

            response_text = getattr(response, "text", None)
            if isinstance(response_text, str) and response_text:
                return response_schema.model_validate_json(response_text)
            raise ValueError("Gemini returned no structured response.")
        except (
            errors.APIError,
            httpx.TimeoutException,
            TimeoutError,
            ValidationError,
            ValueError,
        ) as err:
            last_error = err
            if attempt + 1 == MAX_ATTEMPTS:
                break

    error_type = type(last_error).__name__ if last_error else "UnknownError"
    raise GeminiStructuredOutputError(
        f"Gemini structured output failed after {MAX_ATTEMPTS} attempts ({error_type})."
    ) from last_error

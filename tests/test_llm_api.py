"""OpenAI-compatible backend: request shape, key handling, errors."""

import io
import json
import urllib.error

import pytest

import molt.llm as llm_module
from molt.llm import (
    LLMError,
    OllamaClient,
    OpenAICompatClient,
    build_client,
)


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def read(self):
        if isinstance(self.payload, bytes):
            return self.payload
        return json.dumps(self.payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


def patch_urlopen(monkeypatch, payload=None, error=None):
    calls = []

    def fake_urlopen(request, timeout=None):
        calls.append(request)
        if error is not None:
            raise error
        return FakeResponse(payload)

    monkeypatch.setattr(llm_module.urllib.request, "urlopen", fake_urlopen)
    return calls


def header(request, name):
    for key, value in request.headers.items():
        if key.lower() == name.lower():
            return value
    return ""


def body_of(request):
    return json.loads(request.data.decode("utf-8"))


def completion(text="the answer"):
    return {"choices": [{"message": {"role": "assistant", "content": text}}]}


def test_posts_system_and_user_messages(monkeypatch):
    calls = patch_urlopen(monkeypatch, completion("hi there"))
    client = OpenAICompatClient(
        base_url="https://api.example.com/openai/v1/",
        model="some/model",
        api_key="sk-test",
    )

    assert client.generate("explain gravity", system="You are a tutor.") == "hi there"

    request = calls[0]
    assert request.full_url == "https://api.example.com/openai/v1/chat/completions"
    assert header(request, "Authorization") == "Bearer sk-test"
    payload = body_of(request)
    assert payload["model"] == "some/model"
    assert payload["messages"] == [
        {"role": "system", "content": "You are a tutor."},
        {"role": "user", "content": "explain gravity"},
    ]
    assert payload["stream"] is False


def test_no_key_means_no_authorization_header(monkeypatch):
    calls = patch_urlopen(monkeypatch, completion())
    OpenAICompatClient(base_url="https://x/y", model="m").generate("hi")
    assert header(calls[0], "Authorization") == ""


def test_system_is_optional(monkeypatch):
    calls = patch_urlopen(monkeypatch, completion())
    OpenAICompatClient(base_url="https://x/y", model="m").generate("only user")
    assert body_of(calls[0])["messages"] == [{"role": "user", "content": "only user"}]


def test_missing_base_url_is_rejected():
    with pytest.raises(LLMError) as excinfo:
        OpenAICompatClient(base_url="  ", model="m")
    assert "MOLT_API_BASE" in str(excinfo.value)


def test_http_error_becomes_llm_error(monkeypatch):
    error = urllib.error.HTTPError(
        "https://x/y", 401, "Unauthorized", {}, io.BytesIO(b'{"error": "bad key"}')
    )
    patch_urlopen(monkeypatch, error=error)
    with pytest.raises(LLMError) as excinfo:
        OpenAICompatClient(base_url="https://x/y", model="m", api_key="bad").generate("hi")
    assert "401" in str(excinfo.value)
    assert "bad key" in str(excinfo.value)


def test_network_error_becomes_llm_error(monkeypatch):
    patch_urlopen(monkeypatch, error=urllib.error.URLError("refused"))
    with pytest.raises(LLMError):
        OpenAICompatClient(base_url="https://x/y", model="m").generate("hi")


def test_invalid_json_becomes_llm_error(monkeypatch):
    patch_urlopen(monkeypatch, payload=b"not json")
    with pytest.raises(LLMError):
        OpenAICompatClient(base_url="https://x/y", model="m").generate("hi")


def test_missing_choices_becomes_llm_error(monkeypatch):
    patch_urlopen(monkeypatch, payload={"error": "quota"})
    with pytest.raises(LLMError):
        OpenAICompatClient(base_url="https://x/y", model="m").generate("hi")


def test_build_client_picks_backend():
    assert isinstance(build_client("ollama", host="http://h", model="m"), OllamaClient)
    assert isinstance(
        build_client("openai", api_base="https://x/y", model="m", api_key="k"),
        OpenAICompatClient,
    )


def test_build_client_rejects_unknown_backend():
    with pytest.raises(LLMError):
        build_client("telepathy")


def test_api_key_is_hidden_in_the_repr():
    client = OpenAICompatClient(base_url="https://x/y", model="m", api_key="sk-secret")
    assert "sk-secret" not in repr(client)
    assert "sk-secret" not in str(client)

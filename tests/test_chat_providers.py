import json
import subprocess

import pytest

from reflex.chat_providers import CodexCliChat, CodexProviderError, OpenAIResponsesChat


def fake_cli(tmp_path):
    path = tmp_path / "codex"
    path.write_text("fake executable")
    return path


def test_codex_cli_provider_uses_read_only_temp_workspace_and_typed_output(monkeypatch, tmp_path):
    executable = fake_cli(tmp_path)
    calls = []

    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        if argv[-1] == "--version":
            return subprocess.CompletedProcess(argv, 0, "codex-cli test-version\n", "")
        # The fake CLI writes into the isolated cwd passed by the provider.
        (kwargs["cwd"] / "response.json").write_text(json.dumps({"response": "upper_median"}))
        usage = json.dumps({"type": "event_msg", "payload": {"input_tokens": 12, "output_tokens": 3}})
        return subprocess.CompletedProcess(argv, 0, usage + "\n", "")

    monkeypatch.setattr(subprocess, "run", run)
    chat = CodexCliChat(executable=str(executable), max_calls=1, timeout=10)
    reply, usage = chat.reply_with_usage([{"role": "user", "content": "Pick a registered lens."}])
    assert reply == "upper_median"
    assert usage == {"prompt_eval_count": 12, "eval_count": 3}
    argv, kwargs = calls[1]
    assert argv[1:3] == ["--disable", "shell_tool"]
    assert "--sandbox" in argv and argv[argv.index("--sandbox") + 1] == "read-only"
    assert "--ephemeral" in argv and "--ignore-user-config" in argv
    assert kwargs["cwd"] != tmp_path and kwargs["cwd"].name.startswith("reflex-codex-chat-")
    metadata = chat.provider_metadata()
    assert metadata["provider"] == "codex-cli"
    assert metadata["cli_version"] == "codex-cli test-version"
    assert metadata["calls_used"] == 1
    assert metadata["total_tokens"] == {"prompt_tokens": 12, "completion_tokens": 3}
    with pytest.raises(CodexProviderError, match="budget exhausted"):
        chat.reply([{"role": "user", "content": "Second call"}])


def test_codex_cli_provider_accepts_bounded_long_json_response(monkeypatch, tmp_path):
    executable = fake_cli(tmp_path)

    def run(argv, **kwargs):
        if argv[-1] == "--version":
            return subprocess.CompletedProcess(argv, 0, "codex-cli test-version", "")
        payload = "x" * 5000
        (kwargs["cwd"] / "response.json").write_text(json.dumps({"response": payload}))
        usage = json.dumps({"input_tokens": 9, "output_tokens": 12}) + "\n"
        return subprocess.CompletedProcess(argv, 0, usage, "")

    monkeypatch.setattr(subprocess, "run", run)
    chat = CodexCliChat(executable=str(executable), max_calls=1)
    assert len(chat.reply([{"role": "user", "content": "Return a bounded ontology."}])) == 5000


def test_codex_cli_provider_surfaces_nonzero_exit_without_fallback(monkeypatch, tmp_path):
    executable = fake_cli(tmp_path)

    def run(argv, **kwargs):
        if argv[-1] == "--version":
            return subprocess.CompletedProcess(argv, 0, "codex-cli test-version", "")
        return subprocess.CompletedProcess(argv, 7, "", "sensitive diagnostics omitted")

    monkeypatch.setattr(subprocess, "run", run)
    chat = CodexCliChat(executable=str(executable), max_calls=2)
    with pytest.raises(CodexProviderError, match="exited with code 7"):
        chat.reply([{"role": "user", "content": "Try this"}])
    assert chat.provider_metadata()["calls"][0]["exit_code"] == 7
    assert "sensitive diagnostics omitted" not in str(chat.provider_metadata())


def test_codex_cli_provider_surfaces_timeout_and_invalid_structured_output(monkeypatch, tmp_path):
    executable = fake_cli(tmp_path)

    def timeout_run(argv, **kwargs):
        if argv[-1] == "--version":
            return subprocess.CompletedProcess(argv, 0, "codex-cli test-version", "")
        raise subprocess.TimeoutExpired(argv, kwargs["timeout"])

    monkeypatch.setattr(subprocess, "run", timeout_run)
    chat = CodexCliChat(executable=str(executable), timeout=2)
    with pytest.raises(CodexProviderError, match="timed out"):
        chat.reply([{"role": "user", "content": "Try this"}])
    assert chat.provider_metadata()["calls"][0]["status"] == "timeout"

    def invalid_run(argv, **kwargs):
        if argv[-1] == "--version":
            return subprocess.CompletedProcess(argv, 0, "codex-cli test-version", "")
        (kwargs["cwd"] / "response.json").write_text('{"response": 10, "extra": true}')
        usage = json.dumps({"input_tokens": 5, "output_tokens": 2}) + "\n"
        return subprocess.CompletedProcess(argv, 0, usage, "")

    monkeypatch.setattr(subprocess, "run", invalid_run)
    chat = CodexCliChat(executable=str(executable))
    with pytest.raises(CodexProviderError, match="failed the required output schema"):
        chat.reply([{"role": "user", "content": "Try this"}])
    assert chat.provider_metadata()["calls"][0]["status"] == "invalid_structured_response"
    assert chat.provider_metadata()["total_tokens"] == {"prompt_tokens": 5, "completion_tokens": 2}


def test_codex_provider_rejects_unbounded_or_fractional_limits(tmp_path):
    executable = fake_cli(tmp_path)
    with pytest.raises(ValueError, match="timeout must be between"):
        CodexCliChat(executable=str(executable), timeout=0)
    with pytest.raises(ValueError, match="call budget must be an integer"):
        CodexCliChat(executable=str(executable), max_calls=1.5)
    with pytest.raises(ValueError, match="call budget must be between"):
        CodexCliChat(executable=str(executable), max_calls=11)


def test_openai_responses_provider_uses_bounded_json_only_request(monkeypatch):
    import io
    from unittest.mock import patch

    monkeypatch.setenv("OPENAI_API_KEY", "test-key-never-reported")
    seen = {}

    class Response(io.BytesIO):
        status = 200

    def open_url(request, timeout):
        seen["request"] = request
        seen["timeout"] = timeout
        payload = {"output_text": '{"ontology_id":"typed"}',
                   "usage": {"input_tokens": 31, "output_tokens": 8}}
        return Response(json.dumps(payload).encode())

    with patch("urllib.request.urlopen", open_url):
        chat = OpenAIResponsesChat(model="test-model", timeout=20, max_calls=1)
        reply, usage = chat.reply_with_usage([{"role": "user", "content": "Synthetic only"}])
    assert reply == '{"ontology_id":"typed"}'
    assert usage == {"prompt_tokens": 31, "completion_tokens": 8}
    request = seen["request"]
    body = json.loads(request.data)
    assert request.full_url == "https://api.openai.com/v1/responses"
    assert request.get_header("Authorization") == "Bearer test-key-never-reported"
    assert body["store"] is False and "tools" not in body
    assert body["text"]["format"]["type"] == "json_object"
    assert seen["timeout"] == 20
    metadata = chat.provider_metadata()
    assert metadata["provider"] == "openai-responses"
    assert metadata["total_tokens"] == {"prompt_tokens": 31, "completion_tokens": 8}
    assert "test-key-never-reported" not in json.dumps(metadata)
    with pytest.raises(CodexProviderError, match="budget exhausted"):
        chat.reply([{"role": "user", "content": "Second call"}])


def test_openai_responses_provider_redacts_http_error_and_requires_key(monkeypatch):
    from unittest.mock import patch
    import urllib.error

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    chat = OpenAIResponsesChat()
    with pytest.raises(CodexProviderError, match="OPENAI_API_KEY is not set"):
        chat.reply([{"role": "user", "content": "x"}])
    monkeypatch.setenv("OPENAI_API_KEY", "do-not-print-this")
    http_error = urllib.error.HTTPError(chat._endpoint, 429, "limited",
                                       hdrs=None, fp=None)
    with patch("urllib.request.urlopen", side_effect=http_error):
        with pytest.raises(CodexProviderError, match="HTTP 429") as error:
            chat.reply([{"role": "user", "content": "x"}])
    assert "do-not-print-this" not in str(error.value)
    assert chat.provider_metadata()["calls"][0]["status"] == "http_error"

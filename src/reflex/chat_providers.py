"""Bounded chat providers shared by Builder, Lab, and application experiments.

Codex CLI calls use an isolated temporary working directory, read-only
sandboxing, structured output validation, and a finite per-instance call budget.
This module never runs model-generated text as code or shell commands.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from time import monotonic
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError


class CodexProviderError(RuntimeError):
    """A Codex CLI call failed; diagnostics avoid echoing prompts or secrets."""


class CodexReply(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    response: str = Field(min_length=1, max_length=12000)


class CodexCliChat:
    """A local Codex CLI-backed chat model with no write or action capability."""

    provider = "codex-cli"

    def __init__(self, *, executable: str | None = None, model: str = "gpt-6-luna",
                 reasoning_effort: str = "low", timeout: float | None = None,
                 max_calls: int | None = None):
        if reasoning_effort != "low":
            raise ValueError("Codex chat reasoning effort is fixed to low")
        if executable or os.getenv("REFLEX_CODEX_CLI"):
            self.cli_installation = "configured"
        elif Path("/Applications/Codex.app/Contents/Resources/codex-cli/bin/codex").is_file():
            self.cli_installation = "bundled-app"
        else:
            self.cli_installation = "PATH"
        self.executable = self._resolve_executable(executable)
        self.model = model
        self.reasoning_effort = reasoning_effort
        timeout_value = timeout if timeout is not None else os.getenv("REFLEX_CODEX_TIMEOUT_SECONDS", "150")
        budget_value = max_calls if max_calls is not None else os.getenv("REFLEX_CODEX_MAX_CALLS", "2")
        self.timeout = self._bounded_number(timeout_value,
                                            low=1, high=300, label="timeout")
        budget_number = self._bounded_number(budget_value, low=1, high=10, label="call budget")
        if not budget_number.is_integer():
            raise ValueError("Codex call budget must be an integer")
        self.max_calls = int(budget_number)
        self.calls: list[dict[str, Any]] = []
        self._last_usage: dict[str, int] = {}
        self.cli_version = self._read_version()

    @staticmethod
    def _bounded_number(value: Any, *, low: int, high: int, label: str) -> float:
        try:
            number = float(value)
        except (TypeError, ValueError) as error:
            raise ValueError(f"Codex {label} must be numeric") from error
        if not low <= number <= high:
            raise ValueError(f"Codex {label} must be between {low} and {high}")
        return number

    @staticmethod
    def _resolve_executable(explicit: str | None) -> str:
        candidates = [explicit, os.getenv("REFLEX_CODEX_CLI"),
                      "/Applications/Codex.app/Contents/Resources/codex-cli/bin/codex"]
        for candidate in candidates:
            if candidate and Path(candidate).is_file():
                return str(Path(candidate).resolve())
        found = shutil.which("codex")
        if found:
            return str(Path(found).resolve())
        raise CodexProviderError("Codex CLI not found; set REFLEX_CODEX_CLI to an executable path")

    def _read_version(self) -> str:
        try:
            result = subprocess.run([self.executable, "--version"], capture_output=True,
                                    text=True, timeout=10, check=False)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise CodexProviderError("Codex CLI version check failed") from error
        if result.returncode != 0:
            raise CodexProviderError(f"Codex CLI version check exited with code {result.returncode}")
        version = result.stdout.strip()
        if not version:
            raise CodexProviderError("Codex CLI returned an empty version")
        return version[:100]

    def reply(self, messages: list[dict[str, str]]) -> str:
        text, _usage = self.reply_with_usage(messages)
        return text

    def reply_with_usage(self, messages: list[dict[str, str]]) -> tuple[str, dict[str, int]]:
        if len(self.calls) >= self.max_calls:
            self.calls.append({"status": "call_budget_exhausted", "exit_code": None})
            raise CodexProviderError("Codex call budget exhausted")
        prompt = self._prompt(messages)
        schema = {"type": "object", "properties": {"response": {"type": "string"}},
                  "required": ["response"], "additionalProperties": False}
        started = monotonic()
        call: dict[str, Any] = {"call": len(self.calls) + 1, "status": "started", "exit_code": None}
        self.calls.append(call)
        try:
            with tempfile.TemporaryDirectory(prefix="reflex-codex-chat-") as folder:
                root = Path(folder)
                schema_path = root / "response.schema.json"
                response_path = root / "response.json"
                schema_path.write_text(json.dumps(schema))
                argv = [self.executable, "--disable", "shell_tool", "exec", "--skip-git-repo-check", "--sandbox", "read-only",
                        "--ephemeral", "--ignore-user-config", "-C", str(root), "-m", self.model,
                        "-c", 'model_reasoning_effort="low"', "--output-schema", str(schema_path),
                        "--output-last-message", str(response_path), "--json", "-"]
                result = subprocess.run(argv, input=prompt, cwd=root, capture_output=True,
                                        text=True, timeout=self.timeout, check=False)
                call["exit_code"] = result.returncode
                call["duration_seconds"] = round(monotonic() - started, 3)
                if result.returncode != 0:
                    call["status"] = "cli_error"
                    raise CodexProviderError(f"Codex CLI exited with code {result.returncode}")
                # Capture usage before output validation so even rejected model
                # proposals retain accurate call/token accounting.
                usage = self._extract_usage(result.stdout)
                self._last_usage = usage
                call["token_usage"] = usage
                if usage.get("prompt_tokens") is not None:
                    call["prompt_tokens"] = usage["prompt_tokens"]
                if usage.get("completion_tokens") is not None:
                    call["completion_tokens"] = usage["completion_tokens"]
                try:
                    parsed = json.loads(response_path.read_text())
                    reply = CodexReply.model_validate(parsed)
                except (OSError, json.JSONDecodeError, ValidationError) as error:
                    call["status"] = "invalid_structured_response"
                    raise CodexProviderError("Codex CLI response failed the required output schema") from error
                call.update({"status": "succeeded", "response_valid": True, "token_usage": usage})
                return reply.response.strip(), {
                    **({"prompt_eval_count": usage["prompt_tokens"]} if "prompt_tokens" in usage else {}),
                    **({"eval_count": usage["completion_tokens"]} if "completion_tokens" in usage else {}),
                }
        except subprocess.TimeoutExpired as error:
            call.update({"status": "timeout", "duration_seconds": round(monotonic() - started, 3)})
            raise CodexProviderError(f"Codex CLI timed out after {self.timeout:g} seconds") from error
        except OSError as error:
            call.update({"status": "launch_error", "duration_seconds": round(monotonic() - started, 3)})
            raise CodexProviderError("Codex CLI could not be started") from error

    @staticmethod
    def _prompt(messages: list[dict[str, str]]) -> str:
        if not messages:
            raise ValueError("Codex chat needs at least one message")
        serialized = json.dumps(messages, ensure_ascii=False)
        if len(serialized) > 24_000:
            raise ValueError("Codex chat input exceeds the 24,000-character bound")
        return ("You are the conversation-only REFLEX provider. Do not use tools, "
                "inspect files, write files, execute commands, or perform actions. "
                "Only answer the chat request. Return the response in the required JSON schema.\n"
                "Messages (JSON):\n" + serialized)

    @staticmethod
    def _extract_usage(stdout: str) -> dict[str, int]:
        """Read model token counts when Codex JSONL includes them."""
        usage: dict[str, int] = {}

        def visit(value: Any) -> None:
            if isinstance(value, dict):
                for source, target in (("input_tokens", "prompt_tokens"),
                                       ("prompt_tokens", "prompt_tokens"),
                                       ("output_tokens", "completion_tokens"),
                                       ("completion_tokens", "completion_tokens")):
                    count = value.get(source)
                    if isinstance(count, int) and not isinstance(count, bool):
                        usage[target] = count
                for child in value.values():
                    visit(child)
            elif isinstance(value, list):
                for child in value:
                    visit(child)

        for line in stdout.splitlines():
            try:
                visit(json.loads(line))
            except json.JSONDecodeError:
                continue
        return usage

    def provider_metadata(self) -> dict[str, Any]:
        token_calls = [call.get("token_usage", {}) for call in self.calls if "token_usage" in call]
        totals = {key: sum(usage.get(key, 0) for usage in token_calls)
                  for key in ("prompt_tokens", "completion_tokens")
                  if any(key in usage for usage in token_calls)}
        return {"provider": self.provider, "model": self.model, "cli_version": self.cli_version,
                "cli_installation": self.cli_installation, "reasoning_effort": self.reasoning_effort,
                "sandbox": "read-only", "working_directory": "temporary isolated directory",
                "max_calls": self.max_calls, "calls_used": len(self.calls),
                "calls_succeeded": sum(call.get("status") == "succeeded" for call in self.calls),
                "calls": list(self.calls), "total_tokens": totals or None,
                "timeout_seconds": self.timeout}


class OpenAIResponsesChat:
    """Bounded OpenAI Responses API chat provider with no tools or state reuse.

    The API key is read from the process environment and is never included in
    provider metadata or exception messages. Callers remain responsible for
    validating returned text against their own typed contract.
    """

    provider = "openai-responses"

    def __init__(self, *, model: str | None = None, timeout: float = 90,
                 max_calls: int = 1, max_output_tokens: int = 4000):
        self.model = model or os.getenv("REFLEX_OPENAI_MODEL", "gpt-6.2-sol")
        self.timeout = CodexCliChat._bounded_number(timeout, low=1, high=300, label="OpenAI timeout")
        budget = CodexCliChat._bounded_number(max_calls, low=1, high=10, label="OpenAI call budget")
        if not budget.is_integer():
            raise ValueError("OpenAI call budget must be an integer")
        self.max_calls = int(budget)
        output_budget = CodexCliChat._bounded_number(max_output_tokens, low=1, high=12000,
                                                     label="OpenAI output token budget")
        if not output_budget.is_integer():
            raise ValueError("OpenAI output token budget must be an integer")
        self.max_output_tokens = int(output_budget)
        self.calls: list[dict[str, Any]] = []
        self._endpoint = "https://api.openai.com/v1/responses"

    def reply(self, messages: list[dict[str, str]]) -> str:
        text, _usage = self.reply_with_usage(messages)
        return text

    def reply_with_usage(self, messages: list[dict[str, str]]) -> tuple[str, dict[str, int]]:
        if len(self.calls) >= self.max_calls:
            self.calls.append({"status": "call_budget_exhausted"})
            raise CodexProviderError("OpenAI API call budget exhausted")
        api_key = os.getenv("OPENAI_API_KEY")
        if not api_key:
            raise CodexProviderError("OPENAI_API_KEY is not set")
        if not messages or any(not isinstance(item.get("content"), str) for item in messages):
            raise ValueError("OpenAI chat needs non-empty string message content")
        prompt = json.dumps(messages, ensure_ascii=False)
        if len(prompt) > 24_000:
            raise ValueError("OpenAI chat input exceeds the 24,000-character bound")
        call: dict[str, Any] = {"call": len(self.calls) + 1, "status": "started"}
        self.calls.append(call)
        started = monotonic()
        body = json.dumps({"model": self.model, "input": messages,
            "max_output_tokens": self.max_output_tokens, "store": False,
            "text": {"format": {"type": "json_object"}}}).encode("utf-8")
        request = urllib.request.Request(self._endpoint, data=body, method="POST", headers={
            "Authorization": f"Bearer {api_key}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                response_body = response.read(1_000_001)
                call["http_status"] = getattr(response, "status", 200)
            if len(response_body) > 1_000_000:
                call["status"] = "response_too_large"
                raise CodexProviderError("OpenAI API response exceeded the 1 MB limit")
            result = json.loads(response_body)
            text = result.get("output_text")
            if not isinstance(text, str) or not text.strip():
                fragments = [part.get("text") for item in result.get("output", [])
                    if isinstance(item, dict) for part in item.get("content", [])
                    if isinstance(part, dict) and part.get("type") == "output_text"]
                text = "\n".join(fragment for fragment in fragments if isinstance(fragment, str))
            if not text.strip():
                call["status"] = "invalid_response"
                raise CodexProviderError("OpenAI API returned no text output")
            usage = result.get("usage", {})
            tokens = {}
            if isinstance(usage.get("input_tokens"), int):
                tokens["prompt_tokens"] = usage["input_tokens"]
            if isinstance(usage.get("output_tokens"), int):
                tokens["completion_tokens"] = usage["output_tokens"]
            call.update({"status": "succeeded", "response_valid": True,
                         "duration_seconds": round(monotonic() - started, 3),
                         "token_usage": tokens})
            return text.strip(), tokens
        except urllib.error.HTTPError as error:
            call.update({"status": "http_error", "http_status": error.code,
                         "duration_seconds": round(monotonic() - started, 3)})
            raise CodexProviderError(f"OpenAI API request failed with HTTP {error.code}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            call.update({"status": "transport_error", "duration_seconds": round(monotonic() - started, 3)})
            if isinstance(error, TimeoutError):
                raise CodexProviderError(f"OpenAI API timed out after {self.timeout:g} seconds") from None
            raise CodexProviderError("OpenAI API transport failed; details omitted") from None
        except (json.JSONDecodeError, UnicodeDecodeError, AttributeError, TypeError) as error:
            call.update({"status": "invalid_response", "duration_seconds": round(monotonic() - started, 3)})
            raise CodexProviderError("OpenAI API returned an invalid response") from None

    def provider_metadata(self) -> dict[str, Any]:
        token_calls = [item.get("token_usage", {}) for item in self.calls if "token_usage" in item]
        totals = {key: sum(item.get(key, 0) for item in token_calls)
            for key in ("prompt_tokens", "completion_tokens")
            if any(key in item for item in token_calls)}
        return {"provider": self.provider, "model": self.model, "endpoint": self._endpoint,
            "max_calls": self.max_calls, "calls_used": len(self.calls),
            "calls_succeeded": sum(item.get("status") == "succeeded" for item in self.calls),
            "max_output_tokens": self.max_output_tokens, "timeout_seconds": self.timeout,
            "tools_enabled": False, "state_reuse": False, "store": False,
            "calls": list(self.calls), "total_tokens": totals or None}


def create_chat_provider(name: str):
    """Create the common conversational provider used by Builder and Lab."""
    if name == "codex":
        return CodexCliChat()
    if name == "openai":
        return OpenAIResponsesChat()
    from .builder import DeterministicChat, OllamaChat
    if name == "ollama":
        return OllamaChat()
    if name == "deterministic":
        return DeterministicChat()
    raise ValueError(f"unsupported chat provider {name!r}")


__all__ = ["CodexCliChat", "CodexProviderError", "CodexReply", "OpenAIResponsesChat",
           "create_chat_provider"]

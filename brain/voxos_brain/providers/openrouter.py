"""OpenRouter chat completions as the planner / VLM (ADR-0007; facts checked in docs/DEPENDENCIES.md).

- POST {base_url}/chat/completions, `Authorization: Bearer <key>`.
- Structured output: `response_format = {"type": "json_schema", "json_schema": {"name", "strict": true,
  "schema"}}` with `provider.require_parameters = true`, so a provider that cannot honour the schema is
  never picked (without it OpenRouter treats response_format as a soft preference).
- `provider.data_collection` / `provider.zdr` from config (default: deny data collection).
- PII is redacted from the system and user text before it leaves the Mac (PRD §8, `trust.redaction`).
  Images are not redacted (vision tier, Phase 5).
- temperature 0 (PRD §5.5) only where the model lists `temperature` in its `supported_parameters`
  (GET {base_url}/models, cached). Sonnet 5.5 does not, and with `require_parameters` an unsupported
  parameter would leave no provider at all (ADR-0007). The model must list `structured_outputs`.
- Usage and cost come from the response `usage` (`cost` in USD).
- Every reply is validated with Pydantic anyway; one repair attempt with the error, then
  `invalid_output` (PRD §3.2: fail safe).
- Health: GET {base_url}/key (no tokens spent): checks the key and the remaining limit.

No automatic retries on transport errors: the loops own retry and degradation (PRD §3.1).
"""

from __future__ import annotations

import base64
import json
import logging
import time
from collections.abc import Callable, Sequence
from typing import Any

import httpx
from pydantic import BaseModel, ValidationError

from voxos_brain.providers.base import Health, Image, LLMResult, Location, M, Usage
from voxos_brain.providers.errors import ErrorKind, ProviderError
from voxos_brain.providers.secrets import OPENROUTER, SecretStore
from voxos_brain.trust.redaction import redact_text

log = logging.getLogger(__name__)
NAME = "openrouter"


def strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    """The model's JSON Schema in strict form: every object closed and every property required
    (optional fields stay nullable). Pydantic still validates the reply, so defaults are kept."""
    schema = model.model_json_schema()

    def fix(node: Any) -> None:
        if isinstance(node, dict):
            if node.get("type") == "object" and "properties" in node:
                node["additionalProperties"] = False
                node["required"] = list(node["properties"])
            node.pop("default", None)
            node.pop("title", None)
            for v in node.values():
                fix(v)
        elif isinstance(node, list):
            for v in node:
                fix(v)

    fix(schema)
    return schema


def _error_from_response(resp: httpx.Response) -> ProviderError:
    status = resp.status_code
    message = f"HTTP {status}"
    limit_source = ""
    try:
        err = resp.json().get("error") or {}
        message = str(err.get("message") or message)[:300]
        meta = err.get("metadata") or {}
        limit_source = str(meta.get("limit_source") or "")
    except (ValueError, AttributeError):
        pass
    retry_after: float | None = None
    if ra := resp.headers.get("retry-after"):
        try:
            retry_after = float(ra)
        except ValueError:
            retry_after = None
    if status == 401:
        kind = ErrorKind.auth
    elif status == 402 or (status == 403 and limit_source):
        kind = ErrorKind.quota
    elif status == 403:
        kind = ErrorKind.auth
    elif status == 408:
        kind = ErrorKind.timeout
    elif status == 429:
        kind = ErrorKind.rate_limit
    elif status >= 500:
        kind = ErrorKind.unavailable
    else:
        kind = ErrorKind.bad_request
    return ProviderError(NAME, kind, message, status=status, retry_after_s=retry_after)


class OpenRouterLLM:
    """A `StructuredLLM` over one OpenRouter model id."""

    location: Location = "cloud"

    def __init__(
        self,
        model: str,
        secrets: SecretStore,
        *,
        base_url: str = "https://openrouter.ai/api/v1",
        data_collection: str = "deny",
        zdr: bool = False,
        max_output_tokens: int = 4096,
        timeout_s: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not model:
            raise ValueError("OpenRouter model id is empty (config models.planner / models.vlm)")
        self.name = f"{NAME}:{model}"
        self.model = model
        self._secrets = secrets
        self._key: str | None = None
        self._base = base_url.rstrip("/")
        self._provider_prefs: dict[str, Any] = {
            "require_parameters": True,
            "data_collection": data_collection,
        }
        if zdr:
            self._provider_prefs["zdr"] = True
        self._max_tokens = max_output_tokens
        self._timeout = timeout_s
        # Idle connections are kept for a minute (httpx default: 5 s), so a command after a pause reuses the
        # warm TLS connection that push-to-talk opened (ADR-0022).
        self._client = httpx.AsyncClient(
            timeout=timeout_s, transport=transport, limits=httpx.Limits(keepalive_expiry=60.0)
        )
        self._params: frozenset[str] | None = None

    async def warm(self) -> None:
        """Open (or keep) the connection and cache the model's parameters before the first call. Never
        raises: warming is an optimisation, the real call reports any error."""
        try:
            await self.supported_parameters()
            await self._client.get(f"{self._base}/key", headers=self._auth())  # tiny; keeps TLS warm
        except Exception as e:
            log.debug("warm failed", extra={"error": type(e).__name__})

    async def supported_parameters(self) -> frozenset[str]:
        """The model's `supported_parameters` from the public model list (no key needed), cached."""
        if self._params is None:
            try:
                resp = await self._client.get(f"{self._base}/models")
            except httpx.TimeoutException:
                raise ProviderError(NAME, ErrorKind.timeout, "model list: no reply") from None
            except httpx.TransportError as e:
                raise ProviderError(NAME, ErrorKind.unavailable, f"model list: {type(e).__name__}") from None
            if resp.status_code != 200:
                raise _error_from_response(resp)
            entry = next((m for m in resp.json().get("data", []) if m.get("id") == self.model), None)
            if entry is None:
                raise ProviderError(NAME, ErrorKind.bad_request, f"model {self.model!r} is not on OpenRouter")
            self._params = frozenset(entry.get("supported_parameters") or [])
        return self._params

    def _auth(self) -> dict[str, str]:
        if self._key is None:
            self._key = self._secrets.get(OPENROUTER)
        if not self._key:
            raise ProviderError(
                NAME, ErrorKind.missing_key, "OPENROUTER_API_KEY is not set (VoxOS Settings, or .env)"
            )
        return {"Authorization": f"Bearer {self._key}"}

    async def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        headers = self._auth()
        try:
            resp = await self._client.post(f"{self._base}{path}", json=body, headers=headers)
        except httpx.TimeoutException:
            raise ProviderError(NAME, ErrorKind.timeout, f"no reply within {self._timeout:g} s") from None
        except httpx.TransportError as e:
            raise ProviderError(NAME, ErrorKind.unavailable, f"network error: {type(e).__name__}") from None
        if resp.status_code != 200:
            if resp.status_code == 401:
                self._key = None  # re-read next time: the user may have replaced the key
            raise _error_from_response(resp)
        try:
            data = resp.json()
        except ValueError:
            raise ProviderError(NAME, ErrorKind.unavailable, "reply is not JSON") from None
        if isinstance(data, dict) and data.get("error"):
            # Some upstream failures arrive with HTTP 200 and an error object.
            err = data["error"]
            raise ProviderError(NAME, ErrorKind.unavailable, str(err.get("message", err))[:300])
        if not isinstance(data, dict):
            raise ProviderError(NAME, ErrorKind.unavailable, "reply is not a JSON object")
        return data

    @staticmethod
    def _user_content(user: str, images: Sequence[Image]) -> str | list[dict[str, Any]]:
        if not images:
            return user
        parts: list[dict[str, Any]] = [{"type": "text", "text": user}]
        for img in images:
            url = f"data:{img.media_type};base64,{base64.b64encode(img.data).decode()}"
            parts.append({"type": "image_url", "image_url": {"url": url}})
        return parts

    async def _json_request(
        self,
        system: str,
        user: str,
        output: type[BaseModel],
        *,
        images: Sequence[Image] = (),
        max_tokens: int | None = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """The structured-output request body (without messages) and the messages, for both call styles."""
        system_content: str | list[dict[str, Any]] = redact_text(system)
        if self.model.startswith("anthropic/"):
            # Prompt caching (docs/DEPENDENCIES.md): the system prompt is the same on every planner call, so
            # it is cached (read at 0.1x the input price). Explicit breakpoint on the system block.
            system_content = [
                {"type": "text", "text": system_content, "cache_control": {"type": "ephemeral"}}
            ]
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_content},
            {"role": "user", "content": self._user_content(redact_text(user), images)},
        ]
        params = await self.supported_parameters()
        if "structured_outputs" not in params:
            raise ProviderError(
                NAME, ErrorKind.unsupported, f"{self.model} does not support structured outputs"
            )
        body: dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens or self._max_tokens,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": output.__name__, "strict": True, "schema": strict_schema(output)},
            },
            "provider": self._provider_prefs,
        }
        if "temperature" in params:
            body["temperature"] = 0
        if self.model.startswith("anthropic/"):
            body["cache_control"] = {"type": "ephemeral"}  # automatic breakpoint (OpenRouter docs)
        return body, messages

    async def complete_json(
        self,
        system: str,
        user: str,
        output: type[M],
        *,
        images: Sequence[Image] = (),
        max_tokens: int | None = None,
    ) -> LLMResult[M]:
        body, messages = await self._json_request(system, user, output, images=images, max_tokens=max_tokens)
        t0 = time.perf_counter()
        in_tok = out_tok = cached_tok = 0
        cost: float | None = None
        used_model = self.model
        for attempt in (1, 2):
            data = await self._post("/chat/completions", {**body, "messages": messages})
            usage = data.get("usage") or {}
            in_tok += int(usage.get("prompt_tokens") or 0)
            details = usage.get("prompt_tokens_details") or {}
            cached_tok += int(details.get("cached_tokens") or 0)
            out_tok += int(usage.get("completion_tokens") or 0)
            if isinstance(usage.get("cost"), int | float):
                cost = (cost or 0.0) + float(usage["cost"])
            used_model = str(data.get("model") or used_model)
            choice = (data.get("choices") or [{}])[0]
            text = (choice.get("message") or {}).get("content") or ""
            finish = choice.get("finish_reason")
            try:
                if finish == "length":
                    raise ValueError("the reply was cut off at max_tokens")
                value = output.model_validate(json.loads(text))
            except (ValueError, ValidationError) as e:
                if attempt == 2:
                    raise ProviderError(
                        NAME, ErrorKind.invalid_output, f"reply failed validation twice: {_short(e)}"
                    ) from None
                messages += [
                    {"role": "assistant", "content": text},
                    {
                        "role": "user",
                        "content": "That reply was invalid: "
                        f"{_short(e)}. Reply again with only JSON that matches the schema.",
                    },
                ]
                continue
            return LLMResult(
                value=value,
                usage=Usage(in_tok, out_tok, cost, (time.perf_counter() - t0) * 1000, cached_tok),
                model=used_model,
                attempts=attempt,
            )
        raise AssertionError("unreachable")

    async def stream_json(
        self,
        system: str,
        user: str,
        output: type[M],
        *,
        on_text: Callable[[str], None],
        images: Sequence[Image] = (),
        max_tokens: int | None = None,
    ) -> LLMResult[M]:
        """Like `complete_json`, streamed (ADR-0032): every text delta goes to `on_text` as it arrives, so the
        caller can read the reply while it is written. One attempt: an invalid reply raises `invalid_output`
        (the caller decides whether to retry without streaming). OpenRouter's SSE (docs/DEPENDENCIES.md):
        `: …` keep-alive comments, `data: {chunk}` lines, a final chunk carrying `usage` (tokens and cost)
        before `data: [DONE]`; an error after the stream began is a chunk with `error` (HTTP stays 200)."""
        body, messages = await self._json_request(system, user, output, images=images, max_tokens=max_tokens)
        headers = self._auth()
        t0 = time.perf_counter()
        parts: list[str] = []
        usage: dict[str, Any] = {}
        used_model = self.model
        finish: str | None = None
        try:
            async with self._client.stream(
                "POST",
                f"{self._base}/chat/completions",
                json={**body, "messages": messages, "stream": True},
                headers=headers,
            ) as resp:
                if resp.status_code != 200:
                    await resp.aread()
                    if resp.status_code == 401:
                        self._key = None
                    raise _error_from_response(resp)
                async for line in resp.aiter_lines():
                    chunk = parse_sse_line(line)
                    if chunk is None:
                        continue
                    if chunk is DONE:
                        break
                    assert isinstance(chunk, dict)
                    if chunk.get("error"):
                        err = chunk["error"]
                        msg = err.get("message", err) if isinstance(err, dict) else err
                        raise ProviderError(NAME, ErrorKind.unavailable, str(msg)[:300])
                    if isinstance(chunk.get("usage"), dict):
                        usage = chunk["usage"]
                    used_model = str(chunk.get("model") or used_model)
                    for choice in chunk.get("choices") or []:
                        delta = (choice.get("delta") or {}).get("content")
                        if delta:
                            parts.append(delta)
                            on_text(delta)
                        finish = choice.get("finish_reason") or finish
        except httpx.TimeoutException:
            raise ProviderError(NAME, ErrorKind.timeout, f"no reply within {self._timeout:g} s") from None
        except httpx.TransportError as e:
            raise ProviderError(NAME, ErrorKind.unavailable, f"network error: {type(e).__name__}") from None
        if finish == "error":
            raise ProviderError(NAME, ErrorKind.unavailable, "the stream ended with an error")
        text = "".join(parts)
        try:
            if finish == "length":
                raise ValueError("the reply was cut off at max_tokens")
            value = output.model_validate(json.loads(text))
        except (ValueError, ValidationError) as e:
            raise ProviderError(
                NAME, ErrorKind.invalid_output, f"streamed reply invalid: {_short(e)}"
            ) from None
        details = usage.get("prompt_tokens_details") or {}
        cost = float(usage["cost"]) if isinstance(usage.get("cost"), int | float) else None
        return LLMResult(
            value=value,
            usage=Usage(
                int(usage.get("prompt_tokens") or 0),
                int(usage.get("completion_tokens") or 0),
                cost,
                (time.perf_counter() - t0) * 1000,
                int(details.get("cached_tokens") or 0),
            ),
            model=used_model,
            attempts=1,
        )

    async def health(self) -> Health:
        t0 = time.perf_counter()
        try:
            headers = self._auth()
            resp = await self._client.get(f"{self._base}/key", headers=headers)
            ms = (time.perf_counter() - t0) * 1000
            if resp.status_code != 200:
                raise _error_from_response(resp)
            info = (resp.json() or {}).get("data") or {}
        except ProviderError as e:
            return Health(
                self.name, "cloud", False, f"{e.kind}: {e.message}", (time.perf_counter() - t0) * 1000
            )
        except httpx.HTTPError as e:
            return Health(self.name, "cloud", False, f"unavailable: {type(e).__name__}")
        try:
            params = await self.supported_parameters()
        except ProviderError as e:
            return Health(self.name, "cloud", False, f"{e.kind}: {e.message}", ms)
        if "structured_outputs" not in params:
            return Health(self.name, "cloud", False, "unsupported: model has no structured outputs", ms)
        remaining = info.get("limit_remaining")
        if isinstance(remaining, int | float) and remaining <= 0:
            return Health(self.name, "cloud", False, "quota: key limit reached", ms)
        detail = "key ok" + (f", limit remaining {remaining}" if remaining is not None else "")
        return Health(self.name, "cloud", True, detail, ms)

    async def aclose(self) -> None:
        await self._client.aclose()


DONE = object()  # `data: [DONE]`


def parse_sse_line(line: str) -> dict[str, Any] | object | None:
    """One SSE line: a chunk dict, `DONE`, or None (blank lines, `:` keep-alive comments, other fields)."""
    line = line.strip()
    if not line or line.startswith(":") or not line.startswith("data:"):
        return None
    data = line[5:].strip()
    if data == "[DONE]":
        return DONE
    try:
        chunk = json.loads(data)
    except json.JSONDecodeError:
        return None
    return chunk if isinstance(chunk, dict) else None


def _short(e: Exception) -> str:
    return " ".join(str(e).split())[:300]

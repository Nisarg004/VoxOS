"""Client for the bench test-control API (docs/EVALS.md)."""

from __future__ import annotations

import time
from typing import Any

import httpx

DEFAULT_URLS = {"native": "http://127.0.0.1:47811", "web": "http://127.0.0.1:47812"}


class BenchError(RuntimeError):
    pass


class BenchClient:
    def __init__(self, base_url: str, *, transport: httpx.BaseTransport | None = None, timeout: float = 10.0):
        self.base_url = base_url.rstrip("/")
        self._http = httpx.Client(base_url=self.base_url, timeout=timeout, transport=transport)

    def close(self) -> None:
        self._http.close()

    def _call(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            r = self._http.request(method, path, json=body)
        except httpx.HTTPError as e:
            raise BenchError(f"{self.base_url}{path}: {e}") from e
        if r.status_code >= 400:
            raise BenchError(f"{method} {path} -> {r.status_code}: {r.text[:300]}")
        data = r.json()
        if not isinstance(data, dict):
            raise BenchError(f"{path}: expected a JSON object")
        return data

    def health(self) -> dict[str, Any]:
        return self._call("GET", "/__bench/health")

    def state(self) -> dict[str, Any]:
        return self._call("GET", "/__bench/state")

    def reset(self, **params: Any) -> dict[str, Any]:
        return self._call("POST", "/__bench/reset", {k: v for k, v in params.items() if v is not None})

    def oracle(self, body: dict[str, Any]) -> dict[str, Any]:
        return self._call("POST", "/__bench/oracle", body)

    def wait_ready(self, timeout: float = 30.0) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        last: Exception | None = None
        while time.monotonic() < deadline:
            try:
                h = self.health()
                if h.get("ok"):
                    return h
            except BenchError as e:
                last = e
            time.sleep(0.25)
        raise BenchError(f"bench at {self.base_url} not ready after {timeout:.0f}s: {last}")

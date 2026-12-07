"""Shared test helpers: a fake HTTP session that returns recorded-style API payloads,
and settings pointed at a temporary data folder."""
from __future__ import annotations

import copy
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from jobhunter import config

FIXTURES = Path(__file__).parent / "fixtures"


def days_ago(n: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=n)).isoformat()


class FakeResponse:
    def __init__(self, payload, url: str, status: int = 200):
        self._payload, self.url, self.status_code = payload, url, status
        self.text = payload if isinstance(payload, str) else json.dumps(payload)

    @property
    def ok(self):
        return self.status_code < 400

    def json(self):
        return copy.deepcopy(self._payload)

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(f"{self.status_code} for {self.url}", response=self)


class FakeSession:
    """routes: list of (substring_in_url, payload or callable(url, kwargs) -> payload)."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def _answer(self, method, url, kw):
        self.calls.append((method, url, kw))
        for needle, payload in self.routes:
            if needle in url:
                if callable(payload):
                    payload = payload(url, kw)
                if isinstance(payload, int):
                    return FakeResponse({}, url, payload)
                return FakeResponse(payload, url)
        return FakeResponse({"error": "not found"}, url, 404)

    def get(self, url, **kw):
        return self._answer("GET", url, kw)

    def post(self, url, **kw):
        return self._answer("POST", url, kw)


@pytest.fixture
def settings(tmp_path, monkeypatch):
    for k in config.SECRET_NAMES:
        monkeypatch.delenv(k, raising=False)
    s = config.load(data_dir=tmp_path / "data")
    s.settings.setdefault("http", {})["delay_between_requests"] = 0
    s.env = {k: "" for k in config.SECRET_NAMES}
    return s

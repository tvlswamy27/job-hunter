"""Shared plumbing for every source: a polite HTTP session with retries,
date parsing, and the Source base class."""
from __future__ import annotations

import logging
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Callable, Iterable

import requests
from dateutil import parser as dateparser
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from jobhunter.config import Settings
from jobhunter.models import Job

log = logging.getLogger("jobhunter.sources")

USER_AGENT = "Mozilla/5.0 (compatible; PersonalJobHunter/2.0; personal job search, 1 run/day)"


class SourceSkipped(Exception):
    """Raised when a source cannot run (e.g. missing API key). Not an error."""


def make_session(settings: Settings) -> requests.Session:
    http = settings.settings.get("http", {})
    retry = Retry(total=http.get("retries", 3), backoff_factor=1.5,
                  status_forcelist=(429, 500, 502, 503, 504),
                  allowed_methods=("GET", "POST"), respect_retry_after_header=True)
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json, text/html;q=0.9"})
    s.mount("https://", HTTPAdapter(max_retries=retry))
    s.mount("http://", HTTPAdapter(max_retries=retry))
    return s


def parse_date(value) -> datetime | None:
    """Handles ISO strings, epoch milliseconds and 'Posted 3 Days Ago' style text."""
    if value in (None, ""):
        return None
    try:
        if isinstance(value, (int, float)):
            secs = value / 1000 if value > 10**11 else value
            return datetime.fromtimestamp(secs, tz=timezone.utc)
        text = str(value).strip()
        rel = relative_date(text)
        if rel:
            return rel
        dt = dateparser.parse(text)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (ValueError, OverflowError, TypeError):
        return None


_REL = re.compile(r"(\d+)\+?\s*(minute|hour|day|week|month)s?\s*ago", re.I)


def relative_date(text: str) -> datetime | None:
    now = datetime.now(timezone.utc)
    t = text.lower()
    if "today" in t or "just posted" in t or "just now" in t:
        return now
    if "yesterday" in t:
        return now - timedelta(days=1)
    m = _REL.search(t)
    if not m:
        return None
    n, unit = int(m.group(1)), m.group(2).lower()
    delta = {"minute": timedelta(minutes=n), "hour": timedelta(hours=n), "day": timedelta(days=n),
             "week": timedelta(weeks=n), "month": timedelta(days=30 * n)}[unit]
    return now - delta


class Source:
    """Subclasses set `name` and implement `fetch()`."""

    name = "base"

    def __init__(self, settings: Settings, session: requests.Session | None = None,
                 title_filter: Callable[[str], bool] | None = None):
        self.settings = settings
        self.session = session or make_session(settings)
        self.opts = settings.source_opts(self.name)
        http = settings.settings.get("http", {})
        self.timeout = http.get("timeout_seconds", 20)
        self.delay = self.opts.get("delay_between_requests", http.get("delay_between_requests", 0.5))
        # Used by sources that pay per extra request (detail pages) so they only
        # fetch details for titles that could match.
        self.title_filter = title_filter or (lambda _t: True)
        self.errors: list[str] = []
        self.not_found: list[str] = []

    # helpers -------------------------------------------------------------
    def get(self, url: str, **kw) -> requests.Response:
        time.sleep(self.delay)
        r = self.session.get(url, timeout=self.timeout, **kw)
        r.raise_for_status()
        return r

    def post(self, url: str, **kw) -> requests.Response:
        time.sleep(self.delay)
        r = self.session.post(url, timeout=self.timeout, **kw)
        r.raise_for_status()
        return r

    def company_list(self, key: str | None = None) -> list[dict]:
        return list(self.settings.companies.get(key or self.name) or [])

    def keywords(self) -> list[str]:
        return list(self.settings.profile.get("search_keywords") or [])

    def per_company(self, companies: list[dict], fn: Callable[[dict], Iterable[Job]]) -> Iterable[Job]:
        """Run fn for each company; one broken company never stops the others.
        If the first few companies all fail, the API itself is down: stop early."""
        successes = streak = 0
        for c in companies:
            try:
                yield from fn(c)
                successes += 1
                streak = 0
            except Exception as e:  # noqa: BLE001 - isolate every company
                status = getattr(getattr(e, "response", None), "status_code", None)
                if status in (403, 404, 410):
                    # The company's board name is wrong or it left this ATS: not an outage.
                    msg = f"{c.get('name', '?')}: board not found ({status}) - fix or remove in companies.yaml"
                    self.errors.append(msg)
                    self.not_found.append(c.get("name", "?"))
                    log.warning("[%s] %s", self.name, msg)
                    continue
                streak += 1
                msg = f"{c.get('name', '?')}: {type(e).__name__}: {str(e)[:220]}"
                self.errors.append(msg)
                log.warning("[%s] %s", self.name, msg)
                if successes == 0 and streak >= 4 and len(companies) > 4:
                    raise RuntimeError(f"first {streak} companies failed, API looks down "
                                       f"(last error: {msg})") from e

    def fetch(self) -> Iterable[Job]:  # pragma: no cover - interface
        raise NotImplementedError

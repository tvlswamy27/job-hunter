"""Job-search APIs that cover many Indian job sites at once. Both have free keys.

Adzuna: https://developer.adzuna.com  (ADZUNA_APP_ID, ADZUNA_APP_KEY)
  GET https://api.adzuna.com/v1/api/jobs/in/search/{page}?app_id=..&app_key=..&what=..
Jooble: https://jooble.org/api/about   (JOOBLE_KEY)
  POST https://jooble.org/api/{key}  {"keywords": "...", "location": "India", "page": 1}
"""
from __future__ import annotations

from typing import Iterable

from jobhunter.models import Job
from jobhunter.sources.base import Source, SourceSkipped, parse_date


class Adzuna(Source):
    name = "adzuna"
    URL = "https://api.adzuna.com/v1/api/jobs/in/search/{page}"

    def fetch(self) -> Iterable[Job]:
        app_id, app_key = self.settings.secret("ADZUNA_APP_ID"), self.settings.secret("ADZUNA_APP_KEY")
        if not (app_id and app_key):
            raise SourceSkipped("ADZUNA_APP_ID / ADZUNA_APP_KEY not set")
        return self._fetch(app_id, app_key)

    def _fetch(self, app_id: str, app_key: str) -> Iterable[Job]:
        pages = int(self.opts.get("pages_per_keyword", 2))
        for kw in self.keywords():
            for page in range(1, pages + 1):
                params = {"app_id": app_id, "app_key": app_key, "what_phrase": kw,
                          "results_per_page": 50, "max_days_old": self.opts.get("max_days_old", 14),
                          "sort_by": "date", "content-type": "application/json"}
                try:
                    results = self.get(self.URL.format(page=page), params=params).json().get("results", [])
                except Exception as e:  # noqa: BLE001
                    self.errors.append(f"{kw} p{page}: {type(e).__name__}")
                    break
                for j in results:
                    yield Job(
                        source=self.name, source_id=str(j.get("id")), title=j.get("title", ""),
                        company=(j.get("company") or {}).get("display_name", ""),
                        location=(j.get("location") or {}).get("display_name", ""),
                        description=j.get("description", ""), apply_url=j.get("redirect_url", ""),
                        posted_at=parse_date(j.get("created")), employment_type=j.get("contract_time", ""),
                        salary_min=j.get("salary_min"), salary_max=j.get("salary_max"),
                    )
                if len(results) < 50:
                    break


class Jooble(Source):
    name = "jooble"

    def fetch(self) -> Iterable[Job]:
        key = self.settings.secret("JOOBLE_KEY")
        if not key:
            raise SourceSkipped("JOOBLE_KEY not set")
        return self._fetch(key)

    def _fetch(self, key: str) -> Iterable[Job]:
        pages = int(self.opts.get("pages_per_keyword", 1))
        for kw in self.keywords():
            for page in range(1, pages + 1):
                try:
                    jobs = self.post(f"https://jooble.org/api/{key}",
                                     json={"keywords": kw, "location": "India", "page": str(page)}).json().get("jobs", [])
                except Exception as e:  # noqa: BLE001
                    self.errors.append(f"{kw} p{page}: {type(e).__name__}")
                    break
                for j in jobs:
                    yield Job(
                        source=self.name, source_id=str(j.get("id")), title=j.get("title", ""),
                        company=j.get("company", ""), location=j.get("location", ""),
                        description=j.get("snippet", ""), apply_url=j.get("link", ""),
                        posted_at=parse_date(j.get("updated")), employment_type=j.get("type", ""),
                        salary_text=j.get("salary", ""),
                    )
                if not jobs:
                    break

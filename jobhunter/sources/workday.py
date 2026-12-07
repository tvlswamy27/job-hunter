"""Workday career sites (*.myworkdayjobs.com) - used by most large employers,
including the India tech centres of global banks, retailers and tech firms.

Every Workday careers page is powered by the same public JSON API:
  list:   POST https://{tenant}.{host}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs
          body {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": "data analyst"}
  detail: GET  https://{tenant}.{host}.myworkdayjobs.com/wday/cxs/{tenant}/{site}{externalPath}
"""
from __future__ import annotations

import re
from typing import Iterable

from jobhunter.models import Job
from jobhunter.pipeline.normalize import find_city
from jobhunter.sources.base import Source, parse_date

_INDIA_HINT = re.compile(r"india|\bIND\b", re.I)
_MULTI_LOC = re.compile(r"^\d+\s+locations?$", re.I)


class Workday(Source):
    name = "workday"
    PAGE = 20

    def fetch(self) -> Iterable[Job]:
        return self.per_company(self.company_list(), self._company)

    def _company(self, c: dict) -> Iterable[Job]:
        base = f"https://{c['tenant']}.{c['host']}.myworkdayjobs.com"
        api = f"{base}/wday/cxs/{c['tenant']}/{c['site']}"
        seen: set[str] = set()
        max_pages = int(self.opts.get("max_pages_per_keyword", 5))
        keywords = self.opts.get("search_keywords") or self.keywords()
        failures = 0
        for kw in keywords:
            for page in range(max_pages):
                try:
                    data = self.post(f"{api}/jobs", json={"appliedFacets": {}, "limit": self.PAGE,
                                                          "offset": page * self.PAGE, "searchText": kw},
                                     headers={"Content-Type": "application/json", "Accept": "application/json",
                                              "Origin": base, "Referer": f"{base}/{c['site']}"}).json()
                except Exception:
                    failures += 1
                    if failures == len(keywords):   # every search failed: report the company
                        raise
                    break
                postings = data.get("jobPostings") or []
                for p in postings:
                    path = p.get("externalPath", "")
                    if not path or path in seen:
                        continue
                    seen.add(path)
                    loc = p.get("locationsText", "")
                    # Skip clearly non-Indian single locations before paying for a detail call.
                    if loc and not _MULTI_LOC.match(loc) and not (_INDIA_HINT.search(loc) or find_city(loc)):
                        continue
                    if not self.title_filter(p.get("title", "")):
                        continue
                    yield self._detail(c, base, api, p)
                if len(postings) < self.PAGE or (page + 1) * self.PAGE >= data.get("total", 0):
                    break

    def _detail(self, c: dict, base: str, api: str, p: dict) -> Job:
        path = p["externalPath"]
        job = Job(source=self.name, source_id=(p.get("bulletFields") or [path])[0],
                  title=p.get("title", ""), company=c["name"], location=p.get("locationsText", ""),
                  apply_url=f"{base}/{c['site']}{path}", posted_at=parse_date(p.get("postedOn")))
        if not self.opts.get("fetch_details", True):
            return job
        try:
            info = self.get(f"{api}{path}").json().get("jobPostingInfo", {})
        except Exception:  # noqa: BLE001 - keep the list data if detail fails
            return job
        extra = [x.get("descriptor", "") if isinstance(x, dict) else str(x)
                 for x in info.get("additionalLocations") or []]
        country = (info.get("country") or {}).get("descriptor", "")
        job.location = " / ".join(x for x in [info.get("location", ""), *extra, country] if x) or job.location
        job.description = info.get("jobDescription", "")
        job.employment_type = info.get("timeType", "")
        job.apply_url = info.get("externalUrl") or job.apply_url
        job.posted_at = parse_date(info.get("startDate")) or job.posted_at
        return job

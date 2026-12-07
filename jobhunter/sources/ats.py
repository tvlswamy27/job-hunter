"""Public job-board APIs of the common ATS platforms. No keys needed.

Greenhouse:      GET https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true
Lever:           GET https://api.lever.co/v0/postings/{slug}?mode=json
Ashby:           GET https://api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=true
SmartRecruiters: GET https://api.smartrecruiters.com/v1/companies/{id}/postings?country=in
"""
from __future__ import annotations

from typing import Iterable

from jobhunter.models import Job
from jobhunter.sources.base import Source, parse_date


class Greenhouse(Source):
    name = "greenhouse"

    def fetch(self) -> Iterable[Job]:
        return self.per_company(self.company_list(), self._company)

    def _company(self, c: dict) -> Iterable[Job]:
        url = f"https://boards-api.greenhouse.io/v1/boards/{c['board']}/jobs?content=true"
        for j in self.get(url).json().get("jobs", []):
            yield Job(
                source=self.name, source_id=str(j.get("id")), title=j.get("title", ""),
                company=c["name"], location=(j.get("location") or {}).get("name", ""),
                description=j.get("content", ""), apply_url=j.get("absolute_url", ""),
                posted_at=parse_date(j.get("first_published") or j.get("updated_at")),
            )


class Lever(Source):
    name = "lever"

    def fetch(self) -> Iterable[Job]:
        return self.per_company(self.company_list(), self._company)

    def _company(self, c: dict) -> Iterable[Job]:
        url = f"https://api.lever.co/v0/postings/{c['slug']}?mode=json"
        for j in self.get(url).json():
            cats = j.get("categories") or {}
            lists = " ".join(f"{x.get('text', '')}: {x.get('content', '')}" for x in j.get("lists") or [])
            locs = cats.get("allLocations") or [cats.get("location", "")]
            yield Job(
                source=self.name, source_id=j.get("id", ""), title=j.get("text", ""),
                company=c["name"], location=" / ".join(l for l in locs if l),
                description=f"{j.get('descriptionPlain', '')} {lists} {j.get('additionalPlain', '')}",
                apply_url=j.get("hostedUrl") or j.get("applyUrl", ""),
                posted_at=parse_date(j.get("createdAt")), employment_type=cats.get("commitment", ""),
                remote=(j.get("workplaceType") == "remote") or None,
                salary_text=_lever_salary(j.get("salaryRange")),
            )


def _lever_salary(r: dict | None) -> str:
    if not r or not r.get("min"):
        return ""
    return f"{r.get('currency', '')} {r['min']}-{r.get('max', '')} {r.get('interval', '')}".strip()


class Ashby(Source):
    name = "ashby"

    def fetch(self) -> Iterable[Job]:
        return self.per_company(self.company_list(), self._company)

    def _company(self, c: dict) -> Iterable[Job]:
        url = f"https://api.ashbyhq.com/posting-api/job-board/{c['board']}?includeCompensation=true"
        for j in self.get(url).json().get("jobs", []):
            if j.get("isListed") is False:
                continue
            locs = [j.get("location", "")] + [x.get("location", "") for x in j.get("secondaryLocations") or []]
            comp = (j.get("compensation") or {}).get("compensationTierSummary", "")
            yield Job(
                source=self.name, source_id=j.get("id", ""), title=j.get("title", ""),
                company=c["name"], location=" / ".join(l for l in locs if l),
                description=j.get("descriptionPlain") or j.get("descriptionHtml", ""),
                apply_url=j.get("jobUrl") or j.get("applyUrl", ""),
                posted_at=parse_date(j.get("publishedAt")), employment_type=j.get("employmentType", ""),
                remote=bool(j.get("isRemote")) or None, salary_text=comp or "",
            )


class SmartRecruiters(Source):
    name = "smartrecruiters"
    API = "https://api.smartrecruiters.com/v1/companies"

    def fetch(self) -> Iterable[Job]:
        return self.per_company(self.company_list(), self._company)

    def _company(self, c: dict) -> Iterable[Job]:
        cid, offset = c["company_id"], 0
        while True:
            data = self.get(f"{self.API}/{cid}/postings",
                            params={"country": "in", "limit": 100, "offset": offset}).json()
            items = data.get("content", [])
            for j in items:
                loc = j.get("location") or {}
                title = j.get("name", "")
                desc = ""
                # The list call has no description: only fetch it for titles that could match.
                if self.title_filter(title):
                    desc = self._description(cid, j.get("id"))
                yield Job(
                    source=self.name, source_id=str(j.get("id")), title=title, company=c["name"],
                    location=loc.get("fullLocation") or ", ".join(
                        x for x in (loc.get("city"), loc.get("country")) if x),
                    description=desc,
                    apply_url=f"https://jobs.smartrecruiters.com/{cid}/{j.get('id')}",
                    posted_at=parse_date(j.get("releasedDate")),
                    employment_type=(j.get("typeOfEmployment") or {}).get("label", ""),
                    remote=bool(loc.get("remote")) or None,
                )
            offset += len(items)
            if not items or offset >= data.get("totalFound", 0):
                break

    def _description(self, cid: str, job_id: str) -> str:
        try:
            sections = (self.get(f"{self.API}/{cid}/postings/{job_id}").json()
                        .get("jobAd", {}).get("sections", {}))
            return " ".join((sections.get(k) or {}).get("text", "")
                            for k in ("jobDescription", "qualifications", "additionalInformation"))
        except Exception:  # noqa: BLE001 - description is a nice-to-have
            return ""

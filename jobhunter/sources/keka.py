"""Keka Hire career portals (https://<tenant>.keka.com/careers), common with Indian
startups and mid-size companies.

The careers app loads its openings from JSON under the public /careers/ path:
  GET https://{tenant}.keka.com/careers/api/organization/careerjobs        (most portals)
  GET https://{tenant}.keka.com/careers/api/jobs/{portal}/active           (portals with an id)

Keka does not document this API, so the parser accepts the common field-name
variants and the source reports clearly when a portal returns something new.
Test one company first:  python -m jobhunter test-source keka
"""
from __future__ import annotations

from typing import Iterable

from jobhunter.models import Job
from jobhunter.sources.base import Source, parse_date


def _first(d: dict, *names, default=""):
    for n in names:
        v = d.get(n)
        if v not in (None, "", []):
            return v
    return default


def _location_text(j: dict) -> str:
    locs = _first(j, "jobLocations", "locations", "location", default=[])
    if isinstance(locs, str):
        return locs
    if isinstance(locs, dict):
        locs = [locs]
    parts = []
    for l in locs or []:
        if isinstance(l, str):
            parts.append(l)
        elif isinstance(l, dict):
            parts.append(", ".join(str(x) for x in (_first(l, "city", "name", "locationName"),
                                                      _first(l, "state"), _first(l, "countryName", "country"))
                                   if x))
    return " / ".join(p for p in parts if p)


class Keka(Source):
    name = "keka"

    def fetch(self) -> Iterable[Job]:
        return self.per_company(self.company_list(), self._company)

    def _company(self, c: dict) -> Iterable[Job]:
        base = f"https://{c['tenant']}.keka.com/careers"
        url = (f"{base}/api/jobs/{c['portal']}/active" if c.get("portal")
               else f"{base}/api/organization/careerjobs")
        data = self.get(url).json()
        items = data if isinstance(data, list) else _first(data, "data", "jobs", "items", "result", default=None)
        if isinstance(data, dict) and any(k in data for k in ("data", "jobs", "items", "result")) and not items:
            items = []                                  # valid response, no openings
        if not isinstance(items, list):
            raise ValueError(f"unexpected Keka response shape: {list(data)[:6]}")
        for j in items:
            jid = str(_first(j, "id", "jobId", "jobPostingId"))
            yield Job(
                source=self.name, source_id=jid, title=_first(j, "title", "jobTitle", "name"),
                company=c["name"], location=_location_text(j),
                description=_first(j, "description", "jobDescription", "descriptionHtml"),
                apply_url=_first(j, "jobUrl", "applyUrl", default=f"{base}/jobdetails/{jid}"),
                posted_at=parse_date(_first(j, "publishedOn", "publishedDate", "createdOn", "postedOn",
                                            default=None)),
                employment_type=str(_first(j, "jobType", "employmentType")),
                remote=bool(_first(j, "isRemote", default=False)) or None,
                salary_text=str(_first(j, "salaryRange", "salary")),
            )

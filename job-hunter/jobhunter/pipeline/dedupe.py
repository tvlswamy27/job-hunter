"""Merges the same job seen on several sources (e.g. Workday + LinkedIn alert + Adzuna)
into one record that keeps every apply link."""
from __future__ import annotations

from jobhunter.models import Job

# Prefer the employer's own system over aggregators/emails when choosing the main record.
SOURCE_RANK = {"workday": 0, "greenhouse": 0, "lever": 0, "ashby": 0, "smartrecruiters": 0, "keka": 0,
               "adzuna": 2, "jooble": 2}


def _rank(job: Job) -> tuple:
    return (SOURCE_RANK.get(job.source, 3 if job.source.startswith("gmail") else 1), -len(job.description))


def dedupe(jobs: list[Job]) -> list[Job]:
    groups: dict[str, list[Job]] = {}
    for j in jobs:
        groups.setdefault(j.key, []).append(j)
    merged = []
    for group in groups.values():
        group.sort(key=_rank)
        best = group[0]
        links, seen = [], set()
        for j in group:
            for l in j.links or [{"source": j.source, "url": j.apply_url}]:
                if l["url"] and (l["source"], l["url"]) not in seen:
                    seen.add((l["source"], l["url"]))
                    links.append(l)
            # Fill gaps in the main record from the duplicates.
            for attr in ("salary_min_lpa", "salary_max_lpa", "exp_min", "exp_max", "posted_at"):
                if getattr(best, attr) is None and getattr(j, attr) is not None:
                    setattr(best, attr, getattr(j, attr))
            if not best.salary_text and j.salary_text:
                best.salary_text = j.salary_text
            best.skills = sorted(set(best.skills) | set(j.skills))
        best.links = links
        merged.append(best)
    return merged

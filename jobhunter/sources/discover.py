"""Finds which ATS a company uses from its careers page, and prints the
companies.yaml line to add.   Run:  python -m jobhunter discover
"""
from __future__ import annotations

import re

import requests

PATTERNS = [
    ("workday", re.compile(r"https?://([\w-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([\w-]+)")),
    ("greenhouse", re.compile(r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board\?for=)?([\w-]+)")),
    ("lever", re.compile(r"jobs\.lever\.co/([\w.-]+)")),
    ("ashby", re.compile(r"jobs\.ashbyhq\.com/([\w.-]+)")),
    ("smartrecruiters", re.compile(r"(?:jobs|careers)\.smartrecruiters\.com/([\w-]+)")),
    ("keka", re.compile(r"https?://([\w-]+)\.keka\.com/careers")),
    ("zoho_recruit", re.compile(r"https?://([\w-]+)\.zohorecruit\.(?:com|in)")),
    ("darwinbox", re.compile(r"https?://([\w-]+)\.darwinbox\.in")),
]
IGNORE = {"embed", "api", "v1", "jobs", "careers", "en-US", "en"}


def detect(text: str) -> tuple[str, tuple] | None:
    for ats, rx in PATTERNS:
        for m in rx.finditer(text):
            if not any(g in IGNORE for g in m.groups()):
                return ats, m.groups()
    return None


def yaml_line(name: str, ats: str, groups: tuple) -> str:
    if ats == "workday":
        t, host, site = groups
        return f'workday:\n  - {{name: "{name}", tenant: "{t}", host: "{host}", site: "{site}"}}'
    if ats == "keka":
        return f'keka:\n  - {{name: "{name}", tenant: "{groups[0]}"}}'
    key = {"greenhouse": "board", "lever": "slug", "ashby": "board",
           "smartrecruiters": "company_id"}.get(ats)
    if key:
        return f'{ats}:\n  - {{name: "{name}", {key}: "{groups[0]}"}}'
    return f"# {name}: uses {ats} ({groups[0]}) - not supported yet"


def discover(companies: list[dict], session: requests.Session) -> list[dict]:
    results = []
    for c in companies:
        url = c.get("url", "")
        hit = detect(url)
        if not hit:
            try:
                r = session.get(url, timeout=20, allow_redirects=True)
                hit = detect(r.url) or detect(r.text)
            except requests.RequestException as e:
                results.append({"name": c["name"], "status": f"error: {type(e).__name__}"})
                continue
        if hit:
            results.append({"name": c["name"], "status": hit[0], "yaml": yaml_line(c["name"], *hit)})
        else:
            results.append({"name": c["name"], "status": "unknown (custom site or SuccessFactors/Taleo)"})
    return results

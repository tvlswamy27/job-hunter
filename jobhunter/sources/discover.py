"""Finds which ATS a company uses and the exact board name, verified against the
live API, and prints (or emails) the companies.yaml line to add.

  python -m jobhunter discover            check every company under `to_discover`
  python -m jobhunter discover --email    same, and email the result to yourself

How: 1) read the careers page and look for links to a known ATS;
     2) if none, try likely board names (from the company name) on the
        Greenhouse, Lever and Ashby APIs and keep the one that answers.
"""
from __future__ import annotations

import re
import time

import requests

PATTERNS = [
    ("workday", re.compile(r"https?://([\w-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([\w-]+)")),
    ("greenhouse", re.compile(r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board(?:/js)?\?for=)?([\w-]+)")),
    ("lever", re.compile(r"jobs\.lever\.co/([\w.-]+)")),
    ("ashby", re.compile(r"jobs\.ashbyhq\.com/([\w.-]+)")),
    ("smartrecruiters", re.compile(r"(?:jobs|careers)\.smartrecruiters\.com/([\w-]+)")),
    ("keka", re.compile(r"https?://([\w-]+)\.keka\.com/careers")),
    ("zoho_recruit", re.compile(r"https?://([\w-]+)\.zohorecruit\.(?:com|in)")),
    ("darwinbox", re.compile(r"https?://([\w-]+)\.darwinbox\.in")),
    ("successfactors", re.compile(r"(?:career\d*\.successfactors\.com|jobs\.sap\.com)")),
    ("taleo", re.compile(r"\.taleo\.net")),
]
IGNORE = {"embed", "api", "v1", "jobs", "careers", "en-US", "en", "js"}
SUPPORTED = {"workday", "greenhouse", "lever", "ashby", "smartrecruiters", "keka"}


def detect(text: str) -> tuple[str, tuple] | None:
    for ats, rx in PATTERNS:
        for m in rx.finditer(text or ""):
            if not any(g in IGNORE for g in m.groups()):
                return ats, m.groups()
    return None


def yaml_line(name: str, ats: str, groups: tuple) -> str:
    if ats == "workday":
        t, host, site = groups
        return f'  - {{name: "{name}", tenant: "{t}", host: "{host}", site: "{site}"}}'
    if ats == "keka":
        return f'  - {{name: "{name}", tenant: "{groups[0]}"}}'
    key = {"greenhouse": "board", "lever": "slug", "ashby": "board", "smartrecruiters": "company_id"}[ats]
    return f'  - {{name: "{name}", {key}: "{groups[0]}"}}'


def slug_guesses(name: str) -> list[str]:
    base = re.split(r"[/(]", name)[0]
    base = re.sub(r"\b(india|technologies|technology|tech|labs|pvt|ltd|inc)\b", " ", base, flags=re.I).strip()
    words = re.findall(r"[a-z0-9]+", base.lower())
    if not words:
        return []
    out = ["".join(words), "-".join(words), words[0]]
    if len(words) > 1:
        out.append(words[0] + words[1])
    full = "".join(re.findall(r"[a-z0-9]+", name.lower()))
    out += [full, full + "india", "".join(words) + "india"]
    seen, uniq = set(), []
    for s in out:
        if s and s not in seen:
            seen.add(s)
            uniq.append(s)
    return uniq[:6]


def verify(session: requests.Session, ats: str, groups: tuple, timeout: int = 15) -> int | None:
    """Return the number of open jobs if the board exists, else None."""
    try:
        if ats == "greenhouse":
            r = session.get(f"https://boards-api.greenhouse.io/v1/boards/{groups[0]}/jobs", timeout=timeout)
            return len(r.json().get("jobs", [])) if r.ok else None
        if ats == "lever":
            r = session.get(f"https://api.lever.co/v0/postings/{groups[0]}?mode=json", timeout=timeout)
            return len(r.json()) if r.ok and isinstance(r.json(), list) else None
        if ats == "ashby":
            r = session.get(f"https://api.ashbyhq.com/posting-api/job-board/{groups[0]}", timeout=timeout)
            return len(r.json().get("jobs", [])) if r.ok else None
        if ats == "smartrecruiters":
            r = session.get(f"https://api.smartrecruiters.com/v1/companies/{groups[0]}/postings?limit=1",
                            timeout=timeout)
            return r.json().get("totalFound", 0) if r.ok else None
        if ats == "workday":
            t, host, site = groups
            r = session.post(f"https://{t}.{host}.myworkdayjobs.com/wday/cxs/{t}/{site}/jobs",
                             json={"appliedFacets": {}, "limit": 1, "offset": 0, "searchText": ""}, timeout=timeout)
            return r.json().get("total", 0) if r.ok else None
        if ats == "keka":
            r = session.get(f"https://{groups[0]}.keka.com/careers/api/organization/careerjobs", timeout=timeout)
            return len(r.json()) if r.ok and isinstance(r.json(), list) else (0 if r.ok else None)
    except (requests.RequestException, ValueError):
        return None
    return None


def discover_one(c: dict, session: requests.Session) -> dict:
    name, url = c["name"], c.get("url", "")
    hit, how = detect(url), "careers URL"
    if not hit and url:
        try:
            r = session.get(url, timeout=20, allow_redirects=True)
            hit = detect(r.url) or detect(r.text)
            how = "careers page"
        except requests.RequestException:
            pass
    if hit and hit[0] in SUPPORTED:
        n = verify(session, *hit)
        if n is not None:
            return {"name": name, "status": f"{hit[0]} ({n} open jobs, from {how})", "ats": hit[0],
                    "yaml": yaml_line(name, *hit)}
    if hit and hit[0] not in SUPPORTED:
        return {"name": name, "status": f"uses {hit[0]} (not supported)"}
    for slug in slug_guesses(name):          # guess board names on the keyless APIs
        for ats in ("greenhouse", "lever", "ashby"):
            n = verify(session, ats, (slug,))
            if n is not None:
                return {"name": name, "status": f"{ats} ({n} open jobs, guessed board name)", "ats": ats,
                        "yaml": yaml_line(name, ats, (slug,))}
            time.sleep(0.2)
    return {"name": name, "status": "not found (custom careers site)"}


def discover(companies: list[dict], session: requests.Session) -> list[dict]:
    return [discover_one(c, session) for c in companies]


def report_text(results: list[dict]) -> str:
    found = [r for r in results if "yaml" in r]
    lines = [f"Checked {len(results)} companies, found a supported job board for {len(found)}.", ""]
    for ats in ("workday", "greenhouse", "lever", "ashby", "smartrecruiters", "keka"):
        rows = [r for r in found if r["ats"] == ats]
        if rows:
            lines.append(f"{ats}:")
            lines += [r["yaml"] for r in rows]
            lines.append("")
    lines.append("Details:")
    lines += [f"- {r['name']}: {r['status']}" for r in results]
    return "\n".join(lines)

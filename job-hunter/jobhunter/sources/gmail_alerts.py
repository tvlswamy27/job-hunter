"""Reads the job-alert emails that LinkedIn, Naukri, Indeed, Instahyre, Cutshort,
Wellfound and others send you, and turns each job in them into a Job.

Why: these sites don't offer free APIs and scraping them breaks their terms, but
their alert emails already contain the jobs picked for your profile.

Setup: create alerts on each site for "Data Analyst / Business Analyst, 0-2 yrs";
the same Gmail App Password used for sending the report is used here (IMAP, read-only).
"""
from __future__ import annotations

import email
import imaplib
import re
from datetime import datetime, timedelta, timezone
from email.policy import default as default_policy
from email.utils import parsedate_to_datetime
from typing import Iterable
from urllib.parse import unquote

from bs4 import BeautifulSoup

from jobhunter.models import Job
from jobhunter.pipeline.normalize import find_city
from jobhunter.sources.base import Source, SourceSkipped

# site -> regex on the (decoded) link. Group 1 is the job id.
JOB_LINK_PATTERNS = {
    "linkedin": re.compile(r"linkedin\.com/(?:comm/)?jobs/view/(?:[\w-]*-)?(\d{6,})"),
    "naukri": re.compile(r"naukri\.com/(?:jd/)?job-listings-[\w-]*?-(\d{9,})"),
    "indeed": re.compile(r"indeed\.(?:com|co\.in)/[^\s\"']*?\bjk=([0-9a-f]{16})"),
    "instahyre": re.compile(r"instahyre\.com/job-(\d+)"),
    "cutshort": re.compile(r"cutshort\.io/job/([\w-]+)"),
    "wellfound": re.compile(r"wellfound\.com/(?:jobs|l)/(\d+)"),
    "foundit": re.compile(r"foundit\.in/job/([\w-]+)"),
    "iimjobs": re.compile(r"(?:iimjobs\.com|hirist\.tech)/j/([\w-]+)"),
    "glassdoor": re.compile(r"glassdoor\.co\.in/job-listing/[\w-]*?(?:jl=|JV_KO)[\w-]*?(\d{9,})"),
}
CANONICAL = {
    "linkedin": "https://www.linkedin.com/jobs/view/{id}",
    "indeed": "https://in.indeed.com/viewjob?jk={id}",
}
_GENERIC_TEXT = re.compile(r"^(view( job| all| details)?|apply( now)?|see (all|more).*|easy apply|"
                           r"save|unsubscribe|.*jobs? matching.*|new|promoted|\W*)$", re.I)
_NOISE_LINE = re.compile(r"(applicants?|actively recruiting|promoted|easy apply|alumni|connections?|"
                         r"posted|ago|reviews?|ratings?|★|apply|view job|^\d+(\.\d)?$|salary|lpa|years?|yrs)", re.I)
DEFAULT_SKIP_SUBJECTS = ["you applied", "applied for", "application", "feedback on your",
                         "is now active", "viewed your profile", "recruiter", "interview"]
_LOCATION_HINT = re.compile(r"\b(india|remote|hybrid|on-?site)\b", re.I)


def extract_jobs(html: str, site_hint: str = "") -> list[dict]:
    """Pull job cards out of one alert email's HTML."""
    soup = BeautifulSoup(html or "", "html.parser")
    found: dict[tuple[str, str], dict] = {}
    for a in soup.find_all("a", href=True):
        href = unquote(unquote(a["href"]))
        site, job_id = _match_link(href)
        if not site:
            continue
        # Some sites (Naukri) wrap the whole card in the link: title is the first line.
        parts = [p.strip() for p in a.get_text("\n").split("\n") if p.strip()]
        text = " ".join(parts[0].split()) if parts else ""
        item = found.setdefault((site, job_id), {"site": site, "id": job_id, "title": "", "anchor": None,
                                                 "card": [],
                                                 "url": CANONICAL.get(site, "{href}").format(id=job_id, href=href)})
        if len(parts) > 1 and not item["card"]:
            item["card"] = parts[1:]
        if text and not _GENERIC_TEXT.match(text) and len(text) > len(item["title"]) and len(text) < 120:
            item["title"], item["anchor"] = text, a
    jobs = []
    for item in found.values():
        if not item["title"]:
            continue
        lines = item["card"] or _card_lines(item["anchor"], item["title"])
        company, location = _company_location(lines)
        jobs.append({k: v for k, v in item.items() if k not in ("anchor", "card")}
                    | {"company": company, "location": location})
    return jobs


def _match_link(href: str) -> tuple[str, str]:
    for site, rx in JOB_LINK_PATTERNS.items():
        m = rx.search(href)
        if m:
            return site, m.group(1)
    return "", ""


def _card_lines(anchor, title: str) -> list[str]:
    """Text lines of the job 'card' around the title link."""
    node, lines = anchor, []
    for _ in range(5):
        node = node.parent
        if node is None:
            break
        lines = []
        for raw in node.get_text("\n").split("\n"):
            raw = raw.strip(" |\u00a0")
            if not raw or raw == title:
                continue
            lines.extend(p.strip() for p in re.split(r"\s+[·•]\s+", raw) if p.strip())
        if len(lines) >= 2:
            break
    return lines


def _company_location(lines: list[str]) -> tuple[str, str]:
    """Alert emails list the company first and the location after it
    (LinkedIn puts both on one line as "Company · City")."""
    company = location = ""
    for l in lines:
        if len(l) > 70:
            continue
        is_place = bool(find_city(l) or _LOCATION_HINT.search(l))
        if company and not location and is_place:
            location = l
            break
        if not company and not _NOISE_LINE.search(l) and not (is_place and "," in l):
            company = l
        elif not location and is_place and not company:
            location = l
    return company, location


class GmailAlerts(Source):
    name = "gmail_alerts"
    HOST = "imap.gmail.com"

    def fetch(self) -> Iterable[Job]:
        user, pw = self.settings.secret("GMAIL_ADDRESS"), self.settings.secret("GMAIL_APP_PASSWORD")
        if not (user and pw):
            raise SourceSkipped("GMAIL_ADDRESS / GMAIL_APP_PASSWORD not set")
        return list(self._fetch(user, pw))

    def _fetch(self, user: str, pw: str) -> Iterable[Job]:
        days = int(self.opts.get("days_back", 2))
        domains = [d.lower() for d in self.opts.get("sender_domains", [])]
        since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%d-%b-%Y")
        imap = imaplib.IMAP4_SSL(self.HOST)
        try:
            imap.login(user, pw)
            imap.select("INBOX", readonly=True)          # never marks emails as read
            for domain in domains:
                status, data = imap.search(None, "SINCE", since, "FROM", f'"{domain}"')
                if status != "OK":
                    continue
                for num in data[0].split():
                    _, msg_data = imap.fetch(num, "(BODY.PEEK[])")
                    msg = email.message_from_bytes(msg_data[0][1], policy=default_policy)
                    yield from self.jobs_from_message(msg, domain)
        finally:
            try:
                imap.logout()
            except Exception:  # noqa: BLE001
                pass

    def jobs_from_message(self, msg, domain: str = "") -> Iterable[Job]:
        # "You applied for 5 jobs", "Feedback on your applies"... are not new openings.
        skip = self.opts.get("skip_subjects", DEFAULT_SKIP_SUBJECTS)
        subject = str(msg["Subject"] or "").lower()
        if any(w.lower() in subject for w in skip):
            return
        body = msg.get_body(preferencelist=("html", "plain"))
        if body is None:
            return
        content = body.get_content()
        if body.get_content_type() == "text/plain":
            content = re.sub(r"(https?://\S+)", r'<a href="\1">\1</a>', content)
        try:
            received = parsedate_to_datetime(msg["Date"])
        except (TypeError, ValueError):
            received = datetime.now(timezone.utc)
        for j in extract_jobs(content, domain):
            yield Job(source=f"gmail:{j['site']}", source_id=j["id"], title=j["title"],
                      company=j["company"] or "(see link)", location=j["location"],
                      apply_url=j["url"], posted_at=received)

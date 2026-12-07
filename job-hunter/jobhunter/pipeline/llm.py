"""Optional Gemini step (free tier). Reads job descriptions where the regex could not
find the experience requirement, and returns it as structured JSON.

Privacy: only the public job text is sent. Your resume is never sent to the LLM.
"""
from __future__ import annotations

import json
import logging
import time

import requests

from jobhunter.models import Job

log = logging.getLogger("jobhunter.llm")

PROMPT = """You extract hiring requirements from a job posting. Reply with JSON only:
{{"min_years": number or null, "max_years": number or null, "entry_level_ok": true/false,
  "key_skills": [up to 8 short skill names]}}
min_years is the minimum total work experience required (0 for freshers/graduates).
Use null when the posting does not say.

Title: {title}
Company: {company}
Posting:
{text}
"""

URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


class LLMExtractor:
    def __init__(self, api_key: str, model: str, pause: float = 5.0, session: requests.Session | None = None):
        self.api_key, self.model, self.pause = api_key, model, pause
        self.session = session or requests.Session()
        self.calls = 0
        self.failures = 0

    def extract(self, job: Job) -> dict | None:
        body = {"contents": [{"parts": [{"text": PROMPT.format(
                    title=job.title, company=job.company, text=job.description[:6000])}]}],
                "generationConfig": {"responseMimeType": "application/json"}}
        if self.calls:
            time.sleep(self.pause)
        self.calls += 1
        try:
            r = self.session.post(URL.format(model=self.model), json=body, timeout=40,
                                  headers={"x-goog-api-key": self.api_key})
            r.raise_for_status()
            text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
            return json.loads(text)
        except Exception as e:  # noqa: BLE001 - the LLM is optional; never fail the run
            self.failures += 1
            log.warning("LLM extraction failed for %s: %s", job.short_id, type(e).__name__)
            return None

    def apply(self, job: Job) -> bool:
        data = self.extract(job)
        if not data:
            return False
        lo, hi = data.get("min_years"), data.get("max_years")
        if isinstance(lo, (int, float)):
            job.exp_min = float(lo)
            job.exp_max = float(hi) if isinstance(hi, (int, float)) and hi >= lo else None
            job.exp_source = "llm"
        elif data.get("entry_level_ok") is True:
            job.exp_min, job.exp_max, job.exp_source = 0.0, None, "llm"
        skills = [s for s in data.get("key_skills") or [] if isinstance(s, str)]
        job.skills = sorted(set(job.skills) | {s.strip() for s in skills if s.strip()})
        return True

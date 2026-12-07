"""Decides which jobs fit you and scores them 0-100 with readable reasons.

Score = title (35) + skills (25) + semantic resume match (20) + experience (15) + location (5)
(weights live in profile.yaml). Hard filters drop senior roles, non-India roles,
3+ years minimum and stale postings before scoring.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from jobhunter.models import Job


def _phrase_regex(words: list[str]) -> re.Pattern:
    parts = []
    for w in words:
        w = w.strip().lower()
        if not w:
            continue
        p = re.escape(w)
        if w[0].isalnum():
            p = r"\b" + p
        if w[-1].isalnum():
            p = p + r"\b"
        parts.append(p)
    return re.compile("|".join(parts) or r"(?!x)x", re.I)


def _clean_title(title: str) -> str:
    return " " + re.sub(r"[/&,()\-–|]+", " ", title.lower()) + " "


class Matcher:
    def __init__(self, profile: dict):
        self.p = profile
        tracks = profile.get("tracks", {})
        self.tracks = {k: (v.get("name", k), _phrase_regex(v.get("titles", []))) for k, v in tracks.items()}
        self.keywords = _phrase_regex(profile.get("title_keywords", []))
        self.secondary_keywords = _phrase_regex(["data scientist", "data science", "machine learning",
                                                 "ml", "ai", "nlp", "llm"])
        self.exclude = _phrase_regex(profile.get("exclude_title_words", []))
        exp = profile.get("experience", {})
        self.max_years = float(exp.get("max_years", 2))
        self.hard_exp = float(exp.get("hard_exclude_from", 3))
        loc = profile.get("locations", {})
        self.preferred = {c.lower() for c in loc.get("preferred_cities", [])}
        self.any_city = loc.get("accept_any_indian_city", True)
        self.remote_india = loc.get("accept_remote_india", True)
        self.global_remote = loc.get("accept_global_remote", False)
        self.fresh_days = int(profile.get("freshness_days", 21))
        self.my_skills = {s.lower() for s in profile.get("skills", [])}
        sc = profile.get("scoring", {})
        self.w = {"title": 35, "skills": 25, "semantic": 20, "experience": 15, "location": 5} | sc.get("weights", {})
        self.secondary_penalty = float(sc.get("secondary_track_penalty", 5))
        self.categories = sorted((sc.get("categories") or {"Excellent": 75, "Good": 60, "Possible": 45}).items(),
                                 key=lambda kv: -kv[1])

    # ------------------------------------------------------------------ title
    def title_match(self, title: str) -> tuple[str, float]:
        t = _clean_title(title)
        for key, (_name, rx) in self.tracks.items():
            if rx.search(t):
                return key, 1.0
        if self.keywords.search(t):
            return ("secondary" if self.secondary_keywords.search(t) else "primary"), 0.6
        return "", 0.0

    def title_ok(self, title: str) -> bool:
        """Cheap check used by sources before fetching job details."""
        return not self.exclude.search(_clean_title(title)) and self.title_match(title)[1] > 0

    # ------------------------------------------------------------------ filters
    def hard_filter(self, job: Job) -> str:
        if self.exclude.search(_clean_title(job.title)):
            return "Seniority/function in title"
        track, pts = self.title_match(job.title)
        if pts == 0:
            return "Title not relevant"
        job.track = track
        if job.in_india is False:
            return "Outside India"
        if job.in_india is None and job.work_mode == "remote" and not self.global_remote:
            return "Remote, India not mentioned"
        if job.in_india and not job.city and job.work_mode == "remote" and not self.remote_india:
            return "Remote not wanted"
        if job.in_india and job.city and job.city.lower() not in self.preferred and not self.any_city:
            return "City not in preferred list"
        if job.exp_min is not None and job.exp_min >= self.hard_exp:
            return f"Needs {job.exp_min:g}+ yrs"
        if job.posted_at:
            age = datetime.now(timezone.utc) - job.posted_at
            if age > timedelta(days=self.fresh_days):
                return f"Posted {age.days} days ago"
        return ""

    # ------------------------------------------------------------------ scoring
    def score(self, job: Job, semantic_points: float | None) -> None:
        _track, title_pts = self.title_match(job.title)
        job_sk = {s.lower() for s in job.skills}
        matched = sorted(s for s in job.skills if s.lower() in self.my_skills)
        if not job_sk or len(job.description) < 200:     # alert emails: title only, stay neutral
            skill_pts = 0.5
        else:
            skill_pts = min(1.0, len(matched) / max(1, min(len(job_sk), 6)))
        if job.exp_min is None:
            exp_pts = 0.6
        elif job.exp_min <= self.max_years:
            exp_pts = 1.0
        else:
            exp_pts = 0.3
        if job.city and job.city.lower() in self.preferred:
            loc_pts = 1.0
        elif job.in_india and job.work_mode == "remote":
            loc_pts = 1.0
        elif job.in_india:
            loc_pts = 0.85
        else:
            loc_pts = 0.5
        sem_pts = 0.5 if semantic_points is None else semantic_points

        parts = {"title": title_pts, "skills": skill_pts, "semantic": sem_pts,
                 "experience": exp_pts, "location": loc_pts}
        total = sum(self.w[k] * v for k, v in parts.items())
        if job.track == "secondary":
            total -= self.secondary_penalty
        job.parts = {k: round(v, 2) for k, v in parts.items()}
        job.score = round(max(0.0, min(100.0, total)), 1)
        job.category = next((name for name, cut in self.categories if job.score >= cut), "Low")

        reasons = [("Exact title" if title_pts == 1 else "Related title")]
        if matched:
            reasons.append("Skills: " + ", ".join(matched[:5]))
        reasons.append(f"Exp: {job.experience_label}" + (" (AI read)" if job.exp_source == "llm" else ""))
        where = job.city or ("Remote India" if job.work_mode == "remote" else "India" if job.in_india else "")
        if where:
            reasons.append(where + (f" · {job.work_mode}" if job.work_mode and job.work_mode != "remote" else ""))
        if sem_pts >= 0.7:
            reasons.append("Strong resume match")
        job.reasons = reasons

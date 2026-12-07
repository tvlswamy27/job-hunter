"""The single job record that every source produces and every later step uses."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class Job:
    # --- filled in by the source -------------------------------------------
    source: str                      # e.g. "greenhouse", "workday", "gmail:linkedin"
    source_id: str                   # id inside that source
    title: str
    company: str
    location: str = ""
    description: str = ""            # plain text
    apply_url: str = ""
    posted_at: datetime | None = None
    employment_type: str = ""
    remote: bool | None = None
    salary_text: str = ""
    salary_min: float | None = None  # raw yearly amount in INR when the source gives numbers
    salary_max: float | None = None

    # --- filled in by normalisation ----------------------------------------
    city: str = ""
    in_india: bool | None = None
    work_mode: str = ""              # remote / hybrid / onsite / ""
    exp_min: float | None = None
    exp_max: float | None = None
    exp_source: str = ""             # "text", "llm" or ""
    salary_min_lpa: float | None = None
    salary_max_lpa: float | None = None
    skills: list[str] = field(default_factory=list)
    key: str = ""                    # dedupe fingerprint
    links: list[dict] = field(default_factory=list)  # every source this job was seen on

    # --- filled in by matching ---------------------------------------------
    track: str = ""
    score: float = 0.0
    parts: dict = field(default_factory=dict)
    reasons: list[str] = field(default_factory=list)
    category: str = ""
    excluded: str = ""               # why the job was dropped ("" = kept)

    @property
    def short_id(self) -> str:
        return self.key[:8]

    @property
    def experience_label(self) -> str:
        if self.exp_min is None:
            return "Not stated"
        lo = int(self.exp_min) if float(self.exp_min).is_integer() else self.exp_min
        if self.exp_max is None:
            return f"{lo}+ yrs"
        hi = int(self.exp_max) if float(self.exp_max).is_integer() else self.exp_max
        return f"{lo}-{hi} yrs"

    @property
    def salary_label(self) -> str:
        if self.salary_min_lpa and self.salary_max_lpa and self.salary_max_lpa != self.salary_min_lpa:
            return f"{self.salary_min_lpa:g}-{self.salary_max_lpa:g} LPA"
        if self.salary_min_lpa:
            return f"{self.salary_min_lpa:g} LPA"
        return self.salary_text[:40]

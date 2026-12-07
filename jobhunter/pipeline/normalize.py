"""Turns raw source text into clean fields: city, India yes/no, work mode,
experience range, salary in LPA, skills and a dedupe key."""
from __future__ import annotations

import hashlib
import html
import re

from bs4 import BeautifulSoup

from jobhunter.models import Job

# --------------------------------------------------------------------------- text
_WS = re.compile(r"\s+")


def html_to_text(raw: str) -> str:
    """Greenhouse/Workday send (sometimes double-escaped) HTML. Return plain text."""
    if not raw:
        return ""
    raw = html.unescape(raw)
    if "<" in raw and ">" in raw:
        raw = BeautifulSoup(raw, "html.parser").get_text(" ")
    return _WS.sub(" ", raw).strip()


# --------------------------------------------------------------------------- location
CITY_ALIASES = {
    "Bengaluru": ["bengaluru", "bangalore", "blr"],
    "Hyderabad": ["hyderabad", "secunderabad", "hyd"],
    "Chennai": ["chennai", "madras"],
    "Pune": ["pune"],
    "Mumbai": ["mumbai", "bombay", "navi mumbai", "thane"],
    "Gurugram": ["gurugram", "gurgaon"],
    "Noida": ["noida", "greater noida"],
    "Delhi": ["new delhi", "delhi", "delhi ncr", "ncr"],
    "Kolkata": ["kolkata", "calcutta"],
    "Ahmedabad": ["ahmedabad", "gandhinagar"],
    "Jaipur": ["jaipur"],
    "Kochi": ["kochi", "cochin"],
    "Thiruvananthapuram": ["thiruvananthapuram", "trivandrum"],
    "Coimbatore": ["coimbatore"],
    "Chandigarh": ["chandigarh", "mohali"],
    "Indore": ["indore"],
    "Visakhapatnam": ["visakhapatnam", "vizag"],
    "Vijayawada": ["vijayawada"],
    "Mysuru": ["mysuru", "mysore"],
    "Vadodara": ["vadodara", "baroda"],
    "Bhubaneswar": ["bhubaneswar"],
    "Lucknow": ["lucknow"],
    "Nagpur": ["nagpur"],
    "Surat": ["surat"],
}
_CITY_RE = [(city, re.compile(r"\b(" + "|".join(map(re.escape, names)) + r")\b", re.I))
            for city, names in CITY_ALIASES.items()]
_INDIA_RE = re.compile(r"\b(india|indian|karnataka|telangana|maharashtra|tamil nadu|"
                       r"haryana|uttar pradesh|andhra pradesh|kerala|gujarat|west bengal)\b", re.I)
_IN_CODE_RE = re.compile(r"(?:,|\(|-)\s*IN(?:D)?\b")   # "Pune, IN" / "(IND)" - case sensitive
_REMOTE_RE = re.compile(r"\b(remote|work from home|wfh|anywhere)\b", re.I)
_HYBRID_RE = re.compile(r"\bhybrid\b", re.I)
_ONSITE_RE = re.compile(r"\b(on-?site|in-?office|work from office|wfo)\b", re.I)


def find_city(text: str) -> str:
    for city, rx in _CITY_RE:
        if rx.search(text or ""):
            return city
    return ""


def parse_location(job: Job) -> None:
    loc = job.location or ""
    job.city = find_city(loc)
    if job.city or _INDIA_RE.search(loc) or _IN_CODE_RE.search(loc):
        job.in_india = True
    elif loc.strip() and not _REMOTE_RE.search(loc):
        job.in_india = False          # a real, non-Indian location
    else:
        # Empty or "Remote": look in the description for an India mention.
        head = (job.description or "")[:1500]
        job.city = job.city or find_city(head)
        job.in_india = True if (job.city or re.search(r"\bindia\b", head, re.I)) else None

    text = f"{loc} {job.employment_type} {(job.description or '')[:800]}"
    if job.remote is True or _REMOTE_RE.search(loc):
        job.work_mode = "remote"
    elif _HYBRID_RE.search(text):
        job.work_mode = "hybrid"
    elif _REMOTE_RE.search(text) and not _ONSITE_RE.search(text):
        job.work_mode = "remote"
    elif _ONSITE_RE.search(text):
        job.work_mode = "onsite"


# --------------------------------------------------------------------------- experience
_NUM = r"(\d{1,2}(?:\.\d)?)"
_RANGE_RE = re.compile(_NUM + r"\s*(?:\+)?\s*(?:-|–|—|to)\s*" + _NUM + r"\s*\+?\s*(?:years?|yrs?)", re.I)
_PLUS_RE = re.compile(r"(?:minimum(?: of)?|min\.?|at least|over|more than)?\s*" + _NUM +
                      r"\s*\+?\s*(?:years?|yrs?)", re.I)
_FRESHER_RE = re.compile(r"\b(fresher|freshers|entry[- ]level|new grad|graduate trainee|"
                         r"recent graduates?|campus hire|0\s*years?)\b", re.I)
_EXP_CONTEXT = re.compile(r"experience|exp\b|work(?:ing)? in|background", re.I)


def parse_experience(job: Job) -> None:
    """Find the minimum years asked for. Several mentions -> the highest minimum
    ("5+ years overall, 2+ years Python" really means 5)."""
    if job.exp_source == "llm":
        return
    text = f"{job.title}. {job.description}"
    mins, maxes = [], []
    for m in _RANGE_RE.finditer(text):
        lo, hi = float(m.group(1)), float(m.group(2))
        if lo <= hi <= 30 and _near_context(text, m.start(), m.end()):
            mins.append(lo)
            maxes.append(hi)
    if not mins:
        for m in _PLUS_RE.finditer(text):
            lo = float(m.group(1))
            if lo <= 30 and _near_context(text, m.start(), m.end()):
                mins.append(lo)
    if mins:
        job.exp_min = max(mins)
        job.exp_max = max(maxes) if maxes and max(maxes) >= job.exp_min else None
        job.exp_source = "text"
    elif _FRESHER_RE.search(text):
        job.exp_min, job.exp_max, job.exp_source = 0.0, 1.0, "text"


def _near_context(text: str, start: int, end: int) -> bool:
    window = text[max(0, start - 60): end + 60]
    return bool(_EXP_CONTEXT.search(window))


# --------------------------------------------------------------------------- salary
_LPA_RE = re.compile(r"(?:₹|rs\.?|inr)?\s*" + r"(\d{1,3}(?:\.\d{1,2})?)\s*(?:-|–|to)\s*(\d{1,3}(?:\.\d{1,2})?)"
                     r"\s*(?:lpa|lakhs?|l\b|lacs?)", re.I)
_LPA_ONE_RE = re.compile(r"(?:₹|rs\.?|inr)?\s*(\d{1,3}(?:\.\d{1,2})?)\s*(?:lpa|lakhs? per annum)", re.I)


def parse_salary(job: Job) -> None:
    if job.salary_min and job.salary_min > 10000:       # numeric yearly INR from an API
        job.salary_min_lpa = round(job.salary_min / 100000, 1)
        job.salary_max_lpa = round((job.salary_max or job.salary_min) / 100000, 1)
        return
    text = f"{job.salary_text} {(job.description or '')[:3000]}"
    m = _LPA_RE.search(text)
    if m:
        job.salary_min_lpa, job.salary_max_lpa = float(m.group(1)), float(m.group(2))
        return
    m = _LPA_ONE_RE.search(text)
    if m:
        job.salary_min_lpa = job.salary_max_lpa = float(m.group(1))


# --------------------------------------------------------------------------- skills
SKILL_ALIASES = {
    "SQL": [r"sql"], "MySQL": [r"mysql"], "PostgreSQL": [r"postgres(?:ql)?"],
    "Python": [r"python"],
    "Pandas": [r"pandas"], "NumPy": [r"numpy"], "Excel": [r"(?:ms[- ])?excel"],
    "Advanced Excel": [r"advanced excel", r"vlookup", r"pivot tables?"],
    "Power BI": [r"power ?bi"], "DAX": [r"dax"], "Power Query": [r"power query"],
    "Tableau": [r"tableau"], "Looker": [r"looker"], "Google Sheets": [r"google sheets"],
    "Data Visualization": [r"data visuali[sz]ation"], "Data Cleaning": [r"data cleaning", r"data wrangling"],
    "ETL": [r"etl", r"data pipelines?"], "Statistics": [r"statistic(?:s|al)"],
    "Hypothesis Testing": [r"hypothesis testing", r"a/b test(?:ing)?"], "A/B Testing": [r"a/b test(?:ing)?"],
    "Regression": [r"regression"], "Forecasting": [r"forecasting"],
    "Machine Learning": [r"machine learning", r"\bml\b"], "Scikit-learn": [r"scikit[- ]learn", r"sklearn"],
    "Predictive Modeling": [r"predictive model(?:l)?ing"], "Deep Learning": [r"deep learning"],
    "NLP": [r"nlp", r"natural language processing"], "LLM": [r"llms?", r"large language models?"],
    "Spark": [r"spark", r"pyspark"], "AWS": [r"aws"], "Azure": [r"azure"], "GCP": [r"gcp", r"google cloud"],
    "Snowflake": [r"snowflake"], "BigQuery": [r"bigquery"], "Airflow": [r"airflow"], "dbt": [r"\bdbt\b"],
    "KPI": [r"kpis?"], "Dashboards": [r"dashboards?"], "Data Modeling": [r"data model(?:l)?ing"],
    "Star Schema": [r"star schema"], "Customer Analytics": [r"customer analytics"],
    "Reporting": [r"reporting"], "Stakeholder Management": [r"stakeholders?"],
}
_SKILL_RE = {name: re.compile(r"\b(?:" + "|".join(p for p in pats) + r")\b", re.I)
             for name, pats in SKILL_ALIASES.items()}


def find_skills(text: str) -> list[str]:
    return [name for name, rx in _SKILL_RE.items() if rx.search(text or "")]


# --------------------------------------------------------------------------- dedupe key
_TITLE_NOISE = re.compile(r"\b(i{1,3}|1|2|level|grade|req\w*|job|opening|position|fte|full[- ]time|"
                          r"contract|permanent|immediate joiner)\b|[^a-z0-9 ]", re.I)
_COMPANY_NOISE = re.compile(r"\b(pvt|private|ltd|limited|inc|llp|llc|corp|corporation|technologies|"
                            r"technology|solutions|services|india|software|labs?)\b|[^a-z0-9 ]", re.I)


def make_key(job: Job) -> str:
    title = _WS.sub(" ", _TITLE_NOISE.sub(" ", job.title.lower())).strip()
    company = _WS.sub(" ", _COMPANY_NOISE.sub(" ", job.company.lower())).strip()
    company = " ".join(t for t in company.split() if len(t) > 1)     # "p. l." leftovers
    raw = f"{company}|{title}|{job.city.lower()}"
    return hashlib.sha1(raw.encode()).hexdigest()


def normalize(job: Job) -> Job:
    job.title = _WS.sub(" ", html.unescape(job.title or "")).strip()
    job.company = _WS.sub(" ", job.company or "").strip()
    job.description = html_to_text(job.description)
    parse_location(job)
    parse_experience(job)
    parse_salary(job)
    job.skills = find_skills(f"{job.title} {job.description}")
    job.key = make_key(job)
    if not job.links:
        job.links = [{"source": job.source, "url": job.apply_url}]
    return job

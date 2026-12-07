"""End to end: fake sources -> run() -> database, Excel and email file."""
import email
from email.policy import default as default_policy

import pytest
from conftest import days_ago
from openpyxl import load_workbook

from jobhunter.models import Job
from jobhunter.pipeline.semantic import SemanticScorer
from jobhunter.run import run
from jobhunter.sources.base import parse_date
from jobhunter.storage import Store


class FakeSource:
    def __init__(self, jobs=None, boom=None, errors=None):
        self.jobs, self.boom, self.errors = jobs or [], boom, list(errors or [])

    def fetch(self):
        if self.boom:
            raise self.boom
        return list(self.jobs)


def job(title, company, location="Hyderabad, India", desc="", source="greenhouse", sid="1", days=1, **kw):
    return Job(source=source, source_id=sid, title=title, company=company, location=location,
               description=desc, apply_url=f"https://example.com/{source}/{sid}",
               posted_at=parse_date(days_ago(days)), **kw)


GOOD_DESC = ("We are looking for a Data Analyst with 0-2 years of experience. You will write SQL, build "
             "Power BI dashboards with DAX, automate Excel reports, clean data with Python and Pandas, "
             "track KPIs and present insights to business stakeholders. ") * 2


def day_one():
    return {
        "greenhouse": FakeSource([
            job("Data Analyst", "Swiggy", "Bengaluru, India", GOOD_DESC, sid="g1"),
            job("Senior Data Analyst", "Swiggy", "Bengaluru", GOOD_DESC, sid="g2"),
            job("Backend Engineer", "Swiggy", "Bengaluru", "Java", sid="g3"),
            job("Business Analyst", "Zepto", "Mumbai", "Requires 5+ years of experience in analytics.", sid="g4"),
        ]),
        "workday": FakeSource([
            job("Business Intelligence Analyst", "Mastercard", "Pune / India",
                GOOD_DESC.replace("Data Analyst", "BI Analyst"), source="workday", sid="R1"),
            job("Data Analyst", "Mastercard", "New York, NY", GOOD_DESC, source="workday", sid="R2"),
        ], errors=["Adobe: HTTPError: 503"]),
        "adzuna": FakeSource([   # same Swiggy job again -> merged, not duplicated
            job("Data Analyst", "Swiggy Pvt Ltd", "Bangalore", "SQL and Excel", source="adzuna", sid="a1",
                salary_min=500000, salary_max=800000),
            job("Junior Data Scientist", "Fractal", "Gurgaon", "0-1 years experience. Python, ML, statistics. " * 6,
                source="adzuna", sid="a2"),
            job("MIS Analyst", "Old Co", "Chennai", "Excel", source="adzuna", sid="a3", days=60),
        ]),
        "jooble": FakeSource(boom=RuntimeError("API down")),
    }


@pytest.fixture
def tfidf(settings):
    return SemanticScorer(settings.profile["resume_summary"], engine="tfidf")


def test_full_run(settings, tfidf):
    s = run(settings, only=["greenhouse", "workday", "adzuna", "jooble"], instances=day_one(), semantic=tfidf)

    assert s["scanned"] == 9
    assert s["unique"] == 8                              # Swiggy job merged across greenhouse + adzuna
    assert s["sources"]["jooble"]["status"] == "failed"
    assert s["sources"]["workday"]["status"] == "partial"
    assert s["status"] == "partial"
    assert s["new_matches"] == 3                         # Swiggy DA, Mastercard BI, Fractal DS
    assert s["dropped"]["Outside India"] == 1 and s["dropped"]["Asks for too much experience"] == 1 \
        and s["dropped"]["Posting too old"] == 1

    store = Store(settings.db_path)
    rows = {r["company"]: r for r in store.jobs("j.excluded = ''")}
    swiggy = rows["Swiggy"]
    assert swiggy["sources"] == "adzuna,greenhouse" and swiggy["salary_min_lpa"] == 5.0
    assert swiggy["category"] in ("Excellent", "Good")
    assert rows["Swiggy"]["score"] > rows["Fractal"]["score"]          # analyst beats secondary track
    # irrelevant titles are not stored at all
    assert not store.jobs("j.title = 'Backend Engineer'")

    wb = load_workbook(s["report"])
    assert wb.sheetnames == ["New Today", "All Open Matches", "Excellent Matches", "My Applications", "Run Summary"]
    ws = wb["New Today"]
    assert ws.max_row == 4 and ws["D1"].value == "Job title"
    assert ws.cell(row=2, column=15).hyperlink is not None

    msg = email.message_from_bytes(open(s["report"].replace(".xlsx", ".eml"), "rb").read(), policy=default_policy)
    assert msg["Subject"].startswith("Job Hunter - 3 new matches")
    attachments = [p.get_filename() for p in msg.iter_attachments()]
    assert attachments == [s["report"].split("/")[-1]]
    assert "Swiggy" in msg.get_body(("html",)).get_content()
    assert "saved to" in s["email"] and "Gmail secrets not set" in s["email"]


def test_second_run_has_no_new_matches_and_tracker_shows(settings, tfidf):
    run(settings, only=["greenhouse", "workday", "adzuna"], instances=day_one(), semantic=tfidf)
    store = Store(settings.db_path)
    key = store.jobs("j.company = 'Swiggy'")[0]["key"]
    store.set_application(key, "applied", notes="via referral")
    store.close()

    s = run(settings, only=["greenhouse", "workday", "adzuna"], instances=day_one(), semantic=tfidf)
    assert s["new_matches"] == 0 and s["open_matches"] == 3
    msg = email.message_from_bytes(open(s["report"].replace(".xlsx", ".eml"), "rb").read(), policy=default_policy)
    assert "no new matches" in msg["Subject"]

    wb = load_workbook(s["report"])
    tracker = wb["My Applications"]
    assert tracker["B2"].value == "Applied" and tracker["E2"].value == "Data Analyst"
    assert tracker["D2"].value                       # follow-up date set automatically
    assert wb["All Open Matches"].max_row == 4


def test_all_sources_failing_marks_run_failed(settings, tfidf):
    s = run(settings, only=["greenhouse"], instances={"greenhouse": FakeSource(boom=ValueError("x"))},
            semantic=tfidf)
    assert s["status"] == "failed" and s["new_matches"] == 0


def test_llm_fills_unknown_experience(settings, tfidf, monkeypatch):
    settings.env["GEMINI_API_KEY"] = "k"
    calls = []

    def fake_extract(self, j):
        calls.append(j.title)
        return {"min_years": 4, "max_years": 6, "entry_level_ok": False, "key_skills": ["SQL"]}

    monkeypatch.setattr("jobhunter.pipeline.llm.LLMExtractor.extract", fake_extract)
    unknown = "Join our analytics team to build reporting with SQL and Tableau for merchants across India. " * 5
    inst = {"greenhouse": FakeSource([job("Data Analyst", "Razorpay", "Bengaluru", unknown, sid="z")])}
    s = run(settings, only=["greenhouse"], instances=inst, semantic=tfidf)
    assert calls == ["Data Analyst"]
    assert s["new_matches"] == 0 and s["dropped"] == {"Asks for too much experience": 1}
    # second run reuses the stored AI read: no new call
    run(settings, only=["greenhouse"], instances=inst, semantic=tfidf)
    assert calls == ["Data Analyst"]


def test_rules_change_removes_old_matches(settings, tfidf):
    inst = {"greenhouse": FakeSource([job("Credit Analyst", "Bank", "Mumbai", "", sid="c1")])}
    settings.profile["title_keywords"] = ["analyst"]          # old, looser rule
    from jobhunter.run import run as run_
    assert run_(settings, only=["greenhouse"], instances=inst, semantic=tfidf)["open_matches"] == 1
    settings.profile["title_keywords"] = ["analytics"]        # new rule rejects it
    assert run_(settings, only=["greenhouse"], instances=inst, semantic=tfidf)["open_matches"] == 0

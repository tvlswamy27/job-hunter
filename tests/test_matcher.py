from datetime import datetime, timedelta, timezone

import pytest

from jobhunter import config
from jobhunter.models import Job
from jobhunter.pipeline.matcher import Matcher
from jobhunter.pipeline.normalize import normalize


@pytest.fixture(scope="module")
def matcher():
    return Matcher(config.load().profile)


def J(**kw):
    base = dict(source="t", source_id="1", title="Data Analyst", company="Acme", location="Hyderabad")
    return normalize(Job(**(base | kw)))


@pytest.mark.parametrize("title,track,pts", [
    ("Data Analyst", "primary", 1.0),
    ("Associate Business Analyst - Payments", "primary", 1.0),
    ("Power BI Developer", "primary", 1.0),
    ("Junior Data Scientist", "secondary", 1.0),
    ("Pricing Analytics Specialist", "primary", 0.6),
    ("Machine Learning Platform Specialist", "secondary", 0.6),
    ("Backend Engineer", "", 0.0),
])
def test_title_match(matcher, title, track, pts):
    assert matcher.title_match(title) == (track, pts)


@pytest.mark.parametrize("title", ["Senior Data Analyst", "Lead Business Analyst", "Sr. Data Analyst",
                                   "Data Analyst III", "Analytics Manager", "Data Analyst Intern"])
def test_senior_titles_dropped(matcher, title):
    assert not matcher.title_ok(title)
    assert matcher.hard_filter(J(title=title)) == "Seniority/function in title"


def test_sales_analyst_still_allowed(matcher):
    assert matcher.title_ok("Sales Data Analyst")


def test_filters(matcher):
    assert matcher.hard_filter(J()) == ""
    assert matcher.hard_filter(J(location="Berlin, Germany")) == "Outside India"
    assert matcher.hard_filter(J(location="Remote")) == "Remote, India not mentioned"
    assert matcher.hard_filter(J(description="Requires 4+ years of experience")) == "Needs 4+ yrs"
    old = datetime.now(timezone.utc) - timedelta(days=40)
    assert matcher.hard_filter(J(posted_at=old)).startswith("Posted 40")


def test_scoring_orders_sensibly(matcher):
    strong = J(description="0-2 years experience. SQL, Python, Power BI, Excel dashboards and KPI reporting.")
    weak = J(title="Analytics Specialist", location="Kolkata",
             description="2-3 years of experience with Snowflake, dbt, Airflow, Spark, AWS.")
    for j in (strong, weak):
        assert matcher.hard_filter(j) == ""
        matcher.score(j, None)
    assert strong.score > weak.score
    assert strong.category in ("Excellent", "Good")
    assert any(r.startswith("Skills:") for r in strong.reasons)


def test_secondary_track_penalty(matcher):
    a, b = J(title="Data Analyst"), J(title="Data Scientist")
    for j in (a, b):
        matcher.hard_filter(j)
        matcher.score(j, 0.5)
    assert a.score - b.score == pytest.approx(5)


def test_title_only_jobs_cannot_reach_excellent(matcher):
    j = J(title="Power BI Developer", description="")        # e.g. from an alert email
    matcher.hard_filter(j)
    matcher.score(j, None)
    assert j.category == "Good"


@pytest.mark.parametrize("title", ["Credit Analyst", "Remediation KYC Analyst", "Performance Analyst"])
def test_non_data_analyst_titles_are_skipped(matcher, title):
    assert not matcher.title_ok(title)

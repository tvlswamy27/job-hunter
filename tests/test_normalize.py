import pytest

from jobhunter.models import Job
from jobhunter.pipeline.normalize import find_skills, html_to_text, make_key, normalize


def J(**kw):
    base = dict(source="t", source_id="1", title="Data Analyst", company="Acme")
    return normalize(Job(**(base | kw)))


@pytest.mark.parametrize("loc,city,india", [
    ("Bangalore, Karnataka, India", "Bengaluru", True),
    ("Gurgaon", "Gurugram", True),
    ("Hyderabad, IN", "Hyderabad", True),
    ("India - Remote", "", True),
    ("San Francisco, CA", "", False),
    ("London, United Kingdom", "", False),
    ("Remote", "", None),
])
def test_location(loc, city, india):
    j = J(location=loc)
    assert j.city == city
    assert j.in_india is india


def test_remote_with_india_in_description():
    j = J(location="Remote", description="We are hiring across India for this remote role.")
    assert j.in_india is True and j.work_mode == "remote"


def test_word_in_is_not_india():
    j = J(location="Remote", description="Experience in SQL is needed.")
    assert j.in_india is None


@pytest.mark.parametrize("desc,lo,hi", [
    ("We need 0-2 years of experience in analytics.", 0, 2),
    ("Experience: 1 to 3 yrs", 1, 3),
    ("Minimum 5+ years of experience overall, 2+ years experience in Python.", 5, None),
    ("Freshers welcome! Entry-level role.", 0, 1),
    ("Strong SQL skills required.", None, None),
])
def test_experience(desc, lo, hi):
    j = J(description=desc)
    assert j.exp_min == lo
    assert j.exp_max == hi


def test_years_without_experience_context_ignored():
    j = J(description="Founded 15 years ago, we serve 2 million users.")
    assert j.exp_min is None


def test_salary_lpa_and_numeric():
    assert J(description="CTC: 6 - 9 LPA").salary_min_lpa == 6
    j = J(salary_min=450000, salary_max=700000)
    assert (j.salary_min_lpa, j.salary_max_lpa) == (4.5, 7.0)


def test_skills_and_html():
    text = html_to_text("&lt;p&gt;Use &lt;b&gt;PowerBI&lt;/b&gt;, SQL and scikit-learn&lt;/p&gt;")
    assert text == "Use PowerBI , SQL and scikit-learn"
    assert {"Power BI", "SQL", "Scikit-learn"} <= set(find_skills(text))


def test_same_job_from_two_sources_gets_same_key():
    a = J(title="Data Analyst - II", company="Swiggy Pvt Ltd", location="Bengaluru")
    b = J(title="Data Analyst", company="Swiggy", location="Bangalore, India", source="adzuna")
    assert make_key(a) == make_key(b)
    c = J(title="Data Analyst", company="Swiggy", location="Pune")
    assert c.key != a.key


def test_company_abbreviations_dedupe():
    a = J(title="Business Analyst", company="i-Sourcing Technologies P. L.", location="Gurugram")
    b = J(title="Business Analyst", company="i-Sourcing Technologies Private Limited", location="Gurugram")
    assert a.key == b.key

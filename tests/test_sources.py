"""Each connector is fed a payload shaped like the real API response."""
from email.message import EmailMessage

from conftest import FakeSession, days_ago

from jobhunter.pipeline.matcher import Matcher
from jobhunter.sources import Adzuna, Ashby, Greenhouse, Jooble, Keka, Lever, SmartRecruiters, Workday
from jobhunter.sources.base import SourceSkipped, parse_date
from jobhunter.sources.discover import detect, yaml_line
from jobhunter.sources.gmail_alerts import GmailAlerts, extract_jobs

import pytest


def make(cls, settings, routes, companies=None):
    if companies is not None:
        settings.companies[cls.name] = companies
    session = FakeSession(routes)
    return cls(settings, session=session, title_filter=Matcher(settings.profile).title_ok), session


def test_greenhouse(settings):
    payload = {"jobs": [{"id": 11, "title": "Data Analyst", "absolute_url": "https://boards.greenhouse.io/x/jobs/11",
                         "location": {"name": "Bengaluru, India"}, "updated_at": days_ago(1),
                         "content": "&lt;p&gt;0-2 years experience with SQL&lt;/p&gt;"}]}
    src, _ = make(Greenhouse, settings, [("boards/acme/jobs", payload)], [{"name": "Acme", "board": "acme"}])
    jobs = list(src.fetch())
    assert len(jobs) == 1 and jobs[0].company == "Acme" and jobs[0].location == "Bengaluru, India"


def test_one_broken_company_does_not_stop_others(settings):
    ok = {"jobs": [{"id": 1, "title": "Data Analyst", "location": {"name": "Pune"}}]}
    src, _ = make(Greenhouse, settings, [("boards/good/jobs", ok), ("boards/bad/jobs", 500)],
                  [{"name": "Bad", "board": "bad"}, {"name": "Good", "board": "good"}])
    jobs = list(src.fetch())
    assert [j.company for j in jobs] == ["Good"]
    assert src.errors and src.errors[0].startswith("Bad:")


def test_lever(settings):
    payload = [{"id": "abc", "text": "Business Analyst", "hostedUrl": "https://jobs.lever.co/cred/abc",
                "categories": {"location": "Bangalore", "allLocations": ["Bangalore", "Pune"],
                               "commitment": "Full-time"},
                "createdAt": 1764000000000, "descriptionPlain": "Analyse data",
                "lists": [{"text": "Requirements", "content": "<li>1-3 years of experience</li>"}],
                "workplaceType": "hybrid"}]
    src, _ = make(Lever, settings, [("postings/cred", payload)], [{"name": "CRED", "slug": "cred"}])
    (j,) = list(src.fetch())
    assert j.location == "Bangalore / Pune" and "1-3 years" in j.description
    assert j.posted_at.year >= 2025


def test_ashby(settings):
    payload = {"jobs": [{"id": "x1", "title": "Product Analyst", "location": "Bengaluru",
                         "secondaryLocations": [{"location": "Remote - India"}], "isListed": True,
                         "descriptionPlain": "SQL", "jobUrl": "https://jobs.ashbyhq.com/s/x1",
                         "publishedAt": days_ago(2), "employmentType": "FullTime",
                         "compensation": {"compensationTierSummary": "₹8L - ₹12L"}},
                        {"id": "x2", "title": "Hidden", "isListed": False}]}
    src, _ = make(Ashby, settings, [("job-board/sarvam", payload)], [{"name": "Sarvam", "board": "sarvam"}])
    jobs = list(src.fetch())
    assert len(jobs) == 1 and jobs[0].salary_text == "₹8L - ₹12L"


def test_smartrecruiters_fetches_details_only_for_relevant_titles(settings):
    listing = {"totalFound": 2, "content": [
        {"id": "1", "name": "Data Analyst", "releasedDate": days_ago(3),
         "location": {"city": "Mumbai", "country": "in", "fullLocation": "Mumbai, India"}},
        {"id": "2", "name": "Warehouse Associate", "location": {"city": "Mumbai", "country": "in"}}]}
    detail = {"jobAd": {"sections": {"jobDescription": {"text": "Power BI dashboards"},
                                     "qualifications": {"text": "0-1 years experience"}}}}
    src, session = make(SmartRecruiters, settings, [("postings/1", detail), ("postings?", listing),
                                                    ("/postings", listing)],
                        [{"name": "Bosch", "company_id": "BoschGroup"}])
    jobs = list(src.fetch())
    assert len(jobs) == 2
    assert "Power BI" in jobs[0].description and jobs[1].description == ""
    assert not any("postings/2" in c[1] for c in session.calls)


def test_workday(settings):
    def listing(url, kw):
        if kw["json"]["searchText"] != "analyst" or kw["json"]["offset"] > 0:
            return {"total": 0, "jobPostings": []}
        return {"total": 3, "jobPostings": [
            {"title": "Data Analyst", "externalPath": "/job/Pune/Data-Analyst_R1", "locationsText": "Pune, India",
             "postedOn": "Posted 2 Days Ago", "bulletFields": ["R1"]},
            {"title": "Data Analyst", "externalPath": "/job/NYC/Data-Analyst_R2", "locationsText": "New York, NY",
             "postedOn": "Posted Today", "bulletFields": ["R2"]},
            {"title": "Senior Data Analyst", "externalPath": "/job/Pune/Sr_R3", "locationsText": "Pune, India",
             "postedOn": "Posted Today", "bulletFields": ["R3"]}]}
    detail = {"jobPostingInfo": {"title": "Data Analyst", "jobDescription": "<p>0-2 years experience, SQL</p>",
                                 "location": "Pune", "country": {"descriptor": "India"},
                                 "externalUrl": "https://mc.wd1.myworkdayjobs.com/CC/job/Pune/Data-Analyst_R1",
                                 "timeType": "Full time", "startDate": "2026-12-01"}}
    src, session = make(Workday, settings,
                        [("/CorporateCareers/jobs", listing), ("/CorporateCareers/job/Pune/Data-Analyst_R1", detail)],
                        [{"name": "Mastercard", "tenant": "mastercard", "host": "wd1", "site": "CorporateCareers"}])
    jobs = list(src.fetch())
    assert len(jobs) == 1          # NYC and the senior role are skipped before the detail call
    j = jobs[0]
    assert j.source_id == "R1" and "SQL" in j.description and j.location == "Pune / India"
    assert sum(1 for c in session.calls if c[0] == "GET") == 1


def test_keka_variants(settings):
    payload = [{"id": 77, "title": "MIS Analyst", "jobLocations": [{"city": "Hyderabad", "countryName": "India"}],
                "description": "<p>Excel</p>", "publishedOn": days_ago(1)}]
    src, _ = make(Keka, settings, [("careers/api/organization/careerjobs", payload)],
                  [{"name": "Darwix", "tenant": "darwix"}])
    (j,) = list(src.fetch())
    assert j.location == "Hyderabad, India" and j.apply_url.endswith("/jobdetails/77")
    src, _ = make(Keka, settings, [("careerjobs", {"weird": 1})], [{"name": "X", "tenant": "x"}])
    assert list(src.fetch()) == [] and "unexpected Keka response" in src.errors[0]


def test_adzuna_and_jooble_need_keys(settings):
    with pytest.raises(SourceSkipped):
        Adzuna(settings).fetch()
    with pytest.raises(SourceSkipped):
        Jooble(settings).fetch()


def test_adzuna(settings):
    settings.env.update(ADZUNA_APP_ID="id", ADZUNA_APP_KEY="key")
    settings.profile["search_keywords"] = ["data analyst"]
    payload = {"results": [{"id": "9", "title": "Data Analyst", "company": {"display_name": "Infosys"},
                            "location": {"display_name": "Chennai, Tamil Nadu"}, "description": "SQL",
                            "redirect_url": "https://adzuna.in/9", "created": days_ago(1),
                            "salary_min": 400000, "salary_max": 600000}]}
    src, _ = make(Adzuna, settings, [("api.adzuna.com", payload)])
    (j,) = list(src.fetch())
    assert j.company == "Infosys" and j.salary_min == 400000


def test_jooble(settings):
    settings.env.update(JOOBLE_KEY="k")
    settings.profile["search_keywords"] = ["data analyst"]
    payload = {"jobs": [{"id": 5, "title": "Junior Data Analyst", "company": "TCS", "location": "Pune",
                         "snippet": "Excel", "link": "https://jooble.org/5", "updated": days_ago(1)}]}
    src, _ = make(Jooble, settings, [("jooble.org/api/k", payload)])
    assert [j.company for j in src.fetch()] == ["TCS"]


LINKEDIN_ALERT = """<html><body><table>
<tr><td><a href="https://www.linkedin.com/comm/jobs/view/4012345678/?trackingId=abc"><img src="logo.png"></a></td>
<td><a href="https://www.linkedin.com/comm/jobs/view/4012345678/?trackingId=abc">Data Analyst</a><br>
<p>Swiggy · Bengaluru, Karnataka, India (Hybrid)</p><p>Actively recruiting</p></td></tr>
<tr><td><a href="https://www.linkedin.com/comm/jobs/view/4099999999/?refId=x">Business Analyst</a>
<div>PhonePe</div><div>Pune, Maharashtra, India</div><div>2 days ago</div></td></tr>
<tr><td><a href="https://www.linkedin.com/comm/jobs/search?keywords=data">See all jobs</a></td></tr>
</table></body></html>"""

NAUKRI_ALERT = """<html><body>
<div><a href="https://click.naukri.com/r?u=https%3A%2F%2Fwww.naukri.com%2Fjob-listings-mis-analyst-hdfc-bank-hyderabad-0-to-2-years-071226001234%3Fsrc%3Dalert">MIS Analyst</a>
<span>HDFC Bank</span> <span>0-2 Yrs</span> <span>Hyderabad</span></div>
<div><a href="https://www.naukri.com/job-listings-mis-analyst-hdfc-bank-hyderabad-0-to-2-years-071226001234">Apply</a></div>
</body></html>"""


def test_gmail_linkedin_parser():
    jobs = sorted(extract_jobs(LINKEDIN_ALERT), key=lambda j: j["id"])
    assert [(j["title"], j["company"]) for j in jobs] == [("Data Analyst", "Swiggy"), ("Business Analyst", "PhonePe")]
    assert jobs[0]["location"].startswith("Bengaluru")
    assert jobs[0]["url"] == "https://www.linkedin.com/jobs/view/4012345678"


def test_gmail_naukri_parser_decodes_tracking_links():
    (j,) = extract_jobs(NAUKRI_ALERT)
    assert (j["site"], j["id"], j["title"], j["company"], j["location"]) == \
        ("naukri", "071226001234", "MIS Analyst", "HDFC Bank", "Hyderabad")


NAUKRI_CARD_ALERT = """<html><body><table><tr><td>
<a href="https://www.naukri.com/jd/job-listings-data-analyst-latentview-bengaluru-0-to-1-years-031225022756?xp=1&src=jasp">
<div>Data Analyst</div><div>LatentView</div><span>3.4</span><div>Bengaluru</div></a>
<a href="https://www.naukri.com/jd/job-listings-data-analyst-latentview-bengaluru-0-to-1-years-031225022756?xp=1">Data Analyst</a>
</td></tr></table></body></html>"""


def test_gmail_naukri_card_links():
    (j,) = extract_jobs(NAUKRI_CARD_ALERT)
    assert (j["title"], j["company"], j["location"], j["id"]) == ("Data Analyst", "LatentView", "Bengaluru",
                                                                  "031225022756")


def test_gmail_skips_application_receipts(settings):
    msg = EmailMessage()
    msg["From"], msg["Subject"] = "Naukri <info@naukri.com>", "You applied for 5 jobs on 25 Nov"
    msg["Date"] = "Mon, 07 Dec 2026 08:00:00 +0530"
    msg.add_alternative(NAUKRI_CARD_ALERT, subtype="html")
    assert list(GmailAlerts(settings).jobs_from_message(msg)) == []


def test_gmail_message_to_jobs(settings):
    msg = EmailMessage()
    msg["From"], msg["Date"] = "LinkedIn <jobalerts-noreply@linkedin.com>", "Mon, 07 Dec 2026 08:00:00 +0530"
    msg.set_content("plain version")
    msg.add_alternative(LINKEDIN_ALERT, subtype="html")
    jobs = list(GmailAlerts(settings).jobs_from_message(msg))
    assert {j.source for j in jobs} == {"gmail:linkedin"} and len(jobs) == 2


def test_parse_date_variants():
    assert parse_date("Posted 3 Days Ago").date() < parse_date("Posted Today").date()
    assert parse_date(1764000000000).year >= 2025
    assert parse_date("Posted 30+ Days Ago") is not None
    assert parse_date("not a date") is None


@pytest.mark.parametrize("url,ats,groups", [
    ("https://walmart.wd5.myworkdayjobs.com/en-US/WalmartExternal", "workday", ("walmart", "wd5", "WalmartExternal")),
    ("https://boards.greenhouse.io/razorpay", "greenhouse", ("razorpay",)),
    ("https://jobs.lever.co/meesho/123", "lever", ("meesho",)),
    ("https://acme.keka.com/careers/", "keka", ("acme",)),
    ("https://jobs.ashbyhq.com/sarvam", "ashby", ("sarvam",)),
])
def test_discover_detect(url, ats, groups):
    assert detect(url) == (ats, groups)
    assert yaml_line("X", ats, groups).startswith('  - {name: "X"')


def test_wrong_board_names_do_not_stop_the_source(settings):
    ok = {"jobs": [{"id": 1, "title": "Data Analyst", "location": {"name": "Pune"}}]}
    routes = [(f"boards/bad{i}/jobs", 404) for i in range(5)] + [("boards/good/jobs", ok)]
    companies = [{"name": f"Bad{i}", "board": f"bad{i}"} for i in range(5)] + [{"name": "Good", "board": "good"}]
    src, _ = make(Greenhouse, settings, routes, companies)
    assert [j.company for j in src.fetch()] == ["Good"]
    assert src.not_found == [f"Bad{i}" for i in range(5)]


def test_api_outage_still_stops_early(settings):
    routes = [(f"boards/b{i}/jobs", 503) for i in range(6)]
    src, _ = make(Greenhouse, settings, routes, [{"name": f"B{i}", "board": f"b{i}"} for i in range(6)])
    with pytest.raises(RuntimeError, match="API looks down"):
        list(src.fetch())


def test_discover_guesses_and_verifies_board_names(monkeypatch):
    from jobhunter.sources.discover import discover_one, report_text, slug_guesses
    monkeypatch.setattr("jobhunter.sources.discover.time.sleep", lambda s: None)
    assert slug_guesses("Mamaearth / Honasa")[0] == "mamaearth"
    assert "urbancompany" in slug_guesses("Urban Company")
    session = FakeSession([("careers.example.com", "<html>Join us</html>"),
                           ("boards-api.greenhouse.io/v1/boards/urbancompany/jobs", {"jobs": [{"id": 1}]})])
    r = discover_one({"name": "Urban Company", "url": "https://careers.example.com"}, session)
    assert r["ats"] == "greenhouse" and r["yaml"] == '  - {name: "Urban Company", board: "urbancompany"}'
    page = '<a href="https://jobs.lever.co/acko/123">Apply</a>'
    session = FakeSession([("acko.com/careers", page), ("api.lever.co/v0/postings/acko", [{"id": 1}, {"id": 2}])])
    r = discover_one({"name": "Acko", "url": "https://acko.com/careers"}, session)
    assert r["status"].startswith("lever (2 open jobs")
    assert "lever:" in report_text([r])
